from __future__ import annotations

from pathlib import Path

from capwiki.adapters.registry import get_adapter


class IntegrationManager:
    """Safe, backup-first installer and uninstaller for runtime MCP/hook integrations."""

    def __init__(self, backups_dir: Path) -> None:
        self.backups_dir = Path(backups_dir)

    def install(
        self,
        runtime: str,
        *,
        home: Path | None = None,
        command: list[str],
        env: dict[str, str],
        dry_run: bool = True,
    ) -> dict:
        adapter = get_adapter(runtime)
        return adapter.install_mcp(home or Path.home(), command, env, self.backups_dir, dry_run=dry_run)

    def uninstall(
        self,
        runtime: str,
        *,
        home: Path | None = None,
        dry_run: bool = True,
    ) -> dict:
        adapter = get_adapter(runtime)
        return adapter.uninstall_mcp(home or Path.home(), self.backups_dir, dry_run=dry_run)
