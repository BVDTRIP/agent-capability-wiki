"""Deterministic builder for output/subrouters.json across all canonical skill families."""
from __future__ import annotations

import argparse
from collections import defaultdict
import json
from pathlib import Path
import re
from typing import Any

_TOKEN_RE = re.compile(r"[^\W_]+", re.UNICODE)

# Namespace priority when the same skill name appears in multiple tiers
_NS_PRIORITY = {
    "antigravity_active": 0,
    "antigravity_plugins": 1,
    "antigravity_builtin": 2,
    "antigravity_warm": 3,
    "shared_warm": 4,
    "codex_warm": 5,
    "opencode_warm": 6,
    "claude_code_warm": 7,
    "cold": 8,
}

# Known multi-word family prefixes checked before single-token prefix grouping
_MULTI_PREFIXES = (
    "impeccable-video",
    "chrome-devtools",
    "mongodb-atlas",
    "gemini-api",
    "android-cli",
    "capwiki-personal",
    "hugging-face",
    "music-vault",
    "react-flow",
    "react-native",
    "azure-ai",
    "google-workspace",
    "claude-code",
    "craft-suite",
    "modern-web",
)

# Generic first tokens that should not form a single-word family on their own
_STOP_PREFIXES = frozenset({
    "a", "an", "and", "the", "my", "get", "set", "use", "using", "add", "run",
    "new", "fix", "how", "with", "for", "from", "to", "in", "on", "of", "by",
    "make", "build", "create", "auto", "best", "pro", "super", "ultra", "meta",
    "multi", "full", "quick", "fast", "smart", "deep", "open", "local", "web",
    "app", "dev", "ops", "data", "test", "doc", "docs", "file", "files",
})

# Curated cross-kind subrouters preserved and refreshed to live digests
_CURATED_CROSS_KIND: tuple[dict[str, Any], ...] = ()


def _ns_rank(item: dict[str, Any]) -> tuple[int, str]:
    ns = str(item.get("namespace") or "")
    if ns in _NS_PRIORITY:
        return (_NS_PRIORITY[ns], str(item.get("canonical_id") or ""))
    if ns.startswith("plugin_cache"):
        return (9, str(item.get("canonical_id") or ""))
    return (10, str(item.get("canonical_id") or ""))


def _revision(item: dict[str, Any]) -> str | None:
    rev = item.get("source_revision") or item.get("digest")
    return rev if isinstance(rev, str) and rev.strip() else None


def _clean_purpose(item: dict[str, Any]) -> str:
    desc = str(item.get("description") or "").strip()
    desc = re.sub(r"\s+", " ", desc)
    if not desc:
        name = str(item.get("name") or item.get("canonical_id") or "skill")
        return f"Use {name} for specialized tasks in this family"
    if len(desc) > 160:
        desc = desc[:157].rstrip() + "..."
    return desc


def _build_triggers(family_id: str, item: dict[str, Any]) -> list[str]:
    name = str(item.get("name") or "").strip()
    triggers: list[str] = []
    if name:
        triggers.append(name)
        spaced = name.replace("-", " ").replace("_", " ").strip()
        if spaced and spaced != name:
            triggers.append(spaced)
    # Add short distinctive phrase from description (first clause)
    desc = str(item.get("description") or "").strip()
    if desc:
        first_clause = re.split(r"[.;\n]", desc, maxsplit=1)[0].strip()
        words = [w for w in _TOKEN_RE.findall(first_clause) if len(w) > 2][:6]
        if len(words) >= 2:
            phrase = " ".join(words)
            if phrase.casefold() not in {t.casefold() for t in triggers}:
                triggers.append(phrase)
    if not triggers:
        triggers.append(family_id.replace("-", " "))
    return triggers[:4]


def _pick_parent(family_id: str, members: list[dict[str, Any]]) -> dict[str, Any]:
    fam_norm = family_id.casefold()
    stripped = re.sub(r"-(plugin|skills)$", "", fam_norm)
    preferred_names = {
        fam_norm,
        stripped,
        f"{stripped}-core",
        f"{stripped}-use",
        f"{stripped}-brief",
        f"{stripped}-router",
        f"{stripped}-launcher",
    }
    for m in sorted(members, key=lambda x: (_ns_rank(x)[0], len(str(x.get("name") or "")), str(x.get("name") or ""))):
        if str(m.get("name") or "").casefold() in preferred_names:
            return m
    return sorted(members, key=lambda x: (len(str(x.get("name") or "")), _ns_rank(x)[0], str(x.get("name") or "")))[0]


_IGNORED_PLUGIN_BUCKETS = frozenset({"cache", "agentic-awesome-skills-claude"})


def _extract_plugin_name(item: dict[str, Any]) -> str | None:
    sp = str(item.get("source_path") or "").replace("\\", "/")
    if "/plugins/" in sp:
        rest = sp.split("/plugins/", 1)[1]
        parts = [p for p in rest.split("/") if p]
        if parts and parts[0] != "cache":
            part = parts[0].strip()
            if part and part not in _IGNORED_PLUGIN_BUCKETS:
                return part
    ns = str(item.get("namespace") or "")
    if ns.startswith("plugin_cache/"):
        part = ns.split("/", 1)[1].strip()
        if part and part not in _IGNORED_PLUGIN_BUCKETS:
            return part
    return None


def _extract_prefix_family(name: str) -> str | None:
    low = name.casefold().strip()
    if not low:
        return None
    for mp in _MULTI_PREFIXES:
        if low == mp or low.startswith(mp + "-"):
            return mp
    if "-" in low:
        first = low.split("-", 1)[0]
        if len(first) >= 2 and first not in _STOP_PREFIXES:
            return first
    return None


