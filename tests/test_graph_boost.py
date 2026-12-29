"""Tests for deterministic 1-hop typed graph boost in WikiIndex.search()."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import yaml

from capwiki.core.registry import Registry
from capwiki.core.unified_store import SCHEMA_SQL, _open_rw_connection
from capwiki.core.wiki_index import WikiIndex


def _make_vault_with_skills(
    root: Path,
    skills: dict[str, dict],
) -> tuple[Path, Registry, dict[str, str]]:
    """Build an isolated vault with Registry, canonical inventory, and Wiki cards."""
    skills_root = root / "skills"
    cards_dir = root / "wiki" / "entities" / "capabilities"
    out_dir = root / "output"
    cards_dir.mkdir(parents=True, exist_ok=True)
    out_dir.mkdir(parents=True, exist_ok=True)

    items = []
    cid_by_name: dict[str, str] = {}

    for name, spec in skills.items():
        desc = spec["description"]
        body = spec.get("body", f"Instructions for {name}.")
        src = skills_root / name / "SKILL.md"
        src.parent.mkdir(parents=True, exist_ok=True)
        raw = f"---\nname: {name}\ndescription: {desc}\n---\n{body}\n"
        src.write_text(raw, encoding="utf-8")
        digest = hashlib.sha256(src.read_bytes()).hexdigest()
        cid = f"skill::{name}"
        cid_by_name[name] = cid
        item = {
            "canonical_id": cid,
            "kind": "skill",
            "key": name,
            "name": name,
            "namespace": "local",
            "source": "local",
            "source_path": str(src),
            "resolved_path": str(src),
            "digest": digest,
            "description": desc,
        }
        items.append(item)

        meta = {
            "title": name,
            "capability": name,
            "registry_id": cid,
            "canonical_id": cid,
            "kind": "skill",
            "namespace": "local",
            "source_path": str(src),
            "source_revision": digest,
            "summary": desc,
            "domains": spec.get("domains", []),
            "aliases": spec.get("aliases", []),
        }
        card_path = cards_dir / f"{name}.md"
        card_path.write_text(
            "---\n" + yaml.safe_dump(meta, sort_keys=False) + "---\n\n" + body + "\n",
            encoding="utf-8",
        )

    (out_dir / "phase0-canonical-inventory.json").write_text(
        json.dumps({"items": items}, indent=2),
        encoding="utf-8",
    )

    registry = Registry(out_dir / "inventory.sqlite")
    registry.scan([("local", skills_root)])
    return root, registry, cid_by_name


def _write_capwiki_db(
    vault: Path,
    entities: list[tuple[str, str, str]],
    edges: list[tuple[str, str, str, float, str, int]],
) -> Path:
    """Create a minimal WAL output/capwiki.sqlite with given entities and edges."""
    db_path = vault / "output" / "capwiki.sqlite"
    conn = _open_rw_connection(db_path)
    try:
        conn.executescript(SCHEMA_SQL)
        with conn:
            conn.executemany(
                """
                INSERT INTO entities(
                    canonical_id, key, name, kind, provenance, digest,
                    primary_path, domain, description, metadata_json, status, updated_at
                ) VALUES (?, ?, ?, 'skill', 'local', NULL, NULL, NULL, '', '{}', 'active', 0.0)
                """,
                entities,
            )
            conn.executemany(
                """
                INSERT INTO edges(src_id, dst_id, edge_type, weight, source, verified)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                edges,
            )
    finally:
        conn.close()
    return db_path


