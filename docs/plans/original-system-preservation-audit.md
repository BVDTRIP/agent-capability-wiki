# Original-system preservation audit and revised productization direction

**Decision:** Productize the original ecosystem, not a clean-room substitute. This supersedes the architectural direction in productization-plan.md while retaining all safety, migration, verification, and release requirements in release-readiness-matrix.md. Status: NO-GO. No operational instance changes, merge, or cutover.

## 1. Baseline and evidence boundary

Compared the original Agent Capability Wiki source tree at 5a11da0, the installed Graphify runtime and shared router/skill wrappers, native LLM Wiki skill and local memory-vault maintenance code, with CapWiki at e3373e0. Inspected code, contracts, entrypoints, tracked file lists and hook registration structure read-only. No private Wiki pages, corpus, telemetry, secrets, or benchmark cases copied or published. Original tracked fingerprint already differed from HEAD when inspected; no attempt to reset it. External installed code is not yet a pinned reproducible distribution source: capture version/hash/provenance and verify redistribution rights before packaging. The observations are source-level, not a live runtime acceptance test.

Method: compare the 24 original top-level engine Python files with their package equivalents (mcp_server.py and activity_presenter.py relocated to mcp/). Normalize line endings and only module namespace imports (engine.* vs capwiki.core.* / capwiki.mcp.*); compare normalized lines and AST function/class definitions; examine substantive diffs and trace actual callers. Compare UI source lines, workflows and evaluation file inventory. No equivalence inferred from matching names alone.

Results: 9/24 text-identical after newline/UTF-8 BOM normalization; 8/24 differ only by import namespace; 7/24 have further changes. All five original UI source files are line-identical after newline normalization. workflows.json is text-identical. Original benchmark.py is unchanged except imports. All 28 original test filenames exist; five show additional textual changes after namespace normalization (test_benchmark, test_explicit_plugin_disambiguation, test_mcp_and_compact, test_phase0_schema, test_workflows). Their oracle equivalence is not yet proven. This is strong evidence of substantial original code reuse, NOT proof that the original code is the active backend.

Classification: P = original implementation preserved; A = original adapted for portability; S = original replaced; D = original duplicated by a parallel implementation; M = original capability missing from distributable product; N = new distribution infrastructure; I = subsequent functional improvement. Multiple labels describe different aspects of a component, not contradictory verdicts.

## 2. Original Agent Capability Wiki module-by-module comparison

