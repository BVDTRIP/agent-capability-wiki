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


import pytest
from capwiki.integrations import manager as integration_manager


@pytest.mark.parametrize("runtime, config_rel, hook_rel", [
    ("antigravity", ".gemini/config/mcp_config.json", ".gemini/config/hooks.json"),
    ("codex", ".codex/config.toml", ".codex/hooks.json"),
])
@pytest.mark.parametrize("after_write", [False, True])
def test_install_rolls_back_after_hook_write_failure(tmp_path, monkeypatch, runtime, config_rel, hook_rel, after_write):
    home = _make_fake_home(tmp_path)
    hooks = home / hook_rel
    hooks.write_bytes(b'{}\r\n')
    before = {p.relative_to(home): p.read_bytes() for p in home.rglob("*") if p.is_file()}
    original = integration_manager._atomic_write_text

    def fail_hook(path, content):
        if path == hooks:
            if after_write:
                original(path, content)
            raise OSError("synthetic filesystem fault")
        original(path, content)

    monkeypatch.setattr(integration_manager, "_atomic_write_text", fail_hook)
    mgr = IntegrationManager(tmp_path / "backups")
    with pytest.raises(OSError, match="synthetic filesystem fault"):
        mgr.install(runtime, home=home, command=["capwiki-mcp"], env={}, dry_run=False)
    after = {p.relative_to(home): p.read_bytes() for p in home.rglob("*") if p.is_file()}
    assert after == before


def test_install_rollback_reports_and_preserves_foreign_edit(tmp_path, monkeypatch):
    home = _make_fake_home(tmp_path)
    cfg = home / ".gemini/config/mcp_config.json"
    hooks = home / ".gemini/config/hooks.json"
    edited = b'{"mcpServers":{"external-edit":{"command":"echo"}}}\n'
    original = integration_manager._atomic_write_text

    def fail_with_foreign_edit(path, content):
        if path == hooks:
            cfg.write_bytes(edited)
            raise OSError("synthetic filesystem fault")
        original(path, content)

    monkeypatch.setattr(integration_manager, "_atomic_write_text", fail_with_foreign_edit)
    mgr = IntegrationManager(tmp_path / "backups")
    with pytest.raises(RuntimeError, match="rollback incomplete"):
        mgr.install("antigravity", home=home, command=["capwiki-mcp"], env={}, dry_run=False)
    assert cfg.read_bytes() == edited
    assert not (home / ".gemini/config/skills/capwiki-router/SKILL.md").exists()
    assert not (home / ".gemini/config/hooks/capwiki-router-hook.py").exists()


def test_install_rollback_empty_home(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    hooks = home / ".codex/hooks.json"
    original = integration_manager._atomic_write_text

    def fail_hook(path, content):
        if path == hooks:
            raise OSError("synthetic filesystem fault")
        original(path, content)

    monkeypatch.setattr(integration_manager, "_atomic_write_text", fail_hook)
    mgr = IntegrationManager(tmp_path / "backups")
    with pytest.raises(OSError, match="synthetic filesystem fault"):
        mgr.install("codex", home=home, command=["capwiki-mcp"], env={}, dry_run=False)
    assert not list(home.iterdir())
