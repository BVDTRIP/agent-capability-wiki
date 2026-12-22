<div align="center">

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/readme-assets/hero-dark.svg">
  <source media="(prefers-color-scheme: light)" srcset="docs/readme-assets/hero-light.svg">
  <img src="docs/readme-assets/hero-light.svg" alt="CapWiki connects tasks, a canonical capability registry, discovery, selected skills and feedback." width="1200">
</picture>

# CapWiki

### The capability layer between an AI task and the skills that can solve it.

Discover the right capability, load only what matters, and keep a traceable record of what worked.

[![CI](https://github.com/BVDTRIP/agent-capability-wiki/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/BVDTRIP/agent-capability-wiki/actions/workflows/ci.yml)
[![Python](https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white)](pyproject.toml)
[![License](https://img.shields.io/badge/License-Apache--2.0-blue)](LICENSE)
[![Stage](https://img.shields.io/badge/Stage-early%20development-orange)](#project-status)
[![Architecture diagram](https://gitdiagram.com/diagram-badge.svg)](https://gitdiagram.com/bvdtrip/agent-capability-wiki?utm_source=readme&utm_medium=badge)

[**Get started**](#quickstart) · [See the system](#how-capwiki-works) · [Watch demos](#product-tour) · [Connect an agent](#connect-your-agent) · [Read the architecture](#architecture)

</div>

---

## The problem

AI agents can have access to hundreds of skills, plugins and instruction sets. Access alone does not mean an agent can identify the right capability at the right moment.

Skills are distributed across runtime-specific directories and catalogs. Names overlap, descriptions vary, and loading everything into context is expensive and noisy.

**CapWiki adds a discovery and routing layer without replacing the agent or its native skill system.**

| Without CapWiki | With CapWiki |
| --- | --- |
| Search multiple skill locations manually | Query one synchronized capability inventory |
| Guess from names and descriptions | Retrieve candidates using task context and provenance |
| Load instructions before judging relevance | Discover first, read selected skills on demand |
| Confuse similarly named capabilities | Resolve canonical identities and explicit requests |
| Lose track of what actually helped | Record revision-aware usage feedback |

## How CapWiki works

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/readme-assets/workflow.svg">
  <source media="(prefers-color-scheme: light)" srcset="docs/readme-assets/workflow-light.svg">
  <img src="docs/readme-assets/workflow-light.svg" alt="CapWiki workflow from authorized sources through registry, discovery, agent loading and feedback." width="1200">
</picture>

1. **Collect** — index only the capability sources authorized in the local instance.
2. **Resolve** — preserve canonical identities, source provenance and availability.
3. **Discover** — rank relevant candidates for a task or a broader implementation plan.
4. **Load** — let the agent read selected skill instructions and resources on demand.
5. **Learn** — record actual usage feedback separately from recommendation or loading.

The original verified WikiIndex remains the authority for skill identity and availability. Retrieval can abstain when no suitable match is found.

## Product tour

The demonstrations use an isolated synthetic catalog of 1,042 indexed skills. This is demo data, **not a skill library bundled with the package**.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/readme-assets/demos/showcase-poster-dark.png">
  <img src="docs/readme-assets/demos/showcase-poster-light.png" alt="CapWiki product showcase" width="100%">
</picture>

![Animated CapWiki product tour](docs/readme-assets/demos/showcase-preview.webp)

| Explore | Preview |
| --- | --- |
| Quick start | [![Quick start](docs/readme-assets/demos/01-quick-start.webp)](docs/readme-assets/demos/01-quick-start.webp) |
| Skill discovery | [![Skill discovery](docs/readme-assets/demos/02-skill-discovery.webp)](docs/readme-assets/demos/02-skill-discovery.webp) |
| Agent integration | [![Agent integration](docs/readme-assets/demos/03-agent-integration.webp)](docs/readme-assets/demos/03-agent-integration.webp) |
| Graph navigation | [![Graph navigation](docs/readme-assets/demos/04-graph-navigation.webp)](docs/readme-assets/demos/04-graph-navigation.webp) |
| Capability Wiki | [![Capability Wiki](docs/readme-assets/demos/05-capability-wiki.webp)](docs/readme-assets/demos/05-capability-wiki.webp) |
| Skill memory | [![Skill memory](docs/readme-assets/demos/06-skill-memory.webp)](docs/readme-assets/demos/06-skill-memory.webp) |
| Discovery Assist | [![Discovery Assist](docs/readme-assets/demos/07-discovery-assist.webp)](docs/readme-assets/demos/07-discovery-assist.webp) |
| Dashboard | [![Dashboard](docs/readme-assets/demos/08-dashboard.webp)](docs/readme-assets/demos/08-dashboard.webp) |

> **Known demo limitation:** the larger synthetic catalog exposed an out-of-domain ranking limitation. Review candidates before loading them; the demo is not evidence of universal ranking quality.

[GIF fallback](docs/readme-assets/demos/showcase-preview.gif) · [Media studio](docs/media-studio/README.md)

## What is included

| Layer | Responsibility |
| --- | --- |
| **Skill Discovery** | Task- and plan-oriented recommendations, explicit requests, exclusions and abstention. |
| **Canonical Registry** | Inventory, identity resolution, source authorization and provenance. |
| **Capability Wiki** | Generated Markdown knowledge cards and synchronized WikiIndex. |
| **Hybrid Retrieval** | Contextual lexical ranking, 12-domain classification, Italian/English expansion, optional vector retrieval and revision-bound memory. |
| **Skill Graph & Query Library** | Relationship exploration and synchronized catalog search; Graphify navigation requires a generated graph. |
| **Skill Memory** | Separate recommendation, loading and usage feedback with revision-aware bindings. |
| **LLM Wiki & Obsidian** | Document ingestion, native wiki helpers, link diagnostics and instance backup/restore. |
| **MCP & Dashboard** | Structured tools, embedded Skill Discovery UI, localhost dashboard and optional desktop Companion. |

### Retrieval providers

A new instance defaults to the built-in local hash provider. The configuration also supports lexical-only retrieval and optional model-backed embeddings.

| Provider | Execution | Notes |
| --- | --- | --- |
| <code>local_hash</code> | Local | Deterministic hashed vectors; not a trained semantic model. |
| <code>lexical_only</code> | Local | SQLite lexical retrieval. |
| <code>local_fastembed</code> | Local | Optional ONNX model-backed embeddings. |
| <code>ollama</code> | Configured endpoint | Uses an Ollama embedding service. |
| <code>openai_compat</code> | Configured endpoint | OpenAI-compatible service; explicit remote consent and credentials required. |

Optional local model dependencies:

~~~bash
uv tool install "capwiki[semantic] @ git+https://github.com/BVDTRIP/agent-capability-wiki.git"
~~~

Installing optional dependencies does not automatically select a model. Inspect providers with <code>capwiki providers</code>, configure the instance, then run <code>capwiki sync</code>.

For privacy-sensitive usage, keep providers local and review both <code>[semantic]</code> and <code>[enrichment]</code> before enabling a remote endpoint. Feedback logging can be disabled with <code>telemetry_enabled = false</code> in the instance configuration.

## Quickstart

**Requirements:** Python 3.11+ and [uv](https://docs.astral.sh/uv/). PyPI publication is pending.

~~~bash
uv tool install git+https://github.com/BVDTRIP/agent-capability-wiki.git
~~~

Preview setup before writing configuration:

~~~bash
capwiki setup --plan
capwiki setup
~~~

For non-interactive setup, review the plan for the intended client first:

~~~bash
capwiki setup --plan --client codex --json
capwiki setup --client codex --accept-detected-sources --apply --mode manual
~~~

Setup defaults to manual discovery. Codex and Antigravity can opt in to Assist:

~~~bash
capwiki setup --mode assist
capwiki integrate codex --mode assist
capwiki integrate codex --mode manual --apply
~~~

Preview integration changes before applying them. Assist injects short routing guidance for relevant technical tasks, not skill bodies. Actual host dispatch and tool use require native verification. Other clients remain manual in setup. Neither mode changes native skill visibility.

Alternatively, initialize an instance and inspect its state:

~~~bash
capwiki init --yes
capwiki paths
capwiki doctor
~~~

Initialization detects supported runtimes, discovers source directories and creates an instance configuration and index. Review discovered sources and exclusions in the instance's <code>config.toml</code> before using private material. Existing saved source selections are respected.

### Search by task

~~~bash
capwiki search "accessibility keyboard navigation aria" --client codex
capwiki search "test driven development code review" --scope plan
capwiki search "debug failing integration tests" --client codex --json
~~~

Explicit requests and exclusions can be supplied with repeatable <code>--requested</code> and <code>--excluded</code> options. Results depend on capabilities available in the instance; an empty result is valid.

### Open the local dashboard

~~~bash
capwiki ui --port 8765
~~~

Open [http://127.0.0.1:8765](http://127.0.0.1:8765) to inspect search, inventory, integrations, memory and diagnostics. The dashboard binds to loopback and protects API requests with a session token. It is separate from the embedded MCP interface.

## Connect your agent

CapWiki exposes a Model Context Protocol (MCP) server so agents can discover and read skills as needed.

~~~bash
capwiki integrate codex
capwiki integrate codex --apply
~~~

Replace <code>codex</code> with the adapter identifier for your runtime. Restart or reload the client as required and confirm the server appears in its tool inventory.

To remove an owned integration, preview first:

~~~bash
capwiki integrate codex --uninstall
capwiki integrate codex --uninstall --apply
~~~

The installer maintains backups and ownership information. It can refuse to modify unrecognized or externally edited entries rather than taking ownership automatically. A successful command invocation alone is not proof of client activation.

### Runtime compatibility

| Runtime | Adapter | Verification tier |
| --- | --- | --- |
| Codex | <code>codex</code> | Verified local |
| Antigravity | <code>antigravity</code> | Verified local |
| Gemini CLI | <code>gemini_cli</code> | Verified local |
| Cursor | <code>cursor</code> | Verified local |
| Claude Code | <code>claude_code</code> | Documented schema |
| OpenCode | <code>opencode</code> | Documented schema |

These tiers are declared by the [runtime adapters](src/capwiki/adapters/runtimes.py); they do not imply full native end-to-end coverage. Embedded UI and hook activation depend on the host. See the [verification ledger](docs/plans/release-readiness-matrix.md) for evidence and remaining gaps.

### MCP tool contract

| Tool | Purpose |
| --- | --- |
| <code>search_skills</code> | Discover relevant capabilities using concise technical keywords and optional <code>context</code> for stack or domain. |
| <code>read_skill</code> | Load a selected skill using its identifier; prefer the returned canonical ID. |
| <code>read_skill_resource</code> | Read a resource belonging to a resolved skill. |
| <code>record_skill_feedback</code> | Report actual usage or supported outcomes, with the original query and content digest when available. |

The server also exposes the embedded Skill Discovery resource at <code>ui://capability-wiki/app.html</code>.

Example tool input (not a shell command):

~~~json
{
  "query": "python regression tests dependency isolation",
  "scope": "task",
  "client": "codex"
}
~~~

Use <code>scope: "task"</code> for compact recommendations (three by default) and <code>scope: "plan"</code> for broader discovery (five by default, with workflow information when available).

## Architecture

~~~mermaid
flowchart TD
    A["Authorized skill sources and catalogs"] --> B["Registry and canonical inventory"]
    B --> C["Capability Wiki and WikiIndex"]
    B --> D["Skill graph and semantic overlay"]
    C --> E["Structured discovery router"]
    D --> E
    F["Validated vector retrieval"] --> E
    G["Skill memory and usage ledger"] --> E
    E --> H["CLI"]
    E --> I["MCP server / Skill Discovery UI"]
    E --> J["Local dashboard"]
    I --> K["Read selected skill / report feedback"]
    K --> G
    L["Document ingestion"] --> M["LLM Wiki / Obsidian vault"]
~~~

The engine is shared across interfaces; presentation schemas differ. The portable package preserves and extends the original Registry, WikiIndex, routing and feedback components.

### Your instance, your data

The repository contains the engine, adapters, tests and bundled assets. Personal knowledge, indices, logs and configuration belong to a separate instance, selected through the OS user-data directory, <code>CAPWIKI_INSTANCE</code>, or the CLI's <code>--instance</code> option.

| Instance path | Purpose |
| --- | --- |
| <code>config.toml</code> | Source policy, exclusions, provider and other settings |
| <code>wiki/</code> | Markdown capabilities and knowledge |
| <code>raw/</code> | Ingested source objects |
| <code>data/</code> | SQLite indices and graph/overlay artifacts |
| <code>memory/</code>, <code>output/</code> | Feedback and lifecycle artifacts, including compatibility data |
| <code>backups/</code> | Backup archives and integration ownership information |

## Everyday commands

| Command | Purpose |
| --- | --- |
| <code>capwiki sync</code> | Refresh capabilities, wiki and indices |
| <code>capwiki search "task keywords"</code> | Discover skills |
| <code>capwiki query-library "testing" --top 5</code> | Search synchronized catalogs |
| <code>capwiki graph query "testing"</code> | Query an available Graphify graph |
| <code>capwiki wiki ingest &lt;file&gt;</code> | Ingest a source document |
| <code>capwiki wiki query "topic"</code> | Search the LLM Wiki |
| <code>capwiki memory stats</code> | Inspect memory event counts |
| <code>capwiki doctor</code> | Inspect health and diagnostics |
| <code>capwiki lint</code> | Check wiki links |
| <code>capwiki backup</code> | Create and verify a backup |

Run <code>capwiki --help</code> and <code>capwiki &lt;command&gt; --help</code> for the actual CLI options. Review diagnostics, backup contents and restore behavior before migrating an existing instance.

## Context-aware discovery

The original verified WikiIndex remains the authority for skill identity and availability. A deterministic contextual reranker expands Italian/English technical terms, considers task domains and demotes unrequested vendor or vertical specialists. An optional stack hint can improve specialist selection without changing explicit requests or exclusions.

Configured source tiers are a discovery prior, not proof that a skill was loaded. Existing retrieval indices are rebuilt from verified source cards when the schema changes. Carbon and graph evidence retain separate provenance and retrieval controls. Optional vector providers remain supported; remote provider consent requirements are unchanged.

Skill Memory recalls relevant usage from the original ledger with revision validation. Simply reading instructions does not count as actual use or increase the usage score.

## CapWiki Companion

The optional desktop console exposes the same routing capabilities through CLI modes:

~~~bash
capwiki companion
capwiki companion route "accessibility aria keyboard" --context "React"
capwiki companion plan "repository architecture audit"
capwiki companion explicit "skill-name"
capwiki companion catalog "database migrations"
capwiki companion graph "schema"
capwiki companion stats
capwiki companion doctor
~~~

The console uses Tk (optional system component); all operations also work as CLI modes. Graph navigation requires a current Graphify graph. Use <code>capwiki companion wiki</code> to open the vault and <code>capwiki companion skills --json</code> to locate the four optional guidance skills: [usage](src/capwiki/assets/skills/capwiki-use/SKILL.md), [diagnostics](src/capwiki/assets/skills/capwiki-diagnostics/SKILL.md), [knowledge](src/capwiki/assets/skills/capwiki-knowledge/SKILL.md) and [memory](src/capwiki/assets/skills/capwiki-memory/SKILL.md).

Copy the folders you want into an authorized runtime skill directory; they are not installed automatically. See the [Companion guide](src/capwiki/assets/companion-guide.md).

## Project status

**Early development — package metadata version 0.1.0.** The repository contains working implementations and automated tests, but it is not presented as a fully validated production release.

CI builds the embedded UI, runs frontend and Python tests, and builds the Python wheel across Windows, macOS and Linux with Python 3.11 and 3.13. A passing CI badge is not evidence of full system parity or production readiness.

Remaining validation includes original-system parity, real host activation, migration and recovery scenarios, live provider verification and consistent end-to-end performance. Consult the evidence ledger for details; some entries describe historical development branches and results.

- [Release readiness and verification ledger](docs/plans/release-readiness-matrix.md)
- [Original-system preservation audit](docs/plans/original-system-preservation-audit.md)
- [Productization architecture and plan](docs/plans/productization-plan.md)

## Development and contributions

See [CONTRIBUTING.md](CONTRIBUTING.md) for setup and testing and [SECURITY.md](SECURITY.md) for vulnerability reporting. Report reproducible problems using synthetic examples; do not attach private skill inventories, API credentials or instance logs containing sensitive data.

[Open an issue](https://github.com/BVDTRIP/agent-capability-wiki/issues) · [View CI](https://github.com/BVDTRIP/agent-capability-wiki/actions)

## License

Apache-2.0 — see [LICENSE](LICENSE). The bundled original LLM Wiki assets retain their [upstream MIT license](src/capwiki/assets/llm-wiki/LICENSE).