| Original file | CapWiki counterpart | Class | Observed delta / decision |
|---|---|---|---|
| catalog_parser.py | core/catalog_parser.py | P | Same text; keep parser. |
| client_adapters.py | core/client_adapters.py | P | Same text; keep native file/activation evidence. |
| client_inventory.py | core/client_inventory.py | P | Same text; parameterize client roots/catalogs, currently home-dependent. |
| feedback.py | core/feedback.py | P/D | Same text; parallel SkillMemoryStore and dual writes exist. Keep raw/hypothesis/validated/usage ledger as authority. |
| phase0_carbon.py | core/phase0_carbon.py | P | Same text; reconcile existing Carbon/Graphify results; remove personal default vault. |
| phase0_graph_pages.py | core/phase0_graph_pages.py | P | Same text; original interconnected domains, comparisons and workflows. |
| phase0_inventory.py | core/phase0_inventory.py | P | Same text; canonical inventory remains authoritative candidate. |
| phase0_schema.py | core/phase0_schema.py | P | Same text; original canonical v2 cards; remove personal CLI default. |
| shadow_observer.py | core/shadow_observer.py | P | Same text; keep shadow contract and promotion evidence. |
| curation.py | core/curation.py | A | Import-only; preserve existing curation. |
| inventory.py | core/inventory.py | A/D | Import-only; original refresh/fingerprint/catalogs still exist; new scan_and_sync does not use them. Parameterize sources, fix refresh argument propagation. |
| native_retrieval.py | core/native_retrieval.py | A/M | Import-only; native Wiki search executable remains an external home-relative dependency; retain blend and restore dependency. |
| phase0_batch.py | core/phase0_batch.py | A/D | Import-only; resumable queue, canonical materialization and atomic write logic already exist; simplified new card sync overlaps. |
| phase0_binding.py | core/phase0_binding.py | A | Import-only; preserve binding. |
| phase0_gate.py | core/phase0_gate.py | A | Import-only; preserve completion gate; remove personal defaults. |
| retrieval.py | core/retrieval.py | A/D | Import-only; route, route_structured, explicit resolver, WikiIndex, native blend and workflow validation exist; CapWikiEngine.search bypasses them. |
| semantic_migration.py | core/semantic_migration.py | A/M | Import-only; original overlay/graph reconciliation remains; needs configurable runtime and instance paths. |
| registry.py | core/registry.py | A/D | Junction compatibility helper and two call sites changed; original YAML metadata, scanner, identity, catalogs, diagnostics remain. New scanner duplicates/bypasses them. Preserve and port policy here. |
| wiki_index.py | core/wiki_index.py | A/M | Removed hardcoded production-vault/default-overlay shortcut. Reason: portability implied by diff; replacement config-driven overlay discovery absent/unproven. Restore capability via explicit config, not personal paths. |
| router.py | core/router.py | A/D | InstancePaths replaces repository-relative VAULT, help namespace changed. Original route CLI retained; new CLI search uses different engine. |
| compatibility.py | core/compatibility.py | A/M | Probe module namespace adapted; LEGACY still external home-relative script. Original shadow behavior preserved but not self-contained. |
| maintenance.py | core/maintenance.py | A | Help namespace changed; original registry doctor and curation retained but new CLI doctor does not delegate. |
| activity_presenter.py | mcp/activity_presenter.py | A | render_html replaces remote Antigravity Tailwind script with local basic CSS; preserve offline portability, check visual/contract parity. |
| mcp_server.py | mcp/server.py | A/D/S | InstancePaths and packaged UI asset are valid adaptations. Added separate search branch and dual feedback path; read_skill/read_skill_resource still original resolver. New branch omits original workflows. Unify around original contract. |
| workflows.json | core/workflows.json | P | Identical file. Preserve and activate through original route. |
| evaluation/benchmark.py | evaluation/benchmark.py | A | Import-only; original graph ablation and metrics. |
| evaluation/generate_promotion_gate.py | absent | M | Recover original promotion gate harness. |
| evaluation/master_benchmark.py | absent | M | Recover original multi-mode benchmark, same original oracles locally. |
| evaluation/verify_codex.py | absent | M | Recover and isolate real-client verifier. |
| evaluation/verify_opencode.py | absent | M | Recover and isolate real-client verifier. |
| evaluation/verify_rollback.py | absent | M | Recover rollback verifier; no live test. |
| evaluation/cases.jsonl | absent | M (private data deliberately excluded) | Do not distribute original cases; run them locally with consent and retain synthetic public suite separately. |
| ui/src/App.tsx, components/SkillDiscoveryActivity.tsx, globals.css, main.tsx, types/activity.ts | same paths | P | All five line-identical; retain Astryx and improve its actual event contract instead of replacing it. |

## 3. External original ecosystem: what is not actually packaged

