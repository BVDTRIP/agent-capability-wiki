import json
import time
from pathlib import Path

from capwiki.core.registry import Registry

home = Path.home()
ROOTS = [
    ("shared_warm", home / ".agents/skills"),
    ("codex_warm", home / ".codex/skills"),
    ("antigravity_warm", home / ".gemini/config/skills"),
    ("antigravity_plugins", home / ".gemini/config/plugins"),
    ("antigravity_active", home / ".gemini/antigravity/skills"),
    ("antigravity_builtin", home / ".gemini/antigravity/builtin/skills"),
    ("opencode_warm", home / ".config/opencode/skills"),
    ("cold", home / ".agents/cold-skills"),
    ("cold_mirror", home / ".agents/antigravity-catalog/_cold"),
    ("plugin_cache", home / ".codex/plugins/cache"),
]

CATALOGS = [
    ("cold_index", home / ".agents/cold-skills/INDEX.md"),
    ("awesome_index", home / ".agents/cold-skills/AWESOME_INDEX.md"),
]


def refresh(registry):
    started = time.perf_counter()
    registry.scan(ROOTS)
    catalog_summary = registry.ingest_catalogs(CATALOGS)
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
    fp = {"roots": {}, "catalogs": {}}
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


def ensure_fresh_inventory(vault, *, roots=ROOTS, catalogs=CATALOGS, force=False):
    """Automatically refresh inventory.sqlite when missing or when roots/catalogs changed."""
    output = Path(vault) / "output"
    output.mkdir(parents=True, exist_ok=True)
    db_path = output / "inventory.sqlite"
    fp_path = output / "inventory-fingerprint.json"
    current_fp = compute_fingerprint(roots, catalogs)
    previous_fp = None
    if fp_path.is_file():
        try:
            previous_fp = json.loads(fp_path.read_text(encoding="utf-8"))
        except Exception:
            previous_fp = None
    needs_refresh = force or (not db_path.is_file()) or (current_fp != previous_fp)
    if not needs_refresh:
        return {"refreshed": False, "reason": "up_to_date"}
    registry = Registry(db_path)
    try:
        stats = refresh(registry)
        fp_path.write_text(json.dumps(current_fp, indent=2), encoding="utf-8")
        return {"refreshed": True, "reason": "fingerprint_changed" if previous_fp else "initial_build", **stats}
    finally:
        registry.close()


if __name__ == "__main__":
    output = Path(__file__).resolve().parents[1] / "output"
    output.mkdir(exist_ok=True)
    print(json.dumps(ensure_fresh_inventory(output.parent, force=True), indent=2))
