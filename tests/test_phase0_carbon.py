from __future__ import annotations

import hashlib
import json
from pathlib import Path

from capwiki.core.phase0_carbon import reconcile_carbon_graphify


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2), encoding="utf-8")


def test_reuses_valid_carbon_metadata_when_source_matches(tmp_path: Path) -> None:
    vault = tmp_path / "vault"
    skill_a = tmp_path / "sources" / "alpha" / "SKILL.md"
    skill_b = tmp_path / "sources" / "beta" / "SKILL.md"
    skill_a.parent.mkdir(parents=True, exist_ok=True)
    skill_b.parent.mkdir(parents=True, exist_ok=True)

    content_a = "---\nname: alpha\ndescription: Alpha skill\n---\n# Alpha\n"
    content_b = "---\nname: beta\ndescription: Beta skill\n---\n# Beta\n"
    skill_a.write_bytes(content_a.encode("utf-8"))
    skill_b.write_bytes(content_b.encode("utf-8"))

    digest_a = _sha256(content_a)
    digest_b = _sha256(content_b)

    inventory = {
        "items": [
            {
                "canonical_id": "skill::alpha",
                "kind": "skill",
                "key": "alpha",
                "name": "alpha",
                "namespace": "antigravity_warm",
                "source_path": str(skill_a),
                "resolved_path": str(skill_a),
                "digest": digest_a,
            },
            {
                "canonical_id": "skill::beta",
                "kind": "skill",
                "key": "beta",
                "name": "beta",
                "namespace": "antigravity_warm",
                "source_path": str(skill_b),
                "resolved_path": str(skill_b),
                "digest": digest_b,
            },
        ]
    }

    carbon_index = {
        "alpha": {
            "name": "alpha",
            "source_revision": digest_a,
            "provenance": "active_overlay",
            "domains": ["ai", "routing"],
            "capabilities": ["Routes AI requests cleanly"],
            "aliases": ["alpha-router", "a-route"],
            "when_to_use": ["When routing AI calls"],
            "graph_community": "Ai / Routing",
            "graph_neighbors": ["beta", "non_existent_ghost"],
        }
    }
    _write_json(vault / "output" / "carbon-semantic-index.json", carbon_index)

    result = reconcile_carbon_graphify(vault, inventory)

    assert "skill::alpha" in result["matched_valid"]
    entry = result["matched_valid"]["skill::alpha"]
    assert entry["summary"] == "Routes AI requests cleanly"
    assert entry["aliases"] == ["alpha-router", "a-route"]
    assert entry["domains"] == ["ai", "routing"]
    assert entry["provenance"] == "active_overlay"
    assert entry["graph_neighbors"] == ["skill::beta"]
    assert result["contradictions"] == []
    assert result["obsolete_not_found"] == []
    assert len(result["verified_relations"]) == 1
    assert result["verified_relations"][0]["source"] == "skill::alpha"
    assert result["verified_relations"][0]["target"] == "skill::beta"
    assert [x["canonical_id"] for x in result["unmatched_needs_fresh_extraction"]] == ["skill::beta"]


def test_flags_contradiction_when_source_diverges(tmp_path: Path) -> None:
    vault = tmp_path / "vault"
    skill_path = tmp_path / "sources" / "graphify-router" / "SKILL.md"
    skill_path.parent.mkdir(parents=True, exist_ok=True)

    live_content = "---\nname: graphify-router\ndescription: Updated live router\n---\n# New\n"
    skill_path.write_bytes(live_content.encode("utf-8"))
    live_digest = _sha256(live_content)
    stale_carbon_digest = _sha256("old content")

    inventory = {
        "items": [
            {
                "canonical_id": "skill::graphify-router",
                "kind": "skill",
                "key": "graphify-router",
                "name": "graphify-router",
                "namespace": "antigravity_warm",
                "source_path": str(skill_path),
                "resolved_path": str(skill_path),
                "digest": live_digest,
            }
        ]
    }

    carbon_index = {
        "graphify-router": {
            "name": "graphify-router",
            "source_revision": stale_carbon_digest,
            "provenance": "active_overlay",
            "domains": ["routing"],
            "capabilities": ["Old router capability"],
            "aliases": ["gr"],
            "graph_neighbors": [],
        }
    }
    _write_json(vault / "output" / "carbon-semantic-index.json", carbon_index)

    result = reconcile_carbon_graphify(vault, inventory)

    assert "skill::graphify-router" not in result["matched_valid"]
    assert len(result["contradictions"]) == 1
    c = result["contradictions"][0]
    assert c["canonical_id"] == "skill::graphify-router"
    assert c["carbon_revision"] == stale_carbon_digest
    assert c["live_digest"] == live_digest
    assert c["reason"] == "SOURCE_DIGEST_DIVERGED"
    assert "Contradiction:" in c["inline_warning"]
    assert [x["canonical_id"] for x in result["unmatched_needs_fresh_extraction"]] == [
        "skill::graphify-router"
    ]