| Component and source evidence | Class | Productization requirement |
|---|---|---|
| Shared Graphify entrypoint scripts/agent_skill_router.py: build_legacy_command, _run_capability_wiki, _run_legacy, main; route/graph/lookup/doctor/feedback/stats, explicit backend, brief/compact/full and JSON/dense/text | M/A | core/compatibility.py calls an external path; packaged CLI lacks the same contract. Recover original entrypoint and make paths/config portable; preserve explicit legacy fallback rather than inferring backend from database existence. |
| Graphify router/__main__.py route_task, doctor, manifest, Carbon fallback, next actions | M | Original fallback engine source exists outside the repo. Port or package its real implementation after provenance/license review, with existing flags and behavior. |
| Graphify router identity.py, normalize.py, skill_parser.py, candidate_gen.py, scorer.py, confidence.py, multi_intent.py, protocol.py, runtime_paths.py, fallback_bridge.py, loader.py, doctor_checks.py, gold_audit.py | M | Preserve exact resolution, exclusions, intent decomposition, semantic/graph candidates, scoring, abstention, context protocol, native path resolution, fallback and audits. Do not write replacements in CapWikiEngine. Archive-only historical code and unrelated forensic utilities need reachability review before packaging, not blind copying. |
| Graphify router tests incl. exact identity, hooks contract, JSON contract, coverage/fallback, semantic discovery/sync, Carbon and runtime paths | M | Port original contract tests into isolated distributive tests. |
| Skill graph: scripts/build_skill_graph.py; original graph generation and neighbor retrieval, existing graph artifacts | M/P | phase0_graph_pages and reconciliation copied; actual graph builder and runtime retrieval not packaged. Generalize builder and use per-instance graphs, not personal graph data. |
| Semantic enrichment: router/carbon_client.py; scripts/upgrade_router_overlay_carbon.py, enrich_cold_index_carbon.py; semantic-router-v2 phase0/1/2/7_8/9_10/11 scripts | M/P/I | Original extraction, ontology, overlays, cold index, naming audit and Carbon rerank logic missing as installable dependencies; reconciliation modules present. New dense provider layer is additional capability, not a substitute. Retain original optional Carbon consent, provider identity and local fallback. |
| Runtime synchronization: scripts/sync_all_agents.py and sync_skill_scripts.py | M | Recover original sync semantics, dry-run, ownership and per-runtime adapters; no automatic mutations outside authorization. |
| Skill Router fallback: skill-router/scripts/query_library.py, test_query_library.py; keyword expansion, index/MCP discovery, optional Carbon reranking | M | Recover actual fallback and contract; configurable catalogs/MCP manifests. |
| Graphify/Skill Router SKILL.md wrappers for Codex and Antigravity | S/N | New capwiki-router wrapper only calls search/read/feedback. Original structured query construction, explicit requests/exclusions, shared CLI fallback, diagnostics and subagent delegation absent from this wrapper. Preserve original instructions and parameterize paths. |
| Native Antigravity hook graphify-router-hook.py (registered PreInvocation; injectSteps/systemMessage) | M | Recover original script and integration contract; verify official runtime schema and isolated E2E. |
| Native Codex hook graphify-router-hook.py (registered UserPromptSubmit; hookSpecificOutput/additionalContext, OS-specific command registration) | M | Recover script and contract, install with ownership and preserve unrelated hooks. |
| Original Skill Discovery MCP/App | P/A/D | Original presenter, resource read and UI copied. New universal search branch discards workflows and can return IDs not handled by read; fix via original router/identity, not another UI or resolver. |
| Original Skill Memory: feedback.py record_raw_feedback, propose_hypothesis, validate_knowledge, record_usage_event, advisory_report, recall_memory_skills; original shared CLI feedback/stats and MCP memory recall | P/D/M/I | Ledger present; new memory/store.py uses a separate file/schema and different scoring. Original promotion/advisory CLI and provenance workflow not surfaced by new CLI. Extend original ledger with versioned canonical ID/hash/query/decay/context fields; preserve stages, semantics, historical usage and recall. Migrate new events without double counting. |
| Astryx feedback: App.tsx handleFeedback sends skill/outcome/tier only; component copies CLI command and optimistically claims recording | P/I needed | Original UI deficiency retained, not newly caused. Add canonical ID, run/query/hash and confirmed server acknowledgment to original UI. |
| Native LLM Wiki: SKILL.md, references (ingest/query/lint/schema/page formats/Obsidian/cross-tool), templates and eight helper scripts | M/S | Only native_retrieval wrapper exists. Original workflow is immutable raw + agent-reviewed merge into source/entity/concept/comparison/synthesis pages + citations/contradictions + index/log/lint. Restore actual helpers (init_vault, ingest_source, append_log, update_index, wiki_search, lint_wiki, graph_analyzer, export_marp), assets and references through authorized distribution. |
| LLM Wiki ingest/query/lint contracts in original vault AGENTS.md/CLAUDE.md and local-memory wrapper | M/S/I | Current document ingestion copies raw + creates preview/version card; it is NOT LLM synthesis, cross-page reconciliation, provenance/date/contradiction workflow or knowledge query. Keep safe immutable object/version/pending-recovery substrate, invoke original brief/synthesis/merge/index/log workflow above it; existing wiki pages and original metadata remain authoritative. |
| Local memory Wiki: original authorized ingest/capture candidate -> review/dedup -> selective note update -> index/log; selective lookup and cited answer; no implicit hook writes | M | Recover generic workflow and reusable wrapper; keep user-specific knowledge and consent outside product. Do not conflate general LLM Wiki memory with skill-usage memory. |
| Original local vault_lint.py: _strip_code, _target_exists, lint_vault; handles Wiki/Raw/Output/docs and code fences | S/D | New obsidian/lint.py validates Markdown links only across wiki/raw and lacks fence filtering and exact relative-target behavior. Adapt original lint with configurable folder casing/roots and structured compatibility output; retain native lint_wiki + graph_analyzer. |
| Original mantieni_memoria.py: _collect_files, run_maintenance; lint gate, dry-run, verified per-file zip hashes | S/D/I | New obsidian/backup.py creates archive hash and restore; does not provide same lint-gated per-file verification/dry-run workflow. Reuse original maintenance behavior and add robust restore/SQLite-consistent backups, unique filenames and integrity tests. |
| Obsidian vault (existing layout, graph, links, notes, templates, maintenance) | A/M/N | New vault bootstrap and Bases view useful for distribution; not equivalent to original full schema and workflow. Preserve/adapt original schema and portable configuration, never overwrite existing vault settings or create duplicate trees. Verify actual Obsidian integration. |
| Standalone dashboard | N | Additional distribution surface; currently separate lightweight UI using new engine. Keep if useful, route through same original service/contract and distinguish archived/non-usable results. |
| Packaging, platformdirs InstancePaths, typed config, entrypoints, packaged assets, wheel and CI | N/A | Legitimate distribution changes, retain. Config must govern all original components, not just alternate engine. |
| Multi-runtime adapter registry | N/A | Retain expanded portability; merge with original client inventory/activation evidence rather than replacing it. |
| IntegrationManager and adapter install/uninstall | N | Keep product installation layer; current overwrite/rmtree/MCP ownership/rollback defects remain open. |
| FTS/vector engine, pluggable dense providers and hybrid fusion | D/I | Potential improvement, not necessary to distribution or proof of original semantic parity. Original Registry/WikiIndex/router/native search/Carbon are already present or recoverable. Dense retrieval should become an optional candidate/rerank stage behind original contracts, not parallel inventory/identity. |
| generated_cards and source_policy, BM25 ordering, document-ingestion version manifest | I | Preserve tested protection behavior, migrate ownership/security into original Registry/curation/batch/feedback/knowledge authority. Retain tests; do not make alternative engine the permanent owner just because fixes landed there. |

