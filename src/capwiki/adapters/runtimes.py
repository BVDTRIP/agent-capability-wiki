from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import tempfile
import tomllib
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from capwiki.adapters.base import DetectedRuntime, RuntimeAdapter, VerificationTier
from capwiki.config.settings import SourceRoot
from capwiki.core.source_policy import is_reparse_point


def _atomic_write_text(path: Path, content: str) -> None:
    _atomic_write_bytes(path, content.encode("utf-8"))


def _atomic_write_bytes(path: Path, content: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".capwiki-", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(content)
        os.replace(tmp_name, path)
    except Exception:
        Path(tmp_name).unlink(missing_ok=True)
        raise


def _backup_file(path: Path, backups_dir: Path) -> Path | None:
    if not path.is_file():
        return None
    backups_dir.mkdir(parents=True, exist_ok=True)
    raw = path.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()[:12]
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    dest = backups_dir / f"{path.name}.{stamp}.{digest}.bak"
    dest.write_bytes(raw)
    return dest


def _assert_unredirected(path: Path, root: Path) -> None:
    current = root
    for part in path.relative_to(root).parts:
        current /= part
        try:
            if is_reparse_point(current):
                raise FileExistsError("Integration target is redirected; no write performed")
        except FileNotFoundError:
            break


def _read_json_object(path: Path) -> dict:
    if not path.is_file():
        return {}

    def unique_pairs(pairs):
        obj = {}
        for key, value in pairs:
            if key in obj:
                raise ValueError("Duplicate JSON configuration key")
            obj[key] = value
        return obj

    data = json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=unique_pairs)
    if not isinstance(data, dict):
        raise ValueError("Integration configuration must be an object")
    return data


def _json_fingerprint(value) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("utf-8")).hexdigest()


class _JsonMcpAdapter(RuntimeAdapter):
    config_rel: str
    skills_rels: tuple[str, ...]
    mcp_root_key: tuple[str, ...] = ("mcpServers",)
    server_key: str = "capwiki"

    def _config_path(self, home: Path) -> Path:
        return home / self.config_rel

    def _read_json(self, path: Path) -> dict:
        return _read_json_object(path)

    def _get_servers_dict(self, data: dict, create: bool = False) -> dict:
        if not isinstance(data, dict):
            raise ValueError("MCP configuration must be an object")
        cur = data
        for key in self.mcp_root_key:
            if key not in cur:
                if not create:
                    return {}
                cur[key] = {}
            if not isinstance(cur[key], dict):
                raise ValueError("MCP server container must be an object")
            cur = cur[key]
        return cur

    def detect(self, home: Path) -> DetectedRuntime | None:
        cfg = self._config_path(home)
        skills = [home / rel for rel in self.skills_rels if (home / rel).is_dir()]
        # A home-level config (Claude) has no dedicated parent directory.
        has_config_directory = cfg.parent != home and cfg.parent.is_dir()
        if not cfg.is_file() and not skills and not has_config_directory:
            return None
        mcp_configured = False
        if cfg.is_file():
            try:
                servers = self._get_servers_dict(self._read_json(cfg))
                mcp_configured = self.server_key in servers
            except (ValueError, OSError):
                pass
        return DetectedRuntime(
            name=self.name,
            config_path=cfg if cfg.is_file() else None,
            skills_dirs=skills,
            mcp_configured=mcp_configured,
            hooks_supported=self.hooks_supported,
            verification_tier=self.verification_tier,
        )

    def discover_sources(self, home: Path) -> list[SourceRoot]:
        return [
            SourceRoot(name=f"{self.name}_{idx}", path=str(home / rel), tier="hot", client=self.name)
            for idx, rel in enumerate(self.skills_rels)
            if (home / rel).is_dir()
        ]

    def mcp_fingerprint(self, home: Path) -> str | None:
        cfg_path = self._config_path(home)
        _assert_unredirected(cfg_path, home)
        servers = self._get_servers_dict(self._read_json(cfg_path))
        return _json_fingerprint(servers[self.server_key]) if self.server_key in servers else None

    def install_mcp(
        self,
        home: Path,
        command: list[str],
        env: dict[str, str],
        backups_dir: Path,
        dry_run: bool = True,
        *,
        write_text: Callable[[Path, str], None] | None = None,
        expected_fingerprint: str | None = None,
    ) -> dict:
        cfg_path = self._config_path(home)
        _assert_unredirected(cfg_path, home)
        data = self._read_json(cfg_path)
        servers = self._get_servers_dict(data, create=True)
        current = _json_fingerprint(servers[self.server_key]) if self.server_key in servers else None
        if current != expected_fingerprint:
            raise FileExistsError("MCP entry ownership conflict")
        entry = {"command": command[0], "args": command[1:], "env": env}
        servers[self.server_key] = entry
        if dry_run:
            return {"runtime": self.name, "config_path": str(cfg_path), "dry_run": True, "applied": False, "entry": entry}
        backup = _backup_file(cfg_path, backups_dir)
        (write_text or _atomic_write_text)(cfg_path, json.dumps(data, indent=2) + "\n")
        return {
            "runtime": self.name,
            "config_path": str(cfg_path),
            "dry_run": False,
            "applied": True,
            "entry_fingerprint": _json_fingerprint(entry),
            "backup_path": str(backup) if backup else None,
        }

    def uninstall_mcp(self, home: Path, backups_dir: Path, dry_run: bool = True, *,
                      write_text: Callable[[Path, str], None] | None = None,
                      expected_fingerprint: str | None = None) -> dict:
        cfg_path = self._config_path(home)
        _assert_unredirected(cfg_path, home)
        if not cfg_path.is_file():
            return {"runtime": self.name, "config_path": str(cfg_path), "removed": False, "reason": "config_missing"}
        data = self._read_json(cfg_path)
        servers = self._get_servers_dict(data, create=False)
        if self.server_key not in servers:
            return {"runtime": self.name, "config_path": str(cfg_path), "removed": False, "reason": "not_installed"}
        if _json_fingerprint(servers[self.server_key]) != expected_fingerprint:
            return {"runtime": self.name, "config_path": str(cfg_path), "removed": False, "reason": "ownership_conflict"}
        if dry_run:
            return {"runtime": self.name, "config_path": str(cfg_path), "dry_run": True, "removed": False}
        backup = _backup_file(cfg_path, backups_dir)
        del servers[self.server_key]
        (write_text or _atomic_write_text)(cfg_path, json.dumps(data, indent=2) + "\n")
        return {
            "runtime": self.name,
            "config_path": str(cfg_path),
            "dry_run": False,
            "removed": True,
            "backup_path": str(backup) if backup else None,
        }


