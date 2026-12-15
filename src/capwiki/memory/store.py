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
    "loaded": 0.01,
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
    ) -> dict:
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        entry = {
            "canonical_id": canonical_id,
            "event": event,
            "query": query,
            "content_sha256": content_sha256,
            "provenance": provenance,
            "timestamp": timestamp or datetime.now(timezone.utc).isoformat(),
        }
        if note:
            entry["note"] = note
        with self.log_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
        return entry

    def _read_entries(self) -> list[dict]:
        if not self.log_path.is_file():
            return []
        out: list[dict] = []
        for line in self.log_path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                try:
                    out.append(json.loads(line))
                except json.JSONDecodeError:
                    continue
        return out

    def effective_score(self, canonical_id: str, *, query: str, current_sha256: str) -> float:
        now = datetime.now(timezone.utc)
        q_terms = {t for t in query.casefold().split() if len(t) >= 3}
        total = 0.0
        for row in self._read_entries():
            if row.get("canonical_id") != canonical_id:
                continue
            if row.get("content_sha256") != current_sha256:
                continue
            base_w = _EVENT_WEIGHTS.get(row.get("event", ""), 0.0)
            if base_w == 0.0:
                continue
            row_terms = {t for t in (row.get("query") or "").casefold().split() if len(t) >= 3}
            if q_terms and row_terms and not (q_terms & row_terms):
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
        if self.log_path.is_file():
            shutil.copy2(self.log_path, dest)
        else:
            dest.write_text("", encoding="utf-8")
        return dest

    def clear_memory(self) -> None:
        if self.log_path.is_file():
            self.log_path.unlink()
