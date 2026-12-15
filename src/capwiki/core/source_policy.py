"""Authorization is independent of whether the latest scan succeeded."""
from __future__ import annotations

import fnmatch
import os
import stat
from pathlib import Path

from capwiki.config.settings import SourceRoot


def absolute_path(path: str | Path) -> Path:
    return Path(os.path.abspath(os.path.expanduser(path)))


def is_reparse_point(path: Path) -> bool:
    info = path.lstat()
    return stat.S_ISLNK(info.st_mode) or bool(
        getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    )


class SourcePolicy:
    def __init__(self, sources: list[SourceRoot], exclusions: list[str], *, allow_authorized_links: bool = False) -> None:
        self.roots = [(source, absolute_path(source.path)) for source in sources]
        self.patterns = [os.path.normcase(pattern).replace("\\", "/") for pattern in exclusions if pattern]
        self._root_status: dict[Path, str] = {}
        self.allow_authorized_links = allow_authorized_links
        self.source_states: dict[str, str] = {}

    def _excluded(self, path: Path, root: Path) -> bool:
        candidates = []
        current = path
        while current.is_relative_to(root):
            candidates.extend((current.relative_to(root).as_posix(), current.as_posix()))
            if current == root:
                break
            current = current.parent
        for pattern in self.patterns:
            variants = {pattern}
            if pattern.startswith("**/"):
                variants.add(pattern[3:])
            variants |= {p[:-3] for p in variants if p.endswith("/**")}
            if any(fnmatch.fnmatchcase(os.path.normcase(c).replace("\\", "/"), p)
                   for c in candidates for p in variants):
                return True
        return False

    def matching_root(self, path: Path) -> Path | None:
        if any(not src.enabled and path.is_relative_to(root) for src, root in self.roots):
            return None
        allowed = [root for src, root in self.roots
                   if src.enabled and path.is_relative_to(root)]
        if not allowed or any(self._excluded(path, root) for root in allowed):
            return None
        return max(allowed, key=lambda root: len(root.parts))

    def root_status(self, root: Path) -> str:
        if root not in self._root_status:
            try:
                resolved = root.resolve(strict=True)
                redirected = is_reparse_point(root) or resolved != root
                if redirected and not (
                    self.allow_authorized_links and resolved != root
                    and self.matching_root(resolved) is not None
                ):
                    state = "unsafe"
                else:
                    state = "available" if root.is_dir() else "unavailable"
            except (OSError, RuntimeError):
                state = "unavailable"
            self._root_status[root] = state
        return self._root_status[root]

    def status(self, value: str | Path, *, source_states: dict[str, str] | None = None) -> str:
        path = absolute_path(value)
        root = self.matching_root(path)
        if root is None:
            return "revoked"
        root_state = self.root_status(root)
        if root_state != "available":
            return root_state
        # Check each component, not only the final file, including Windows
        # reparse points on Python 3.11 where Path.is_junction is unavailable.
        try:
            part = root
            for name in path.relative_to(root).parts:
                part = part / name
                if is_reparse_point(part) and not self.allow_authorized_links:
                    return "unsafe"
            resolved = path.resolve(strict=True)
            if self.allow_authorized_links:
                if self.matching_root(resolved) is None:
                    return "unsafe"
            elif not resolved.is_relative_to(root):
                return "unsafe"
        except (OSError, RuntimeError):
            return "unavailable"
        effective_states = self.source_states if source_states is None else source_states
        if effective_states.get(str(root)) == "unavailable":
            return "unavailable"
        return "available"
