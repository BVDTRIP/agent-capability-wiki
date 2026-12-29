import json
import os
import sqlite3
from contextlib import closing
import tempfile
import time
from pathlib import Path

from capwiki.config.paths import InstancePaths
from capwiki.config.settings import CapWikiConfig
from capwiki.core.registry import Registry
from capwiki.core.source_policy import SourcePolicy, absolute_path, is_reparse_point

home = Path.home()
ROOTS = [
    ("shared_warm", home / ".agents/skills"),
    ("codex_warm", home / ".codex/skills"),
    ("antigravity_warm", home / ".gemini/config/skills"),
    ("antigravity_plugins", home / ".gemini/config/plugins"),
    ("antigravity_active", home / ".gemini/antigravity/skills"),
    ("antigravity_builtin", home / ".gemini/antigravity/builtin/skills"),
    ("opencode_warm", home / ".config/opencode/skills"),
    ("claude_code_warm", home / ".claude/skills"),
    ("cold", home / ".agents/cold-skills"),
    ("cold_mirror", home / ".agents/antigravity-catalog/_cold"),
    ("plugin_cache", home / ".codex/plugins/cache"),
]

OTHER_RUNTIME_ROOTS = [
    ("codex_warm", home / ".codex/skills"),
    ("opencode_warm", home / ".config/opencode/skills"),
    ("claude_code_warm", home / ".claude/skills"),
    ("plugin_cache", home / ".codex/plugins/cache"),
]

_OTHER_RUNTIME_CLIENTS = frozenset({"codex", "opencode", "claude-code", "locally-uncensored"})


def should_include_other_runtimes(client: str | None) -> bool:
    if not client:
        return False
    norm = str(client).strip().lower().replace("_", "-")
    return norm in _OTHER_RUNTIME_CLIENTS

CATALOGS = [
    ("cold_index", home / ".agents/cold-skills/INDEX.md"),
    ("awesome_index", home / ".agents/cold-skills/AWESOME_INDEX.md"),
]


def refresh(registry, *, roots=None, catalogs=None, policy=None, strict=False):
    started = time.perf_counter()
    roots = list(ROOTS if roots is None else roots)
    catalogs = list(CATALOGS if catalogs is None else catalogs)
    # One publication transaction, even if catalog ingestion fails after scanning.
    with registry.db:
        registry.db.execute("BEGIN IMMEDIATE")
        registry.scan(roots, strict=strict, policy=policy, transaction=False)
        catalog_summary = registry.ingest_catalogs(
            catalogs, policy=policy, strict=strict, transaction=False
        )
    return {
        "seconds": round(time.perf_counter() - started, 3),
        "counts": registry.counts(),
        "distinct_names": registry.db.execute("SELECT COUNT(DISTINCT key) FROM skills").fetchone()[0],
        "diagnostics": len(registry.errors),
        "diagnostic_causes": registry.diagnostic_summary(),
        "catalogs": catalog_summary,
        "reused": registry.reused,
    }


def compute_fingerprint(roots=ROOTS, catalogs=CATALOGS):
    """Fast deterministic fingerprint of skill roots and catalog files for automatic refresh detection."""
    fp = {"roots": {}, "catalogs": {}, "source_rules": 1}
    for label, root in roots:
        p = Path(root)
        try:
            st = p.stat()
            fp["roots"][label] = [st.st_mtime_ns, len(list(p.iterdir())) if p.is_dir() else -1]
        except OSError:
            fp["roots"][label] = None
    for label, cat in catalogs:
        p = Path(cat)
        try:
            st = p.stat()
            fp["catalogs"][label] = [st.st_mtime_ns, st.st_size]
        except OSError:
            fp["catalogs"][label] = None
    return fp


def _source_label(source):
    # Preserve the original namespace/tier conventions for runtime adapters.
    known = {label for label, _ in ROOTS}
    if source.name in known:
        return source.name
    if source.tier == "cold":
        return "cold"
    if source.client == "codex" and source.tier == "plugin":
        return "plugin_cache"
    return {
        "antigravity_0": "antigravity_warm",
        "antigravity_1": "antigravity_active",
        "antigravity_2": "antigravity_builtin",
        "codex_skills": "codex_warm",
        "opencode_0": "opencode_warm",
        "claude_code_0": "claude_code_warm",
        "claude_code_skills": "claude_code_warm",
    }.get(source.name, source.name)


