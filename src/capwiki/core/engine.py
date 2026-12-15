from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import tempfile
from pathlib import Path
from typing import Literal

from capwiki.adapters import detect_all_runtimes
from capwiki.config.paths import InstancePaths
from capwiki.config.settings import CapWikiConfig, SourceRoot
from capwiki.core.document_ingestion import DocumentIngestion
from capwiki.core.registry import Registry
from capwiki.core.source_policy import SourcePolicy, absolute_path, is_reparse_point
from capwiki.memory.store import MemoryEventType, SkillMemoryStore
from capwiki.obsidian.lint import lint_vault
from capwiki.obsidian.vault import init_obsidian_vault
from capwiki.semantic.hybrid import HybridRetriever
from capwiki.semantic.providers import (
    FastEmbedProvider,
    LexicalOnlyProvider,
    LocalHashEmbedProvider,
    OllamaProvider,
    OpenAICompatProvider,
    SemanticProvider,
)
from capwiki.semantic.vector_store import VectorStore

_SAFE_SLUG_RE = re.compile(r"[^a-z0-9._-]+")


def _slugify(name: str) -> str:
    return _SAFE_SLUG_RE.sub("-", name.casefold()).strip("-") or "unnamed"


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _parse_skill_frontmatter(text: str) -> tuple[str, str]:
    name = ""
    desc = ""
    if text.startswith("---"):
        parts = text.split("---", 2)
        if len(parts) >= 3:
            for line in parts[1].splitlines():
                if line.startswith("name:"):
                    name = line.split(":", 1)[1].strip().strip("\"'")
                elif line.startswith("description:"):
                    desc = line.split(":", 1)[1].strip().strip("\"'")
    return name, desc


def resolve_provider(cfg: CapWikiConfig) -> SemanticProvider:
    p = cfg.semantic.provider
    if p == "local_fastembed":
        prov = FastEmbedProvider(model=cfg.semantic.model or "BAAI/bge-small-en-v1.5")
        return prov if prov.is_available() else LexicalOnlyProvider()
    if p == "ollama":
        prov = OllamaProvider(
            model=cfg.semantic.model or "nomic-embed-text",
            endpoint=cfg.semantic.endpoint or "http://127.0.0.1:11434",
            remote_consent_granted=cfg.semantic.remote_consent_granted,
        )
        return prov if prov.is_available() else LexicalOnlyProvider()
    if p == "openai_compat":
        prov = OpenAICompatProvider(
            endpoint=cfg.semantic.endpoint or "https://api.openai.com/v1",
            model=cfg.semantic.model or "text-embedding-3-small",
            api_key_env=cfg.semantic.api_key_env or "OPENAI_API_KEY",
            remote_consent_granted=cfg.semantic.remote_consent_granted,
        )
        return prov if prov.is_available() else LexicalOnlyProvider()
    return LexicalOnlyProvider()


