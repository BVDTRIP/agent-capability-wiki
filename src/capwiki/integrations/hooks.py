"""Opt-in discovery activation; no skill reads or retrieval in the hook."""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import re
import sqlite3
import time
from typing import Literal

TRIGGER_RE = re.compile(r"(?i)(?:^|\s)[/$](?:capwiki|graphify-router)(?=\s|$)")
SUPPORTED_ASSIST = frozenset({"codex", "antigravity"})
Mode = Literal["manual", "assist"]

# Only suppress unambiguous instructions; uncertain cases remain advisory.
_NO_SKILLS = re.compile(
    r"(?i)\b(?:without (?:any )?skills?|no skills?|do not (?:use|load|search for) (?:any )?skills?"
    r"|don't (?:use|load) (?:any )?skills?|senza (?:alcuna |usare |caricare )?skill"
    r"|non (?:usare|utilizzare|caricare|cercare) (?:nessuna |le )?skill)\b"
)
_SMALL_TALK = re.compile(
    r"(?i)^(?:hi|hello|hey|ciao|salve|buongiorno|buonasera|thanks|thank you|grazie"
    r"|ok|okay|va bene|sì|si|yes|no|continua|continue|procedi|vai|go ahead|perfetto|fatto)"
    r"[\s.!?,]*$"
)
_PLAN = re.compile(r"(?i)\b(?:plan(?:ning)?|roadmap|pian(?:o|ifica(?:re|zione)?)|multi.phase)\b")
_EXPLICIT_REQUEST = re.compile(
    r"(?i)\b(?:use|load|find|search for|usa|utilizza|carica|trova|cerca)\s+"
    r"(?:the |la |una |a )?(?:skill|skills|plugin|plugins|workflow)\b"
)


@dataclass(frozen=True)
class DiscoveryDecision:
    activate: bool
    reason: str
    scope: Literal["task", "plan"] = "task"
    explicit_trigger: bool = False


def _live_text(prompt: str) -> str:
    """Ignore quoted examples, fenced blocks, and inline code, not user instructions."""
    prompt = re.sub(r"(?ms)^[ \t]*(?:\x60{3,}|~{3,}).*?(?:^[ \t]*(?:\x60{3,}|~{3,})[^\n]*$|\Z)", "", prompt)
    prompt = re.sub(r"(?m)^[ \t]*>.*$", "", prompt)
    prompt = re.sub(r"\x60[^\x60\n]*\x60", "", prompt)
    prompt = re.sub(r'"[^"\n]*"|“[^”\n]*”', "", prompt)
    return prompt.strip()


def decide_discovery(prompt: str, *, mode: Mode, runtime: str,
                     invocation_key: str | None = None) -> DiscoveryDecision:
    # invocation_key is reserved for the host adapter's duplicate suppression.
    # This classifier is deterministic and has no IO.
    if mode not in {"manual", "assist"} or runtime not in SUPPORTED_ASSIST:
        return DiscoveryDecision(False, "unsupported")
    if not isinstance(prompt, str) or not prompt.strip() or len(prompt) > 32768:
        return DiscoveryDecision(False, "empty_or_oversized")
    live = _live_text(prompt)
    if not live:
        return DiscoveryDecision(False, "quoted_or_empty")
    if _NO_SKILLS.search(live):
        return DiscoveryDecision(False, "user_opt_out")
    scope = "plan" if _PLAN.search(live) else "task"
    if re.search(r"(?i)\b(?:subtask|sub.task|sottotask|sotto.task)\b", live):
        scope = "task"
    if TRIGGER_RE.search(live):
        return DiscoveryDecision(True, "explicit_trigger", scope, True)
    if mode == "manual":
        return DiscoveryDecision(False, "manual")
    if _SMALL_TALK.fullmatch(live):
        return DiscoveryDecision(False, "conversation")
    if _EXPLICIT_REQUEST.search(live):
        return DiscoveryDecision(True, "explicit_skill_request", scope)
    from capwiki.core.context_reranker import classify_task_context

    task = classify_task_context(live)
    if task.has_technical_signal and (task.intent_actions or len(task.core_terms) >= 3):
        return DiscoveryDecision(True, "technical_task", scope)
    return DiscoveryDecision(False, "insufficient_signal")


