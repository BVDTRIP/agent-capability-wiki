"""Unified Agent Activity Interface presenter for Graphify Router & Skill Memory.

Renders both Graphify Router results and Skill Memory recalls using a shared,
high-precision visual language with strict state separation:
  searching | memory_recall | found | empty | candidate | selected | loaded | used | error_fallback

Produces:
  - Antigravity inline HTML widget (semantic theme tokens, zero external deps beyond allowlisted Tailwind)
  - Compact Markdown fallback for plain-text surfaces
"""
from __future__ import annotations

import html
import json
import re
from pathlib import Path
from typing import Any

# Strict state taxonomy (never conflates found vs selected vs loaded vs used)
STATES: dict[str, dict[str, str]] = {
    "searching": {"label": "Ricerca", "dot": "var(--primary)", "tone": "var(--primary)"},
    "memory_recall": {"label": "Memoria", "dot": "var(--accent)", "tone": "var(--accent)"},
    "found": {"label": "Trovata", "dot": "var(--muted-foreground)", "tone": "var(--muted-foreground)"},
    "empty": {"label": "Nessun risultato", "dot": "var(--muted-foreground)", "tone": "var(--muted-foreground)"},
    "candidate": {"label": "Candidata", "dot": "var(--muted-foreground)", "tone": "var(--muted-foreground)"},
    "selected": {"label": "Selezionata", "dot": "var(--primary)", "tone": "var(--primary)"},
    "loaded": {"label": "Caricata", "dot": "var(--warning)", "tone": "var(--warning)"},
    "used": {"label": "Utilizzata", "dot": "var(--success)", "tone": "var(--success)"},
    "error_fallback": {"label": "Fallback", "dot": "var(--error)", "tone": "var(--error)"},
}

SYSTEM_META: dict[str, dict[str, str]] = {
    "router": {"name": "Skill Discovery", "badge": "CAPABILITY WIKI", "accent": "var(--primary)"},
    "memory": {"name": "Skill Discovery", "badge": "MEMORY", "accent": "var(--accent)"},
    "combined": {"name": "Skill Discovery", "badge": "CAPABILITY WIKI", "accent": "var(--primary)"},
}


_TRIGGER_CLAUSE_RE = re.compile(
    r"\b(?:use\s+when|use\s+for|whenever|triggers\s+on|trigger\s+when|best\s+for|usa\s+quando|usa\s+per)\b",
    re.IGNORECASE,
)
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.;])\s+|\n+")


def _truncate_preserving_trigger(text: str, max_len: int = 180) -> str:
    clean = " ".join((text or "").split())
    if len(clean) <= max_len:
        return clean
    if max_len <= 0:
        return ""
    parts = [" ".join(seg.split()) for seg in _SENTENCE_SPLIT_RE.split(text or "")]
    parts = [p for p in parts if p]
    trigger_idxs = [i for i, p in enumerate(parts) if _TRIGGER_CLAUSE_RE.search(p)]
    if trigger_idxs:
        # Pack trigger sentence(s) first while whole; fall back if even the first exceeds limit.
        ordered = [parts[i] for i in trigger_idxs] + [
            p for i, p in enumerate(parts) if i not in trigger_idxs
        ]
        if len(ordered[0]) <= max_len:
            out = ordered[0]
            for seg in ordered[1:]:
                if len(out) + 1 + len(seg) <= max_len:
                    out = f"{out} {seg}"
                elif max_len - len(out) > 2:
                    avail = max_len - len(out) - 2  # space + ellipsis
                    out = f"{out} {seg[:avail].rstrip()}…"
                    break
                else:
                    break
            return out
    return clean[: max(0, max_len - 1)].rstrip() + "…"


def _truncate(text: str, max_len: int = 180) -> str:
    return _truncate_preserving_trigger(text, max_len)


def _fallback_wiki_summary(wiki_page: str) -> str:
    if not wiki_page:
        return ""
    p = Path(wiki_page)
    if not p.is_file():
        return ""
    try:
        for line in p.read_text(encoding="utf-8-sig", errors="ignore").splitlines():
            if line.lower().startswith("summary:"):
                return _truncate(line.split(":", 1)[1].strip().strip("\"'"))
    except OSError:
        return ""
    return ""


