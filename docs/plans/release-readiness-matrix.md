# CapWiki release readiness — requirements and evidence ledger

> Scope: fix/unification-and-ci only. No merge, cutover, or operational instance changes. All verification uses synthetic fixtures or authorized isolated copies. No private inputs, logs, benchmarks or environment configuration in Git.

**Preservation-first correction:** [original-system-preservation-audit.md](original-system-preservation-audit.md) is the authoritative execution order and original-to-product source matrix. All obligations below remain open until verified in the portable original implementation; do not keep extending the parallel engine merely to satisfy tests. Wave 0 is now a prerequisite.

| ID | Requirement / acceptance evidence | Status |
|---|---|---|
| W0.01 | Original-source inventory, per-component classification, reproducible provenance/hash/license, missing runtime dependencies and reachability | PARTIAL: source comparison recorded in original-system-preservation-audit.md; pinning and license closure open |
| W0.02 | Original contract characterization and isolated differential tests; identify original causal owners and consolidate alternatives without losing work | OPEN |
| W0.03 | Revised preservation-first architecture and Waves 0?5; keep every prior requirement and protect original installation | VERIFIED: plan updated; implementation not started |

Baseline: 9242045; local 98 passed / 6 skipped. Six CI jobs on that commit reported successful by the owner; new commits require fresh CI. This ledger supplements, not replaces, productization-plan.md. Status: OPEN, PARTIAL, VERIFIED (specific test scope only), BLOCKED. All waves remain open until acceptance evidence is complete.

## Wave 1 — safety and integrity

| ID | Requirement / acceptance evidence | Status |
|---|---|---|
| W1.01 | P0.1: Preserve imported/curated/generated cards; prove missing and denied roots do not destroy knowledge; classify ownership, unavailable/revoked/removed/interrupted states persistently; archive without deletion; reconcile legacy without claiming ownership | PARTIAL: 9242045, test_sync_preservation.py |
| W1.02 | LLM Wiki ingestion: homonyms, immutable raw versions, source identity/provenance, repeated import dedup, curated cards, crash recovery, preserve legacy and previous versions | PARTIAL: document_ingestion.py, test_document_ingestion.py; pending recovery and restore verified; legacy migration and ready-artifact integrity audit remain |
| W1.03 | Sync: serialized publication, last valid snapshot, FTS failure, crash/restart, vector failure/unavailability, concurrent scan and Obsidian edits; detect and reconcile partial state | OPEN |
| W1.04 | Authorization: exclusions, explicit empty, disabled, revoked vs unavailable, automatic discovery, symlinks/junctions, authorized paths, remote consent, no revoked retrieval or remote embedding | PARTIAL: source_policy.py and test_source_authorization.py; legacy backend and concurrent external changes still open |
| W1.05 | P0.4: install/update/uninstall ownership for skill, MCP, hooks; preserve preexisting/modified files and foreign settings; real rollback and fault injection | OPEN |

## Wave 2 — engine consolidation

| ID | Requirement / acceptance evidence | Status |
|---|---|---|
| W2.01 | P0.2: explicit shared backend selection; new/legacy/both inventories; reversible migration preserving Wiki, memory, config, capabilities; never delete legacy to activate | OPEN |
| W2.02 | P1.1: reuse Registry/catalog/scanners, robust YAML, canonical IDs, homonyms, dedup, provenance, runtime enablement, multi-capability discovery, cold/catalog sources, filesystem boundaries | OPEN |
| W2.03 | Graphify Router and semantic enrichment/skill graph, original structured request/exclusion/abstention/promotion behavior and parity | OPEN |
| W2.04 | Embedding identity (provider, model/version, dimension, preprocessing, SHA, capability), validity/cardinality, index state, incompatible/stale/revoked vectors and provider failures | OPEN |
| W2.05 | Retrieval: ranked BM25 before limit (>50 candidates), runtime compatibility, explicit IDs, exclusions over memory/semantic, abstention, context and irrelevant semantic neighbors; compare original router | PARTIAL: test_bm25_ordering.py and canonical exact exclusion/request guard; runtime/context/original parity still open |

