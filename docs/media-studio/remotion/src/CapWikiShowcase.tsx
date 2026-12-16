import React from "react";
import {
  AbsoluteFill,
  Audio,
  OffthreadVideo,
  Sequence,
  staticFile,
  useCurrentFrame,
} from "remotion";
import { M, lerp, progress, typeText } from "./motionmaxxing";
import {
  AspectKey,
  BrandLockup,
  FONT_CSS,
  LayoutMetrics,
  OversizedCursor,
  PUBLIC_THEME,
  WorldGround,
  getLayout,
} from "./primitives";

import searchA11y from "./data/search_react_a11y.json";
import dashboard from "./data/dashboard_endpoints.json";
import readA11y from "./data/read_skill_a11y.json";
import searchPg from "./data/search_postgres_exclusion.json";
import searchAbstain from "./data/search_abstain.json";
import setupPlan from "./data/setup_plan.json";
import mcpRun from "./data/mcp_astryx_run.json";

const demoSkillCount = dashboard.endpoints.inventory.count.toLocaleString("en-US");

const PILLS = [
  "postgres-migration-safety",
  "mysql-schema-ops",
  "a11y-aria-audit",
  "css-layout-inspector",
  "tdd-workflow",
  "pytest-isolation",
  "js-heap-profiler",
  "linux-oom-triage",
  "oauth2-pkce-review",
  "secret-scanning-guard",
  "ci-release-gate",
  "docker-multistage-slim",
  "openapi-contract-diff",
  "graphql-n-plus-one",
  "react-focus-management",
  "playwright-axe-testing",
  "obsidian-vault-linking",
  "mcp-server-contract",
];

const CONFLICTS = new Set(["mysql-schema-ops", "css-layout-inspector", "linux-oom-triage"]);

// S1 (0..195f): Scattered Skills -> Context Flood -> Z-pull exit
const Scene1Hook: React.FC<{ layout: LayoutMetrics }> = ({ layout }) => {
  const f = useCurrentFrame();
  const exitP = M.accelExit(progress(f, 180, 195));
  const fieldScale =
    lerp(1.06, 0.96, M.softInOut(progress(f, 0, 180))) * lerp(1, 0.78, exitP);
  const fieldOpacity = lerp(lerp(0.9, 0.42, progress(f, 24, 60)), 0.1, exitP);

  const words = [demoSkillCount, "demo", "skills.", "One", "context."];
  const onsets = [24, 29, 34, 48, 54];
  const subE = M.softLand(progress(f, 82, 102));

  const cols = layout.aspect === "16x9" ? 3 : 2;
  const colSpan = layout.aspect === "16x9" ? 500 : 410;
  const xStart = layout.aspect === "16x9" ? 240 : 108;
  const yStart = layout.aspect === "9x16" ? 260 : 140;
  const rowSpan = layout.aspect === "9x16" ? 142 : layout.isCompact ? 114 : 122;

  return (
    <AbsoluteFill style={{ overflow: "hidden" }}>
      <AbsoluteFill
        style={{
          transform: `scale(${fieldScale})`,
          opacity: fieldOpacity,
          filter: exitP > 0 ? `blur(${exitP * 10}px)` : undefined,
        }}
      >
        {PILLS.slice(0, layout.aspect === "1x1" ? 14 : 18).map((name, i) => {
          const e = M.softLand(progress(f, 4 + i * 3, 18 + i * 3));
          const px = xStart + (i % cols) * colSpan + ((i * 29) % 36) - 18;
          const py = yStart + Math.floor(i / cols) * rowSpan + ((i * 19) % 20) - 10;
          const isConf = CONFLICTS.has(name);
          const drift = lerp(0, (i % 2 === 0 ? -1 : 1) * 14, progress(f, 0, 180));
          return (
            <div
              key={name}
              style={{
                position: "absolute",
                left: px,
                top: py,
                padding: "11px 20px",
                borderRadius: 12,
                background: isConf ? "rgba(66,26,36,0.82)" : "rgba(26,46,66,0.84)",
                border: `1.5px solid ${isConf ? "rgba(248,113,113,0.78)" : "#35516b"}`,
                fontFamily: '"CapWikiMono", monospace',
                fontSize: layout.monoSize - 1,
                color: isConf ? "#fca5a5" : "#b8c5d5",
                opacity: e,
                transform: `translate3d(${drift}px, ${(1 - e) * 38}px, 0) scale(${lerp(0.92, 1, e)})`,
              }}
            >
              {name}
            </div>
          );
        })}
      </AbsoluteFill>

      <div
        style={{
          position: "absolute",
          left: layout.cardLeft,
          width: layout.cardWidth,
          top: layout.aspect === "9x16" ? 730 : layout.aspect === "4x5" ? 540 : 410,
          display: "flex",
          flexDirection: "column",
          alignItems: "center",
          gap: 24,
          transform: `scale(${lerp(1, 0.8, exitP)})`,
          opacity: 1 - exitP,
        }}
      >
        <div
          style={{
            display: "flex",
            flexWrap: "wrap",
            justifyContent: "center",
            gap: "10px 22px",
            fontFamily: '"CapWikiSans", sans-serif',
            fontSize: layout.h1Size,
            fontWeight: 700,
            letterSpacing: "-0.04em",
            lineHeight: 1.08,
            textShadow: "0 18px 54px rgba(5,11,18,0.95)",
          }}
        >
          {words.map((w, i) => {
            const e = M.softLand(progress(f, onsets[i], onsets[i] + 14));
            return (
              <span
                key={i}
                style={{
                  display: "inline-block",
                  color: i >= 3 ? PUBLIC_THEME.accent : PUBLIC_THEME.inkPrimary,
                  opacity: e,
                  transform: `translate3d(0, ${(1 - e) * 56}px, 0)`,
                }}
              >
                {w}
              </span>
            );
          })}
        </div>

        <div
          style={{
            fontFamily: '"CapWikiMono", monospace',
            fontSize: layout.bodySize,
            color: PUBLIC_THEME.inkSecondary,
            background: "rgba(11, 21, 34, 0.86)",
            border: "1.5px solid #35516b",
            padding: "12px 24px",
            borderRadius: 14,
            opacity: subE,
            transform: `translate3d(0, ${(1 - subE) * 20}px, 0)`,
            textAlign: "center",
          }}
        >
          {demoSkillCount} indexed demo skills across local sources
        </div>
      </div>
    </AbsoluteFill>
  );
};

