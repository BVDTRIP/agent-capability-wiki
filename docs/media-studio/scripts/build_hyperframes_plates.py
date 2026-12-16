"""Generate Phase-B HyperFrames SVG/GSAP Graph Plates for the Collaborative Hybrid pipeline.

Produces crisp, deterministic, zero-network SVG/GSAP vector plates rendered by HyperFrames 0.9.96
and consumed inside Remotion 4.0.532 multi-format compositions via <OffthreadVideo>.

Plates:
- turn-graph-{16x9,9x16,4x5,1x1}      (4.0s / 120f)  Navy/Cyan Y-Graph crystallization
- ecosystem-world-{16x9,9x16,4x5,1x1} (9.0s / 270f)  Navy/Cyan 5-pillar constellation
- graphify-path-{16x9,9x16}           (6.0s / 180f)  Navy/Cyan BFS depth=2 traversal
"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path
import os

BUILD_ROOT = Path(os.environ.get("CAPWIKI_MEDIA_BUILD", "media-build"))
FONTS_DIR = BUILD_ROOT / "fonts"
VENDOR_DIR = BUILD_ROOT / "vendor"
PLATES_SRC = BUILD_ROOT / "plates-src"
PLATES_OUT = BUILD_ROOT / "plates"
DEMO_COUNT = json.loads((Path(__file__).resolve().parents[1] / "remotion/src/data/dashboard_endpoints.json").read_text(encoding="utf-8"))["endpoints"]["inventory"]["count"]
TRACE_DIR = Path(__file__).resolve().parents[1] / "remotion/src/data"
GRAPH = json.loads((TRACE_DIR / "graph_testing.json").read_text(encoding="utf-8"))
LINT = json.loads((TRACE_DIR / "wiki_ingest_lint.json").read_text(encoding="utf-8"))["lint_result"]
GRAPH_LABEL = f"{GRAPH['node_count']:,} nodes / {GRAPH['edge_count']:,} edges"
WIKI_LABEL = f"{DEMO_COUNT:,} cards / {LINT['broken_links_count']} broken links"


DIMS: dict[str, tuple[int, int]] = {
    "16x9": (1920, 1080),
    "9x16": (1080, 1920),
    "4x5": (1080, 1350),
    "1x1": (1080, 1080),
}


def _copy_assets(proj: Path) -> None:
    assets = proj / "assets"
    (assets / "fonts").mkdir(parents=True, exist_ok=True)
    (assets / "vendor").mkdir(parents=True, exist_ok=True)
    for fn in ("InterVariable.woff2", "CascadiaMono.ttf", "fonts.css"):
        shutil.copy2(FONTS_DIR / fn, assets / "fonts" / fn)
    for fn in ("gsap.min.js",):
        shutil.copy2(VENDOR_DIR / fn, assets / "vendor" / fn)


def _write_project(name: str, W: int, H: int, dur: float, html: str) -> Path:
    proj = PLATES_SRC / name
    if proj.exists():
        shutil.rmtree(proj)
    proj.mkdir(parents=True, exist_ok=True)
    _copy_assets(proj)
    (proj / "index.html").write_text(html, encoding="utf-8")
    (proj / "meta.json").write_text(
        json.dumps({"id": name, "name": name, "width": W, "height": H, "fps": 30}, indent=2),
        encoding="utf-8",
    )
    return proj


def build_turn_graph(aspect: str) -> Path:
    W, H = DIMS[aspect]
    cx, cy = W // 2, H // 2
    dx = int(W * (0.24 if aspect == "16x9" else 0.27))
    dy = int(H * (0.23 if aspect == "16x9" else 0.20 if aspect == "9x16" else 0.24))
    nodes = [
        ("Sources", f"{DEMO_COUNT:,} demo skills", cx - dx, cy - dy),
        ("Registry", "canonical IDs", cx + dx, cy - dy),
        ("Wiki", f"{DEMO_COUNT:,} cards", cx - dx, cy + dy),
        ("Memory", "sha256-bound", cx + dx, cy + dy),
    ]
    edges_svg = "\n".join(
        f'<line class="g-edge" x1="{nx}" y1="{ny}" x2="{cx}" y2="{cy}" stroke="#65e6ea" stroke-width="3.5" stroke-dasharray="900" stroke-dashoffset="900" stroke-linecap="round"/>'
        f'<circle class="g-pulse" cx="{nx}" cy="{ny}" r="7" fill="#65e6ea" opacity="0"/>'
        for _, _, nx, ny in nodes
    )
    node_w = 248 if W >= 1400 else 224
    nodes_svg = "\n".join(
        f'<g class="g-node" transform="translate({nx},{ny})">'
        f'<rect x="{-node_w//2}" y="-42" width="{node_w}" height="84" rx="18" fill="#16283b" stroke="#35516b" stroke-width="2"/>'
        f'<text x="0" y="-4" text-anchor="middle" fill="#f5f7fa" font-family="CapWikiSans, sans-serif" font-size="28" font-weight="700">{label}</text>'
        f'<text x="0" y="24" text-anchor="middle" fill="#65e6ea" font-family="CapWikiMono, monospace" font-size="19">{sub}</text>'
        f"</g>"
        for label, sub, nx, ny in nodes
    )
    pulse_js = "\n".join(
        f'tl.fromTo(".g-pulse:nth-of-type({i+1})", {{ attr: {{ cx: {nx}, cy: {ny} }}, opacity: 0.95 }}, '
        f'{{ attr: {{ cx: {cx}, cy: {cy} }}, opacity: 0.15, duration: 1.4, ease: "power2.inOut", repeat: 1 }}, {1.05 + i*0.14:.2f});'
        for i, (_, _, nx, ny) in enumerate(nodes)
    )
    comp_id = f"turn-graph-{aspect}"
    html = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8" />
<link rel="stylesheet" href="./assets/fonts/fonts.css" />
<style>
  * {{ box-sizing: border-box; margin: 0; padding: 0; }}
  html, body {{ width: {W}px; height: {H}px; overflow: hidden; background: #0b1522; }}
  #plate {{ position: relative; width: {W}px; height: {H}px; background: radial-gradient(ellipse 68% 58% at 50% 50%, #152b42 0%, #0b1522 78%); }}
  .dot-grid {{ position: absolute; inset: -120px; background-image: radial-gradient(rgba(101, 230, 234, 0.14) 1.5px, transparent 1.5px); background-size: 64px 64px; opacity: 0.55; }}
</style>
</head>
<body>
<div id="plate" data-composition-id="{comp_id}" data-start="0" data-duration="4.0" data-width="{W}" data-height="{H}">
  <div class="dot-grid" id="grid"></div>
  <svg id="scene-svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}" xmlns="http://www.w3.org/2000/svg" style="position:relative;z-index:2;">
    <circle id="halo" cx="{cx}" cy="{cy}" r="145" fill="none" stroke="rgba(101,230,234,0.28)" stroke-width="2" stroke-dasharray="8 10"/>
    {edges_svg}
    {nodes_svg}
    <g id="hub" transform="translate({cx},{cy})">
      <rect x="-82" y="-82" width="164" height="164" rx="36" fill="#65e6ea"/>
      <path d="M-36 -34L0 2L36 -34M0 2V42" stroke="#101d2d" stroke-width="11" stroke-linecap="round" stroke-linejoin="round" fill="none"/>
      <circle cx="-36" cy="-34" r="11.5" fill="#101d2d"/>
      <circle cx="36" cy="-34" r="11.5" fill="#101d2d"/>
      <circle cx="0" cy="42" r="11.5" fill="#101d2d"/>
      <circle cx="0" cy="2" r="13" fill="#101d2d"/>
    </g>
  </svg>
</div>
<script src="./assets/vendor/gsap.min.js"></script>
<script>
(() => {{
  const tl = gsap.timeline({{ paused: true }});
  tl.to("#grid", {{ y: -42, duration: 4.0, ease: "none" }}, 0);
  tl.to("#halo", {{ rotation: 36, svgOrigin: "{cx} {cy}", duration: 4.0, ease: "none" }}, 0);
  tl.fromTo("#hub", {{ scale: 1.48, opacity: 0, svgOrigin: "{cx} {cy}" }}, {{ scale: 1.0, opacity: 1, duration: 0.65, ease: "expo.out" }}, 0.0);
  tl.to(".g-edge", {{ strokeDashoffset: 0, duration: 0.9, stagger: 0.10, ease: "power3.out" }}, 0.30);
  tl.fromTo(".g-node", {{ opacity: 0, scale: 0.86, transformOrigin: "50% 50%" }}, {{ opacity: 1, scale: 1, duration: 0.45, stagger: 0.09, ease: "power3.out" }}, 0.68);
  tl.to("#scene-svg", {{ scale: 1.04, transformOrigin: "50% 50%", duration: 3.4, ease: "sine.inOut" }}, 0.6);
  {pulse_js}
  tl.to({{}}, {{ duration: 4.0 }}, 0);
  window.__timelines = window.__timelines || {{}};
  window.__timelines["{comp_id}"] = tl;
}})();
</script>
</body>
</html>
"""
    return _write_project(comp_id, W, H, 4.0, html)


