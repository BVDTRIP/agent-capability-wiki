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
| W2.03 | Graphify Router and semantic enrichment/skill graph, original structured request/exclusion/abstention/promotion behavior and parity | PARTIAL — original offline extractor and local LLM prompt/merge recovered. Original graph extraction recovered. Graphify clustering, Carbon batch enrichment and original router integration remain open |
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
| W4.02 | Native Antigravity and Codex hooks (official contracts, isolated real runtime), skill wrapper, other supported runtimes | PARTIAL — isolated subprocess tests verify native payload fields and responses. Codex dispatch verified in an isolated session with a loopback model endpoint. Antigravity dispatch and installer ownership remain open |
| W4.04 | Zero-to-ecosystem autonomous construction: empty install with novel user skills builds inventory, Wiki, Skill Graph, Semantic Overlay, embeddings/indices, memory, Obsidian vault, integrations & hooks, and updates incrementally on add/modify/remove without personal artifacts | PARTIAL — synthetic add/change/remove verified on the Registry-derived snapshot. Original graph routing, live semantic provider and native runtime activation remain open |
| W4.03 | Incremental/automatic updates, triggers, maintenance, diagnostics and repair | OPEN |

## Wave 5 — validation and release

| ID | Requirement / acceptance evidence | Status |
|---|---|---|
| W5.01 | P1.4: exact original benchmark dataset/queries/oracles, original vs lexical vs semantic vs hybrid vs memory, no private publication; quality and latency, no test leakage | OPEN |
| W5.02 | Complete capability-level parity matrix for Graphify Router, Capability Wiki, LLM Wiki, Obsidian, Skill Discovery, Skill Memory, automation | OPEN |
| W5.03 | P1.5: actual MCP stdio tool discovery/calls/read/feedback, UI feedback, isolated real Antigravity/Codex, migration and upgrade/uninstall/restore | OPEN |
| W5.04 | Seven skips on Windows — four live legacy inventory cases, one external legacy CLI, one workflows inventory and one file-symlink privilege check | OPEN |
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

### Original implementation differential

| Component | Preserved behavior | Remaining work |
|---|---|---|
| Offline overlay | Original frontmatter parser, bilingual map, command exclusions, identity-only alias expansion, domains, capabilities, actions, objects and usage fields. Input comes from canonical Registry skills. | Compare full pipeline outputs, including graph context and existing overlay metadata. |
| LLM enrichment | Original bilingual prompt and bounded field merge for aliases, domains, capabilities and usage. Enrichment configuration and cache are independent of embedding configuration. | Restore the Vertex Carbon API client and batch workflow. Verify a real provider and routing quality. |
| Skill graph | Original shared domain hubs, explicit references, active-only bounded domain edges, confidence and weights. Canonical IDs disambiguate skill nodes. | Restore Graphify diagnostics, clustering, community labels, original export and neighbor retrieval. |
| Hooks | Antigravity reads lastUserInput and skips subsequent invocations. Codex reads prompt or user_prompt and emits hookSpecificOutput. | Shared protocol restored; the portable CLI fallback currently covers query/scope only. Verify Antigravity dispatch, normal Codex trust activation and installer ownership across upgrades. |
| Registry, Wiki and search | Original Registry refresh, canonical inventory and curation queue feed the facade. The bundled Wiki scorer remains in use. | Audit same-revision reads and publication across components. Preserve the Registry-first MCP routing condition. Resolve normalized-name overlay lookup. The manifest now records both digests for the native script boundary patch. |

The focused clean-room and protocol tests passed. The new symlink oracle skipped on Windows because file symlink creation requires a privilege unavailable in this session. The isolated Ollama launch command was denied by execution policy before the process started. Source fixtures and runtime proofs use synthetic inputs.

Original source fingerprints (SHA-256 of installed source bytes; licensing and reproducible release provenance remain open for Graphify assets).

| Source | SHA-256 |
|---|---|
| upgrade_router_overlay_carbon.py | db24b721ebdc44282a6d4dd495524dca0d9a3d7979b786274d611e0ec8172d06 |
| build_skill_graph.py | f29aa31ac669d6421d7448775ee48c7f837909da63e25bfd761facb5e89d62f6 |
| protocol.py | ba39912aa7c2468965565882d9a265cbb082b428b895a98958d9fa1cc274b145 |
| Codex graphify-router-hook.py | 8985f273884da458e5dfdf5191d8c12cf6f84a5b311b7c7239e8731548be0faa |
| Antigravity graphify-router-hook.py | 95fb4920b2c703f572e0898b23438538182246d062dcdb3cd5dd76bcc6f3d6f6 |

