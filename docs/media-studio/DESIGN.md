# CapWiki Media Studio — Visual Design & Motion Specification

> Single source of truth for colors, typography, safe bounds, camera grammar, and quality gates across all CapWiki audiovisual deliverables (`16:9`, `9:16`, `4:5`, `1:1`, Teasers, Feature Demos, and GitHub Previews).

## 1. Brand Palettes (Derived from Verified Repository SVGs)

### Public Repository (`BVDTRIP/agent-capability-wiki`) — Navy / Cyan
- `--bg-deep`: `#0b1522` (stage ground, opaque `#root` white-flash guard)
- `--bg-canvas`: `#101d2d` (primary world surface, matches `docs/readme-assets/hero-dark.svg`)
- `--bg-surface`: `#1a2e42` (UI cards, terminal/inspector planes)
- `--border-muted`: `#35516b` (inactive connectors, structural hairlines `1.5px`)
- `--accent-primary`: `#65e6ea` (active discovery beam, canonical match, spotlight hub)
- `--accent-warm`: `#f6c67c` (revision-bound Skill Memory & usage feedback signal)
- `--accent-tension`: `#f87171` (Act 1 context-flood / homonym collision only)
- `--ink-primary`: `#f5f7fa` (never `#ffffff` to prevent halation on dark)
- `--ink-secondary`: `#b8c5d5` (quiet context, supporting metadata)
- Light-mode poster tokens: `#edf5fa` canvas, `#087b86` accent, `#17263a` ink, `#b8d2df` border.


## 2. Typography (Deterministic Local Fonts Only)
- Display / UI Sans: `CapWikiSans` (`InterVariable.woff2`, OFL, weights `400 / 500 / 600 / 700`)
- Terminal / Code Mono: `CapWikiMono` (`CascadiaMono.ttf`, OFL, weights `400 / 600`)
- Scale discipline: readable UI text during focus holds `>= 4% H` (`>= 44px` on `1080p`, `>= 54px` on `1080x1920`). Texture-only background text `<= 1.8% H` (never required to read).
- **Never** use `background-clip: text` (invisible in headless capture) or unbundled remote fonts.

## 3. Multi-Format Canvas & Safe Zones (`30 fps` Common Clock)
- `16:9` (`1920×1080`): Optical center `(0.48 W, 0.52 H)`. Safe reading bounds `x ∈ [115, 1805]`, `y ∈ [86, 994]`.
- `9:16` (`1080×1920`, Native Vertical Direction): Social platform safe box `x ∈ [90, 930]`, `y ∈ [200, 1580]` (keeps top `200px`, right `150px` action column, and bottom `340px` caption/UI zone completely clear).
- `4:5` (`1080×1350`): Safe reading bounds `x ∈ [76, 1004]`, `y ∈ [96, 1230]`.
- `1:1` (`1080×1080`): Safe reading bounds `x ∈ [72, 1008]`, `y ∈ [72, 980]`.

## 4. Motion Grammar & Quality Gates (`Motionmaxxing G0–G5` + `WF-Q01`)
- **Zero Page Chrome (`G5`):** No corner brand labels, no chapter counters (`01 / ...`), no timecodes/FPS/BPM HUDs, no deck kickers, no left-headline-beside-right-card slide layouts, no letter-typed headlines.
- **One Hero per Frame (`G4`):** Active proof fragment `>= 55% W` (or intentionally edge-cropped) magnified by virtual camera (`1.5×–2.6×`), never equal 50/50 split panels except deliberate before/after comparison.
- **Measured Curves (`motionmaxxing`):** `softLand` (entries/camera settle), `snapSettle` (hero mark/card arrival), `whip` (pan/push), `accelExit` (departures), `cut-the-curve` (matched-velocity seams with Z scale-sign continuity).
- **Post-Transform Bounds (`WF-Q01`):** Reading-pose tilt `|rotateZ| <= 6°`, `|rotateY| <= 12°`; zero `text_occluded`; zero `data-layout-allow-overflow` bug waivers.
- **Resolved End Hold (`G3`):** `0.6s – 1.4s` static hold at end; final shot `<= 25%` of total duration.
- **Audio Target:** `48 kHz` stereo, two-pass EBU R128 `-14 LUFS`, `<= -1.0 dBTP`, exact `-t` duration trim.
