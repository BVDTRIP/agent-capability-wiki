from __future__ import annotations

import shutil
from pathlib import Path

from capwiki.adapters.registry import get_adapter

_BUNDLED_SKILL = Path(__file__).resolve().parents[1] / "assets" / "skills" / "capwiki-router" / "SKILL.md"
_SKILL_MARKER = "<!-- capwiki-managed -->"


class IntegrationManager:
    """Safe, backup-first installer and uninstaller for runtime MCP/skill integrations."""

    def __init__(self, backups_dir: Path) -> None:
        self.backups_dir = Path(backups_dir)

    def _primary_skills_dir(self, runtime: str, home: Path) -> Path | None:
        rel_map = {
            "antigravity": ".gemini/config/skills",
            "codex": ".codex/skills",
            "claude_code": ".claude/skills",
            "opencode": ".config/opencode/skills",
            "gemini_cli": ".gemini/skills",
            "cursor": ".cursor/skills",
        }
        rel = rel_map.get(runtime)
        return (home / rel) if rel else None

    def install(
        self,
        runtime: str,
        *,
        home: Path | None = None,
        command: list[str],
        env: dict[str, str],
        dry_run: bool = True,
        include_skill: bool = True,
    ) -> dict:
        base_home = home or Path.home()
        adapter = get_adapter(runtime)
        merged_env = {"ACW_CLIENT": runtime, **env}
        res = adapter.install_mcp(base_home, command, merged_env, self.backups_dir, dry_run=dry_run)
        if include_skill and _BUNDLED_SKILL.is_file():
            sdir = self._primary_skills_dir(runtime, base_home)
            if sdir is not None:
                dest = sdir / "capwiki-router" / "SKILL.md"
                if not dry_run:
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    content = _BUNDLED_SKILL.read_text(encoding="utf-8")
                    if _SKILL_MARKER not in content:
                        content = content.rstrip() + f"\n\n{_SKILL_MARKER}\n"
                    dest.write_text(content, encoding="utf-8")
                res["skill_path"] = str(dest)
        return res

    def uninstall(
        self,
        runtime: str,
        *,
        home: Path | None = None,
        dry_run: bool = True,
    ) -> dict:
        base_home = home or Path.home()
        adapter = get_adapter(runtime)
        res = adapter.uninstall_mcp(base_home, self.backups_dir, dry_run=dry_run)
        sdir = self._primary_skills_dir(runtime, base_home)
        if sdir is not None:
            skill_dir = sdir / "capwiki-router"
            skill_file = skill_dir / "SKILL.md"
            if skill_file.is_file() and _SKILL_MARKER in skill_file.read_text(encoding="utf-8", errors="replace"):
                if not dry_run:
                    shutil.rmtree(skill_dir)
                res["skill_removed"] = True
        return res
