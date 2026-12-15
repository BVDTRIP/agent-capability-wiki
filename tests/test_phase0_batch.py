from __future__ import annotations

import hashlib
import json
import sqlite3
from pathlib import Path

import pytest

from capwiki.core.phase0_batch import (
    claim_batch,
    commit_batch,
    get_status,
    process_batch_curate,
    sync_incremental,
)
from capwiki.core.phase0_inventory import init_queue_db
from capwiki.core.phase0_schema import render_v2_card


def _make_sample_inventory(vault: Path) -> dict:
    skills_dir = vault / "raw_skills"
    skills_dir.mkdir(parents=True, exist_ok=True)

    s1 = skills_dir / "alpha" / "SKILL.md"
    s1.parent.mkdir(parents=True, exist_ok=True)
    s1_text = (
        "---\n"
        "name: alpha\n"
        "description: Alpha skill for testing workflows.\n"
        "---\n\n"
        "# Alpha\n\n"
        "Use this skill when you need to run alpha checks.\n"
        "Do not use for unrelated tasks.\n"
    )
    s1.write_text(s1_text, encoding="utf-8")

    s2 = skills_dir / "beta" / "SKILL.md"
    s2.parent.mkdir(parents=True, exist_ok=True)
    s2_text = (
        "---\n"
        "name: beta\n"
        "description: Beta skill for data analysis.\n"
        "---\n\n"
        "# Beta\n\n"
        "Analyze structured data tables.\n"
    )
    s2.write_text(s2_text, encoding="utf-8")

    d1 = hashlib.sha256(s1.read_bytes()).hexdigest()
    d2 = hashlib.sha256(s2.read_bytes()).hexdigest()

    return {
        "items": [
            {
                "canonical_id": "skill::alpha",
                "kind": "skill",
                "key": "alpha",
                "name": "alpha",
                "namespace": "antigravity_warm",
                "description": "Alpha skill for testing workflows.",
                "source": "antigravity_warm",
                "source_path": str(s1),
                "resolved_path": str(s1.resolve()),
                "digest": d1,
                "compliance": "STANDARD",
                "plugin": "",
                "version": "1.0.0",
                "mirrors": [],
                "aliases": ["alpha-tool"],
                "catalogs": ["cold_index"],
                "is_homonym": False,
            },
            {
                "canonical_id": "skill::beta",
                "kind": "skill",
                "key": "beta",
                "name": "beta",
                "namespace": "cold",
                "description": "Beta skill for data analysis.",
                "source": "cold",
                "source_path": str(s2),
                "resolved_path": str(s2.resolve()),
                "digest": d2,
                "compliance": "STANDARD",
                "plugin": "",
                "version": "1.0.0",
                "mirrors": [],
                "aliases": [],
                "catalogs": [],
                "is_homonym": False,
            },
        ]
    }


