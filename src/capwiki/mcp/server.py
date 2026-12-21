"""MCP App server for Agent Capability Wiki (Skill Discovery UI + Feedback + On-Demand Skill Loading).

Exposes:
  - Resource `ui://capability-wiki/app.html` (single-file Astryx React bundle)
  - Tool `search_skills` (inline + side-pane MCP App UI, rich decision Markdown + structuredContent)
  - Tool `read_skill` (safe on-demand SKILL.md loader via inventory/WikiIndex, no arbitrary paths)
  - Tool `record_skill_feedback` (B5 v2 advisory usage telemetry)
"""
from __future__ import annotations

from collections import OrderedDict
from contextlib import closing, nullcontext
from contextvars import ContextVar
import hashlib
import json
import os
import sqlite3
import sys
import threading
import time
import unicodedata
import uuid
from pathlib import Path
from typing import Annotated, Any, Literal

from pydantic import Field

from fastmcp import FastMCP
from mcp.types import CallToolResult, TextContent

from capwiki.config.paths import InstancePaths
from capwiki.config.settings import CapWikiConfig
from capwiki.core.context_budget import apply_discovery_budget
from capwiki.core.context_reranker import classify_task_context, memory_candidate_compatible
from capwiki.core.skill_security import scan_skill_content
from capwiki.mcp.activity_presenter import normalize_router_payload, protected_memory_merge, render_markdown
from capwiki.core.client_inventory import load_antigravity_catalog, load_codex_catalog
from capwiki.core.feedback import (
    append_adaptive_shadow,
    lifecycle_usage_record,
    list_stage,
    recall_memory_skills,
    record_usage_event,
    score_adaptive_memory,
)
from capwiki.core.inventory import ensure_fresh_inventory, open_inventory
from capwiki.core.source_policy_superpowers import excluded_identifier
from capwiki.core.registry import Registry, normalized
from capwiki.core.retrieval import _match_tier, route_structured, verified_skill_binding
from capwiki.core.wiki_index import WikiIndex

VAULT = InstancePaths.resolve().root
APP_URI = "ui://capability-wiki/app.html"
_PKG_UI_BUNDLE = Path(__file__).resolve().parents[1] / "assets" / "ui" / "index.html"
_DEV_UI_BUNDLE = Path(__file__).resolve().parents[3] / "ui" / "dist" / "index.html"
UI_BUNDLE = _PKG_UI_BUNDLE if _PKG_UI_BUNDLE.is_file() else _DEV_UI_BUNDLE
MAX_SKILL_BYTES = 100 * 1024

mcp = FastMCP("capability-wiki")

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


_READ_LOG_BINDING: ContextVar[tuple[str, str | None] | None] = ContextVar(
    "capwiki_read_log_binding", default=None
)


def _safe_log_usage(
    skill: str,
    event: str,
    *,
    tier: str = "unknown",
    outcome: str = "",
    task: str = "",
    bytes_read: int | None = None,
) -> None:
    if not _telemetry_enabled():
        return
    try:
        binding = _READ_LOG_BINDING.get() if event == "loaded" else None
        extra: dict[str, Any] = {}
        if binding is not None:
            cid, src_rev = binding
            extra["canonical_id"] = cid
            if src_rev is not None:
                extra["source_revision"] = src_rev
        record_usage_event(
            VAULT, skill, event, tier=tier, outcome=outcome, task=task, bytes_read=bytes_read, **extra
        )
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


_KNOWN_CLIENTS = {"antigravity", "codex", "claude_code", "opencode", "gemini_cli", "cursor", "generic"}


def _default_client(client: str | None) -> str:
    val = (client or os.environ.get("ACW_CLIENT") or "").strip().lower()
    return val if val in _KNOWN_CLIENTS else "generic"


def _registry_skill_id(match):
    if match.get("canonical_id"):
        return match["canonical_id"]
    if match.get("source") and match.get("name"):
        return f"skill::{match['source']}/{match['name']}"
    return ""


