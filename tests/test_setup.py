from dataclasses import asdict
import json
from pathlib import Path
import sys

from capwiki.cli.main import main
from capwiki.config.paths import InstancePaths
from capwiki.config.settings import CapWikiConfig
from capwiki.integrations.manager import IntegrationManager, resolve_mcp_command
from capwiki.setup import apply_setup, plan_setup


def fixture(tmp_path):
    home = tmp_path / "home"
    skill = home / ".codex/skills/aria-audit/SKILL.md"
    skill.parent.mkdir(parents=True)
    skill.write_text("---\nname: aria-audit\ndescription: Accessibility keyboard aria\n---\n", encoding="utf-8")
    (home / ".codex/config.toml").write_text('[mcp_servers.foreign]\ncommand = "echo"\n', encoding="utf-8")
    return home, InstancePaths.resolve(tmp_path / "instance")


def snapshot(root):
    return {str(p.relative_to(root)): p.read_bytes() if p.is_file() else None
            for p in root.rglob("*")}


def test_setup_preview_writes_nothing(tmp_path):
    home, paths = fixture(tmp_path)
    before = snapshot(tmp_path)
    plan = plan_setup(paths, home=home, clients=("codex",))
    assert plan.detected_clients == ("codex",)
    assert plan.integration_previews["codex"]["status"] == "preview"
    assert len(plan.sources) == 1
    assert snapshot(tmp_path) == before


def test_setup_requires_source_consent_noninteractive(tmp_path, capsys):
    home, paths = fixture(tmp_path)
    before = snapshot(tmp_path)
    assert main(["--instance", str(paths.root), "setup", "--home", str(home),
                 "--client", "codex", "--apply", "--json"]) == 1
    assert json.loads(capsys.readouterr().out)["status"] == "needs_input"
    assert snapshot(tmp_path) == before


def test_setup_refuses_changed_preview(tmp_path):
    home, paths = fixture(tmp_path)
    plan = plan_setup(paths, home=home, clients=("codex",))
    config = home / ".codex/config.toml"
    config.write_text(config.read_text(encoding="utf-8") + '\n[mcp_servers.extra]\ncommand="extra"\n',
                      encoding="utf-8")
    before = snapshot(tmp_path)
    assert apply_setup(plan, approve_sources=True).status == "conflict"
    assert snapshot(tmp_path) == before


def test_setup_preserves_saved_sources(tmp_path):
    home, paths = fixture(tmp_path)
    cfg = CapWikiConfig()
    cfg.save(paths.config_file)
    original = paths.config_file.read_bytes()
    plan = plan_setup(paths, home=home, clients=())
    assert plan.sources == ()
    result = apply_setup(plan, approve_sources=True)
    assert result.status == "configured"
    assert result.scan_summary["skills_indexed"] == 0
    assert paths.config_file.read_bytes() == original


def test_setup_no_runtime_has_actionable_result(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    paths = InstancePaths.resolve(tmp_path / "instance")
    plan = plan_setup(paths, home=home, clients=())
    assert not plan.detected_clients
    result = apply_setup(plan, approve_sources=True)
    assert result.status == "configured"
    assert result.scan_summary["skills_indexed"] == 0
    assert any("No client" in action for action in result.next_actions)


def test_setup_repeat_is_idempotent(tmp_path):
    home, paths = fixture(tmp_path)
    for _ in range(2):
        result = apply_setup(plan_setup(paths, home=home, clients=("codex",)), approve_sources=True)
        assert result.status == "configured", asdict(result)
    config = (home / ".codex/config.toml").read_text(encoding="utf-8")
    assert config.count("[mcp_servers.capwiki]") == 1
    assert "[mcp_servers.foreign]" in config
    assert (home / ".codex/skills/capwiki-router/SKILL.md").is_file()
    assert resolve_mcp_command() == [str(Path(sys.executable).absolute()), "-m", "capwiki.mcp.server"]


def test_setup_partial_is_reported(tmp_path, monkeypatch):
    home, paths = fixture(tmp_path)
    (home / ".cursor").mkdir()
    (home / ".cursor/mcp.json").write_text('{"mcpServers": {}}', encoding="utf-8")
    original = IntegrationManager.install

    def fail_cursor(self, runtime, **kwargs):
        if runtime == "cursor" and not kwargs.get("dry_run", True):
            raise OSError("synthetic write failure")
        return original(self, runtime, **kwargs)

    monkeypatch.setattr(IntegrationManager, "install", fail_cursor)
    result = apply_setup(plan_setup(paths, home=home, clients=("codex", "cursor")), approve_sources=True)
    assert result.status == "partial"
    assert result.client_results["codex"]["status"] == "configured"
    assert result.client_results["cursor"]["status"] == "error"
    assert paths.config_file.is_file()


def test_setup_assist_not_claimed_before_implementation(tmp_path):
    home, paths = fixture(tmp_path)
    before = snapshot(tmp_path)
    result = apply_setup(plan_setup(paths, home=home, clients=("codex",)),
                         approve_sources=True, mode="assist")
    assert result.status == "needs_input"
    assert snapshot(tmp_path) == before


def test_claude_detected_with_home_level_config(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    paths = InstancePaths.resolve(tmp_path / "instance")
    (home / ".claude.json").write_text('{"mcpServers": {}}', encoding="utf-8")
    assert plan_setup(paths, home=home, clients=()).detected_clients == ("claude_code",)


def test_missing_interpreter_reports_repair(monkeypatch):
    import pytest
    monkeypatch.setattr(sys, "executable", None)
    with pytest.raises(FileNotFoundError, match="reinstall"):
        resolve_mcp_command()


def test_setup_never_rediscovers_unapproved_source_after_preview(tmp_path, monkeypatch):
    home, paths = fixture(tmp_path)
    plan = plan_setup(paths, home=home, clients=("codex",))
    original = IntegrationManager.install

    def concurrent_source(self, runtime, **kwargs):
        result = original(self, runtime, **kwargs)
        if kwargs.get("dry_run"):
            extra = home / ".cursor/skills/unapproved/SKILL.md"
            extra.parent.mkdir(parents=True, exist_ok=True)
            extra.write_text("---\nname: unapproved\ndescription: not authorized\n---\n", encoding="utf-8")
        return result

    monkeypatch.setattr(IntegrationManager, "install", concurrent_source)
    result = apply_setup(plan, approve_sources=True)
    assert result.status == "configured"
    assert result.scan_summary["skills_indexed"] == 1
    assert [source.model_dump() for source in CapWikiConfig.load(paths.config_file).sources] == list(plan.sources)