class CapWikiEngine:
    """Single authoritative facade used by CLI, MCP server, and localhost UI."""

    def __init__(
        self,
        paths: InstancePaths,
        *,
        config: CapWikiConfig | None = None,
        provider: SemanticProvider | None = None,
    ) -> None:
        self.paths = paths
        self.paths.ensure_dirs()
        self._config_supplied = config is not None
        self._config_from_disk = self.paths.config_file.is_file()
        self._provider_supplied = provider is not None
        self._source_override: list[SourceRoot] | None = None
        self.config = config or CapWikiConfig.load(self.paths.config_file)
        self.provider = provider or resolve_provider(self.config)
        self.memory = SkillMemoryStore(self.paths.usage_log)

    def _refresh_config(self) -> None:
        self._config_from_disk = self._config_from_disk or self.paths.config_file.is_file()
        if self._config_from_disk or not self._config_supplied:
            current = CapWikiConfig.load(self.paths.config_file)
            if current.semantic != self.config.semantic and not self._provider_supplied:
                self.provider = resolve_provider(current)
            self.config = current

    def _semantic_available(self) -> bool:
        remote = isinstance(self.provider, OpenAICompatProvider) or (
            isinstance(self.provider, OllamaProvider) and not self.provider._local_endpoint()
        )
        return (not remote or self.config.semantic.remote_consent_granted) and self.provider.is_available()

    def _source_policy(self) -> SourcePolicy:
        sources = self.config.sources
        if not self.paths.config_file.exists() and self._source_override is not None:
            sources = self._source_override
        return SourcePolicy(list(sources), self.config.exclusions)

    def _save_source_states(self, states: list[tuple[str, str, str, str | None]]) -> None:
        conn = sqlite3.connect(self.paths.retrieval_db, timeout=30)
        try:
            with conn:
                conn.execute("""CREATE TABLE IF NOT EXISTS source_scan_state (
                    root TEXT PRIMARY KEY, name TEXT NOT NULL, state TEXT NOT NULL, error TEXT
                )""")
                conn.execute("UPDATE source_scan_state SET state='revoked', error=NULL")
                conn.executemany("INSERT OR REPLACE INTO source_scan_state VALUES (?,?,?,?)", states)
        finally:
            conn.close()

    def _ensure_fts(self, conn: sqlite3.Connection) -> None:
        conn.execute(
            """
            CREATE VIRTUAL TABLE IF NOT EXISTS cap_fts USING fts5(
                canonical_id UNINDEXED,
                name,
                description,
                body,
                sha256 UNINDEXED,
                tier UNINDEXED,
                source_path UNINDEXED
            )
            """
        )

    def scan_and_sync(
        self,
        sources: list[SourceRoot] | None = None,
        *,
        home: Path | None = None,
    ) -> dict:
        self._refresh_config()
        init_obsidian_vault(self.paths)
        active_sources = list(self.config.sources if sources is None else sources)
        # Explicit source lists are a per-scan selection. They do not widen an
        # existing persisted authorization policy.
        if sources is not None and not self.paths.config_file.exists():
            self._source_override = list(sources)
        else:
            self._source_override = None
        policy = self._source_policy()
        discovered: dict[str, dict] = {}
        source_errors: list[dict] = []
        source_states: list[tuple[str, str, str, str | None]] = []

        def raise_walk_error(error: OSError) -> None:
            raise error

        for src in active_sources:
            root = absolute_path(src.path)
            if not src.enabled or policy.matching_root(root) is None:
                source_states.append((str(root), src.name, "disabled", None))
                continue
            try:
                root_state = policy.root_status(root)
                if root_state == "unsafe":
                    source_states.append((str(root), src.name, "unsafe", "UnsafeSource"))
                    source_errors.append({"source": src.name, "error": "UnsafeSource"})
                    continue
                if root_state != "available":
                    raise OSError("Source unavailable")
                for directory, dirs, files in os.walk(root, onerror=raise_walk_error):
                    base = Path(directory)
                    dirs[:] = [
                        name for name in dirs
                        if policy.matching_root(base / name) is not None
                        and not is_reparse_point(base / name)
                    ]
                    filename = next((name for name in files if os.path.normcase(name) == os.path.normcase("SKILL.md")), None)
                    if filename is None:
                        continue
                    skill_md = base / filename
                    state = policy.status(skill_md)
                    if state == "unavailable":
                        raise OSError("Capability became unavailable during scan")
                    if state != "available":
                        continue
                    if not skill_md.is_file():
                        continue
                    raw_bytes = skill_md.read_bytes()
                    sha = _sha256_bytes(raw_bytes)
                    text = raw_bytes.decode("utf-8", errors="replace")
                    fm_name, fm_desc = _parse_skill_frontmatter(text)
                    name = fm_name or skill_md.parent.name
                    cid = f"skill::{_slugify(name)}"
                    if cid not in discovered:
                        discovered[cid] = {
                            "canonical_id": cid,
                            "name": name,
                            "description": fm_desc,
                            "body": text[:4000],
                            "sha256": sha,
                            "tier": src.tier,
                            "client": src.client or "generic",
                            "source_path": str(skill_md.resolve()),
                        }
                source_states.append((str(root), src.name, "available", None))
            except (OSError, RuntimeError) as exc:
                source_states.append((str(root), src.name, "unavailable", type(exc).__name__))
                source_errors.append({"source": src.name, "error": type(exc).__name__})

        self._save_source_states(source_states)
        # A partial scan is not an authoritative snapshot. Keep the last
        # published index and every card untouched until a scan succeeds.
        if source_errors:
            return {
                "scan_complete": False,
                "source_errors": source_errors,
                "skills_indexed": 0,
                "cards_written": 0,
                "cards_removed": 0,
                "vectors_updated": 0,
                "provider": self.provider.name,
            }

        # Only update cards created by this engine and still matching the
        # exact bytes previously written. Existing untracked cards (including
        # legacy imports) and user-edited cards remain user-owned.
        cards_written = 0
        cards_preserved = 0
        cards_dir = self.paths.capabilities_dir
        if not cards_dir.resolve().is_relative_to(self.paths.root.resolve()):
            raise ValueError("Capability card directory escapes the instance")
        conn = sqlite3.connect(self.paths.retrieval_db, timeout=30)
        try:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute("""
                CREATE TABLE IF NOT EXISTS generated_cards (
                    filename TEXT PRIMARY KEY,
                    canonical_id TEXT NOT NULL,
                    written_sha256 TEXT NOT NULL
                )
            """)
            for cid, item in discovered.items():
                slug = _slugify(item["name"])
                card_path = cards_dir / f"{slug}.md"
                card_text = (
                    f"---\n"
                    f"canonical_id: {json.dumps(cid)}\n"
                    f"name: {json.dumps(item['name'])}\n"
                    f"tier: {json.dumps(item['tier'])}\n"
                    f"client: {json.dumps(item['client'])}\n"
                    f"provenance: extracted\n"
                    f"content_sha256: {json.dumps(item['sha256'])}\n"
                    f"status: active\n"
                    f"---\n\n"
                    f"# {item['name']}\n\n"
                    f"{item['description'] or 'No description provided.'}\n"
                )
                data = card_text.encode("utf-8")
                if card_path.is_symlink() or getattr(card_path, "is_junction", lambda: False)():
                    cards_preserved += 1
                    continue
                owned = conn.execute(
                    "SELECT canonical_id, written_sha256 FROM generated_cards WHERE filename = ?",
                    (card_path.name,),
                ).fetchone()
                if card_path.exists():
                    if not card_path.is_file():
                        cards_preserved += 1
                        continue
                    current = card_path.read_bytes()
                    if owned != (cid, _sha256_bytes(current)):
                        cards_preserved += 1
                        continue
                    if current == data:
                        continue
                    # Replace only a verified, unchanged generated card.
                    fd, temp_name = tempfile.mkstemp(dir=cards_dir, prefix=".capwiki-", suffix=".tmp")
                    try:
                        with os.fdopen(fd, "wb") as stream:
                            stream.write(data)
                        if card_path.is_symlink() or card_path.read_bytes() != current:
                            cards_preserved += 1
                            continue
                        os.replace(temp_name, card_path)
                    finally:
                        Path(temp_name).unlink(missing_ok=True)
                else:
                    # Exclusive creation cannot overwrite a concurrent import.
                    try:
                        with card_path.open("xb") as stream:
                            stream.write(data)
                    except FileExistsError:
                        cards_preserved += 1
                        continue
                conn.execute(
                    "INSERT OR REPLACE INTO generated_cards VALUES (?, ?, ?)",
                    (card_path.name, cid, _sha256_bytes(data)),
                )
                cards_written += 1
            conn.commit()
        finally:
            conn.close()

        # Missing cards are never deleted automatically. The complete scan
        # below invalidates absent retrieval entries, not the knowledge files.
        # Rebuild FTS5 retrieval index
        conn = sqlite3.connect(self.paths.retrieval_db, timeout=30)
        try:
            self._ensure_fts(conn)
            conn.execute("DELETE FROM cap_fts")
            conn.executemany(
                "INSERT INTO cap_fts (canonical_id, name, description, body, sha256, tier, source_path) VALUES (?, ?, ?, ?, ?, ?, ?)",
                [
                    (
                        it["canonical_id"],
                        it["name"],
                        it["description"],
                        it["body"],
                        it["sha256"],
                        it["tier"],
                        it["source_path"],
                    )
                    for it in discovered.values()
                ],
            )
            conn.commit()
        finally:
            conn.close()

        # Also keep VectorStore synced when semantic provider is available
        vectors_updated = 0
        self._refresh_config()
        embedding_policy = self._source_policy()
        authorized = [item for item in discovered.values()
                      if embedding_policy.status(item["source_path"]) == "available"]
        if authorized and self._semantic_available():
            vstore = VectorStore(self.paths.vectors_db)
            try:
                to_embed = [
                    it for it in authorized if vstore.get_sha(it["canonical_id"]) != it["sha256"]
                ]
                if to_embed:
                    vecs = self.provider.embed([f"{it['name']} {it['description']} {it['body'][:500]}" for it in to_embed])
                    for it, vec in zip(to_embed, vecs):
                        vstore.upsert(it["canonical_id"], it["sha256"], self.provider.name, vec)
                        vectors_updated += 1
            finally:
                vstore.close()

        return {
            "skills_indexed": len(discovered),
            "cards_written": cards_written,
            "cards_removed": 0,
            "cards_preserved": cards_preserved,
            "scan_complete": True,
            "source_errors": [],
            "vectors_updated": vectors_updated,
            "provider": self.provider.name,
        }

    def search(
        self,
        query: str,
        *,
        client: str = "generic",
        scope: Literal["task", "plan"] = "task",
        requested: list[str] | None = None,
        excluded: list[str] | None = None,
        fusion: Literal["rrf", "weighted_linear"] = "rrf",
        top_k: int | None = None,
    ) -> dict:
        self._refresh_config()
        policy = self._source_policy()
        limit = top_k if top_k is not None else (3 if scope == "task" else 5)
        excluded_set = {x.casefold() for x in (excluded or [])}
        requested_set = {x.casefold() for x in (requested or [])}

        def matches(values: set[str], cid: str, name: str) -> bool:
            return cid.casefold() in values or name.casefold() in values or _slugify(name) in values

        if not self.paths.retrieval_db.is_file():
            return {
                "query": query,
                "client": client,
                "scope": scope,
                "retrieval_mode": "degraded_lexical",
                "abstained": True,
                "memory_applied": False,
                "items": [],
            }

        conn = sqlite3.connect(self.paths.retrieval_db, timeout=30)
        conn.row_factory = sqlite3.Row
        try:
            self._ensure_fts(conn)
            all_rows = {
                row["canonical_id"]: dict(row)
                for row in conn.execute("SELECT canonical_id, name, description, sha256, tier, source_path FROM cap_fts").fetchall()
            }
            state_table = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='source_scan_state'"
            ).fetchone()
            source_states = dict(conn.execute("SELECT root, state FROM source_scan_state").fetchall()) if state_table else {}
            for cid, meta in list(all_rows.items()):
                state = policy.status(meta["source_path"], source_states=source_states)
                if state in {"revoked", "unsafe"} or matches(excluded_set, cid, meta["name"]):
                    del all_rows[cid]
                else:
                    meta["availability"] = state
            tokens = [t for t in re.findall(r"[a-zA-Z0-9]{2,}", query.casefold())]
            lexical_scores: dict[str, float] = {}
            if tokens:
                fts_q = " OR ".join(f'"{t}"' for t in tokens)
                rows = conn.execute(
                    "SELECT canonical_id, bm25(cap_fts, 10.0, 4.0, 1.0) AS rank_score FROM cap_fts WHERE cap_fts MATCH ? ORDER BY rank_score, canonical_id",
                    (fts_q,),
                )
                for row in rows:
                    if row["canonical_id"] in all_rows:
                        lexical_scores[row["canonical_id"]] = max(1e-12, -float(row["rank_score"]))
                    if len(lexical_scores) >= 50:
                        break
                # Normalize without flattening scores for common terms.
                if lexical_scores:
                    best = max(lexical_scores.values())
                    lexical_scores = {cid: score / best for cid, score in lexical_scores.items()}
        finally:
            conn.close()

        # Explicit requested skills get priority lexical boost unless excluded
        for cid, meta in all_rows.items():
            if matches(requested_set, cid, meta["name"]):
                lexical_scores[cid] = lexical_scores.get(cid, 0.0) + 100.0

        eligible_ids = {cid for cid, meta in all_rows.items() if meta["availability"] == "available"}
        vstore = VectorStore(self.paths.vectors_db) if eligible_ids and self._semantic_available() and self.paths.vectors_db.is_file() else None
        try:
            retriever = HybridRetriever(vector_store=vstore, provider=self.provider)
            ranked = retriever.rank(
                query=query,
                lexical_scores=lexical_scores,
                fusion=fusion,
                top_k=max(limit * 3, 10),
                abstention_min_score=0.001,
                eligible_ids=eligible_ids,
            )
        finally:
            if vstore is not None:
                vstore.close()

        # Filter exclusions & apply SHA-256 validated memory boost
        enriched: list[dict] = []
        memory_applied = False
        for item in ranked["items"]:
            cid = item["canonical_id"]
            meta = all_rows.get(cid)
            if meta is None:
                continue
            mem_boost = (self.memory.effective_score(cid, query=query, current_sha256=meta["sha256"])
                         if meta["availability"] == "available" else 0.0)
            if mem_boost != 0.0:
                memory_applied = True
            final_score = round(item["score"] + mem_boost, 6)
            enriched.append(
                {
                    "canonical_id": cid,
                    "name": meta["name"],
                    "description": meta["description"],
                    "tier": meta["tier"],
                    "sha256": meta["sha256"],
                    "availability": meta["availability"],
                    "usable": meta["availability"] == "available",
                    "score": final_score,
                    "memory_boost": mem_boost,
                    "reason": item["reason"],
                }
            )
        enriched.sort(key=lambda x: (x["score"], x["name"]), reverse=True)
        final_items = enriched[:limit]

        return {
            "query": query,
            "client": client,
            "scope": scope,
            "retrieval_mode": ranked["retrieval_mode"],
            "provider": ranked["provider"],
            "abstained": len(final_items) == 0,
            "memory_applied": memory_applied,
            "items": final_items,
        }

    def record_event(
        self,
        canonical_id: str,
        *,
        event: MemoryEventType,
        query: str,
        content_sha256: str,
        note: str | None = None,
    ) -> dict:
        return self.memory.record(
            canonical_id,
            event=event,
            query=query,
            content_sha256=content_sha256,
            note=note,
        )

    def ingest_document(self, src_path: Path) -> dict:
        return DocumentIngestion(self.paths).ingest(Path(src_path))

    def ingestion_status(self) -> dict:
        return DocumentIngestion(self.paths).status()

    def reconcile_ingestion(self) -> dict:
        return DocumentIngestion(self.paths).reconcile()

    def doctor(self, *, home: Path | None = None) -> dict:
        lint = lint_vault(self.paths)
        runtimes = [rt.name for rt in detect_all_runtimes(home)]
        available_providers = [
            p.name
            for p in (LocalHashEmbedProvider(), FastEmbedProvider(), OllamaProvider())
            if p.is_available()
        ]
        return {
            "status": "ok",
            "instance": str(self.paths.root),
            "lint": lint,
            "ingestion": self.ingestion_status(),
            "runtimes_detected": runtimes,
            "semantic_provider_active": self.provider.name,
            "semantic_providers_available": available_providers,
        }
