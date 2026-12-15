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


@pytest.mark.parametrize("runtime, config_rel, foreign", [
    ("antigravity", ".gemini/config/mcp_config.json", '{"mcpServers":{"capwiki":{"command":"foreign"}}}'),
    ("codex", ".codex/config.toml", '[mcp_servers.capwiki]\ncommand = "foreign"\n'),
])
def test_unowned_same_name_integration_is_never_adopted(tmp_path, runtime, config_rel, foreign):
    home = _make_fake_home(tmp_path)
    cfg = home / config_rel
    cfg.write_text(foreign, encoding="utf-8")
    before = cfg.read_bytes()
    mgr = IntegrationManager(tmp_path / "backups")
    with pytest.raises(FileExistsError):
        mgr.install(runtime, home=home, command=["capwiki-mcp"], env={}, dry_run=False)
    assert cfg.read_bytes() == before
    result = mgr.uninstall(runtime, home=home, dry_run=False)
    assert not result["removed"]
    assert cfg.read_bytes() == before


@pytest.mark.parametrize("runtime, config_rel", [
    ("antigravity", ".gemini/config/mcp_config.json"),
    ("codex", ".codex/config.toml"),
])
def test_owned_upgrade_and_uninstall_preserve_foreign_edits(tmp_path, runtime, config_rel):
    home = _make_fake_home(tmp_path)
    mgr = IntegrationManager(tmp_path / "backups")
    args = {"home": home, "dry_run": False, "env": {"CAPWIKI_INSTANCE": "synthetic"}}
    assert mgr.install(runtime, command=["capwiki-mcp"], **args)["applied"]
    cfg = home / config_rel
    if runtime == "codex":
        cfg.write_text(cfg.read_text(encoding="utf-8") + '\n[mcp_servers.extra]\ncommand = "extra"\n', encoding="utf-8")
    else:
        data = json.loads(cfg.read_text(encoding="utf-8"))
        data["mcpServers"]["extra"] = {"command": "extra"}
        cfg.write_text(json.dumps(data), encoding="utf-8")
    assert mgr.install(runtime, command=["capwiki-mcp-new"], **args)["applied"]
    assert "extra" in cfg.read_text(encoding="utf-8")
    cfg.write_text(cfg.read_text(encoding="utf-8").replace("capwiki-mcp-new", "user-edited"), encoding="utf-8")
    before = {p.relative_to(home): p.read_bytes() for p in home.rglob("*") if p.is_file()}
    with pytest.raises(FileExistsError):
        mgr.install(runtime, command=["capwiki-mcp"], **args)
    assert not mgr.uninstall(runtime, home=home, dry_run=False)["removed"]
    assert {p.relative_to(home): p.read_bytes() for p in home.rglob("*") if p.is_file()} == before


@pytest.mark.parametrize("runtime, hook_rel", [
    ("antigravity", ".gemini/config/hooks.json"),
    ("codex", ".codex/hooks.json"),
])
def test_uninstall_compensates_partial_writes(tmp_path, monkeypatch, runtime, hook_rel):
    home = _make_fake_home(tmp_path)
    mgr = IntegrationManager(tmp_path / "backups")
    mgr.install(runtime, home=home, command=["capwiki-mcp"], env={}, dry_run=False)
    before = {p.relative_to(home): p.read_bytes() for p in home.rglob("*") if p.is_file()}
    original = integration_manager._atomic_write_text
    hooks = home / hook_rel
    def fail_hook(path, content):
        if path == hooks:
            original(path, content)
            raise OSError("synthetic uninstall failure")
        original(path, content)
    monkeypatch.setattr(integration_manager, "_atomic_write_text", fail_hook)
    with pytest.raises(OSError, match="synthetic uninstall failure"):
        mgr.uninstall(runtime, home=home, dry_run=False)
    assert {p.relative_to(home): p.read_bytes() for p in home.rglob("*") if p.is_file()} == before


