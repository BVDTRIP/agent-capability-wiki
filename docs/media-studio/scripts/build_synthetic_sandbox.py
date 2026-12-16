"""Build a 100% isolated, zero-PII 1,042-skill synthetic CapWiki demo sandbox."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

SYNTHETIC_SKILLS: list[tuple[str, str, str, list[str], str]] = [
    # (runtime_subdir, slug, description, tags, body)
    (".codex/skills", "a11y-aria-audit", "Audit keyboard navigation, ARIA roles, focus traps, and WCAG 2.2 AA color contrast in React and web UIs.", ["accessibility", "aria", "wcag", "react", "frontend"],
     "# Accessibility & ARIA Audit\n\nVerify WCAG 2.2 AA compliance before shipping UI components.\n\n## Checklist\n1. Verify logical Tab / Shift+Tab order and visible focus rings.\n2. Confirm interactive controls expose accessible names and ARIA states.\n3. Check text contrast >= 4.5:1 and non-text UI contrast >= 3:1.\n4. Run automated axe-core checks on rendered DOM snapshots.\n"),
    (".codex/skills", "playwright-axe-testing", "Run headless Playwright browser tests with axe-core accessibility assertions and trace capture.", ["playwright", "accessibility", "testing", "frontend"],
     "# Playwright Axe Testing\n\nExecute deterministic Playwright UI accessibility checks with trace retention on failure.\n"),
    (".codex/skills", "react-focus-management", "Implement accessible modal focus traps, roving tabindex, and focus restoration in React.", ["react", "focus", "frontend", "accessibility"],
     "# React Focus Management\n\nUse roving tabindex for composite widgets and restore focus to the invoking trigger on dialog close.\n"),
    (".codex/skills", "css-layout-inspector", "Diagnose CSS Grid, Flexbox overflow, stacking contexts, and responsive viewport bugs.", ["css", "layout", "frontend"],
     "# CSS Layout Inspector\n\nInspect bounding boxes, overflow clipping, and z-index stacking contexts across desktop and mobile.\n"),
    (".codex/skills", "vite-bundle-optimizer", "Analyze Rollup/Vite chunks, tree-shaking dead code, and Core Web Vitals asset budgets.", ["vite", "bundle", "performance", "frontend"],
     "# Vite Bundle Optimizer\n\nSplit vendor chunks, eliminate duplicate polyfills, and keep initial JS payloads lean.\n"),
    (".codex/skills", "design-token-linter", "Validate semantic color, spacing, and typography tokens across dark and light themes.", ["design-tokens", "ui", "frontend"],
     "# Design Token Linter\n\nReject raw hex literals outside token sheets and verify dark/light surface contrast pairs.\n"),
    # Databases (with deliberate Postgres vs MySQL homonyms)
    (".codex/skills", "postgres-migration-safety", "Design zero-downtime PostgreSQL schema migrations, lock timeouts, and safe rollback plans with SQLAlchemy or Alembic.", ["postgres", "postgresql", "migration", "rollback", "sqlalchemy", "database"],
     "# PostgreSQL Migration Safety\n\n## Rules\n1. Always set `lock_timeout` and `statement_timeout` before DDL.\n2. Use `CREATE INDEX CONCURRENTLY` outside transactions.\n3. Pair expand-and-contract migrations with verified rollback scripts.\n"),
    (".codex/skills", "mysql-schema-ops", "Manage MySQL InnoDB online DDL, pt-online-schema-change, and binlog replication safety.", ["mysql", "innodb", "migration", "database"],
     "# MySQL Schema Ops\n\nCheck `ALGORITHM=INPLACE` compatibility and monitor replica lag before altering InnoDB tables.\n"),
    (".codex/skills", "sqlite-fts5-indexing", "Build and maintain SQLite FTS5 full-text indices with BM25 ranking and WAL concurrency.", ["sqlite", "fts5", "bm25", "database"],
     "# SQLite FTS5 Indexing\n\nConfigure WAL mode, Porter stemmers, and atomic rebuild transactions for FTS5 virtual tables.\n"),
    (".codex/skills", "redis-cache-invalidation", "Design TTL policies, tag-based cache invalidation, and stampede protection in Redis.", ["redis", "caching", "database"],
     "# Redis Cache Invalidation\n\nUse versioned key prefixes and single-flight locks to avoid cache stampedes.\n"),
    (".codex/skills", "query-plan-profiler", "Interpret EXPLAIN ANALYZE execution plans, sequential scans, and composite index selectivity.", ["sql", "explain", "performance", "database"],
     "# Query Plan Profiler\n\nIdentify high-cost nested loops, missing covering indexes, and stale planner statistics.\n"),
    # Testing & Debugging
    (".codex/skills", "tdd-workflow", "Apply strict red-green-refactor test-driven development before implementing production code.", ["testing", "tdd", "quality"],
     "# TDD Workflow\n\nWrite a minimal failing test first, verify RED, implement minimal passing code, verify GREEN, then refactor.\n"),
    (".codex/skills", "pytest-isolation", "Structure isolated pytest fixtures, temporary directories, and deterministic dependency mocks.", ["pytest", "python", "testing"],
     "# Pytest Isolation\n\nUse `tmp_path`, `monkeypatch`, and isolated environment variables so tests never touch host state.\n"),
    (".codex/skills", "js-heap-profiler", "Capture Chrome DevTools heap snapshots to diagnose detached DOM nodes and JavaScript memory leaks.", ["memory", "heap", "javascript", "debugging"],
     "# JS Heap Profiler\n\nCompare three sequential heap snapshots to isolate retainers holding detached DOM trees.\n"),
    (".codex/skills", "linux-oom-triage", "Investigate Linux kernel OOM killer events, cgroup memory limits, and RSS spikes.", ["linux", "oom", "memory", "ops"],
     "# Linux OOM Triage\n\nInspect `dmesg -T`, `/sys/fs/cgroup/memory.events`, and per-process RSS trends.\n"),
    (".codex/skills", "flaky-test-quarantine", "Detect non-deterministic race conditions, clock drift, and network flakiness in CI test suites.", ["testing", "ci", "flaky", "debugging"],
     "# Flaky Test Quarantine\n\nRun stress repeats with randomized ordering and eliminate wall-clock sleeps.\n"),
    # Security & Auth
    (".gemini/antigravity/skills", "oauth2-pkce-review", "Audit OAuth 2.0 + PKCE authorization flows, state nonces, and token storage security.", ["security", "oauth2", "auth"],
     "# OAuth 2.0 PKCE Review\n\nVerify S256 code challenge enforcement, strict redirect URI matching, and short-lived access tokens.\n"),
    (".gemini/antigravity/skills", "secret-scanning-guard", "Prevent API keys, private paths, and credentials from entering Git commits or CI logs.", ["security", "secrets", "git", "ci"],
     "# Secret Scanning Guard\n\nScan staged diffs for high-entropy tokens, private keys, and local user paths before push.\n"),
    (".gemini/antigravity/skills", "dependency-sbom-audit", "Generate CycloneDX SBOMs and triage transitive CVE vulnerabilities in Python and Node.", ["security", "sbom", "dependencies"],
     "# Dependency SBOM Audit\n\nPin lockfiles, verify checksums, and document accepted advisories with remediation dates.\n"),
    (".gemini/antigravity/skills", "csp-header-hardening", "Configure Content-Security-Policy nonces, SameSite cookies, and strict CORS allowlists.", ["security", "csp", "http", "web"],
     "# CSP Header Hardening\n\nEliminate `unsafe-inline` scripts using per-request cryptographic nonces.\n"),
    # CI / DevOps / Packaging
    (".gemini/antigravity/skills", "ci-release-gate", "Design multi-OS GitHub Actions release pipelines with pinned SHAs and artifact attestation.", ["ci", "github-actions", "release", "testing"],
     "# CI Release Gate\n\nPin third-party actions to full commit SHAs and require cross-platform wheel + UI test checks.\n"),
    (".gemini/antigravity/skills", "docker-multistage-slim", "Build minimal reproducible multi-stage container images with non-root users.", ["docker", "containers", "devops"],
     "# Docker Multi-Stage Slim\n\nSeparate build toolchains from runtime layers and drop unnecessary Linux capabilities.\n"),
    (".gemini/antigravity/skills", "python-wheel-packaging", "Package Python CLI tools with pyproject.toml, uv lockfiles, and clean isolated wheel smoke tests.", ["python", "packaging", "uv", "cli"],
     "# Python Wheel Packaging\n\nVerify `sdist` and `wheel` contents in a clean virtual environment outside the source checkout.\n"),
    (".gemini/antigravity/skills", "rust-cross-packaging", "Configure cross-platform Rust release binaries, target triples, and checksum manifests.", ["rust", "packaging", "release"],
     "# Rust Cross Packaging\n\nBuild reproducible release binaries for Windows, macOS, and Linux with SHA-256 verification.\n"),
    (".gemini/antigravity/skills", "terraform-plan-review", "Audit Terraform state diffs for destructive resource replacements and IAM over-privileging.", ["terraform", "iac", "devops"],
     "# Terraform Plan Review\n\nFlag any unexpected `forces replacement` diffs and require explicit approval for IAM policy widening.\n"),
    # API & Backend
    (".gemini/antigravity/skills", "openapi-contract-diff", "Detect breaking REST API schema changes between OpenAPI 3.1 specifications.", ["api", "openapi", "backend"],
     "# OpenAPI Contract Diff\n\nCompare request/response schemas in CI and block unversioned breaking field removals.\n"),
    (".gemini/antigravity/skills", "graphql-n-plus-one", "Eliminate GraphQL N+1 resolver queries using DataLoader batching and depth limits.", ["graphql", "performance", "backend"],
     "# GraphQL N+1 Prevention\n\nBatch entity fetches per request scope and enforce query complexity ceilings.\n"),
    (".gemini/antigravity/skills", "webhook-idempotency", "Implement HMAC signature verification, replay windows, and idempotency keys for webhooks.", ["webhooks", "backend", "security"],
     "# Webhook Idempotency\n\nVerify raw-body HMAC signatures using constant-time comparison and deduplicate event IDs.\n"),
    (".gemini/antigravity/skills", "grpc-streaming-backpressure", "Handle flow control, deadlines, and cancellation propagation in gRPC services.", ["grpc", "backend", "networking"],
     "# gRPC Streaming Backpressure\n\nPropagate context deadlines across service hops and bound in-flight message queues.\n"),
    (".gemini/antigravity/skills", "structured-logging-otel", "Emit correlated OpenTelemetry traces and structured JSON logs without leaking PII.", ["observability", "opentelemetry", "logging"],
     "# Structured Logging & OpenTelemetry\n\nAttach trace/span IDs to JSON logs and scrub authorization headers at the exporter.\n"),
    # Documentation & Knowledge
    (".gemini/skills", "adr-architecture-writing", "Write concise Architecture Decision Records capturing context, options, trade-offs, and consequences.", ["docs", "architecture", "adr"],
     "# ADR Architecture Writing\n\nDocument one decision per ADR with explicit alternatives considered and reversal criteria.\n"),
    (".gemini/skills", "changelog-conventional", "Generate clean SemVer changelogs from verified commits and merged pull requests.", ["docs", "changelog", "release"],
     "# Conventional Changelog\n\nGroup user-facing changes by Added, Changed, Fixed, and Security with links to PRs.\n"),
    (".gemini/skills", "readme-clarity-audit", "Structure open-source READMEs for 15-second comprehension, quickstart clarity, and honest status.", ["docs", "readme", "open-source"],
     "# README Clarity Audit\n\nLead with the problem solved, verified quickstart commands, and explicit project maturity.\n"),
    (".gemini/skills", "obsidian-vault-linking", "Maintain clean Markdown knowledge vaults with consistent frontmatter and zero broken wikilinks.", ["obsidian", "wiki", "markdown", "docs"],
     "# Obsidian Vault Linking\n\nNormalize frontmatter provenance keys and run automated wikilink integrity checks.\n"),
    (".gemini/skills", "mermaid-diagram-syntax", "Author readable Mermaid flowcharts and sequence diagrams with safe quoted labels.", ["mermaid", "diagrams", "docs"],
     "# Mermaid Diagram Syntax\n\nQuote labels containing punctuation and keep node counts under 14 for mobile readability.\n"),
    # CLI / Agent / Workflow
    (".gemini/skills", "mcp-server-contract", "Design local-first Model Context Protocol servers with strict JSON schemas and stdio safety.", ["mcp", "agents", "protocol"],
     "# MCP Server Contract\n\nKeep stdout strictly reserved for JSON-RPC frames and validate every tool argument against schema.\n"),
    (".gemini/skills", "git-worktree-isolation", "Use isolated Git worktrees for parallel branches without disturbing active developer checkouts.", ["git", "worktree", "workflow"],
     "# Git Worktree Isolation\n\nCreate dedicated linked worktrees per feature branch and verify remote base commits before PRs.\n"),
    (".gemini/skills", "code-review-triage", "Perform structured technical code reviews separating correctness bugs, risks, and style nits.", ["code-review", "quality", "workflow"],
     "# Code Review Triage\n\nPrioritize data integrity, security boundaries, and regression tests over formatting nits.\n"),
    (".gemini/skills", "incident-postmortem", "Write blameless engineering postmortems with timeline evidence and preventive action items.", ["ops", "incident", "docs"],
     "# Incident Postmortem\n\nSeparate observed timeline facts from hypotheses and assign owners to concrete mitigations.\n"),
    (".gemini/skills", "cli-ergonomics-review", "Design predictable CLI flags, `--json` output modes, dry-run previews, and clear exit codes.", ["cli", "ux", "developer-tools"],
     "# CLI Ergonomics Review\n\nDefault destructive actions to dry-run preview and return non-zero exit codes on contract failure.\n"),
    (".gemini/skills", "i18n-string-extraction", "Audit hardcoded UI strings, pluralization rules, and locale fallbacks in web applications.", ["i18n", "frontend", "ux"],
     "# i18n String Extraction\n\nExternalize user-facing labels into typed locale bundles and test RTL/long-string expansion.\n"),
    (".gemini/skills", "benchmark-methodology", "Design reproducible micro-benchmarks with warmup, variance reporting, and hardware disclosure.", ["benchmark", "performance", "testing"],
     "# Benchmark Methodology\n\nReport median, min/max across repeated isolated runs and never extrapolate unmeasured claims.\n"),
]

# Generated synthetic workload: 40 independent technology profiles x 25 operational tasks.
# Retain the original 42 curated examples for the exact discovery demonstration.
TECHNOLOGIES = (
    "ansible", "kafka", "rabbitmq", "nats", "pulsar", "flink", "spark", "hadoop",
    "airflow", "dagster", "prefect", "argo", "nomad", "consul", "vault", "etcd",
    "prometheus", "grafana", "loki", "tempo", "jaeger", "zipkin", "fluent-bit",
    "vector", "opensearch", "clickhouse", "cassandra", "scylla", "couchbase",
    "neo4j", "influxdb", "timescaledb", "minio", "ceph", "glusterfs", "restic",
    "borg", "rclone", "syncthing", "traefik",
)
OPERATIONS = {
    "bootstrap": "Document prerequisites, initialize a disposable environment, and verify readiness.",
    "configuration": "Validate configuration syntax, compare defaults, and record effective settings.",
    "upgrade": "Record installed and target versions, review compatibility, and stage a reversible upgrade.",
    "backup": "Create a recoverable snapshot, record its checksum, and validate the recovery procedure.",
    "restore": "Restore into a disposable environment and compare the recovered state with the snapshot.",
    "capacity": "Measure resource consumption under a bounded workload and document headroom.",
    "health": "Check service readiness, dependency reachability, and component status.",
    "observability": "Identify available signals, establish thresholds, and verify alert delivery.",
    "diagnostics": "Collect reproducible symptoms, isolate the failing component, and record evidence.",
    "rotation": "Inventory expiring credentials, stage replacement, and confirm continuity.",
    "retention": "Define lifecycle limits, inspect current usage, and verify expiry on disposable data.",
    "isolation": "Separate service instances and validate boundaries with synthetic workloads.",
    "recovery": "Simulate a bounded failure and verify the documented recovery sequence.",
    "compatibility": "Compare supported versions and check interoperability in a disposable environment.",
    "deployment": "Prepare a staged rollout, validate readiness, and document a reversal procedure.",
    "inventory": "Enumerate configured components and reconcile them with the intended topology.",
    "provisioning": "Declare required resources, validate the proposed changes, and confirm resulting state.",
    "decommission": "Inventory dependencies, preserve required artifacts, and remove disposable resources safely.",
    "quota": "Inspect resource limits, exercise boundary cases, and document expected rejection behavior.",
    "resilience": "Exercise controlled failure scenarios and verify continued service or graceful degradation.",
    "baseline": "Record a reproducible operating baseline and compare later measurements.",
    "transport": "Inspect connection settings, verify reachability, and document protocol compatibility.",
    "permissions": "Inventory effective privileges, identify unnecessary grants, and verify intended access.",
    "integrity": "Check stored artifact consistency and verify recovery from a known-good reference.",
    "maintenance": "Prepare a maintenance checklist, check prerequisites, and verify service restoration.",
}
for tech_index, tech in enumerate(TECHNOLOGIES):
    subdir = (".codex/skills", ".gemini/antigravity/skills", ".gemini/skills")[tech_index % 3]
    for operation, procedure in OPERATIONS.items():
        slug = f"{tech}-{operation}"
        title = f"{tech} {operation}"
        SYNTHETIC_SKILLS.append((subdir, slug, f"Operational {operation} procedure for {tech}.",
            [tech, operation], f"# {title}\\n\\nSynthetic demonstration procedure for {tech}.\\n\\n{procedure}\\n".replace("\\n", "\n")))
assert len(SYNTHETIC_SKILLS) == 1042
assert len({row[1] for row in SYNTHETIC_SKILLS}) == 1042


def sanitize_display_text(text: str, sandbox_root: Path) -> str:
    """Replace host-specific sandbox root paths with clean portable demo paths."""
    root_str = str(sandbox_root.resolve())
    variants = [
        root_str,
        root_str.replace("\\", "/"),
        root_str.replace("\\", "\\\\"),
    ]
    out = text
    for variant in variants:
        out = out.replace(variant, "~/capwiki-demo")
    out = re.sub(r"~/capwiki-demo[\\/]+", "~/capwiki-demo/", out)
    # Normalize any remaining Windows backslashes inside ~/capwiki-demo paths
    out = re.sub(
        r"~/capwiki-demo[^\s\"'`,}\]]+",
        lambda m: m.group(0).replace("\\", "/"),
        out,
    )
    return out


def _run_capwiki(args: list[str], *, instance_dir: Path, home_dir: Path) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    env.update(
        {
            "CAPWIKI_INSTANCE": str(instance_dir),
            "HOME": str(home_dir),
            "USERPROFILE": str(home_dir),
            "PYTHONIOENCODING": "utf-8",
            "PYTHONDONTWRITEBYTECODE": "1",
        }
    )
    return subprocess.run(
        [sys.executable, "-B", "-m", "capwiki.cli.main", "--instance", str(instance_dir), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
        timeout=90,
        check=False,
    )


def build_sandbox(sandbox_root: Path) -> dict:
    """Create a fresh isolated synthetic home + CapWiki instance and index all 1,042 skills."""
    sandbox_root = sandbox_root.resolve()
    if sandbox_root.exists() and any(sandbox_root.iterdir()):
        raise FileExistsError(f"Refusing to overwrite a non-empty sandbox: {sandbox_root}")
    home_dir = sandbox_root / "home"
    instance_dir = sandbox_root / "instance"
    docs_dir = sandbox_root / "docs"
    home_dir.mkdir(parents=True, exist_ok=True)
    docs_dir.mkdir(parents=True, exist_ok=True)

    # Create minimal runtime markers so runtime detection sees Codex, Antigravity, Cursor
    (home_dir / ".codex").mkdir(parents=True, exist_ok=True)
    (home_dir / ".codex" / "config.toml").write_text("# Synthetic Codex config\n", encoding="utf-8")
    (home_dir / ".gemini" / "antigravity").mkdir(parents=True, exist_ok=True)
    (home_dir / ".gemini" / "antigravity" / "mcp_config.json").write_text('{"mcpServers":{}}\n', encoding="utf-8")
    (home_dir / ".cursor").mkdir(parents=True, exist_ok=True)
    (home_dir / ".cursor" / "mcp.json").write_text('{"mcpServers":{}}\n', encoding="utf-8")

    # Write all 1,042 synthetic skills
    for subdir, slug, desc, tags, body in SYNTHETIC_SKILLS:
        skill_dir = home_dir / subdir / slug
        skill_dir.mkdir(parents=True, exist_ok=True)
        frontmatter = (
            f"---\n"
            f"name: {slug}\n"
            f"description: \"{desc}\"\n"
            f"tags: [{', '.join(tags)}]\n"
            f"---\n\n"
            f"{body}"
        )
        (skill_dir / "SKILL.md").write_text(frontmatter, encoding="utf-8")

    # Write a synthetic architecture note for wiki ingest demo
    adr_path = docs_dir / "adr-routing-notes.md"
    adr_path.write_text(
        "# ADR-014: Local-First Capability Routing\n\n"
        "## Context\n"
        "AI agents operate across heterogeneous skill directories. Loading all SKILL.md bodies upfront\n"
        "introduces unrelated instructions into the active context window.\n\n"
        "## Decision\n"
        "Index authorized capability metadata locally in CapWiki, return top-k ranked candidates with\n"
        "canonical IDs and SHA-256 digests, and load full instructions only when selected.\n",
        encoding="utf-8",
    )

    # Initialize CapWiki instance strictly against synthetic home
    init_proc = _run_capwiki(["init", "--yes", "--home", str(home_dir)], instance_dir=instance_dir, home_dir=home_dir)
    if init_proc.returncode != 0:
        raise RuntimeError(f"capwiki init failed: {init_proc.stderr or init_proc.stdout}")

    doc_proc = _run_capwiki(["doctor", "--home", str(home_dir)], instance_dir=instance_dir, home_dir=home_dir)
    doctor_data = json.loads(doc_proc.stdout) if doc_proc.returncode == 0 else {}

    wiki_cards = sorted(p.stem for p in (instance_dir / "wiki" / "entities" / "capabilities").glob("*.md"))
    manifest = {
        "sandbox_root": "~/capwiki-demo",
        "skills_created": len(SYNTHETIC_SKILLS),
        "skills_indexed": len(wiki_cards),
        "init_stdout": sanitize_display_text(init_proc.stdout.strip(), sandbox_root),
        "doctor_ok": doc_proc.returncode == 0 and bool(doctor_data),
        "sample_skills": wiki_cards[:12],
        "graphify_exists": (instance_dir / "data" / "graphify-out" / "graph.json").is_file(),
    }
    return manifest


if __name__ == "__main__":
    root = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("media-build/sandbox")
    print(json.dumps(build_sandbox(root), indent=2))
