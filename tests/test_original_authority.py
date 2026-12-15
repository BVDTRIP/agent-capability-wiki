import json
import sqlite3
from pathlib import Path

from capwiki.config.paths import InstancePaths
from capwiki.config.settings import CapWikiConfig, SourceRoot
from capwiki.core.engine import CapWikiEngine
from capwiki.core.phase0_batch import get_status
from capwiki.core.phase0_schema import _parse_frontmatter
from capwiki.core.registry import Registry


def test_facade_uses_original_inventory_and_cards(tmp_path):
    root = tmp_path / "skills"
    for sub, topic in [("one", "First"), ("two", "Second")]:
        path = root / sub / "SKILL.md"
        path.parent.mkdir(parents=True)
        path.write_text(f"---\nname: duplicate\ndescription: >-\n  {topic} purpose\n  detailed instructions\n---\n# Workflow\nDo the work.\n", encoding="utf-8")
    paths = InstancePaths.resolve(tmp_path / "instance")
    cfg = CapWikiConfig(sources=[SourceRoot(name="cold", path=str(root), tier="cold")])
    cfg.save(paths.config_file)
    engine = CapWikiEngine(paths)
    report = engine.scan_and_sync()
    assert report["skills_indexed"] == 2
    db = paths.root / "output/inventory.sqlite"
    assert db.is_file()
    registry = Registry(db)
    try:
        assert len(registry.resolve(["duplicate"])[0]["matches"]) == 2
    finally:
        registry.close()
    inventory = json.loads((paths.root / "output/phase0-canonical-inventory.json").read_text(encoding="utf-8"))
    assert len({item["canonical_id"] for item in inventory["items"]}) == 2
    assert get_status(paths.root / "output/phase0-queue.sqlite")["done"] == 2
    cards = list(paths.capabilities_dir.glob("*.md"))
    assert len(cards) == 2
    for card in cards:
        fields, _, error = _parse_frontmatter(card.read_text(encoding="utf-8"))
        assert not error
        assert fields["registry_id"] == fields["canonical_id"]
        assert "source_revision" in fields
    with sqlite3.connect(paths.retrieval_db) as conn:
        assert {r[0] for r in conn.execute("SELECT canonical_id FROM cap_fts")} == {i["canonical_id"] for i in inventory["items"]}


def test_native_search_does_not_read_external_symlink(tmp_path):
    import os
    import pytest
    from capwiki.core.native_retrieval import search
    root = tmp_path / "vault"
    wiki = root / "wiki"
    wiki.mkdir(parents=True)
    outside = tmp_path / "secret.md"
    outside.write_text("external sentinel xyzzysecret", encoding="utf-8")
    try:
        (wiki / "leak.md").symlink_to(outside)
    except OSError:
        if os.name == "nt":
            pytest.skip("File symlink privilege unavailable")
        raise
    assert not search(root, "xyzzysecret", 10)["hits"]

def test_selected_subset_preserves_shared_inventory(tmp_path):
    roots = []
    for name in ("alpha", "beta"):
        root = tmp_path / name
        root.mkdir()
        (root / "SKILL.md").write_text(
            f"---\nname: {name}\ndescription: Fixture {name}\n---\n# Workflow\nRead fixture.",
            encoding="utf-8",
        )
        roots.append(SourceRoot(name=name, path=str(root)))
    paths = InstancePaths.resolve(tmp_path / "instance")
    CapWikiConfig(sources=roots).save(paths.config_file)
    engine = CapWikiEngine(paths)
    assert engine.scan_and_sync()["skills_indexed"] == 2
    manifest = paths.root / "output/phase0-canonical-inventory.json"
    initial = manifest.read_bytes()
    result = engine.scan_and_sync(sources=roots[:1])
    assert result["source_errors"] == [{"error": "subset_would_replace_inventory"}]
    assert manifest.read_bytes() == initial


def test_curation_uses_the_canonical_bytes_already_verified(tmp_path, monkeypatch):
    from capwiki.core import engine as engine_module

    root = tmp_path / "skills"
    root.mkdir()
    source = root / "SKILL.md"
    source.write_text(
        "---\nname: revision-fixture\ndescription: Verified description\n---\n# Workflow\nOriginal text.",
        encoding="utf-8",
    )
    paths = InstancePaths.resolve(tmp_path / "instance")
    cfg = CapWikiConfig(sources=[SourceRoot(name="sample", path=str(root))])
    original_curate = engine_module.process_batch_curate

    def change_file_before_curation(*args, **kwargs):
        source.write_text(
            "---\nname: revision-fixture\ndescription: Mutated description\n---\n# Workflow\nChanged text.",
            encoding="utf-8",
        )
        return original_curate(*args, **kwargs)

    monkeypatch.setattr(engine_module, "process_batch_curate", change_file_before_curation)
    assert CapWikiEngine(paths, config=cfg).scan_and_sync()["scan_complete"] is True
    card = (paths.capabilities_dir / "revision-fixture.md").read_text(encoding="utf-8")
    assert "Original text." in card
    assert "Changed text." not in card


def test_explicit_mcp_discovery_returns_loadable_canonical_id(tmp_path, monkeypatch):
    from capwiki.mcp import server
    root = tmp_path / "synthetic"
    root.mkdir()
    source = root / "SKILL.md"
    source.write_text(
        "---\nname: tidal-gauge\ndescription: Calibrate tide gauges\n---\n# Workflow\nRead fixture.",
        encoding="utf-8",
    )
    paths = InstancePaths.resolve(tmp_path / "instance")
    CapWikiConfig(sources=[SourceRoot(name="sample", path=str(root))]).save(paths.config_file)
    assert CapWikiEngine(paths).scan_and_sync()["scan_complete"]
    monkeypatch.setattr(server, "VAULT", paths.root)
    monkeypatch.setenv("CAPABILITY_WIKI_NO_TELEMETRY", "1")
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    result = server.search_skills(query="calibrate tide gauges", requested=["tidal-gauge"], client="codex")
    item = next(i for i in result.structured_content["run"]["items"] if i["name"] == "tidal-gauge")
    manifest = json.loads((paths.root / "output/phase0-canonical-inventory.json").read_text(encoding="utf-8"))
    expected = next(i["canonical_id"] for i in manifest["items"] if i["name"] == "tidal-gauge")
    assert item["canonicalId"] == expected
    loaded = server.read_skill(item["canonicalId"], client="codex")
    assert not loaded.is_error
    assert "Read fixture." in loaded.content[0].text
