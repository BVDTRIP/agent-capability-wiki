from __future__ import annotations

import hashlib
import json
import os
import shlex
import sys
from subprocess import list2cmdline
from contextlib import contextmanager, suppress
from pathlib import Path

from capwiki.adapters.registry import get_adapter
from capwiki.adapters.runtimes import _atomic_write_bytes, _atomic_write_text, _backup_file, _json_fingerprint, _assert_unredirected, _read_json_object
from capwiki.integrations.hooks import Mode, SUPPORTED_ASSIST, render_hook_script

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
    writes: list[tuple[Path, bytes | None, bytes | None]] = []
    created_dirs: list[Path] = []

    def write(path: Path, content: str | None) -> None:
        before = _read_bytes_or_absent(path)
        if content is None:
            writes.append((path, before, None))
            path.unlink(missing_ok=True)
            return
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
            raise RuntimeError("Integration rollback incomplete; inspect backups: " + ", ".join(conflicts)) from cause
        raise


def resolve_mcp_command() -> list[str]:
    """Use the installed interpreter, preserving venv symlinks and paths with spaces."""
    if not sys.executable:
        raise FileNotFoundError("CapWiki interpreter is missing; reinstall the tool")
    executable = Path(os.path.abspath(sys.executable))
    if not executable.is_file():
        raise FileNotFoundError("CapWiki interpreter is missing; reinstall the tool")
    return [str(executable), "-m", "capwiki.mcp.server"]


