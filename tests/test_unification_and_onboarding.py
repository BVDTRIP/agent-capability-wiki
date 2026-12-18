import json
from pathlib import Path
from unittest.mock import patch

from capwiki.cli.main import main as cli_main
from capwiki.config.paths import InstancePaths
from capwiki.core.engine import CapWikiEngine
from capwiki.mcp.server import record_skill_feedback, search_skills


def test_integrate_sets_acw_client_and_installs_skill_cleanly(tmp_path: Path) -> None:
    home = tmp_path / "home"
    (home / ".codex/skills").mkdir(parents=True)
    (home / ".codex/config.toml").write_text('[mcp_servers.keep]\ncommand = "keep"\n', encoding="utf-8")
    inst = tmp_path / "inst"

    assert cli_main(["--instance", str(inst), "init", "--yes", "--home", str(home)]) == 0
    assert cli_main(["--instance", str(inst), "integrate", "codex", "--apply", "--home", str(home)]) == 0

    toml_txt = (home / ".codex/config.toml").read_text(encoding="utf-8")
    assert 'ACW_CLIENT = "codex"' in toml_txt
    assert "CAPWIKI_INSTANCE =" in toml_txt
    assert (home / ".codex/skills/capwiki-router/SKILL.md").is_file()

    assert cli_main(["--instance", str(inst), "integrate", "codex", "--uninstall", "--apply", "--home", str(home)]) == 0
    toml_after = (home / ".codex/config.toml").read_text(encoding="utf-8")
    assert '[mcp_servers.keep]' in toml_after
    assert '[mcp_servers.capwiki]' not in toml_after
    assert not (home / ".codex/skills/capwiki-router").exists()


