import json
import re
import sqlite3
import threading
from collections import defaultdict
from contextlib import closing
from pathlib import Path

from capwiki.config.paths import InstancePaths
from capwiki.core.client_inventory import resolve_resource
from capwiki.core.context_reranker import (
    build_semantic_profile,
    classify_task_context,
    rerank_candidates,
)
from capwiki.core.inventory import ROOTS
from capwiki.core.source_policy_superpowers import excluded_record
from capwiki.core.phase0_binding import CanonicalInventory, current_revision
from capwiki.core.phase0_inventory import CLIENT_TABLES, _norm_key, client_revision
from capwiki.core.phase0_schema import _parse_frontmatter
from capwiki.core.registry import _is_within_authorized, configure_sqlite_connection, normalized
from capwiki.core.unified_store import UnifiedStore

AREAS = {
    "entities": None,
    "concepts/domains": "domain",
    "concepts/families": "family",
    "concepts/workflows": "workflow",
    "comparisons": "comparison",
    "synthesis": "synthesis",
}

SCHEMA_VERSION = "v3-porter-contextual-source-policy"
SEARCH_COLUMNS = ("name", "aliases", "summary", "when_to_use", "domains", "capabilities", "body", "carbon", "graph")
SEARCH_DDL = (
    "CREATE VIRTUAL TABLE IF NOT EXISTS search USING fts5("
    "name, aliases, summary, when_to_use, domains, capabilities, body, carbon, graph, "
    "tokenize = 'porter unicode61 remove_diacritics 2')"
)

GRAPH_BOOST_EDGE_WEIGHTS: dict[str, float] = {
    "requires": 1.0,
    "workflow_next": 1.0,
    "belongs_to_plugin": 0.85,
    "subrouter_child": 0.85,
    "complementary": 0.75,
    "requires_mcp_tool": 0.75,
    "graph_neighbor": 0.45,
}
GRAPH_BOOST_MAX_RATIO = 0.15
GRAPH_BOOST_BASE_RATIO = 0.05
GRAPH_BOOST_RANK_DECAY: tuple[float, ...] = (1.0, 0.4, 0.2)
GRAPH_BOOST_ANCHOR_COUNT = len(GRAPH_BOOST_RANK_DECAY)


def _sanitize_fts_terms(words):
    return list(dict.fromkeys(
        token for word in words if isinstance(word, str)
        for token in re.findall(r"[^\W_]+", word.casefold()) if len(token) >= 2
    ))


def stamp(path):
    stat = path.stat()
    return f"{stat.st_size}:{stat.st_mtime_ns}"


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8-sig")) if path.is_file() else {}


def terms(*values):
    return " ".join(
        text for value in values for text in (value if isinstance(value, list) else [value])
        if isinstance(text, str)
    )


