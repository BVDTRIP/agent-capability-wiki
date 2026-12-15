from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Literal

from capwiki.adapters import detect_all_runtimes
from capwiki.config.paths import InstancePaths
from capwiki.config.settings import CapWikiConfig, SourceRoot
from capwiki.core.document_ingestion import DocumentIngestion
from capwiki.core.phase0_binding import current_revision
from capwiki.core.inventory import configured_sources, ensure_fresh_inventory
from capwiki.core.phase0_batch import process_batch_curate, sync_incremental
from capwiki.core.source_policy import SourcePolicy, absolute_path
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


def resolve_provider(cfg: CapWikiConfig) -> SemanticProvider:
    p = cfg.semantic.provider
    if p == "local_hash":
        return LocalHashEmbedProvider()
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
        self.memory = SkillMemoryStore.for_instance(self.paths)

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

    def _embedding_identity(self) -> str:
        endpoint = getattr(self.provider, "endpoint", "")
        return json.dumps({
            "schema": 1,
            "provider": self.provider.name,
            "model": getattr(self.provider, "model", None),
            "dimension": getattr(self.provider, "dim", None),
            "endpoint": hashlib.sha256(endpoint.encode("utf-8")).hexdigest(),
        }, sort_keys=True)

    def _source_policy(self) -> SourcePolicy:
        sources = self.config.sources
        if not self.paths.config_file.exists() and self._source_override is not None:
            sources = self._source_override
        return SourcePolicy([src for src in sources if src.tier != 'catalog'], self.config.exclusions, allow_authorized_links=True)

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
        states = []
        errors = []
        config = self.config
        if sources is not None and not self.paths.config_file.exists():
            config = config.model_copy(update={"sources": active_sources})
        try:
            roots, catalogs, _ = configured_sources(self.paths.root, config=config)
            if sources is not None and self.paths.config_file.exists():
                selected = {absolute_path(src.path) for src in active_sources if src.enabled}
                if selected != {path for _, path in (*roots, *catalogs)}:
                    return {
                        "scan_complete": False, "source_errors": [{"error": "subset_would_replace_inventory"}],
                        "skills_indexed": 0, "cards_written": 0, "cards_removed": 0,
                        "vectors_updated": 0, "provider": self.provider.name,
                    }
            ensure_fresh_inventory(self.paths.root, roots=roots, catalogs=catalogs, force=True, config=config)
            sync_incremental(self.paths.root)
            inventory = json.loads((self.paths.root / "output/phase0-canonical-inventory.json").read_text(encoding="utf-8"))
            for item in inventory["items"]:
                if item["kind"] != "skill":
                    continue
                path = Path(item["source_path"])
                if policy.status(path) != "available":
                    raise OSError("canonical source became unavailable")
                content_bytes = path.read_bytes()
                if hashlib.sha256(content_bytes).hexdigest() != item["digest"]:
                    raise OSError("canonical source changed")
                src = next((src for src in config.sources if absolute_path(src.path) == policy.matching_root(path)), None)
                content = content_bytes.decode("utf-8-sig", errors="replace")
                discovered[item["canonical_id"]] = {
                    "canonical_id": item["canonical_id"],
                    "name": item["name"],
                    "description": item["description"],
                    "body": content[:4000],
                    "content": content,
                    "sha256": item["digest"],
                    "tier": src.tier if src else "cold",
                    "source_path": str(path),
                }
        except (OSError, RuntimeError) as exc:
            errors.append({"source": "original_inventory", "error": type(exc).__name__})
        for src in active_sources:
            if src.tier == "catalog":
                continue
            root = absolute_path(src.path)
            state = "disabled" if not src.enabled or policy.matching_root(root) is None else policy.root_status(root)
            if errors and state == "available":
                state = "unavailable"
            states.append((str(root), src.name, state, errors[0]["error"] if errors else None))
        self._save_source_states(states)
        if errors:
            return {"scan_complete": False, "source_errors": errors, "skills_indexed": 0,
                    "cards_written": 0, "cards_removed": 0, "vectors_updated": 0,
                    "provider": self.provider.name}
        cards_written = cards_preserved = 0
        while True:
            self._refresh_config()
            batch = process_batch_curate(
                self.paths.root, skill_snapshot=discovered, source_policy=self._source_policy()
            )
            cards_written += batch["cards_written"]
            cards_preserved += batch["cards_preserved"]
            if batch["failed"]:
                return {"scan_complete": False, "source_errors": batch["failures"],
                        "skills_indexed": 0, "cards_written": cards_written, "cards_removed": 0,
                        "vectors_updated": 0, "provider": self.provider.name}
            if not batch["remaining"] or not batch["claimed"]:
                break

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
        embeddings = "unavailable"
        if authorized and self._semantic_available():
            vstore = VectorStore(self.paths.vectors_db)
            try:
                model_identity = self._embedding_identity()
                existing = vstore.identities()
                to_embed = [
                    it for it in authorized
                    if existing.get(it["canonical_id"]) != (it["sha256"], model_identity)
                ]
                if to_embed:
                    vecs = self.provider.embed([f"{it['name']} {it['description']} {it['body'][:500]}" for it in to_embed])
                    dimensions = {len(vector) for vector in vecs}
                    expected_dim = getattr(self.provider, "dim", None)
                    if (len(vecs) != len(to_embed) or len(dimensions) != 1
                            or (expected_dim is not None and dimensions != {expected_dim})):
                        raise ValueError("Embedding response does not match the authorized batch")
                    vstore.upsert_many([
                        (it["canonical_id"], it["sha256"], model_identity, vec)
                        for it, vec in zip(to_embed, vecs)
                    ])
                    vectors_updated = len(to_embed)
                embeddings = "ready"
            except (OSError, ValueError, RuntimeError, TypeError, KeyError):
                embeddings = "failed"
            finally:
                vstore.close()

        from capwiki.core.skill_graph import build_skill_graph
        from capwiki.semantic.overlay import build_semantic_overlay

        skill_list = authorized
        enrichment = self.config.enrichment
        overlay = build_semantic_overlay(
            skill_list,
            overlay_path=self.paths.overlay_file,
            cache_path=self.paths.overlay_cache_file,
            enrich_provider=enrichment.provider,
            remote_consent_granted=enrichment.remote_consent_granted,
            endpoint=enrichment.endpoint,
            model=enrichment.model,
            api_key_env=enrichment.api_key_env,
            vertex_project=enrichment.vertex_project,
            vertex_location=enrichment.vertex_location,
        )
        graph = build_skill_graph(
            skill_list,
            overlay=overlay,
            overlay_path=self.paths.overlay_file,
            graph_path=self.paths.skill_graph_file,
            report_path=self.paths.graph_report_file,
            graphify_path=self.paths.graphify_file,
        )

        return {
            "skills_indexed": len(discovered),
            "cards_written": cards_written,
            "cards_removed": 0,
            "cards_preserved": cards_preserved,
            "scan_complete": True,
            "source_errors": [],
            "vectors_updated": vectors_updated,
            "embedding_status": embeddings,
            "overlay_skills": overlay["skills_count"],
            "graph_nodes": graph["nodes_count"],
            "graph_edges": graph["edges_count"],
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
        revisions = {
            cid: all_rows[cid]["sha256"] for cid in eligible_ids
            if current_revision(all_rows[cid]["source_path"], all_rows[cid]["sha256"])
        } if vstore is not None else None
        try:
            retriever = HybridRetriever(vector_store=vstore, provider=self.provider)
            ranked = retriever.rank(
                query=query,
                lexical_scores=lexical_scores,
                fusion=fusion,
                top_k=max(limit * 3, 10),
                abstention_min_score=0.001,
                eligible_ids=eligible_ids,
                model=self._embedding_identity(),
                revisions=revisions,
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
                         if meta["availability"] == "available"
                         and current_revision(meta["source_path"], meta["sha256"]) else 0.0)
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
        content_sha256: str | None,
        note: str | None = None,
        tier: str = "unknown",
        outcome: str | None = None,
    ) -> dict:
        from typing import get_args
        from capwiki.core.inventory import open_inventory
        from capwiki.core.retrieval import verified_skill_binding
        from capwiki.core.wiki_index import WikiIndex

        if event not in get_args(MemoryEventType):
            raise ValueError(f"Unsupported lifecycle event: {event!r}")
        self._refresh_config()
        if (not self.config.telemetry_enabled
                or os.environ.get("CAPABILITY_WIKI_NO_TELEMETRY", "").strip().lower() in {"1", "true", "yes"}):
            return {"skipped": True, "reason": "telemetry_disabled"}
        config = self.config
        if self._source_override is not None and not self.paths.config_file.is_file():
            config = config.model_copy(update={"sources": self._source_override})
        if not (self.paths.root / "output/phase0-canonical-inventory.json").is_file():
            return {"skipped": True, "reason": "skill_not_verified"}
        with closing(open_inventory(self.paths.root, config=config)) as reg, closing(WikiIndex(self.paths.root, reg)) as index:
            index.ensure()
            match = verified_skill_binding(reg, index, canonical_id)
            if not match:
                return {"skipped": True, "reason": "skill_not_verified"}
            if content_sha256 is not None and content_sha256 != match["digest"]:
                return {"skipped": True, "reason": "revision_mismatch"}
            return self.memory.record(
                match["canonical_id"], event=event, query=query,
                content_sha256=match["digest"], note=note, tier=tier, outcome=outcome,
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