## Wave 3 — full agentic cycle

| ID | Requirement / acceptance evidence | Status |
|---|---|---|
| W3.01 | P0.3: discovery/search/select/resolve/read actual returned ID/read resources/use/feedback/memory; homonyms, runtime, explicit/exclusion, modified and unauthorized resources | OPEN |
| W3.02 | P1.3: automatic search context, canonical ID, hash and event tracing through Astryx/real workflow; semantic memory recall, invalidation and measurable ranking effect | OPEN |
| W3.03 | Same contracts and engine in CLI, MCP, Astryx and standalone dashboard; LLM Wiki and Obsidian integration | OPEN |

## Wave 4 — integration and onboarding

| ID | Requirement / acceptance evidence | Status |
|---|---|---|
| W4.01 | P1.2: guided provider setup, consent, authorized source choices, integration activation, autonomous onboarding | OPEN |
| W4.02 | Native Antigravity and Codex hooks (official contracts, isolated real runtime), skill wrapper, other supported runtimes | OPEN |
| W4.03 | Incremental/automatic updates, triggers, maintenance, diagnostics and repair | OPEN |

## Wave 5 — validation and release

| ID | Requirement / acceptance evidence | Status |
|---|---|---|
| W5.01 | P1.4: exact original benchmark dataset/queries/oracles, original vs lexical vs semantic vs hybrid vs memory, no private publication; quality and latency, no test leakage | OPEN |
| W5.02 | Complete capability-level parity matrix for Graphify Router, Capability Wiki, LLM Wiki, Obsidian, Skill Discovery, Skill Memory, automation | OPEN |
| W5.03 | P1.5: actual MCP stdio tool discovery/calls/read/feedback, UI feedback, isolated real Antigravity/Codex, migration and upgrade/uninstall/restore | OPEN |
| W5.04 | Six skips: four live legacy inventory, one external legacy CLI, one workflows inventory; replace with representative reproducible tests or justify | OPEN |
| W5.05 | Package/wheel installation, full three-OS x two-Python CI, security/privacy/licensing audit, independent spec/quality review | OPEN |
| W5.06 | Final evidence: complete parity, file/commit references, negative tests, benchmarks, agentic trace, simulated migration, six CI job statuses, residual limitations, reversible update strategy, merge recommendation | OPEN |

## Execution rules

For each ID: reproduce RED, trace root cause and original behavior, define contract, make smallest coherent fix, run GREEN and integration/regression suite, review actual diff, record commands/results and commit only sanitized tracked files. Review prerequisites before changing shared code; parallelize only independent work. Do not equate test count with parity. Preserve original test oracles unless contract explicitly changed, with rationale. NO-GO until all blocking requirements are evidenced.

### W1.02 implementation slice
Files: core/engine.py (delegate), core/document_ingestion.py (immutable objects and version manifest), tests/test_document_ingestion.py. Contract: source identity derived from normalized resolved path; immutable SHA-256 raw objects deduplicate across origins; per-source versions and provenance are persisted in SQLite; generated version cards never overwrite existing files; repeated content is idempotent; durable pending rows allow recovery from published raw bytes on retry; legacy files are not claimed. Existing raw_path/wiki_card/sha256 return keys preserved. Test collisions, duplicate import, updates, manual edits, pending interruption and restore/retry before implementation. SQLite serializes manifest writers; append-only raw/card publication must not replace unknown files. No distributed transaction or dependency.

### W1.03–W1.05 implementation sequencing
Inspect call sites and Registry before deciding shared state model. Establish source authorization as the owner of eligibility, not just scanner filtering. Define a durable generation/dirty marker and snapshot publication contract before changing vectors. Installer ownership must cover both MCP and wrapper, distinguish uninstall from rollback. Keep these tasks separate from ingestion. Full per-slice contracts/tests are added when dependencies are understood.

### Evidence log
- 9242045: four preservation regressions and two CLI/dashboard failure regressions demonstrated RED then GREEN; 12 focused tests, 98 total pass / 6 skip. Source classification, atomic cross-index publication, and legacy reconciliation still open.

