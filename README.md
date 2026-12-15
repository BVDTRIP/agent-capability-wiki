# CapWiki (`agent-capability-wiki`)

Universal capability discovery, Obsidian-compatible knowledge wiki, hybrid lexical/semantic retrieval, evolved skill memory, and MCP server for AI coding agents.

## Installation

Install directly from GitHub via `uv`:

```bash
uv tool install git+https://github.com/BVDTRIP/agent-capability-wiki.git
```

With optional local ONNX embeddings (`fastembed` + `numpy`):

```bash
uv tool install "capwiki[semantic] @ git+https://github.com/BVDTRIP/agent-capability-wiki.git"
```

*(PyPI publication for `capwiki` is pending.)*

## Quickstart

```bash
capwiki init --yes
capwiki doctor
capwiki ui --port 8765
```

To register the MCP server non-destructively (creates a SHA-256 backup of existing config):

```bash
capwiki integrate antigravity --dry-run
capwiki integrate antigravity --apply
```

Uninstall an integration without touching other servers:

```bash
capwiki integrate antigravity --uninstall --apply
```

## Architecture

- **Universal Engine (`capwiki.core`, `capwiki.semantic`, `capwiki.memory`, `capwiki.obsidian`, `capwiki.adapters`):** Reusable discovery, FTS5/BM25 + vector hybrid retrieval, lifecycle memory, Obsidian vault/Bases/linting/backup, and multi-runtime adapters.
- **User Instance (`CAPWIKI_INSTANCE` or OS data dir):** Isolated `config.toml`, `wiki/`, `data/*.sqlite`, `memory/*.jsonl`, `backups/`, and `raw/`. Never shared across repositories.
- **MCP & UI:** `capwiki-mcp` exposes `search_skills`, `read_skill`, `read_skill_resource`, `record_skill_feedback`, and `ui://capability-wiki/app.html` (Astryx MCP App). `capwiki ui` serves a localhost-only (`127.0.0.1`) dashboard authenticated via per-session `X-CapWiki-Token`.

## Runtime Compatibility

| Runtime | Verification Tier | MCP Config |
|---|---|---|
| Antigravity | Verified local | `~/.gemini/config/mcp_config.json` |
| Codex | Verified local | `~/.codex/config.toml` |
| Gemini CLI | Verified local | `~/.gemini/settings.json` |
| Cursor | Verified local | `~/.cursor/mcp.json` |
| Claude Code | Documented schema | `~/.claude.json` |
| OpenCode | Documented schema | `~/.config/opencode/opencode.json` |

## Semantic Providers

1. `lexical_only`: Zero-dependency SQLite FTS5/BM25 offline mode (default; clearly reported as `degraded_lexical` when hybrid is requested without an active embedder).
2. `local_fastembed`: Local ONNX embeddings via `fastembed` (no external account).
3. `ollama`: Local Ollama `/api/embeddings` endpoint (`http://127.0.0.1:11434`).
4. `openai_compat`: Remote OpenAI-compatible endpoint; requires `remote_consent_granted = true` and an API key environment variable.

## License

Apache-2.0 — see [LICENSE](LICENSE).
