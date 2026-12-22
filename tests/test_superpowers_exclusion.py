import hashlib
from contextlib import closing

from capwiki.core.inventory import ensure_fresh_inventory, open_inventory
from capwiki.core.registry import Registry
from capwiki.core.retrieval import load_workflows
from capwiki.mcp import server


def _write_skill(folder, description):
    folder.mkdir(parents=True)
    path = folder / "SKILL.md"
    path.write_text(f"---\nname: shared-name\ndescription: {description}\n---\n", encoding="utf-8")
    (folder / "example.md").write_text(description, encoding="utf-8")
    return path


def test_legacy_mcp_scan_lookup_and_resource_block_all_plugin_revisions(tmp_path, monkeypatch):
    cache = tmp_path / ".codex/plugins/cache"
    plugin_paths = [
        _write_skill(cache / market / plugin / version / "skills/shared-name", "fixture plugin copy")
        for market, plugin, version in (
            ("market-a", "superpowers", "1.0"),
            ("market-b", "Superpowers", "9.0"),
        )
    ]
    other = _write_skill(tmp_path / "custom/superpowers/shared-name", "fixture independent copy")
    vault = tmp_path / "vault"
    monkeypatch.setattr(server, "VAULT", vault)
    monkeypatch.setattr("capwiki.core.inventory.ROOTS", [("plugin_cache", cache), ("custom", other.parent.parent)])
    monkeypatch.setattr("capwiki.core.inventory.CATALOGS", [])
    monkeypatch.setattr(server, "load_antigravity_catalog", dict)
    monkeypatch.setenv("CAPABILITY_WIKI_NO_TELEMETRY", "1")

    ensure_fresh_inventory(vault)
    with closing(open_inventory(vault)) as registry:
        assert [row["path"] for row in registry.db.execute("SELECT path FROM skills")] == [str(other)]
    for identifier in ("superpowers:shared-name", "market-a/superpowers@1.0:shared-name",
                       "skill::plugin_cache/superpowers/shared-name"):
        assert server.read_skill(identifier).is_error
        assert server.read_skill_resource(identifier, "example.md").is_error
    result = server.read_skill("shared-name")
    assert not result.is_error
    assert "fixture independent copy" in result.content[0].text
    assert all(path.is_file() for path in plugin_paths)


def test_stale_registry_plugin_provenance_blocks_same_name_lookup(tmp_path):
    blocked = _write_skill(tmp_path / "old-cache/shared-name", "fixture plugin copy")
    allowed = _write_skill(tmp_path / "other/shared-name", "fixture independent copy")
    with closing(Registry()) as registry:
        for plugin, path in (("Superpowers", blocked), ("", allowed)):
            registry.db.execute("INSERT INTO skills VALUES (?,?,?,?,?,?,?,?,?,?,?)", (
                "shared-name", "shared-name", "", "plugin_cache", plugin, "1",
                str(path), hashlib.sha256(path.read_bytes()).hexdigest(), 0, 0, "STANDARD",
            ))
        assert [match["path"] for match in registry.resolve(["shared-name"])[0]["matches"]] == [str(allowed)]


def test_bundled_workflows_exclude_superpowers_templates():
    assert {workflow["id"] for workflow in load_workflows()}.isdisjoint({
        "debugging-and-regression", "plan-and-execute", "code-review-and-merge",
    })


def test_blocks_repackaged_superpowers_skills_without_banning_independent_homonyms(tmp_path):
    from capwiki.core.source_policy_superpowers import excluded_path

    assert excluded_path(tmp_path / "plugins/superpowers/skills/another-one/SKILL.md")
    assert excluded_path(tmp_path / "antigravity-awesome-skills/skills/writing-plans/SKILL.md")
    assert excluded_path(tmp_path / "opencode/skills/writing-plans/SKILL.md")
    assert excluded_path(tmp_path / "cold-skills/writing-skills/SKILL.md")
    assert not excluded_path(tmp_path / "my-project/writing-plans/SKILL.md")


def test_existing_fts_row_cannot_bypass_source_exclusion(tmp_path, monkeypatch):
    import json
    from types import SimpleNamespace
    from capwiki.core.wiki_index import WikiIndex

    page = tmp_path / "stale.md"
    row = {
        "canonical_id": "skill::writing-plans",
        "kind": "skill",
        "metadata": json.dumps({
            "title": "writing-plans",
            "canonical_id": "skill::writing-plans",
            "source_path": str(tmp_path / ".codex/plugins/cache/market/superpowers/1.0/skills/writing-plans/SKILL.md"),
        }),
    }
    (tmp_path / "output").mkdir()
    with closing(Registry()) as registry, closing(WikiIndex(tmp_path, registry)) as index:
        monkeypatch.setattr(index, "_current_page", lambda _: page)
        index.inventory = SimpleNamespace(match_card=lambda _: None)
        assert index.evaluate(row) is None


def test_plugin_metadata_filters_superpowers_from_custom_marketplace_root(tmp_path):
    root = tmp_path / "custom-market-root"
    skill = root / "market" / "superpowers" / "5.0" / "skills" / "sample"
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text("---\nname: sample\ndescription: example\n---\n", encoding="utf-8")
    with closing(Registry()) as registry:
        registry.scan([("plugin_cache", root)])
        assert registry.db.execute("SELECT COUNT(*) FROM skills").fetchone()[0] == 0
