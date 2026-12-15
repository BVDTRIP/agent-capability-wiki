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
from contextlib import closing
from pathlib import Path
from typing import Annotated, Any

from pydantic import Field

from fastmcp import FastMCP
from mcp.types import CallToolResult, TextContent

from capwiki.config.paths import InstancePaths
from capwiki.config.settings import CapWikiConfig
from capwiki.mcp.activity_presenter import normalize_router_payload, render_markdown
from capwiki.core.client_inventory import load_antigravity_catalog, load_codex_catalog
from capwiki.core.feedback import lifecycle_usage_record, recall_memory_skills, record_usage_event
from capwiki.core.inventory import ensure_fresh_inventory, open_inventory
from capwiki.core.registry import Registry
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


_KNOWN_CLIENTS = {"antigravity", "codex", "claude_code", "opencode", "gemini_cli", "cursor", "generic"}


def _default_client(client: str | None) -> str:
    val = (client or os.environ.get("ACW_CLIENT") or "").strip().lower()
    return val if val in _KNOWN_CLIENTS else "generic"


@mcp.tool(title="Skill Discovery", meta=SEARCH_UI_META)
def search_skills(
    query: Annotated[
        str,
        Field(
            description=(
                "Concise technical keywords in ENGLISH describing the task or sub-task "
                "(e.g. 'accessibility a11y aria keyboard contrast', 'parallel subagents'). "
                "ALWAYS translate non-English user requests into English keywords."
            )
        ),
    ] = "",
    scope: Annotated[
        str,
        Field(
            description=(
                "'task' (default: top-3 compact, no macro-workflow — use for specific tasks and subagents) "
                "or 'plan' (top-5 + ordered Workflow steps — use when planning multi-phase work)."
            )
        ),
    ] = "task",
    client: str | None = None,
    limit: int | None = None,
    requested: list[str] | None = None,
    excluded: list[str] | None = None,
) -> CallToolResult:
    """Search local Agent Capability Wiki skills and render the unified Astryx Skill Discovery UI.

    Use scope='plan' when planning multi-phase work (top-5 + Workflow steps).
    Use scope='task' (default) for targeted tasks and subagents (top-3 compact, no workflow noise).
    Always pass concise English technical keywords in `query`.
    """
    eff_client = _default_client(client)
    scope_norm = "plan" if (scope or "").strip().lower() == "plan" else "task"
    eff_limit = limit if (isinstance(limit, int) and limit > 0) else (5 if scope_norm == "plan" else 3)

    t0 = time.perf_counter()
    inst_paths = InstancePaths.resolve(VAULT)
    if inst_paths.retrieval_db.is_file() and not (VAULT / "output/inventory.sqlite").is_file():
        from capwiki.core.engine import CapWikiEngine

        eng_res = CapWikiEngine(inst_paths).search(
            query,
            client=eff_client,
            scope=scope_norm,
            requested=requested,
            excluded=excluded,
            top_k=eff_limit,
        )
        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        items = [
            {
                "name": it["name"],
                "provenance": "MEM" if it.get("memory_boost", 0.0) > 0 else it.get("tier", "CORE").upper(),
                "state": "memory_recall" if it.get("memory_boost", 0.0) > 0 else "candidate",
                "reason": it.get("description") or it.get("reason", ""),
                "canonicalId": it.get("canonical_id", ""),
            }
            for it in eng_res["items"] if it.get("usable", True)
        ]
        activity = {
            "state": "empty" if not items else "found",
            "backend": f"capwiki-{eng_res['retrieval_mode']}",
            "latency_ms": elapsed_ms,
            "query": query or "(nessuna query)",
            "items": [
                {
                    "name": it["name"],
                    "tier": it["provenance"],
                    "state": it["state"],
                    "description": it["reason"],
                    "canonical_id": it["canonicalId"],
                }
                for it in items
            ],
            "workflow": None,
        }
        run_obj: dict[str, Any] = {
            "id": f"run-{int(time.time() * 1000)}",
            "query": query or "(nessuna query)",
            "state": activity["state"],
            "backend": activity["backend"],
            "latencyMs": elapsed_ms,
            "items": items,
        }
        md = render_markdown(activity, variant="unified", scope=scope_norm)
        return CallToolResult(
            content=[TextContent(type="text", text=md)],
            structuredContent={"run": run_obj},
        )

    ensure_fresh_inventory(VAULT)
    reg = open_inventory(VAULT)
    try:
        catalog = (
            load_codex_catalog(Path.home() / ".codex/config.toml")
            if eff_client == "codex"
            else load_antigravity_catalog()
        )
        payload = {
            "task": query,
            "requested": requested or [],
            "excluded": excluded or [],
            "discover_additional": True,
        }
        memory_limit = 1 if scope_norm == "task" else 2
        if inst_paths.config_file.is_file():
            with closing(WikiIndex(VAULT, reg, catalog)) as index:
                index.ensure()
                raw = route_structured(reg, VAULT / "wiki/entities/capabilities", payload,
                                       limit=eff_limit, client_catalog=catalog, wiki_index=index)

                def validate(cid, digest):
                    match = verified_skill_binding(reg, index, cid, excluded or [])
                    if match and match["digest"] == digest:
                        return {"name": match["name"], "canonical_id": cid, "path": match["path"], "content_sha256": digest}
                    return None

                memory_items = recall_memory_skills(VAULT, query, limit=memory_limit, validate=validate)
        else:
            raw = route_structured(reg, VAULT / "wiki/entities/capabilities", payload,
                                   limit=eff_limit, client_catalog=catalog)
            memory_items = recall_memory_skills(VAULT, query, limit=memory_limit)
    finally:
        reg.close()

    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    raw["backend_used"] = "capability-wiki"
    raw["router_ms"] = elapsed_ms

    activity = normalize_router_payload(raw, query=query, memory_items=memory_items)
    if scope_norm == "task":
        activity["workflow"] = None

    run_obj: dict[str, Any] = {
        "id": f"run-{int(time.time() * 1000)}",
        "query": query or "(nessuna query)",
        "state": activity["state"],
        "backend": activity["backend"],
        "latencyMs": elapsed_ms,
        "items": [
            {
                "name": it["name"],
                "provenance": "MEM" if it.get("source") == "memory" else it.get("tier", "CORE"),
                "state": it["state"],
                "reason": it.get("description") or it.get("reason", ""),
                "canonicalId": it.get("canonical_id", ""),
                "contentSha256": it.get("content_sha256") if it.get("canonical_id") else None,
            }
            for it in activity["items"][:eff_limit]
        ],
    }
    wf = activity.get("workflow")
    if scope_norm == "plan" and isinstance(wf, dict) and wf.get("ordered_steps"):
        run_obj["workflow"] = {
            "pattern": wf.get("pattern", ""),
            "maxSkillsPerStep": wf.get("max_skills_per_step", 1),
            "steps": [
                {"role": s["role"], "skillName": s["skill_name"], "matched": s["skill_name"] in {i["name"] for i in run_obj["items"]}}
                for s in wf["ordered_steps"]
            ],
        }

    for it in activity["items"][:eff_limit]:
        if it.get("state") in {"candidate", "selected", "memory_recall"}:
            identity = it.get("canonical_id") if inst_paths.config_file.is_file() else it["name"]
            if identity:
                _safe_log_usage(identity, "recommended", tier=it.get("tier", "unknown"), task=query)

    md = render_markdown(activity, variant="unified", scope=scope_norm)
    return CallToolResult(
        content=[TextContent(type="text", text=md)],
        structuredContent={"run": run_obj},
    )


