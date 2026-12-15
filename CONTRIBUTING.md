# Contributing to CapWiki

## Development Setup

```bash
uv sync --locked --extra dev
cd ui && npm ci && npm run build && cd ..
uv run --no-sync pytest -q
```

## Guidelines

- Keep all user-specific paths, inventories, and credentials out of source files, tests, fixtures, and documentation.
- Use `tmp_path` synthetic fixtures for all tests.
- Run `uv run --no-sync pytest -q` and `uv run ruff check src/ tests/` before opening a pull request.

## Pull requests

Use a feature or fix branch and open a PR against main. All required checks must pass against the current base branch. Report vulnerabilities privately as described in [SECURITY.md](SECURITY.md).