def _ensure_canonical_ids(reg: Registry, items: list[dict[str, Any]], client: str | None = None) -> list[dict[str, Any]]:
    """Backfill canonical_id from Registry for verified items that lack one."""
    resolved_items: list[dict[str, Any]] = []
    for it in items:
        if it.get("canonical_id") or it.get("status") not in (None, "FOUND") or it.get("possible_ids"):
            resolved_items.append(it)
            continue
        name = (it.get("name") or "").strip()
        if not name:
            resolved_items.append(it)
            continue
        matches = reg.resolve([name])[0].get("matches") or []
        chosen = None
        path_key = str(it.get("path") or "").casefold()
        if path_key and matches:
            path_hits = [
                m for m in matches
                if path_key in ({str(m.get("path") or "").casefold()} | {str(loc).casefold() for loc in m.get("locations") or ()})
            ]
            if len(path_hits) == 1:
                chosen = path_hits[0]
        if chosen is None and len(matches) == 1:
            chosen = matches[0]
        elif chosen is None and len(matches) > 1 and client and it.get("source") != "memory":
            scored = [(_match_tier(m, client), m) for m in matches]
            best_tier = min(t for t, _ in scored)
            winners = [m for t, m in scored if t == best_tier]
            if len(winners) == 1:
                chosen = winners[0]
        cid = _registry_skill_id(chosen) if chosen else ""
        resolved_items.append({**it, "canonical_id": cid} if cid else it)
    return resolved_items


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
        **({"memoryEvidence": it["memory_evidence"]} if "memory_evidence" in it else {}),
    }


def _memory_mode() -> str:
    value = os.environ.get("ACW_MEMORY_MODE", "shadow").strip().lower()
    return value if value in {"legacy", "shadow", "adaptive"} else "shadow"


def _adaptive_preview(query: str, context: str, blocked: tuple[set[str], set[str]], client: str) -> dict[str, Any]:
    current = classify_task_context(query, context)
    bindings: dict[str, dict[str, Any]] = {}

    def revision_lookup(cid: str) -> str | None:
        binding = _verified_feedback_binding(cid, cid, client=client)
        if binding:
            bindings[cid] = binding
            return binding["source_revision"]
        return None

    scores = score_adaptive_memory(list_stage(VAULT, "USAGE"), current, revision_lookup)
    candidates = []
    for row in scores:
        binding = bindings.get(row["canonical_id"])
        if not binding or row["memory_score"] <= 0 or binding.get("enablement") == "DISABLED":
            continue
        if not memory_candidate_compatible(current, {
            "name": binding["skill"],
            "description": binding["description"],
            "semantic_profile": binding["semantic_profile"],
            "kind": "skill",
        }):
            continue
        candidates.append({**row, "name": binding["skill"]})
    return {"scores": scores, "candidates": _allowed_memory(candidates, blocked)}


def _safe_adaptive_preview(query: str, context: str, blocked: tuple[set[str], set[str]], client: str) -> dict[str, Any]:
    try:
        return _adaptive_preview(query, context, blocked, client)
    except Exception as exc:
        # Shadow failures cannot affect the live legacy route.
        return {"scores": [], "candidates": [], "error": type(exc).__name__}


def _write_adaptive_shadow(query: str, context: str, preview: dict[str, Any], baseline: list[dict[str, Any]]) -> None:
    if not _telemetry_enabled():
        return
    try:
        append_adaptive_shadow(VAULT, {
            "query_hash": hashlib.sha256(json.dumps([query, context]).encode("utf-8")).hexdigest(),
            "mode": "shadow",
            "scores": preview.get("scores", []),
            "candidate_ids": [item.get("canonical_id") for item in preview.get("candidates", [])],
            "baseline_ids": [item.get("canonical_id") for item in baseline],
            "error": preview.get("error"),
            "router_only_ids": preview.get("router_only_ids", []),
            "projected_ids": preview.get("projected_ids", []),
            "router_projection_preserved": preview.get("router_projection_preserved"),
        })
    except Exception:
        pass


