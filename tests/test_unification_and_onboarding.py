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