// S2 (195..360f): CapWiki Layer — HyperFrames SVG/GSAP Graph Plate + Thesis
const Scene2Turn: React.FC<{ layout: LayoutMetrics }> = ({ layout }) => {
  const f = useCurrentFrame();
  const exitP = M.accelExit(progress(f, 150, 165));
  const titleE = M.softLand(progress(f, 34, 52));
  const titleFade = 1 - progress(f, 142, 158);

  return (
    <AbsoluteFill
      style={{
        transform: `translate3d(${-exitP * 240}px, 0, 0) scale(${lerp(1, 0.94, exitP)})`,
        opacity: 1 - exitP * 0.85,
        filter: exitP > 0 ? `blur(${exitP * 10}px)` : undefined,
      }}
    >
      <OffthreadVideo
        src={staticFile(`plates/turn-graph-${layout.aspect}.mp4`)}
        muted
        style={{ width: "100%", height: "100%", objectFit: "cover" }}
      />
      <div
        style={{
          position: "absolute",
          left: layout.cardLeft,
          width: layout.cardWidth,
          bottom: layout.aspect === "9x16" ? 370 : 76,
          textAlign: "center",
          fontFamily: '"CapWikiSans", sans-serif',
          fontSize: layout.isCompact ? 44 : 52,
          fontWeight: 700,
          letterSpacing: "-0.03em",
          color: PUBLIC_THEME.inkPrimary,
          textShadow: "0 14px 40px rgba(5,11,18,0.92)",
          opacity: titleE * titleFade,
          transform: `translate3d(0, ${(1 - titleE) * 26}px, 0)`,
        }}
      >
        Index locally. <span style={{ color: PUBLIC_THEME.accent }}>Route by task.</span>
      </div>
    </AbsoluteFill>
  );
};