def test_mcp_search_and_feedback_unified_with_capwiki_engine(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.delenv("CAPABILITY_WIKI_NO_TELEMETRY", raising=False)
    home = tmp_path / "home"
    skill_dir = home / ".codex/skills/aria-audit"
    skill_dir.mkdir(parents=True)
    (skill_dir / "SKILL.md").write_text(
        "---\nname: aria-audit\ndescription: Accessibility WCAG ARIA keyboard contrast audit\n---\n",
        encoding="utf-8",
    )
    inst = tmp_path / "inst"
    assert cli_main(["--instance", str(inst), "init", "--yes", "--home", str(home)]) == 0

    paths = InstancePaths.resolve(inst)
    with patch("capwiki.mcp.server.VAULT", paths.root):
        res1 = search_skills(query="accessibility aria contrast", client="codex", scope="task")
        items1 = res1.structured_content["run"]["items"]
        assert items1[0]["name"] == "aria-audit"
        cid = items1[0]["canonicalId"]

        fb = record_skill_feedback(cid, outcome="used", query="accessibility aria")
        assert fb["outcome"] == "used"

        # Verify SkillMemoryStore recorded non-empty query & real content_sha256
        entries = CapWikiEngine(paths).memory._read_entries()
        assert len(entries) == 1
        assert entries[0]["query"] == "accessibility aria"
        assert len(entries[0]["content_sha256"]) == 64

        res2 = search_skills(query="accessibility aria contrast", client="codex", scope="task")
        assert res2.structured_content["run"]["items"][0]["provenance"] == "MEM"


def test_full_onboarding_discovers_indexes_and_persists_config(tmp_path: Path, capsys) -> None:
    home = tmp_path / "home"
    skill_dir = home / ".cursor/skills/sql-helper"
    skill_dir.mkdir(parents=True)
    (skill_dir / "SKILL.md").write_text(
        "---\nname: sql-helper\ndescription: PostgreSQL schema and index optimization\n---\n",
        encoding="utf-8",
    )
    (home / ".cursor/mcp.json").write_text(json.dumps({"mcpServers": {}}), encoding="utf-8")
    inst = tmp_path / "inst"

    assert cli_main(["--instance", str(inst), "init", "--yes", "--home", str(home)]) == 0
    out = capsys.readouterr().out
    assert "runtime(s) detected" in out
    assert "1 skill(s) indexed" in out

    paths = InstancePaths.resolve(inst)
    assert paths.config_file.is_file()
    assert paths.retrieval_db.is_file()
    assert (paths.capabilities_dir / "sql-helper.md").is_file()
    assert cli_main(["--instance", str(inst), "search", "postgresql optimization", "--json"]) == 0
    search_out = json.loads(capsys.readouterr().out)
    assert search_out["items"][0]["name"] == "sql-helper"


def test_feedback_has_single_original_ledger_and_recall_respects_revision(tmp_path, monkeypatch):
    from capwiki.core.feedback import list_stage
    from capwiki.config.settings import CapWikiConfig

    monkeypatch.delenv("CAPABILITY_WIKI_NO_TELEMETRY", raising=False)
    home = tmp_path / "home"
    source = home / ".codex/skills/tidal-survey/SKILL.md"
    source.parent.mkdir(parents=True)
    source.write_text("---\nname: tidal-survey\ndescription: tidal wetland survey\n---\n", encoding="utf-8")
    paths = InstancePaths.resolve(tmp_path / "inst")
    assert cli_main(["--instance", str(paths.root), "init", "--yes", "--home", str(home)]) == 0
    with patch("capwiki.mcp.server.VAULT", paths.root):
        query = "tidal wetland survey"
        first = search_skills(query=query, client="codex").structured_content["run"]["items"][0]
        cid = first["canonicalId"]
        assert cid
        record_skill_feedback(cid, outcome="useful", query=query)
        rows = list_stage(paths.root, "USAGE")
        selected = [r for r in rows if r["event"] == "selected"]
        assert len(selected) == 1
        assert selected[0]["canonical_id"] == cid
        assert len(selected[0]["content_sha256"]) == 64
        assert not paths.usage_log.exists()
        engine = CapWikiEngine(paths)
        assert engine.memory._read_entries()[0]["canonical_id"] == cid
        recalled = search_skills(query=query, client="codex").structured_content["run"]["items"][0]
        assert recalled["provenance"] == "MEM"
        assert recalled["canonicalId"] == cid
        excluded = search_skills(query=query, client="codex", excluded=[cid]).structured_content["run"]["items"]
        assert all(i["canonicalId"] != cid and i["name"] != "tidal-survey" for i in excluded)
        source.write_text(source.read_text(encoding="utf-8") + "\nRevision changed.", encoding="utf-8")
        assert engine.scan_and_sync()["scan_complete"]
        changed = search_skills(query=query, client="codex").structured_content["run"]["items"]
        assert all(i["provenance"] != "MEM" for i in changed)
        config = CapWikiConfig.load(paths.config_file)
        config.telemetry_enabled = False
        config.save(paths.config_file)
        before = list_stage(paths.root, "USAGE")
        assert record_skill_feedback(cid, query=query)["skipped"]
        search_skills(query=query, client="codex")
        assert list_stage(paths.root, "USAGE") == before


def test_dashboard_feedback_uses_verified_ledger_and_rejects_stale_revision(tmp_path, monkeypatch):
    from starlette.testclient import TestClient
    from capwiki.core.feedback import list_stage
    from capwiki.ui_server.app import create_app
    import hashlib

    monkeypatch.delenv("CAPABILITY_WIKI_NO_TELEMETRY", raising=False)
    home = tmp_path / "home"
    source = home / ".codex/skills/marsh-map/SKILL.md"
    source.parent.mkdir(parents=True)
    source.write_text("---\nname: marsh-map\ndescription: wetlands navigation mapping\n---\n", encoding="utf-8")
    paths = InstancePaths.resolve(tmp_path / "inst")
    assert cli_main(["--instance", str(paths.root), "init", "--yes", "--home", str(home)]) == 0
    cid = CapWikiEngine(paths).search("wetlands navigation")["items"][0]["canonical_id"]
    app, token = create_app(paths)
    client = TestClient(app)
    headers = {"X-CapWiki-Token": token}
    body = {"canonical_id": cid, "event": "outcome_positive", "query": "wetlands navigation",
            "content_sha256": hashlib.sha256(source.read_bytes()).hexdigest()}
    endpoint = "/api/memory/feedback"
    assert client.post(endpoint, headers=headers, json=body).status_code == 200
    before = list_stage(paths.root, "USAGE")
    assert len(before) == 1
    assert client.post(endpoint, headers=headers, json={**body, "content_sha256": "0"*64}).status_code == 409
    assert client.post(endpoint, headers=headers, json={**body, "event": "invented"}).status_code == 400
    source.write_text(source.read_text(encoding="utf-8") + "\nNew revision", encoding="utf-8")
    assert client.post(endpoint, headers=headers, json=body).status_code == 409
    assert list_stage(paths.root, "USAGE") == before
    with patch("capwiki.mcp.server.VAULT", paths.root):
        assert record_skill_feedback(cid, query="wetlands navigation", content_sha256=body["content_sha256"])["skipped"]


def test_read_skill_records_loaded_not_used_and_returns_observed_digest(tmp_path, monkeypatch):
    import hashlib
    from capwiki.core.feedback import list_stage
    from capwiki.mcp.server import read_skill

    monkeypatch.delenv("CAPABILITY_WIKI_NO_TELEMETRY", raising=False)
    home = tmp_path / "home"
    source = home / ".codex/skills/reef-map/SKILL.md"
    source.parent.mkdir(parents=True)
    source.write_text("---\nname: reef-map\ndescription: coastal reef mapping\n---\n", encoding="utf-8")
    paths = InstancePaths.resolve(tmp_path / "inst")
    assert cli_main(["--instance", str(paths.root), "init", "--yes", "--home", str(home)]) == 0
    with patch("capwiki.mcp.server.VAULT", paths.root):
        cid = search_skills(query="coastal reef mapping", client="codex").structured_content["run"]["items"][0]["canonicalId"]
        loaded = read_skill(cid, client="codex")
        assert not loaded.is_error
        digest = hashlib.sha256(source.read_bytes()).hexdigest()
        assert loaded.structured_content["run"]["items"][0]["contentSha256"] == digest
        rows = list_stage(paths.root, "USAGE")
        assert not any(row["event"] == "selected" for row in rows)
        assert any(row.get("lifecycle_event") == "loaded" and row["content_sha256"] == digest for row in rows)
        again = search_skills(query="coastal reef mapping", client="codex").structured_content["run"]["items"]
        assert all(item["provenance"] != "MEM" for item in again)
        assert record_skill_feedback(cid, query="coastal reef mapping", content_sha256=digest)["outcome"] == "used"
        assert search_skills(query="coastal reef mapping", client="codex").structured_content["run"]["items"][0]["provenance"] == "MEM"


def test_discovery_feedback_revision_contract(tmp_path, monkeypatch):
    import hashlib
    from capwiki.core.feedback import list_stage
    from capwiki.config.settings import CapWikiConfig

    monkeypatch.delenv("CAPABILITY_WIKI_NO_TELEMETRY", raising=False)
    source = tmp_path / "home/.codex/skills/reef-map/SKILL.md"
    source.parent.mkdir(parents=True)
    source.write_text("---\nname: reef-map\ndescription: coastal reef mapping\n---\n", encoding="utf-8")
    paths = InstancePaths.resolve(tmp_path / "inst")
    assert cli_main(["--instance", str(paths.root), "init", "--yes", "--home", str(tmp_path / "home")]) == 0
    query = "coastal reef mapping"
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    with patch("capwiki.mcp.server.VAULT", paths.root):
        for requested in (None, ["reef-map"]):
            run = search_skills(query=query, client="codex", requested=requested).structured_content["run"]
            item = next(i for i in run["items"] if i["name"] == "reef-map")
            assert run["query"] == query
            assert item["contentSha256"] == digest
            assert item["canonicalId"]
        args = {"skill": item["canonicalId"], "content_sha256": digest, "query": query}
        feedback = record_skill_feedback(**args, outcome="used")
        assert feedback["content_sha256"] == digest
        recalled = search_skills(query=query, client="codex").structured_content["run"]["items"][0]
        assert recalled["provenance"] == "MEM" and recalled["contentSha256"] == digest
        assert recalled["canonicalId"] == args["skill"]
        assert recalled["canonicalSource"] == "router"
        result = search_skills(queries=[{"query": query}, {"query": query}], limit=1, client="codex")
        first, second = result.structured_content["run"]["groups"]
        assert first["items"] == [recalled] and second["items"] == []
        assert "ID dal router" in result.content[0].text
        assert str(tmp_path) not in result.content[0].text + repr(result.structured_content)
        excluded = search_skills(query=query, excluded=[args["skill"]], client="codex")
        assert not any(i["canonicalId"] == args["skill"] for i in excluded.structured_content["run"]["items"])
        missing = search_skills(query="", requested=["no-such-fixture"], client="codex").structured_content["run"]["items"][0]
        assert not missing.get("contentSha256")
        source.write_text(source.read_text(encoding="utf-8") + "\nChanged", encoding="utf-8")
        assert CapWikiEngine(paths).scan_and_sync()["scan_complete"]
        before = list_stage(paths.root, "USAGE")
        assert record_skill_feedback(**args, outcome="used")["skipped"]
        assert list_stage(paths.root, "USAGE") == before