## 4. Root-cause decision

The prior plan literally chose a clean-room universal core. That is evidence of a design direction, not evidence that replacement was technically necessary. The source comparison shows that the original Registry, route_structured, WikiIndex, canonical schema, batch pipeline, feedback ledger and UI were already copied. No demonstrated technical blocker requires a second scanner, router, card schema, skill-memory ledger or linter.

Observed split:
- CLI init/scan/search and standalone dashboard call CapWikiEngine. scan_and_sync uses os.walk, simplified frontmatter, slug-only skill IDs, generated_cards and cap_fts; original Registry/canonical inventory is not called. search uses its own lexical/vector rank and SkillMemoryStore.
- Original core/router.py still invokes ensure_fresh_inventory, Registry and route/route_structured, with original structured requests, workflows, WikiIndex and native search.
- MCP server selects the alternate search only if retrieval.sqlite exists AND output/inventory.sqlite does not; original read/resource resolver still uses Registry/WikiIndex. Feedback writes both ledgers. The new path sets workflow=None.
- Original shared Graphify entrypoint already had an explicit backend selection and compatibility/fallback protocol. Reuse that controlled strategy; it is not the same as accidental split-brain based on file existence.

Portability gaps remain in code that was copied: home-dependent inventory/catalog defaults, native wiki search external path, legacy Graphify script path, four phase0 CLI personal vault defaults, semantic_migration vault derived from package path, and removed WikiIndex overlay shortcut without a portable equivalent. Fix these by dependency/path injection and portable assets, not by replacing algorithms.

