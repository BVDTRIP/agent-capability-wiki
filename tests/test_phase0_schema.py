from pathlib import Path

from capwiki.core.phase0_schema import (
    REQUIRED_FRONTMATTER_KEYS,
    REQUIRED_SECTIONS,
    audit_existing_cards,
    render_v2_card,
    validate_wiki_card,
)


def _write_card(path: Path, content: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path


def test_rejects_auto_migrated_stub_missing_required_sections(tmp_path: Path):
    vault = tmp_path / "vault"
    cap_dir = vault / "wiki" / "entities" / "capabilities"
    stub = _write_card(
        cap_dir / "9router.md",
        """---
capability: "9router"
registry_id: "c7094592116a574ece996f4427dbce5287e762ffcaf20256c607564818d3a16c"
source_revision: "7ea1d4aeb8041a42e44f8d26f3c3c5ecfa52083b786751fa04a1081cd252b8c4"
summary: "Configures and connects to a local or remote 9Router AI gateway"
provenance: "active_overlay"
carbon_enriched: true
aliases:
  - "ninerouter"
---

# 9router

- **Provenance:** `active_overlay` (Carbon/Graphify migration)
- **Source Path:** `C:\\Users\\demo\\.gemini\\antigravity\\skills\\9router\\SKILL.md`
""",
    )

    result = validate_wiki_card(stub, valid_targets={"9router", "entities/capabilities/9router"})
    assert result["status"] in {"INCOMPLETE", "INVALID"}
    assert "title" in result["missing_frontmatter"]
    assert "category" in result["missing_frontmatter"]
    assert "updated" in result["missing_frontmatter"]
    assert len(result["missing_sections"]) == len(REQUIRED_SECTIONS)

    audit = audit_existing_cards(vault)
    assert audit["total"] == 1
    assert audit["counts"]["auto_migrated_needs_curation"] == 1
    assert "9router.md" in audit["buckets"]["auto_migrated_needs_curation"]


def test_accepts_complete_v2_card_with_valid_wikilinks(tmp_path: Path):
    item = {
        "canonical_id": "skill::antigravity/9router",
        "name": "9router",
        "kind": "skill",
        "namespace": "antigravity_warm",
        "registry_id": "c7094592116a574ece996f4427dbce5287e762ffcaf20256c607564818d3a16c",
        "source_path": r"C:\Users\demo\.gemini\antigravity\skills\9router\SKILL.md",
        "digest": "7ea1d4aeb8041a42e44f8d26f3c3c5ecfa52083b786751fa04a1081cd252b8c4",
        "version": "1.0.0",
        "aliases": ["ninerouter", "ai gateway"],
        "domains": ["ai", "routing"],
        "provenance": "antigravity_warm",
    }
    carbon_data = {
        "carbon_status": "MATCHED_VALID",
        "graphify_status": "VERIFIED",
        "summary": "Gateway AI locale/remoto compatibile OpenAI.",
    }
    extracted = {
        "description": "Configura e interroga il gateway 9Router.",
        "when_to_use": "Quando serve un endpoint AI unificato.",
        "when_not_to_use": "Quando si usa direttamente un SDK nativo senza proxy.",
        "examples": ["Configura NINEROUTER_URL per chiamate chat."],
        "terminology": ["IT: gateway modelli AI", "EN: OpenAI-compatible AI gateway"],
        "prerequisites": "Variabile NINEROUTER_URL configurata.",
        "limits": "Dipende dalla raggiungibilita del gateway.",
        "complements": ["entities/capabilities/demo-context-router"],
        "workflow": "Caricamento automatico da skill warm Antigravity.",
    }
    valid_targets = {
        "entities/capabilities/9router",
        "9router",
        "entities/capabilities/demo-context-router",
        "demo-context-router",
    }
    rendered = render_v2_card(
        item=item,
        carbon_data=carbon_data,
        relations=["entities/capabilities/demo-context-router"],
        valid_targets=valid_targets,
        extracted=extracted,
    )
    card_path = _write_card(tmp_path / "wiki" / "entities" / "capabilities" / "9router.md", rendered)

    result = validate_wiki_card(card_path, valid_targets=valid_targets)
    assert result["status"] == "VALID"
    assert result["missing_frontmatter"] == []
    assert result["missing_sections"] == []
    assert result["broken_links"] == []
    for key in REQUIRED_FRONTMATTER_KEYS:
        assert key in result["frontmatter"]


def test_detects_broken_wikilinks(tmp_path: Path):
    item = {
        "canonical_id": "skill::antigravity/sample",
        "name": "sample",
        "kind": "skill",
        "namespace": "antigravity_warm",
        "registry_id": "abc123",
        "source_path": r"C:\skills\sample\SKILL.md",
        "digest": "deadbeef",
        "version": "local",
        "aliases": ["sample-alias"],
        "domains": ["general"],
        "provenance": "antigravity_warm",
    }
    rendered = render_v2_card(
        item=item,
        carbon_data=None,
        relations=[],
        valid_targets={"entities/capabilities/valid-target"},
        extracted={"description": "Vedi [[non-existent-page]] e [[entities/capabilities/valid-target|Valid]]."},
    )
    card_path = _write_card(tmp_path / "wiki" / "entities" / "capabilities" / "sample.md", rendered)

    result = validate_wiki_card(
        card_path,
        valid_targets={"entities/capabilities/valid-target", "valid-target"},
    )
    assert result["status"] == "INVALID"
    assert "non-existent-page" in result["broken_links"]
    assert "entities/capabilities/valid-target" not in result["broken_links"]


def test_batch_target_snapshot_preserves_render_and_validation(tmp_path):
    from capwiki.core.phase0_schema import WikiLinkTargets

    raw = {" /entities/capabilities/reef.md|alias ", r"entities\capabilities\tide.md#heading", "double.md.md"}
    snapshot = WikiLinkTargets(raw)
    assert WikiLinkTargets(snapshot) is snapshot
    item = {"name": "sample", "canonical_id": "skill::sample", "source_path": "synthetic/SKILL.md", "digest": "fixture"}
    options = dict(item=item, carbon_data=None, relations=["entities/capabilities/reef", "entities/capabilities/tide"],
                   extracted={"description": "See [[double.md.md]] and [[missing]]."})
    expected = render_v2_card(valid_targets=raw, **options)
    assert render_v2_card(valid_targets=snapshot, **options) == expected
    card = _write_card(tmp_path / "sample.md", expected)
    validation = validate_wiki_card(card, raw)
    assert validation == validate_wiki_card(card, snapshot)
    assert validation["broken_links"] == ["missing"]
    raw.clear()
    assert validate_wiki_card(card, snapshot) == validation
