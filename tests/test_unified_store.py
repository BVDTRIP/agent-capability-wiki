import json
import os
import sqlite3
import subprocess
import sys
from pathlib import Path
from unittest import mock

import pytest

from capwiki.core.registry import SOURCE_PRIORITY, configure_sqlite_connection
from capwiki.core.unified_store import UnifiedStore, build_unified_store


def _create_synthetic_vault(tmp_path: Path) -> Path:
    vault = tmp_path / "vault"
    out = vault / "output"
    out.mkdir(parents=True, exist_ok=True)

    # 1. inventory.sqlite with multi-mirror entries for same (key, digest)
    inv_db = out / "inventory.sqlite"
    con = configure_sqlite_connection(sqlite3.connect(inv_db, timeout=30.0))
    con.executescript(
        """
        CREATE TABLE skills(
            name TEXT, key TEXT, description TEXT, source TEXT,
            plugin TEXT, version TEXT, path TEXT PRIMARY KEY,
            digest TEXT, modified INTEGER, size INTEGER,
            compliance TEXT DEFAULT 'STANDARD'
        );
        """
    )
    con.executemany(
        "INSERT INTO skills VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        [
            (
                "sqlite-expert",
                "sqlite-expert",
                "SQLite WAL indexing and FTS5 schema design patterns.",
                "cold",
                "",
                "",
                str(vault / "cold" / "sqlite-expert" / "SKILL.md"),
                "dig_sqlite_1",
                1000,
                512,
                "STANDARD",
            ),
            (
                "sqlite-expert",
                "sqlite-expert",
                "SQLite WAL indexing and FTS5 schema design patterns.",
                "antigravity_active",
                "",
                "",
                str(vault / "active" / "sqlite-expert" / "SKILL.md"),
                "dig_sqlite_1",
                1001,
                512,
                "STANDARD",
            ),
            (
                "sqlite-expert",
                "sqlite-expert",
                "SQLite WAL indexing and FTS5 schema design patterns.",
                "shared_warm",
                "",
                "",
                str(vault / "warm" / "sqlite-expert" / "SKILL.md"),
                "dig_sqlite_1",
                1002,
                512,
                "STANDARD",
            ),
            (
                "pytest-tdd",
                "pytest-tdd",
                "Test-driven development with pytest fixtures and red-green cycles.",
                "shared_warm",
                "",
                "",
                str(vault / "warm" / "pytest-tdd" / "SKILL.md"),
                "dig_pytest_1",
                1003,
                400,
                "STANDARD",
            ),
            (
                "atomic-io",
                "atomic-io",
                "Atomic file replacement and safe persistence on Windows.",
                "antigravity_plugins",
                "storage-kit",
                "1.0.0",
                str(vault / "plugins" / "storage-kit" / "atomic-io" / "SKILL.md"),
                "dig_atomic_1",
                1004,
                300,
                "STANDARD",
            ),
        ],
    )
    con.commit()
    con.close()

    # 2. phase0-canonical-inventory.json
    canonical_inventory = {
        "generated_at": "2026-12-28T23:00:00+00:00",
        "vault": str(vault),
        "items": [
            {
                "canonical_id": "skill::sqlite-expert",
                "kind": "skill",
                "key": "sqlite-expert",
                "name": "sqlite-expert",
                "namespace": "active",
                "description": "SQLite WAL indexing and FTS5 schema design patterns.",
                "source": "antigravity_active",
                "source_path": str(vault / "active" / "sqlite-expert" / "SKILL.md"),
                "resolved_path": str(vault / "active" / "sqlite-expert" / "SKILL.md"),
                "digest": "dig_sqlite_1",
                "compliance": "STANDARD",
                "domain": "database",
                "mirrors": [
                    {
                        "source": "cold_mirror",
                        "path": str(vault / "mirror" / "sqlite-expert" / "SKILL.md"),
                        "plugin": "",
                        "version": "",
                    }
                ],
                "graph_neighbors": ["skill::atomic-io"],
            },
            {
                "canonical_id": "skill::pytest-tdd",
                "kind": "skill",
                "key": "pytest-tdd",
                "name": "pytest-tdd",
                "namespace": "warm",
                "description": "Test-driven development with pytest fixtures and red-green cycles.",
                "source": "shared_warm",
                "source_path": str(vault / "warm" / "pytest-tdd" / "SKILL.md"),
                "resolved_path": str(vault / "warm" / "pytest-tdd" / "SKILL.md"),
                "digest": "dig_pytest_1",
                "compliance": "STANDARD",
                "domain": "testing",
                "mirrors": [],
            },
            {
                "canonical_id": "skill::atomic-io",
                "kind": "skill",
                "key": "atomic-io",
                "name": "atomic-io",
                "namespace": "plugin",
                "description": "Atomic file replacement and safe persistence on Windows.",
                "source": "antigravity_plugins",
                "source_path": str(vault / "plugins" / "storage-kit" / "atomic-io" / "SKILL.md"),
                "resolved_path": str(vault / "plugins" / "storage-kit" / "atomic-io" / "SKILL.md"),
                "digest": "dig_atomic_1",
                "compliance": "STANDARD",
                "domain": "storage",
                "mirrors": [],
            },
            {
                "canonical_id": "plugin::storage-kit",
                "kind": "plugin",
                "key": "storage-kit",
                "name": "storage-kit",
                "namespace": "plugin/antigravity",
                "description": "Storage reliability plugin.",
                "source": "antigravity_plugins",
                "source_path": str(vault / "plugins" / "storage-kit" / "plugin.json"),
                "resolved_path": str(vault / "plugins" / "storage-kit" / "plugin.json"),
                "digest": "dig_plugin_1",
                "compliance": "STANDARD",
                "domain": "storage",
                "mirrors": [],
            },
        ],
    }
    (out / "phase0-canonical-inventory.json").write_text(
        json.dumps(canonical_inventory, indent=2), encoding="utf-8"
    )

    # 3. subrouters.json
    subrouters = {
        "version": 1,
        "subrouters": [
            {
                "id": "family:sqlite",
                "parent_id": "skill::sqlite-expert",
                "children": [
                    {
                        "canonical_id": "skill::pytest-tdd",
                        "triggers": ["pytest-tdd"],
                        "purpose": "Testing sqlite migrations",
                    }
                ],
            }
        ],
    }
    (out / "subrouters.json").write_text(json.dumps(subrouters, indent=2), encoding="utf-8")

    # 4. skill_gateway.sqlite with duplicate and dangling edges
    gw_db = out / "skill_gateway.sqlite"
    gw = configure_sqlite_connection(sqlite3.connect(gw_db, timeout=30.0))
    gw.executescript(
        """
        CREATE TABLE gateway_edges (
            source_id TEXT NOT NULL,
            target_ref TEXT NOT NULL,
            target_id TEXT NOT NULL,
            relation TEXT NOT NULL,
            origin TEXT NOT NULL,
            PRIMARY KEY (source_id, target_ref, relation)
        );
        CREATE TABLE gateway_skills (
            skill_id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            key TEXT NOT NULL,
            description TEXT NOT NULL,
            path TEXT NOT NULL UNIQUE,
            domain TEXT NOT NULL
        );
        """
    )
    gw.executemany(
        "INSERT INTO gateway_skills VALUES (?, ?, ?, ?, ?, ?)",
        [
            (
                "skill::plugin:storage-kit/atomic-io",
                "atomic-io",
                "atomic-io",
                "Atomic file replacement and safe persistence on Windows.",
                str(vault / "plugins" / "storage-kit" / "atomic-io" / "SKILL.md"),
                "storage",
            ),
        ],
    )
    gw.executemany(
        "INSERT INTO gateway_edges VALUES (?, ?, ?, ?, ?)",
        [
            (
                "skill::plugin:storage-kit/atomic-io",
                "plugin::antigravity_plugins/storage-kit",
                "plugin::antigravity_plugins/storage-kit",
                "belongs_to_plugin",
                "manifest",
            ),
            (
                "skill::atomic-io",
                "plugin::storage-kit",
                "plugin::storage-kit",
                "belongs_to_plugin",
                "manifest_dup",
            ),
            (
                "skill::sqlite-expert",
                "skill::pytest-tdd",
                "skill::pytest-tdd",
                "complementary",
                "subrouter:family:sqlite",
            ),
            (
                "skill::sqlite-expert",
                "mcp_tool::nonexistent-tool",
                "mcp_tool::nonexistent-tool",
                "requires_mcp_tool",
                "frontmatter",
            ),
        ],
    )
    gw.commit()
    gw.close()

    # 5. memory-receipts.sqlite
    rec_db = out / "memory-receipts.sqlite"
    rc = configure_sqlite_connection(sqlite3.connect(rec_db, timeout=30.0))
    rc.executescript(
        """
        CREATE TABLE task_receipts (
            task_id TEXT PRIMARY KEY,
            client TEXT NOT NULL,
            task TEXT NOT NULL,
            context TEXT NOT NULL,
            canonical_ids TEXT NOT NULL,
            recorded_at REAL NOT NULL
        );
        CREATE TABLE read_receipts (
            canonical_id TEXT NOT NULL,
            client TEXT NOT NULL,
            skill TEXT NOT NULL,
            tier TEXT NOT NULL,
            path TEXT NOT NULL,
            source_revision TEXT NOT NULL,
            task_ids TEXT NOT NULL,
            recorded_at REAL NOT NULL,
            PRIMARY KEY (canonical_id, client)
        );
        """
    )
    rc.execute(
        "INSERT INTO task_receipts VALUES (?, ?, ?, ?, ?, ?)",
        ("task-001", "antigravity", "build sqlite store", "", '["skill::sqlite-expert"]', 1700000001.0),
    )
    rc.execute(
        "INSERT INTO read_receipts VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (
            "skill::sqlite-expert",
            "antigravity",
            "sqlite-expert",
            "active",
            str(vault / "active" / "sqlite-expert" / "SKILL.md"),
            "sha256:dig_sqlite_1",
            '["task-001"]',
            1700000002.0,
        ),
    )
    rc.commit()
    rc.close()

    return vault


