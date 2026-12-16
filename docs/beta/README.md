# Try CapWiki in an isolated sandbox

CapWiki helps coding agents find relevant skills without loading the entire catalog into a prompt.

## Try the routing demo

Use the [36-skill demo](ROUTING-DEMO.md) to see how CapWiki ranks similar skills, handles tasks with no match, and retrieves only the selected instructions. It runs locally on synthetic examples without modifying your agent setup.

## Installation smoke test

This smaller two-skill check only verifies basic installation and search. It is not a benchmark of ranking quality.

Install Python 3.11+ and uv, then clone this repository. Open a shell at its root, including the `docs/beta/fixture/home` folder, and run:

```sh
uv run --locked capwiki --instance .capwiki-beta-instance init --yes --home docs/beta/fixture/home
uv run --locked capwiki --instance .capwiki-beta-instance search "accessibility keyboard navigation aria" --client codex --json
uv run --locked capwiki --instance .capwiki-beta-instance search "PostgreSQL query plans indexes" --client codex --json
uv run --locked capwiki --instance .capwiki-beta-instance search "accessibility keyboard navigation aria" --client codex --excluded aria-audit --json
uv run --locked capwiki --instance .capwiki-beta-instance integrate codex --home docs/beta/fixture/home
```

- Initialization should index **two** skills using the default local hash provider.
- The first result should be `aria-audit` for the accessibility query, and `postgres-index-review` for the database query.
- With `--excluded aria-audit`, that skill should not appear. No confident result is a valid outcome for an out-of-scope search.
- The integration command previews changes only (`dry_run: true`, `applied: false`). Keep `--apply` out of this test. The preview does **not** prove Codex loaded the server.

Use a fresh scratch clone if you repeat the full setup. The only test instance created by this guide is `.capwiki-beta-instance`; your live home and vault are not needed. Do not stage the generated instance in Git.

## Feedback we'd use

Report one scenario per [GitHub issue](https://github.com/BVDTRIP/agent-capability-wiki/issues/new/choose): OS, Python/uv versions, commit, scenario, expected and actual output. If a candidate was wrong, share the sanitized query and the expected and returned skill names. Don't attach raw logs, local config files, personal skill catalogs, credentials or vault contents. Report suspected security issues privately via the [security policy](../../SECURITY.md).

First contribution? Run one scenario on Linux or macOS and contribute a small docs fix if an instruction needs changing. Windows has been tried with the fixture; additional host-specific integration reports are welcome, but not required.
