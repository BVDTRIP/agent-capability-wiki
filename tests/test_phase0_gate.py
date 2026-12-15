"""TDD tests for Phase 0 Task 7: Gate 0.7 evaluator and completion report."""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from capwiki.core.phase0_gate import evaluate_phase0_gate
from capwiki.core.phase0_inventory import init_queue_db
from capwiki.core.phase0_schema import render_v2_card


def _build_minimal_passing_vault(tmp_path: Path) -> Path:
    vault = tmp_path / "vault"
    output_dir = vault / "output"
    wiki_dir = vault / "wiki"
    output_dir.mkdir(parents=True, exist_ok=True)
    (wiki_dir / "entities" / "capabilities").mkdir(parents=True, exist_ok=True)
    (wiki_dir / "concepts" / "domains").mkdir(parents=True, exist_ok=True)
    (wiki_dir / "synthesis").mkdir(parents=True, exist_ok=True)

    # Create a real source file
    src_file = tmp_path / "sources" / "alpha" / "SKILL.md"
    src_file.parent.mkdir(parents=True, exist_ok=True)
    src_file.write_text("---\nname: alpha\ndescription: Alpha skill\n---\n# Alpha\n", encoding="utf-8")

    item = {
        "canonical_id": "skill::alpha",
        "kind": "skill",
        "key": "alpha",
        "name": "alpha",
        "namespace": "cold",
        "description": "Alpha skill",
        "source": "cold",
        "source_path": str(src_file),
        "resolved_path": str(src_file),
        "digest": "abc123",
        "compliance": "STANDARD",
        "plugin": "",
        "version": "1.0.0",
        "mirrors": [],
        "aliases": ["alpha-alias"],
        "catalogs": ["cold_index", "awesome_index"],
        "is_homonym": False,
    }

    inventory = {
        "generated_at": "2026-12-13T00:00:00+00:00",
        "vault": str(vault),
        "unique_elaborable_denominator": 1,
        "denominator": 1,
        "by_kind": {"skill": 1},
        "duplicates_consolidated": 2,
        "yaml_missing_recovered": 0,
        "non_elaborable_count": 1,
        "cold_index_total": 2,
        "awesome_index_total": 1,
        "catalog_coverage": {
            "cold_index": {"total": 2, "ok": 1, "missing": 1},
            "awesome_index": {"total": 1, "ok": 1},
        },
        "non_elaborable": [
            {
                "kind": "skill",
                "name": "missing-skill",
                "path": str(tmp_path / "missing" / "SKILL.md"),
                "source": "cold_index",
                "reason": "MISSING",
                "details": "Catalog entry in cold_index has status MISSING",
            }
        ],
        "items": [item],
    }
    (output_dir / "phase0-canonical-inventory.json").write_text(
        json.dumps(inventory, indent=2), encoding="utf-8"
    )

    db_path = output_dir / "phase0-queue.sqlite"
    init_queue_db(db_path, inventory)
    conn = sqlite3.connect(db_path)
    with conn:
        conn.execute("UPDATE queue_items SET status = 'DONE' WHERE canonical_id = 'skill::alpha'")
    conn.close()

    recon = {
        "generated_at": "2026-12-13T00:00:00+00:00",
        "vault": str(vault),
        "counts": {
            "total_inventory_items": 1,
            "carbon_entries_processed": 1,
            "matched_valid": 1,
            "contradictions": 0,
            "obsolete_not_found": 0,
            "unmatched_needs_fresh_extraction": 0,
            "verified_relations": 1,
        },
        "matched_valid": {
            "skill::alpha": {
                "canonical_id": "skill::alpha",
                "summary": "Alpha skill",
                "provenance": "carbon_semantic_index",
            }
        },
        "contradictions": [],
        "obsolete_not_found": [],
        "unmatched_needs_fresh_extraction": [],
        "verified_relations": [
            {
                "source": "skill::alpha",
                "target": "skill::alpha",
                "relation_type": "graph_neighbor",
                "provenance": "carbon_semantic_index",
            }
        ],
    }
    (output_dir / "phase0-carbon-reconciliation.json").write_text(
        json.dumps(recon, indent=2), encoding="utf-8"
    )

    # Write a valid v2 entity card
    valid_targets = {"entities/capabilities/alpha", "alpha", "concepts/domains/ai-and-agents", "ai-and-agents"}
    card_md = render_v2_card(
        item=item,
        carbon_data={
            "summary": "Alpha skill",
            "aliases": ["alpha-alias"],
            "domains": ["ai-and-agents"],
            "carbon_status": "VERIFIED_MATCH",
            "graphify_status": "VERIFIED_RELATIONS",
        },
        relations=["concepts/domains/ai-and-agents"],
        valid_targets=valid_targets,
        extracted={"summary": "Alpha skill"},
    )
    (wiki_dir / "entities" / "capabilities" / "alpha.md").write_text(card_md, encoding="utf-8")

    # Write a valid domain graph page linking to alpha
    domain_md = (
        "---\n"
        "title: AI and Agents\n"
        "category: concept\n"
        "summary: Domain page\n"
        "tags: [domain]\n"
        "sources: 1\n"
        "updated: 2026-12-13\n"
        "---\n\n"
        "# AI and Agents\n\n"
        "- [[entities/capabilities/alpha]]\n"
    )
    (wiki_dir / "concepts" / "domains" / "ai-and-agents.md").write_text(domain_md, encoding="utf-8")

    return vault


def test_gate_fails_if_any_broken_link_or_pending_item_exists(tmp_path: Path) -> None:
    vault = _build_minimal_passing_vault(tmp_path)

    # 1) Inject a broken wikilink into a wiki page
    domain_file = vault / "wiki" / "concepts" / "domains" / "ai-and-agents.md"
    domain_file.write_text(
        domain_file.read_text(encoding="utf-8") + "\n- [[entities/capabilities/non-existent-card]]\n",
        encoding="utf-8",
    )

    # 2) Set queue item back to PENDING
    db_path = vault / "output" / "phase0-queue.sqlite"
    conn = sqlite3.connect(db_path)
    with conn:
        conn.execute("UPDATE queue_items SET status = 'PENDING' WHERE canonical_id = 'skill::alpha'")
    conn.close()

    report = evaluate_phase0_gate(vault)
    assert report["passed"] is False
    assert report["criteria"]["broken_links"]["passed"] is False
    assert report["criteria"]["broken_links"]["count"] >= 1
    assert report["criteria"]["queue_exhausted"]["passed"] is False
    assert report["criteria"]["queue_exhausted"]["pending"] == 1


def test_gate_passes_only_when_all_11_criteria_are_met(tmp_path: Path) -> None:
    vault = _build_minimal_passing_vault(tmp_path)

    report = evaluate_phase0_gate(vault)
    assert len(report["criteria"]) == 11
    expected_keys = {
        "cold_index_coverage",
        "awesome_index_coverage",
        "distinct_capabilities_coverage",
        "verifiable_provenance",
        "duplicates_consolidated",
        "carbon_patrimony",
        "graphify_patrimony",
        "broken_links",
        "missing_or_unauthorized_recorded",
        "unverifiable_flagged",
        "queue_exhausted",
    }
    assert set(report["criteria"].keys()) == expected_keys
    assert report["passed"] is True
    for key, crit in report["criteria"].items():
        assert crit["passed"] is True, f"Criterion {key} failed: {crit}"