def _resolve_skill_entry(identifier: str, client: str) -> tuple[dict[str, Any] | None, str, str | None]:
    ident = (identifier or "").strip()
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
        structuredContent={"run": run_obj},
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
def record_skill_feedback(skill: str, outcome: str = "used", tier: str = "unknown", query: str = "", content_sha256: str | None = None) -> dict[str, Any]:
    """Record a single revision-bound outcome in the original usage ledger."""
    if not _telemetry_enabled():
        return {"skipped": True, "reason": "telemetry_disabled"}
    if outcome not in {"used", "useful", "ignored"}:
        raise ValueError(f"Unsupported usage outcome: {outcome!r}")
    from capwiki.core.engine import CapWikiEngine

    paths = InstancePaths.resolve(VAULT)
    if not paths.config_file.is_file():
        return record_usage_event(VAULT, skill, "selected", tier=tier, outcome=outcome, task=query)
    entry = CapWikiEngine(paths).record_event(
        skill, event="outcome_negative" if outcome == "ignored" else "outcome_positive",
        query=query, content_sha256=content_sha256, tier=tier, outcome=outcome,
    )
    if entry.get("skipped"):
        return entry
    return lifecycle_usage_record(entry, tier=tier, outcome=outcome)


def main() -> None:
    mcp.run()


if __name__ == "__main__":
    main()