def _record_projection(preview: dict[str, Any], router_only: list[dict[str, Any]], projected: list[dict[str, Any]]) -> None:
    preview["router_only_ids"] = [item.get("canonical_id") for item in router_only]
    preview["projected_ids"] = [item.get("canonical_id") for item in projected]
    preview["router_projection_preserved"] = projected[:len(router_only)] == router_only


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
            catalog = (load_codex_catalog(Path.home() / ".codex/config.toml")
                       if client == "codex" else load_antigravity_catalog())
            payload = {"task": query, "requested": requested, "excluded": excluded,
                       "discover_additional": True, "context": context}
            # Share the route's verified bindings with recall. Registry labels alone
            # can differ from canonical IDs even for a single unambiguous skill.
            indexed = (VAULT / "output/phase0-canonical-inventory.json").is_file()
            with closing(WikiIndex(VAULT, reg, catalog)) if indexed else nullcontext() as index:
                if index is not None:
                    index.ensure()
                raw = route_structured(reg, VAULT / "wiki/entities/capabilities", payload,
                                       limit=limit, client_catalog=catalog, dedup=False, wiki_index=index)
                blocked = _memory_exclusions(reg, list(dict.fromkeys([*excluded, *raw.get("excluded", [])])), index)
                hints = recall_memory_skills(VAULT, query, limit=1 if scope == "task" else 2, context=context)
                memory_items = _allowed_memory(_resolve_memory(reg, hints, index), blocked)
    raw["backend_used"] = "capability-wiki"
    activity = normalize_router_payload(raw, query=query, memory_items=memory_items)
    if not (inst_paths.config_file.is_file() or inst_paths.retrieval_db.is_file()) and activity.get("items"):
        with closing(open_inventory(VAULT)) as reg:
            activity["items"] = _ensure_canonical_ids(reg, activity["items"], client=client)
    if scope == "task":
        activity["workflow"] = None
    return raw, activity


def _infer_workspace_hint(workspace_root: str | None) -> str:
    if not workspace_root:
        return ""
    try:
        from capwiki.core.workspace_context import infer_workspace_context
    except ImportError:
        return ""
    return str(infer_workspace_context(workspace_root).get("context_hint", "") or "")


def _merge_context(context: str | None, workspace_hint: str) -> str:
    if not workspace_hint:
        return context or ""
    tokens: list[str] = []
    seen: set[str] = set()
    for part in (context or "", workspace_hint):
        for tok in part.split():
            key = tok.casefold()
            if key not in seen:
                seen.add(key)
                tokens.append(tok)
    return " ".join(tokens)


def _extract_related_items(
    workflow_candidates: list[dict[str, Any]] | None,
    existing_items: list[dict[str, Any]],
    blocked: tuple[set[str], set[str]],
    *,
    max_items: int = 3,
) -> list[dict[str, Any]]:
    """Return bounded, deduplicated, verified graph-augmented neighbors not already in items."""
    if not workflow_candidates:
        return []
    blocked_names, blocked_ids = blocked
    seen_ids = {str(it.get("canonicalId") or it.get("canonical_id") or "").strip() for it in existing_items} - {""}
    seen_names = {str(it.get("name") or "").strip().casefold() for it in existing_items} - {""}
    out: list[dict[str, Any]] = []
    for cand in workflow_candidates:
        if not isinstance(cand, dict):
            continue
        if cand.get("status", "FOUND") != "FOUND":
            continue
        name = str(cand.get("name") or "").strip()
        target_cid = str(cand.get("target") or cand.get("canonical_id") or cand.get("canonicalId") or "").strip()
        if not name or not target_cid:
            continue
        name_key = name.casefold()
        if target_cid in seen_ids or name_key in seen_names:
            continue
        if (
            target_cid in blocked_ids
            or name_key in blocked_names
            or excluded_identifier(target_cid)
            or excluded_identifier(name)
        ):
            continue
        seen_ids.add(target_cid)
        seen_names.add(name_key)
        raw_wiki_page = str(cand.get("wiki_page") or cand.get("wikiPage") or "").strip()
        if raw_wiki_page:
            norm_wp = raw_wiki_page.replace("\\", "/")
            if "/wiki/" in norm_wp:
                safe_wiki_page = "wiki/" + norm_wp.split("/wiki/", 1)[1]
            elif Path(raw_wiki_page).is_absolute():
                safe_wiki_page = Path(raw_wiki_page).name
            else:
                safe_wiki_page = norm_wp
        else:
            safe_wiki_page = ""
        out.append({
            "name": name,
            "canonicalId": target_cid,
            "sourceCanonicalId": str(cand.get("source") or cand.get("sourceCanonicalId") or "").strip(),
            "wikiPage": safe_wiki_page,
        })
        if len(out) >= max_items:
            break
    return out


