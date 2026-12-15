from __future__ import annotations

import hashlib
import json
import re
import shutil
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

from capwiki.adapters import detect_all_runtimes
from capwiki.config.paths import InstancePaths
from capwiki.config.settings import CapWikiConfig, SourceRoot
from capwiki.core.registry import Registry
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
        self.config = config or CapWikiConfig.load(self.paths.config_file)
        self.provider = provider or resolve_provider(self.config)
        self.memory = SkillMemoryStore(self.paths.usage_log)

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
        init_obsidian_vault(self.paths)
        active_sources = sources if sources is not None else list(self.config.sources)
        if not active_sources:
            from capwiki.adapters.registry import ALL_ADAPTERS

            base_home = home or Path.home()
            for adapter in ALL_ADAPTERS:
                active_sources.extend(adapter.discover_sources(base_home))

        discovered: dict[str, dict] = {}
        for src in active_sources:
            if not src.enabled:
                continue
            root = Path(src.path).expanduser()
            if not root.is_dir():
                continue
            for skill_md in root.rglob("SKILL.md"):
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

        # Write / update Capability Wiki Markdown cards incrementally
        cards_written = 0
        existing_cards = {p.stem: p for p in self.paths.capabilities_dir.glob("*.md")}
        active_slugs: set[str] = set()
        for cid, item in discovered.items():
            slug = _slugify(item["name"])
            active_slugs.add(slug)
            card_path = self.paths.capabilities_dir / f"{slug}.md"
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
            if not card_path.is_file() or card_path.read_text(encoding="utf-8") != card_text:
                card_path.write_text(card_text, encoding="utf-8")
                cards_written += 1

        # Remove stale capability cards that no longer exist in sources
        cards_removed = 0
        for slug, path in existing_cards.items():
            if slug not in active_slugs:
                path.unlink()
                cards_removed += 1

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
        if self.provider.is_available() and discovered:
            vstore = VectorStore(self.paths.vectors_db)
            try:
                to_embed = [
                    it for it in discovered.values() if vstore.get_sha(it["canonical_id"]) != it["sha256"]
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
            "cards_removed": cards_removed,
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
        limit = top_k if top_k is not None else (3 if scope == "task" else 5)
        excluded_set = {_slugify(x) for x in (excluded or [])}
        requested_set = {_slugify(x) for x in (requested or [])}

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
            tokens = [t for t in re.findall(r"[a-zA-Z0-9]{2,}", query.casefold())]
            lexical_scores: dict[str, float] = {}
            if tokens:
                fts_q = " OR ".join(f'"{t}"' for t in tokens)
                rows = conn.execute(
                    "SELECT canonical_id, bm25(cap_fts, 10.0, 4.0, 1.0) AS rank_score FROM cap_fts WHERE cap_fts MATCH ? LIMIT 50",
                    (fts_q,),
                ).fetchall()
                for row in rows:
                    lexical_scores[row["canonical_id"]] = max(0.01, -float(row["rank_score"]))
        finally:
            conn.close()

        # Explicit requested skills get priority lexical boost unless excluded
        for cid, meta in all_rows.items():
            slug = _slugify(meta["name"])
            if slug in excluded_set or cid in excluded_set:
                lexical_scores.pop(cid, None)
                continue
            if slug in requested_set or cid in requested_set:
                lexical_scores[cid] = lexical_scores.get(cid, 0.0) + 100.0

        vstore = VectorStore(self.paths.vectors_db) if self.provider.is_available() and self.paths.vectors_db.is_file() else None
        try:
            retriever = HybridRetriever(vector_store=vstore, provider=self.provider)
            ranked = retriever.rank(
                query=query,
                lexical_scores=lexical_scores,
                fusion=fusion,
                top_k=max(limit * 3, 10),
                abstention_min_score=0.001,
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
            slug = _slugify(meta["name"])
            if slug in excluded_set or cid in excluded_set:
                continue
            mem_boost = self.memory.effective_score(cid, query=query, current_sha256=meta["sha256"])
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
        """LLM Wiki ingestion: copy source to raw/, write structured card in wiki/sources/, append log."""
        init_obsidian_vault(self.paths)
        src_path = Path(src_path)
        raw_bytes = src_path.read_bytes()
        sha = _sha256_bytes(raw_bytes)
        raw_dest = self.paths.raw_dir / src_path.name
        shutil.copy2(src_path, raw_dest)

        sources_dir = self.paths.wiki_dir / "sources"
        sources_dir.mkdir(parents=True, exist_ok=True)
        slug = _slugify(src_path.stem)
        card = sources_dir / f"{slug}.md"
        text = raw_bytes.decode("utf-8", errors="replace")
        preview = " ".join(line.strip() for line in text.splitlines()[:5] if line.strip())[:300]
        card.write_text(
            f"---\nsource_file: {json.dumps(src_path.name)}\nprovenance: extracted\ncontent_sha256: {json.dumps(sha)}\n---\n\n# {src_path.stem}\n\n{preview}\n",
            encoding="utf-8",
        )
        stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        with (self.paths.wiki_dir / "log.md").open("a", encoding="utf-8") as fh:
            fh.write(f"- [{stamp}] Ingested [[{slug}]] (sha256:{sha[:12]})\n")
        return {"raw_path": str(raw_dest), "wiki_card": str(card), "sha256": sha}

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
            "runtimes_detected": runtimes,
            "semantic_provider_active": self.provider.name,
            "semantic_providers_available": available_providers,
        }
