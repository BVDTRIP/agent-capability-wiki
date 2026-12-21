"""Stdlib-only bounded workspace context inference and skill glob matching."""
from __future__ import annotations

import fnmatch
import os
import re
from collections.abc import Sequence
from pathlib import Path
from typing import Any

_SKIP_DIRS = frozenset({
    ".git",
    "node_modules",
    ".venv",
    "venv",
    "__pycache__",
    "dist",
    "build",
    ".next",
    "target",
    ".pytest_cache",
})

_MAX_READ_BYTES = 4096

_MANIFEST_TOKENS: dict[str, tuple[tuple[str, ...], tuple[str, ...]]] = {
    "Cargo.toml": (("rust",), ("makepad",)),
    "pyproject.toml": (("python",), ("pytest", "fastmcp", "fastapi", "pydantic")),
    "requirements.txt": (("python",), ("pytest", "fastmcp", "fastapi", "pydantic")),
    "package.json": (
        ("node", "javascript"),
        ("react", "next", "typescript", "remotion", "vite", "playwright", "vitest"),
    ),
}

_TOKEN_PATTERNS: dict[str, re.Pattern[str]] = {
    token: re.compile(rf"(?<![a-z0-9]){re.escape(token)}(?![a-z0-9])")
    for _, optional in _MANIFEST_TOKENS.values()
    for token in optional
}


def _read_head_lower(path: Path) -> str:
    try:
        with path.open("rb") as fh:
            return fh.read(_MAX_READ_BYTES).decode("utf-8", errors="replace").lower()
    except OSError:
        return ""


def _inspect_file(path: Path, fname: str, rel_posix: str, markers: set[str], stack: set[str]) -> None:
    if fname in _MANIFEST_TOKENS:
        markers.add(rel_posix)
        base_tokens, optional_tokens = _MANIFEST_TOKENS[fname]
        stack.update(base_tokens)
        head = _read_head_lower(path)
        if head:
            for tok in optional_tokens:
                if _TOKEN_PATTERNS[tok].search(head):
                    stack.add(tok)
        return

    if fname in {"Dockerfile", "docker-compose.yml"}:
        markers.add(rel_posix)
        stack.add("docker")
        return

    if fnmatch.fnmatch(fname, "remotion.config.*"):
        markers.add(rel_posix)
        stack.update(("remotion", "video"))
        return

    if rel_posix == "prisma/schema.prisma" or rel_posix.endswith("/prisma/schema.prisma"):
        markers.add(rel_posix)
        stack.update(("prisma", "database"))


def infer_workspace_context(
    root: Path | str,
    *,
    max_depth: int = 2,
    max_files: int = 200,
) -> dict[str, Any]:
    """Infer stack tokens and marker files via a bounded filesystem walk.

    Never descends into ``_SKIP_DIRS``, never reads more than 4 KB of any
    manifest, and never spawns subprocesses (including ``git``).
    """
    root_str = str(root)
    root_path = Path(root)
    try:
        if not root_path.exists() or not root_path.is_dir():
            return {
                "root": root_str,
                "markers": [],
                "stack": [],
                "context_hint": "",
                "truncated": False,
            }
    except OSError:
        return {
            "root": root_str,
            "markers": [],
            "stack": [],
            "context_hint": "",
            "truncated": False,
        }

    markers: set[str] = set()
    stack: set[str] = set()
    truncated = False
    files_seen = 0
    depth_limit = max(0, max_depth)
    file_limit = max(0, max_files)

    try:
        for dirpath, dirnames, filenames in os.walk(root_path, topdown=True, onerror=lambda _e: None):
            current = Path(dirpath)
            try:
                rel_dir = current.relative_to(root_path)
            except ValueError:
                dirnames[:] = []
                continue

            depth = len(rel_dir.parts)
            rel_dir_posix = "" if rel_dir == Path(".") else rel_dir.as_posix()

            next_dirs: list[str] = []
            for dname in sorted(dirnames):
                if dname == ".obsidian":
                    marker = f"{rel_dir_posix}/{dname}" if rel_dir_posix else dname
                    markers.add(marker)
                    stack.add("obsidian")
                    continue
                if dname in _SKIP_DIRS:
                    continue
                next_dirs.append(dname)

            if depth >= depth_limit:
                if next_dirs:
                    truncated = True
                dirnames[:] = []
            else:
                dirnames[:] = next_dirs

            for fname in sorted(filenames):
                if files_seen >= file_limit:
                    truncated = True
                    dirnames[:] = []
                    break
                files_seen += 1
                rel_posix = f"{rel_dir_posix}/{fname}" if rel_dir_posix else fname
                _inspect_file(current / fname, fname, rel_posix, markers, stack)

            if truncated and files_seen >= file_limit:
                break
    except OSError:
        truncated = True

    sorted_markers = sorted(markers)
    sorted_stack = sorted(stack)
    return {
        "root": root_str,
        "markers": sorted_markers,
        "stack": sorted_stack,
        "context_hint": " ".join(sorted_stack),
        "truncated": truncated,
    }


def _expand_glob_variants(pattern: str) -> list[str]:
    norm = pattern.replace("\\", "/")
    variants = [norm]
    stripped = norm
    while stripped.startswith("**/"):
        stripped = stripped[3:]
        variants.append(stripped)
    if "/**/" in norm:
        collapsed = norm.replace("/**/", "/")
        if collapsed not in variants:
            variants.append(collapsed)
    return variants


def match_skill_globs(paths: Sequence[str], globs: Sequence[str]) -> list[str]:
    """Return sorted normalized paths matching any glob pattern.

    Normalizes backslashes to ``/`` and strips leading ``**/`` prefixes so
    patterns like ``**/*.py`` match both root-level and nested files.
    """
    if not paths or not globs:
        return []
    expanded = [variant for g in globs for variant in _expand_glob_variants(g)]
    matched: set[str] = set()
    for raw_path in paths:
        norm_path = raw_path.replace("\\", "/")
        if any(fnmatch.fnmatch(norm_path, pat) for pat in expanded):
            matched.add(norm_path)
    return sorted(matched)