// S3 (360..615f, 255f): CLI Discovery + Virtual Camera + Oversized Cursor Click on Row 1
const Scene3Discovery: React.FC<{ layout: LayoutMetrics }> = ({ layout }) => {
  const f = useCurrentFrame();
  const items = searchA11y.parsed.items.slice(0, 3);
  const cmdFull =
    layout.aspect === "16x9"
      ? 'capwiki search "accessibility aria keyboard contrast" --context React'
      : 'capwiki search "accessibility aria" --context React';
  const latencyMs = Math.round(mcpRun.result.structuredContent.run.latencyMs);

  const cardEnter = M.whip(progress(f, 0, 14));
  const visibleCmd = typeText(cmdFull, f, 12, 92);

  // Camera starts magnified on command bar, snaps back at f106..f124, then gently pushes toward Row 1
  const camPull = M.softLand(progress(f, 106, 126));
  const camDrift = lerp(1.0, 1.045, progress(f, 126, 250));
  const camScale = lerp(layout.isVert ? 1.07 : 1.10, 1.0, camPull) * camDrift;
  const camY = lerp(layout.isVert ? 60 : 50, 0, camPull);

  // Oversized cursor enters f202..f236, hovers 6f (f236..f242), clicks Row 1 at f248
  const curMove = M.glide(progress(f, 202, 236));
  const curPress = M.whip(progress(f, 246, 252));
  const row1TargetX = layout.cardLeft + Math.round(layout.cardWidth * 0.34);
  const row1TargetY = layout.cardTop + (layout.isVert ? 335 : 270);
  const curX = lerp(layout.W + 80, row1TargetX, curMove);
  const curY = lerp(layout.H + 80, row1TargetY, curMove);
  const curScale = lerp(1.55, 1.0, curMove) * lerp(1.0, 0.82, curPress);
  const curRot = lerp(-18, 0, curMove);
  const hoverGlow = progress(f, 234, 242);
  const targetSquash = lerp(1.0, 0.96, progress(f, 248, 253));

  return (
    <AbsoluteFill style={{ overflow: "hidden" }}>
      <AbsoluteFill
        style={{
          transformOrigin: "50% 36%",
          transform: `translate3d(${(1 - cardEnter) * 190}px, ${camY}px, 0) scale(${camScale})`,
          opacity: cardEnter,
        }}
      >
        <div
          style={{
            position: "absolute",
            left: layout.cardLeft,
            top: layout.cardTop,
            width: layout.cardWidth,
            background: PUBLIC_THEME.bgCanvas,
            border: `2px solid ${PUBLIC_THEME.borderMuted}`,
            borderRadius: 22,
            padding: `${layout.padY}px ${layout.padX}px`,
            boxShadow: "0 36px 96px rgba(4,10,18,0.74)",
          }}
        >
          <div
            style={{
              display: "flex",
              alignItems: "baseline",
              gap: 14,
              fontFamily: '"CapWikiMono", monospace',
              fontSize: layout.cmdSize,
              lineHeight: 1.35,
              color: PUBLIC_THEME.inkPrimary,
              paddingBottom: 22,
              borderBottom: "1.5px solid #243b52",
            }}
          >
            <span style={{ color: PUBLIC_THEME.accent, fontWeight: 700 }}>$</span>
            <span style={{ whiteSpace: "pre-wrap", wordBreak: "break-word" }}>
              {visibleCmd}
              <span
                style={{
                  display: "inline-block",
                  width: 12,
                  height: layout.cmdSize + 2,
                  background: PUBLIC_THEME.accent,
                  verticalAlign: "middle",
                  marginLeft: 4,
                  opacity: f < 98 || Math.floor(f / 8) % 2 === 0 ? 1 : 0,
                }}
              />
            </span>
          </div>

          <div
            style={{
              display: "flex",
              justifyContent: "space-between",
              flexWrap: "wrap",
              gap: 12,
              padding: "18px 0 12px",
              fontFamily: '"CapWikiMono", monospace',
              fontSize: layout.monoSize,
              color: PUBLIC_THEME.accent,
              opacity: M.softLand(progress(f, 110, 122)),
            }}
          >
            <span>hybrid · local_hash · {latencyMs} ms</span>
            <span>{searchA11y.parsed.items.length} of {demoSkillCount} · 0 bodies loaded</span>
          </div>

          {items.map((it, idx) => {
            const re = M.softLand(progress(f, 118 + idx * 7, 132 + idx * 7));
            const isTop = idx === 0;
            return (
              <div
                key={it.canonical_id}
                style={{
                  padding: layout.isCompact ? "18px 20px" : "20px 24px",
                  marginTop: 14,
                  borderRadius: 14,
                  background: isTop ? PUBLIC_THEME.bgSurfaceHi : PUBLIC_THEME.bgSurface,
                  border: `2px solid ${isTop ? PUBLIC_THEME.accent : "#2c4660"}`,
                  boxShadow:
                    isTop && hoverGlow > 0
                      ? `0 0 ${Math.round(hoverGlow * 32)}px rgba(101, 230, 234, ${0.42 * hoverGlow})`
                      : undefined,
                  opacity: re,
                  transform: `translate3d(0, ${(1 - re) * 28}px, 0) scale(${isTop ? targetSquash : 1})`,
                }}
              >
                <div
                  style={{
                    display: "flex",
                    justifyContent: "space-between",
                    alignItems: "baseline",
                    gap: 12,
                    flexWrap: "wrap",
                  }}
                >
                  <span
                    style={{
                      fontSize: layout.rowTitleSize,
                      fontWeight: 700,
                      color: PUBLIC_THEME.inkPrimary,
                    }}
                  >
                    {it.name}
                  </span>
                  <span
                    style={{
                      fontFamily: '"CapWikiMono", monospace',
                      fontSize: layout.monoSize - 1,
                      color: PUBLIC_THEME.accent,
                    }}
                  >
                    {it.canonical_id}
                  </span>
                </div>
                <div
                  style={{
                    marginTop: 8,
                    fontSize: layout.bodySize - 1,
                    color: PUBLIC_THEME.inkSecondary,
                    lineHeight: 1.35,
                  }}
                >
                  {it.description}
                </div>
              </div>
            );
          })}
        </div>
      </AbsoluteFill>

      {f >= 202 && (
        <OversizedCursor
          size={layout.cursorSize}
          x={curX}
          y={curY}
          scale={curScale}
          rot={curRot}
        />
      )}
    </AbsoluteFill>
  );
};