@mcp.tool(title="Skill Discovery", meta=SEARCH_UI_META)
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
    workspace_root: Annotated[
        str | None,
        Field(
            description=(
                "Optional workspace root directory path used to infer active project "
                "stack tokens from manifests/markers without invoking git."
            )
        ),
    ] = None,
) -> CallToolResult:
    """Discover relevant skills once per request; select and load only applicable results."""
    client = _default_client(client)
    scope = "plan" if (scope or "").strip().lower() == "plan" else "task"
    limit = limit if isinstance(limit, int) and not isinstance(limit, bool) and limit > 0 else (5 if scope == "plan" else 3)
    requested = requested or []
    excluded = excluded or []
    workspace_hint = _infer_workspace_hint(workspace_root)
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

    slot_contexts = [_merge_context(c, workspace_hint) for c, _, _ in slots]
    t0 = time.perf_counter()
    raws, acts = [], []
    reserved = len(requested)
    for i, ((_, q, n), eff_ctx) in enumerate(zip(slots, slot_contexts, strict=True)):
        raw, act = _search_activity(q, eff_ctx, requested if i == 0 else [], excluded,
                                    n + reserved, client, fusion, scope)
        reserved += n
        raws.append(raw)
        acts.append(act)
    grouped = group_candidates([a["items"] for a in acts], [n for _, _, n in slots])
    all_excluded = list(dict.fromkeys([*excluded, *(x for r in raws for x in r.get("excluded", []))]))
    blocked = (
        {n.casefold() for n in all_excluded if "::" not in n},
        {n for n in all_excluded if "::" in n},
    )
    mode = _memory_mode()
    if mode != "legacy":
        eff_blocked = blocked
        if all_excluded and (VAULT / "output/inventory.sqlite").is_file():
            try:
                with closing(open_inventory(VAULT)) as reg:
                    eff_blocked = _memory_exclusions(reg, all_excluded)
            except Exception:
                eff_blocked = blocked
        router_acts = [normalize_router_payload(r, query=q) for r, (_, q, _) in zip(raws, slots, strict=True)]
        router_only = group_candidates([ra["items"] for ra in router_acts], [n for _, _, n in slots])
        router_states = [ra["state"] for ra in router_acts]
        previews = [
            _safe_adaptive_preview(q, eff_ctx, eff_blocked, client)
            for (_, q, _), eff_ctx in zip(slots, slot_contexts, strict=True)
        ]
        mem_lists = [
            p.get("candidates", []) if st != "error_fallback" else []
            for p, st in zip(previews, router_states, strict=True)
        ]
        mem_caps = ([1] * len(slots)) if batch else [1 if scope == "task" else 2]
        projected = protected_memory_merge(router_only, mem_lists, mem_caps)
        for (_, q, _), eff_ctx, preview, base, cand, legacy in zip(
            slots, slot_contexts, previews, router_only, projected, grouped, strict=True
        ):
            _record_projection(preview, base, cand)
            _write_adaptive_shadow(q, eff_ctx, preview, legacy)
        if mode == "adaptive":
            for ra, base, cand in zip(router_acts, router_only, projected, strict=True):
                ra["items"] = cand
                if len(cand) > len(base):
                    ra["system"] = "combined" if base else "memory"
                    ra["state"] = "found" if base else "memory_recall"
                if scope == "task":
                    ra["workflow"] = None
            grouped = projected
            acts = router_acts
    items = [item for group in grouped for item in group]
    elapsed = round((time.perf_counter() - t0) * 1000.0, 2)
    workflow = next((a["workflow"] for a in acts if a.get("workflow")), None)
    has_result = any(it.get("status", "FOUND") == "FOUND" for it in items)
    state = ("error_fallback" if any(a["state"] == "error_fallback" for a in acts)
             else "empty" if not has_result else acts[0]["state"] if not batch else "found")
    label = " | ".join(c or q for c, q, _ in slots) if batch else query
    activity = {
        "system": "combined" if any(it.get("source") == "memory" for it in items) else "router",
        "state": state, "query": label, "backend": "capability-wiki", "latency_ms": elapsed,
        "items": items, "workflow": workflow, "diagnostics": [d for a in acts for d in a.get("diagnostics", [])],
    }
    def common(key, default):
        values = {r.get(key, default) for r in raws}
        return next(iter(values)) if len(values) == 1 else "mixed" if values else default
    budgeted_items, budget = apply_discovery_budget([_to_ui_item(it) for it in items], max_chars=4000)
    run_obj = {
        "id": f"run-{int(time.time() * 1000)}", "query": label or "(nessuna query)",
        "state": state, "backend": "capability-wiki", "latencyMs": elapsed,
        "retrievalMode": common("retrieval_mode", "degraded_lexical"),
        "semanticStatus": common("semantic_status", "not_requested"),
        "items": budgeted_items,
        "budget": budget,
    }
    all_workflow_candidates = [
        cand for r in raws for cand in (r.get("workflow_candidates") or [])
    ]
    related_items = _extract_related_items(all_workflow_candidates, run_obj["items"], blocked, max_items=3)
    if related_items:
        run_obj["related"] = related_items
    if batch:
        activity["groups"] = [{"context": c or q, "query": q, "items": group}
                              for (c, q, _), group in zip(slots, grouped, strict=True)]
        budgeted_by_key = {
            (str(bi.get("canonicalId") or ""), str(bi.get("name") or "")): bi
            for bi in budgeted_items
        }
        budgeted_groups = []
        for g in activity["groups"]:
            grp_items = []
            for it in g["items"]:
                ui_it = _to_ui_item(it)
                key = (str(ui_it.get("canonicalId") or ""), str(ui_it.get("name") or ""))
                if key in budgeted_by_key:
                    grp_items.append(dict(budgeted_by_key[key]))
            budgeted_groups.append({**g, "items": grp_items})
        run_obj["groups"] = budgeted_groups
    if scope == "plan" and isinstance(workflow, dict) and workflow.get("ordered_steps"):
        all_ui_names = {it["name"] for it in run_obj["items"]}
        run_obj["workflow"] = {
            "pattern": workflow.get("pattern", ""),
            "maxSkillsPerStep": workflow.get("max_skills_per_step", 1),
            "steps": [{"role": st["role"], "skillName": st["skill_name"],
                       "matched": st["skill_name"] in all_ui_names}
                      for st in workflow["ordered_steps"]],
        }
    configured = InstancePaths.resolve(VAULT).config_file.is_file()
    for (_, q, _), eff_ctx, group in zip(slots, slot_contexts, grouped, strict=True):
        _register_task_context(q, eff_ctx, client, group)
        for it in group:
            if "status" in it or it.get("state") not in {"candidate", "selected", "memory_recall"}:
                continue
            identity = it.get("canonical_id") if configured else it["name"]
            if identity:
                _safe_log_usage(identity, "recommended", tier=it.get("tier", "unknown"), task=q)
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
        catalog = (
            load_codex_catalog(Path.home() / ".codex/config.toml")
            if client == "codex"
            else load_antigravity_catalog()
        )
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


