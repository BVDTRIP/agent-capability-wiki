from collections import defaultdict
from contextlib import closing
import json
from pathlib import Path
import sqlite3

from capwiki.config.paths import InstancePaths
from capwiki.core.client_inventory import resolve_resource
from capwiki.core.inventory import ROOTS
from capwiki.core.phase0_binding import CanonicalInventory, current_revision
from capwiki.core.phase0_inventory import CLIENT_TABLES, _norm_key, client_revision
from capwiki.core.phase0_schema import _parse_frontmatter
from capwiki.core.registry import _is_within_authorized, normalized

AREAS = {
    "entities": None,
    "concepts/domains": "domain",
    "concepts/families": "family",
    "concepts/workflows": "workflow",
    "comparisons": "comparison",
    "synthesis": "synthesis",
}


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
        self.db = sqlite3.connect(self.output / "phase0-retrieval.sqlite", timeout=30)
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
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
            CREATE VIRTUAL TABLE IF NOT EXISTS search USING fts5(name, aliases, summary, body, carbon, graph);
        """)

    def close(self):
        self.db.close()

    def _generation(self):
        stamps = [
            stamp(self.output / name) if (self.output / name).is_file() else None
            for name in ("phase0-canonical-inventory.json", "phase0-carbon-reconciliation.json",
                         "carbon-semantic-index.json")
        ]
        stamps.extend(stamp(path) if path.is_file() else None for path in (self.overlay_path, self.graph_path))
        return json.dumps(stamps)

    def ensure(self):
        row = self.db.execute("SELECT generation FROM state").fetchone()
        if row is None or row["generation"] != self._generation():
            self.refresh()

    def refresh(self):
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
                    rowid = self.db.execute(
                        "INSERT INTO pages(path,stamp,canonical_id,kind,metadata) VALUES(?,?,?,?,?)",
                        (relative, revision, cid, page_kind, json.dumps(fields, default=str)),
                    ).lastrowid
                    self.db.execute("INSERT INTO search(rowid,name,aliases,summary,body,carbon,graph) VALUES(?,?,?,?,?,?,?)", (
                        rowid, name, terms(fts_aliases), terms(fields.get("summary"), fields.get("domains")),
                        body, carbon, terms(*neighbors, original.get("graph_community") if associated else None),
                    ))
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
            if cid.startswith(("skill::codex", "skill::opencode")):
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
            if cid.startswith(("skill::antigravity", "skill::opencode")):
                return 6
            return 7
        return 3

    @staticmethod
    def _item_path(item):
        matches = (item.get("resolution") or {}).get("matches") or []
        return matches[0].get("path", "") if matches and isinstance(matches[0], dict) else ""

    @staticmethod
    def _item_digest(item):
        matches = (item.get("resolution") or {}).get("matches") or []
        return matches[0].get("digest") if matches and isinstance(matches[0], dict) else None

    def search(self, words, limit, *, carbon=True, graph=True, excluded=(), dedup=True,
               rank_candidates=None, candidate_allowed=None):
        if not words or limit <= 0:
            return []
        columns = ["name", "aliases", "summary", "body"]
        if carbon:
            columns.append("carbon")
        if graph:
            columns.append("graph")
        expression = "{" + " ".join(columns) + "} : (" + " OR ".join(f'"{word}"' for word in words) + ")"
        excluded = set(excluded)
        caller_client = self.catalog.get("client") if isinstance(self.catalog, dict) else None
        fetch_cap = max(limit * 6, 50) if rank_candidates else max(limit * 6, 30) if (dedup or caller_client) else limit
        cursor = self.db.execute("""
            SELECT pages.*, bm25(search,10,6,3,0.3,?,?) AS score
            FROM search JOIN pages ON pages.id=search.rowid
            WHERE search MATCH ? ORDER BY score, pages.canonical_id
        """, (int(carbon), 0.5 if graph else 0, expression))
        results = []
        for row in cursor:
            result = self.evaluate(row)
            if (result is not None and normalized(result["name"]) not in excluded
                    and (candidate_allowed is None or candidate_allowed(result))):
                results.append({**result, "score": row["score"]})
                if len(results) >= fetch_cap:
                    break
        if rank_candidates is not None:
            results = rank_candidates(self, results, candidate_allowed, limit)
        if not dedup:
            if caller_client:
                results.sort(
                    key=lambda item: (
                        round(item["score"], 6),
                        self._client_tier(item["canonical_id"], caller_client),
                        item["canonical_id"],
                    )
                )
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
            if len(group_items) > 1:
                others = [it["canonical_id"] for it in group_items[1:]]
                digests = {d for d in (self._item_digest(it) for it in group_items) if d}
                winner["duplicate_namespaces"] = others
                winner["content_diverged"] = len(digests) > 1
            deduped.append((best_score, winner))

        deduped.sort(
            key=lambda pair: (
                round(pair[0], 6),
                self._client_tier(pair[1]["canonical_id"], caller_client),
                pair[1]["canonical_id"],
            )
        )
        return [winner for _, winner in deduped[:limit]]


def refresh_index(vault, registry):
    with closing(WikiIndex(vault, registry)) as index:
        return index.refresh()