// S4 (615..915f, 300f): MCP Skill Discovery + Causal read_skill + sha256 amber lock
const Scene4Climax: React.FC<{ layout: LayoutMetrics }> = ({ layout }) => {
  const f = useCurrentFrame();
  // Part A (0..120f): Authentic MCP tool call & Astryx Skill Discovery card
  // Part B (120..300f): read_skill("skill::a11y-aria-audit") + 585 B WCAG 2.2 AA checklist + sha256 lock
  const showPartA = f < 126;
  const partAExit = M.accelExit(progress(f, 112, 126));
  const partBEnter = M.snapSettle(progress(f, 120, 134));
  const partBExit = M.accelExit(progress(f, 286, 300));
  const shaE = M.snapSettle(progress(f, 190, 206));
  const driftA = lerp(1.0, 1.04, progress(f, 0, 112));
  const driftB = lerp(1.0, 1.055, progress(f, 126, 286));

  const lines = [
    "1. Verify logical Tab / Shift+Tab order and visible focus rings.",
    "2. Confirm interactive controls expose accessible names & ARIA states.",
    "3. Check WCAG 2.2 AA contrast >= 4.5:1 across light and dark modes.",
    "4. Run automated axe-core checks on rendered DOM snapshots.",
  ];

  return (
    <AbsoluteFill style={{ overflow: "hidden" }}>
      {showPartA && (
        <AbsoluteFill
          style={{
            transform: `translate3d(${-partAExit * 180}px, 0, 0) scale(${driftA * lerp(1, 0.94, partAExit)})`,
            opacity: 1 - partAExit,
          }}
        >
          <div
            style={{
              position: "absolute",
              left: layout.cardLeft,
              top: layout.cardTop,
              width: layout.cardWidth,
              background: PUBLIC_THEME.bgCanvas,
              border: `2px solid ${PUBLIC_THEME.accent}`,
              borderRadius: 22,
              padding: `${layout.padY}px ${layout.padX}px`,
              boxShadow: "0 36px 96px rgba(4,10,18,0.78)",
            }}
          >
            <div
              style={{
                display: "flex",
                justifyContent: "space-between",
                alignItems: "center",
                flexWrap: "wrap",
                gap: 14,
                paddingBottom: 20,
                borderBottom: "1.5px solid #29435c",
              }}
            >
              <span
                style={{
                  fontFamily: '"CapWikiMono", monospace',
                  fontSize: layout.cmdSize - 4,
                  color: PUBLIC_THEME.accent,
                  fontWeight: 700,
                }}
              >
                MCP · search_skills(context="React TypeScript")
              </span>
              <span
                style={{
                  fontFamily: '"CapWikiMono", monospace',
                  fontSize: layout.monoSize,
                  color: "#101d2d",
                  background: PUBLIC_THEME.accent,
                  padding: "6px 16px",
                  borderRadius: 10,
                  fontWeight: 700,
                }}
              >
                Trovata · {Math.round(mcpRun.result.structuredContent.run.latencyMs)} ms
              </span>
            </div>

            <div
              style={{
                marginTop: 24,
                fontSize: layout.bodySize,
                color: PUBLIC_THEME.inkSecondary,
              }}
            >
              Agent loads lightweight metadata first — zero unrequested SKILL.md bodies in context:
            </div>

            {searchA11y.parsed.items.slice(0, 3).map((it, i) => {
              const e = M.softLand(progress(f, 16 + i * 10, 30 + i * 10));
              return (
                <div
                  key={it.canonical_id}
                  style={{
                    marginTop: 16,
                    padding: "18px 22px",
                    borderRadius: 14,
                    background: i === 0 ? PUBLIC_THEME.bgSurfaceHi : PUBLIC_THEME.bgSurface,
                    border: `1.5px solid ${i === 0 ? PUBLIC_THEME.accent : "#2c4660"}`,
                    display: "flex",
                    justifyContent: "space-between",
                    alignItems: "center",
                    flexWrap: "wrap",
                    gap: 12,
                    opacity: e,
                    transform: `translate3d(${(1 - e) * 32}px, 0, 0)`,
                  }}
                >
                  <span style={{ fontSize: layout.rowTitleSize - 2, fontWeight: 700, color: PUBLIC_THEME.inkPrimary }}>
                    {it.name}
                  </span>
                  <span style={{ fontFamily: '"CapWikiMono", monospace', fontSize: layout.monoSize - 1, color: PUBLIC_THEME.accent }}>
                    {i === 0 ? "CORE · SELECTED" : "CORE · CANDIDATE"}
                  </span>
                </div>
              );
            })}
          </div>
        </AbsoluteFill>
      )}

      {f >= 120 && (
        <AbsoluteFill
          style={{
            transformOrigin: "50% 46%",
            transform: `translate3d(${(1 - partBEnter) * 140}px, 0, 0) scale(${lerp(0.94, 1, partBEnter) * driftB * lerp(1, 0.86, partBExit)})`,
            opacity: partBEnter * (1 - partBExit),
            filter: partBExit > 0 ? `blur(${partBExit * 8}px)` : undefined,
          }}
        >
          <div
            style={{
              position: "absolute",
              left: layout.cardLeft,
              top: layout.cardTop,
              width: layout.cardWidth,
              background: PUBLIC_THEME.bgCanvas,
              border: `2px solid ${PUBLIC_THEME.accent}`,
              borderRadius: 22,
              padding: `${layout.padY}px ${layout.padX}px`,
              boxShadow: "0 36px 96px rgba(4,10,18,0.80)",
            }}
          >
            <div
              style={{
                display: "flex",
                justifyContent: "space-between",
                alignItems: "center",
                gap: 16,
                flexWrap: "wrap",
                paddingBottom: 20,
                borderBottom: "1.5px solid #29435c",
              }}
            >
              <span
                style={{
                  fontFamily: '"CapWikiMono", monospace',
                  fontSize: layout.cmdSize - 5,
                  color: PUBLIC_THEME.accent,
                  fontWeight: 700,
                }}
              >
                read_skill("{readA11y.identifier}")
              </span>
              <span
                style={{
                  fontFamily: '"CapWikiMono", monospace',
                  fontSize: layout.monoSize,
                  color: "#101d2d",
                  background: PUBLIC_THEME.warm,
                  padding: "7px 16px",
                  borderRadius: 10,
                  fontWeight: 700,
                  opacity: shaE,
                  transform: `scale(${lerp(0.75, 1, shaE)})`,
                }}
              >
                sha256 · {readA11y.content_sha256.slice(0, 8)}
              </span>
            </div>

            <div
              style={{
                marginTop: 24,
                fontSize: layout.rowTitleSize + 8,
                fontWeight: 700,
                letterSpacing: "-0.03em",
                color: PUBLIC_THEME.inkPrimary,
              }}
            >
              Accessibility &amp; ARIA Audit
            </div>

            {lines.map((line, i) => {
              const le = M.softLand(progress(f, 138 + i * 11, 152 + i * 11));
              return (
                <div
                  key={i}
                  style={{
                    marginTop: 16,
                    fontSize: layout.bodySize + 2,
                    color: "#dbe4ef",
                    lineHeight: 1.4,
                    paddingLeft: 18,
                    borderLeft: `3px solid ${PUBLIC_THEME.accent}`,
                    opacity: le,
                    transform: `translate3d(${(1 - le) * -28}px, 0, 0)`,
                  }}
                >
                  {line}
                </div>
              );
            })}
          </div>
        </AbsoluteFill>
      )}
    </AbsoluteFill>
  );
};