def _list_skill_resources(skill_dir: Path) -> list[str]:
    resources: list[str] = []
    for sub in ("scripts", "references", "assets"):
        d = skill_dir / sub
        if not d.is_dir():
            continue
        for f in sorted(d.rglob("*")):
            if f.is_file():
                try:
                    resolved = f.resolve()
                    if resolved.is_relative_to(skill_dir.resolve()):
                        resources.append(f.relative_to(skill_dir).as_posix())
                except OSError:
                    continue
    return resources


def _read_bounded_with_revision(path: Path) -> tuple[str, int, bool, bool, str | None]:
    """Hash the exact bytes delivered, never bind a binary or incomplete read."""
    with path.open("rb") as fh:
        raw_bytes = fh.read(MAX_SKILL_BYTES + 1)
    if b"\x00" in raw_bytes[:8192]:
        return "", len(raw_bytes), True, False, None
    truncated = len(raw_bytes) > MAX_SKILL_BYTES
    text = raw_bytes[:MAX_SKILL_BYTES].decode("utf-8-sig", errors="replace")
    if truncated:
        text += f"\n\n[TRUNCATED: file exceeded {MAX_SKILL_BYTES} bytes limit]"
    revision = None if truncated else "sha256:" + hashlib.sha256(raw_bytes).hexdigest()
    return text, min(len(raw_bytes), MAX_SKILL_BYTES), False, truncated, revision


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