def configured_sources(vault, *, config=None):
    """Return original scanner inputs under the instance's explicit authorization."""
    cfg = config if config is not None else CapWikiConfig.load(Path(vault) / "config.toml")
    skill_sources = [source for source in cfg.sources if source.tier != "catalog"]
    policy = SourcePolicy(skill_sources, cfg.exclusions, allow_authorized_links=True)
    roots = [(_source_label(source), absolute_path(source.path))
             for source in skill_sources if source.enabled]
    catalog_policy = SourcePolicy(cfg.sources, cfg.exclusions)
    catalogs = []
    for source in cfg.sources:
        if source.tier != "catalog" or not source.enabled:
            continue
        path = absolute_path(source.path)
        if catalog_policy.matching_root(path) is None:
            continue
        if not path.is_file() or is_reparse_point(path) or path.resolve(strict=True) != path:
            raise OSError("configured catalog unavailable or redirected")
        catalogs.append((source.name, path))
    return roots, catalogs, policy


def saved_source_states(vault):
    path = InstancePaths(Path(vault)).retrieval_db
    if not path.is_file():
        return {}
    with closing(sqlite3.connect(path)) as db:
        try:
            return dict(db.execute("SELECT root, state FROM source_scan_state"))
        except sqlite3.OperationalError as exc:
            if "no such table" not in str(exc):
                raise
            return {}


def open_inventory(vault, *, config=None):
    """Open the original inventory with live instance policy, including empty policy."""
    vault = Path(vault)
    policy = None
    if config is not None or (vault / "config.toml").is_file():
        cfg = config if config is not None else CapWikiConfig.load(vault / "config.toml")
        policy = SourcePolicy([s for s in cfg.sources if s.tier != "catalog"],
                              cfg.exclusions, allow_authorized_links=True)
        policy.source_states = saved_source_states(vault)
    return Registry(vault / "output/inventory.sqlite", policy=policy)


def _write_fingerprint(path, value):
    fd, name = tempfile.mkstemp(prefix=".inventory-", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as file:
            json.dump(value, file, indent=2)
        os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)


def ensure_fresh_inventory(vault, *, roots=None, catalogs=None, force=False, config=None):
    """Refresh the original Registry, using instance authorization when configured."""
    vault = Path(vault)
    configured = config is not None or (vault / "config.toml").is_file()
    policy = None
    explicit = roots is not None or catalogs is not None
    if configured:
        allowed_roots, allowed_catalogs, policy = configured_sources(vault, config=config)
        # Explicit selections cannot widen persisted authorization.
        def select(allowed, requested):
            if requested is None:
                return allowed
            requested = {(label, absolute_path(path)) for label, path in requested}
            if not requested.issubset(set(allowed)):
                raise ValueError("scan selection outside configured authorization")
            return [entry for entry in allowed if entry in requested]
        roots = select(allowed_roots, roots)
        catalogs = select(allowed_catalogs, catalogs)
    else:
        roots = list(ROOTS if roots is None else roots)
        catalogs = list(CATALOGS if catalogs is None else catalogs)

    output = vault / "output"
    output.mkdir(parents=True, exist_ok=True)
    db_path = output / "inventory.sqlite"
    fp_path = output / "inventory-fingerprint.json"
    current_fp = compute_fingerprint(roots, catalogs)
    previous_fp = None
    if fp_path.is_file():
        try:
            previous_fp = json.loads(fp_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            pass
    # The old root fingerprint misses nested file edits. For configured instances
    # reuse Registry's per-file incremental cache, not a second scanner.
    needs_refresh = configured or explicit or force or not db_path.is_file() or current_fp != previous_fp
    if not needs_refresh:
        return {"refreshed": False, "reason": "up_to_date"}
    registry = Registry(db_path, policy=policy)
    try:
        stats = refresh(registry, roots=roots, catalogs=catalogs, policy=policy, strict=configured)
        _write_fingerprint(fp_path, current_fp)
        return {"refreshed": True, "reason": "configured_refresh" if configured else (
            "fingerprint_changed" if previous_fp else "initial_build"), **stats}
    finally:
        registry.close()


if __name__ == "__main__":
    print(json.dumps(ensure_fresh_inventory(InstancePaths.resolve().root, force=True), indent=2))
