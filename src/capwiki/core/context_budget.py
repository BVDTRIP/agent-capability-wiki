"""Context budget, path redaction, and recency decay helpers for discovery payloads."""
from __future__ import annotations

import math
import re
from typing import Any

try:
    from capwiki.mcp.activity_presenter import _truncate_preserving_trigger
except ImportError:  # pragma: no cover - fallback when imported standalone
    def _truncate_preserving_trigger(text: str, limit: int = 120) -> str:
        clean = " ".join((text or "").split())
        if len(clean) <= limit:
            return clean
        return clean[: max(0, limit - 1)].rstrip() + "…"

_LOCAL_PATH_RE = re.compile(
    r"(?:"
    r"(?<![A-Za-z0-9_])[A-Za-z]:[\\/][^\s,;)\]}'\"`]+"
    r"|"
    r"(?<![A-Za-z0-9_:/\\])/(?:Users|home)/[^\s,;)\]}'\"`]+"
    r")"
)
_MULTI_SPACE_RE = re.compile(r"[ \t]{2,}")
_EMPTY_PARENS_RE = re.compile(r"\(\s*\)")
_SPACE_BEFORE_PUNCT_RE = re.compile(r"\s+([.,;:])")


def _tokens_for_chars(char_count: int) -> int:
    return round(max(0, char_count) / 4)


def estimate_tokens(text: str) -> int:
    """Roughly estimate token count using the 4-chars-per-token heuristic."""
    if not text:
        return 0
    return _tokens_for_chars(len(text))


def decay_weight(age_days: float, half_life_days: float = 30.0) -> float:
    """Compute exponential half-life decay weight for an age in days."""
    hl = float(half_life_days)
    if not math.isfinite(hl) or hl <= 0:
        raise ValueError(f"half_life_days must be a positive finite number, got {half_life_days!r}")
    age = max(0.0, float(age_days))
    return 0.5 ** (age / hl)


def redact_paths(text: str) -> str:
    """Strip raw local filesystem paths while preserving prose and skill:: IDs."""
    if not text:
        return ""
    cleaned = _LOCAL_PATH_RE.sub("", text)
    cleaned = _EMPTY_PARENS_RE.sub("", cleaned)
    cleaned = _MULTI_SPACE_RE.sub(" ", cleaned)
    cleaned = _SPACE_BEFORE_PUNCT_RE.sub(r"\1", cleaned)
    return cleaned.strip()


def _is_pinned(item: dict[str, Any]) -> bool:
    return "status" in item or item.get("state") == "selected"


def _item_chars(item: dict[str, Any]) -> int:
    name = str(item.get("name") or "")
    reason = str(item.get("reason") or "")
    desc = str(item.get("description") or "")
    if reason and desc and desc not in reason:
        return len(name) + len(reason) + len(desc)
    return len(name) + len(reason or desc)


def apply_discovery_budget(
    items: list[dict[str, Any]],
    *,
    max_chars: int = 4000,
    per_item_reason_limit: int = 120,
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """Apply path redaction, attribution tags, trigger-preserving truncation, and tail pruning.

    Explicit requested / pinned items (``"status" in item`` or ``item.get("state") == "selected"``)
    are never dropped. Input dicts are never mutated.
    """
    uncapped_chars = sum(_item_chars(it) for it in items)

    working: list[dict[str, Any]] = []
    for raw in items:
        copy = dict(raw)
        if "reason" in copy and isinstance(copy["reason"], str):
            copy["reason"] = redact_paths(copy["reason"])
        copy.setdefault(
            "attribution",
            "verified_inventory" if copy.get("canonicalId") else "skill_frontmatter",
        )
        working.append(copy)

    pinned_count = sum(1 for it in working if _is_pinned(it))
    total = sum(_item_chars(it) for it in working)

    if total > max_chars:
        for it in working:
            if not _is_pinned(it) and isinstance(it.get("reason"), str) and len(it["reason"]) > per_item_reason_limit:
                it["reason"] = _truncate_preserving_trigger(it["reason"], per_item_reason_limit)
        total = sum(_item_chars(it) for it in working)

    if total > max_chars:
        for it in working:
            if _is_pinned(it) and isinstance(it.get("reason"), str) and len(it["reason"]) > per_item_reason_limit:
                it["reason"] = _truncate_preserving_trigger(it["reason"], per_item_reason_limit)
        total = sum(_item_chars(it) for it in working)

    omitted_count = 0
    kept = list(working)
    if total > max_chars:
        for idx in range(len(kept) - 1, -1, -1):
            if total <= max_chars:
                break
            if not _is_pinned(kept[idx]):
                total -= _item_chars(kept[idx])
                kept.pop(idx)
                omitted_count += 1

    rendered_chars = sum(_item_chars(it) for it in kept)
    budget_telemetry = {
        "rendered_chars": rendered_chars,
        "uncapped_chars": uncapped_chars,
        "rendered_tokens": _tokens_for_chars(rendered_chars),
        "uncapped_tokens": _tokens_for_chars(uncapped_chars),
        "omitted_count": omitted_count,
        "pinned_count": pinned_count,
        "max_chars": max_chars,
    }
    return kept, budget_telemetry
