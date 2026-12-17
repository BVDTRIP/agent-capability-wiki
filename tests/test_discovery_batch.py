from unittest.mock import patch

from capwiki.mcp import server
from capwiki.config.paths import InstancePaths
from capwiki.config.settings import CapWikiConfig, SourceRoot
from capwiki.core.engine import CapWikiEngine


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
