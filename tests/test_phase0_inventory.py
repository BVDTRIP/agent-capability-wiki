import hashlib
import json
import sqlite3
from pathlib import Path

from capwiki.core.phase0_inventory import build_canonical_inventory, init_queue_db


def _create_inventory_db(db_path: Path, skills=(), diagnostics=(), catalog_entries=(), aliases=()):
    db = sqlite3.connect(db_path)
    db.executescript(
        """
        CREATE TABLE skills(
            name TEXT, key TEXT, description TEXT, source TEXT,
            plugin TEXT, version TEXT, path TEXT PRIMARY KEY,
            digest TEXT, modified INTEGER, size INTEGER,
            compliance TEXT DEFAULT 'STANDARD'
        );
        CREATE TABLE diagnostics(path TEXT, error TEXT, cause TEXT DEFAULT 'SCAN_ERROR');
        CREATE TABLE catalog_entries(
            catalog TEXT, catalog_name TEXT, key TEXT, namespace TEXT,
            short_name TEXT, category TEXT, description TEXT,
            declared_path TEXT, resolved_path TEXT, status TEXT, compliance TEXT,
            PRIMARY KEY(catalog, catalog_name, declared_path)
        );
        CREATE TABLE aliases(
            alias_key TEXT, target_path TEXT, catalog TEXT, alias_name TEXT,
            PRIMARY KEY(alias_key, target_path)
        );
        """
    )
    if skills:
        db.executemany("INSERT INTO skills VALUES (?,?,?,?,?,?,?,?,?,?,?)", skills)
    if diagnostics:
        db.executemany("INSERT INTO diagnostics VALUES (?,?,?)", diagnostics)
    if catalog_entries:
        db.executemany("INSERT INTO catalog_entries VALUES (?,?,?,?,?,?,?,?,?,?,?)", catalog_entries)
    if aliases:
        db.executemany("INSERT INTO aliases VALUES (?,?,?,?)", aliases)
    db.commit()
    db.close()


def _setup_vault(tmp_path: Path):
    vault = tmp_path / "vault"
    (vault / "output").mkdir(parents=True)
    return vault


def test_deduplicates_exact_mirrors_preserving_aliases(tmp_path):
    vault = _setup_vault(tmp_path)
    digest = hashlib.sha256(b"same-skill-content").hexdigest()
    p_cold = str(tmp_path / "cold" / "alpha" / "SKILL.md")
    p_mirror = str(tmp_path / "cold_mirror" / "alpha" / "SKILL.md")

    _create_inventory_db(
        vault / "output" / "inventory.sqlite",
        skills=[
            ("alpha", "alpha", "Alpha skill", "cold", "", "", p_cold, digest, 100, 50, "STANDARD"),
            ("alpha", "alpha", "Alpha skill", "cold_mirror", "", "", p_mirror, digest, 100, 50, "STANDARD"),
        ],
        aliases=[
            ("alpha-alias", p_cold, "cold_index", "Alpha Alias"),
            ("alpha-mirror-alias", p_mirror, "awesome_index", "Alpha Mirror Alias"),
        ],
    )

    inv = build_canonical_inventory(vault)
    skill_items = [item for item in inv["items"] if item["kind"] == "skill"]
    assert len(skill_items) == 1
    assert inv["duplicates_consolidated"] == 1
    item = skill_items[0]
    assert item["canonical_id"] == "skill::alpha"
    assert item["source"] == "cold"
    assert len(item["mirrors"]) == 1
    assert item["mirrors"][0]["source"] == "cold_mirror"
    assert "alpha-alias" in item["aliases"]
    assert "alpha-mirror-alias" in item["aliases"]


