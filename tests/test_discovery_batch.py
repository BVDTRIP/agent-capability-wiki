from capwiki.config.paths import InstancePaths
from capwiki.config.settings import CapWikiConfig, SourceRoot
from capwiki.core.engine import CapWikiEngine
from capwiki.mcp import server


def test_legacy_index_binds_name_only_memory_to_the_current_recommendation(tmp_path, monkeypatch):
    root = tmp_path / "skills"
    skill = root / "tidal-survey"
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text(
        "---\nname: tidal-survey\ndescription: tidal survey coastal bathymetry\n---\n", encoding="utf-8"
    )
    paths = InstancePaths.resolve(tmp_path / "instance")
    config = CapWikiConfig(sources=[SourceRoot(name="fixture", path=str(root), tier="warm")])
    assert CapWikiEngine(paths, config=config).scan_and_sync()["skills_indexed"] == 1
    # Keep only the legacy inventory and wiki visible to the MCP server.
    paths.retrieval_db.rename(tmp_path / "configured.sqlite")
    assert not paths.config_file.exists()
    roots = [("fixture", root)]
    monkeypatch.setattr("capwiki.core.inventory.ROOTS", roots)
    monkeypatch.setattr("capwiki.core.inventory.CATALOGS", [])
    monkeypatch.setattr("capwiki.core.wiki_index.ROOTS", roots)
    monkeypatch.setattr(server, "VAULT", paths.root)
    monkeypatch.setenv("CAPABILITY_WIKI_NO_TELEMETRY", "1")
    query = "tidal survey coastal bathymetry"
    (current,) = server.search_skills(query=query).structured_content["run"]["items"]
    assert current["canonicalId"] and current["contentSha256"]
    monkeypatch.setattr(server, "recall_memory_skills", lambda *args, **kwargs: [{"name": "tidal-survey"}])
    (item,) = server.search_skills(query=query).structured_content["run"]["items"]
    assert item["canonicalId"] == current["canonicalId"]
    assert item["canonicalSource"] == "router" and item["provenance"] == "MEM"
    assert item["contentSha256"] == current["contentSha256"]
    blocked = server.search_skills(query=query, excluded=[current["canonicalId"]])
    assert blocked.structured_content["run"]["items"] == []
    (hint,) = server.search_skills(query="unrelated").structured_content["run"]["items"]
    assert not hint["canonicalId"] and "canonicalSource" not in hint


def test_batch_canonical_memory_promotion_requires_unambiguous_identity():
    hint = {"name": "alpha", "source": "memory", "state": "memory_recall"}
    a = {"name": "alpha", "canonical_id": "skill::a/alpha", "source": "router", "state": "candidate"}
    b = {**a, "canonical_id": "skill::b/alpha"}
    assert server.group_candidates([[hint], [a]], [1, 1]) == [[], [a]]
    assert server.group_candidates([[hint, a], [b]], [1, 1]) == [[a], [b]]
    assert server.group_candidates([[hint]], [1]) == [[hint]]
    assert server.group_candidates([[hint, a]], [1]) == [[a]]  # No verified revision.
    verified = {**a, "content_sha256": "a" * 64}
    assert server.group_candidates([[hint, verified]], [1])[0][0]["canonical_source"] == "router"
    ambiguous_hint = {**hint, "possible_ids": {a["canonical_id"], b["canonical_id"]}}
    assert server.group_candidates([[ambiguous_hint, verified]], [1]) == [[verified]]


def test_batch_keeps_explicit_decisions_and_deduplicates_by_identity(monkeypatch, tmp_path):
    a = {"name": "alpha", "canonical_id": "skill::a/alpha", "source": "router", "state": "candidate"}
    b = {**a, "canonical_id": "skill::b/alpha"}
    missing = {"name": "missing", "status": "NOT_FOUND", "state": "empty", "source": "router"}
    conflict = {"name": "blocked", "status": "CONFLICT", "state": "error_fallback", "source": "router"}
    assert server.group_candidates([[missing, conflict, a], [a, b]], [1, 1]) == [[missing, conflict, a], [b]]
    assert server.group_candidates([[a], [a]], [1, 1]) == [[a], []]


def test_batch_uses_real_configured_verified_route(monkeypatch, tmp_path):
    roots = []
    for name, description in [
        ("sql-index", "Postgres SQL indexes query tuning schema"),
        ("web-access", "ARIA keyboard accessibility contrast focus"),
    ]:
        root = tmp_path / name
        root.mkdir()
        (root / "SKILL.md").write_text(f"---\\nname: {name}\\ndescription: {description}\\n---\\nBody\\n".replace("\\n", "\n"), encoding="utf-8")
        roots.append(SourceRoot(name=name, path=str(root), tier="cold"))
    paths = InstancePaths.resolve(tmp_path / "instance")
    CapWikiConfig(sources=roots).save(paths.config_file)
    engine = CapWikiEngine(paths)
    assert engine.scan_and_sync()["skills_indexed"] == 2
    monkeypatch.setattr(server, "VAULT", paths.root)
    monkeypatch.setenv("CAPABILITY_WIKI_NO_TELEMETRY", "1")
    result = server.search_skills(queries=[
        {"context": "database", "query": "postgres SQL index tuning", "limit": 1},
        {"context": "UI", "query": "ARIA keyboard accessibility", "limit": 1},
    ], requested=["missing"], limit=1)
    run = result.structured_content["run"]
    assert len(run["groups"]) == 2
    assert [i["name"] for i in run["groups"][0]["items"]] == ["missing", "sql-index"]
    assert run["groups"][0]["items"][0]["status"] == "NOT_FOUND"
    assert [i["name"] for i in run["groups"][1]["items"]] == ["web-access"]
    for item in run["items"]:
        if item.get("status") == "NOT_FOUND":
            assert not item["contentSha256"]
        else:
            assert len(item["contentSha256"]) == 64
    assert "NOT_FOUND" in result.content[0].text
    assert "Path:" not in result.content[0].text
    assert "workflow" not in run
    loaded = server.read_skill(run["groups"][0]["items"][1]["canonicalId"])
    assert not loaded.is_error
    assert loaded.structured_content["event"] == "skill_loaded"
    assert loaded.structured_content["run"]["items"][0]["contentSha256"] == run["groups"][0]["items"][1]["contentSha256"]