class AntigravityAdapter(_JsonMcpAdapter):
    name = "antigravity"
    verification_tier: VerificationTier = "verified_local"
    hooks_supported = True
    config_rel = ".gemini/config/mcp_config.json"
    skills_rels = (".gemini/config/skills", ".gemini/antigravity/skills", ".gemini/antigravity/builtin/skills")


class ClaudeCodeAdapter(_JsonMcpAdapter):
    name = "claude_code"
    verification_tier: VerificationTier = "documented_schema"
    hooks_supported = True
    config_rel = ".claude.json"
    skills_rels = (".claude/skills",)


class OpenCodeAdapter(_JsonMcpAdapter):
    name = "opencode"
    verification_tier: VerificationTier = "documented_schema"
    hooks_supported = False
    config_rel = ".config/opencode/opencode.json"
    skills_rels = (".config/opencode/skills",)
    mcp_root_key = ("mcp",)


class GeminiCliAdapter(_JsonMcpAdapter):
    name = "gemini_cli"
    verification_tier: VerificationTier = "verified_local"
    hooks_supported = False
    config_rel = ".gemini/settings.json"
    skills_rels = (".gemini/skills",)


class CursorAdapter(_JsonMcpAdapter):
    name = "cursor"
    verification_tier: VerificationTier = "verified_local"
    hooks_supported = False
    config_rel = ".cursor/mcp.json"
    skills_rels = (".cursor/skills",)


