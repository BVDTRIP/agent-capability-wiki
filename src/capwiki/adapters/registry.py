from __future__ import annotations

from pathlib import Path

from capwiki.adapters.base import DetectedRuntime, RuntimeAdapter
from capwiki.adapters.runtimes import (
    AntigravityAdapter,
    ClaudeCodeAdapter,
    CodexAdapter,
    CursorAdapter,
    GeminiCliAdapter,
    OpenCodeAdapter,
)

ALL_ADAPTERS: tuple[RuntimeAdapter, ...] = (
    AntigravityAdapter(),
    CodexAdapter(),
    ClaudeCodeAdapter(),
    OpenCodeAdapter(),
    GeminiCliAdapter(),
    CursorAdapter(),
)


def get_adapter(name: str) -> RuntimeAdapter:
    for adapter in ALL_ADAPTERS:
        if adapter.name == name:
            return adapter
    raise KeyError(f"Unknown runtime adapter: {name}")


def detect_all_runtimes(home: Path | None = None) -> list[DetectedRuntime]:
    base = home or Path.home()
    found: list[DetectedRuntime] = []
    for adapter in ALL_ADAPTERS:
        rt = adapter.detect(base)
        if rt is not None:
            found.append(rt)
    return found
