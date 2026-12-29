from __future__ import annotations

import hashlib
import json
import os
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Literal

from capwiki.adapters import detect_all_runtimes
from capwiki.config.paths import InstancePaths
from capwiki.config.settings import CapWikiConfig, SourceRoot
from capwiki.core.document_ingestion import DocumentIngestion
from capwiki.core.inventory import configured_sources, ensure_fresh_inventory
from capwiki.core.phase0_batch import get_status, process_batch_curate, sync_incremental
from capwiki.core.source_policy import SourcePolicy, absolute_path
from capwiki.memory.store import MemoryEventType, SkillMemoryStore
from capwiki.obsidian.lint import lint_vault
from capwiki.obsidian.vault import init_obsidian_vault
from capwiki.semantic.providers import (
    FastEmbedProvider,
    LexicalOnlyProvider,
    LocalHashEmbedProvider,
    OllamaProvider,
    OpenAICompatProvider,
    SemanticProvider,
)
from capwiki.semantic.vector_store import VectorStore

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

        queue = get_status(self.paths.root / "output/phase0-queue.sqlite")
        if queue["in_progress"] or queue["pending"] or queue["pending_update"] or queue["failed"]:
            return {"scan_complete": False,
                    "source_errors": [{"error": "incomplete_curation_queue", "active_batches": queue["active_batches"]}],
                    "skills_indexed": 0, "cards_written": cards_written, "cards_removed": 0,
                    "vectors_updated": 0, "provider": self.provider.name}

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

    def _active_config(self):
        if self._source_override is not None and not self.paths.config_file.is_file():
            return self.config.model_copy(update={"sources": self._source_override})
        return self.config

    def route_discovery(self, query: str, *, client="generic", requested=None, excluded=None,
                        fusion="rrf", limit=3, context="", dedup=True):
        """Use the original structured router, with revision-bound ranking as an extension."""
        from capwiki.core.client_inventory import (
            load_antigravity_catalog,
            load_claude_code_catalog,
            load_codex_catalog,
            load_opencode_catalog,
        )
        from capwiki.core.inventory import open_inventory
        from capwiki.core.retrieval import VerifiedRanking, excluded_requests, route
        from capwiki.core.wiki_index import WikiIndex

        self._refresh_config()
        excluded = list(dict.fromkeys([*(excluded or []), *excluded_requests(query)]))
        result = {"requested": [], "excluded": excluded, "recommendations": [], "diagnostics": [],
                  "retrieval_mode": "degraded_lexical", "semantic_status": "unavailable", "provider": self.provider.name}
        inventory = self.paths.root / "output/inventory.sqlite"
        canonical = self.paths.root / "output/phase0-canonical-inventory.json"
        if not (inventory.is_file() and canonical.is_file()):
            if self.paths.retrieval_db.is_file():
                result["diagnostics"].append({"status": "CANONICAL_INVENTORY_UNAVAILABLE", "reason": "sync_or_migration_required"})
            return result
        norm_client = str(client or "generic").strip().lower().replace("_", "-")
        if norm_client == "codex":
            catalog = load_codex_catalog(Path.home() / ".codex/config.toml")
        elif norm_client == "antigravity":
            catalog = load_antigravity_catalog()
        elif norm_client == "opencode":
            catalog = load_opencode_catalog()
        elif norm_client == "claude-code":
            catalog = load_claude_code_catalog()
        else:
            catalog = None
        vectors = None
        vector_failure = None
        try:
            if self.paths.vectors_db.is_file() and self._semantic_available():
                vectors = VectorStore(self.paths.vectors_db)
        except (OSError, sqlite3.Error) as exc:
            vector_failure = f"failed:{type(exc).__name__}"
        try:
            ranker = VerifiedRanking(query=query, provider=self.provider, vectors=vectors,
                                     model=self._embedding_identity(), memory=self.memory, fusion=fusion, context=context)
            with closing(open_inventory(self.paths.root, config=self._active_config())) as reg, closing(WikiIndex(self.paths.root, reg, catalog)) as index:
                index.ensure()
                raw = route(reg, self.paths.capabilities_dir, query, explicit_names=requested,
                            limit=limit, excluded_names=excluded, client_catalog=catalog,
                            wiki_index=index, rank_candidates=ranker, context=context, dedup=dedup,
                            vault=self.paths.root, client=norm_client)
            return {**raw, "retrieval_mode": ranker.mode, "semantic_status": vector_failure or ranker.semantic_status,
                    "provider": self.provider.name}
        finally:
            if vectors is not None:
                vectors.close()

    def _unavailable_snapshots(self, query, requested, excluded, limit):
        """Last-known metadata only, never a competing loadable retrieval backend."""
        from capwiki.core.inventory import saved_source_states
        from capwiki.core.retrieval import _content_terms
        from capwiki.core.registry import normalized

        if limit <= 0 or not self.paths.retrieval_db.is_file():
            return []
        words = _content_terms(query)
        excluded = {normalized(x) for x in excluded}
        requested = {normalized(x) for x in requested}
        policy = self._source_policy()
        source_states = saved_source_states(self.paths.root)
        items = []
        with closing(sqlite3.connect(self.paths.retrieval_db, timeout=30)) as conn:
            conn.row_factory = sqlite3.Row
            if not conn.execute("SELECT 1 FROM sqlite_master WHERE name='cap_fts'").fetchone():
                return []
            rows = {}
            if words:
                expression = " OR ".join(f'"{word}"' for word in words)
                rows = {r["canonical_id"]: dict(r) for r in conn.execute(
                    "SELECT *, bm25(cap_fts, 10.0, 4.0, 1.0) AS rank FROM cap_fts WHERE cap_fts MATCH ? ORDER BY rank, canonical_id", (expression,))}
            if requested:
                for r in conn.execute("SELECT *, 0.0 AS rank FROM cap_fts"):
                    if {normalized(r["name"]), normalized(r["canonical_id"])} & requested:
                        rows.setdefault(r["canonical_id"], dict(r))
            for meta in rows.values():
                keys = {normalized(meta["name"]), normalized(meta["canonical_id"])}
                if keys & excluded or policy.status(meta["source_path"], source_states=source_states) != "unavailable":
                    continue
                items.append({key: meta[key] for key in ("canonical_id", "name", "description", "tier", "sha256")} |
                             {"availability": "unavailable", "usable": False, "score": max(0.0, -meta["rank"]),
                              "memory_boost": 0.0, "reason": "last_known_unavailable"})
                if len(items) >= limit:
                    break
        return items

    def _skill_projection(self, match, *, score, boost=0.0, reason):
        root = self._source_policy().matching_root(Path(match["path"]))
        source = next((src for src in self._active_config().sources if absolute_path(src.path) == root), None)
        return {"canonical_id": match["canonical_id"], "name": match["name"],
                "description": match["description"], "sha256": match["digest"],
                "tier": source.tier if source else "cold", "availability": "available", "usable": True,
                "score": score, "memory_boost": boost, "reason": reason}

    def search(
        self, query: str, *, client: str = "generic", scope: Literal["task", "plan"] = "task",
        requested: list[str] | None = None, excluded: list[str] | None = None,
        fusion: Literal["rrf", "weighted_linear"] = "rrf", top_k: int | None = None, context: str = "",
    ) -> dict:
        limit = top_k if top_k is not None else (3 if scope == "task" else 5)
        raw = self.route_discovery(query, client=client, requested=requested, excluded=excluded,
                                   fusion=fusion, limit=limit, context=context)
        items = []
        seen = set()
        for request in raw["requested"]:
            matches = request.get("matches", [])
            if "kind" not in request and request["status"] == "FOUND" and len(matches) == 1 and matches[0].get("canonical_id"):
                match = matches[0]
                if match["canonical_id"] not in seen:
                    seen.add(match["canonical_id"])
                    items.append(self._skill_projection(match, score=100.0, reason="explicit_verified"))
        explicit_names = {item["name"].casefold() for item in items}
        for candidate in raw["recommendations"]:
            resolution = candidate.get("resolution") or {}
            matches = resolution.get("matches", [])
            if (candidate.get("kind") != "skill" or resolution.get("status") != "FOUND"
                    or len(matches) != 1 or candidate["canonical_id"] in seen
                    or candidate["name"].casefold() in explicit_names):
                continue
            seen.add(candidate["canonical_id"])
            items.append(self._skill_projection(matches[0], score=candidate["ranking_score"],
                                                 boost=candidate["memory_boost"], reason=candidate.get("reason") or candidate["ranking_reason"]))
            items[-1]["ranking_reason"] = candidate["ranking_reason"]
            items[-1]["matched_domain"] = candidate.get("matched_domain")
        items = items[:limit]
        # Preserve unavailable-source diagnostics, but never let them outrank or load as active skills.
        items.extend(self._unavailable_snapshots(query, requested or [], raw["excluded"], limit - len(items)))
        return {"query": query, "client": client, "scope": scope, "retrieval_mode": raw["retrieval_mode"],
                "provider": raw["provider"], "semantic_status": raw["semantic_status"], "abstained": not items,
                "memory_applied": any(i["memory_boost"] != 0.0 for i in items), "items": items,
                "requested": raw["requested"], "excluded": raw["excluded"], "diagnostics": raw["diagnostics"],
                **({"workflow": raw["workflow"]} if scope == "plan" and "workflow" in raw else {})}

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
        config = self._active_config()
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
            "curation_queue": get_status(self.paths.root / "output/phase0-queue.sqlite"),
            "runtimes_detected": runtimes,
            "semantic_provider_active": self.provider.name,
            "semantic_providers_available": available_providers,
        }
