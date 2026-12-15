---
name: capwiki-memory
description: Use when inspecting CapWiki skill usage, contextual recall, outcomes, or advisory hot/cold promotion suggestions.
license: Apache-2.0
---

# capwiki-memory

Use `capwiki memory stats --suggest-promotions` to inspect the existing ledger and advisory report. Recommendations, selection, reading, and actual usage are different events. Use `record_skill_feedback(skill, outcome, tier, query, content_sha256)` with the verified identifier and observed digest from the read result; record only supported outcomes (used, useful, ignored) backed by observed use or explicit user feedback. Respect telemetry controls and skipped writes. A memory match is not proof of availability. Do not modify the ledger manually or automatically promote, demote, delete or move skills. Reports are advisory.