// S5 (915..1185f, 270f): Persistent Ecosystem (HyperFrames 9s plate)
const Scene5Ecosystem: React.FC<{ layout: LayoutMetrics }> = ({ layout }) => {
  const f = useCurrentFrame();
  const exitP = M.accelExit(progress(f, 255, 270));
  const capE = M.softLand(progress(f, 18, 36));
  return (
    <AbsoluteFill
      style={{
        transform: `translate3d(${-exitP * 230}px, 0, 0) scale(${lerp(1, 0.94, exitP)})`,
        opacity: 1 - exitP * 0.85,
        filter: exitP > 0 ? `blur(${exitP * 10}px)` : undefined,
      }}
    >
      <OffthreadVideo
        src={staticFile(`plates/ecosystem-world-${layout.aspect}.mp4`)}
        muted
        style={{ width: "100%", height: "100%", objectFit: "cover" }}
      />
      <div
        style={{
          position: "absolute",
          left: layout.cardLeft,
          width: layout.cardWidth,
          top: layout.aspect === "9x16" ? 215 : 52,
          textAlign: "center",
          fontFamily: '"CapWikiSans", sans-serif',
          fontSize: layout.isCompact ? 40 : 46,
          fontWeight: 700,
          letterSpacing: "-0.03em",
          color: PUBLIC_THEME.inkPrimary,
          opacity: capE * (1 - exitP),
          transform: `translate3d(0, ${(1 - capE) * 20}px, 0)`,
        }}
      >
        One local knowledge layer. <span style={{ color: PUBLIC_THEME.accent }}>Zero lock-in.</span>
      </div>
    </AbsoluteFill>
  );
};

