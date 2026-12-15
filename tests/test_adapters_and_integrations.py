import json
from pathlib import Path
from capwiki.adapters import CapabilityState, detect_all_runtimes
from capwiki.integrations.manager import IntegrationManager


def _make_fake_home(tmp_path: Path) -> Path:
    home = tmp_path / "home"
    (home / ".gemini/config/skills/demo").mkdir(parents=True)
    (home / ".gemini/config/mcp_config.json").write_text(
        json.dumps({"mcpServers": {"existing-server": {"command": "echo"}}}),
        encoding="utf-8",
    )
    (home / ".codex/skills").mkdir(parents=True)
    (home / ".codex/config.toml").write_text(
        '[mcp_servers.other]\ncommand = "other"\n',
        encoding="utf-8",
    )
    (home / ".claude/skills").mkdir(parents=True)
    (home / ".claude.json").write_text(json.dumps({"mcpServers": {}}), encoding="utf-8")
    (home / ".config/opencode/skills").mkdir(parents=True)
    (home / ".config/opencode/opencode.json").write_text(json.dumps({"mcp": {}}), encoding="utf-8")
    (home / ".gemini/skills").mkdir(parents=True)
    (home / ".gemini/settings.json").write_text(json.dumps({"mcpServers": {}}), encoding="utf-8")
    (home / ".cursor/skills").mkdir(parents=True)
    (home / ".cursor/mcp.json").write_text(json.dumps({"mcpServers": {}}), encoding="utf-8")
    return home


def test_detect_all_six_runtimes(tmp_path: Path) -> None:
    home = _make_fake_home(tmp_path)
    detected = {rt.name: rt for rt in detect_all_runtimes(home)}
    assert set(detected.keys()) == {"antigravity", "codex", "claude_code", "opencode", "gemini_cli", "cursor"}
    assert detected["antigravity"].verification_tier == "verified_local"
    assert detected["codex"].verification_tier == "verified_local"
    assert detected["claude_code"].verification_tier == "documented_schema"
    assert CapabilityState.INSTALLED.value == "installed"
    assert CapabilityState.USABLE_BY_CLIENT.value == "usable_by_client"


def test_non_destructive_json_install_and_uninstall(tmp_path: Path) -> None:
    home = _make_fake_home(tmp_path)
    backups = tmp_path / "backups"
    mgr = IntegrationManager(backups_dir=backups)

    dry = mgr.install("antigravity", home=home, command=["capwiki-mcp"], env={"CAPWIKI_INSTANCE": "/tmp/inst"}, dry_run=True)
    assert dry["dry_run"] is True
    assert "capwiki" not in json.loads((home / ".gemini/config/mcp_config.json").read_text())["mcpServers"]

    res = mgr.install("antigravity", home=home, command=["capwiki-mcp"], env={"CAPWIKI_INSTANCE": "/tmp/inst"}, dry_run=False)
    assert res["applied"] is True
    assert Path(res["backup_path"]).is_file()
    cfg = json.loads((home / ".gemini/config/mcp_config.json").read_text())
    assert "existing-server" in cfg["mcpServers"]
    assert "capwiki" in cfg["mcpServers"]

    un = mgr.uninstall("antigravity", home=home, dry_run=False)
    assert un["removed"] is True
    cfg_after = json.loads((home / ".gemini/config/mcp_config.json").read_text())
    assert "existing-server" in cfg_after["mcpServers"]
    assert "capwiki" not in cfg_after["mcpServers"]


def test_non_destructive_toml_codex_install_and_uninstall(tmp_path: Path) -> None:
    home = _make_fake_home(tmp_path)
    mgr = IntegrationManager(backups_dir=tmp_path / "backups")

    res = mgr.install("codex", home=home, command=["capwiki-mcp"], env={"CAPWIKI_INSTANCE": "/tmp/inst"}, dry_run=False)
    assert res["applied"] is True
    text = (home / ".codex/config.toml").read_text(encoding="utf-8")
    assert "[mcp_servers.other]" in text
    assert "[mcp_servers.capwiki]" in text

    un = mgr.uninstall("codex", home=home, dry_run=False)
    assert un["removed"] is True
    text_after = (home / ".codex/config.toml").read_text(encoding="utf-8")
    assert "[mcp_servers.other]" in text_after
    assert "[mcp_servers.capwiki]" not in text_after