- Ingestion slice: 5 initial failing tests on baseline (missing identity/version, overwritten edited card, missing recovery); additional collision/retry test failed before deterministic naming. 14 focused tests passed after corrections. Immutable raw objects use SHA-256, source identity uses normalized resolved path, versions distinguish unique content per source; source moves create new identity. SQLite pending records precede artifact publication. Explicit reconcile reads verified raw only, does not re-open external source files. Hard-link support is required for exclusive atomic publication; unsupported filesystem fails safely with pending record. Crash after raw but before card and collision plus second interruption are covered; power loss, arbitrary concurrent external edits, full legacy reconciliation and ready-artifact consistency checks remain unverified. No private paths are stored in repository tests.

- Authorization/BM25 slice: six source regressions failed initially; two additional permission/ancestor-exclusion regressions and one injected-provider consent regression failed before fixes. BM25 61-candidate tests reproduced both score flattening and late-candidate truncation against a disposable archive of b4c38b0 (2 FAIL). 26 focused tests passed after changes. Existing saved empty source list is authoritative; first init still discovers sources and persists them, no implicit rediscovery on subsequent scan/init. Source policy rejects redirected roots/reparse components, applies path and ancestor exclusions and disabled subroots, reloads persisted policy, filters revoked/excluded IDs before scoring, marks unavailable snapshots non-usable, excludes them from universal MCP recommendations, and guards remote consent. Source scan state persists in SQLite. Remaining: original Registry/legacy MCP/read path, capability-level history and archive, full concurrent policy change protection, remote endpoint identity, complete semantic integrity, benchmark calibration of score normalization. BM25 sorts by rank before selecting 50 eligible candidates. No claim of retrieval parity.

- Direction correction after e3373e0: original source audit completed for 24 engine Python files, five Astryx UI files, workflows, original evaluation file inventory, and inspected external Graphify/Skill Router/LLM Wiki/hooks/maintenance code. 9 identical, 8 namespace-only, 7 substantively adapted; active alternate paths and missing dependencies documented. Prior test evidence remains scoped to current code, not original-system parity. No runtime source changes during this audit. e3373e0 CI run 49635059180: all six jobs PASS; 117 local PASS / 6 skipped. Proceed using revised Wave 0 and preservation-first owner model; NO-GO.

- Preservation-first Wave 1 slice: original Registry and inventory refresh now accept configured roots/catalogs and exclusions (including explicitly empty policy); caller-provided roots are forwarded rather than silently replaced by defaults. The original scan and catalog ingestion publish in one SQLite transaction. Catalog entries cannot confer access to external files. Read-side policy guards original Registry, recommendation candidates and WikiIndex bindings; authorized links retain original mirror semantics. Nested file changes trigger the original scanner's incremental metadata reuse, now guarded by content hash rather than mtime/size alone. The six old skips remain open. Evidence: tests/test_portable_original_inventory.py (8 cases, 7 reproduced failures including a same-stat content mutation; authorized-link case passed as characterization); full isolated suite 125 passed, 6 skipped. No original runtime code executed against the operational instance. Remaining: automatic canonical queue/graph rebuild, default facade consolidation, concurrency across publication layers, source lifecycle/history and installer.

- Original LLM Wiki recovery (Wave 0/3 slice): recovered 53 installed plugin files (42 exact normalized upstream matches, 11 reviewed installed-version/agent/command metadata differences), MIT LICENSE and per-file SHA-256 manifest pinned to alirezarezvani/claude-skills@40b19f35dbeb989f87fae219f700cbc7af635a61. Native scripts unmodified. Native retrieval now resolves bundled helper independent of HOME; original initializer seeds missing files only via temporary vault, never --force; existing Obsidian additions remain. CLI wiki prepare/query invoke original helpers; preparation is restricted to raw files. Three focused tests RED/GREEN; isolated suite 128 passed / 6 skipped. Wheel built and contains native scripts, templates and license. Agent synthesis, manifest-object preparation, graph/maintenance automation, native hook activation, full installed-wheel smoke and independent review remain open. No user knowledge copied.