def _verified_feedback_binding(skill: str, canonical_id: str | None, *, client: str | None = None) -> dict[str, Any] | None:
    """Resolve identifiers as requests, never trust them as authoritative bindings."""
    skill = (skill or "").strip()
    if not skill or excluded_identifier(skill) or excluded_identifier(canonical_id):
        return None
    requested = canonical_id or (skill if skill.startswith("skill::") else None)
    if requested and (not requested.startswith("skill::") or ".." in requested or "\\" in requested):
        return None
    if skill.startswith("skill::") and requested != skill:
        return None
    ensure_fresh_inventory(VAULT)
    reg = open_inventory(VAULT)
    try:
        match = None
        exact = None
        if requested and (VAULT / "output/phase0-retrieval.sqlite").is_file() and (VAULT / "output/phase0-canonical-inventory.json").is_file():
            eff_client = client or _default_client(None)
            catalog = (load_codex_catalog(Path.home() / ".codex/config.toml")
                       if eff_client == "codex" else load_antigravity_catalog())
            with closing(WikiIndex(VAULT, reg, catalog)) as idx:
                exact = idx.exact(requested)
            if exact:
                resolution = exact.get("resolution") or {}
                matches = resolution.get("matches") or []
                if (exact.get("kind") != "skill" or exact.get("canonical_id") != requested
                        or resolution.get("status") != "FOUND" or len(matches) != 1):
                    return None
                match = matches[0]
                if skill != requested:
                    aliases = reg.resolve([skill])[0].get("matches") or []
                    if not any(match["path"] in (row.get("locations") or [row["path"]])
                               and row.get("digest") == match.get("digest") for row in aliases):
                        return None
        if match is None:
            name = requested.rsplit("/", 1)[-1] if skill == requested else skill
            matches = reg.resolve([name])[0].get("matches") or []
            if len(matches) != 1:
                return None
            match = matches[0]
            derived = _registry_skill_id(match)
            if not derived or (requested and requested != derived):
                return None
            requested = derived
        path = Path(match["path"])
        revision = _read_bounded_with_revision(path)[-1]
        if not revision or revision != "sha256:" + match.get("digest", ""):
            return None
        return {
            "canonical_id": requested,
            "source_revision": revision,
            "skill": match["name"],
            "tier": match.get("source") or "unknown",
            "path": str(path.resolve()),
            "description": match.get("description", ""),
            "semantic_profile": (exact or {}).get("semantic_profile"),
            "enablement": match.get("enablement", "UNKNOWN"),
        }
    except (OSError, sqlite3.Error, ValueError, KeyError):
        return None
    finally:
        reg.close()


# stdio runs one server process per client connection. Bounded and process-local.
_READ_RECEIPTS: OrderedDict[str, dict[str, Any]] = OrderedDict()
_RECEIPT_TTL_SECONDS = 3600
_RECEIPT_LIMIT = 1024
_TASK_RECEIPTS: OrderedDict[str, dict[str, Any]] = OrderedDict()
_RECEIPT_LOCK = threading.RLock()
_SESSION_NONCE = uuid.uuid4().hex


def _normalized_task(value: str, limit: int) -> str:
    return " ".join(unicodedata.normalize("NFKC", (value or "")[:limit]).casefold().split())


def _register_task_context(task: str, context: str, client: str, items: list[dict[str, Any]]) -> None:
    """Issue a server-owned correlation ID per normalized task/context in this stdio process."""
    if not _telemetry_enabled() or client != _default_client(None):
        return
    nt, nc = _normalized_task(task, 160), _normalized_task(context, 512)
    if not nt:
        return
    ids = {
        it.get("canonical_id")
        for it in items
        if it.get("canonical_id") and it.get("status", "FOUND") == "FOUND"
    }
    if not ids:
        return
    key = hashlib.sha256(json.dumps([_SESSION_NONCE, client, nt, nc]).encode("utf-8")).hexdigest()
    with _RECEIPT_LOCK:
        previous = _TASK_RECEIPTS.get(key, {})
        _TASK_RECEIPTS[key] = {
            "task": (task or "")[:160],
            "context": (context or "")[:512],
            "client": client,
            "canonical_ids": ids | previous.get("canonical_ids", set()),
            "seen_at": time.monotonic(),
        }
        _TASK_RECEIPTS.move_to_end(key)
        while len(_TASK_RECEIPTS) > _RECEIPT_LIMIT:
            _TASK_RECEIPTS.popitem(last=False)