Proposed owner model (design, not yet implemented):
- InstancePaths/config and a common authorization policy resolve instance, authorized sources, runtime locations, providers, overlay and graph inputs; no global home fallback on configured instances.
- Original Registry + canonical inventory own identity, source provenance, runtime enablement, catalogs and discovery. Original WikiIndex/route_structured own selection, exclusions, workflow, abstention and original routing. Derived FTS/vectors are rebuildable indices keyed by those same identities; they may augment ranking only under the original gates.
- Original curation/phase0 batch/schema/graph pipeline owns capability knowledge and original LLM Wiki helpers own document knowledge workflow. Ownership and recovery additions are shared infrastructure, not a new knowledge engine.
- Original feedback ledger owns skill usage, RAW/HYPOTHESIS/VALIDATED governance, advisory promotion and recall. Add optional canonical/hash/context fields and verified semantic retrieval; one event identity and one ledger.
- CapWikiEngine becomes facade/orchestrator that delegates to these original components. CLI, MCP, Astryx, dashboard, native hooks and shared wrapper all invoke the same contracts; Graphify fallback remains explicit/controlled and testable.
- Preserve old on-disk layouts and contract compatibility during migration; no deletion of legacy DBs or files. Prefer reversible views/adapters and explicit migration state. Only remove redundant implementations after characterization and differential tests pass.

No wholesale revert. No copying original private data. No unlicensed source redistribution. No new parallel scanner/router/knowledge/memory architecture without a demonstrated necessary constraint and documented decision.

## 5. Revised Waves (all previous obligations retained)

### Wave 0 — original-source recovery and characterization (new prerequisite)
- [ ] Create reproducible per-component source/provenance manifest with original revision or hash, license and reachability; pin local original Graphify, native LLM Wiki, skill wrappers, hooks, maintenance and evaluation harness. Source code only, never private artifacts.
- [ ] Recover original contracts into synthetic characterization fixtures and read-only copies: structured route, identity/enablement, native search, graph/fallback, workflow, memory ledger, Wiki ingest/query/lint and hook payloads.
- [ ] Verify source-level findings with isolated original vs package tests, including the five altered original test files. Resolve every replacement/duplicate against actual owner; use release-readiness matrix as a checklist. No claim of behavioral parity from source hashes.

### Wave 1 — preservation-first portable authority and safety (W1.01–W1.05, W2.01–W2.03)
- [ ] Adapt original Registry/inventory/canonical schema/phase0 batch/WikiIndex and shared Graphify entrypoint to InstancePaths, authorized roots, configured runtime/catalogs/overlay and explicit migration/backend selection. Port original scanner rather than extend simplified os.walk.
- [ ] Carry forward generated_cards ownership, source policy, archive/revocation/unavailable states, legacy reconciliation, immutable ingestion/recovery and synchronization invariants into original owners. Test FTS/vector failures, process interruption, concurrent scans/Obsidian edits, restore and actual data conservation. No live mutations.
- [ ] Complete installer/uninstaller ownership and semantic rollback, original hook/skill/config preservation, safe backup and restore, explicit selection and no destructive migrations.