class GraphBoostTests(unittest.TestCase):
    def test_companion_connected_via_verified_edge_receives_bounded_boost_and_rises(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            _, registry, cids = _make_vault_with_skills(
                root,
                {
                    "postgres-core": {
                        "description": "PostgreSQL database schema design, indexing, and SQL query tuning.",
                        "domains": ["database"],
                        "body": "Primary PostgreSQL database engineering workflow and SQL tuning.",
                    },
                    "alpha-unconnected": {
                        "description": "Database SQL query helper for general table inspection.",
                        "domains": ["database"],
                        "body": "Database SQL query helper for general table inspection.",
                    },
                    "zeta-companion": {
                        "description": "Database SQL query helper for general table inspection.",
                        "domains": ["database"],
                        "body": "Database SQL query helper for general table inspection.",
                    },
                },
            )
            _write_capwiki_db(
                root,
                entities=[
                    (cids["postgres-core"], "postgres-core", "postgres-core"),
                    (cids["alpha-unconnected"], "alpha-unconnected", "alpha-unconnected"),
                    (cids["zeta-companion"], "zeta-companion", "zeta-companion"),
                ],
                edges=[
                    (cids["postgres-core"], cids["zeta-companion"], "requires", 1.0, "gateway", 1),
                ],
            )
            index = WikiIndex(root, registry)
            try:
                index.refresh()
                res_no_graph = index.search(
                    ["postgres", "database", "sql", "query"],
                    5,
                    graph=False,
                    query="postgres database sql query",
                )
                names_no_graph = [r["name"] for r in res_no_graph]
                self.assertEqual(names_no_graph[0], "postgres-core")
                self.assertLess(
                    names_no_graph.index("alpha-unconnected"),
                    names_no_graph.index("zeta-companion"),
                )

                res_graph = index.search(
                    ["postgres", "database", "sql", "query"],
                    5,
                    graph=True,
                    query="postgres database sql query",
                )
                names_graph = [r["name"] for r in res_graph]
                self.assertEqual(names_graph[0], "postgres-core")
                self.assertLess(
                    names_graph.index("zeta-companion"),
                    names_graph.index("alpha-unconnected"),
                )

                anchor = res_graph[0]
                boosted = next(r for r in res_graph if r["name"] == "zeta-companion")
                anchor_score = abs(float(anchor["score"]))
                self.assertIn("graph_boost", boosted)
                self.assertGreater(boosted["graph_boost"], 0.0)
                self.assertLessEqual(boosted["graph_boost"], 0.15 * anchor_score + 1e-9)
                self.assertEqual(boosted["graph_boost_via"], cids["postgres-core"])
                self.assertEqual(boosted["graph_boost_edge"], "requires")
            finally:
                index.close()
                registry.close()

    def test_boost_cap_invariant_and_anchor_never_displaced(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            _, registry, cids = _make_vault_with_skills(
                root,
                {
                    "anchor-primary": {
                        "description": "Primary pytest unit testing and TDD workflow for Python.",
                        "domains": ["testing-qa"],
                        "body": "Pytest unit testing fixtures assertions and TDD workflow.",
                    },
                    "near-tie-companion": {
                        "description": "Pytest unit testing and TDD helper for Python.",
                        "domains": ["testing-qa"],
                        "body": "Pytest unit testing fixtures assertions.",
                    },
                    "secondary-anchor": {
                        "description": "Pytest testing coverage helper for Python.",
                        "domains": ["testing-qa"],
                        "body": "Pytest testing coverage helper.",
                    },
                },
            )
            _write_capwiki_db(
                root,
                entities=[
                    (cids["anchor-primary"], "anchor-primary", "anchor-primary"),
                    (cids["near-tie-companion"], "near-tie-companion", "near-tie-companion"),
                    (cids["secondary-anchor"], "secondary-anchor", "secondary-anchor"),
                ],
                edges=[
                    (cids["anchor-primary"], cids["near-tie-companion"], "requires", 10.0, "gateway", 1),
                    (cids["anchor-primary"], cids["near-tie-companion"], "workflow_next", 10.0, "gateway", 1),
                    (cids["secondary-anchor"], cids["near-tie-companion"], "belongs_to_plugin", 10.0, "gateway", 1),
                ],
            )
            index = WikiIndex(root, registry)
            try:
                index.refresh()
                baseline = index.search(
                    ["pytest", "unit", "testing", "tdd", "primary"],
                    5,
                    graph=False,
                    query="pytest unit testing tdd primary",
                )
                self.assertEqual(baseline[0]["name"], "anchor-primary")

                boosted_res = index.search(
                    ["pytest", "unit", "testing", "tdd", "primary"],
                    5,
                    graph=True,
                    query="pytest unit testing tdd primary",
                )
                self.assertEqual(boosted_res[0]["name"], "anchor-primary")
                anchor_score = abs(float(boosted_res[0]["score"]))

                comp = next(r for r in boosted_res if r["name"] == "near-tie-companion")
                self.assertIn("graph_boost", comp)
                self.assertGreater(comp["graph_boost"], 0.0)
                self.assertLessEqual(comp["graph_boost"], 0.15 * anchor_score + 1e-9)
                self.assertGreater(float(comp["score"]), float(boosted_res[0]["score"]))
            finally:
                index.close()
                registry.close()

    def test_graph_false_disables_boost_completely(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            _, registry, cids = _make_vault_with_skills(
                root,
                {
                    "docker-builder": {
                        "description": "Build Docker container images and CI deployment pipelines.",
                        "domains": ["devops-packaging"],
                        "body": "Docker container images and CI deployment.",
                    },
                    "docker-companion": {
                        "description": "Companion deployment checklist for container releases.",
                        "domains": ["devops-packaging"],
                        "body": "Companion deployment checklist.",
                    },
                },
            )
            _write_capwiki_db(
                root,
                entities=[
                    (cids["docker-builder"], "docker-builder", "docker-builder"),
                    (cids["docker-companion"], "docker-companion", "docker-companion"),
                ],
                edges=[
                    (cids["docker-builder"], cids["docker-companion"], "belongs_to_plugin", 1.0, "gateway", 1),
                ],
            )
            index = WikiIndex(root, registry)
            try:
                index.refresh()
                res = index.search(
                    ["docker", "container", "images"],
                    5,
                    graph=False,
                    query="docker container images",
                )
                self.assertTrue(res)
                for item in res:
                    self.assertNotIn("graph_boost", item)
                    self.assertNotIn("graph_boost_via", item)
                    self.assertNotIn("graph_boost_edge", item)
            finally:
                index.close()
                registry.close()

    def test_abstention_invariant_with_dense_edges(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            _, registry, cids = _make_vault_with_skills(
                root,
                {
                    "calendar-helper": {
                        "description": "Genera un riepilogo come guida per gli utenti di Google Calendar.",
                        "domains": ["docs-knowledge"],
                        "body": "Riepilogo e guida calendario.",
                    },
                    "calendar-companion": {
                        "description": "Companion skill for calendar events and reminders.",
                        "domains": ["docs-knowledge"],
                        "body": "Companion calendar events.",
                    },
                },
            )
            _write_capwiki_db(
                root,
                entities=[
                    (cids["calendar-helper"], "calendar-helper", "calendar-helper"),
                    (cids["calendar-companion"], "calendar-companion", "calendar-companion"),
                ],
                edges=[
                    (cids["calendar-helper"], cids["calendar-companion"], "requires", 1.0, "gateway", 1),
                    (cids["calendar-companion"], cids["calendar-helper"], "complementary", 1.0, "gateway", 1),
                ],
            )
            index = WikiIndex(root, registry)
            try:
                index.refresh()
                res_gibberish = index.search(
                    ["qxzrrv", "skglpx"],
                    5,
                    graph=True,
                    query="qxzrrv skglpx",
                )
                self.assertEqual(res_gibberish, [])

                res_off_domain = index.search(
                    ["spiega", "come", "calendario", "segna", "anni", "bisestili"],
                    5,
                    graph=True,
                    query="Spiega come un calendario segna gli anni bisestili.",
                )
                self.assertEqual(res_off_domain, [])
            finally:
                index.close()
                registry.close()

    def test_missing_capwiki_sqlite_degrades_gracefully(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            _, registry, _ = _make_vault_with_skills(
                root,
                {
                    "sqlite-tuning": {
                        "description": "SQLite WAL performance tuning and FTS5 indexing.",
                        "domains": ["database"],
                        "body": "SQLite WAL and FTS5 indexing.",
                    },
                },
            )
            self.assertFalse((root / "output" / "capwiki.sqlite").exists())
            index = WikiIndex(root, registry)
            try:
                index.refresh()
                res = index.search(
                    ["sqlite", "wal", "fts5"],
                    5,
                    graph=True,
                    query="sqlite wal fts5",
                )
                self.assertEqual(len(res), 1)
                self.assertEqual(res[0]["name"], "sqlite-tuning")
                self.assertNotIn("graph_boost", res[0])
            finally:
                index.close()
                registry.close()

    def test_close_releases_sqlite_handles_cleanly_on_windows(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            _, registry, cids = _make_vault_with_skills(
                root,
                {
                    "api-gateway": {
                        "description": "FastAPI REST endpoint authentication and JWT middleware.",
                        "domains": ["backend-api"],
                        "body": "FastAPI REST endpoint authentication.",
                    },
                    "api-companion": {
                        "description": "OAuth token verification helper for backend services.",
                        "domains": ["backend-api"],
                        "body": "OAuth token verification helper.",
                    },
                },
            )
            _write_capwiki_db(
                root,
                entities=[
                    (cids["api-gateway"], "api-gateway", "api-gateway"),
                    (cids["api-companion"], "api-companion", "api-companion"),
                ],
                edges=[
                    (cids["api-gateway"], cids["api-companion"], "complementary", 0.9, "gateway", 1),
                ],
            )
            index = WikiIndex(root, registry)
            try:
                index.refresh()
                res = index.search(
                    ["fastapi", "rest", "endpoint", "jwt"],
                    5,
                    graph=True,
                    query="fastapi rest endpoint jwt",
                )
                self.assertTrue(res)
            finally:
                index.close()
                registry.close()
        self.assertFalse(root.exists())

    def test_unseen_verified_neighbor_promoted_while_unverified_and_excluded_ignored(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            _, registry, cids = _make_vault_with_skills(
                root,
                {
                    "graphql-schema": {
                        "description": "GraphQL schema design and resolver architecture.",
                        "domains": ["backend-api"],
                        "body": "GraphQL schema design and resolver architecture.",
                    },
                    "apollo-companion": {
                        "description": "Companion federation tooling for schema stitching.",
                        "domains": ["backend-api"],
                        "body": "Federation tooling and caching checklist.",
                    },
                    "unverified-neighbor": {
                        "description": "Unverified link target that should not be boosted.",
                        "domains": ["backend-api"],
                        "body": "Completely unrelated body text.",
                    },
                },
            )
            _write_capwiki_db(
                root,
                entities=[
                    (cids["graphql-schema"], "graphql-schema", "graphql-schema"),
                    (cids["apollo-companion"], "apollo-companion", "apollo-companion"),
                    (cids["unverified-neighbor"], "unverified-neighbor", "unverified-neighbor"),
                ],
                edges=[
                    (cids["graphql-schema"], cids["apollo-companion"], "workflow_next", 1.0, "gateway", 1),
                    (cids["graphql-schema"], cids["unverified-neighbor"], "requires", 1.0, "gateway", 0),
                ],
            )
            index = WikiIndex(root, registry)
            try:
                index.refresh()
                res = index.search(
                    ["graphql", "resolver"],
                    5,
                    graph=True,
                    query="graphql resolver",
                )
                names = [r["name"] for r in res]
                self.assertEqual(names[0], "graphql-schema")
                self.assertIn("apollo-companion", names)
                self.assertNotIn("unverified-neighbor", names)

                promoted = next(r for r in res if r["name"] == "apollo-companion")
                anchor_score = abs(float(res[0]["score"]))
                self.assertGreater(promoted["graph_boost"], 0.0)
                self.assertLessEqual(promoted["graph_boost"], 0.15 * anchor_score + 1e-9)
                self.assertEqual(promoted["graph_boost_via"], cids["graphql-schema"])
                self.assertEqual(promoted["graph_boost_edge"], "workflow_next")

                res_excl = index.search(
                    ["graphql", "resolver"],
                    5,
                    graph=True,
                    excluded=("apollo-companion",),
                    query="graphql resolver",
                )
                self.assertNotIn("apollo-companion", [r["name"] for r in res_excl])
            finally:
                index.close()
                registry.close()

    def test_promoted_neighbor_stronger_second_edge_does_not_double_count(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            _, registry, cids = _make_vault_with_skills(
                root,
                {
                    "anchor-one": {
                        "description": "Kubernetes cluster deployment and helm chart management.",
                        "domains": ["devops-packaging"],
                        "body": "Kubernetes cluster deployment helm chart.",
                    },
                    "anchor-two": {
                        "description": "Kubernetes cluster deployment helper.",
                        "domains": ["devops-packaging"],
                        "body": "Kubernetes cluster deployment.",
                    },
                    "shared-companion": {
                        "description": "Ingress TLS certificate rotation checklist.",
                        "domains": ["devops-packaging"],
                        "body": "Ingress TLS certificate rotation checklist.",
                    },
                },
            )
            _write_capwiki_db(
                root,
                entities=[
                    (cids["anchor-one"], "anchor-one", "anchor-one"),
                    (cids["anchor-two"], "anchor-two", "anchor-two"),
                    (cids["shared-companion"], "shared-companion", "shared-companion"),
                ],
                edges=[
                    (cids["anchor-one"], cids["shared-companion"], "graph_neighbor", 0.25, "gateway", 1),
                    (cids["anchor-two"], cids["shared-companion"], "requires", 1.0, "gateway", 1),
                ],
            )
            index = WikiIndex(root, registry)
            try:
                index.refresh()
                res = index.search(
                    ["kubernetes", "cluster", "deployment", "helm"],
                    5,
                    graph=True,
                    query="kubernetes cluster deployment helm",
                )
                comp = next(r for r in res if r["name"] == "shared-companion")
                self.assertEqual(comp["graph_boost_via"], cids["anchor-two"])
                self.assertEqual(comp["graph_boost_edge"], "requires")
                self.assertAlmostEqual(float(comp["score"]), -float(comp["graph_boost"]), places=4)
            finally:
                index.close()
                registry.close()

    def test_corrupted_capwiki_db_evicts_handle_and_recovers_on_rebuild(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            _, registry, cids = _make_vault_with_skills(
                root,
                {
                    "redis-cache": {
                        "description": "Redis caching patterns and TTL invalidation.",
                        "domains": ["database"],
                        "body": "Redis caching patterns and TTL invalidation.",
                    },
                    "sentinel-failover": {
                        "description": "High availability failover checklist for cluster quorum.",
                        "domains": ["database"],
                        "body": "High availability failover checklist.",
                    },
                },
            )
            db_path = root / "output" / "capwiki.sqlite"
            db_path.write_bytes(b"not a valid sqlite database header")
            index = WikiIndex(root, registry)
            try:
                index.refresh()
                res_corrupt = index.search(
                    ["redis", "caching", "ttl"],
                    5,
                    graph=True,
                    query="redis caching ttl",
                )
                self.assertEqual([r["name"] for r in res_corrupt], ["redis-cache"])
                self.assertEqual(len(index._graph_stores), 0)

                db_path.unlink()
                _write_capwiki_db(
                    root,
                    entities=[
                        (cids["redis-cache"], "redis-cache", "redis-cache"),
                        (cids["sentinel-failover"], "sentinel-failover", "sentinel-failover"),
                    ],
                    edges=[
                        (cids["redis-cache"], cids["sentinel-failover"], "requires", 1.0, "gateway", 1),
                    ],
                )
                res_rebuilt = index.search(
                    ["redis", "caching", "ttl"],
                    5,
                    graph=True,
                    query="redis caching ttl",
                )
                names = [r["name"] for r in res_rebuilt]
                self.assertEqual(names[0], "redis-cache")
                self.assertIn("sentinel-failover", names)
            finally:
                index.close()
                registry.close()

    def test_true_near_tie_clamps_boost_below_top_anchor(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            _, registry, cids = _make_vault_with_skills(
                root,
                {
                    "anchor-a": {
                        "description": "SQLite WAL tuning and index optimization.",
                        "domains": ["database"],
                        "body": "SQLite WAL tuning and index optimization.",
                    },
                    "companion-b": {
                        "description": "SQLite WAL tuning and index optimization.",
                        "domains": ["database"],
                        "body": "SQLite WAL tuning and index optimization.",
                    },
                },
            )
            _write_capwiki_db(
                root,
                entities=[
                    (cids["anchor-a"], "anchor-a", "anchor-a"),
                    (cids["companion-b"], "companion-b", "companion-b"),
                ],
                edges=[
                    (cids["anchor-a"], cids["companion-b"], "requires", 1.0, "gateway", 1),
                ],
            )
            index = WikiIndex(root, registry)
            try:
                index.refresh()
                ranked = [
                    {
                        "name": "anchor-a",
                        "canonical_id": cids["anchor-a"],
                        "kind": "skill",
                        "score": -20.0,
                        "rerank_utility": 20.0,
                        "client_tier": 3,
                        "is_active_in_prompt": False,
                    },
                    {
                        "name": "companion-b",
                        "canonical_id": cids["companion-b"],
                        "kind": "skill",
                        "score": -19.8,
                        "rerank_utility": 19.8,
                        "client_tier": 3,
                        "is_active_in_prompt": False,
                    },
                ]
                out = index._apply_1hop_graph_boost(
                    ranked,
                    limit=5,
                    excluded=set(),
                    dedup=True,
                    caller_client=None,
                    carbon=True,
                )
                self.assertEqual(out[0]["name"], "anchor-a")
                self.assertEqual(out[1]["name"], "companion-b")
                self.assertAlmostEqual(float(out[1]["score"]), -19.9999, places=4)
                self.assertAlmostEqual(float(out[1]["graph_boost"]), 0.1999, places=4)
                self.assertGreater(float(out[1]["score"]), float(out[0]["score"]))
            finally:
                index.close()
                registry.close()


if __name__ == "__main__":
    unittest.main()
