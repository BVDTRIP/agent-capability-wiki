"""Structured query operator parsing, fuzzy token scoring, and multi-intent splitting."""

from __future__ import annotations

import re
from dataclasses import dataclass

_FIELD_OPERATOR_RE = re.compile(
    r'(?<!\S)(?P<key>domain|tier):(?:"(?P<quoted>[^"]+)"|(?P<unquoted>[^\s,;!?()]+))',
    re.IGNORECASE,
)
_NEGATION_OPERATOR_RE = re.compile(
    r'(?<!\S)-(?:"(?P<quoted>[^"]+)"|(?P<unquoted>(?!-)[@$]?[^\W_][^\s,;!?()]*))',
)
_MULTI_INTENT_RE = re.compile(
    r"(?:\s*;\s*|\s+\+\s+|\s+e\s+poi\s+|\s+and\s+then\s+)",
    re.IGNORECASE,
)
_WHITESPACE_RE = re.compile(r"\s+")
_CONTENT_CHAR_RE = re.compile(r"[^\W_]")
_TRAILING_PUNCT = ".,;:!?)'\""
_MIN_PREFIX_LEN = 3
_MIN_FUZZY_SCORE = 0.65
_PREFIX_SCORE = 0.9


@dataclass(frozen=True)
class ParsedQuery:
    raw: str
    clean_query: str
    domains: tuple[str, ...]
    tiers: tuple[str, ...]
    excluded: tuple[str, ...]
    sub_queries: tuple[str, ...]


def _append_unique(items: list[str], value: str) -> None:
    if value and value not in items:
        items.append(value)


def _content_char_count(text: str) -> int:
    return len(_CONTENT_CHAR_RE.findall(text))


def _overlaps(span: tuple[int, int], used: list[tuple[int, int]]) -> bool:
    start, end = span
    return any(start < u_end and u_start < end for u_start, u_end in used)


def split_multi_intent(query: str) -> list[str]:
    """Split query on explicit multi-intent separators when each part has >=2 content chars."""
    raw = (query or "").strip()
    if not raw:
        return []
    parts = [part.strip() for part in _MULTI_INTENT_RE.split(raw)]
    non_empty = [part for part in parts if part]
    if len(non_empty) >= 2 and all(_content_char_count(part) >= 2 for part in non_empty):
        return non_empty
    return [raw]


def parse_query_operators(query: str) -> ParsedQuery:
    """Extract domain:, tier:, and negation operators without touching URLs, paths, or canonical IDs."""
    raw = query or ""
    domains: list[str] = []
    tiers: list[str] = []
    excluded: list[str] = []
    removed_spans: list[tuple[int, int]] = []

    for match in _FIELD_OPERATOR_RE.finditer(raw):
        key = match.group("key").casefold()
        if match.group("quoted") is not None:
            value = match.group("quoted").strip()
        else:
            value = match.group("unquoted").rstrip(_TRAILING_PUNCT).strip()
        if not value:
            continue
        if key == "domain":
            _append_unique(domains, value)
        elif key == "tier":
            _append_unique(tiers, value)
        removed_spans.append(match.span())

    for match in _NEGATION_OPERATOR_RE.finditer(raw):
        span = match.span()
        if _overlaps(span, removed_spans):
            continue
        if match.group("quoted") is not None:
            value = match.group("quoted").strip()
        else:
            value = match.group("unquoted").rstrip(_TRAILING_PUNCT).strip()
        if not value:
            continue
        _append_unique(excluded, value)
        removed_spans.append(span)

    if removed_spans:
        removed_spans.sort()
        pieces: list[str] = []
        cursor = 0
        for start, end in removed_spans:
            if start > cursor:
                pieces.append(raw[cursor:start])
            cursor = max(cursor, end)
        if cursor < len(raw):
            pieces.append(raw[cursor:])
        clean_query = _WHITESPACE_RE.sub(" ", " ".join(pieces)).strip()
    else:
        clean_query = _WHITESPACE_RE.sub(" ", raw).strip()

    return ParsedQuery(
        raw=raw,
        clean_query=clean_query,
        domains=tuple(domains),
        tiers=tuple(tiers),
        excluded=tuple(excluded),
        sub_queries=tuple(split_multi_intent(clean_query)),
    )


def _levenshtein_distance(a: str, b: str) -> int:
    if len(a) < len(b):
        a, b = b, a
    prev = list(range(len(b) + 1))
    for i, char_a in enumerate(a, start=1):
        curr = [i]
        for j, char_b in enumerate(b, start=1):
            cost = 0 if char_a == char_b else 1
            curr.append(min(curr[j - 1] + 1, prev[j] + 1, prev[j - 1] + cost))
        prev = curr
    return prev[-1]


def fuzzy_token_score(query_token: str, candidate_token: str) -> float:
    """Return case-insensitive similarity in [0.0, 1.0] (1.0 exact, 0.9 prefix, >=0.65 Levenshtein)."""
    q = (query_token or "").strip().casefold()
    c = (candidate_token or "").strip().casefold()
    if not q or not c:
        return 0.0
    if q == c:
        return 1.0
    if len(q) >= _MIN_PREFIX_LEN and c.startswith(q):
        return _PREFIX_SCORE
    max_len = max(len(q), len(c))
    if 1.0 - abs(len(q) - len(c)) / max_len < _MIN_FUZZY_SCORE:
        return 0.0
    distance = _levenshtein_distance(q, c)
    score = 1.0 - distance / max_len
    return score if score >= _MIN_FUZZY_SCORE else 0.0