// S6 (1185..1395f, 210f): Outcome — Exclusion Precision + Clean Abstention
const Scene6Outcome: React.FC<{ layout: LayoutMetrics }> = ({ layout }) => {
  const f = useCurrentFrame();
  const pgItem = searchPg.parsed.items[0];
  const enter = M.whip(progress(f, 0, 14));
  const secondE = M.softLand(progress(f, 88, 106));
  const exitP = M.accelExit(progress(f, 195, 210));
  const drift = lerp(1.0, 1.045, progress(f, 0, 195));

  return (
    <AbsoluteFill
      style={{
        transform: `translate3d(${(1 - enter) * 180}px, 0, 0) scale(${drift * lerp(1, 0.92, exitP)})`,
        opacity: enter * (1 - exitP),
        filter: exitP > 0 ? `blur(${exitP * 10}px)` : undefined,
      }}
    >
      <div
        style={{
          position: "absolute",
          left: layout.cardLeft,
          top: layout.isVert ? 600 : 0,
          height: layout.isVert ? undefined : layout.H,
          width: layout.cardWidth,
          display: "flex",
          flexDirection: "column",
          justifyContent: layout.isVert ? "flex-start" : "center",
          gap: 26,
        }}
      >
        {/* Proof 1: Explicit Exclusion */}
        <div
          style={{
            background: PUBLIC_THEME.bgCanvas,
            border: `2px solid ${PUBLIC_THEME.accent}`,
            borderRadius: 22,
            padding: `${layout.padY - 4}px ${layout.padX}px`,
            boxShadow: "0 28px 80px rgba(4,10,18,0.72)",
          }}
        >
          <div style={{ fontFamily: '"CapWikiMono", monospace', fontSize: layout.monoSize, color: PUBLIC_THEME.accent }}>
            $ capwiki search "database schema migration" --excluded mysql-schema-ops
          </div>
          <div
            style={{
              marginTop: 18,
              display: "flex",
              justifyContent: "space-between",
              alignItems: "center",
              flexWrap: "wrap",
              gap: 12,
            }}
          >
            <span style={{ fontSize: layout.rowTitleSize, fontWeight: 700, color: PUBLIC_THEME.inkPrimary }}>
              {pgItem.name}
            </span>
            <span
              style={{
                fontFamily: '"CapWikiMono", monospace',
                fontSize: layout.monoSize - 1,
                color: "#fca5a5",
                background: "rgba(66,26,36,0.85)",
                border: "1px solid rgba(248,113,113,0.7)",
                padding: "6px 14px",
                borderRadius: 10,
              }}
            >
              mysql-schema-ops excluded
            </span>
          </div>
          <div style={{ marginTop: 10, fontSize: layout.bodySize - 1, color: PUBLIC_THEME.inkSecondary }}>
            {pgItem.description}
          </div>
        </div>

        {/* Proof 2: Review returned candidates before loading */}
        <div
          style={{
            background: PUBLIC_THEME.bgCanvas,
            border: `2px solid ${PUBLIC_THEME.warm}`,
            borderRadius: 22,
            padding: `${layout.padY - 4}px ${layout.padX}px`,
            boxShadow: "0 28px 80px rgba(4,10,18,0.72)",
            opacity: secondE,
            transform: `translate3d(0, ${(1 - secondE) * 32}px, 0)`,
          }}
        >
          <div style={{ fontFamily: '"CapWikiMono", monospace', fontSize: layout.monoSize, color: PUBLIC_THEME.warm }}>
            $ capwiki search "{searchAbstain.parsed.query}"
          </div>
          <div
            style={{
              marginTop: 18,
              display: "flex",
              justifyContent: "space-between",
              alignItems: "center",
              flexWrap: "wrap",
              gap: 12,
            }}
          >
            <span style={{ fontSize: layout.rowTitleSize, fontWeight: 700, color: PUBLIC_THEME.inkPrimary }}>
              {searchAbstain.parsed.items.length} candidate(s) returned
            </span>
            <span
              style={{
                fontFamily: '"CapWikiMono", monospace',
                fontSize: layout.monoSize - 1,
                color: "#101d2d",
                background: PUBLIC_THEME.warm,
                padding: "6px 14px",
                borderRadius: 10,
                fontWeight: 700,
              }}
            >
              abstained: {String(searchAbstain.parsed.abstained)}
            </span>
          </div>
          <div style={{ marginTop: 10, fontSize: layout.bodySize - 1, color: PUBLIC_THEME.inkSecondary }}>
            Review candidate relevance before loading any instructions.
          </div>
        </div>
      </div>
    </AbsoluteFill>
  );
};