@pytest.mark.parametrize("runtime", ["codex", "antigravity", "cursor", "claude_code", "opencode", "gemini_cli"])
def test_owned_wrapper_can_upgrade_but_modified_wrapper_blocks_uninstall(tmp_path, monkeypatch, runtime):
    home = _make_fake_home(tmp_path)
    mgr = IntegrationManager(tmp_path / "backups")
    args = {"home": home, "command": ["capwiki-mcp"], "env": {}, "dry_run": False}
    installed = mgr.install(runtime, **args)
    dest = Path(installed["skill_path"])
    bundle = tmp_path / "new-wrapper.md"
    bundle.write_text("---\nname: capwiki-router\n---\nSynthetic upgrade.\n", encoding="utf-8")
    monkeypatch.setattr(integration_manager, "_BUNDLED_SKILL", bundle)
    assert mgr.install(runtime, **args)["applied"]
    assert "Synthetic upgrade." in dest.read_text(encoding="utf-8")
    dest.write_text("User-authored replacement", encoding="utf-8")
    before = {p.relative_to(home): p.read_bytes() for p in home.rglob("*") if p.is_file()}
    assert mgr.uninstall(runtime, home=home, dry_run=False)["reason"] == "ownership_conflict"
    assert {p.relative_to(home): p.read_bytes() for p in home.rglob("*") if p.is_file()} == before


@pytest.mark.parametrize("runtime", ["codex", "antigravity"])
def test_hook_upgrade_and_edited_hook_preservation(tmp_path, monkeypatch, runtime):
    home = _make_fake_home(tmp_path)
    mgr = IntegrationManager(tmp_path / "backups")
    args = {"home": home, "command": ["capwiki-mcp"], "env": {}, "dry_run": False}
    res = mgr.install(runtime, **args)
    script = Path(res["hook_path"])
    monkeypatch.setattr(integration_manager, "render_hook_script", lambda _: "# synthetic upgraded hook\n")
    assert mgr.install(runtime, **args)["applied"]
    assert script.read_text(encoding="utf-8") == "# synthetic upgraded hook\n"
    script.write_text("# user modified hook\n", encoding="utf-8")
    before = {p.relative_to(home): p.read_bytes() for p in home.rglob("*") if p.is_file()}
    assert mgr.uninstall(runtime, home=home, dry_run=False)["reason"] == "ownership_conflict"
    assert {p.relative_to(home): p.read_bytes() for p in home.rglob("*") if p.is_file()} == before


def test_owned_codex_uninstall_preserves_unrelated_bytes(tmp_path):
    home = _make_fake_home(tmp_path)
    cfg = home / ".codex/config.toml"
    foreign = b'# Original comment\r\n[mcp_servers.other]\r\ncommand = "other"\r\n'
    cfg.write_bytes(foreign)
    mgr = IntegrationManager(tmp_path / "backups")
    args = {"home": home, "env": {}, "dry_run": False}
    mgr.install("codex", command=["capwiki-mcp"], **args)
    extra = b'\r\n[mcp_servers.extra]\ncommand = "extra"\n'
    with cfg.open("ab") as fh:
        fh.write(extra)
    mgr.install("codex", command=["capwiki-mcp-new"], **args)
    assert mgr.uninstall("codex", home=home, dry_run=False)["removed"]
    assert cfg.read_bytes() == foreign + extra


def test_upgrade_failure_restores_owned_manifest_and_files(tmp_path, monkeypatch):
    home = _make_fake_home(tmp_path)
    backups = tmp_path / "backups"
    mgr = IntegrationManager(backups)
    args = {"home": home, "env": {}, "dry_run": False}
    mgr.install("codex", command=["capwiki-mcp"], **args)
    manifest = mgr._ownership_path("codex", home)
    prior = manifest.read_bytes()
    before = {p.relative_to(home): p.read_bytes() for p in home.rglob("*") if p.is_file()}
    original = integration_manager._atomic_write_text
    def fail_manifest(path, content):
        original(path, content)
        if path == manifest:
            raise OSError("synthetic manifest failure")
    monkeypatch.setattr(integration_manager, "_atomic_write_text", fail_manifest)
    with pytest.raises(OSError, match="synthetic manifest failure"):
        mgr.install("codex", command=["capwiki-mcp-updated"], **args)
    assert manifest.read_bytes() == prior
    assert {p.relative_to(home): p.read_bytes() for p in home.rglob("*") if p.is_file()} == before
    monkeypatch.setattr(integration_manager, "_atomic_write_text", original)
    assert mgr.uninstall("codex", home=home, dry_run=False)["removed"]


def test_invalid_json_config_is_not_rewritten(tmp_path):
    home = _make_fake_home(tmp_path)
    cfg = home / ".gemini/config/mcp_config.json"
    for content in ('{"mcpServers": 12}', '{"mcpServers": {}, "mcpServers": {}}'):
        cfg.write_bytes(content.encode("utf-8"))
        mgr = IntegrationManager(tmp_path / "backups")
        with pytest.raises(ValueError):
            mgr.install("antigravity", home=home, command=["capwiki-mcp"], env={}, dry_run=False)
        assert cfg.read_bytes() == content.encode("utf-8")
