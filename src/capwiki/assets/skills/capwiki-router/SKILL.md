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
   - For multi-domain tasks, use one call: `search_skills(queries=[{"context":"domain","query":"technical keywords"}], scope="task")`. Preserve global requested/excluded lists.
   - Review metadata first, discard irrelevant candidates without reading their bodies, and apply the chosen instructions during execution.
   - Call `read_skill(identifier)` to load the selected `SKILL.md`, and `read_skill_resource(identifier, relative_path)` for `references/` or `scripts/`.
   - Call `record_skill_feedback(skill, outcome="used", query="<task keywords>", content_sha256="<hash returned by read_skill>")` only after observing actual usage outcome. Loading is not usage.
2. **CLI fallback:**
   ```bash
   capwiki search "<concise English keywords>" --scope task --json
   ```
