from __future__ import annotations

import json
import os
import shlex
import sys
from subprocess import list2cmdline
from contextlib import contextmanager, suppress
from pathlib import Path

from capwiki.adapters.registry import get_adapter
from capwiki.adapters.runtimes import _atomic_write_bytes, _atomic_write_text, _backup_file
from capwiki.integrations.hooks import render_hook_script

_BUNDLED_SKILL = Path(__file__).resolve().parents[1] / "assets" / "skills" / "capwiki-router" / "SKILL.md"
_SKILL_MARKER = "<!-- capwiki-managed -->"
_HOOK_ENTRY_NAME = "capwiki-router-trigger"


def _read_bytes_or_absent(path: Path) -> bytes | None:
    try:
        return path.read_bytes()
    except FileNotFoundError:
        return None


@contextmanager
def _install_transaction():
    """Compensate this invocation's writes on an exception; never restore over a detected foreign edit."""
    writes: list[tuple[Path, bytes | None, bytes]] = []
    created_dirs: list[Path] = []

    def write(path: Path, content: str) -> None:
        before = _read_bytes_or_absent(path)
        for parent in path.parents:
            if parent.exists():
                break
            if parent not in created_dirs:
                created_dirs.append(parent)
        writes.append((path, before, content.encode("utf-8")))
        _atomic_write_text(path, content)

    try:
        yield write
    except Exception as cause:
        conflicts = []
        for path, before, expected in reversed(writes):
            try:
                current = _read_bytes_or_absent(path)
                if current == before:
                    continue
                if current != expected:
                    conflicts.append(str(path))
                    continue
                if before is None:
                    path.unlink()
                else:
                    _atomic_write_bytes(path, before)
            except OSError:
                conflicts.append(str(path))
        for directory in sorted(created_dirs, key=lambda p: len(p.parts), reverse=True):
            with suppress(OSError):
                directory.rmdir()
        if conflicts:
            raise RuntimeError("Install rollback incomplete; inspect backups: " + ", ".join(conflicts)) from cause
        raise


class IntegrationManager:
    """Safe, backup-first installer and uninstaller for runtime MCP/skill/hook integrations."""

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

    def _hook_targets(self, runtime: str, home: Path) -> tuple[Path, Path, str] | None:
        if runtime == "antigravity":
            return home / ".gemini/config/hooks.json", home / ".gemini/config/hooks/capwiki-router-hook.py", "PreInvocation"
        if runtime == "codex":
            return home / ".codex/hooks.json", home / ".codex/hooks/capwiki-router-hook.py", "UserPromptSubmit"
        return None

    def _hook_entry(self, runtime: str, script: Path) -> dict:
        if runtime == "codex":
            paths = [sys.executable, "-B", str(script)]
            windows = "& " + " ".join("'" + part.replace("'", "''") + "'" for part in paths)
            return {"matcher": "", "hooks": [{
                "type": "command",
                "command": shlex.join(paths),
                "commandWindows": windows,
                "timeout": 10,
            }]}
        arguments = [sys.executable, "-B", str(script)]
        return {
            "enabled": True,
            "PreInvocation": [{
                "type": "command",
                "command": list2cmdline(arguments) if os.name == "nt" else shlex.join(arguments),
                "timeout": 10,
            }],
        }

    def install(
        self,
        runtime: str,
        *,
        home: Path | None = None,
        command: list[str],
        env: dict[str, str],
        dry_run: bool = True,
        include_skill: bool = True,
        include_hook: bool = True,
    ) -> dict:
        base_home = home or Path.home()
        adapter = get_adapter(runtime)
        hook_update = None
        hook_info = self._hook_targets(runtime, base_home) if include_hook else None
        if hook_info is not None and not dry_run:
            hooks_json, hook_script, event_name = hook_info
            content = render_hook_script(runtime)
            if hook_script.exists() and hook_script.read_text(encoding="utf-8") != content:
                raise FileExistsError("Hook script already exists with different contents")
            data = json.loads(hooks_json.read_text(encoding="utf-8-sig")) if hooks_json.is_file() else {}
            entry = self._hook_entry(runtime, hook_script)
            if runtime == "antigravity":
                current = data.get(_HOOK_ENTRY_NAME)
                if current is not None and current != entry:
                    raise FileExistsError("Antigravity hook group already exists with different contents")
                data[_HOOK_ENTRY_NAME] = entry
            else:
                hooks_map = data.setdefault("hooks", {})
                entries = [existing for existing in hooks_map.get(event_name, []) if existing != entry]
                hooks_map[event_name] = [*entries, entry]
            hook_update = (hooks_json, hook_script, content, json.dumps(data, indent=2) + "\n")
        merged_env = {"ACW_CLIENT": runtime, **env}
        with _install_transaction() as write:
            res = adapter.install_mcp(base_home, command, merged_env, self.backups_dir, dry_run=dry_run, write_text=write)
            if include_skill and _BUNDLED_SKILL.is_file():
                sdir = self._primary_skills_dir(runtime, base_home)
                if sdir is not None:
                    dest = sdir / "capwiki-router" / "SKILL.md"
                    if not dry_run:
                        content = _BUNDLED_SKILL.read_text(encoding="utf-8")
                        if _SKILL_MARKER not in content:
                            content = content.rstrip() + f"\n\n{_SKILL_MARKER}\n"
                        if not dest.exists():
                            write(dest, content)
                    res["skill_path"] = str(dest)

            if hook_update is not None:
                hooks_json, hook_script, hook_content, hook_config = hook_update
                _backup_file(hooks_json, self.backups_dir)
                write(hook_script, hook_content)
                write(hooks_json, hook_config)
        if hook_info is not None:
            res["hook_path"] = str(hook_info[1])
            res["hooks_config"] = str(hook_info[0])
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
            content = _BUNDLED_SKILL.read_text(encoding="utf-8")
            if _SKILL_MARKER not in content:
                content = content.rstrip() + f"\n\n{_SKILL_MARKER}\n"
            if skill_file.is_file() and skill_file.read_text(encoding="utf-8") == content:
                if not dry_run:
                    skill_file.unlink()
                    with suppress(OSError):
                        skill_dir.rmdir()
                res["skill_removed"] = True

        hook_info = self._hook_targets(runtime, base_home)
        if hook_info is not None:
            hooks_json, hook_script, event_name = hook_info
            if hooks_json.is_file():
                try:
                    data = json.loads(hooks_json.read_text(encoding="utf-8-sig"))
                except (json.JSONDecodeError, OSError):
                    data = {}
                entry = self._hook_entry(runtime, hook_script)
                removed = False
                if runtime == "antigravity":
                    if data.get(_HOOK_ENTRY_NAME) == entry:
                        del data[_HOOK_ENTRY_NAME]
                        removed = True
                else:
                    hooks_map = data.get("hooks", {})
                    entries = hooks_map.get(event_name, [])
                    kept = [existing for existing in entries if existing != entry]
                    if len(kept) != len(entries):
                        hooks_map[event_name] = kept
                        removed = True
                if removed:
                    if not dry_run:
                        _backup_file(hooks_json, self.backups_dir)
                        _atomic_write_text(hooks_json, json.dumps(data, indent=2) + "\n")
                    res["hook_removed"] = True
            if (
                res.get("hook_removed")
                and hook_script.is_file()
                and hook_script.read_text(encoding="utf-8") == render_hook_script(runtime)
            ):
                if not dry_run:
                    hook_script.unlink()
                res["hook_script_removed"] = True
        return res