class WikiIndex:
    def __init__(self, vault, registry, catalog=None, overlay_path=None):
        self.vault = Path(vault)
        self.wiki = self.vault / "wiki"
        self.wiki_base = self.vault.resolve() / "wiki"
        self.output = self.vault / "output"
        self.registry = registry
        self.client_sources = {}
        self.catalog = catalog
        layout = InstancePaths(self.vault)
        self.overlay_path = Path(overlay_path) if overlay_path is not None else layout.overlay_file
        if overlay_path is None and not self.overlay_path.is_file():
            self.overlay_path = self.output / "active-skill-semantic-overlay.json"
        self.allow_legacy_overlay = overlay_path is not None or self.overlay_path.parent == self.output
        self.graph_path = layout.skill_graph_file
        self.inventory_path = self.output / "phase0-canonical-inventory.json"
        self.inventory_stamp = stamp(self.inventory_path) if self.inventory_path.is_file() else None
        self.inventory = CanonicalInventory(self.inventory_path)
        if registry.policy is not None:
            self.bases = [base.resolve() for source, base in registry.policy.roots
                          if source.enabled and registry.policy.root_status(base) == "available"]
        else:
            bases = getattr(registry, "_authorized_bases", None)
            self.bases = bases if bases is not None else [base.resolve() for _, base in ROOTS]
        self._graph_store_lock = threading.Lock()
        self._graph_stores: dict[int, tuple[tuple, UnifiedStore]] = {}
        self.db = configure_sqlite_connection(
            sqlite3.connect(self.output / "phase0-retrieval.sqlite", timeout=30.0)
        )
        self.db.row_factory = sqlite3.Row
        self.db.executescript(f"""
            CREATE TABLE IF NOT EXISTS pages (
                id INTEGER PRIMARY KEY, path TEXT UNIQUE, stamp TEXT NOT NULL,
                canonical_id TEXT NOT NULL, kind TEXT NOT NULL, metadata TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS pages_canonical ON pages(canonical_id);
            CREATE TABLE IF NOT EXISTS aliases (
                alias TEXT NOT NULL, id INTEGER NOT NULL, PRIMARY KEY(alias,id)
            );
            CREATE INDEX IF NOT EXISTS aliases_page ON aliases(id);
            CREATE TABLE IF NOT EXISTS state (generation TEXT NOT NULL);
            {SEARCH_DDL};
        """)
        self._ensure_search_schema()

    def _ensure_search_schema(self):
        def current():
            columns = tuple(row[1] for row in self.db.execute("PRAGMA table_info(search)"))
            ddl = self.db.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='search'").fetchone()
            return columns == SEARCH_COLUMNS and ddl and "porter" in ddl[0].casefold()

        if current():
            return
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            if not current():
                self.db.execute("DROP TABLE IF EXISTS search")
                self.db.execute("DELETE FROM aliases")
                self.db.execute("DELETE FROM pages")
                self.db.execute("DELETE FROM state")
                self.db.execute(SEARCH_DDL)

    @staticmethod
    def _capwiki_db_stamp(db_path: Path):
        try:
            st = db_path.stat()
        except OSError:
            return None
        wal_path = Path(f"{db_path}-wal")
        try:
            wst = wal_path.stat()
            wal_stamp = (wst.st_size, wst.st_mtime_ns)
        except OSError:
            wal_stamp = None
        return (st.st_size, st.st_mtime_ns, wal_stamp)

    def _evict_unified_store(self, tid: int | None = None) -> None:
        with self._graph_store_lock:
            if tid is None:
                entries = list(self._graph_stores.values())
                self._graph_stores.clear()
            else:
                entry = self._graph_stores.pop(tid, None)
                entries = [entry] if entry is not None else []
        for _, store in entries:
            try:
                store.close()
            except Exception:
                pass

    def _get_unified_store(self) -> UnifiedStore | None:
        """Lazily open a stamp-validated thread-local UnifiedStore on `<vault>/output/capwiki.sqlite`."""
        db_path = self.output / "capwiki.sqlite"
        tid = threading.get_ident()
        db_stamp = self._capwiki_db_stamp(db_path)
        if db_stamp is None:
            self._evict_unified_store(tid)
            return None
        stale_store: UnifiedStore | None = None
        with self._graph_store_lock:
            cached = self._graph_stores.get(tid)
            if cached is not None:
                if cached[0] == db_stamp:
                    return cached[1]
                stale_store = cached[1]
                self._graph_stores.pop(tid, None)
        if stale_store is not None:
            try:
                stale_store.close()
            except Exception:
                pass
        store = UnifiedStore(db_path, read_only=True)
        if not store.exists():
            return None
        with self._graph_store_lock:
            self._graph_stores[tid] = (db_stamp, store)
        return store

    def close(self):
        self._evict_unified_store()
        self.db.close()

    def _generation(self):
        stamps = [
            stamp(self.output / name) if (self.output / name).is_file() else None
            for name in ("phase0-canonical-inventory.json", "phase0-carbon-reconciliation.json",
                         "carbon-semantic-index.json")
        ]
        stamps.extend(stamp(path) if path.is_file() else None for path in (self.overlay_path, self.graph_path))
        stamps.append(SCHEMA_VERSION)
        return json.dumps(stamps)

    def ensure(self):
        row = self.db.execute("SELECT generation FROM state").fetchone()
        if row is None or row["generation"] != self._generation():
            self.refresh()

    def refresh(self):
        self._evict_unified_store()
        generation = self._generation()
        if json.loads(generation)[0] != self.inventory_stamp:
            raise RuntimeError("Canonical inventory changed before indexing")
        raw = read_json(self.output / "carbon-semantic-index.json")
        reconciled = read_json(self.output / "phase0-carbon-reconciliation.json").get("matched_valid", {})
        overlay_by_id = {}
        legacy_overlay = {}
        targets = defaultdict(list)
        for cid, item in self.inventory.items.items():
            targets[item["key"]].append(cid)
        for record in read_json(self.overlay_path).get("skills", []):
            if not isinstance(record, dict):
                continue
            cid = record.get("canonical_skill_id")
            if isinstance(cid, str):
                item = self.inventory.items.get(cid)
                if item and record.get("sha256") == item["digest"]:
                    overlay_by_id[cid] = record
            elif self.allow_legacy_overlay and isinstance(record.get("name"), str):
                key = normalized(record["name"])
                if len(targets[key]) == 1:
                    legacy_overlay[targets[key][0]] = record

        graph = read_json(self.graph_path)
        graph_nodes = {
            node["id"] for node in graph.get("nodes", [])
            if node["id"] in self.inventory.items
            and node.get("source_revision") == self.inventory.items[node["id"]]["digest"]
        }
        graph_neighbors = defaultdict(set)
        for edge in graph.get("edges", []):
            source, target = edge["source"], edge["target"]
            if source in graph_nodes and target in graph_nodes and source != target:
                graph_neighbors[source].add(target)
                graph_neighbors[target].add(source)
        diagnostics = []
        changed = 0
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            prior = self.db.execute("SELECT generation FROM state").fetchone()
            rebuild = prior is None or prior["generation"] != generation
            existing = {row["path"]: row for row in self.db.execute("SELECT id,path,stamp,metadata FROM pages")}
            for area, kind in AREAS.items():
                for path in (self.wiki / area).rglob("*.md"):
                    relative = path.relative_to(self.wiki).as_posix()
                    if not _is_within_authorized(path, [self.wiki_base]):
                        diagnostics.append(relative)
                        continue
                    old = existing.pop(relative, None)
                    revision = stamp(path)
                    if old and old["stamp"] == revision and not rebuild:
                        continue
                    if old and old["stamp"] == revision:
                        fields = json.loads(old["metadata"])
                        body = self.db.execute("SELECT body FROM search WHERE rowid=?", (old["id"],)).fetchone()[0]
                        fields.pop("carbon_evidence", None)
                        fields.pop("semantic_profile", None)
                        fields.pop("base_semantic_profile", None)
                        error = None
                    else:
                        fields, body, error = _parse_frontmatter(path.read_text(encoding="utf-8-sig"))
                    if old:
                        self._delete(old["id"])
                    if error or not isinstance(fields.get("title"), str):
                        diagnostics.append(relative)
                        continue
                    item = self.inventory.match_card(fields) if kind is None else None
                    if kind is None and not item:
                        diagnostics.append(relative)
                        continue
                    cid = item["canonical_id"] if item else relative
                    page_kind = item["kind"] if item else kind
                    evidence = reconciled.get(cid, {})
                    original = raw.get(evidence.get("carbon_key"), {})
                    # Candidate text requires an unambiguous canonical association.
                    trusted_key = item and targets[item["key"]] == [cid]
                    associated = (trusted_key and original.get("source_revision") == item["digest"]
                                  and evidence.get("live_digest") == item["digest"])
                    carbon = terms(*(original.get(key) for key in
                                    ("summary", "capabilities", "when_to_use", "domains", "aliases",
                                     "intents", "prerequisites", "dependencies", "examples"))) if associated else ""
                    neighbors = sorted(graph_neighbors.get(cid, ()))[:12]
                    if associated:
                        for label in original.get("graph_neighbors", []):
                            if not isinstance(label, str):
                                continue
                            ids = [label] if label in self.inventory.items else targets[normalized(label)]
                            if len(ids) == 1 and ids[0] != cid:
                                neighbors.append(ids[0])
                    fields["graph_neighbors"] = sorted(set(neighbors))
                    if associated:
                        fields["carbon_evidence"] = {
                            "index_revision": original.get("source_revision"),
                            "extraction_revision": original.get("original_source_revision"),
                            "semantic_review": "NOT_VERIFIED",
                        }
                    name = fields["title"]
                    aliases = fields.get("aliases")
                    aliases = aliases if isinstance(aliases, list) else []
                    aliases = aliases + (item.get("aliases", []) if item else [])
                    ov = (overlay_by_id.get(cid) or legacy_overlay.get(cid)) if page_kind == "skill" else None
                    fts_aliases = aliases + ([a for a in ov.get("aliases", []) if isinstance(a, str) and a.strip()] if ov else [])
                    if ov:
                        ov_semantic = terms(
                            ov.get("capabilities"), ov.get("when_to_use"),
                            ov.get("domains"), ov.get("actions"), ov.get("objects"),
                        )
                        carbon = terms(carbon, ov_semantic)
                    base_domains = fields.get("domains") if isinstance(fields.get("domains"), list) else []
                    base_profile = build_semantic_profile(
                        name=name, summary=str(fields.get("summary") or ""),
                        domains=base_domains, aliases=aliases,
                        when_to_use=fields.get("when_to_use") or "",
                        when_not_to_use=fields.get("when_not_to_use") or "",
                        capabilities=fields.get("capabilities") or "",
                        source_path=str(item.get("source_path") or "") if item else "",
                    )
                    trusted = original if associated else {}
                    enrichment = ov or {}
                    extra_domains = [d for record in (trusted, enrichment)
                                     for d in (record.get("domains") or []) if isinstance(d, str)
                                     ] if all(isinstance(record.get("domains", []), list) for record in (trusted, enrichment)) else []
                    fields["base_semantic_profile"] = base_profile
                    fields["semantic_profile"] = build_semantic_profile(
                        name=name, summary=str(fields.get("summary") or ""),
                        domains=base_domains + extra_domains, aliases=fts_aliases,
                        when_to_use=terms(fields.get("when_to_use"), trusted.get("when_to_use"),
                                          trusted.get("intents"), enrichment.get("when_to_use"),
                                          enrichment.get("actions"), enrichment.get("objects")),
                        when_not_to_use=terms(fields.get("when_not_to_use"), trusted.get("when_not_to_use"),
                                             enrichment.get("when_not_to_use")),
                        capabilities=terms(fields.get("capabilities"), trusted.get("capabilities"),
                                           enrichment.get("capabilities"), trusted.get("summary")),
                        source_path=str(item.get("source_path") or "") if item else "",
                    )
                    rowid = self.db.execute(
                        "INSERT INTO pages(path,stamp,canonical_id,kind,metadata) VALUES(?,?,?,?,?)",
                        (relative, revision, cid, page_kind, json.dumps(fields, default=str)),
                    ).lastrowid
                    self.db.execute(
                        "INSERT INTO search(rowid,name,aliases,summary,when_to_use,domains,capabilities,body,carbon,graph) "
                        "VALUES(?,?,?,?,?,?,?,?,?,?)", (
                            rowid, name, terms(aliases), terms(fields.get("summary")),
                            terms(fields.get("when_to_use")), terms(base_domains), terms(fields.get("capabilities")),
                            body, terms(carbon, fts_aliases[len(aliases):]),
                            terms(*neighbors, original.get("graph_community") if associated else None),
                        )
                    )
                    if page_kind == "skill":
                        self.db.executemany("INSERT INTO aliases VALUES(?,?)", (
                            (alias, rowid) for alias in {normalized(x) for x in aliases + [name]
                                                         if isinstance(x, str) and x.strip()}
                        ))
                    changed += 1
            for old in existing.values():
                self._delete(old["id"])
            if self._generation() != generation:
                raise RuntimeError("Phase 0 artifacts changed while indexing")
            self.db.execute("DELETE FROM state")
            self.db.execute("INSERT INTO state VALUES(?)", (generation,))
        return {"updated": changed, "removed": len(existing), "invalid_pages": diagnostics}

    def _delete(self, rowid):
        self.db.execute("DELETE FROM aliases WHERE id=?", (rowid,))
        self.db.execute("DELETE FROM search WHERE rowid=?", (rowid,))
        self.db.execute("DELETE FROM pages WHERE id=?", (rowid,))

    def _current_page(self, row):
        page = self.wiki / row["path"]
        try:
            return page if (_is_within_authorized(page, [self.wiki_base])
                            and stamp(page) == row["stamp"]) else None
        except OSError:
            return None

    def _bindings(self, fields):
        return [
            row for row in self.inventory.skill_matches(self.registry, fields)
            if _is_within_authorized(Path(row["path"]), self.bases)
            and _is_within_authorized(Path(fields["source_path"]), self.bases)
            and self.registry.available_path(fields["source_path"])
            and current_revision(row["path"], fields["source_revision"])
        ]

    def __contains__(self, alias):
        return self.db.execute("SELECT 1 FROM aliases WHERE alias=? LIMIT 1", (alias,)).fetchone() is not None

    def get(self, alias, default):
        results = {}
        for row in self.db.execute("""
            SELECT pages.* FROM aliases JOIN pages ON pages.id=aliases.id WHERE alias=?
        """, (alias,)):
            page = self._current_page(row)
            if page:
                for binding in self._bindings(json.loads(row["metadata"])):
                    results[binding["variant_id"]] = {**binding, "alias_source": str(page)}
        return list(results.values()) or default

    def _client_revision_is_current(self, item):
        table = CLIENT_TABLES[item["kind"]]
        clients = {}
        for client in ("antigravity", "codex"):
            path = self.output / f"{client}-client-catalog.json"
            if not path.is_file():
                continue
            revision = stamp(path)
            cached = self.client_sources.get(client)
            if not cached or revision != cached[0]:
                cached = (revision, read_json(path))
                self.client_sources[client] = cached
            matches = [str(value) for name, value in cached[1].get(table, {}).items()
                       if _norm_key(name) == item["key"]]
            if len(matches) > 1:
                return False
            if matches:
                clients[client] = matches[0]
        return bool(clients) and client_revision(item["kind"], item["key"], clients) == item["digest"]

    def evaluate(self, row):
        page = self._current_page(row)
        if page is None:
            return None
        fields = json.loads(row["metadata"])
        if excluded_record(fields):
            return None
        item = self.inventory.match_card(fields) if "canonical_id" in fields else None
        if item and self.db.execute(
            "SELECT count(*) FROM pages WHERE canonical_id=?", (row["canonical_id"],)
        ).fetchone()[0] != 1:
            return None
        result = {
            "name": fields["title"], "kind": row["kind"], "canonical_id": row["canonical_id"],
            "wiki_page": str(page), "knowledge_status": "STRUCTURALLY_VALIDATED",
            "graph_neighbors": fields.get("graph_neighbors", []),
        }
        if item and item["kind"] == "skill":
            bindings = self._bindings(fields)
            if len(bindings) == 1:
                result["knowledge_status"] = "SOURCE_VERIFIED"
                result["resolution"] = {"status": "FOUND", "matches": bindings}
            elif item.get("compliance") == "YAML_MISSING_RECOVERED" and not bindings:
                source = Path(item["source_path"])
                diagnosed = self.registry.db.execute(
                    "SELECT 1 FROM diagnostics WHERE cause='YAML_MISSING' AND path=? LIMIT 1",
                    (str(source),),
                ).fetchone()
                if not diagnosed or not _is_within_authorized(source, self.bases) or not self.registry.available_path(source):
                    return None
                if not current_revision(source, item["digest"]):
                    return None
                result["knowledge_status"] = "SOURCE_VERIFIED"
                result["resolution"] = {"status": "NOT_LOADABLE", "matches": []}
            else:
                return None
        elif item:
            if not self._client_revision_is_current(item):
                return None
            result["knowledge_status"] = "SOURCE_VERIFIED"
            result["resolution"] = resolve_resource(f"{item['kind']}:{item['name']}", self.catalog)
        result["retrieval_status"] = "RETRIEVAL_READY"
        if isinstance(fields.get("semantic_profile"), dict):
            result["semantic_profile"] = fields["semantic_profile"]
            result["base_semantic_profile"] = fields.get("base_semantic_profile", fields["semantic_profile"])
        tier, active = self._candidate_activity(result)
        result["client_tier"] = tier
        result["is_active_in_prompt"] = active
        if fields.get("carbon_evidence"):
            result["carbon_evidence"] = fields["carbon_evidence"]
        return result

    def exact(self, canonical_id):
        rows = self.db.execute("SELECT * FROM pages WHERE canonical_id=?", (canonical_id,)).fetchall()
        return self.evaluate(rows[0]) if len(rows) == 1 else None

    @staticmethod
    def _client_tier(canonical_id, caller_client, path=""):
        cid = canonical_id or ""
        p = str(path or "").casefold()
        if "_cold" in p or "cold-skills" in p:
            return 5
        if caller_client == "antigravity":
            if cid.startswith("skill::antigravity_active/"):
                return 0
            if cid.startswith("skill::antigravity_plugins/"):
                return 1
            if cid.startswith(("skill::antigravity_builtin/", "skill::antigravity_warm/", "skill::antigravity")):
                return 2
            if cid.startswith("skill::shared_warm/"):
                return 3
            if cid.startswith("skill::plugin_cache/"):
                return 4
            if cid.startswith(("skill::cold/", "skill::cold_index/", "skill::cold_mirror/")):
                return 5
            if cid.startswith("skill::awesome_index/"):
                return 6
            if cid.startswith(("skill::codex", "skill::opencode", "skill::claude_code")) or "\\.claude\\" in p:
                return 7
            return 8
        if caller_client == "codex":
            if cid.startswith("skill::codex"):
                return 0
            if cid.startswith("skill::plugin_cache/"):
                return 1
            if cid.startswith("skill::shared_warm/"):
                return 2
            if cid.startswith("skill::antigravity_plugins/"):
                return 3
            if cid.startswith(("skill::cold/", "skill::cold_index/", "skill::cold_mirror/")):
                return 4
            if cid.startswith("skill::awesome_index/"):
                return 5
            if cid.startswith(("skill::antigravity", "skill::opencode", "skill::claude_code")) or "\\.claude\\" in p:
                return 6
            return 7
        if caller_client == "opencode":
            if cid.startswith("skill::opencode") or "\\.config\\opencode\\" in p or "/.config/opencode/" in p:
                return 0
            if cid.startswith("skill::shared_warm/") or ("\\.agents\\skills\\" in p and "cold" not in p) or ("/.agents/skills/" in p and "cold" not in p):
                return 1
            if (
                cid.startswith(("skill::plugin_cache/", "skill::antigravity_plugins/", "skill::antigravity_builtin_plugins/"))
                or "\\.codex\\plugins\\" in p
                or "\\.gemini\\config\\plugins\\" in p
            ):
                return 2
            if cid.startswith(("skill::cold/", "skill::cold_index/", "skill::cold_mirror/")):
                return 5
            if cid.startswith("skill::awesome_index/"):
                return 6
            if (
                cid.startswith(("skill::antigravity", "skill::codex", "skill::claude_code", "skill::builtin"))
                or "\\.gemini\\" in p
                or "\\.codex\\" in p
                or "\\.claude\\" in p
            ):
                return 7
            return 5
        if caller_client == "claude-code":
            if cid.startswith("skill::claude_code") or "\\.claude\\" in p or "/.claude/" in p:
                return 0
            if cid.startswith("skill::shared_warm/") or ("\\.agents\\skills\\" in p and "cold" not in p) or ("/.agents/skills/" in p and "cold" not in p):
                return 1
            if (
                cid.startswith(("skill::plugin_cache/", "skill::antigravity_plugins/", "skill::antigravity_builtin_plugins/"))
                or "\\.codex\\plugins\\" in p
                or "\\.gemini\\config\\plugins\\" in p
            ):
                return 2
            if cid.startswith(("skill::cold/", "skill::cold_index/", "skill::cold_mirror/")):
                return 5
            if cid.startswith("skill::awesome_index/"):
                return 6
            if (
                cid.startswith(("skill::antigravity", "skill::codex", "skill::opencode", "skill::builtin"))
                or "\\.gemini\\" in p
                or "\\.codex\\" in p
                or "\\.config\\opencode\\" in p
            ):
                return 7
            return 5
        return 3

    @staticmethod
    def _item_path(item):
        matches = (item.get("resolution") or {}).get("matches") or []
        return matches[0].get("path", "") if matches and isinstance(matches[0], dict) else ""

    @staticmethod
    def _item_digest(item):
        matches = (item.get("resolution") or {}).get("matches") or []
        return matches[0].get("digest") if matches and isinstance(matches[0], dict) else None

    def _source_for_path(self, path):
        if self.registry.policy is None or not path:
            return None
        root = self.registry.policy.matching_root(Path(path))
        return next((src for src, base in self.registry.policy.roots if root == base and src.enabled), None)

    def _candidate_activity(self, item):
        client = self.catalog.get("client") if isinstance(self.catalog, dict) else None
        path = self._item_path(item)
        tier = self._client_tier(item["canonical_id"], client, path)
        if item.get("kind") != "skill":
            return 6, False
        # The configured public source policy is authoritative; never replace a verified
        # binding using a name-only match from another namespace.
        source = self._source_for_path(path)
        if source is not None:
            active = source.tier in {"hot", "plugin"} and (not source.client or source.client == client)
            return tier, active
        return tier, bool(client in {"codex", "antigravity", "opencode", "claude-code"} and tier in (0, 1, 2))

    @classmethod
    def _preference_key(cls, item):
        return (
            item["canonical_id"], item["wiki_page"], cls._item_path(item),
            cls._item_digest(item), item.get("matched_domain"),
        )

    def _client_preference_evidence(self, items):
        evidence = {}
        for item in items:
            if (item["kind"] != "skill" or (item.get("resolution") or {}).get("status") != "FOUND"
                    or item["rerank_utility"] <= 0 or not item.get("matched_domain")):
                continue
            key = self._preference_key(item)
            canonical_id, _, path, digest, _ = key
            binding = self.inventory.items.get(canonical_id)
            # A resolved mirror can share the content revision without originating the card.
            if not path or not binding or path != binding["source_path"] or digest != binding["digest"]:
                continue
            source = self._source_for_path(path)
            namespace_id = f"skill::{binding['namespace']}/"
            if source is not None and source.tier == "cold":
                continue
            if source is not None and source.client:
                client = source.client
            elif self._client_tier(namespace_id, "codex", path) in (0, 1):
                client = "codex"
            elif namespace_id.startswith(("skill::antigravity", "skill::opencode", "skill::claude_code")):
                client = "foreign"
            else:
                continue
            evidence[key] = (client, item["rerank_utility"])
        return evidence

    @classmethod
    def _prefer_codex_skills(cls, ranked, evidence):
        """Prefer a verified Codex binding with comparable same-domain contextual utility."""
        for position, item in enumerate(ranked):
            key = cls._preference_key(item)
            client, utility = evidence.get(key, (None, 0))
            if client != "codex":
                continue
            insertion = position
            while insertion > 0:
                previous = ranked[insertion - 1]
                previous_key = cls._preference_key(previous)
                previous_client, previous_utility = evidence.get(previous_key, (None, 0))
                if (previous_client in (None, "codex") or key[-1] != previous_key[-1]
                        or utility * 3 < previous_utility * 2):
                    break
                # Preserve a stronger score from semantic fusion or feedback.
                if item["score"] > previous["score"] and (
                    previous.get("ranking_reason", "").startswith("hybrid_")
                    or previous.get("memory_boost", 0) > item.get("memory_boost", 0)
                ):
                    break
                insertion -= 1
            if insertion != position:
                ranked.insert(insertion, ranked.pop(position))

    def search(self, words, limit, *, carbon=True, graph=True, excluded=(), dedup=True,
               rank_candidates=None, candidate_allowed=None, query="", context=""):
        if limit <= 0:
            return []
        task_ctx = classify_task_context(query or " ".join(words or []), context=context)
        safe_words = _sanitize_fts_terms(list(words or []) + (task_ctx.expanded_terms if carbon else []))
        if not safe_words:
            return []
        columns = ["name", "aliases", "summary", "when_to_use", "domains", "capabilities", "body"]
        if carbon:
            columns.append("carbon")
        if graph:
            columns.append("graph")
        expression = "{" + " ".join(columns) + "} : (" + " OR ".join(f'"{word}"' for word in safe_words) + ")"
        excluded = set(excluded)
        caller_client = self.catalog.get("client") if isinstance(self.catalog, dict) else None
        fetch_cap = max(limit * 16, 80)
        cursor = self.db.execute("""
            SELECT pages.*, bm25(search,8,6,4,5,4.5,2.5,0.3,?,?) AS score
            FROM search JOIN pages ON pages.id=search.rowid
            WHERE search MATCH ? ORDER BY score, pages.canonical_id
        """, (int(carbon), 0.5 if graph else 0, expression))
        results = []
        for row in cursor:
            result = self.evaluate(row)
            if (result is not None and normalized(result["name"]) not in excluded
                    and (candidate_allowed is None or candidate_allowed(result))):
                if not carbon and result.get("base_semantic_profile"):
                    result["semantic_profile"] = result["base_semantic_profile"]
                results.append({**result, "score": row["score"], "bm25_score": row["score"]})
                if len(results) >= fetch_cap:
                    break
        if carbon:
            results = rerank_candidates(task_ctx, results)
            # Calibrated abstention guard: when the query has no technical domain/anchor/action signal,
            # abstain unless the top candidate has a direct name/alias match or strong rerank utility.
            if results and not task_ctx.has_technical_signal and len(task_ctx.core_terms) >= 2:
                raw_query = query or " ".join(words or [])
                top_item = results[0]
                top_utility = float(top_item.get("rerank_utility", -top_item["score"]))
                q_norm = normalized(raw_query)
                q_tokens = {t for t in task_ctx.core_terms if len(t) >= 3 and not t.isdigit()}
                top_name_norm = normalized(top_item.get("name") or "")
                top_profile = top_item.get("semantic_profile") or {}
                top_alias_norms = {normalized(a) for a in (top_profile.get("aliases") or []) if isinstance(a, str)}
                top_identity_tokens = set(re.findall(r"[a-z0-9]+", (top_item.get("name") or "").casefold()))
                for a in (top_profile.get("aliases") or []):
                    if isinstance(a, str):
                        top_identity_tokens.update(re.findall(r"[a-z0-9]+", a.casefold()))
                has_identity_match = (
                    (bool(q_norm) and (q_norm == top_name_norm or q_norm in top_alias_norms))
                    or bool(q_tokens & top_identity_tokens)
                )
                if not has_identity_match and top_utility < 16.0:
                    return []
        # Capture contextual evidence before optional fusion changes score units or adds candidates.
        evidence = self._client_preference_evidence(results) if carbon and caller_client == "codex" else {}
        if rank_candidates is not None:
            results = rank_candidates(self, results, candidate_allowed, limit)
        # Exposed metadata stays compact; semantic profiles are ranking internals.
        for item in results:
            item.pop("semantic_profile", None)
            item.pop("base_semantic_profile", None)
        if not dedup:
            if caller_client:
                results.sort(
                    key=lambda item: (
                        round(item["score"], 6),
                        bool(item.get("is_active_in_prompt", False)),
                        item["canonical_id"],
                    )
                )
            if graph and results:
                results = self._apply_1hop_graph_boost(
                    results,
                    limit=limit,
                    excluded=excluded,
                    dedup=False,
                    caller_client=caller_client,
                    carbon=carbon,
                    candidate_allowed=candidate_allowed,
                )
            if evidence:
                self._prefer_codex_skills(results, evidence)
            return results[:limit]

        groups = {}
        for item in results:
            key = normalized(item["name"])
            groups.setdefault(key, []).append(item)

        deduped = []
        for group_items in groups.values():
            best_score = min(it["score"] for it in group_items)
            group_items.sort(
                key=lambda it: (
                    self._client_tier(it["canonical_id"], caller_client, self._item_path(it)),
                    round(it["score"], 6),
                    it["canonical_id"],
                )
            )
            winner = dict(group_items[0])
            # Do not transfer a different revision's scores or identity to this binding.
            best_score = winner["score"]
            if len(group_items) > 1:
                others = [it["canonical_id"] for it in group_items[1:]]
                digests = {d for d in (self._item_digest(it) for it in group_items) if d}
                winner["duplicate_namespaces"] = others
                winner["content_diverged"] = len(digests) > 1
            deduped.append((best_score, winner))

        deduped.sort(
            key=lambda pair: (
                round(pair[0], 6),
                bool(pair[1].get("is_active_in_prompt", False)),
                pair[1]["canonical_id"],
            )
        )
        winners = [winner for _, winner in deduped]
        if graph and winners:
            winners = self._apply_1hop_graph_boost(
                winners,
                limit=limit,
                excluded=excluded,
                dedup=True,
                caller_client=caller_client,
                carbon=carbon,
                candidate_allowed=candidate_allowed,
            )
        if evidence:
            self._prefer_codex_skills(winners, evidence)
        return winners[:limit]

    def _apply_1hop_graph_boost(
        self,
        ranked,
        *,
        limit,
        excluded,
        dedup,
        caller_client,
        carbon,
        candidate_allowed=None,
    ):
        """Apply deterministic 1-hop typed graph boost from `output/capwiki.sqlite`.

        Invariants:
        - Strictly capped at `<= 0.15 * anchor_score` per boosted candidate.
        - Never displaces the #1 anchor hit (`ranked[0]`).
        - Gracefully no-ops when `output/capwiki.sqlite` is absent or unreadable.
        """
        if not ranked:
            return ranked
        try:
            store = self._get_unified_store()
            if store is None:
                return ranked

            edge_type_keys = tuple(GRAPH_BOOST_EDGE_WEIGHTS.keys())
            anchor_neighbors: list[tuple[int, dict, float, list[dict]]] = []
            for anchor_idx, anchor in enumerate(ranked[:GRAPH_BOOST_ANCHOR_COUNT]):
                anchor_score = max(0.0, -float(anchor["score"]))
                if anchor_score <= 0.0:
                    continue
                seed_ids = [anchor["canonical_id"]]
                orig_cid = anchor.get("_orig_canonical_id")
                if orig_cid and orig_cid not in seed_ids:
                    seed_ids.append(orig_cid)
                for dup_cid in anchor.get("duplicate_namespaces") or ():
                    if dup_cid and dup_cid not in seed_ids:
                        seed_ids.append(dup_cid)
                nbs = store.get_1hop_neighbors(
                    seed_ids,
                    edge_types=edge_type_keys,
                    verified_only=True,
                    limit=20,
                )
                if nbs:
                    anchor_neighbors.append((anchor_idx, anchor, anchor_score, nbs))
        except (FileNotFoundError, sqlite3.Error, OSError):
            return ranked
        finally:
            self._evict_unified_store(threading.get_ident())

        if not anchor_neighbors:
            return ranked

        items = [dict(it) for it in ranked]
        top_anchor = items[0]
        top_anchor_score = float(top_anchor["score"])
        top_anchor_name_norm = normalized(top_anchor["name"])
        cutoff_score = (
            float(items[limit - 1]["score"])
            if limit > 0 and len(items) >= limit
            else None
        )

        by_cid: dict[str, int] = {}
        by_norm_name: dict[str, int] = {}
        for idx, it in enumerate(items):
            by_cid[it["canonical_id"]] = idx
            orig_cid = it.get("_orig_canonical_id")
            if orig_cid:
                by_cid.setdefault(orig_cid, idx)
            for dup_cid in it.get("duplicate_namespaces") or ():
                if dup_cid:
                    by_cid.setdefault(dup_cid, idx)
            by_norm_name.setdefault(normalized(it["name"]), idx)

        any_changed = False
        for anchor_idx, anchor_item, anchor_score, nbs in anchor_neighbors:
            rank_decay = GRAPH_BOOST_RANK_DECAY[anchor_idx]
            max_cap = GRAPH_BOOST_MAX_RATIO * anchor_score
            for nb in nbs:
                edge_type = str(nb.get("edge_type") or "")
                type_weight = GRAPH_BOOST_EDGE_WEIGHTS.get(edge_type, 0.0)
                if type_weight <= 0.0:
                    continue
                edge_weight = min(1.0, max(0.0, float(nb.get("weight", 1.0))))
                raw_boost = GRAPH_BOOST_BASE_RATIO * rank_decay * type_weight * edge_weight * anchor_score
                boost = min(round(raw_boost, 4), max_cap)
                if boost <= 0.0:
                    continue

                nb_cid = str(nb.get("canonical_id") or "")
                nb_name_norm = normalized(str(nb.get("name") or ""))
                cand_idx = by_cid.get(nb_cid)
                if cand_idx is None and dedup and nb_name_norm:
                    cand_idx = by_norm_name.get(nb_name_norm)

                if cand_idx is not None:
                    # Anti-hijack: never boost rank 0 anchor
                    if cand_idx == 0:
                        continue
                    cand = items[cand_idx]
                    orig_score = float(cand.get("_pre_graph_score", cand["score"]))
                    new_score = round(orig_score - boost, 4)
                    # Anti-hijack: boosted candidate must never beat rank 0 anchor
                    if new_score <= top_anchor_score:
                        if top_anchor_score < orig_score:
                            clamped_score = round(top_anchor_score + 1e-4, 4)
                            if clamped_score >= orig_score:
                                continue
                            boost = min(round(orig_score - clamped_score, 4), max_cap)
                            if boost <= 0.0:
                                continue
                            new_score = round(orig_score - boost, 4)
                        else:
                            continue
                    prev_boost = float(cand.get("graph_boost", 0.0))
                    if boost <= prev_boost:
                        continue
                    cand["_pre_graph_score"] = orig_score
                    cand["score"] = new_score
                    if "rerank_utility" in cand:
                        orig_util = float(cand.get("_pre_graph_utility", cand["rerank_utility"]))
                        cand["_pre_graph_utility"] = orig_util
                        cand["rerank_utility"] = round(orig_util + boost, 4)
                    cand["graph_boost"] = boost
                    cand["graph_boost_via"] = anchor_item["canonical_id"]
                    cand["graph_boost_edge"] = edge_type
                    any_changed = True
                else:
                    # Fast pre-checks before expensive `self.exact(nb_cid)` evaluation
                    promoted_score = round(-boost, 4)
                    if promoted_score <= top_anchor_score:
                        continue
                    if nb_name_norm and (
                        nb_name_norm in excluded
                        or nb_name_norm == top_anchor_name_norm
                        or (dedup and nb_name_norm in by_norm_name)
                    ):
                        continue
                    if cutoff_score is not None and promoted_score >= cutoff_score:
                        continue

                    promoted = self.exact(nb_cid)
                    if promoted is None:
                        continue
                    if candidate_allowed is not None and not candidate_allowed(promoted):
                        continue
                    p_name_norm = normalized(promoted["name"])
                    if p_name_norm in excluded or p_name_norm == top_anchor_name_norm:
                        continue
                    if dedup and p_name_norm in by_norm_name:
                        continue
                    promoted.pop("semantic_profile", None)
                    promoted.pop("base_semantic_profile", None)
                    promoted_entry = {
                        **promoted,
                        "_pre_graph_score": 0.0,
                        "_pre_graph_utility": 0.0,
                        "score": promoted_score,
                        "rerank_utility": boost,
                        "graph_boost": boost,
                        "graph_boost_via": anchor_item["canonical_id"],
                        "graph_boost_edge": edge_type,
                    }
                    new_idx = len(items)
                    items.append(promoted_entry)
                    by_cid[promoted_entry["canonical_id"]] = new_idx
                    by_norm_name.setdefault(p_name_norm, new_idx)
                    if limit > 0 and len(items) >= limit:
                        cutoff_score = sorted(float(it["score"]) for it in items)[limit - 1]
                    any_changed = True

        for it in items:
            it.pop("_pre_graph_score", None)
            it.pop("_pre_graph_utility", None)

        if not any_changed:
            return items

        tail = items[1:]
        tail.sort(
            key=lambda item: (
                round(item["score"], 6),
                bool(item.get("is_active_in_prompt", False)),
                item["canonical_id"],
            )
        )
        return [items[0]] + tail


def refresh_index(vault, registry):
    with closing(WikiIndex(vault, registry)) as index:
        return index.refresh()