def test_atomic_build_creates_wal_store_with_all_six_tables(tmp_path):
    vault = _create_synthetic_vault(tmp_path)
    report = build_unified_store(vault)

    db_path = vault / "output" / "capwiki.sqlite"
    assert db_path.is_file()
    assert report["schema_version"] == "archb-v1"
    assert report["entities"] == 4
    assert report["receipts"] == 2

    with UnifiedStore(vault) as store:
        assert store.exists() is True
        st = store.stats()
        assert st["journal_mode"].lower() == "wal"
        assert st["entities"] == 4
        assert st["mirrors"] >= 6
        assert st["edges"] >= 4
        assert st["fts_entities"] == 4
        assert st["receipts"] == 2
        assert st["sync_meta"]["schema_version"] == "archb-v1"

        tables = {
            row[0]
            for row in store._connect().execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            )
        }
        for required in ("entities", "mirrors", "edges", "fts_entities", "receipts", "sync_meta"):
            assert required in tables


def test_multi_mirror_preservation_source_priority_and_fk_integrity(tmp_path):
    vault = _create_synthetic_vault(tmp_path)
    build_unified_store(vault)

    with UnifiedStore(vault) as store:
        entity = store.get_entity("sqlite-expert")
        assert entity is not None
        assert entity["canonical_id"] == "skill::sqlite-expert"

        mirrors = store.get_mirrors("skill::sqlite-expert")
        sources = [m["source"] for m in mirrors]
        assert sources == ["antigravity_active", "shared_warm", "cold", "cold_mirror"]
        priorities = [m["priority"] for m in mirrors]
        assert priorities == [
            SOURCE_PRIORITY["antigravity_active"],
            SOURCE_PRIORITY["shared_warm"],
            SOURCE_PRIORITY["cold"],
            SOURCE_PRIORITY["cold_mirror"],
        ]
        assert mirrors[0]["is_primary"] == 1
        assert all(m["is_primary"] == 0 for m in mirrors[1:])

        conn = store._connect()
        assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO mirrors(canonical_id, key, digest, path, source) VALUES (?, ?, ?, ?, ?)",
                ("skill::does-not-exist", "ghost", "d", "/tmp/ghost", "cold"),
            )