- Published commit f8fab18: native Wiki search containment patch and source manifest, tested in a clean Git archive (128 passed, six skips). A Windows junction probe verified an internal match and zero external matches.
- Codex CLI 0.177.4 loaded the generated hook from an isolated CODEX_HOME. An instrumented loopback model endpoint observed the injected protocol on the next model request. The endpoint deliberately rejected inference. This probe exercised native dispatch with the invocation-local trust override, so user activation through regular trust remains open.

- Source-level differential PASS on four synthetic original L1 fixtures and three original graph extraction fixtures. Graph cases covered explicit references, active/cold shared-domain handling, an oversized domain and singleton omission. These comparisons cover the extraction payload, before Graphify clustering and export.

- The original Graphify main routine completed over three injected synthetic skills in a temporary instance with the installed graphifyy 0.9.114. It produced one community, labels and the graph/report export. Graphify flagged missing edge source_file metadata in the original extraction and collapsed seven raw edges to six in its undirected export. This characterizes the original downstream pipeline independently of portable packaging.
- The local combined worktree suite ended at 132 passed and seven skips. Earlier full runs exceeded the unchanged five-second 251-skill oracle (8.58 s and 7.19 s); later runs passed. Performance stability is open.

- Published f8fab18 passed all six CI jobs on Ubuntu, Windows and macOS with Python 3.11 and 3.13 (run 49645310764). A local wheel built from its clean archive was installed in a scratch target. The installed CLI and bundled native Wiki search/manifest hash resolved successfully. This CI evidence covers the published containment patch.
- Antigravity registration now follows the observed top-level enabled group schema. Isolated installer probes confirmed malformed and foreign hook groups fail before MCP changes. Real Antigravity dispatch and fault-injected rollback after a filesystem write remain open.

- Commits 11fccc6 and 71ef3b1 published the original Registry-driven artifact pipeline and hook adapters. Suite 134 passed, seven skips. Run 49647513977 completed six test/build jobs successfully.
- The portable graph invokes Graphify's build, clustering, cohesion, analysis, native JSON export and report pipeline. Graphify 0.9.130 ships as a locked dependency when Python meets its range (3.11.5 through 3.14). Navigation verifies both the native export digest and source revisions before invoking the original path/query commands. WikiIndex binds overlay fields and graph neighbors to canonical IDs and digests.
- The performance profile attributed 3.62 of 4.61 seconds to curation. Reusing an ownership connection and WAL with full synchronization retain per-card commits. LibYAML accelerates card validation where available. Five 251-skill syncs with Graphify measured 3.74, 2.33, 2.51, 2.58 and 2.46 seconds after the changes, versus 6.30, 3.43, 3.35, 3.39 and 3.52 seconds with the initial integration. The five-second test threshold is unchanged.
- Real local Qwen2.5-0.5B-Instruct inference on CPU via an OpenAI-compatible loopback endpoint passed first enrichment, unchanged cache hit, switch to deterministic mode and invalidation on content/provider change. Model files were read from a public-weight cache in offline mode. Dependencies ran through an ephemeral uv environment.

- Codex CLI 0.177.4 loaded the generated hook with normal per-hook trust approved through the native review screen in an isolated CODEX_HOME. A new process injected the protocol only for a synthetic trigger. Antigravity CLI 1.5.31 used the installer-generated hooks.json in a disposable profile with its sandbox enabled, and injected the protocol only for a synthetic trigger against a loopback Gemini endpoint. The desktop integration remains separate from the CLI proof.
- Query Library retains weighted scoring, bilingual expansion, tiered results and bounded optional reranking. It consults the Registry, intersects catalog rows with the currently authorized Markdown, and omits inaccessible local links. MCP scores currently use the canonical server name and availability state, while the original also matched command and arguments.
- The explicit Vertex Carbon transport uses the optional google-antigravity 0.1.24 extra. Batch contracts (three items, three concurrent requests, digest cache and deterministic fallback) pass with a mocked Vertex endpoint. A live Vertex session was not required for the account-free provider proof and remains unverified. Carbon query reranking sends the typed query and bounded candidate descriptions to the explicitly configured Vertex project after opt-in.
- Original Carbon transport source SHA-256: `6217ecffec6f86ed90b3243a7732173a05bd9d65b400cc233cd045a864f0279b`.
- Original Query Library source SHA-256: `da9ea7567290af7ca2111065b50a29e5e643ab3411d57dcc51a0d257ed0d4b45`.


