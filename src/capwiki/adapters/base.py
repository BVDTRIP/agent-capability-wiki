from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Callable, Literal

from capwiki.config.settings import SourceRoot


class CapabilityState(str, Enum):
    INSTALLED = "installed"
    CONFIGURED = "configured"
    REACHABLE = "reachable"
    ENABLED = "enabled"
    USABLE_BY_CLIENT = "usable_by_client"


VerificationTier = Literal["verified_local", "documented_schema", "best_effort"]


@dataclass(frozen=True)
class DetectedRuntime:
    name: str
    config_path: Path | None
    skills_dirs: list[Path] = field(default_factory=list)
    mcp_configured: bool = False
    hooks_supported: bool = False
    verification_tier: VerificationTier = "documented_schema"


class RuntimeAdapter(ABC):
    name: str
    verification_tier: VerificationTier = "documented_schema"
    hooks_supported: bool = False

    @abstractmethod
    def detect(self, home: Path) -> DetectedRuntime | None: ...

    @abstractmethod
    def discover_sources(self, home: Path) -> list[SourceRoot]: ...

    @abstractmethod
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
    ) -> dict: ...

    @abstractmethod
    def mcp_fingerprint(self, home: Path) -> str | None: ...

    @abstractmethod
    def uninstall_mcp(
        self, home: Path, backups_dir: Path, dry_run: bool = True, *,
        write_text: Callable[[Path, str], None] | None = None,
        expected_fingerprint: str | None = None,
    ) -> dict: ...