def build_ecosystem_world(aspect: str) -> Path:
    W, H = DIMS[aspect]
    cx, cy = W // 2, H // 2
    if aspect == "16x9":
        pts = [
            ("Wiki Cards", WIKI_LABEL, 360, 310, "#65e6ea"),
            ("Graphify", GRAPH_LABEL, 1560, 310, "#65e6ea"),
            ("CapWiki Core", f"{DEMO_COUNT:,} indexed · hybrid router", cx, cy, "#65e6ea"),
            ("Skill Memory", "sha256 · observed feedback", 360, 770, "#f6c67c"),
            ("Dashboard", "127.0.0.1:8765 · live diagnostics", 1560, 770, "#65e6ea"),
        ]
        card_w, card_h = 440, 118
    elif aspect == "9x16":
        pts = [
            ("Wiki Cards", WIKI_LABEL, cx, 390, "#65e6ea"),
            ("Graphify", GRAPH_LABEL, cx, 640, "#65e6ea"),
            ("CapWiki Core", f"{DEMO_COUNT:,} indexed · hybrid router", cx, 910, "#65e6ea"),
            ("Skill Memory", "sha256 · observed feedback", cx, 1180, "#f6c67c"),
            ("Dashboard", "127.0.0.1:8765 · diagnostics", cx, 1430, "#65e6ea"),
        ]
        card_w, card_h = 660, 112
    else:
        dx = int(W * 0.25)
        dy = int(H * 0.27)
        pts = [
            ("Wiki Cards", WIKI_LABEL, cx - dx, cy - dy, "#65e6ea"),
            ("Graphify", GRAPH_LABEL, cx + dx, cy - dy, "#65e6ea"),
            ("CapWiki Core", f"{DEMO_COUNT:,} indexed · hybrid", cx, cy, "#65e6ea"),
            ("Skill Memory", "sha256 feedback", cx - dx, cy + dy, "#f6c67c"),
            ("Dashboard", "local :8765 status", cx + dx, cy + dy, "#65e6ea"),
        ]
        card_w, card_h = 340, 108

    hub_x, hub_y = pts[2][2], pts[2][3]
    edges_svg = ""
    for i, (_, _, nx, ny, col) in enumerate(pts):
        if i == 2:
            continue
        edges_svg += (
            f'<line class="eco-edge" x1="{hub_x}" y1="{hub_y}" x2="{nx}" y2="{ny}" '
            f'stroke="{col}" stroke-width="3.5" stroke-opacity="0.72" stroke-dasharray="1100" stroke-dashoffset="1100"/>\n'
        )
    cards_svg = ""
    for i, (title, sub, nx, ny, col) in enumerate(pts):
        is_hub = i == 2
        fill = "#1a334a" if is_hub else "#142538"
        stroke = col if is_hub else "#35516b"
        cards_svg += (
            f'<g transform="translate({nx},{ny})"><g class="eco-node" id="eco-{i}">\n'
            f'  <rect class="eco-box" x="{-card_w//2}" y="{-card_h//2}" width="{card_w}" height="{card_h}" rx="20" fill="{fill}" stroke="{stroke}" stroke-width="2.5"/>\n'
            f'  <text x="0" y="-8" text-anchor="middle" fill="#f5f7fa" font-family="CapWikiSans, sans-serif" font-size="{32 if is_hub else 29}" font-weight="700">{title}</text>\n'
            f'  <text x="0" y="28" text-anchor="middle" fill="{col}" font-family="CapWikiMono, monospace" font-size="21">{sub}</text>\n'
            f"</g></g>\n"
        )

    comp_id = f"ecosystem-world-{aspect}"
    html = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8" />