def _honest_match_reason(rec: dict[str, Any], query: str, backend: str) -> str:
    if rec.get("reason"):
        return str(rec["reason"])
    name = (rec.get("name") or "").casefold()
    q_tokens = [t for t in (query or "").casefold().replace("-", " ").split() if len(t) >= 3]
    matched_in_name = [t for t in q_tokens if t in name]
    engine_label = "FTS5/BM25" if backend == "capability-wiki" else backend
    if matched_in_name:
        return f"{engine_label} su nome ({', '.join(matched_in_name[:3])})"
    return f"{engine_label} su alias/descrizione"
def _infer_tier(canonical_id: str) -> str:
    cid = (canonical_id or "").casefold()
    if "antigravity_active" in cid or "::hot" in cid:
        return "HOT"
    if "plugin_cache" in cid or "plugin" in cid:
        return "PLUGIN"
    if "warm" in cid or "builtin" in cid:
        return "WARM"
    if "cold" in cid or "awesome" in cid:
        return "COLD"
    return "CORE"


def protected_memory_merge(router_groups, memory_groups, memory_limits):
    """Add dedicated MEM slots after ALL router groups are selected.

    The router projection is unchanged, including explicit statuses and homonyms.
    An adaptive memory item requires a canonical ID and cannot claim a router name.
    """
    result = [list(group) for group in router_groups]
    ids = {it.get("canonical_id") for group in router_groups for it in group
           if it.get("canonical_id")}
    names = {(it.get("name") or "").strip().casefold()
             for group in router_groups for it in group}
    for selected, memory, limit in zip(result, memory_groups, memory_limits, strict=True):
        count = 0
        for row in memory:
            if count >= limit:
                break
            cid, name = row.get("canonical_id"), (row.get("name") or "").strip().casefold()
            if not cid or not name or cid in ids or name in names:
                continue
            normalized = normalize_router_payload({}, memory_items=[row])["items"]
            if not normalized:
                continue
            selected.append(normalized[0])
            ids.add(cid)
            names.add(name)
            count += 1
    return result


