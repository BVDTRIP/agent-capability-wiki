---
name: capwiki-router
description: Use when discovering, selecting, or reading installed agent skills, workflows, or capability wiki entries via CapWiki MCP or CLI.
license: Apache-2.0
---

# CapWiki Capability Router

Use CapWiki to discover relevant skills, check availability, and load instructions on demand. Respect explicit skill requests and exclusions, and do not force a recommendation on a no-match task.

## Execution

1. **MCP (preferred):**
   - Call `search_skills(query="<concise English keywords>", scope="task", context="<optional stack hint>", requested=[...], excluded=[...])` for targeted work (`scope="plan"` for multi-step workflows).
   - Keep app and connector mentions separate from skill identifiers. Check availability in the host tool inventory without invoking an app. Enforce app exclusions in the host. Pass only skill identifiers in `requested` and `excluded`. Use a qualified identifier for ambiguous names.
   - Follow the active tool schema. Preserve technical names and negation when rewriting a query. Distinguish tool errors, missing skills and conflicts. Never load a conflicting or excluded skill.
   - For multi-domain tasks, use one call: `search_skills(queries=[{"context":"domain","query":"technical keywords"}], scope="task")`. Preserve global requested/excluded lists.
   - Review metadata first, discard irrelevant candidates without reading their bodies, and apply the chosen instructions during execution.
   - Call `read_skill(identifier)` to load the selected `SKILL.md`, and `read_skill_resource(identifier, relative_path)` for `references/` or `scripts/`.
   - Reuse the exact skill revision if the host has already supplied it. Do not duplicate its instructions or treat a host reminder as evidence of use.
   - Identify one observable requirement of each selected skill. Check the output or action sequence against that requirement before delivery. Report any unmet requirement. When delegating, have each worker use task scope for its assignment and provide its own evidence before the parent revises it.
   - Call `record_skill_feedback(skill, outcome="used", query="<task keywords>", content_sha256="<hash returned by read_skill>")` only after observing actual usage outcome. Loading is not usage.
2. **CLI fallback:**
   ```bash
   capwiki search "<concise English keywords>" --scope task --json
   ```