def test_edge_deduplication_and_1hop_neighbors_ranking_and_filtering(tmp_path):
    vault = _create_synthetic_vault(tmp_path)
    build_unified_store(vault)

    with UnifiedStore(vault) as store:
        conn = store._connect()
        rows = conn.execute(
            "SELECT * FROM edges WHERE src_id='skill::atomic-io' AND dst_id='plugin::storage-kit' AND edge_type='belongs_to_plugin'"
        ).fetchall()
        assert len(rows) == 1
        assert rows[0]["verified"] == 1

        neighbors = store.get_1hop_neighbors(["skill::sqlite-expert"], verified_only=True)
        neighbor_ids = [n["canonical_id"] for n in neighbors]
        assert "skill::pytest-tdd" in neighbor_ids
        assert "skill::atomic-io" in neighbor_ids
        assert "mcp_tool::nonexistent-tool" not in neighbor_ids
        weights = [n["weight"] for n in neighbors]
        assert weights == sorted(weights, reverse=True)
        assert all(
            {"canonical_id", "edge_type", "weight", "via_id", "name", "key", "domain"} <= set(n.keys())
            for n in neighbors
        )

        only_subrouter = store.get_1hop_neighbors(
            ["skill::sqlite-expert"], edge_types=["subrouter_child"], verified_only=True
        )
        assert [n["canonical_id"] for n in only_subrouter] == ["skill::pytest-tdd"]

        all_neighbors = store.get_1hop_neighbors(["skill::sqlite-expert"], verified_only=False)
        assert any(n["canonical_id"] == "mcp_tool::nonexistent-tool" for n in all_neighbors)