// S7 (1395..1515f, 120f): Install & Runtimes
const Scene7Install: React.FC<{ layout: LayoutMetrics }> = ({ layout }) => {
  const f = useCurrentFrame();
  const enter = M.softLand(progress(f, 0, 14));
  const exitP = M.accelExit(progress(f, 106, 120));
  const cmd1 = typeText("uv tool install git+https://github.com/BVDTRIP/agent-capability-wiki.git", f, 6, 44);
  const cmd2 = typeText("capwiki setup --plan", f, 40, 68);
  const clients: string[] = setupPlan.parsed.detected_clients;

  return (
    <AbsoluteFill
      style={{
        transform: `scale(${lerp(0.95, 1.03, progress(f, 0, 106)) * lerp(1, 0.82, exitP)})`,
        opacity: enter * (1 - exitP),
      }}
    >
      <div
        style={{
          position: "absolute",
          left: layout.cardLeft,
          top: layout.cardTop + (layout.isVert ? 80 : 40),
          width: layout.cardWidth,
          background: PUBLIC_THEME.bgCanvas,
          border: `2px solid ${PUBLIC_THEME.borderMuted}`,
          borderRadius: 22,
          padding: `${layout.padY}px ${layout.padX}px`,
          boxShadow: "0 36px 96px rgba(4,10,18,0.78)",
        }}
      >
        <div style={{ fontFamily: '"CapWikiMono", monospace', fontSize: layout.cmdSize - 8, color: PUBLIC_THEME.inkPrimary, wordBreak: "break-word" }}>
          <span style={{ color: PUBLIC_THEME.accent, fontWeight: 700 }}>$ </span>
          {cmd1}
        </div>
        <div
          style={{
            marginTop: 16,
            paddingBottom: 22,
            borderBottom: "1.5px solid #243b52",
            fontFamily: '"CapWikiMono", monospace',
            fontSize: layout.cmdSize,
            color: PUBLIC_THEME.inkPrimary,
          }}
        >
          <span style={{ color: PUBLIC_THEME.accent, fontWeight: 700 }}>$ </span>
          {cmd2}
        </div>

        <div
          style={{
            marginTop: 24,
            display: "flex",
            flexWrap: "wrap",
            gap: 14,
            opacity: M.softLand(progress(f, 68, 82)),
          }}
        >
          {clients.map((cl, idx) => {
            const ce = M.softLand(progress(f, 70 + idx * 5, 82 + idx * 5));
            return (
              <div
                key={cl}
                style={{
                  padding: "12px 22px",
                  borderRadius: 12,
                  background: PUBLIC_THEME.bgSurfaceHi,
                  border: `1.5px solid ${PUBLIC_THEME.accent}`,
                  fontFamily: '"CapWikiMono", monospace',
                  fontSize: layout.monoSize + 1,
                  color: PUBLIC_THEME.inkPrimary,
                  opacity: ce,
                  transform: `translate3d(0, ${(1 - ce) * 18}px, 0)`,
                }}
              >
                {cl}
              </div>
            );
          })}
          <div
            style={{
              padding: "12px 22px",
              borderRadius: 12,
              background: "rgba(246, 198, 124, 0.14)",
              border: `1.5px solid ${PUBLIC_THEME.warm}`,
              fontFamily: '"CapWikiMono", monospace',
              fontSize: layout.monoSize + 1,
              color: PUBLIC_THEME.warm,
            }}
          >
            mode: manual (consent-first)
          </div>
        </div>
      </div>
    </AbsoluteFill>
  );
};

