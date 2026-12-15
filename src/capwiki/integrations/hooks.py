from __future__ import annotations

import re

TRIGGER_RE = re.compile(r"(?i)(?:^|\s)[/$](?:capwiki|graphify-router)(?:\s|$)")


def build_protocol(
    runtime: str,
    cwd: str = "",
    workspace_paths: list[str] | None = None,
) -> str:
    rt = "antigravity" if runtime == "antigravity" else "codex"
    rt_label = "ANTIGRAVITY" if rt == "antigravity" else "CODEX"
    delegate_tool = "invoke_subagent" if rt == "antigravity" else "spawn_agent"

    protocol = f"""<EXTREMELY_IMPORTANT>
CAPABILITY-WIKI & GRAPHIFY-ROUTER PROTOCOL ACTIVATED ({rt_label}).

Primary engine: **Agent Capability Wiki** (`capability-wiki` MCP / `--backend capability-wiki`, 100% local, 0 credits).
Legacy Graphify (`--backend legacy`) is ONLY for explicit diagnostic rollback.

## 1. Query Construction Rules (English Keywords First)
- **Translate to concise English technical keywords** before querying (e.g. `"accessibility a11y aria keyboard contrast"`, `"parallel subagents"`, `"recurring scheduled cron automation"`). The FTS5/BM25 index maximizes recall on English technical terms; the user may still write in Italian.
- **Exact Lookup**: When the user names a skill/plugin explicitly, pass it in `requested` (or `--explicit`).
- **Scope**: Use `scope="plan"` when planning multi-phase work (top-5 + Workflow steps); use `scope="task"` (default) for targeted tasks and subagents (top-3 compact, no macro-workflow).
- Respect user exclusions (`without X` / `senza X`) across all follow-up queries and subagent delegations.

## 2. Execution (MCP First, CLI Fallback)
1. **MCP (preferred):**
   - `search_skills(query="<concise English keywords>", scope="task"|"plan")`
   - `read_skill(identifier)` to load the chosen `SKILL.md` on demand (and `read_skill_resource(identifier, relative_path)` for `scripts/` or `references/`).
2. **CLI (when MCP is unavailable):**
   `capwiki search "<CONCISE_ENGLISH_QUERY>" --scope task --json`
   When the shared Graphify CLI is installed, use its structured request options for explicit IDs and exclusions. Its `--backend legacy` mode is reserved for explicit diagnostics.
3. **Mandatory Adoption**: Read the selected `SKILL.md` before implementing and apply its instructions.

## 3. Role-Aware Subagent Propagation (`{delegate_tool}`)
- In Antigravity, enable `EnableMCPTools=True` for custom subagents. Antigravity `self` subagents inherit MCP tools. Delegate only when authorized by the active instructions.
- Instruct the subagent in its prompt to call `search_skills(query="<concise English keywords>", scope="task")` on its own sub-task before acting, without re-running the parent macro-workflow."""

    parts = [protocol]
    if cwd or workspace_paths:
        ctx = ["## Active Runtime Context (ground queries in real workspace facts)"]
        if cwd:
            ctx.append(f"- `cwd`: `{cwd}`")
        if workspace_paths:
            ctx.append(f"- `workspacePaths`: `{', '.join(str(p) for p in workspace_paths)}`")
        parts.append("\n".join(ctx))

    parts.append("</EXTREMELY_IMPORTANT>")
    return "\n\n".join(parts)


def render_hook_script(runtime: str) -> str:
    return f'''#!/usr/bin/env python3
# capwiki-managed hook for {runtime}
"""Fail-open capability discovery hook for CapWiki."""
from __future__ import annotations

import json
import sys

from capwiki.integrations.hooks import TRIGGER_RE, build_protocol


def main() -> int:
    try:
        payload = json.load(sys.stdin)
    except Exception:
        return 0
    if not isinstance(payload, dict):
        return 0
    if {runtime!r} == "antigravity":
        invocation = payload.get("invocationNum")
        if isinstance(invocation, int) and invocation > 1:
            return 0
        prompt = payload.get("lastUserInput")
    else:
        prompt = payload.get("prompt") or payload.get("user_prompt")
    if not isinstance(prompt, str) or not TRIGGER_RE.search(prompt):
        return 0
    msg = build_protocol(
        {runtime!r},
        cwd=str(payload.get("cwd") or ""),
        workspace_paths=payload.get("workspacePaths") or [],
    )
    if {runtime!r} == "antigravity":
        out = {{"injectSteps": [{{"systemMessage": {{"systemMessage": msg}}}}]}}
    else:
        out = {{"hookSpecificOutput": {{
            "hookEventName": "UserPromptSubmit",
            "additionalContext": msg,
        }}}}
    sys.stdout.write(json.dumps(out))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
'''