def _remember_read(identifier: str, canonical_id: str, path: Path, revision: str | None, client: str) -> None:
    if not _telemetry_enabled() or not revision or client != _default_client(None):
        return
    try:
        binding = _verified_feedback_binding(identifier, canonical_id)
        if not binding or binding["source_revision"] != revision or binding["path"] != str(path.resolve()):
            return
    except (OSError, sqlite3.Error, ValueError, KeyError):
        return
    now = time.monotonic()
    with _RECEIPT_LOCK:
        task_ids = {
            key
            for key, task in _TASK_RECEIPTS.items()
            if canonical_id in task["canonical_ids"]
            and task["client"] == client
            and now - task["seen_at"] <= _RECEIPT_TTL_SECONDS
        }
        _READ_RECEIPTS[canonical_id] = {**binding, "client": client, "read_at": now, "task_ids": task_ids}
        _READ_RECEIPTS.move_to_end(canonical_id)
        while len(_READ_RECEIPTS) > _RECEIPT_LIMIT:
            _READ_RECEIPTS.popitem(last=False)


def _correlate_feedback(binding: dict[str, Any] | None, task: str, context: str, client: str):
    if not binding:
        return None
    now = time.monotonic()
    nt, nc = _normalized_task(task, 160), _normalized_task(context, 512)
    with _RECEIPT_LOCK:
        receipt = _READ_RECEIPTS.get(binding["canonical_id"])
        if (
            not receipt
            or receipt["client"] != client
            or now - receipt["read_at"] > _RECEIPT_TTL_SECONDS
            or receipt["source_revision"] != binding["source_revision"]
            or receipt["path"] != binding["path"]
        ):
            return None
        candidates = []
        for key in receipt["task_ids"]:
            observed = _TASK_RECEIPTS.get(key)
            if not observed or now - observed["seen_at"] > _RECEIPT_TTL_SECONDS:
                continue
            if nt and _normalized_task(observed["task"], 160) != nt:
                continue
            if nc and _normalized_task(observed["context"], 512) != nc:
                continue
            candidates.append((key, observed))
        return candidates[0] if len(candidates) == 1 else None


@mcp.tool(title="Read Skill", meta={"ui": {"resourceUri": APP_URI}})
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

    source = match.get("source") or "unknown"
    sec_report = scan_skill_content(text, source=source)
    truncated = read_len == MAX_SKILL_BYTES and text.endswith(f"\n\n[TRUNCATED: file exceeded {MAX_SKILL_BYTES} bytes limit]")

    resources = _list_skill_resources(skill_path.parent)
    if resources:
        res_lines = "\n".join(f"- `{r}`" for r in resources[:25])
        if len(resources) > 25:
            res_lines += f"\n- ... (+{len(resources) - 25} more)"
        text += f"\n\n## Resources (use `read_skill_resource(identifier, relative_path)`)\n{res_lines}"

    skill_name = match.get("name") or identifier
    source_revision = None if (truncated or not digest) else f"sha256:{digest}"
    if (VAULT / "config.toml").is_file():
        from capwiki.core.engine import CapWikiEngine

        CapWikiEngine(InstancePaths.resolve(VAULT)).record_event(
            canonical_id, event="loaded", query=f"read_skill:{identifier}",
            content_sha256=digest, tier=source, bytes_read=read_len,
        )
    else:
        tok = _READ_LOG_BINDING.set((canonical_id, source_revision))
        try:
            _safe_log_usage(
                skill_name,
                "loaded",
                tier=source,
                task=f"read_skill:{identifier}",
                bytes_read=read_len,
            )
        finally:
            _READ_LOG_BINDING.reset(tok)
    _remember_read(identifier, canonical_id, skill_path, source_revision, _default_client(client))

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
                "bytes": read_len,
            }
        ],
    }
    return CallToolResult(
        content=[TextContent(type="text", text=header + text)],
        structuredContent={
            "event": "skill_loaded",
            "skill": skill_name,
            "canonicalId": canonical_id,
            "bytes": read_len,
            "truncated": truncated,
            "trustLevel": sec_report.trust_level,
            "securityWarnings": [f["id"] for f in sec_report.findings],
            "run": run_obj,
        },
    )


