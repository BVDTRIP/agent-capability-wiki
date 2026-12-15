# Contributing to CapWiki

## Development Setup

```bash
uv sync --all-extras
cd ui && npm ci && npm run build && cd ..
uv run pytest -q
```

## Guidelines

- Keep all user-specific paths, inventories, and credentials out of source files, tests, fixtures, and documentation.
- Use `tmp_path` synthetic fixtures for all tests.
- Run `uv run pytest -q` and `uv run ruff check src/ tests/` before opening a pull request.