def _create_inventory_sqlite(vault: Path, skill_entries: list[tuple[str, str, Path, str]]) -> None:
    db_path = vault / "output" / "inventory.sqlite"
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path)
    try:
        with conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS skills (
                    name TEXT,
                    key TEXT,
                    description TEXT,
                    source TEXT,
                    plugin TEXT,
                    version TEXT,
                    path TEXT,
                    digest TEXT,
                    modified INTEGER,
                    size INTEGER,
                    compliance TEXT
                );
                CREATE TABLE IF NOT EXISTS diagnostics (
                    path TEXT,
                    cause TEXT,
                    error TEXT
                );
                CREATE TABLE IF NOT EXISTS catalog_entries (
                    catalog TEXT,
                    catalog_name TEXT,
                    short_name TEXT,
                    declared_path TEXT,
                    resolved_path TEXT,
                    status TEXT
                );
                CREATE TABLE IF NOT EXISTS aliases (
                    alias_key TEXT,
                    target_path TEXT
                );
                DELETE FROM skills;
                """
            )
            for name, key, path, desc in skill_entries:
                raw = path.read_bytes()
                digest = hashlib.sha256(raw).hexdigest()
                conn.execute(
                    """
                    INSERT INTO skills(name, key, description, source, plugin, version, path, digest, modified, size, compliance)
                    VALUES (?, ?, ?, 'antigravity_warm', '', '1.0', ?, ?, 0, ?, 'STANDARD')
                    """,
                    (name, key, desc, str(path), digest, len(raw)),
                )
    finally:
        conn.close()


def test_claim_and_commit_batch_is_idempotent_and_resumable(tmp_path: Path) -> None:
    vault = tmp_path / "vault"
    inv = _make_sample_inventory(vault)
    db_path = vault / "output" / "phase0-queue.sqlite"
    init_queue_db(db_path, inv)

    # Claim batch of 1
    batch_id_1, items_1 = claim_batch(db_path, batch_size=1)
    assert batch_id_1
    assert len(items_1) == 1
    claimed_cid = items_1[0]["canonical_id"]

    status_mid = get_status(db_path)
    assert status_mid["in_progress"] == 1
    assert status_mid["pending"] == 1

    # Write a valid v2 card for claimed item
    item_meta = next(i for i in inv["items"] if i["canonical_id"] == claimed_cid)
    card_path = vault / "wiki" / "entities" / "capabilities" / f"{item_meta['key']}.md"
    card_path.parent.mkdir(parents=True, exist_ok=True)
    card_md = render_v2_card(
        item=item_meta,
        carbon_data=None,
        relations=[],
        valid_targets={f"entities/capabilities/{item_meta['key']}"},
        extracted={"description": item_meta["description"]},
    )
    card_path.write_text(card_md, encoding="utf-8")

    res_1 = commit_batch(
        vault=vault,
        db_path=db_path,
        batch_id=batch_id_1,
        results=[{"canonical_id": claimed_cid, "card_path": str(card_path)}],
    )
    assert res_1["done"] == 1
    assert res_1["failed"] == 0

    # Idempotent re-commit does not duplicate or fail
    res_1_again = commit_batch(
        vault=vault,
        db_path=db_path,
        batch_id=batch_id_1,
        results=[{"canonical_id": claimed_cid, "card_path": str(card_path)}],
    )
    assert res_1_again["done"] == 1
    assert res_1_again["failed"] == 0

    # Resuming claims only the remaining pending item
    batch_id_2, items_2 = claim_batch(db_path, batch_size=10)
    assert len(items_2) == 1
    assert items_2[0]["canonical_id"] != claimed_cid


def test_commit_rejects_invalid_cards_and_records_failure(tmp_path: Path) -> None:
    vault = tmp_path / "vault"
    inv = _make_sample_inventory(vault)
    db_path = vault / "output" / "phase0-queue.sqlite"
    init_queue_db(db_path, inv)

    batch_id, items = claim_batch(db_path, batch_size=2)
    assert len(items) == 2

    # Card 1: broken wikilink
    bad_link_path = vault / "wiki" / "entities" / "capabilities" / "alpha.md"
    bad_link_path.parent.mkdir(parents=True, exist_ok=True)
    item0 = inv["items"][0]
    card0 = render_v2_card(
        item=item0,
        carbon_data=None,
        relations=[],
        valid_targets={"entities/capabilities/alpha"},
        extracted={"description": "See [[non-existent-target]] for details."},
    )
    bad_link_path.write_text(card0, encoding="utf-8")

    # Card 2: incomplete frontmatter
    bad_fm_path = vault / "wiki" / "entities" / "capabilities" / "beta.md"
    bad_fm_path.write_text("---\ntitle: beta\n---\n\n# beta\n", encoding="utf-8")

    res = commit_batch(
        vault=vault,
        db_path=db_path,
        batch_id=batch_id,
        results=[
            {"canonical_id": "skill::alpha", "card_path": str(bad_link_path)},
            {"canonical_id": "skill::beta", "card_path": str(bad_fm_path)},
        ],
    )
    assert res["done"] == 0
    assert res["failed"] == 2
    assert len(res["failures"]) == 2

    st = get_status(db_path)
    assert st["done"] == 0
    assert st["failed"] == 2


def test_sync_incremental_detects_new_and_modified_sources(tmp_path: Path) -> None:
    vault = tmp_path / "vault"
    raw_dir = vault / "raw_skills"
    raw_dir.mkdir(parents=True, exist_ok=True)

    s1 = raw_dir / "alpha" / "SKILL.md"
    s1.parent.mkdir(parents=True, exist_ok=True)
    s1.write_text("---\nname: alpha\ndescription: v1\n---\n# Alpha v1\n", encoding="utf-8")

    _create_inventory_sqlite(vault, [("alpha", "alpha", s1, "v1")])

    # Initial sync + mark alpha DONE
    sync_1 = sync_incremental(vault)
    assert sync_1["new_items"] == 1
    db_path = vault / "output" / "phase0-queue.sqlite"
    conn = sqlite3.connect(db_path)
    try:
        with conn:
            conn.execute("UPDATE queue_items SET status='DONE' WHERE canonical_id='skill::alpha'")
    finally:
        conn.close()

    # Modify alpha and add gamma
    s1.write_text("---\nname: alpha\ndescription: v2 updated\n---\n# Alpha v2\n", encoding="utf-8")
    s3 = raw_dir / "gamma" / "SKILL.md"
    s3.parent.mkdir(parents=True, exist_ok=True)
    s3.write_text("---\nname: gamma\ndescription: new skill\n---\n# Gamma\n", encoding="utf-8")
    _create_inventory_sqlite(
        vault,
        [
            ("alpha", "alpha", s1, "v2 updated"),
            ("gamma", "gamma", s3, "new skill"),
        ],
    )

    sync_2 = sync_incremental(vault)
    assert sync_2["new_items"] == 1
    assert sync_2["modified_items"] == 1

    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    try:
        rows = {r["canonical_id"]: r["status"] for r in conn.execute("SELECT canonical_id, status FROM queue_items")}
    finally:
        conn.close()

    assert rows["skill::alpha"] == "PENDING_UPDATE"
    assert rows["skill::gamma"] == "PENDING_UPDATE"


def test_process_batch_curate_end_to_end_with_contradiction(tmp_path: Path) -> None:
    vault = tmp_path / "vault"
    inv = _make_sample_inventory(vault)
    output_dir = vault / "output"
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "phase0-canonical-inventory.json").write_text(
        json.dumps(inv, indent=2), encoding="utf-8"
    )
    reconciliation = {
        "matched_valid": {
            "skill::beta": {
                "canonical_id": "skill::beta",
                "summary": "Carbon verified summary for beta.",
                "aliases": ["beta-carbon"],
                "domains": ["data-analysis"],
                "when_to_use": ["Use for tabular analysis"],
                "graph_neighbors": ["skill::alpha"],
                "provenance": "carbon_semantic_index",
                "validation_status": "VERIFIED_MATCH",
            }
        },
        "contradictions": [
            {
                "canonical_id": "skill::alpha",
                "reason": "SOURCE_DIGEST_DIVERGED",
                "inline_warning": "> ⚠️ Contradiction: Carbon source_revision (old123) diverges from live source digest (new456).",
            }
        ],
    }
    (output_dir / "phase0-carbon-reconciliation.json").write_text(
        json.dumps(reconciliation, indent=2), encoding="utf-8"
    )

    db_path = output_dir / "phase0-queue.sqlite"
    init_queue_db(db_path, inv)

    summary = process_batch_curate(vault=vault, batch_size=10)
    assert summary["claimed"] == 2
    assert summary["done"] == 2
    assert summary["failed"] == 0

    alpha_card = (vault / "wiki" / "entities" / "capabilities" / "alpha.md").read_text(encoding="utf-8")
    assert "> ⚠️ Contradiction:" in alpha_card

    beta_card = (vault / "wiki" / "entities" / "capabilities" / "beta.md").read_text(encoding="utf-8")
    assert "[[entities/capabilities/alpha]]" in beta_card
