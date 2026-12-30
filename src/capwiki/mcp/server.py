"""MCP App server for Agent Capability Wiki (Skill Discovery UI + Feedback + On-Demand Skill Loading).

Exposes:
  - Resource `ui://capability-wiki/app.html` (single-file Astryx React bundle)
  - Tool `search_skills` (inline + side-pane MCP App UI, rich decision Markdown + structuredContent)
  - Tool `read_skill` (safe on-demand SKILL.md loader via inventory/WikiIndex, no arbitrary paths)
  - Tool `record_skill_feedback` (B5 v2 advisory usage telemetry)
"""
from __future__ import annotations

import hashlib
import os
import sys
import time
from contextlib import closing, nullcontext
from pathlib import Path
from typing import Annotated, Any, Literal

from pydantic import Field

from fastmcp import FastMCP
from mcp.types import CallToolResult, TextContent, ToolAnnotations

from capwiki.config.paths import InstancePaths
from capwiki.config.settings import CapWikiConfig
import json
from capwiki.mcp.activity_presenter import normalize_router_payload, render_markdown
from capwiki.core.subrouter_index import family_context_for_skill, suggest_subrouters

_SUBROUTER_INVENTORY_CACHE: tuple[tuple[int, int] | None, dict[str, dict[str, Any]]] = (None, {})