### Wave 2 — consolidate original retrieval and graph/semantic augmentation (W2.04–W2.05, W3.01)
- [ ] Restore original shared CLI, Graphify fallback/graph build, Skill Router fallback, native Wiki search, Carbon client/extraction/overlay pipeline and original explicit/structured routing. Configurable local/remote providers and consent, no private data distributed.
- [ ] Make CapWikiEngine delegate to Registry/route_structured/WikiIndex; integrate FTS/vector improvements only against canonical IDs, runtime availability, source authorization and original abstention/exclusion gates. Validate provider/model/version/dim/preprocessing/hash, cardinality, failure, stale/revoked vectors; BM25 ordering regression retained. Compare before choosing a ranking change.
- [ ] Unify MCP discovery->search->select->resolve->read skill/resources->use->feedback; prove same returned ID round trips in actual stdio and original runtime contracts.

### Wave 3 — original knowledge, memory and UI workflows (W3.02–W3.03)
- [ ] Extend original feedback ledger with context/hash/canonical IDs, dedup and semantic recall; migrate new store and original historical data without double writes; retain promotion/validation/advisory and anti-distortion controls.
- [ ] Recover native LLM Wiki helpers, templates and workflow; integrate safe document version storage with approved entity merge, contradiction, citations/index/log, selective query, graph/lint and Obsidian. Recover original maintenance and local-memory governance; no automatic unapproved writes.
- [ ] Keep Astryx original UI and use real server acknowledgment; dashboard and CLI share original service contracts. Prove search context, identity and content hash captured automatically.

### Wave 4 — original integrations and product onboarding (W4.01–W4.03)
- [ ] Recover original Codex/Antigravity hooks and wrappers, shared CLI, runtime sync/diagnostics and fallback; generalize other runtime adapters. Verify official hook contracts, triggers, local-only/remote consent and explicit activation. No operational config changes.
- [ ] Guided onboarding, automatic authorized incremental refresh and maintenance, safe repair/uninstall/rollback, wheel-based install in clean environments.

### Wave 5 — independent release proof (W5.01–W5.06)
- [ ] Reuse original benchmark, master benchmark, promotion gate and rollback/native-client verifiers, exact original local cases/oracles (not public). Compare original, portable original, and optional lexical/semantic/hybrid/memory augmentations; measure quality/latency and failures without oracle changes or leakage.
- [ ] Resolve the six existing skips with representative isolated fixtures or justify; add real stdio, UI and isolated native-runtime E2E, migration/backup/restore/install/update/uninstall tests, package licensing/privacy/security audit.
- [ ] Final capability-level parity and preservation matrix with source+test+commit references, six CI job results, residual limits, rollback and user installation strategy. Independent review before merge authorization. CI 6/6 is necessary, never sufficient.

## 6. Status at the direction change

Before this correction, two isolated commits were made: b4c38b0 (immutable ingestion versions/recovery, eight new regression tests) and e3373e0 (source policy, consent, BM25 ordering; eleven new regression cases). 117 local passed, 6 skipped; GitHub workflow run 49635059180 completed all six matrix jobs successfully on e3373e0. These fixes remain useful, but they currently protect mostly the alternate universal path and are not proof that the original technology is unified.

This audit changes the plan, not runtime source code. No independent review subagent or original-vs-product end-to-end/benchmark was run for this source comparison. No original implementation has been copied into the package during this audit. Classification of external scripts is based on inspected source and packaged file inventory; exact dependency closure and redistribution licenses still need verification. Release remains NO-GO.