export const CapWikiShowcase: React.FC<{ aspect: AspectKey }> = ({ aspect }) => {
  const frame = useCurrentFrame();
  const layout = getLayout(aspect);

  return (
    <AbsoluteFill style={{ background: PUBLIC_THEME.bgDeep, fontFamily: '"CapWikiSans", sans-serif' }}>
      <style>{FONT_CSS}</style>
      <WorldGround frame={frame} totalFrames={1620} theme={PUBLIC_THEME} />

      <Sequence from={0} durationInFrames={195}>
        <Scene1Hook layout={layout} />
      </Sequence>
      <Sequence from={195} durationInFrames={165}>
        <Scene2Turn layout={layout} />
      </Sequence>
      <Sequence from={360} durationInFrames={255}>
        <Scene3Discovery layout={layout} />
      </Sequence>
      <Sequence from={615} durationInFrames={300}>
        <Scene4Climax layout={layout} />
      </Sequence>
      <Sequence from={915} durationInFrames={270}>
        <Scene5Ecosystem layout={layout} />
      </Sequence>
      <Sequence from={1185} durationInFrames={210}>
        <Scene6Outcome layout={layout} />
      </Sequence>
      <Sequence from={1395} durationInFrames={120}>
        <Scene7Install layout={layout} />
      </Sequence>
      <Sequence from={1515} durationInFrames={105}>
        <BrandLockup
          layout={layout}
          durationInFrames={105}
          theme={PUBLIC_THEME}
          tagline="Discover lightweight metadata. Load skills on demand."
        />
      </Sequence>

      <Audio src={staticFile("audio/showcase-audio-54s.wav")} />
    </AbsoluteFill>
  );
};