def test_classifies_obsolete_carbon_entries_without_creating_ghosts(tmp_path: Path) -> None:
    vault = tmp_path / "vault"
    missing_path = tmp_path / "sources" / "removed-skill" / "SKILL.md"

    inventory = {
        "items": [
            {
                "canonical_id": "skill::removed-skill",
                "kind": "skill",
                "key": "removed-skill",
                "name": "removed-skill",
                "namespace": "cold",
                "source_path": str(missing_path),
                "resolved_path": str(missing_path),
                "digest": _sha256("removed"),
            }
        ]
    }

    carbon_index = {
        "ghost-only": {
            "name": "ghost-only",
            "source_revision": _sha256("ghost"),
            "provenance": "cold_semantic_index",
            "domains": ["legacy"],
            "capabilities": ["Ghost capability"],
            "aliases": [],
            "graph_neighbors": [],
        },
        "removed-skill": {
            "name": "removed-skill",
            "source_revision": _sha256("removed"),
            "provenance": "cold_semantic_index",
            "domains": ["legacy"],
            "capabilities": ["Removed capability"],
            "aliases": [],
            "graph_neighbors": [],
        },
    }
    migration_matrix = {
        "samples": {
            "obsolete": [
                {"name": "changelog", "source": "cold_semantic_index", "status": "NOT_FOUND"}
            ]
        }
    }
    _write_json(vault / "output" / "carbon-semantic-index.json", carbon_index)
    _write_json(vault / "output" / "semantic-migration-matrix.json", migration_matrix)

    result = reconcile_carbon_graphify(vault, inventory)

    assert result["matched_valid"] == {}
    obsolete_names = {entry["name"] for entry in result["obsolete_not_found"]}
    assert obsolete_names == {"ghost-only", "removed-skill", "changelog"}
    assert all(entry["status"] == "NOT_FOUND" for entry in result["obsolete_not_found"])
    # Ghost entries must never leak into unmatched_needs_fresh_extraction
    unmatched_ids = {x["canonical_id"] for x in result["unmatched_needs_fresh_extraction"]}
    assert "ghost-only" not in unmatched_ids
    assert "changelog" not in unmatched_ids

def test_original_batch_concurrency_consent_and_cache(tmp_path, monkeypatch):
    import asyncio
    import re

    from capwiki.semantic.overlay import build_semantic_overlay

    batches = []
    active = peak = 0

    async def carbon(prompt, **options):
        nonlocal active, peak
        assert options["project"] == "synthetic-project"
        assert options["remote_consent_granted"] is True
        keys = re.findall(r"^### SKILL: (\S+) \(name:", prompt, re.M)
        batches.append(keys)
        active += 1
        peak = max(active, peak)
        await asyncio.sleep(0)
        active -= 1
        return {"skills": {key: {"aliases": [f"semantic alias {key}"]} for key in keys}}

    monkeypatch.setattr("capwiki.semantic.carbon_client.call_carbon_json", carbon)
    skills = [
        {"canonical_id": f"skill::fixture-{i}", "name": f"fixture-{i}", "content": "synthetic content", "sha256": str(i)}
        for i in range(10)
    ]
    options = dict(
        overlay_path=tmp_path / "overlay.json", cache_path=tmp_path / "cache.json",
        enrich_provider="vertex_carbon", vertex_project="synthetic-project",
    )
    denied = build_semantic_overlay(skills, **options)
    assert not batches
    assert all(record["enrichment_level"] == "deterministic_l1" for record in denied["skills"])
    result = build_semantic_overlay(skills, **options, remote_consent_granted=True)
    assert sorted(map(len, batches)) == [1, 3, 3, 3]
    assert peak == 3
    assert all(record["enrichment_level"] == "llm_vertex_carbon" for record in result["skills"])
    result = build_semantic_overlay(skills, **options, remote_consent_granted=True)
    assert result["cache_hits"] == 10 and len(batches) == 4