### Embedding integrity, canonical discovery, compensating rollback and Graphify performance

Code head: `470134d` (includes `faa9ac8`, `d278283`, `812fa0a`). All checks used isolated temporary homes and synthetic data; no operational instance changes.

- W2.04 PARTIAL: batch upsert validates cardinality, declared dimensions, finiteness including float32 conversion, and uses one SQLite transaction. Stored provider/model/dimension/endpoint fingerprint and content revision are checked on retrieval. First init selects offline local hash; existing configuration is preserved. Hash embeddings are not learned semantic embeddings. Provider version drift, publication concurrency and full retrieval authority remain open. Two additional regression tests reproduced RED before GREEN (overflow and wrong declared dimension).
- W3.01 PARTIAL: explicit requests now receive the original WikiIndex canonical identity only when a verified binding matches the Registry variant. The regression reproduced an empty ID before the fix. Real installed-wheel stdio search, canonical read, resource read and feedback passed. CLI/MCP/dashboard authority and single-ledger feedback remain open.
- W1.05 PARTIAL: installer writes share a compensating transaction. Four before/after hook-write failure cases across Codex and Antigravity reproduced RED and then passed; empty-home rollback and detection/preservation of a foreign edit also passed. Rollback restores exact preexisting bytes and removes newly created integration files. Crash recovery, uninstall/update ownership, concurrent edits between check and replace, and rollback of uninstall are not complete.
- W5.01 PARTIAL: the native Graphify builder spent repeated filesystem resolution on external source paths. An isolated 264-node/1300-edge synthetic extraction measured root-aware native builds at 1.070, 1.047, 1.141 s and candidate builds at 0.099, 0.101, 0.100 s, with equal NetworkX graphs each time. The integrated optimization preserves native Graphify and uses the root-aware path for internal/mixed sources or hub normalization disagreement. Differential test compares full graph attributes and mutated extraction, including internal-source fallback. This is a scoped graph-build improvement, not a full pipeline speedup claim.
- End-to-end 251-skill timing (three fresh synthetic instances per mode, Windows/Python 3.13; graph generation enabled, not controlled hardware isolation): baseline `1857732` lexical 4.752/4.518/5.602 s, local_hash 6.905/5.621/5.434 s; pre-graph-optimization worktree lexical 5.561/4.654/4.754 s, local_hash 4.716/4.608/4.457 s; final worktree lexical 6.266/4.749/5.298 s, local_hash 5.304/4.218/4.945 s. The unchanged 5-second gate passed in the last full suite but is still unstable. Earlier suite failures and all outliers remain recorded. No ranking-quality parity claim.
- W5.03/W5.05 PARTIAL: final isolated suite 150 passed, 6 skipped (45.58 s). A freshly built wheel installed into a fresh Python 3.13 virtual environment, then passed actual MCP stdio tools/search/canonical read/resource/feedback, add/modify/remove (two user fixtures plus separately identified installed wrapper), uninstall preserving a foreign MCP server, and fault-injected installation rollback in both Codex and Antigravity. This is local distribution evidence; new remote CI, independent external review, upgrade/ownership, native desktop and Vertex live tests remain open. No merge or cutover authorized by this evidence alone.


### Original usage ledger and revision-bound feedback