def test_preserves_distinct_homonyms_with_different_digest(tmp_path):
    vault = _setup_vault(tmp_path)
    digest_a = hashlib.sha256(b"plugin-version-of-review").hexdigest()
    digest_b = hashlib.sha256(b"cold-version-of-review").hexdigest()

    _create_inventory_db(
        vault / "output" / "inventory.sqlite",
        skills=[
            ("code-review", "code-review", "Plugin code review", "plugin_cache", "fixture-reviews", "1.0", str(tmp_path / "p" / "SKILL.md"), digest_a, 100, 50, "STANDARD"),
            ("code-review", "code-review", "Cold code review", "cold", "", "", str(tmp_path / "c" / "SKILL.md"), digest_b, 100, 60, "STANDARD"),
        ],
    )

    inv = build_canonical_inventory(vault)
    skill_items = [item for item in inv["items"] if item["kind"] == "skill"]
    assert len(skill_items) == 2
    ids = {item["canonical_id"] for item in skill_items}
    namespaces = {item["namespace"] for item in skill_items}
    assert len(ids) == 2
    assert "plugin_cache/fixture-reviews" in namespaces
    assert "cold" in namespaces
    assert all(item["canonical_id"] != "skill::code-review" for item in skill_items)


def test_classifies_non_elaborable_without_counting_in_denominator(tmp_path):
    vault = _setup_vault(tmp_path)
    digest = hashlib.sha256(b"valid-skill").hexdigest()

    _create_inventory_db(
        vault / "output" / "inventory.sqlite",
        skills=[
            ("valid-skill", "valid-skill", "Valid", "cold", "", "", str(tmp_path / "valid" / "SKILL.md"), digest, 100, 50, "STANDARD"),
        ],
        diagnostics=[
            (str(tmp_path / "outside" / "SKILL.md"), "link target outside authorized roots", "OUTSIDE_BOUNDARY"),
            (str(tmp_path / "unreadable" / "SKILL.md"), "permission denied", "UNREADABLE"),
            (str(tmp_path / "bad_yaml" / "SKILL.md"), "yaml scanner error", "YAML_INVALID"),
        ],
        catalog_entries=[
            ("cold_index", "missing-skill", "missing-skill", "", "missing-skill", "cat", "desc", str(tmp_path / "missing" / "SKILL.md"), "", "MISSING", "MISSING"),
        ],
    )

    inv = build_canonical_inventory(vault)
    assert inv["unique_elaborable_denominator"] == 1
    assert inv["non_elaborable_count"] == 4
    reasons = {entry["reason"] for entry in inv["non_elaborable"]}
    assert {"OUTSIDE_BOUNDARY", "UNREADABLE", "YAML_INVALID", "MISSING"}.issubset(reasons)


def test_includes_all_capability_kinds(tmp_path):
    vault = _setup_vault(tmp_path)
    digest = hashlib.sha256(b"skill-one").hexdigest()

    _create_inventory_db(
        vault / "output" / "inventory.sqlite",
        skills=[
            ("skill-one", "skill-one", "Skill one", "antigravity_warm", "", "", str(tmp_path / "s1" / "SKILL.md"), digest, 100, 50, "STANDARD"),
        ],
    )
    (vault / "output" / "antigravity-client-catalog.json").write_text(
        json.dumps(
            {
                "status": "CONFIGURED",
                "client": "antigravity",
                "plugins": {"fixture-reviews": "INSTALLED"},
                "mcp_servers": {"fastsh": "CONFIGURED"},
                "cli": {"git": "INSTALLED"},
                "agents": {"rhymeforge-specialist": "INSTALLED"},
                "workflows": {"phase0-pipeline": "INSTALLED"},
                "specialist_resources": {"contexts-registry": "INSTALLED"},
            }
        ),
        encoding="utf-8",
    )

    inv = build_canonical_inventory(vault)
    for kind in ("skill", "plugin", "mcp", "cli", "agent", "workflow", "specialist_resource"):
        assert inv["by_kind"].get(kind, 0) >= 1, f"Missing capability kind: {kind}"

    q_summary = init_queue_db(vault / "output" / "phase0-queue.sqlite", inv)
    assert q_summary["total"] == inv["unique_elaborable_denominator"]
    assert q_summary["pending"] == inv["unique_elaborable_denominator"]
