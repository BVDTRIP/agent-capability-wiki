<div align="center">

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/readme-assets/hero-dark.svg">
  <source media="(prefers-color-scheme: light)" srcset="docs/readme-assets/hero-light.svg">
  <img src="docs/readme-assets/hero-light.svg" alt="CapWiki: a task and registry connect to discovery, skills and feedback." width="1200">
</picture>

# CapWiki

**Find the right skill for the task. Give your AI agents a shared capability layer.**

Local-first skill discovery, structured routing, an Obsidian-compatible knowledge wiki, and feedback-driven memory for AI coding agents.

[![CI](https://github.com/BVDTRIP/agent-capability-wiki/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/BVDTRIP/agent-capability-wiki/actions/workflows/ci.yml)
[![Python](https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white)](pyproject.toml)
[![License](https://img.shields.io/badge/License-Apache--2.0-blue)](LICENSE)
[![Stage](https://img.shields.io/badge/Stage-early%20development-orange)](#project-status)

**[Quickstart](#quickstart)** · [Beta test](docs/beta/README.md) · [Capabilities](#what-it-includes) · [Agent integration](#connect-your-agent) · [Architecture](#architecture) · [Commands](#everyday-commands) · [Project status](#project-status)

</div>

## Video walkthroughs

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/readme-assets/demos/showcase-poster-dark.png">
  <img src="docs/readme-assets/demos/showcase-poster-light.png" alt="CapWiki product showcase" width="100%">
</picture>

![Animated CapWiki teaser](docs/readme-assets/demos/showcase-preview.webp)

Recorded demonstrations use an isolated synthetic catalog of 1,042 indexed skills, not a bundled skill library.
The larger catalog also exposed a known out-of-domain ranking limitation: review candidates before loading them.

| Walkthrough | Preview |
| --- | --- |
| Quick start | [![Quick start](docs/readme-assets/demos/01-quick-start.webp)](docs/readme-assets/demos/01-quick-start.webp) |
| Skill discovery | [![Skill discovery](docs/readme-assets/demos/02-skill-discovery.webp)](docs/readme-assets/demos/02-skill-discovery.webp) |
| Agent integration | [![Agent integration](docs/readme-assets/demos/03-agent-integration.webp)](docs/readme-assets/demos/03-agent-integration.webp) |
| Graph navigation | [![Graph navigation](docs/readme-assets/demos/04-graph-navigation.webp)](docs/readme-assets/demos/04-graph-navigation.webp) |
| Capability Wiki | [![Capability Wiki](docs/readme-assets/demos/05-capability-wiki.webp)](docs/readme-assets/demos/05-capability-wiki.webp) |
| Skill memory | [![Skill memory](docs/readme-assets/demos/06-skill-memory.webp)](docs/readme-assets/demos/06-skill-memory.webp) |
| Discovery Assist | [![Discovery Assist](docs/readme-assets/demos/07-discovery-assist.webp)](docs/readme-assets/demos/07-discovery-assist.webp) |
| Dashboard | [![Dashboard](docs/readme-assets/demos/08-dashboard.webp)](docs/readme-assets/demos/08-dashboard.webp) |

[GIF fallback](docs/readme-assets/demos/showcase-preview.gif) · [Media studio](docs/media-studio/README.md)

## Quickstart

**Requirements:** Python 3.11 or newer and [uv](https://docs.astral.sh/uv/). Install from GitHub; PyPI publication is pending.

```bash
uv tool install git+https://github.com/BVDTRIP/agent-capability-wiki.git
```

Preview setup and select a detected agent. No configuration is written by the preview.

```bash
capwiki setup --plan
capwiki setup
```

For non-interactive use, review the plan with the intended client first:

```bash
capwiki setup --plan --client codex --json
capwiki setup --client codex --accept-detected-sources --apply --mode manual
```

Setup defaults to manual discovery. Opt in to Assist for Codex or Antigravity using `capwiki setup --mode assist` or preview `capwiki integrate codex --mode assist` before applying with `--apply`. Other clients remain manual in setup. Assist injects short routing guidance for relevant technical tasks, not skill bodies; actual host dispatch and tool use require native verification. Return to manual with `capwiki integrate codex --mode manual --apply`. Neither mode changes native skill visibility. Review source paths, reload the client, approve its native hook trust when required, and verify its tool inventory. Use `capwiki doctor --client codex --json` to check the owned local MCP launch, tool list and bundled UI resource; this is not proof of native host activation.

Alternatively, initialize a new instance and inspect its state:

```bash
capwiki init --yes
capwiki paths
capwiki doctor
```

Initialization detects supported runtimes, discovers source directories and creates an instance configuration and index. Review the discovered sources and exclusions in the instance's `config.toml` before using it with private material. Existing saved source selections are respected.

### Search by task

```bash
capwiki search "accessibility keyboard navigation aria" --client codex
capwiki search "test driven development code review" --scope plan
```

For agent-friendly structured output:

```bash
capwiki search "debug failing integration tests" --client codex --json
```

Explicit requests and exclusions can be supplied with repeatable `--requested` and `--excluded` options. Results depend on the capabilities actually available in your instance; an empty result is valid.

### Explore the dashboard

```bash
capwiki ui --port 8765
```

Open <http://127.0.0.1:8765> to inspect search, inventory, integrations, memory and diagnostics. The dashboard binds to loopback and protects API requests with a session token. It is separate from the embedded MCP interface.

## Why CapWiki?

Installing more skills does not guarantee that an AI agent will discover or use the right one. Skills can be scattered across runtime-specific directories, plugins and catalogs, with overlapping names, different availability and uneven descriptions.

CapWiki indexes authorized capability sources, builds a searchable knowledge layer and helps agents decide which skills to load for a particular task. It is designed to complement your existing agent and skill ecosystem, not replace them.

| Without a shared discovery layer | With CapWiki |
| --- | --- |
| Search skills across different clients manually | Query a synchronized capability inventory |
| Rely on names or long lists of descriptions | Retrieve candidates using lexical, vector and graph-related context |
| Guess which similarly named skill is available | Resolve explicit requests and canonical identities |
| Load instructions before deciding whether they matter | Discover candidates first, read selected skills on demand |
| Lose context about which skills were useful | Record revision-bound feedback for later retrieval |

## What it includes

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/readme-assets/workflow.svg">
  <source media="(prefers-color-scheme: light)" srcset="docs/readme-assets/workflow-light.svg">
  <img src="docs/readme-assets/workflow-light.svg" alt="Conceptual workflow: authorized sources, canonical inventory, discovery, agent skill reading and feedback" width="1200">
</picture>


| Capability | What it does |
| --- | --- |
| **Skill Discovery** | Task- or plan-oriented recommendations, explicit requests, exclusions and abstention when no suitable match is found. |
| **Capability Wiki** | A canonical inventory and generated Markdown knowledge cards, with provenance and source authorization. |
| **Hybrid Retrieval** | Contextual lexical ranking, 12-domain classification, Italian/English expansion, optional vector retrieval and revision-bound memory. |
| **Skill Graph & Query Library** | Explore relationships between capabilities and search synchronized catalogs; Graphify navigation requires a generated graph. |
| **Skill Memory** | Record recommendations, loading and usage feedback separately, with revision-aware bindings. |
| **LLM Wiki & Obsidian** | Document ingestion, native wiki helpers, link diagnostics and instance backup/restore. |
| **MCP & Dashboard** | Structured tool results, an embedded Astryx Skill Discovery interface for compatible hosts, a localhost dashboard, and an optional desktop Companion. |

## Connect your agent

CapWiki provides a Model Context Protocol (MCP) server so agents can discover and read skills as needed. Preview configuration changes before applying them:

```bash
capwiki integrate codex
capwiki integrate codex --apply
```

Replace `codex` with the adapter name for your runtime. Restart or reload the client as required by that client and confirm the server appears in its tool inventory.

To remove an owned integration, preview first:

```bash
capwiki integrate codex --uninstall
capwiki integrate codex --uninstall --apply
```

The installer maintains backups and ownership information. It can refuse to modify unrecognized or externally edited entries rather than taking ownership automatically. Review the returned result; a successful command invocation alone is not proof of client activation.

### Runtime compatibility

| Runtime | Adapter identifier | Adapter verification tier |
| --- | --- | --- |
| Codex | `codex` | Verified local |
| Antigravity | `antigravity` | Verified local |
| Gemini CLI | `gemini_cli` | Verified local |
| Cursor | `cursor` | Verified local |
| Claude Code | `claude_code` | Documented schema |
| OpenCode | `opencode` | Documented schema |

These are the tiers declared by the [runtime adapters](src/capwiki/adapters/runtimes.py), not a claim of full native end-to-end coverage. Embedded UI and hook activation depend on the host. See the [verification ledger](docs/plans/release-readiness-matrix.md) for specific evidence and remaining gaps.

### MCP tool contract

| Tool | Purpose |
| --- | --- |
| `search_skills` | Discover relevant capabilities using concise technical keywords and optional `context` for the stack or domain. |
| `read_skill` | Load a selected skill using its identifier; prefer the returned canonical ID. |
| `read_skill_resource` | Read a resource belonging to a resolved skill. |
| `record_skill_feedback` | Report actual usage or other supported outcomes, with the original query and content digest when available. |

The server also exposes the embedded Skill Discovery resource at `ui://capability-wiki/app.html`.

Example **tool input** for a targeted task (not a shell command):

```json
{
  "query": "python regression tests dependency isolation",
  "scope": "task",
  "client": "codex"
}
```

Use `scope: "task"` for compact recommendations (three by default) and `scope: "plan"` for broader discovery (five by default, with workflow information when available).

## Architecture

```mermaid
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
```

The engine is shared across interfaces; their presentation schemas differ. The portable package preserves and extends the original Registry, WikiIndex, routing and feedback components.

### Your instance, your data

The repository contains the engine, adapters, tests and bundled assets. Personal knowledge, indices, logs and configuration belong to a separate instance, selected through the OS user-data directory, `CAPWIKI_INSTANCE`, or the CLI's `--instance` option.

| Location within the instance | Purpose |
| --- | --- |
| `config.toml` | Source policy, exclusions, provider and other settings |
| `wiki/` | Markdown capabilities and knowledge |
| `raw/` | Ingested source objects |
| `data/` | SQLite indices and graph/overlay artifacts |
| `memory/`, `output/` | Feedback and other lifecycle artifacts, including compatibility data |
| `backups/` | Backup archives and integration ownership information |

## Retrieval providers

A newly initialized instance selects the built-in local hash provider. The configuration model also supports lexical-only operation and optional model-backed embeddings.

| Provider | Where it runs | Notes |
| --- | --- | --- |
| `local_hash` | Local | Built-in deterministic hashed vectors; not a trained semantic model |
| `lexical_only` | Local | SQLite lexical retrieval |
| `local_fastembed` | Local | Optional ONNX model-backed embeddings |
| `ollama` | Configured endpoint | Uses an Ollama embedding service |
| `openai_compat` | Configured endpoint | OpenAI-compatible embedding service; explicit remote consent and credentials required |

Install optional local model dependencies:

```bash
uv tool install "capwiki[semantic] @ git+https://github.com/BVDTRIP/agent-capability-wiki.git"
```

Inspect available providers with `capwiki providers`, select one in `config.toml`, then run `capwiki sync`. Provider availability and retrieval degradation are reported by the engine. Installing the optional dependencies does not automatically select a model.

For privacy-sensitive usage, keep providers local and review both `[semantic]` and `[enrichment]` configuration before enabling a remote endpoint. Feedback logging can be disabled via `telemetry_enabled = false` in the instance configuration.

## Everyday commands

| Command | Purpose |
| --- | --- |
| `capwiki sync` | Refresh capabilities, wiki and indices |
| `capwiki search "task keywords"` | Discover skills |
| `capwiki query-library "testing" --top 5` | Search synchronized catalogs |
| `capwiki graph query "testing"` | Query an available Graphify graph |
| `capwiki wiki ingest <file>` | Ingest a source document |
| `capwiki wiki query "topic"` | Search the LLM Wiki |
| `capwiki memory stats` | Inspect memory event counts |
| `capwiki doctor` | Inspect health and diagnostics |
| `capwiki lint` | Check wiki links |
| `capwiki backup` | Create and verify a backup |

Run `capwiki --help` and `capwiki <command> --help` for the actual CLI options. Review diagnostics, backup contents and restore behavior before migrating an existing instance.

## Context-aware discovery

The original verified WikiIndex remains the authority for skill identity and availability.
The deterministic contextual reranker expands Italian/English technical terms, considers
the task domain and demotes unrequested vendor or vertical specialists. An optional
stack hint can improve specialist selection without changing explicit requests or exclusions.
Configured source tiers are a discovery prior, not proof that a skill was loaded.

~~~bash
capwiki search "packaging installer cross-platform distribution" --context "Rust Makepad" --json
capwiki read-skill "skill-name" --client codex
~~~

Existing retrieval indices are rebuilt from their verified source cards when the schema changes.
Carbon and graph evidence retain their separate provenance and retrieval controls. Optional
vector providers remain supported; remote provider consent requirements are unchanged.

Skill Memory recalls relevant usage from the original ledger with revision validation.
Simply reading instructions does not count as actual use or increase the usage score.

## CapWiki Companion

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

The desktop console uses Tk (optional system component); all operations also work as CLI modes.
Graph navigation requires a current Graphify graph. Use `capwiki companion wiki` to open the
vault and `capwiki companion skills --json` to locate the four optional guidance skills:
[usage](src/capwiki/assets/skills/capwiki-use/SKILL.md),
[diagnostics](src/capwiki/assets/skills/capwiki-diagnostics/SKILL.md),
[knowledge](src/capwiki/assets/skills/capwiki-knowledge/SKILL.md), and
[memory](src/capwiki/assets/skills/capwiki-memory/SKILL.md).
Copy the folders you want into an authorized runtime skill directory; they are not installed
automatically. See the [Companion guide](src/capwiki/assets/companion-guide.md).

## Project status

**Early development — version 0.1.0 in the package metadata.** The current repository includes working implementations and automated tests, but it is not presented as a fully validated production release.

CI builds the embedded UI, runs frontend and Python tests, and builds the Python wheel across Windows, macOS and Linux with Python 3.11 and 3.13. The badge reports the current workflow state; passing CI is not evidence of full system parity or production readiness.

Remaining validation includes original-system parity, real host activation, migration and recovery scenarios, live provider verification, and consistent end-to-end performance. Consult the evidence ledger for details; some entries describe historical development branches and results.

- [Release readiness and verification ledger](docs/plans/release-readiness-matrix.md)
- [Original-system preservation audit](docs/plans/original-system-preservation-audit.md)
- [Productization architecture and plan](docs/plans/productization-plan.md)

## Development and contributions

See [CONTRIBUTING.md](CONTRIBUTING.md) for setup and testing, and [SECURITY.md](SECURITY.md) for vulnerability reporting. Report reproducible problems using synthetic examples; do not attach private skill inventories, API credentials or instance logs containing sensitive data.

[Open an issue](https://github.com/BVDTRIP/agent-capability-wiki/issues) · [View CI](https://github.com/BVDTRIP/agent-capability-wiki/actions)

## License

Apache-2.0 — see [LICENSE](LICENSE). The bundled original LLM Wiki assets retain their [upstream MIT license](src/capwiki/assets/llm-wiki/LICENSE).