- W3.01/W3.02 PARTIAL: configured-instance MCP, engine, CLI memory operations and standalone dashboard now use the original `output/feedback-usage.jsonl` for new lifecycle events. The old `memory/feedback-usage.jsonl` is read-only compatibility input during normal operation; export preserves both historical and new records. No automatic migration or deduplication of old history. Original recommendation/selection/advisory record shape is retained, with a lifecycle event and revision attached. No double append for one explicit outcome.
- Configured MCP recall requires an exact Registry/WikiIndex binding and matching current digest; exclusions override recalled entries. Feedback with a supplied stale or fabricated revision is rejected, and dashboard feedback delegates to the same engine as MCP. Configured `read_skill` resolves a verified canonical binding, hashes the stream being loaded and returns the digest, logging loaded rather than actual use. Updated wrapper passes the returned digest and task context when reporting explicit usage. Both persisted telemetry setting and environment opt-out are respected. Older MCP callers omitting the digest bind to the current verified revision; this is compatibility behavior, not proof of the revision originally loaded. Legacy unconfigured recall and historical event reconciliation remain open.
- W1.02/W3.03 PARTIAL: backup/restore now includes original feedback stage files; the regression proved the usage ledger was previously omitted. The new tests also prove preservation/export of the old lifecycle file. Full artifact recovery and consistent concurrent backup remain open. Astryx frontend still sends feedback by name without the task query or revision and optimistically acknowledges writes; this path is not yet unified or verified.
- Five added regression tests cover single append, revision invalidation/exclusion, dashboard rejection of wrong hashes, load-versus-use, legacy data/export, and original feedback backup/restore. Existing MCP safety test fixture now supplies the actual SHA-256 instead of an incomplete mocked match; original safety assertions were unchanged. Final isolated suite: 155 passed, 6 skipped (49.38 s). Installed-wheel stdio verifies one selected row with the observed SHA-256, separate loaded event, and absence of a duplicate legacy file. No operational instance or private dataset used.
- Previous code CI run 49655332872: 6/6 PASS. Documentation-head run 49655424987: 5/6 PASS, macOS Python 3.13 failed unchanged 251-skill oracle (5.098756583 s versus <5.0 s). Performance remains a release blocker; no test threshold or CI configuration changed.


### Astryx revision-bound feedback

- W3.02/W3.03 PARTIAL: discovery now returns the canonical identity and source digest for resolved skill recommendations, explicit matches and verified memory recalls. Unresolved results cannot submit feedback. The Astryx frontend sends the exact displayed identity/revision and query; a loaded run uses prior matching search context when present, otherwise an empty query rather than fabricated context. Success requires a matching acknowledged original usage record. Pending clicks are locally guarded, errors remain retryable and demonstration data are not displayed in the embedded host or sent as feedback. This is not server-side idempotency across transport retries. The frontend no longer writes an obsolete CLI command to the clipboard.
- Regression reproduced missing discovery digest before correction. Backend suite: 156 passed, 6 skipped (53.50 s). Three Node tests pass for task/revision propagation, invalid items and acknowledged writes. TypeScript check and Vite production build pass; tracked package bundle is the build output with LF line-ending normalization. Added Node tests to existing CI matrix without changing performance thresholds. Installed-wheel stdio verifies actual feedback acknowledgment fields, packaged UI resource, original ledger, separate loaded/used events, incremental scan and uninstall. Real embedded-host interaction and historical memory reconciliation are still open. Previous code CI run 49657484267 completed 6/6 PASS.
- Local npm project install initially failed because of global allow-scripts configuration; reran with temporary npm configuration and ignored lifecycle scripts, without modifying global settings. No operational instance or private datasets used.


### Integration ownership and compensating uninstall

- W1.05 PARTIAL: new installs publish a versioned per-home/per-runtime ownership manifest under the instance backup directory. Entry and component fingerprints permit upgrades of unchanged owned MCP settings, skill wrapper and native hooks; unknown pre-existing entries, modified components, ambiguous markers, malformed JSON and redirected targets are rejected without adoption. Codex edits preserve unrelated TOML bytes; JSON edits preserve unrelated values, not formatting. Uninstall verifies ownership before changes and uses the existing compensation transaction for both writes and removals, including the manifest. The same guard is checked again before component updates; this is not a filesystem-wide transaction or an interprocess lock.
- Six regression cases reproduced destructive adoption, update of edited MCP entries and partial uninstall before correction. Additional tests cover wrapper upgrade/preservation across all six runtime adapters, native hook upgrade and edited script preservation, unrelated Codex TOML bytes, rollback after an upgraded manifest write and duplicate/malformed JSON. Final isolated suite: 173 passed, 6 skipped (54.85 s). New installed-wheel smoke verifies the packaged UI resource and real stdio feedback as well as native Codex/Antigravity ownership upgrade, fault-injected uninstall rollback and subsequent successful removal. Other runtime adapter tests are synthetic, not native live dispatch evidence. Previous Astryx commit CI run 49658539110 completed successfully.
- Existing installations without the new manifest are deliberately not auto-adopted. A consented migration/reconciliation path, rollback of completed upgrades using backups, crash recovery, concurrency/race protection and host-specific manifest recovery remain release gates. The operational instance was not touched. No private data was published.
