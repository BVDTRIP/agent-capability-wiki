from __future__ import annotations

import json
import math
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

MemoryEventType = Literal[
    "discovered",
    "selected",
    "loaded",
    "used",
    "outcome_positive",
    "outcome_negative",
    "corrected",
]

_EVENT_WEIGHTS: dict[str, float] = {
    "discovered": 0.0,
    "selected": 0.0,
    "loaded": 0.0,  # Reading instructions is not evidence of use.
    "used": 0.04,
    "outcome_positive": 0.08,
    "outcome_negative": -0.10,
    "corrected": -0.25,
}


class SkillMemoryStore:
    """Append-only lifecycle memory with SHA-256 invalidation, time decay, and anti-distortion caps."""

    def __init__(self, log_path: Path, *, half_life_days: float = 30.0, max_boost: float = 0.25) -> None:
        self.log_path = Path(log_path)
        self.half_life_days = half_life_days
        self.max_boost = max_boost
        self.vault = None
        self.legacy_log = None

    @classmethod
    def for_instance(cls, paths):
        from capwiki.core.feedback import STAGE_FILES

        store = cls(paths.root / STAGE_FILES["USAGE"])
        store.vault = paths.root
        store.legacy_log = paths.usage_log
        return store

    def record(
        self,
        canonical_id: str,
        *,
        event: MemoryEventType,
        query: str,
        content_sha256: str,
        provenance: str = "observed",
        timestamp: str | None = None,
        note: str | None = None,
        tier: str = "unknown",
        outcome: str | None = None,
        bytes_read: int | None = None,
    ) -> dict:
        if event not in _EVENT_WEIGHTS:
            raise ValueError(f"Unsupported lifecycle event: {event!r}")
        entry = {
            "canonical_id": canonical_id,
            "event": event,
            "query": query,
            "content_sha256": content_sha256,
            "provenance": provenance,
            "timestamp": timestamp or datetime.now(timezone.utc).isoformat(),
        }
        if bytes_read is not None and isinstance(bytes_read, int) and not isinstance(bytes_read, bool) and bytes_read >= 0:
            entry["bytes_read"] = int(bytes_read)
        if note:
            entry["note"] = note
        if self.vault is not None:
            from capwiki.core.feedback import record_lifecycle_event
            record_lifecycle_event(self.vault, entry, tier=tier, outcome=outcome)
            return entry
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        with self.log_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
        return entry

    def _read_entries(self) -> list[dict]:
        out: list[dict] = []
        for path in (self.legacy_log, self.log_path):
            if path is None or not path.is_file():
                continue
            for line in path.read_text(encoding="utf-8").splitlines():
                if not line.strip():
                    continue
                try:
                    row = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if not isinstance(row, dict):
                    continue
                if path == self.log_path and self.vault is not None:
                    if "lifecycle_event" not in row:
                        continue
                    row = {**row, "event": row["lifecycle_event"]}
                out.append(row)
        return out

    def effective_score(self, canonical_id: str, *, query: str, current_sha256: str, context: str = "") -> float:
        now = datetime.now(timezone.utc)
        from capwiki.core.feedback import memory_match
        total = 0.0
        for row in self._read_entries():
            if row.get("canonical_id") != canonical_id:
                continue
            if row.get("content_sha256") != current_sha256:
                continue
            base_w = _EVENT_WEIGHTS.get(row.get("event", ""), 0.0)
            if base_w == 0.0:
                continue
            if not memory_match(query, row.get("query") or "", canonical_id, context=context, min_task_overlap=1):
                continue
            try:
                ts = datetime.fromisoformat(row["timestamp"])
                if ts.tzinfo is None:
                    ts = ts.replace(tzinfo=timezone.utc)
                age_days = max(0.0, (now - ts).total_seconds() / 86400.0)
            except (KeyError, ValueError):
                age_days = 0.0
            decay = math.pow(0.5, age_days / self.half_life_days)
            total += base_w * decay
        return max(-self.max_boost, min(self.max_boost, round(total, 6)))

    def export_memory(self, dest: Path) -> Path:
        dest = Path(dest)
        dest.parent.mkdir(parents=True, exist_ok=True)
        if self.vault is not None:
            if dest.resolve() in {path.resolve() for path in (self.log_path, self.legacy_log)}:
                raise ValueError("Export destination overlaps a memory ledger")
            # Preserve both original usage records and older lifecycle records, not only the ranking view.
            with dest.open("wb") as target:
                for path in (self.legacy_log, self.log_path):
                    if path is not None and path.is_file():
                        data = path.read_bytes()
                        target.write(data)
                        if data and not data.endswith(b"\n"):
                            target.write(b"\n")
        elif self.log_path.is_file():
            shutil.copy2(self.log_path, dest)
        else:
            dest.write_text("", encoding="utf-8")
        return dest

    def clear_memory(self) -> None:
        for path in (self.legacy_log, self.log_path):
            if path is not None and path.is_file():
                path.unlink()