def _load_verified_inventory() -> dict[str, dict[str, Any]]:
    global _SUBROUTER_INVENTORY_CACHE
    inv_path = VAULT / "output/phase0-canonical-inventory.json"
    try:
        st = inv_path.stat()
        key = (st.st_mtime_ns, st.st_size)
    except OSError:
        return {}
    if _SUBROUTER_INVENTORY_CACHE[0] == key:
        return _SUBROUTER_INVENTORY_CACHE[1]
    try:
        data = json.loads(inv_path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return {}
    items = data.get("items", data.get("capabilities", [])) if isinstance(data, dict) else data
    if not isinstance(items, list):
        return {}
    by_id = {x["canonical_id"]: x for x in items if isinstance(x, dict) and isinstance(x.get("canonical_id"), str)}
    _SUBROUTER_INVENTORY_CACHE = (key, by_id)
    return by_id
from capwiki.core.client_inventory import (
    load_antigravity_catalog,
    load_claude_code_catalog,
    load_codex_catalog,
    load_opencode_catalog,
)
from capwiki.core.feedback import lifecycle_usage_record, recall_memory_skills, record_usage_event
from capwiki.core.inventory import ensure_fresh_inventory, open_inventory
from capwiki.core.source_policy_superpowers import excluded_identifier
from capwiki.core.registry import Registry, normalized
from capwiki.core.retrieval import _match_tier, route_structured, verified_skill_binding
from capwiki.core.resource_safety import (
    UNTRUSTED_COLD_BANNER,
    is_cold_provenance,
    safe_read_resource,
)
from capwiki.core.wiki_index import WikiIndex

VAULT = InstancePaths.resolve().root
APP_URI = "ui://capability-wiki/app.html"
_PKG_UI_BUNDLE = Path(__file__).resolve().parents[1] / "assets" / "ui" / "index.html"
_DEV_UI_BUNDLE = Path(__file__).resolve().parents[3] / "ui" / "dist" / "index.html"
UI_BUNDLE = _PKG_UI_BUNDLE if _PKG_UI_BUNDLE.is_file() else _DEV_UI_BUNDLE
MAX_SKILL_BYTES = 100 * 1024

mcp = FastMCP("capability-wiki")

_READ_ONLY_ANNOTATIONS = ToolAnnotations(
    readOnlyHint=True,
    destructiveHint=False,
    idempotentHint=True,
    openWorldHint=False,
)
_FEEDBACK_ANNOTATIONS = ToolAnnotations(
    readOnlyHint=False,
    destructiveHint=False,
    idempotentHint=False,
    openWorldHint=False,
)

SEARCH_UI_META = {
    "ui": {"resourceUri": APP_URI},
    "ui/resourceUri": APP_URI,
    "openai/outputTemplate": APP_URI,
    "com.google.antigravity/ui": {
        "entrypoints": [
            {"type": "aux_pane", "title": "Skill Discovery"},
        ]
    },
}


def _telemetry_enabled() -> bool:
    return (os.environ.get("CAPABILITY_WIKI_NO_TELEMETRY", "").strip().lower() not in {"1", "true", "yes"}
            and CapWikiConfig.load(InstancePaths.resolve(VAULT).config_file).telemetry_enabled)


def _safe_log_usage(skill: str, event: str, *, tier: str = "unknown", outcome: str = "", task: str = "") -> None:
    if not _telemetry_enabled():
        return
    try:
        record_usage_event(VAULT, skill, event, tier=tier, outcome=outcome, task=task)
    except Exception:
        pass


@mcp.resource(
    APP_URI,
    name="Skill Discovery UI",
    mime_type="text/html;profile=mcp-app",
    meta={"ui": {"prefersBorder": False}},
)
def skill_discovery_app_html() -> str:
    if UI_BUNDLE.is_file():
        return UI_BUNDLE.read_text(encoding="utf-8")
    return "<html><body><p>UI bundle non trovato. Esegui <code>npm run build</code> in ui/.</p></body></html>"


_KNOWN_CLIENTS = {
    "antigravity",
    "codex",
    "claude-code",
    "opencode",
    "locally-uncensored",
    "gemini_cli",
    "cursor",
    "generic",
}


def _default_client(client: str | None) -> str:
    val = (client or os.environ.get("ACW_CLIENT") or "").strip().lower()
    if val == "claude_code":
        val = "claude-code"
    return val if val in _KNOWN_CLIENTS else "generic"


def _load_client_catalog(client: str) -> dict[str, Any]:
    if client == "codex":
        return load_codex_catalog(Path.home() / ".codex/config.toml")
    if client == "opencode":
        return load_opencode_catalog()
    if client == "claude-code":
        return load_claude_code_catalog()
    return load_antigravity_catalog()


def _registry_skill_id(match):
    if match.get("canonical_id"):
        return match["canonical_id"]
    if match.get("source") and match.get("name"):
        return f"skill::{match['source']}/{match['name']}"
    return ""


def _resolve_memory(reg, items, index=None):
    """Do not attribute name-only feedback to an arbitrary variant."""
    resolved = []
    for item in items:
        if item.get("canonical_id"):
            resolved.append(item)
            continue
        if index is not None:
            bindings = index.get(normalized(item["name"]), [])
            resolved.append({**item, "possible_ids": {m["canonical_id"] for m in bindings}})
            continue
        matches = reg.resolve([item["name"]])[0].get("matches", [])
        if len(matches) > 1:
            item = {**item, "possible_ids": {_registry_skill_id(m) for m in matches}}
        elif matches:
            item = {**item, "canonical_id": _registry_skill_id(matches[0])}
        resolved.append(item)
    return resolved


def _memory_exclusions(reg, excluded, index=None):
    # Recall runs outside retrieval, so apply registry aliases there too.
    names = {name.casefold() for name in excluded if "::" not in name}
    ids = {name for name in excluded if "::" in name}
    for name in excluded:
        if name in ids:
            continue
        if index is not None:
            ids.update(m["canonical_id"] for m in index.get(normalized(name), []))
        for match in reg.resolve([name])[0].get("matches", []):
            if cid := _registry_skill_id(match):
                ids.add(cid)
            elif match.get("name"):
                names.add(match["name"].casefold())
    return names, ids


def _allowed_memory(items, blocked):
    names, ids = blocked
    return [
        item for item in items
        if item.get("canonical_id") not in ids
        and not ids.intersection(item.get("possible_ids", ()))
        and (item.get("name") or "").casefold() not in names
    ]


def group_candidates(groups: list[list[dict]], limits: list[int]) -> list[list[dict]]:
    """Reserve explicit decisions and bind memory hints only within their group."""
    variants = {}
    for group in groups:
        for item in group:
            if item.get("canonical_id") and item.get("name"):
                variants.setdefault(item["name"].strip().casefold(), set()).add(item["canonical_id"])
    seen = set()
    result = []
    for group, limit in zip(groups, limits, strict=True):
        local = {
            (item["name"].strip().casefold(), item["canonical_id"]): item
            for item in group
            if item.get("canonical_id") and item.get("source") == "router"
            and item.get("content_sha256") and "status" not in item
        }
        selected = []
        count = 0
        for item in group:
            cid = item.get("canonical_id")
            name = item.get("name", "").strip().casefold()
            if not cid and item.get("source") == "memory" and name in variants:
                candidates = variants[name] | set(item.get("possible_ids", ()))
                if len(candidates) != 1:
                    continue
                cid = next(iter(candidates))
                candidate = local.get((name, cid))
                if candidate is None:
                    continue
                item = {**candidate, "source": "memory", "canonical_source": "router", "state": "memory_recall"}
            key = ("id", cid) if cid else ("name", name)
            if "status" not in item:
                if count >= limit or key in seen or not key[1]:
                    continue
                count += 1
            seen.add(key)
            selected.append(item)
        result.append(selected)
    return result



def _to_ui_item(it: dict[str, Any]) -> dict[str, Any]:
    return {
        "name": it["name"],
        "provenance": "MEM" if it.get("source") == "memory" else it.get("tier", "CORE"),
        "state": it["state"],
        "reason": it.get("reason") or it.get("description", ""),
        "matchedDomain": it.get("matched_domain"),
        **({"status": it["status"]} if "status" in it else {}),
        "canonicalId": it.get("canonical_id", ""),
        **({"canonicalSource": it["canonical_source"]} if "canonical_source" in it else {}),
        "contentSha256": it.get("content_sha256") if it.get("canonical_id") else None,
    }


def _search_activity(query, context, requested, excluded, limit, client, fusion, scope):
    inst_paths = InstancePaths.resolve(VAULT)
    if inst_paths.config_file.is_file() or inst_paths.retrieval_db.is_file():
        from capwiki.core.engine import CapWikiEngine

        raw = CapWikiEngine(inst_paths).route_discovery(
            query, client=client, requested=requested, excluded=excluded, limit=limit,
            fusion=fusion, context=context, dedup=False,
        )
        memory_items = []
    else:
        ensure_fresh_inventory(VAULT)
        with closing(open_inventory(VAULT)) as reg:
            catalog = _load_client_catalog(client)
            payload = {"task": query, "requested": requested, "excluded": excluded,
                       "discover_additional": True, "context": context}
            # Share the route's verified bindings with recall. Registry labels alone
            # can differ from canonical IDs even for a single unambiguous skill.
            indexed = (VAULT / "output/phase0-canonical-inventory.json").is_file()
            with closing(WikiIndex(VAULT, reg, catalog)) if indexed else nullcontext() as index:
                if index is not None:
                    index.ensure()
                raw = route_structured(reg, VAULT / "wiki/entities/capabilities", payload,
                                       limit=limit, client_catalog=catalog, dedup=False, wiki_index=index,
                                       vault=VAULT, client=client)
                blocked = _memory_exclusions(reg, list(dict.fromkeys([*excluded, *raw.get("excluded", [])])), index)
                hints = recall_memory_skills(VAULT, query, limit=1 if scope == "task" else 2, context=context)
                memory_items = _allowed_memory(_resolve_memory(reg, hints, index), blocked)
    raw["backend_used"] = "capability-wiki"
    activity = normalize_router_payload(raw, query=query, memory_items=memory_items)
    if scope == "task":
        activity["workflow"] = None
    return raw, activity


# All four tools may refresh generated index entries; none modifies source skill files.
# Engine-backed tools may query a configured external semantic provider (including Ollama availability checks).
@mcp.tool(
    title="Skill Discovery",
    meta=SEARCH_UI_META,
    annotations=_READ_ONLY_ANNOTATIONS,
)
def search_skills(
    query: Annotated[str, Field(description="Concise English technical task keywords.")] = "",
    scope: Annotated[str, Field(description="'task' for targeted work; 'plan' for multi-phase workflows.")] = "task",
    client: str | None = None,
    limit: int | None = None,
    requested: list[str] | None = None,
    excluded: list[str] | None = None,
    fusion: Literal["rrf", "weighted_linear"] = "rrf",
    context: Annotated[str, Field(description="Optional project stack or domain hint; not an explicit skill request.")] = "",
    queries: Annotated[list[dict[str, Any]] | None, Field(description="One batch of context/query/optional limit objects for multi-domain discovery.")] = None,
) -> CallToolResult:
    """Discover relevant skills once per request; select and load only applicable results."""
    client = _default_client(client)
    scope = "plan" if (scope or "").strip().lower() == "plan" else "task"
    limit = limit if isinstance(limit, int) and not isinstance(limit, bool) and limit > 0 else (5 if scope == "plan" else 3)
    requested = requested or []
    excluded = excluded or []
    batch = queries is not None
    slots = []
    if batch:
        for slot in queries:
            if not isinstance(slot, dict):
                continue
            q = str(slot.get("query") or "").strip()
            if not q:
                continue
            c = str(slot.get("context") or "").strip()
            n = slot.get("limit")
            slots.append((c, q, n if isinstance(n, int) and not isinstance(n, bool) and n > 0 else limit))
    else:
        slots.append((context, query, limit))
    if not slots and requested:
        slots.append((context, query, limit))

    t0 = time.perf_counter()
    raws, acts = [], []
    reserved = len(requested)
    for i, (c, q, n) in enumerate(slots):
        raw, act = _search_activity(q, c, requested if i == 0 else [], excluded,
                                    n + reserved, client, fusion, scope)
        reserved += n
        raws.append(raw)
        acts.append(act)
    grouped = group_candidates([a["items"] for a in acts], [n for _, _, n in slots])
    items = [item for group in grouped for item in group]
    elapsed = round((time.perf_counter() - t0) * 1000.0, 2)
    workflow = next((a["workflow"] for a in acts if a.get("workflow")), None)
    state = ("error_fallback" if any(a["state"] == "error_fallback" for a in acts)
             else "empty" if not items else acts[0]["state"] if not batch else "found")
    label = " | ".join(c or q for c, q, _ in slots) if batch else query
    activity = {
        "system": "combined" if any(it.get("source") == "memory" for it in items) else "router",
        "state": state, "query": label, "backend": "capability-wiki", "latency_ms": elapsed,
        "items": items, "workflow": workflow, "diagnostics": [d for a in acts for d in a.get("diagnostics", [])],
    }
    def common(key, default):
        values = {r.get(key, default) for r in raws}
        return next(iter(values)) if len(values) == 1 else "mixed" if values else default
    run_obj = {
        "id": f"run-{int(time.time() * 1000)}", "query": label or "(nessuna query)",
        "state": state, "backend": "capability-wiki", "latencyMs": elapsed,
        "retrievalMode": common("retrieval_mode", "degraded_lexical"),
        "semanticStatus": common("semantic_status", "not_requested"),
        "items": [_to_ui_item(it) for it in items],
    }
    if batch:
        activity["groups"] = [{"context": c or q, "query": q, "items": group}
                              for (c, q, _), group in zip(slots, grouped, strict=True)]
        run_obj["groups"] = [{**g, "items": [_to_ui_item(it) for it in g["items"]]}
                             for g in activity["groups"]]
    if scope == "plan" and isinstance(workflow, dict) and workflow.get("ordered_steps"):
        run_obj["workflow"] = {
            "pattern": workflow.get("pattern", ""),
            "maxSkillsPerStep": workflow.get("max_skills_per_step", 1),
            "steps": [{"role": st["role"], "skillName": st["skill_name"],
                       "matched": st["skill_name"] in {it["name"] for it in items}}
                      for st in workflow["ordered_steps"]],
        }
    configured = InstancePaths.resolve(VAULT).config_file.is_file()
    for (_, q, _), group in zip(slots, grouped, strict=True):
        for it in group:
            if "status" in it or it.get("state") not in {"candidate", "selected", "memory_recall"}:
                continue
            identity = it.get("canonical_id") if configured else it["name"]
            if identity:
                _safe_log_usage(identity, "recommended", tier=it.get("tier", "unknown"), task=q)
    combined_query = " ".join(f"{q} {label}".strip() for label, q, _ in slots)
    suggestions = suggest_subrouters(VAULT / "output/subrouters.json", _load_verified_inventory(), combined_query)
    if suggestions:
        run_obj["subrouters"] = suggestions
        activity["subrouters"] = suggestions
    return CallToolResult(
        content=[TextContent(type="text", text=render_markdown(activity, variant="unified", scope=scope))],
        structuredContent={"run": run_obj},
    )


def _resolve_skill_entry(identifier: str, client: str) -> tuple[dict[str, Any] | None, str, str | None]:
    ident = (identifier or "").strip()
    if excluded_identifier(ident):
        return None, "", "Skill is unavailable in CapWiki."
    if not ident or ".." in ident or "\\" in ident or (":" in ident and "::" not in ident):
        return None, "", f"Invalid skill identifier (path traversal blocked): {identifier!r}"

    ensure_fresh_inventory(VAULT)
    reg = open_inventory(VAULT)
    match = None
    canonical_id = ""
    try:
        catalog = _load_client_catalog(client)
        if (VAULT / "config.toml").is_file():
            with closing(WikiIndex(VAULT, reg, catalog)) as index:
                index.ensure()
                match = verified_skill_binding(reg, index, ident)
                if match is None:
                    return None, "", f"Skill identity or revision not verified: {ident}"
                return match, match["canonical_id"], None
        if "::" in ident:
            idx = WikiIndex(VAULT, reg, catalog)
            try:
                exact = idx.exact(ident)
                if exact and (exact.get("resolution") or {}).get("matches"):
                    match = exact["resolution"]["matches"][0]
                    canonical_id = exact.get("canonical_id", ident)
            finally:
                idx.close()
        if match is None:
            resolved = reg.resolve([ident])[0]
            matches = resolved.get("matches") or []
            if len(matches) == 1:
                match = matches[0]
            elif len(matches) > 1:
                scored = sorted(matches, key=lambda m: _match_tier(m, client))
                match = scored[0]
            if match:
                canonical_id = match.get("canonical_id") or f"skill::{match.get('source', 'core')}/{match.get('name', ident)}"
    finally:
        reg.close()

    if not match or not match.get("path"):
        return None, "", f"Skill not found in inventory: {ident}"
    return match, canonical_id, None


from capwiki.core.resource_safety import check_resource_path_policy, safe_read_resource


def _list_skill_resources(skill_dir: Path) -> list[str]:
    resources: list[str] = []
    base = skill_dir.resolve()
    for sub in ("scripts", "references", "assets"):
        d = skill_dir / sub
        if not d.is_dir():
            continue
        for f in sorted(d.rglob("*")):
            if f.is_file():
                try:
                    resolved = f.resolve()
                    if resolved.is_relative_to(base):
                        rel_parts = resolved.relative_to(base).parts
                        if check_resource_path_policy(rel_parts) is None:
                            resources.append(f.relative_to(skill_dir).as_posix())
                except OSError:
                    continue
    return resources


def _read_bounded_text(path: Path, *, fingerprint=False) -> tuple[str, int, bool, str | None]:
    """Bound the returned text; optionally hash the full stream used for loading."""
    digest = None
    with path.open("rb") as fh:
        raw_bytes = fh.read(MAX_SKILL_BYTES + 1)
        if fingerprint:
            hasher = hashlib.sha256(raw_bytes)
            for chunk in iter(lambda: fh.read(64 * 1024), b""):
                hasher.update(chunk)
            digest = hasher.hexdigest()
    if b"\x00" in raw_bytes[:8192]:
        return "", len(raw_bytes), True, digest
    truncated = len(raw_bytes) > MAX_SKILL_BYTES
    text = raw_bytes[:MAX_SKILL_BYTES].decode("utf-8-sig", errors="replace")
    if truncated:
        text += f"\n\n[TRUNCATED: file exceeded {MAX_SKILL_BYTES} bytes limit]"
    return text, min(len(raw_bytes), MAX_SKILL_BYTES), False, digest


@mcp.tool(
    title="Read Skill",
    meta={"ui": {"resourceUri": APP_URI}},
    annotations=_READ_ONLY_ANNOTATIONS,
)
def read_skill(identifier: str, client: str | None = None) -> CallToolResult:
    """Safely load a SKILL.md by canonical_id or skill name (no arbitrary filesystem paths allowed)."""
    match, canonical_id, err = _resolve_skill_entry(identifier, _default_client(client))
    if err or match is None:
        return CallToolResult(isError=True, content=[TextContent(type="text", text=err or "Skill not found")])

    skill_path = Path(match["path"])
    if not skill_path.is_file():
        return CallToolResult(
            isError=True,
            content=[TextContent(type="text", text=f"Indexed skill file missing on disk: {skill_path}")],
        )

    text, read_len, is_binary, digest = _read_bounded_text(skill_path, fingerprint=True)
    if digest != match.get("digest"):
        return CallToolResult(isError=True, content=[TextContent(type="text", text="Skill revision changed during load; rescan before reading.")])
    if is_binary:
        return CallToolResult(
            isError=True,
            content=[TextContent(type="text", text=f"Binary skill file blocked: {skill_path}")],
        )

    resources = _list_skill_resources(skill_path.parent)
    if resources:
        res_lines = "\n".join(f"- `{r}`" for r in resources[:25])
        if len(resources) > 25:
            res_lines += f"\n- ... (+{len(resources) - 25} more)"
        text += f"\n\n## Resources (use `read_skill_resource(identifier, relative_path)`)\n{res_lines}"

    skill_name = match.get("name") or identifier
    source = match.get("source") or "unknown"
    if (VAULT / "config.toml").is_file():
        from capwiki.core.engine import CapWikiEngine

        CapWikiEngine(InstancePaths.resolve(VAULT)).record_event(
            canonical_id, event="loaded", query=f"read_skill:{identifier}",
            content_sha256=digest, tier=source,
        )

    family_ctx = family_context_for_skill(VAULT / "output/subrouters.json", _load_verified_inventory(), canonical_id)
    if family_ctx:
        fam_lines = []
        for ctx in family_ctx[:3]:
            hub = ctx["parent_id"]
            role = ctx["role"]
            comps = ctx.get("companions") or []
            comp_ids = [f"`{c['canonical_id']}`" for c in comps[:8]]
            extra = f" (+{len(comps) - 8} more)" if len(comps) > 8 else ""
            if role == "child":
                fam_lines.append(f"- Famiglia `{ctx['router_id']}` · hub principale: `{hub}`")
            else:
                fam_lines.append(f"- Famiglia `{ctx['router_id']}` (questa skill è l'hub principale)")
            if comp_ids:
                fam_lines.append(f"  - Altre skill della famiglia per un flusso completo: {', '.join(comp_ids)}{extra}")
        text += "\n\n## Family / Sub-router Context (advisory)\n" + "\n".join(fam_lines)

    header = f"# {skill_name}\n- canonical_id: `{canonical_id}`\n- content_sha256: `{digest}`\n- source: `{source}`\n- path: `{skill_path}`\n\n"
    run_obj = {
        "id": f"load-{int(time.time() * 1000)}",
        "query": f"read_skill({skill_name})",
        "state": "loaded",
        "backend": "capability-wiki",
        "latencyMs": 1,
        "items": [
            {
                "name": skill_name,
                "provenance": source.upper()[:6] if source else "CORE",
                "state": "loaded",
                "reason": f"Caricata in contesto ({read_len} byte)",
                "canonicalId": canonical_id,
                "contentSha256": digest,
            }
        ],
    }
    return CallToolResult(
        content=[TextContent(type="text", text=header + text)],
        structuredContent={"event": "skill_loaded", "familyContext": family_ctx, "run": run_obj},
    )


@mcp.tool(
    title="Read Skill Resource",
    annotations=_READ_ONLY_ANNOTATIONS,
)
def read_skill_resource(identifier: str, relative_path: str, client: str | None = None) -> CallToolResult:
    """Read an accessory file (scripts/, references/, assets/); may refresh the local skill index."""
    match, canonical_id, err = _resolve_skill_entry(identifier, _default_client(client))
    if err or match is None:
        return CallToolResult(isError=True, content=[TextContent(type="text", text=err or "Skill not found")])

    skill_path = Path(match["path"])
    skill_dir = skill_path.parent.resolve()
    res = safe_read_resource(
        skill_dir,
        relative_path,
        max_bytes=MAX_SKILL_BYTES,
        allowed_subdirs=frozenset({"scripts", "references", "assets"}),
    )
    if not res.ok:
        return CallToolResult(
            isError=True,
            content=[TextContent(type="text", text=res.error)],
        )

    header = f"# {canonical_id} :: {res.normalized_path}\n\n"
    if is_cold_provenance(match.get("source"), skill_path):
        header += UNTRUSTED_COLD_BANNER + "\n\n"

    return CallToolResult(
        content=[TextContent(type="text", text=f"{header}{res.text}")],
    )


@mcp.tool(
    title="Record Skill Feedback",
    annotations=_FEEDBACK_ANNOTATIONS,
)
def record_skill_feedback(
    skill: str,
    outcome: str = "used",
    tier: str = "unknown",
    query: str = "",
    content_sha256: str | None = None,
    client: str | None = None,
) -> dict[str, Any]:
    """Record a single revision-bound outcome in the original usage ledger."""
    if not _telemetry_enabled():
        return {"skipped": True, "reason": "telemetry_disabled"}
    if outcome not in {"used", "useful", "ignored"}:
        raise ValueError(f"Unsupported usage outcome: {outcome!r}")
    from capwiki.core.engine import CapWikiEngine

    eff_client = _default_client(client) if client is not None else None
    paths = InstancePaths.resolve(VAULT)
    if not paths.config_file.is_file():
        return record_usage_event(
            VAULT, skill, "selected", tier=tier, outcome=outcome, task=query, client=eff_client
        )
    entry = CapWikiEngine(paths).record_event(
        skill, event="outcome_negative" if outcome == "ignored" else "outcome_positive",
        query=query, content_sha256=content_sha256, tier=tier, outcome=outcome,
    )
    if entry.get("skipped"):
        return entry
    record = lifecycle_usage_record(entry, tier=tier, outcome=outcome)
    if eff_client is not None:
        record["client"] = eff_client
    return record


def main() -> None:
    mcp.run()


if __name__ == "__main__":
    main()