def build_subrouter_index(
    inventory_items: list[dict[str, Any]],
    *,
    min_plugin_family: int = 2,
    min_prefix_family: int = 3,
) -> dict[str, Any]:
    """Build a verified version-1 subrouters.json payload from canonical inventory items."""
    by_id: dict[str, dict[str, Any]] = {}
    skills_by_name: dict[str, dict[str, Any]] = {}
    plugin_groups: dict[str, dict[str, dict[str, Any]]] = defaultdict(dict)

    for item in inventory_items:
        if not isinstance(item, dict):
            continue
        cid = item.get("canonical_id")
        if not isinstance(cid, str) or not cid or not _revision(item):
            continue
        by_id[cid] = item
        if item.get("kind") != "skill":
            continue
        name = str(item.get("name") or "").strip()
        if not name:
            continue
        # Deduplicate skills by name, keeping highest-priority namespace
        prev = skills_by_name.get(name)
        if prev is None or _ns_rank(item) < _ns_rank(prev):
            skills_by_name[name] = item
        pname = _extract_plugin_name(item)
        if pname:
            prev_p = plugin_groups[pname].get(name)
            if prev_p is None or _ns_rank(item) < _ns_rank(prev_p):
                plugin_groups[pname][name] = item

    routers_by_id: dict[str, dict[str, Any]] = {}
    covered_cids: set[str] = set()

    # 1. Installed plugin multi-skill families
    for pname in sorted(plugin_groups):
        members = list(plugin_groups[pname].values())
        if len(members) < min_plugin_family:
            continue
        parent = _pick_parent(pname, members)
        parent_cid = parent["canonical_id"]
        parent_rev = _revision(parent)
        if not parent_rev:
            continue
        children = []
        for m in sorted(members, key=lambda x: str(x.get("canonical_id") or "")):
            mcid = m["canonical_id"]
            if mcid == parent_cid:
                continue
            mrev = _revision(m)
            if not mrev:
                continue
            children.append({
                "canonical_id": mcid,
                "source_revision": mrev,
                "triggers": _build_triggers(pname, m),
                "purpose": _clean_purpose(m),
            })
            covered_cids.add(mcid)
        if children:
            covered_cids.add(parent_cid)
            routers_by_id[f"plugin:{pname}"] = {
                "id": f"plugin:{pname}",
                "parent_id": parent_cid,
                "parent_revision": parent_rev,
                "children": children,
            }

    # 2. Prefix / suite families across all deduplicated skills
    prefix_groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    unassigned_roots: list[tuple[str, dict[str, Any]]] = []
    for name, item in skills_by_name.items():
        fam = _extract_prefix_family(name)
        if fam:
            prefix_groups[fam].append(item)
        else:
            unassigned_roots.append((name.casefold().strip(), item))
    for root_name, item in unassigned_roots:
        if root_name in prefix_groups:
            prefix_groups[root_name].append(item)

    for fam in sorted(prefix_groups):
        members = prefix_groups[fam]
        if len(members) < min_prefix_family:
            continue
        # Skip if all members are already covered by a plugin router
        if all(m["canonical_id"] in covered_cids for m in members):
            continue
        parent = _pick_parent(fam, members)
        parent_cid = parent["canonical_id"]
        parent_rev = _revision(parent)
        if not parent_rev:
            continue
        children = []
        for m in sorted(members, key=lambda x: str(x.get("canonical_id") or "")):
            mcid = m["canonical_id"]
            if mcid == parent_cid:
                continue
            mrev = _revision(m)
            if not mrev:
                continue
            children.append({
                "canonical_id": mcid,
                "source_revision": mrev,
                "triggers": _build_triggers(fam, m),
                "purpose": _clean_purpose(m),
            })
        if children:
            routers_by_id[f"family:{fam}"] = {
                "id": f"family:{fam}",
                "parent_id": parent_cid,
                "parent_revision": parent_rev,
                "children": children,
            }

    # 3. Curated cross-kind subrouters (refreshed to live digests)
    for spec in _CURATED_CROSS_KIND:
        parent = by_id.get(spec["parent_id"])
        if not parent:
            continue
        parent_rev = _revision(parent)
        if not parent_rev:
            continue
        children = []
        for ch in spec["children"]:
            citem = by_id.get(ch["canonical_id"])
            if not citem:
                continue
            crev = _revision(citem)
            if not crev:
                continue
            children.append({
                "canonical_id": ch["canonical_id"],
                "source_revision": crev,
                "triggers": list(ch["triggers"]),
                "purpose": ch["purpose"],
            })
        if children:
            routers_by_id[spec["id"]] = {
                "id": spec["id"],
                "parent_id": spec["parent_id"],
                "parent_revision": parent_rev,
                "children": children,
            }

    return {
        "version": 1,
        "subrouters": [routers_by_id[k] for k in sorted(routers_by_id)],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build output/subrouters.json from phase0-canonical-inventory.json")
    parser.add_argument("--vault", required=True, help="Path to Agent Capability Wiki vault root")
    args = parser.parse_args(argv)
    vault = Path(args.vault)
    inv_path = vault / "output" / "phase0-canonical-inventory.json"
    data = json.loads(inv_path.read_text(encoding="utf-8"))
    items = data.get("items", data.get("capabilities", [])) if isinstance(data, dict) else data
    payload = build_subrouter_index(items)
    out_path = vault / "output" / "subrouters.json"
    out_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    total_children = sum(len(r["children"]) for r in payload["subrouters"])
    print(json.dumps({
        "output_path": str(out_path),
        "subrouter_families": len(payload["subrouters"]),
        "total_children": total_children,
    }, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