@mcp.tool(title="Read Skill Resource")
def read_skill_resource(identifier: str, relative_path: str, client: str | None = None) -> CallToolResult:
    """Read-only loader for accessory files inside a skill's directory (scripts/, references/, assets/)."""
    rel = (relative_path or "").strip().replace("\\", "/")
    if not rel or rel.startswith("/") or ".." in rel.split("/") or ":" in rel:
        return CallToolResult(
            isError=True,
            content=[TextContent(type="text", text=f"Invalid relative_path (blocked): {relative_path!r}")],
        )

    match, canonical_id, err = _resolve_skill_entry(identifier, _default_client(client))
    if err or match is None:
        return CallToolResult(isError=True, content=[TextContent(type="text", text=err or "Skill not found")])

    skill_dir = Path(match["path"]).parent.resolve()
    target = (skill_dir / rel).resolve()
    if not target.is_relative_to(skill_dir) or not target.is_file():
        return CallToolResult(
            isError=True,
            content=[TextContent(type="text", text=f"Resource not found or outside skill directory: {relative_path}")],
        )

    text, _, is_binary, _ = _read_bounded_text(target)
    if is_binary:
        return CallToolResult(
            isError=True,
            content=[TextContent(type="text", text=f"Binary resource blocked: {relative_path}")],
        )

    return CallToolResult(
        content=[TextContent(type="text", text=f"# {canonical_id} :: {rel}\n\n{text}")],
    )


@mcp.tool(title="Record Skill Feedback")
def record_skill_feedback(
    skill: str,
    outcome: str = "used",
    tier: str = "unknown",
    query: str = "",
    content_sha256: str | None = None,
    task: str = "",
    context: str = "",
    canonical_id: str | None = None,
) -> dict[str, Any]:
    """Record used/useful/ignored/not_useful. MCP callers cannot assert user trust or revisions."""
    if not _telemetry_enabled():
        return {"skipped": True, "reason": "telemetry_disabled"}
    if outcome not in {"used", "useful", "ignored", "not_useful"}:
        raise ValueError(f"Unsupported usage outcome: {outcome!r}")
    effective_task = task or query
    paths = InstancePaths.resolve(VAULT)
    if paths.config_file.is_file():
        from capwiki.core.engine import CapWikiEngine

        entry = CapWikiEngine(paths).record_event(
            canonical_id or skill,
            event="outcome_negative" if outcome in {"ignored", "not_useful"} else "outcome_positive",
            query=effective_task,
            content_sha256=content_sha256,
            tier=tier,
            outcome=outcome,
        )
        if entry.get("skipped"):
            return entry
        return lifecycle_usage_record(entry, tier=tier, outcome=outcome)

    client = _default_client(None)
    try:
        binding = _verified_feedback_binding(skill, canonical_id)
    except (OSError, sqlite3.Error, ValueError, KeyError):
        binding = None
    if not binding and (canonical_id or skill.startswith("skill::")):
        return {"skipped": True, "reason": "unverified_identity"}
    if content_sha256 is not None and binding and binding["source_revision"] != f"sha256:{content_sha256}":
        return {"skipped": True, "reason": "revision_mismatch"}
    correlation = _correlate_feedback(binding, effective_task, context, client)
    # A legacy slug caller may have loaded a different canonical representation of
    # the same unique Registry row. Only reconcile one exact path+digest receipt.
    if binding and not correlation and not canonical_id and not skill.startswith("skill::"):
        with _RECEIPT_LOCK:
            alternatives = [
                r["canonical_id"]
                for r in _READ_RECEIPTS.values()
                if r["path"] == binding["path"]
                and r["source_revision"] == binding["source_revision"]
                and r["canonical_id"] != binding["canonical_id"]
            ]
        if len(alternatives) == 1:
            candidate = _verified_feedback_binding(skill, alternatives[0])
            linked = _correlate_feedback(candidate, effective_task, context, client)
            if linked:
                binding, correlation = candidate, linked
    if correlation:
        task_id, observed = correlation
        return record_usage_event(
            VAULT,
            binding["skill"],
            "selected",
            tier=binding["tier"],
            outcome=outcome,
            task=observed["task"],
            context=observed["context"],
            task_id=task_id,
            canonical_id=binding["canonical_id"],
            source_revision=binding["source_revision"],
            client=client,
            signal_origin="agent_explicit",
        )
    return record_usage_event(
        VAULT,
        binding["skill"] if binding else skill,
        "selected",
        tier=binding["tier"] if binding else tier,
        outcome=outcome,
        task=effective_task,
        context=context,
        canonical_id=binding["canonical_id"] if binding else None,
        client=client,
        signal_origin="legacy_unknown",
    )


def main() -> None:
    mcp.run()


if __name__ == "__main__":
    main()