<link rel="stylesheet" href="./assets/fonts/fonts.css" />
<style>
  * {{ box-sizing: border-box; margin: 0; padding: 0; }}
  html, body {{ width: {W}px; height: {H}px; overflow: hidden; background: #0b1522; }}
  #plate {{ position: relative; width: {W}px; height: {H}px; background: radial-gradient(ellipse 70% 60% at 50% 50%, #152b42 0%, #0b1522 78%); }}
  .dot-grid {{ position: absolute; inset: -160px; background-image: radial-gradient(rgba(101, 230, 234, 0.13) 1.5px, transparent 1.5px); background-size: 64px 64px; opacity: 0.55; }}
</style>
</head>
<body>
<div id="plate" data-composition-id="{comp_id}" data-start="0" data-duration="9.0" data-width="{W}" data-height="{H}">
  <div class="dot-grid" id="grid"></div>
  <svg id="eco-svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}" xmlns="http://www.w3.org/2000/svg" style="position:relative;z-index:2;">
    {edges_svg}
    {cards_svg}
  </svg>
</div>
<script src="./assets/vendor/gsap.min.js"></script>
<script>
(() => {{
  const tl = gsap.timeline({{ paused: true }});
  tl.to("#grid", {{ x: -40, y: -56, duration: 9.0, ease: "none" }}, 0);
  tl.fromTo("#eco-2", {{ scale: 1.25, opacity: 0, transformOrigin: "50% 50%" }}, {{ scale: 1.0, opacity: 1, duration: 0.65, ease: "expo.out" }}, 0.0);
  tl.to(".eco-edge", {{ strokeDashoffset: 0, duration: 0.9, stagger: 0.14, ease: "power3.out" }}, 0.45);
  tl.fromTo("#eco-0, #eco-1, #eco-3, #eco-4", {{ opacity: 0, y: 24 }}, {{ opacity: 1, y: 0, duration: 0.55, stagger: 0.16, ease: "power3.out" }}, 0.75);
  // Sequential spotlight pulse across the 4 satellite pillars
  const order = [0, 1, 3, 4];
  order.forEach((idx, k) => {{
    const t0 = 2.0 + k * 1.55;
    const col = idx === 3 ? "#f6c67c" : "#65e6ea";
    tl.to("#eco-" + idx + " .eco-box", {{ attr: {{ stroke: col, "stroke-width": 4 }}, fill: "#1d3852", duration: 0.35, ease: "power2.out" }}, t0);
    tl.to("#eco-" + idx + " .eco-box", {{ attr: {{ stroke: "#35516b", "stroke-width": 2.5 }}, fill: "#142538", duration: 0.45, ease: "power2.inOut" }}, t0 + 1.1);
  }});
  tl.to("#eco-svg", {{ scale: 1.05, transformOrigin: "50% 50%", duration: 8.6, ease: "sine.inOut" }}, 0.4);
  tl.to({{}}, {{ duration: 9.0 }}, 0);
  window.__timelines = window.__timelines || {{}};
  window.__timelines["{comp_id}"] = tl;
}})();
</script>
</body>
</html>
"""
    return _write_project(comp_id, W, H, 9.0, html)


def build_graphify_path(aspect: str) -> Path:
    W, H = DIMS[aspect]
    is_vert = aspect == "9x16"
    cx, cy = W // 2, H // 2
    if is_vert:
        nodes = [
            ("Domain: testing", "BFS root", cx, 420, "#65e6ea"),
            ("playwright-axe-testing", "depth 1 · a11y + e2e", cx, 720, "#65e6ea"),
            ("tdd-workflow", "depth 1 · red-green", cx - 220, 1040, "#b8c5d5"),
            ("pytest-isolation", "depth 1 · fixtures", cx + 220, 1040, "#b8c5d5"),
            ("a11y-aria-audit", "depth 2 · neighbor", cx, 1340, "#f6c67c"),
        ]
        nw = 360
    else:
        nodes = [
            ("Domain: testing", "BFS root · depth=2", 340, cy, "#65e6ea"),
            ("playwright-axe-testing", "depth 1 · a11y + e2e", 920, cy - 170, "#65e6ea"),
            ("tdd-workflow", "depth 1 · red-green", 920, cy + 170, "#b8c5d5"),
            ("pytest-isolation", "depth 2 · fixtures", 1520, cy + 170, "#b8c5d5"),
            ("a11y-aria-audit", "depth 2 · WCAG neighbor", 1520, cy - 170, "#f6c67c"),
        ]
        nw = 340
    links = [(0, 1, "#65e6ea"), (0, 2, "#35516b"), (1, 4, "#f6c67c"), (2, 3, "#35516b"), (1, 2, "#35516b")]
    edges_svg = "\n".join(
        f'<line class="gp-edge" x1="{nodes[a][2]}" y1="{nodes[a][3]}" x2="{nodes[b][2]}" y2="{nodes[b][3]}" '
        f'stroke="{col}" stroke-width="3.5" stroke-dasharray="900" stroke-dashoffset="900"/>'
        for a, b, col in links
    )
    nodes_svg = "\n".join(
        f'<g class="gp-node" transform="translate({x},{y})">'
        f'<rect x="{-nw//2}" y="-46" width="{nw}" height="92" rx="18" fill="#16283b" stroke="{col}" stroke-width="2.5"/>'
        f'<text x="0" y="-6" text-anchor="middle" fill="#f5f7fa" font-family="CapWikiMono, monospace" font-size="24" font-weight="700">{lbl}</text>'
        f'<text x="0" y="25" text-anchor="middle" fill="{col}" font-family="CapWikiSans, sans-serif" font-size="20">{sub}</text>'
        f"</g>"
        for lbl, sub, x, y, col in nodes
    )
    comp_id = f"graphify-path-{aspect}"
    html = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8" />
<link rel="stylesheet" href="./assets/fonts/fonts.css" />
<style>
  * {{ box-sizing: border-box; margin: 0; padding: 0; }}
  html, body {{ width: {W}px; height: {H}px; overflow: hidden; background: #0b1522; }}
  #plate {{ position: relative; width: {W}px; height: {H}px; background: radial-gradient(ellipse 68% 58% at 50% 50%, #152b42 0%, #0b1522 78%); }}
</style>
</head>
<body>
<div id="plate" data-composition-id="{comp_id}" data-start="0" data-duration="6.0" data-width="{W}" data-height="{H}">
  <svg id="gp-svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}" xmlns="http://www.w3.org/2000/svg">
    {edges_svg}
    {nodes_svg}
  </svg>
</div>
<script src="./assets/vendor/gsap.min.js"></script>
<script>
(() => {{
  const tl = gsap.timeline({{ paused: true }});
  tl.fromTo(".gp-node", {{ opacity: 0, scale: 0.85, transformOrigin: "50% 50%" }}, {{ opacity: 1, scale: 1, duration: 0.5, stagger: 0.22, ease: "power3.out" }}, 0.1);
  tl.to(".gp-edge", {{ strokeDashoffset: 0, duration: 0.85, stagger: 0.24, ease: "power3.out" }}, 0.35);
  tl.to("#gp-svg", {{ scale: 1.05, transformOrigin: "50% 50%", duration: 5.5, ease: "sine.inOut" }}, 0.5);
  tl.to({{}}, {{ duration: 6.0 }}, 0);
  window.__timelines = window.__timelines || {{}};
  window.__timelines["{comp_id}"] = tl;
}})();
</script>
</body>
</html>
"""
    return _write_project(comp_id, W, H, 6.0, html)


def render_plate(proj: Path, out_mp4: Path, force: bool = False) -> None:
    if not force and out_mp4.exists() and out_mp4.stat().st_size > 10_000:
        print("Skipping existing:", out_mp4.name, flush=True)
        return
    out_mp4.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        "hyperframes",
        "render",
        str(proj),
        "-o",
        str(out_mp4),
        "--fps",
        "30",
        "--quality",
        "high",
    ]
    print("Rendering:", out_mp4.name, flush=True)
    subprocess.run(cmd, check=True, shell=True)


def main() -> None:
    render = "--render" in sys.argv
    force = "--force" in sys.argv
    projects: list[tuple[Path, Path]] = []
    for asp in ("16x9", "9x16", "4x5", "1x1"):
        p1 = build_turn_graph(asp)
        projects.append((p1, PLATES_OUT / f"turn-graph-{asp}.mp4"))
        p2 = build_ecosystem_world(asp)
        projects.append((p2, PLATES_OUT / f"ecosystem-world-{asp}.mp4"))
    for asp in ("16x9", "9x16"):
        p3 = build_graphify_path(asp)
        projects.append((p3, PLATES_OUT / f"graphify-path-{asp}.mp4"))
    print(f"Built {len(projects)} HyperFrames plate projects in {PLATES_SRC}")
    if render:
        for proj, out_mp4 in projects:
            render_plate(proj, out_mp4, force=force)
        print(f"Rendered {len(projects)} HyperFrames plates to {PLATES_OUT}")


if __name__ == "__main__":
    main()
