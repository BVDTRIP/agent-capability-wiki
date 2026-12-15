from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from platformdirs import user_data_dir


@dataclass(frozen=True)
class InstancePaths:
    """Resolved filesystem layout for a single user CapWiki instance."""

    root: Path

    @classmethod
    def resolve(cls, explicit: str | Path | None = None) -> "InstancePaths":
        if explicit is not None:
            return cls(root=Path(explicit).expanduser().resolve())
        env_dir = os.environ.get("CAPWIKI_INSTANCE", "").strip()
        if env_dir:
            return cls(root=Path(env_dir).expanduser().resolve())
        return cls(root=Path(user_data_dir("capwiki", appauthor=False)).resolve())

    @property
    def config_file(self) -> Path:
        return self.root / "config.toml"

    @property
    def wiki_dir(self) -> Path:
        return self.root / "wiki"

    @property
    def entities_dir(self) -> Path:
        return self.wiki_dir / "entities"

    @property
    def capabilities_dir(self) -> Path:
        return self.entities_dir / "capabilities"

    @property
    def data_dir(self) -> Path:
        return self.root / "data"

    @property
    def inventory_db(self) -> Path:
        return self.data_dir / "inventory.sqlite"

    @property
    def retrieval_db(self) -> Path:
        return self.data_dir / "retrieval.sqlite"

    @property
    def queue_db(self) -> Path:
        return self.data_dir / "queue.sqlite"

    @property
    def vectors_db(self) -> Path:
        return self.data_dir / "vectors.sqlite"

    @property
    def overlay_file(self) -> Path:
        return self.data_dir / "active-skill-semantic-overlay.json"

    @property
    def overlay_cache_file(self) -> Path:
        return self.data_dir / "overlay-enrichment-cache.json"

    @property
    def skill_graph_file(self) -> Path:
        return self.data_dir / "skill-graph.json"

    @property
    def graphify_file(self) -> Path:
        return self.data_dir / "graphify-out" / "graph.json"

    @property
    def graph_report_file(self) -> Path:
        return self.wiki_dir / "GRAPH_REPORT.md"

    @property
    def memory_dir(self) -> Path:
        return self.root / "memory"

    @property
    def usage_log(self) -> Path:
        return self.memory_dir / "feedback-usage.jsonl"

    @property
    def validated_log(self) -> Path:
        return self.memory_dir / "feedback-validated.jsonl"

    @property
    def backups_dir(self) -> Path:
        return self.root / "backups"

    @property
    def raw_dir(self) -> Path:
        return self.root / "raw"

    def ensure_dirs(self) -> None:
        for directory in (
            self.root,
            self.wiki_dir,
            self.entities_dir,
            self.capabilities_dir,
            self.data_dir,
            self.memory_dir,
            self.backups_dir,
            self.raw_dir,
        ):
            directory.mkdir(parents=True, exist_ok=True)
