from __future__ import annotations

import html
import json
import secrets
from pathlib import Path

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse
from starlette.routing import Route

from capwiki.adapters import detect_all_runtimes
from capwiki.config.paths import InstancePaths
from capwiki.core.engine import CapWikiEngine
from capwiki.memory.store import SkillMemoryStore


def _render_dashboard_html(token: str) -> str:
    safe_tok = html.escape(token, quote=True)
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>CapWiki Dashboard</title>
  <style>
    :root {{ font-family: system-ui, -apple-system, sans-serif; color-scheme: light dark; }}
    body {{ max-width: 1040px; margin: 0 auto; padding: 20px; line-height: 1.5; }}
    header {{ display: flex; justify-content: space-between; align-items: center; border-bottom: 1px solid #4444; padding-bottom: 12px; margin-bottom: 16px; }}
    nav button {{ margin-right: 6px; padding: 6px 10px; cursor: pointer; }}
    pre {{ background: #8881; padding: 12px; border-radius: 6px; overflow-x: auto; }}
    .row {{ display: flex; gap: 8px; margin-bottom: 12px; }}
    input {{ flex: 1; padding: 8px; }}
  </style>
</head>
<body>
  <header>
    <strong>CapWiki</strong>
    <nav>
      <button onclick="loadEndpoint('/api/status')">Status</button>
      <button onclick="loadEndpoint('/api/inventory')">Inventory</button>
      <button onclick="loadEndpoint('/api/runtimes')">Integrations</button>
      <button onclick="loadEndpoint('/api/memory')">Memory</button>
      <button onclick="loadEndpoint('/api/doctor')">Diagnostics</button>
    </nav>
  </header>
  <div class="row">
    <input id="q" aria-label="Task" placeholder="Search capabilities..." />
    <input id="context" aria-label="Optional context" placeholder="Optional technology stack..." />
    <button onclick="runSearch()">Search</button>
  </div>
  <pre id="out">Loading...</pre>
  <script>
    const TOKEN = "{safe_tok}";
    async function api(path, opts = {{}}) {{
      const headers = Object.assign({{}}, opts.headers || {{}}, {{ "X-CapWiki-Token": TOKEN }});
      const res = await fetch(path, Object.assign({{}}, opts, {{ headers }}));
      return res.json();
    }}
    async function loadEndpoint(path) {{
      document.getElementById("out").textContent = JSON.stringify(await api(path), null, 2);
    }}
    async function runSearch() {{
      const query = document.getElementById("q").value;
      const context = document.getElementById("context").value;
      const data = await api("/api/search", {{
        method: "POST",
        headers: {{ "Content-Type": "application/json" }},
        body: JSON.stringify({{ query, context }})
      }});
      document.getElementById("out").textContent = JSON.stringify(data, null, 2);
    }}
    loadEndpoint('/api/status');
  </script>
</body>
</html>
"""


def create_app(paths: InstancePaths, *, token: str | None = None) -> tuple[Starlette, str]:
    """Create the localhost-only Starlette app and return (app, session_token)."""
    session_token = token or secrets.token_urlsafe(32)

    def _authorized(request: Request) -> bool:
        return secrets.compare_digest(request.headers.get("X-CapWiki-Token", ""), session_token)

    async def home(_: Request) -> HTMLResponse:
        return HTMLResponse(_render_dashboard_html(session_token))

    async def api_status(request: Request) -> JSONResponse:
        if not _authorized(request):
            return JSONResponse({"error": "unauthorized"}, status_code=401)
        wiki_pages = list(paths.capabilities_dir.glob("*.md")) if paths.capabilities_dir.is_dir() else []
        return JSONResponse(
            {
                "status": "ok",
                "instance_root": str(paths.root),
                "wiki_pages": len(wiki_pages),
                "inventory_db_exists": paths.inventory_db.is_file(),
                "retrieval_db_exists": paths.retrieval_db.is_file(),
            }
        )

    async def api_inventory(request: Request) -> JSONResponse:
        if not _authorized(request):
            return JSONResponse({"error": "unauthorized"}, status_code=401)
        pages = sorted(p.stem for p in paths.capabilities_dir.glob("*.md")) if paths.capabilities_dir.is_dir() else []
        return JSONResponse({"count": len(pages), "items": pages})

    async def api_search(request: Request) -> JSONResponse:
        if not _authorized(request):
            return JSONResponse({"error": "unauthorized"}, status_code=401)
        body = await request.json()
        if not isinstance(body, dict) or any(
            body.get(key) is not None and (not isinstance(body[key], list)
                                           or not all(isinstance(value, str) for value in body[key]))
            for key in ("requested", "excluded")
        ):
            return JSONResponse({"error": "Invalid capability request"}, status_code=400)
        if not isinstance(body.get("context", ""), str):
            return JSONResponse({"error": "Invalid context"}, status_code=400)
        if body.get("scope", "task") not in ("task", "plan") or body.get("fusion", "rrf") not in ("rrf", "weighted_linear"):
            return JSONResponse({"error": "Invalid retrieval options"}, status_code=400)
        query = str(body.get("query", "")).strip()
        engine = CapWikiEngine(paths)
        return JSONResponse(engine.search(query, scope=body.get("scope", "task"), fusion=body.get("fusion", "rrf"),
                                          client=body.get("client", "generic"), requested=body.get("requested"),
                                          excluded=body.get("excluded"), context=body.get("context", "")))

    async def api_sync(request: Request) -> JSONResponse:
        if not _authorized(request):
            return JSONResponse({"error": "unauthorized"}, status_code=401)
        engine = CapWikiEngine(paths)
        summary = engine.scan_and_sync()
        return JSONResponse(summary, status_code=200 if summary["scan_complete"] else 503)

    async def api_wiki_page(request: Request) -> JSONResponse:
        if not _authorized(request):
            return JSONResponse({"error": "unauthorized"}, status_code=401)
        slug = request.path_params["slug"]
        if "/" in slug or "\\" in slug or ".." in slug:
            return JSONResponse({"error": "invalid_slug"}, status_code=400)
        base = paths.capabilities_dir.resolve()
        target = (base / f"{slug}.md").resolve()
        if not target.is_relative_to(base) or not target.is_file():
            return JSONResponse({"error": "not_found"}, status_code=404)
        return JSONResponse({"slug": slug, "content": target.read_text(encoding="utf-8", errors="replace")})

    async def api_memory(request: Request) -> JSONResponse:
        if not _authorized(request):
            return JSONResponse({"error": "unauthorized"}, status_code=401)
        store = SkillMemoryStore.for_instance(paths)
        entries = store._read_entries()
        return JSONResponse({"events_count": len(entries), "recent": entries[-20:]})

    async def api_memory_feedback(request: Request) -> JSONResponse:
        if not _authorized(request):
            return JSONResponse({"error": "unauthorized"}, status_code=401)
        body = await request.json()
        try:
            entry = CapWikiEngine(paths).record_event(
                str(body["canonical_id"]),
                event=body.get("event", "used"),
                query=str(body.get("query", "")),
                content_sha256=str(body.get("content_sha256", "")),
            )
        except (KeyError, ValueError, TypeError) as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)
        return JSONResponse(entry, status_code=409 if entry.get("skipped") else 200)

    async def api_runtimes(request: Request) -> JSONResponse:
        if not _authorized(request):
            return JSONResponse({"error": "unauthorized"}, status_code=401)
        detected = [
            {
                "name": rt.name,
                "mcp_configured": rt.mcp_configured,
                "hooks_supported": rt.hooks_supported,
                "verification_tier": rt.verification_tier,
                "skills_dirs": [str(d) for d in rt.skills_dirs],
            }
            for rt in detect_all_runtimes()
        ]
        return JSONResponse({"runtimes": detected})

    async def api_doctor(request: Request) -> JSONResponse:
        if not _authorized(request):
            return JSONResponse({"error": "unauthorized"}, status_code=401)
        engine = CapWikiEngine(paths)
        return JSONResponse(engine.doctor())

    routes = [
        Route("/", home, methods=["GET"]),
        Route("/api/status", api_status, methods=["GET"]),
        Route("/api/inventory", api_inventory, methods=["GET"]),
        Route("/api/search", api_search, methods=["POST"]),
        Route("/api/sync", api_sync, methods=["POST"]),
        Route("/api/wiki/{slug}", api_wiki_page, methods=["GET"]),
        Route("/api/memory", api_memory, methods=["GET"]),
        Route("/api/memory/feedback", api_memory_feedback, methods=["POST"]),
        Route("/api/runtimes", api_runtimes, methods=["GET"]),
        Route("/api/doctor", api_doctor, methods=["GET"]),
    ]
    return Starlette(routes=routes), session_token


def serve_ui(paths: InstancePaths, *, port: int = 8765) -> None:
    import uvicorn

    app, token = create_app(paths)
    print(f"CapWiki Dashboard running at http://127.0.0.1:{port} (token={token})")
    uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning")
