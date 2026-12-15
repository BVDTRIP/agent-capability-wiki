# CapWiki (`agent-capability-wiki`) Productization Architecture & Parity Plan

> **Current strategy (supersedes Option B):** Preserve the original ecosystem's implementations, algorithms, contracts, workflows and integrations. Generalize paths, providers, configuration, data, runtime bindings and distribution. The original Registry, canonical inventory, WikiIndex, routing, knowledge pipeline, feedback ledger and original Graphify/LLM Wiki dependencies are the foundation; CapWikiEngine is a facade, not an alternative product.
>
> **Authoritative revised plan and evidence:** [Original-system preservation audit](original-system-preservation-audit.md), including the new Wave 0 and revised Waves 1?5. [Release requirements and evidence ledger](release-readiness-matrix.md) remains mandatory.
>
> Historical strategy (rejected as architectural direction; retained here for traceability):
> **Strategy:** Option B — Clean-room universal core package (`capwiki`) + isolated user instances (`instance_dir`), single shared codebase.

## 1. Architectural Boundary
- **Universal Engine (`src/capwiki/`):** Discovery, registry, wiki builder, LLM Wiki knowledge principles, Obsidian vault/bases/linting, lexical + semantic + hybrid retrieval, evolved Skill Memory, multi-runtime adapters, MCP server, Astryx MCP App, standalone localhost dashboard, CLI, backup/restore, diagnostics.
- **User Instance (`instance_dir`):** `config.toml`, `wiki/`, `data/*.sqlite`, `memory/*.jsonl`, `backups/`, `raw/`. Never stored in the repository.

## 2. Historical phased roadmap (superseded for execution by revised Waves 0?5)
- **Phase 0:** Isolated baseline verification & clean-room repository scaffolding (`uv_build`, `Apache-2.0`).
- **Phase 1:** Core engine extraction & instance separation (`InstancePaths`, `CapWikiConfig`, 4 MCP tools, Astryx UI bundle, sanitized test suite).
- **Phase 2:** Multi-runtime adapters (`Antigravity`, `Codex`, `Claude Code`, `OpenCode`, `Gemini CLI`, `Cursor`), 5-state capability model, non-destructive `capwiki integrate`, and Graphify Router parity audit.
- **Phase 3:** Pluggable Semantic + Hybrid retrieval (`lexical_only` + `local_fastembed` + `ollama` + `openai_compat`) with benchmark comparison & evolved Skill Memory (semantic recall, provenance, SHA-256 invalidation, decay, anti-distortion).
- **Phase 4:** Standalone localhost dashboard (`capwiki ui` with loopback binding & token/CSRF protection), full Obsidian integration (`.obsidian/`, `.base`, templates, `vault_lint`), LLM Wiki ingestion/reconciliation, autonomous onboarding & maintenance.
- **Phase 5:** Clean-environment E2E test matrix, wheel install verification, transitive license audit, prompt-injection tests.
- **Phase 6 (Separated):** Dry-run migration & parity proof -> artifact build & audit -> user-approved local migration -> user-approved GitHub publication.