def test_search_fts_porter_tokenizer_and_ranking(tmp_path):
    vault = _create_synthetic_vault(tmp_path)
    build_unified_store(vault)

    with UnifiedStore(vault) as store:
        hits = store.search_fts("fixture pytest", limit=5)
        assert len(hits) >= 1
        assert hits[0]["canonical_id"] == "skill::pytest-tdd"

        hits_sql = store.search_fts("fts5 schema", limit=5)
        assert len(hits_sql) >= 1
        assert hits_sql[0]["canonical_id"] == "skill::sqlite-expert"

        assert isinstance(store.search_fts('sqlite: "wal" (OR) *', limit=5), list)


def test_atomic_build_failure_preserves_existing_db_and_cleans_temp(tmp_path):
    vault = _create_synthetic_vault(tmp_path)
    build_unified_store(vault)
    db_path = vault / "output" / "capwiki.sqlite"
    original_bytes = db_path.read_bytes()

    with mock.patch("capwiki.core.unified_store._populate_receipts", side_effect=RuntimeError("boom")):
        with pytest.raises(RuntimeError, match="boom"):
            build_unified_store(vault)

    assert db_path.read_bytes() == original_bytes
    leftovers = list((vault / "output").glob("capwiki.sqlite.tmp.*"))
    assert leftovers == []


def test_cli_build_and_stats_return_valid_json(tmp_path):
    vault = _create_synthetic_vault(tmp_path)
    repo_root = Path(__file__).resolve().parents[1]
    env = {**os.environ, "PYTHONPATH": str(repo_root / "src")}

    build_proc = subprocess.run(
        [sys.executable, "-m", "capwiki.core.unified_store", "build", "--vault", str(vault)],
        cwd=str(repo_root),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert build_proc.returncode == 0, build_proc.stderr
    build_data = json.loads(build_proc.stdout)
    assert build_data["schema_version"] == "archb-v1"
    assert build_data["entities"] == 4

    stats_proc = subprocess.run(
        [sys.executable, "-m", "capwiki.core.unified_store", "stats", "--vault", str(vault)],
        cwd=str(repo_root),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert stats_proc.returncode == 0, stats_proc.stderr
    stats_data = json.loads(stats_proc.stdout)
    assert stats_data["entities"] == 4
    assert stats_data["journal_mode"].lower() == "wal"


def test_gateway_plugins_without_path_and_1hop_preslice_limit(tmp_path):
    vault = _create_synthetic_vault(tmp_path)
    gw_db = vault / "output" / "skill_gateway.sqlite"
    gw = configure_sqlite_connection(sqlite3.connect(gw_db, timeout=30.0))
    gw.executescript(
        """
        CREATE TABLE gateway_plugins (
            plugin_id TEXT PRIMARY KEY,
            key TEXT NOT NULL
        );
        INSERT INTO gateway_plugins VALUES ('plugin::legacy/storage-kit', 'storage-kit');
        """
    )
    gw.commit()
    gw.close()

    report = build_unified_store(vault)
    assert report["entities"] == 4

    with UnifiedStore(vault) as store:
        top1 = store.get_1hop_neighbors(["skill::sqlite-expert"], verified_only=True, limit=1)
        assert len(top1) == 1
        assert top1[0]["canonical_id"] == "skill::pytest-tdd"
        assert top1[0]["edge_type"] == "subrouter_child"


def test_build_unified_store_succeeds_while_reader_holds_db_open(tmp_path):
    """Windows regression: live open reader on capwiki.sqlite must not break rebuild."""
    vault = _create_synthetic_vault(tmp_path)
    report1 = build_unified_store(vault)
    assert report1["entities"] == 4

    with UnifiedStore(vault) as live_reader:
        assert live_reader.get_entity("sqlite-expert") is not None

        inv_path = vault / "output" / "phase0-canonical-inventory.json"
        inv_data = json.loads(inv_path.read_text(encoding="utf-8"))
        inv_data["items"].append(
            {
                "canonical_id": "skill::café-routing",
                "kind": "skill",
                "key": "café-routing",
                "name": "café-routing",
                "namespace": "active",
                "description": "Résumé and café Unicode FTS5 tokenization test.",
                "source": "antigravity_active",
                "source_path": str(vault / "active" / "cafe-routing" / "SKILL.md"),
                "resolved_path": str(vault / "active" / "cafe-routing" / "SKILL.md"),
                "digest": "dig_cafe_1",
                "compliance": "STANDARD",
                "domain": "testing",
                "mirrors": [],
            }
        )
        inv_path.write_text(json.dumps(inv_data, indent=2, ensure_ascii=False), encoding="utf-8")

        report2 = build_unified_store(vault)
        assert report2["entities"] == 5

        leftovers = list((vault / "output").glob("capwiki.sqlite.tmp.*"))
        assert leftovers == []

        ent = live_reader.get_entity("skill::café-routing")
        assert ent is not None
        hits = live_reader.search_fts("résumé café", limit=5)
        assert any(h["canonical_id"] == "skill::café-routing" for h in hits)
