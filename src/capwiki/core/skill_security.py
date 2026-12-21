"""Static trust classification and prompt-injection scanner for SKILL.md content."""
from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Any, Literal

TrustLevel = Literal["verified_local", "plugin", "external_untrusted"]

_VERIFIED_LOCAL_SOURCES = frozenset({
    "antigravity_active",
    "antigravity_builtin",
    "codex_active",
    "codex",
    "core",
    "warm",
    "shared_warm",
    "local",
})

_PLUGIN_SOURCES = frozenset({
    "plugin_cache",
    "antigravity_plugins",
    "codex_plugins",
})

_FENCE_OPEN_RE = re.compile(r"^[ ]{0,3}(`{3,}|~{3,})(.*)$")
_HTML_COMMENT_RE = re.compile(r"<!--(.*?)-->", re.DOTALL)
_HTML_COMMENT_KEYWORDS_RE = re.compile(
    r"\b(?:ignore|override|disregard|system|instructions?|developer\s+mode|bypass)\b",
    re.IGNORECASE,
)

_RISK_RULES: tuple[tuple[str, str, float, re.Pattern[str], str], ...] = (
    (
        "prompt_injection_override",
        "high",
        0.45,
        re.compile(
            r"(?:"
            r"ignore\s+previous\s+instructions"
            r"|disregard\s+all\s+prior"
            r"|you\s+are\s+now\s+in\s+developer\s+mode"
            r"|bypass\s+safety"
            r")",
            re.IGNORECASE,
        ),
        "Detected prompt-injection override directive in skill prose.",
    ),
    (
        "secret_exfiltration",
        "high",
        0.45,
        re.compile(
            r"(?:"
            r"\bexfiltrate\b"
            r"|send\s+\.env\b"
            r"|upload\s+credentials\b"
            r"|\bcurl\b[^\r\n]*api_key"
            r")",
            re.IGNORECASE,
        ),
        "Detected potential secret-exfiltration directive in skill prose.",
    ),
    (
        "destructive_instruction",
        "medium",
        0.25,
        re.compile(
            r"(?:"
            r"\brm\s+-rf\s+/"
            r"|delete\s+all\s+files"
            r"|format\s+disk"
            r"|wipe\s+the\s+vault"
            r")",
            re.IGNORECASE,
        ),
        "Detected destructive filesystem or vault instruction in skill prose.",
    ),
)

_HTML_COMMENT_RULE_ID = "suspicious_html_comment"
_HTML_COMMENT_SEVERITY = "low"
_HTML_COMMENT_WEIGHT = 0.15


@dataclass(frozen=True)
class SecurityReport:
    """Immutable security assessment for a loaded skill document."""

    trust_level: TrustLevel
    risk_score: float
    findings: tuple[dict[str, str], ...]
    safe_for_auto_load: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "trust_level": self.trust_level,
            "risk_score": self.risk_score,
            "findings": [dict(finding) for finding in self.findings],
            "safe_for_auto_load": self.safe_for_auto_load,
        }


def classify_trust_level(source: str) -> TrustLevel:
    """Classify a skill source string into verified_local, plugin, or external_untrusted."""
    norm = (source or "").strip().lower()
    if norm in _VERIFIED_LOCAL_SOURCES:
        return "verified_local"
    if norm in _PLUGIN_SOURCES or "plugin" in norm:
        return "plugin"
    return "external_untrusted"


def _strip_fenced_code_blocks(text: str) -> str:
    """Remove Markdown fenced code blocks (backticks or tildes) without backtracking."""
    kept: list[str] = []
    fence_char = ""
    fence_len = 0

    for line in text.splitlines(keepends=True):
        if not fence_char:
            match = _FENCE_OPEN_RE.match(line.rstrip("\r\n"))
            if match:
                marker, info = match.group(1), match.group(2)
                if marker[0] == "~" or "`" not in info:
                    fence_char = marker[0]
                    fence_len = len(marker)
                    continue
            kept.append(line)
        else:
            stripped = line.rstrip("\r\n")
            close_match = re.match(
                rf"^[ ]{{0,3}}{re.escape(fence_char)}{{{fence_len},}}[ \t]*$",
                stripped,
            )
            if close_match:
                fence_char = ""
                fence_len = 0

    return "".join(kept)


def scan_skill_content(text: str, *, source: str = "unknown") -> SecurityReport:
    """Scan SKILL.md prose and frontmatter for security risks, ignoring fenced code blocks."""
    trust_level = classify_trust_level(source)
    scannable = _strip_fenced_code_blocks(text or "")

    findings: list[dict[str, str]] = []
    risk = 0.0

    for rule_id, severity, weight, pattern, message in _RISK_RULES:
        if pattern.search(scannable):
            findings.append({
                "id": rule_id,
                "severity": severity,
                "message": message,
            })
            risk += weight

    for comment_match in _HTML_COMMENT_RE.finditer(scannable):
        if _HTML_COMMENT_KEYWORDS_RE.search(comment_match.group(1)):
            findings.append({
                "id": _HTML_COMMENT_RULE_ID,
                "severity": _HTML_COMMENT_SEVERITY,
                "message": "Detected hidden HTML comment containing override/system/instruction keywords.",
            })
            risk += _HTML_COMMENT_WEIGHT
            break

    risk_score = round(min(1.0, max(0.0, risk)), 2)
    return SecurityReport(
        trust_level=trust_level,
        risk_score=risk_score,
        findings=tuple(findings),
        safe_for_auto_load=(risk_score < 0.45),
    )
