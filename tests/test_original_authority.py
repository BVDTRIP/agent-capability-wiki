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


def test_original_wiki_alias_and_exclusion_are_shared_across_surfaces(tmp_path, monkeypatch, capsys):
    from capwiki.mcp import server
    from capwiki.core.inventory import open_inventory
    from capwiki.core.wiki_index import WikiIndex
    from contextlib import closing
    from starlette.testclient import TestClient
    from capwiki.ui_server.app import create_app
    import yaml

    root = tmp_path / "source"
    root.mkdir()
    (root / "SKILL.md").write_text("---\nname: reef-map\ndescription: coastal reef mapping\n---\n", encoding="utf-8")
    paths = InstancePaths.resolve(tmp_path / "instance")
    CapWikiConfig(sources=[SourceRoot(name="sample", path=str(root))]).save(paths.config_file)
    engine = CapWikiEngine(paths)
    assert engine.scan_and_sync()["scan_complete"]
    card = paths.capabilities_dir / "reef-map.md"
    fields, body, error = _parse_frontmatter(card.read_text(encoding="utf-8"))
    assert not error
    fields["aliases"] = [*fields["aliases"], "pelagic-route"]
    card.write_text("---\n" + yaml.safe_dump(fields, allow_unicode=True) + "---\n" + body, encoding="utf-8")
    with closing(open_inventory(paths.root)) as reg, closing(WikiIndex(paths.root, reg)) as index:
        index.refresh()
    monkeypatch.setattr(server, "VAULT", paths.root)
    monkeypatch.setenv("CAPABILITY_WIKI_NO_TELEMETRY", "1")
    app, token = create_app(paths)
    ui = TestClient(app)
    query = "pelagic-route"
    direct = engine.search(query, client="codex")
    assert direct["items"] and direct["items"][0]["name"] == "reef-map"
    cid = direct["items"][0]["canonical_id"]
    mcp = server.search_skills(query, client="codex").structured_content["run"]
    assert [item["canonicalId"] for item in mcp["items"]] == [cid]
    from capwiki.cli.main import main
    capsys.readouterr()
    assert main(["--instance", str(paths.root), "search", query, "--client", "codex", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["items"][0]["canonical_id"] == cid
    assert main(["--instance", str(paths.root), "search", query, "--excluded", "pelagic-route", "--json"]) == 0
    assert not json.loads(capsys.readouterr().out)["items"]
    dashboard = ui.post("/api/search", headers={"X-CapWiki-Token": token}, json={"query": query, "client": "codex"})
    assert dashboard.json()["items"][0]["canonical_id"] == cid
    exclusion = "coastal reef mapping without reef-map"
    assert not engine.search(exclusion, client="codex")["items"]
    assert not server.search_skills(exclusion, client="codex").structured_content["run"]["items"]
    assert not ui.post("/api/search", headers={"X-CapWiki-Token": token}, json={"query": query, "excluded": ["pelagic-route"]}).json()["items"]


def test_semantic_cannot_bypass_original_binding(tmp_path, monkeypatch):
    from capwiki.semantic.providers import LocalHashEmbedProvider
    from capwiki.mcp import server

    root = tmp_path / "source"
    root.mkdir()
    source = root / "SKILL.md"
    source.write_text("---\nname: reef-map\ndescription: coastal reef mapping\n---\n", encoding="utf-8")
    paths = InstancePaths.resolve(tmp_path / "instance")
    cfg = CapWikiConfig(sources=[SourceRoot(name="sample", path=str(root))])
    cfg.semantic.provider = "local_hash"
    cfg.save(paths.config_file)
    engine = CapWikiEngine(paths)
    assert engine.scan_and_sync()["vectors_updated"] == 1
    monkeypatch.setattr(server, "VAULT", paths.root)
    monkeypatch.setenv("CAPABILITY_WIKI_NO_TELEMETRY", "1")
    query = "coastal reef mapping"
    assert engine.search(query)["items"]
    card = paths.capabilities_dir / "reef-map.md"
    card.write_text(card.read_text(encoding="utf-8").replace("source_revision:", "invalid_revision:"), encoding="utf-8")
    assert not engine.search(query)["items"]
    result = server.search_skills(query, client="generic").structured_content["run"]
    assert not any(i.get("canonicalId") for i in result["items"])


def test_semantic_only_candidate_uses_same_verified_route(tmp_path, monkeypatch):
    from capwiki.semantic.providers import LocalHashEmbedProvider
    from capwiki.core import engine as engine_module
    from capwiki.mcp import server

    class FixtureProvider(LocalHashEmbedProvider):
        def embed(self, texts):
            return [[1.0, 0.0] if ("reef-map" in text or text == "pelagic cartography") else [0.0, 1.0] for text in texts]

    root = tmp_path / "source"
    for name, description in (("reef-map", "coastal reef mapping"), ("sql-audit", "database audit")):
        source = root / name / "SKILL.md"
        source.parent.mkdir(parents=True)
        source.write_text(f"---\nname: {name}\ndescription: {description}\n---\n", encoding="utf-8")
    paths = InstancePaths.resolve(tmp_path / "instance")
    cfg = CapWikiConfig(sources=[SourceRoot(name="sample", path=str(root))])
    cfg.semantic.provider = "local_hash"
    cfg.save(paths.config_file)
    provider = FixtureProvider(dim=2)
    monkeypatch.setattr(engine_module, "resolve_provider", lambda _: provider)
    engine = CapWikiEngine(paths)
    assert engine.scan_and_sync()["vectors_updated"] == 2
    monkeypatch.setattr(server, "VAULT", paths.root)
    monkeypatch.setenv("CAPABILITY_WIKI_NO_TELEMETRY", "1")
    query = "pelagic cartography"
    result = engine.search(query, client="generic")
    assert result["retrieval_mode"] == "hybrid"
    assert [i["name"] for i in result["items"]] == ["reef-map"]
    cid = result["items"][0]["canonical_id"]
    mcp = server.search_skills(query, client="generic").structured_content["run"]
    assert mcp["retrievalMode"] == "hybrid"
    assert [i["canonicalId"] for i in mcp["items"]] == [cid]
    assert not engine.search(query, excluded=[cid])["items"]
    assert not server.search_skills(query, client="generic", excluded=[cid]).structured_content["run"]["items"]


def test_explicit_homonyms_are_not_silently_disambiguated(tmp_path, monkeypatch):
    from capwiki.mcp import server
    root = tmp_path / "source"
    for sub, topic in (("one", "first reef"), ("two", "second river")):
        path = root / sub / "SKILL.md"
        path.parent.mkdir(parents=True)
        path.write_text(f"---\nname: mapping\ndescription: {topic}\n---\n", encoding="utf-8")
    paths = InstancePaths.resolve(tmp_path / "instance")
    CapWikiConfig(sources=[SourceRoot(name="sample", path=str(root))]).save(paths.config_file)
    engine = CapWikiEngine(paths)
    assert engine.scan_and_sync()["skills_indexed"] == 2
    ambiguous = engine.search("mapping", client="generic")
    assert ambiguous["requested"][0]["status"] == "AMBIGUOUS"
    assert not ambiguous["items"]
    ids = [row["canonical_id"] for row in json.loads((paths.root / "output/phase0-canonical-inventory.json").read_text(encoding="utf-8"))["items"]]
    assert len(ids) == 2
    direct = engine.search("", requested=ids)
    assert {row["canonical_id"] for row in direct["items"]} == set(ids)
    monkeypatch.setattr(server, "VAULT", paths.root)
    monkeypatch.setenv("CAPABILITY_WIKI_NO_TELEMETRY", "1")
    mcp = server.search_skills("", client="generic", requested=ids).structured_content["run"]
    assert {row["canonicalId"] for row in mcp["items"]} == set(ids)


def test_original_wiki_index_rejects_redirected_indexed_page(tmp_path):
    import os
    import subprocess
    from contextlib import closing
    from capwiki.core.inventory import open_inventory
    from capwiki.core.wiki_index import WikiIndex

    root = tmp_path / "source"
    root.mkdir()
    (root / "SKILL.md").write_text("---\nname: sample\ndescription: sample fixture\n---\n", encoding="utf-8")
    paths = InstancePaths.resolve(tmp_path / "instance")
    CapWikiConfig(sources=[SourceRoot(name="sample", path=str(root))]).save(paths.config_file)
    assert CapWikiEngine(paths).scan_and_sync()["scan_complete"]
    directory = paths.root / "wiki/concepts/domains/synthetic"
    directory.mkdir(parents=True, exist_ok=True)
    page = directory / "fixture.md"
    page.write_text("---\ntitle: abyssal sentinel\nsummary: abyssal sentinel\n---\n", encoding="utf-8")
    with closing(open_inventory(paths.root)) as reg, closing(WikiIndex(paths.root, reg)) as index:
        index.refresh()
        assert any(row["name"] == "abyssal sentinel" for row in index.search(["abyssal", "sentinel"], 10))
        outside = tmp_path / "outside"
        directory.rename(outside)
        try:
            directory.symlink_to(outside, target_is_directory=True)
        except OSError:
            if os.name != "nt":
                raise
            subprocess.run(["cmd", "/c", "mklink", "/J", str(directory), str(outside)], check=True, capture_output=True)
        assert not any(row["name"] == "abyssal sentinel" for row in index.search(["abyssal", "sentinel"], 10))
        index.refresh()
        assert not any(row["name"] == "abyssal sentinel" for row in index.search(["abyssal", "sentinel"], 10))


def test_corrupted_vectors_do_not_disable_original_lexical_route(tmp_path, monkeypatch):
    from capwiki.mcp import server
    root = tmp_path / "source"
    root.mkdir()
    (root / "SKILL.md").write_text("---\nname: reef-map\ndescription: coastal reef mapping\n---\n", encoding="utf-8")
    paths = InstancePaths.resolve(tmp_path / "instance")
    cfg = CapWikiConfig(sources=[SourceRoot(name="sample", path=str(root))])
    cfg.semantic.provider = "local_hash"
    cfg.save(paths.config_file)
    engine = CapWikiEngine(paths)
    assert engine.scan_and_sync()["vectors_updated"] == 1
    paths.vectors_db.write_bytes(b"synthetic corrupt database")
    before = paths.vectors_db.read_bytes()
    query = "coastal reef mapping"
    result = engine.search(query)
    assert result["retrieval_mode"] == "degraded_lexical"
    assert result["semantic_status"].startswith("failed:")
    assert result["items"][0]["name"] == "reef-map"
    monkeypatch.setattr(server, "VAULT", paths.root)
    monkeypatch.setenv("CAPABILITY_WIKI_NO_TELEMETRY", "1")
    run = server.search_skills(query, client="generic").structured_content["run"]
    assert run["retrievalMode"] == "degraded_lexical"
    assert run["semanticStatus"].startswith("failed:")
    assert run["items"][0]["canonicalId"] == result["items"][0]["canonical_id"]
    assert paths.vectors_db.read_bytes() == before