class IntegrationManager:
    """Safe, backup-first installer and uninstaller for runtime MCP/skill/hook integrations."""

    def __init__(self, backups_dir: Path) -> None:
        self.backups_dir = Path(backups_dir).resolve()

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

    def _ownership_path(self, runtime: str, home: Path) -> Path:
        identity = hashlib.sha256(os.path.normcase(str(home.resolve())).encode("utf-8")).hexdigest()
        return self.backups_dir / "ownership" / f"{runtime}-{identity}.json"

    def _read_ownership(self, path: Path) -> dict:
        _assert_unredirected(path, self.backups_dir)
        if not path.exists():
            return {}
        data = _read_json_object(path)
        allowed = {"schema", "mcp", "skill", "skill_dir_created", "hook_group", "hook_script", "discovery_mode"}
        if not isinstance(data, dict) or data.get("schema") != 1 or set(data) - allowed or "mcp" not in data:
            raise ValueError("Invalid integration ownership manifest")
        for key in ("mcp", "skill", "hook_group", "hook_script"):
            value = data.get(key)
            if value is not None and (not isinstance(value, str) or len(value) != 64 or any(c not in "0123456789abcdef" for c in value)):
                raise ValueError("Invalid integration ownership digest")
        if "skill_dir_created" in data and not isinstance(data["skill_dir_created"], bool):
            raise ValueError("Invalid skill directory ownership")
        if data.get("discovery_mode", "manual") not in {"manual", "assist"}:
            raise ValueError("Invalid discovery mode")
        if not data["mcp"] or bool(data.get("hook_group")) != bool(data.get("hook_script")):
            raise ValueError("Incomplete integration ownership manifest")
        return data

    @staticmethod
    def _file_fingerprint(path: Path) -> str | None:
        raw = _read_bytes_or_absent(path)
        return hashlib.sha256(raw).hexdigest() if raw is not None else None

    @staticmethod
    def _check_owner(component: str, current: str | None, expected: str | None) -> None:
        if current != expected:
            raise FileExistsError(f"{component} ownership conflict; existing content preserved")

    def _skill_target(self, runtime: str, home: Path) -> Path | None:
        directory = self._primary_skills_dir(runtime, home)
        if directory is None:
            return None
        target = directory / "capwiki-router/SKILL.md"
        _assert_unredirected(target, home)
        return target

    def _skill_content(self) -> str:
        content = _BUNDLED_SKILL.read_text(encoding="utf-8")
        return content if _SKILL_MARKER in content else content.rstrip() + f"\n\n{_SKILL_MARKER}\n"

    def _plan_hook(self, runtime: str, home: Path, owned: dict, *, install: bool, mode: Mode = "manual"):
        hooks_json, hook_script, event_name = self._hook_targets(runtime, home)
        _assert_unredirected(hooks_json, home)
        _assert_unredirected(hook_script, home)
        data = _read_json_object(hooks_json)
        self._check_owner("Hook script", self._file_fingerprint(hook_script), owned.get("hook_script"))
        if runtime == "antigravity":
            current = _json_fingerprint(data[_HOOK_ENTRY_NAME]) if _HOOK_ENTRY_NAME in data else None
            self._check_owner("Hook group", current, owned.get("hook_group"))
            data.pop(_HOOK_ENTRY_NAME, None)
        else:
            hooks_map = data.setdefault("hooks", {})
            if not isinstance(hooks_map, dict) or not isinstance(hooks_map.get(event_name, []), list):
                raise ValueError("Codex hook configuration has an invalid shape")
            entries = hooks_map.get(event_name, [])
            candidates = [entry for entry in entries if hook_script.name in json.dumps(entry)]
            if len(candidates) > 1:
                raise FileExistsError("Ambiguous hook ownership")
            current = _json_fingerprint(candidates[0]) if candidates else None
            self._check_owner("Hook group", current, owned.get("hook_group"))
            hooks_map[event_name] = [entry for entry in entries if entry not in candidates]
        if hook_script.name in json.dumps(data):
            raise FileExistsError("Another hook references the managed script")
        if install:
            entry = self._hook_entry(runtime, hook_script)
            if runtime == "antigravity":
                data[_HOOK_ENTRY_NAME] = entry
            else:
                hooks_map[event_name].append(entry)
            content = (render_hook_script(runtime, mode=mode, instance=self.backups_dir.parent)
                       if mode == "assist" else render_hook_script(runtime))
            fingerprints = {"hook_group": _json_fingerprint(entry),
                            "hook_script": hashlib.sha256(content.encode("utf-8")).hexdigest()}
        else:
            content, fingerprints = None, {}
        return hooks_json, hook_script, json.dumps(data, indent=2) + "\n", content, fingerprints

    def install(
        self, runtime: str, *, home: Path | None = None,
        command: list[str], env: dict[str, str], dry_run: bool = True,
        include_skill: bool = True, include_hook: bool = True,
        mode: Mode | None = None,
    ) -> dict:
        base_home = (home or Path.home()).resolve()
        adapter = get_adapter(runtime)
        manifest = self._ownership_path(runtime, base_home)
        owned = self._read_ownership(manifest)
        self._check_owner("MCP entry", adapter.mcp_fingerprint(base_home), owned.get("mcp"))
        next_owned = {"schema": 1, **owned}
        mode = mode if mode is not None else owned.get("discovery_mode", "manual")
        if mode not in {"manual", "assist"}:
            raise ValueError("Invalid discovery mode")
        if mode == "assist" and (runtime not in SUPPORTED_ASSIST or not include_hook):
            raise ValueError("Assist is unavailable for this runtime")

        skill_file = self._skill_target(runtime, base_home) if include_skill and _BUNDLED_SKILL.is_file() else None
        skill_content = None
        if skill_file is not None:
            self._check_owner("Skill wrapper", self._file_fingerprint(skill_file), owned.get("skill"))
            skill_content = self._skill_content()
            next_owned["skill"] = hashlib.sha256(skill_content.encode("utf-8")).hexdigest()
            next_owned["skill_dir_created"] = owned.get("skill_dir_created", not skill_file.parent.exists())

        hook_info = self._hook_targets(runtime, base_home) if include_hook else None
        hook_update = self._plan_hook(runtime, base_home, owned, install=True, mode=mode) if hook_info is not None else None
        if hook_update is not None:
            next_owned.update(hook_update[4])
            next_owned["discovery_mode"] = mode
        merged_env = {"ACW_CLIENT": runtime, **env}
        with _install_transaction() as write:
            res = adapter.install_mcp(base_home, command, merged_env, self.backups_dir,
                                      dry_run=dry_run, write_text=write, expected_fingerprint=owned.get("mcp"))
            if skill_file is not None:
                res["skill_path"] = str(skill_file)
                if not dry_run:
                    _assert_unredirected(skill_file, base_home)
                    self._check_owner("Skill wrapper", self._file_fingerprint(skill_file), owned.get("skill"))
                    _backup_file(skill_file, self.backups_dir)
                    write(skill_file, skill_content)
            if hook_update is not None:
                if not dry_run:
                    hook_update = self._plan_hook(runtime, base_home, owned, install=True, mode=mode)
                    next_owned.update(hook_update[4])
                hooks_json, hook_script, hook_config, hook_content, _ = hook_update
                res["hook_path"] = str(hook_script)
                res["hooks_config"] = str(hooks_json)
                if not dry_run:
                    _backup_file(hooks_json, self.backups_dir)
                    _backup_file(hook_script, self.backups_dir)
                    write(hook_script, hook_content)
                    write(hooks_json, hook_config)
            if not dry_run:
                next_owned["mcp"] = res.pop("entry_fingerprint")
                self._check_owner("Written MCP entry", adapter.mcp_fingerprint(base_home), next_owned["mcp"])
                if self._read_ownership(manifest) != owned:
                    raise FileExistsError("Integration ownership changed during install")
                write(manifest, json.dumps(next_owned, indent=2) + "\n")
        res["discovery_mode"] = mode
        if dry_run:
            targets = [manifest, Path(res["config_path"])]
            if skill_file is not None:
                targets.append(skill_file)
            if hook_update is not None:
                targets.extend(hook_update[:2])
            res["preview_fingerprint"] = _json_fingerprint(
                [(str(path), self._file_fingerprint(path)) for path in targets]
            )
        return res

    def inspect_launch(self, runtime: str, *, home: Path, command: list[str], env: dict[str, str]) -> dict:
        """Check owned config against the expected launch, without executing config commands."""
        base_home = home.resolve()
        adapter = get_adapter(runtime)
        owned = self._read_ownership(self._ownership_path(runtime, base_home))
        current = adapter.mcp_fingerprint(base_home)
        if current is None and not owned:
            return {"status": "not_configured"}
        if not owned or current != owned.get("mcp"):
            return {"status": "conflict", "reason": "ownership_unverified_or_changed"}
        preview = self.install(runtime, home=base_home, command=command, env=env, dry_run=True)
        expected = (hashlib.sha256(preview["block"].encode("utf-8")).hexdigest()
                    if "block" in preview else _json_fingerprint(preview["entry"]))
        if current != expected:
            return {"status": "configured", "reason": "launch_requires_repair"}
        return {"status": "configured", "reason": "owned_launch_matches",
                "hook_configured": bool(owned.get("hook_group"))}

    def uninstall(self, runtime: str, *, home: Path | None = None, dry_run: bool = True) -> dict:
        base_home = (home or Path.home()).resolve()
        adapter = get_adapter(runtime)
        manifest = self._ownership_path(runtime, base_home)
        try:
            owned = self._read_ownership(manifest)
            if not owned:
                return {"runtime": runtime, "removed": False, "reason": "ownership_unverified", "dry_run": dry_run}
            self._check_owner("MCP entry", adapter.mcp_fingerprint(base_home), owned["mcp"])
            skill_file = self._skill_target(runtime, base_home) if owned.get("skill") else None
            if skill_file is not None:
                self._check_owner("Skill wrapper", self._file_fingerprint(skill_file), owned["skill"])
            hook_update = self._plan_hook(runtime, base_home, owned, install=False) if owned.get("hook_group") else None
        except (FileExistsError, ValueError):
            return {"runtime": runtime, "removed": False, "reason": "ownership_conflict", "dry_run": dry_run}

        with _install_transaction() as write:
            res = adapter.uninstall_mcp(base_home, self.backups_dir, dry_run=dry_run,
                                        write_text=write, expected_fingerprint=owned["mcp"])
            if dry_run or not res.get("removed"):
                return res
            if skill_file is not None:
                _assert_unredirected(skill_file, base_home)
                self._check_owner("Skill wrapper", self._file_fingerprint(skill_file), owned["skill"])
                _backup_file(skill_file, self.backups_dir)
                write(skill_file, None)
                res["skill_removed"] = True
            if hook_update is not None:
                hook_update = self._plan_hook(runtime, base_home, owned, install=False)
                hooks_json, hook_script, hook_config, _, _ = hook_update
                _backup_file(hooks_json, self.backups_dir)
                _backup_file(hook_script, self.backups_dir)
                write(hooks_json, hook_config)
                write(hook_script, None)
                res.update(hook_removed=True, hook_script_removed=True)
            if self._read_ownership(manifest) != owned:
                raise FileExistsError("Integration ownership changed during uninstall")
            write(manifest, None)
        if skill_file is not None and owned.get("skill_dir_created"):
            with suppress(OSError):
                skill_file.parent.rmdir()
        return res
