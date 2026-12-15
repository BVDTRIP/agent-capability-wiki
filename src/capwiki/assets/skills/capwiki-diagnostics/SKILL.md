---
name: capwiki-diagnostics
description: Use when CapWiki returns irrelevant recommendations, missing skills, MCP or hook problems, or stale inventories.
license: Apache-2.0
---

# capwiki-diagnostics

Reproduce the query with the right client, context, requested and excluded values. Inspect `capwiki doctor`, `capwiki paths`, and the structured search output. Distinguish catalog presence, verified file availability, MCP connection, and actual hook execution. A successful CLI call does not prove a host integration ran. Use `capwiki graph query` only with a verified generated graph; do not treat graph or catalog results as loaded instructions. Report observed versus expected behavior, evidence, uncertainty, and the smallest reversible repair. Do not change settings, rebuild indices, or enable remote services without a reason and appropriate authorization.
