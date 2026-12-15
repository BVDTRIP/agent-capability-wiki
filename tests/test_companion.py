import json
from pathlib import Path
import subprocess
import sys
import pytest
from capwiki.cli.main import main as cli_main
from capwiki.config.paths import InstancePaths

def test_companion_delegates_to_public_cli(tmp_path):
    from capwiki.companion import build_command
    paths = InstancePaths.resolve(tmp_path / "instance")
    query = 'accessibility; & echo "not a command"'
    cmd = build_command(paths, "route", query, "codex", context="React", requested=["a11y"], excluded=["other"])
    assert cmd[:4] == [sys.executable, "-B", "-m", "capwiki.cli.main"]
    assert cmd[4:7] == ["--instance", str(paths.root), "search"]
    assert query in cmd
    assert "--context=React" in cmd and "--requested=a11y" in cmd and "--excluded=other" in cmd
    for mode, name in (("plan", "search"), ("explicit", "read-skill"), ("catalog", "query-library"), ("graph", "graph"), ("stats", "memory"), ("doctor", "doctor")):
        assert build_command(paths, mode, "task", "generic")[6] == name
    with pytest.raises(ValueError):
        build_command(paths, "route", "", "codex")

def test_companion_and_read_skill_use_isolated_instance(tmp_path, capsys):
    home = tmp_path / "home"
    skill = home / ".codex/skills/reef-map/SKILL.md"
    skill.parent.mkdir(parents=True)
    skill.write_text("---\nname: reef-map\ndescription: coastal reef mapping\n---\n# Reef instructions\n", encoding="utf-8")
    paths = InstancePaths.resolve(tmp_path / "inst")
    assert cli_main(["--instance", str(paths.root), "init", "--yes", "--home", str(home)]) == 0
    capsys.readouterr()
    assert cli_main(["--instance", str(paths.root), "read-skill", "reef-map", "--client", "codex"]) == 0
    result = json.loads(capsys.readouterr().out)
    assert "Reef instructions" in json.dumps(result)
    assert cli_main(["--instance", str(paths.root), "companion", "route", "coastal reef mapping", "--json"]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["items"][0]["name"] == "reef-map"

def test_guidance_assets_and_advisory_report(tmp_path, capsys):
    from capwiki.companion import GUIDE, SKILLS
    assert GUIDE.is_file()
    for name in ("capwiki-use", "capwiki-diagnostics", "capwiki-knowledge", "capwiki-memory"):
        assert f"name: {name}" in (SKILLS / name / "SKILL.md").read_text(encoding="utf-8")
    assert cli_main(["--instance", str(tmp_path), "memory", "stats", "--suggest-promotions"]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["advisory"]["mode"] == "advisory_only"