def normalize_router_payload(
    payload: dict[str, Any],
    *,
    query: str = "",
    loaded_skills: set[str] | None = None,
    used_skills: set[str] | None = None,
    memory_items: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Normalize raw agent_skill_router.py JSON (+ optional Skill Memory items) into a unified activity model."""
    loaded = {s.casefold() for s in (loaded_skills or set())}
    used = {s.casefold() for s in (used_skills or set())}
    selected_names = {
        (s.get("name") or "").casefold()
        for s in payload.get("selected_skills", [])
        if isinstance(s, dict)
    }

    items: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    seen_names: set[str] = set()
    unresolved_names: set[str] = set()

    def duplicate(name, cid, *, explicit=False):
        key = name.casefold()
        if not key:
            return True
        if cid:
            if cid in seen_ids:
                return True
            seen_ids.add(cid)
            seen_names.add(key)
            return False
        if key in unresolved_names or (key in seen_names and not explicit):
            return True
        unresolved_names.add(key)
        return False

    # 1. Explicit requested skills
    for req in payload.get("requested", []):
        name = req.get("requested") or ""
        status = req.get("status", "")
        match0 = (req.get("matches") or [{}])[0]
        cid = match0.get("canonical_id", "") if status == "FOUND" else ""
        if cid:
            name = match0.get("name") or name
        key = name.casefold()
        if duplicate(name, cid, explicit=True):
            continue
        if key in used:
            state = "used"
        elif key in loaded:
            state = "loaded"
        elif status == "FOUND":
            state = "selected"
        elif status in ("CONFLICT", "AMBIGUOUS"):
            state = "error_fallback"
        else:
            state = "empty"
        items.append({
            "status": status or "NOT_FOUND",
            "name": name,
            "source": "router",
            "state": state,
            "tier": _infer_tier(match0.get("source", "")),
            "description": _truncate(match0.get("description", "")),
            "reason": "Richiesta esplicita" if status == "FOUND" else f"Stato: {status or 'NOT_FOUND'}",
            "path": match0.get("path", "") if status == "FOUND" else "",
            "canonical_id": cid,
            "content_sha256": match0.get("digest") if status == "FOUND" and len(req.get("matches", [])) == 1 else None,
            "content_diverged": False,
            "duplicate_namespaces": [],
        })

    # 2. Memory items (if provided)
    for mem in (memory_items or []):
        name = (mem.get("name") or "").strip()
        key = name.casefold()
        if duplicate(name, mem.get("canonical_id")):
            continue
        state = "used" if key in used else ("loaded" if key in loaded else "memory_recall")
        items.append({
            "name": name,
            "source": "memory",
            "state": state,
            "tier": (mem.get("tier") or "MEM").upper(),
            "reason": mem.get("reason") or "Recuperata dalla memoria di sessione",
            "path": mem.get("path", ""),
            "canonical_id": mem.get("canonical_id", ""),
            "content_sha256": mem.get("content_sha256"),
            "possible_ids": mem.get("possible_ids", ()),
            **({"memory_evidence": {k: mem[k] for k in (
                "memory_score", "implicit_component", "explicit_component", "matching_tasks",
                "positive_feedback", "negative_feedback", "implicit_count", "mean_similarity",
                "source_revision", "half_life_days", "window_days",
            ) if k in mem}} if "memory_score" in mem else {}),
        })

    # 3. Router recommendations
    backend = payload.get("backend_used", "capability-wiki")
    for rec in payload.get("recommendations", []):
        name = (rec.get("name") or "").strip()
        key = name.casefold()
        if duplicate(name, rec.get("canonical_id")):
            continue
        if key in used:
            state = "used"
        elif key in loaded:
            state = "loaded"
        elif key in selected_names:
            state = "selected"
        elif rec.get("memory_boost", 0.0) > 0.0:
            state = "memory_recall"
        else:
            state = "candidate"
        match0 = ((rec.get("resolution") or {}).get("matches") or [{}])[0]
        verified_recall = (
            state == "memory_recall" and rec.get("kind") == "skill"
            and (rec.get("resolution") or {}).get("status") == "FOUND"
            and rec.get("canonical_id") and match0.get("digest")
        )
        desc = _truncate(match0.get("description", "")) or _fallback_wiki_summary(rec.get("wiki_page", ""))
        items.append({
            "name": name,
            "source": "memory" if state == "memory_recall" else "router",
            "state": state,
            "tier": _infer_tier(rec.get("canonical_id", "")),
            "description": desc,
            "matched_domain": rec.get("matched_domain"),
            "reason": _honest_match_reason(rec, query, backend),
            "path": match0.get("path", ""),
            "canonical_id": rec.get("canonical_id", ""),
            **({"canonical_source": "router"} if verified_recall else {}),
            "content_sha256": match0.get("digest") if (rec.get("resolution") or {}).get("status") == "FOUND" and rec.get("kind") == "skill" else None,
            "content_diverged": bool(rec.get("content_diverged")),
            "duplicate_namespaces": list(rec.get("duplicate_namespaces") or []),
        })

    has_router = bool(payload.get("recommendations") or payload.get("requested"))
    has_memory = bool(memory_items) or any(item["source"] == "memory" for item in items)
    system = "combined" if (has_router and has_memory) else ("memory" if has_memory and not has_router else "router")

    diagnostics = payload.get("diagnostics") or []
    is_fallback = payload.get("backend_used") == "legacy-fallback" or any(
        isinstance(d, dict) and "UNAVAILABLE" in str(d.get("status", "")) for d in diagnostics
    )
    has_result = any(it.get("status", "FOUND") == "FOUND" for it in items)
    overall_state = "memory_recall" if system == "memory" else "found"
    if is_fallback:
        overall_state = "error_fallback"
    elif not has_result:
        overall_state = "empty"

    return {
        "system": system,
        "state": overall_state,
        "query": query or "",
        "backend": payload.get("backend_used", "capability-wiki"),
        "latency_ms": payload.get("router_ms"),
        "items": items,
        "workflow": payload.get("workflow"),
        "diagnostics": diagnostics,
    }


def _format_md_item(it: dict[str, Any], *, variant: str, scope: str) -> list[str]:
    ist = STATES.get(it.get("state", "candidate"), STATES["candidate"])["label"]
    src = "Memoria" if it.get("source") == "memory" else it.get("tier", "CORE")
    if variant == "minimal":
        return [f"- `{it['name']}` ({src} · {ist})"]
    cid = it.get("canonical_id") or it["name"]
    div_note = ""
    if it.get("content_diverged") and it.get("duplicate_namespaces"):
        other = it["duplicate_namespaces"][0].replace("skill::", "")
        div_note = f" [variante in `{other}`]"
    out = [
        f"- **`{it['name']}`** (`{cid}` · {src}){div_note}"
        if scope == "task"
        else f"- **`{it['name']}`** (`{cid}` · {src} · {ist}){div_note}"
    ]
    if it.get("canonical_source") == "router":
        out[0] += " [ID dal router]"
    if it.get("status"):
        out[0] += f" [{it['status']}]"
    if it.get("description"):
        out.append(f"  - {_truncate(it['description'])}")
    return out


def render_markdown(activity: dict[str, Any], *, variant: str = "unified", scope: str = "plan") -> str:
    """Compact, noise-free Markdown fallback (no ASCII art, no emoji spam, no raw filesystem paths)."""
    sys_info = SYSTEM_META.get(activity.get("system", "router"), SYSTEM_META["router"])
    st_info = STATES.get(activity.get("state", "found"), STATES["found"])
    ms = activity.get("latency_ms")
    meta = f"{sys_info['name']} · {st_info['label']}" + (f" · {ms:.0f} ms" if isinstance(ms, (int, float)) else "")
    lines = [f"**{meta}**"]
    if activity.get("query") and scope != "task":
        lines.append(f"> {activity['query']}")
    groups = activity.get("groups")
    items = activity.get("items", [])
    if isinstance(groups, list) and groups:
        has_any = False
        for grp in groups:
            ctx_label = (grp.get("context") or grp.get("query") or "contesto").strip()
            g_items = grp.get("items") or []
            lines.append(f"\n### {ctx_label}")
            if not g_items:
                lines.append("_Nessuna skill pertinente trovata._")
            else:
                has_any = True
                for it in g_items:
                    lines.extend(_format_md_item(it, variant=variant, scope=scope))
        if has_any and variant != "minimal":
            lines.append(
                "\n_Triage: seleziona tutte le skill davvero pertinenti, scarta le altre senza chiamare `read_skill`, "
                "carica le scelte con `read_skill(identifier)` e applicane realmente le istruzioni nel task._"
            )
    elif not items:
        lines.append("_Nessuna skill pertinente trovata._")
    else:
        for it in items:
            lines.extend(_format_md_item(it, variant=variant, scope=scope))
        if variant != "minimal":
            lines.append(
                "_Triage: seleziona tutte le skill davvero pertinenti, scarta le altre senza chiamare `read_skill`, "
                "carica le scelte con `read_skill(identifier)` e applicane realmente le istruzioni nel task._"
            )
    wf = activity.get("workflow") if scope != "task" else None
    if isinstance(wf, dict) and wf.get("ordered_steps"):
        chain = " → ".join(f"{s['role']}: `{s['skill_name']}`" for s in wf["ordered_steps"])
        lines.append(f"Workflow `{wf.get('pattern')}`: {chain}")
    return "\n".join(lines)


def render_html(activity: dict[str, Any], *, variant: str = "unified") -> str:
    """Render self-contained Antigravity inline HTML widget using semantic theme tokens."""
    sys_info = SYSTEM_META.get(activity.get("system", "router"), SYSTEM_META["router"])
    st_info = STATES.get(activity.get("state", "found"), STATES["found"])
    q = html.escape(activity.get("query", ""))
    ms = activity.get("latency_ms")
    ms_txt = f"{ms:.0f} ms" if isinstance(ms, (int, float)) else "locale"
    items = activity.get("items", [])
    wf = activity.get("workflow")
    diags = activity.get("diagnostics") or []

    rows_html = []
    if not items:
        rows_html.append(
            '<div class="py-2.5 text-[var(--muted-foreground)]">'
            "Nessuna skill pertinente trovata per questa richiesta."
            "</div>"
        )
    else:
        for it in items[:6]:
            st = STATES.get(it.get("state", "candidate"), STATES["candidate"])
            src_label = "MEMORIA" if it.get("source") == "memory" else html.escape(it.get("tier", "CORE"))
            name_esc = html.escape(it.get("name", ""))
            reason_esc = html.escape(it.get("reason", ""))
            reason_block = "" if variant == "minimal" else f'<div class="text-[var(--muted-foreground)] truncate">{reason_esc}</div>'
            rows_html.append(
                f'<div class="py-1.5 flex items-center justify-between gap-2 min-w-0">'
                f'  <div class="flex items-center gap-2 min-w-0">'
                f'    <span class="w-1.5 h-1.5 rounded-full shrink-0" style="background:{st["dot"]}"></span>'
                f'    <div class="min-w-0">'
                f'      <div class="flex items-center gap-1.5 min-w-0">'
                f'        <span class="font-medium truncate">{name_esc}</span>'
                f'        <span class="font-mono text-[11px] px-1.5 rounded border border-[var(--card-border)] text-[var(--muted-foreground)] shrink-0">{src_label}</span>'
                f'      </div>'
                f'      {reason_block}'
                f'    </div>'
                f'  </div>'
                f'  <span class="font-mono text-[11px] shrink-0" style="color:{st["tone"]}">{html.escape(st["label"])}</span>'
                f'</div>'
            )

    wf_html = ""
    if isinstance(wf, dict) and wf.get("ordered_steps"):
        steps_bits = []
        for idx, step in enumerate(wf["ordered_steps"]):
            arrow = '<span class="text-[var(--muted-foreground)]">→</span>' if idx < len(wf["ordered_steps"]) - 1 else ""
            steps_bits.append(
                f'<span class="px-1.5 py-0.5 rounded border border-[var(--card-border)] font-mono text-[11px]">'
                f'{html.escape(step.get("skill_name", ""))}</span>{arrow}'
            )
        wf_html = (
            '<div class="pt-1.5 flex items-center gap-1.5 overflow-x-auto whitespace-nowrap">'
            f'<span class="text-[11px] uppercase tracking-wider text-[var(--muted-foreground)] shrink-0">{html.escape(wf.get("pattern", "workflow"))}</span>'
            + "".join(steps_bits)
            + "</div>"
        )

    diag_json = html.escape(json.dumps({"backend": activity.get("backend"), "diagnostics": diags}, ensure_ascii=False))
    return f"""<!DOCTYPE html>
<html lang="it">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <style>
    :root {{ font-family: system-ui, -apple-system, sans-serif; color-scheme: light dark; }}
    body {{ background: transparent; color: var(--foreground, inherit); margin: 0; padding: 0; font-size: 12px; }}
  </style>
</head>
<body class="bg-transparent text-[var(--foreground)] antialiased p-0 m-0">
  <div class="py-1 space-y-2 min-w-0 text-xs">
    <div class="flex flex-wrap items-center justify-between gap-2 pb-1.5 border-b border-[var(--card-border)]">
      <div class="flex items-center gap-2 min-w-0">
        <span class="w-2 h-2 rounded-full shrink-0" style="background:{st_info['dot']}"></span>
        <span class="font-semibold truncate">{html.escape(sys_info['name'])}</span>
        <span class="font-mono text-[11px] px-1.5 rounded border border-[var(--card-border)] text-[var(--muted-foreground)]">{html.escape(sys_info['badge'])}</span>
      </div>
      <span class="font-mono text-[var(--muted-foreground)] tabular-nums">{html.escape(st_info['label'])} · {ms_txt}</span>
    </div>
    {f'<div class="text-[var(--muted-foreground)] truncate">Query: <span class="text-[var(--foreground)]">{q}</span></div>' if q else ''}
    <div class="divide-y divide-[var(--card-border)] border-y border-[var(--card-border)]">
      {''.join(rows_html)}
    </div>
    {wf_html}
    <details class="text-[11px] text-[var(--muted-foreground)] pt-0.5">
      <summary class="cursor-pointer select-none">Dettagli diagnostici</summary>
      <pre class="mt-1 p-2 rounded border border-[var(--card-border)] overflow-x-auto font-mono">{diag_json}</pre>
    </details>
  </div>
</body>
</html>"""


def write_inline_artifact(activity: dict[str, Any], out_path: Path, *, variant: str = "unified") -> Path:
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(render_html(activity, variant=variant), encoding="utf-8")
    return out_path
