"""Activation evidence must never equate a working subprocess with native host use."""
from pathlib import Path
import sys

from capwiki.config.paths import InstancePaths
from capwiki.integrations.manager import IntegrationManager, resolve_mcp_command
from capwiki.integrations.verification import verify_integration


def prepare(tmp_path, *, command=None):
    home = tmp_path / "home with spaces"
    home.mkdir()
    paths = InstancePaths.resolve(tmp_path / "instance with spaces")
    paths.ensure_dirs()
    manager = IntegrationManager(paths.backups_dir)
    manager.install("codex", home=home, command=command or resolve_mcp_command(),
                    env={"CAPWIKI_INSTANCE": str(paths.root)}, dry_run=False)
    return home, paths


def test_stdio_success_is_not_host_activation(tmp_path, monkeypatch):
    home, paths = prepare(tmp_path)
    monkeypatch.setenv("PATH", str(tmp_path / "empty-path"))
    result = verify_integration(paths, runtime="codex", home=home, timeout_s=30)
    assert result.status == "mcp_verified", result
    assert result.host_activation == "unverified"
    assert result.ui_resource_verified
    assert "search_skills" in result.tools
    assert result.command[0] == str(Path(sys.executable).absolute())
    assert result.hook_configured
    assert not paths.usage_log.exists()
    assert not paths.inventory_db.exists()


def test_not_configured(tmp_path):
    result = verify_integration(InstancePaths.resolve(tmp_path / "instance"),
                                runtime="codex", home=tmp_path)
    assert result.status == "not_configured"


def test_owned_legacy_launch_requires_repair(tmp_path):
    home, paths = prepare(tmp_path, command=["untrusted-command-never-run"])
    result = verify_integration(paths, runtime="codex", home=home)
    assert result.status == "configured"
    assert result.reason == "launch_requires_repair"


def test_modified_config_never_runs(tmp_path, monkeypatch):
    home, paths = prepare(tmp_path)
    file = home / ".codex/config.toml"
    original = file.read_text(encoding="utf-8")
    file.write_text(original.replace("capwiki.mcp.server", "untrusted.module"), encoding="utf-8")

    async def forbidden(*args):
        raise AssertionError("unverified config must not launch")

    monkeypatch.setattr("capwiki.integrations.verification._probe", forbidden)
    result = verify_integration(paths, runtime="codex", home=home)
    assert result.status == "conflict"
    assert result.host_activation == "unverified"


def test_failed_stdio_is_not_verified(tmp_path, monkeypatch):
    home, paths = prepare(tmp_path)

    async def failed(*args):
        raise TimeoutError()

    monkeypatch.setattr("capwiki.integrations.verification._probe", failed)
    result = verify_integration(paths, runtime="codex", home=home)
    assert result.status == "error"
    assert "TimeoutError" in result.reason
    assert result.host_activation == "unverified"