class CodexAdapter(RuntimeAdapter):
    name = "codex"
    verification_tier: VerificationTier = "verified_local"
    hooks_supported = True
    _SECTION_START = "# >>> capwiki managed >>>"
    _SECTION_END = "# <<< capwiki managed <<<"

    def _config_path(self, home: Path) -> Path:
        return home / ".codex/config.toml"

    def detect(self, home: Path) -> DetectedRuntime | None:
        cfg = self._config_path(home)
        skills = [home / ".codex/skills"] if (home / ".codex/skills").is_dir() else []
        if not cfg.is_file() and not skills and not cfg.parent.is_dir():
            return None
        mcp_configured = False
        if cfg.is_file():
            mcp_configured = "[mcp_servers.capwiki]" in cfg.read_text(encoding="utf-8")
        return DetectedRuntime(
            name=self.name,
            config_path=cfg if cfg.is_file() else None,
            skills_dirs=skills,
            mcp_configured=mcp_configured,
            hooks_supported=True,
            verification_tier=self.verification_tier,
        )

    def discover_sources(self, home: Path) -> list[SourceRoot]:
        p = home / ".codex/skills"
        return [SourceRoot(name="codex_skills", path=str(p), tier="hot", client=self.name)] if p.is_dir() else []

    def _render_toml_block(self, command: list[str], env: dict[str, str]) -> str:
        args_toml = ", ".join(json.dumps(a) for a in command[1:])
        lines = [
            self._SECTION_START,
            "[mcp_servers.capwiki]",
            f"command = {json.dumps(command[0])}",
            f"args = [{args_toml}]",
        ]
        if env:
            lines.append("[mcp_servers.capwiki.env]")
            for k, v in sorted(env.items()):
                lines.append(f"{k} = {json.dumps(v)}")
        lines.append(self._SECTION_END)
        return "\n".join(lines) + "\n"

    def _inspect_mcp(self, home: Path):
        cfg_path = self._config_path(home)
        _assert_unredirected(cfg_path, home)
        existing = cfg_path.read_bytes().decode("utf-8") if cfg_path.is_file() else ""
        parsed = tomllib.loads(existing.removeprefix("\ufeff"))
        servers = parsed.get("mcp_servers", {})
        if not isinstance(servers, dict):
            raise ValueError("Codex mcp_servers must be a table")
        pattern = rf"(?m)^{re.escape(self._SECTION_START)}\r?\n[\s\S]*?^{re.escape(self._SECTION_END)}(?:\r?\n|$)"
        blocks = list(re.finditer(pattern, existing))
        if not blocks:
            if "capwiki" in servers or self._SECTION_START in existing or self._SECTION_END in existing:
                raise FileExistsError("Unowned or malformed Codex MCP entry")
            return existing, None, None
        if len(blocks) != 1 or existing.count(self._SECTION_START) != 1 or existing.count(self._SECTION_END) != 1:
            raise FileExistsError("Ambiguous Codex MCP markers")
        match = blocks[0]
        block = match.group()
        section = tomllib.loads(block)
        if set(section) != {"mcp_servers"} or set(section["mcp_servers"]) != {"capwiki"}:
            raise FileExistsError("Foreign data inside Codex MCP markers")
        if servers.get("capwiki") != section["mcp_servers"]["capwiki"]:
            raise FileExistsError("Codex MCP entry extends outside managed markers")
        expected_foreign = dict(parsed)
        expected_foreign["mcp_servers"] = {key: value for key, value in servers.items() if key != "capwiki"}
        if not expected_foreign["mcp_servers"]:
            expected_foreign.pop("mcp_servers")
        remaining = tomllib.loads((existing[:match.start()] + existing[match.end():]).removeprefix("\ufeff"))
        if remaining.get("mcp_servers") == {}:
            remaining.pop("mcp_servers")
        if remaining != expected_foreign:
            raise FileExistsError("Codex MCP markers do not isolate the managed entry")
        return existing, match, hashlib.sha256(block.encode("utf-8")).hexdigest()

    def mcp_fingerprint(self, home: Path) -> str | None:
        return self._inspect_mcp(home)[2]

    def install_mcp(
        self, home: Path, command: list[str], env: dict[str, str], backups_dir: Path,
        dry_run: bool = True, *, write_text: Callable[[Path, str], None] | None = None,
        expected_fingerprint: str | None = None,
    ) -> dict:
        cfg_path = self._config_path(home)
        existing, match, fingerprint = self._inspect_mcp(home)
        if fingerprint != expected_fingerprint:
            raise FileExistsError("MCP entry ownership conflict")
        block = self._render_toml_block(command, env)
        if "\r\n" in existing:
            block = block.replace("\n", "\r\n")
        if match:
            updated = existing[:match.start()] + block + existing[match.end():]
        else:
            separator = "" if not existing or existing.endswith("\n") else "\r\n" if "\r\n" in existing else "\n"
            updated = existing + separator + block
        tomllib.loads(updated.removeprefix("\ufeff"))
        if dry_run:
            return {"runtime": self.name, "config_path": str(cfg_path), "dry_run": True, "applied": False, "block": block}
        backup = _backup_file(cfg_path, backups_dir)
        (write_text or _atomic_write_text)(cfg_path, updated)
        return {
            "runtime": self.name, "config_path": str(cfg_path), "dry_run": False,
            "applied": True, "backup_path": str(backup) if backup else None,
            "entry_fingerprint": hashlib.sha256(block.encode("utf-8")).hexdigest(),
        }

    def uninstall_mcp(self, home: Path, backups_dir: Path, dry_run: bool = True, *,
                      write_text: Callable[[Path, str], None] | None = None,
                      expected_fingerprint: str | None = None) -> dict:
        cfg_path = self._config_path(home)
        try:
            existing, match, fingerprint = self._inspect_mcp(home)
        except (ValueError, FileExistsError):
            return {"runtime": self.name, "config_path": str(cfg_path), "removed": False, "reason": "ownership_conflict"}
        if match is None or fingerprint != expected_fingerprint:
            return {"runtime": self.name, "config_path": str(cfg_path), "removed": False,
                    "reason": "not_installed" if match is None else "ownership_conflict"}
        if dry_run:
            return {"runtime": self.name, "config_path": str(cfg_path), "dry_run": True, "removed": False}
        cleaned = existing[:match.start()] + existing[match.end():]
        tomllib.loads(cleaned.removeprefix("\ufeff"))
        backup = _backup_file(cfg_path, backups_dir)
        (write_text or _atomic_write_text)(cfg_path, cleaned)
        return {
            "runtime": self.name, "config_path": str(cfg_path), "dry_run": False,
            "removed": True, "backup_path": str(backup) if backup else None,
        }