def build_protocol(runtime: str, cwd: str = "", workspace_paths: list[str] | None = None,
                   *, scope: str = "task") -> str:
    # Accept legacy arguments but do not inject untrusted paths or raw prompt text.
    return (
        f"CapWiki discovery ({runtime.upper()}): before relevant work, call search_skills once with concise English "
        "technical keywords (not the whole prompt), scope=" + scope + ", client=" + runtime + ". "
        "Include known stack in context, explicit skill names in requested and user exclusions in excluded. "
        "If relevant, use returned canonical IDs with read_skill and read_skill_resource on demand. "
        "No match is valid; never invent or force a skill. Respect host policy and user instructions. "
        "Record feedback only after actual use; reading is not usage. For delegated subtasks, "
        "use their own task scope. If MCP is unavailable, use capwiki search --json with the same "
        "keywords, client, scope, context, --requested and --excluded. Do not retry repeatedly."
    )


def _claim_invocation(instance: Path, key: str) -> bool:
    """At most one injection per documented Codex session/turn pair, within 24h."""
    from capwiki.adapters.runtimes import _assert_unredirected

    path = instance / "data" / "discovery-hook.sqlite"
    _assert_unredirected(path, instance)
    if not path.parent.is_dir():
        return True
    digest = hashlib.sha256(key.encode("utf-8")).hexdigest()
    from contextlib import closing
    with closing(sqlite3.connect(path, timeout=0.25)) as connection, connection:
        connection.execute("CREATE TABLE IF NOT EXISTS seen (id TEXT PRIMARY KEY, created REAL NOT NULL)")
        now = time.time()
        connection.execute("DELETE FROM seen WHERE created < ?", (now - 86400,))
        return connection.execute("INSERT OR IGNORE INTO seen VALUES (?, ?)", (digest, now)).rowcount == 1


def hook_output(runtime: str, payload: object, *, mode: Mode = "manual",
                instance: Path | None = None) -> dict | None:
    try:
        if not isinstance(payload, dict) or runtime not in SUPPORTED_ASSIST:
            return None
        if runtime == "antigravity":
            invocation = payload.get("invocationNum")
            if isinstance(invocation, int) and invocation > 1:
                return None
            prompt = payload.get("lastUserInput")
        else:
            prompt = payload.get("prompt") or payload.get("user_prompt")
        decision = decide_discovery(prompt, mode=mode, runtime=runtime)
        if not decision.activate:
            return None
        if runtime == "codex" and instance is not None:
            session, turn = payload.get("session_id"), payload.get("turn_id")
            if all(isinstance(value, str) and 0 < len(value) <= 256 for value in (session, turn)):
                if not _claim_invocation(instance, json.dumps([runtime, session, turn])):
                    return None
        msg = build_protocol(runtime, scope=decision.scope)
        if runtime == "antigravity":
            return {"injectSteps": [{"systemMessage": {"systemMessage": msg}}]}
        return {"hookSpecificOutput": {"hookEventName": "UserPromptSubmit", "additionalContext": msg}}
    except Exception:
        # Never block the user's task on discovery or state IO failures.
        return None


def render_hook_script(runtime: str, *, mode: Mode = "manual", instance: Path | None = None) -> str:
    return f'''#!/usr/bin/env python3
# capwiki-managed hook for {runtime}
from __future__ import annotations

import json
import sys
from pathlib import Path


def main() -> int:
    try:
        from capwiki.integrations.hooks import hook_output
        raw = sys.stdin.read(262145)
        if len(raw) > 262144:
            return 0
        payload = json.loads(raw)
        output = hook_output({runtime!r}, payload, mode={mode!r},
                             instance={("Path(" + repr(str(instance)) + ")") if instance is not None else "None"})
        if output is not None:
            sys.stdout.write(json.dumps(output))
    except Exception:
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
'''
