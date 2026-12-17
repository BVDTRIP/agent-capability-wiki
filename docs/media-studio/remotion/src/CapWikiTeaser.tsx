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

const TeaserFlood: React.FC<{ layout: LayoutMetrics }> = ({ layout }) => {
  const f = useCurrentFrame();
  const exitP = M.accelExit(progress(f, 78, 90));
  const fieldScale = lerp(1.06, 0.96, M.softInOut(progress(f, 0, 78))) * lerp(1, 0.78, exitP);
  const words = [demoSkillCount, "demo", "skills.", "One", "context."];
  const onsets = [14, 18, 22, 32, 37];
  const cols = layout.isVert ? 2 : 3;

  return (
    <AbsoluteFill style={{ overflow: "hidden" }}>
      <AbsoluteFill
        style={{
          transform: `scale(${fieldScale})`,
          opacity: lerp(lerp(0.9, 0.42, progress(f, 14, 40)), 0.1, exitP),
          filter: exitP > 0 ? `blur(${exitP * 10}px)` : undefined,
        }}
      >
        {PILLS.map((name, i) => {
          const e = M.softLand(progress(f, 2 + i * 2, 14 + i * 2));
          const px = (layout.isVert ? 104 : 250) + (i % cols) * (layout.isVert ? 420 : 490);
          const py = (layout.isVert ? 260 : 175) + Math.floor(i / cols) * (layout.isVert ? 142 : 122);
          const isConf = CONFLICTS.has(name);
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
                border: `1.5px solid ${isConf ? "rgba(248,113,113,0.76)" : "#35516b"}`,
                fontFamily: '"CapWikiMono", monospace',
                fontSize: 21,
                color: isConf ? "#fca5a5" : "#b8c5d5",
                opacity: e,
                transform: `translate3d(0, ${(1 - e) * 38}px, 0)`,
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
          top: layout.isVert ? 760 : 445,
          display: "flex",
          flexWrap: "wrap",
          justifyContent: "center",
          gap: "10px 22px",
          fontSize: layout.h1Size,
          fontWeight: 700,
          letterSpacing: "-0.04em",
          lineHeight: 1.08,
          textShadow: "0 18px 54px rgba(5,11,18,0.94)",
          transform: `scale(${lerp(1, 0.8, exitP)})`,
          opacity: 1 - exitP,
        }}
      >
        {words.map((w, i) => {
          const e = M.softLand(progress(f, onsets[i], onsets[i] + 12));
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
    </AbsoluteFill>
  );
};

const TeaserPlate: React.FC<{ aspect: AspectKey }> = ({ aspect }) => {
  const f = useCurrentFrame();
  const exitP = M.accelExit(progress(f, 22, 32));
  return (
    <AbsoluteFill
      style={{
        transform: `translate3d(${-exitP * 230}px, 0, 0) scale(${lerp(1, 0.94, exitP)})`,
        opacity: 1 - exitP * 0.85,
        filter: exitP > 0 ? `blur(${exitP * 10}px)` : undefined,
      }}
    >
      <OffthreadVideo
        src={staticFile(`plates/turn-graph-${aspect}.mp4`)}
        muted
        style={{ width: "100%", height: "100%", objectFit: "cover" }}
      />
    </AbsoluteFill>
  );
};

const TeaserDiscovery: React.FC<{ layout: LayoutMetrics }> = ({ layout }) => {
  const f = useCurrentFrame();
  const items = searchA11y.parsed.items.slice(0, 3);
  const latencyMs = Math.round(mcpRun.result.structuredContent.run.latencyMs);
  const cmdFull = layout.isVert
    ? 'capwiki search "accessibility aria" --context React'
    : 'capwiki search "accessibility aria keyboard contrast" --context React';

  const cardEnter = M.whip(progress(f, 0, 12));
  const visibleCmd = typeText(cmdFull, f, 6, 52);
  const camPull = M.softLand(progress(f, 56, 70));
  const camDrift = lerp(1.0, 1.04, progress(f, 70, 115));
  const camScale = lerp(layout.isVert ? 1.07 : 1.10, 1.0, camPull) * camDrift;
  const camY = lerp(layout.isVert ? 60 : 50, 0, camPull);

  const curMove = M.glide(progress(f, 82, 104));
  const curPress = M.whip(progress(f, 110, 114));
  const targetX = layout.cardLeft + Math.round(layout.cardWidth * 0.34);
  const targetY = layout.cardTop + (layout.isVert ? 335 : 270);
  const curX = lerp(layout.W + 80, targetX, curMove);
  const curY = lerp(layout.H + 80, targetY, curMove);
  const hoverGlow = progress(f, 102, 108);
  const targetSquash = lerp(1.0, 0.96, progress(f, 111, 115));

  return (
    <AbsoluteFill style={{ overflow: "hidden" }}>
      <AbsoluteFill
        style={{
          transformOrigin: "50% 35%",
          transform: `translate3d(${(1 - cardEnter) * 180}px, ${camY}px, 0) scale(${camScale})`,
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
                  opacity: f < 56 || Math.floor(f / 8) % 2 === 0 ? 1 : 0,
                }}
              />
            </span>
          </div>

          <div
            style={{
              display: "flex",
              justifyContent: "space-between",
              padding: "18px 0 12px",
              fontFamily: '"CapWikiMono", monospace',
              fontSize: layout.monoSize,
              color: PUBLIC_THEME.accent,
              opacity: M.softLand(progress(f, 56, 65)),
            }}
          >
            <span>hybrid · local_hash · {latencyMs} ms</span>
            <span>{searchA11y.parsed.items.length} of {demoSkillCount} · 0 bodies loaded</span>
          </div>

          {items.map((it, idx) => {
            const re = M.softLand(progress(f, 60 + idx * 4, 70 + idx * 4));
            const isTop = idx === 0;
            return (
              <div
                key={it.canonical_id}
                style={{
                  padding: "20px 24px",
                  marginTop: 14,
                  borderRadius: 14,
                  background: isTop ? PUBLIC_THEME.bgSurfaceHi : PUBLIC_THEME.bgSurface,
                  border: `2px solid ${isTop ? PUBLIC_THEME.accent : "#2c4660"}`,
                  boxShadow:
                    isTop && hoverGlow > 0
                      ? `0 0 ${Math.round(hoverGlow * 30)}px rgba(101, 230, 234, ${0.42 * hoverGlow})`
                      : undefined,
                  opacity: re,
                  transform: `translate3d(0, ${(1 - re) * 28}px, 0) scale(${isTop ? targetSquash : 1})`,
                }}
              >
                <div style={{ display: "flex", justifyContent: "space-between", flexWrap: "wrap", gap: 12 }}>
                  <span style={{ fontSize: layout.rowTitleSize, fontWeight: 700, color: PUBLIC_THEME.inkPrimary }}>
                    {it.name}
                  </span>
                  <span style={{ fontFamily: '"CapWikiMono", monospace', fontSize: layout.monoSize - 1, color: PUBLIC_THEME.accent }}>
                    {it.canonical_id}
                  </span>
                </div>
                <div style={{ marginTop: 8, fontSize: layout.bodySize - 1, color: PUBLIC_THEME.inkSecondary }}>
                  {it.description}
                </div>
              </div>
            );
          })}
        </div>
      </AbsoluteFill>

      {f >= 82 && (
        <OversizedCursor
          size={layout.cursorSize}
          x={curX}
          y={curY}
          scale={lerp(1.55, 1.0, curMove) * lerp(1.0, 0.82, curPress)}
          rot={lerp(-18, 0, curMove)}
        />
      )}
    </AbsoluteFill>
  );
};

const TeaserReadSkill: React.FC<{ layout: LayoutMetrics }> = ({ layout }) => {
  const f = useCurrentFrame();
  const enter = M.snapSettle(progress(f, 0, 12));
  const exit = M.accelExit(progress(f, 75, 87));
  const driftScale = lerp(1.0, 1.06, progress(f, 0, 75));
  const shaE = M.snapSettle(progress(f, 38, 50));
  const lines = [
    "1. Verify logical Tab / Shift+Tab order and visible focus rings.",
    "2. Confirm interactive controls expose accessible names & ARIA states.",
    "3. Check WCAG 2.2 AA contrast >= 4.5:1 across light and dark modes.",
    "4. Run automated axe-core checks on rendered DOM snapshots.",
  ];

  return (
    <AbsoluteFill
      style={{
        transformOrigin: "50% 45%",
        transform: `translate3d(0, ${(1 - enter) * 34}px, 0) scale(${lerp(0.92, 1, enter) * driftScale * lerp(1, 0.84, exit)})`,
        opacity: enter * (1 - exit),
        filter: exit > 0 ? `blur(${exit * 8}px)` : undefined,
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
            gap: 16,
            flexWrap: "wrap",
            paddingBottom: 20,
            borderBottom: "1.5px solid #29435c",
          }}
        >
          <span style={{ fontFamily: '"CapWikiMono", monospace', fontSize: layout.cmdSize - 5, color: PUBLIC_THEME.accent, fontWeight: 700 }}>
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
              transform: `scale(${lerp(0.74, 1, shaE)})`,
            }}
          >
            sha256 · {readA11y.content_sha256.slice(0, 8)}
          </span>
        </div>
        <div style={{ marginTop: 24, fontSize: layout.rowTitleSize + 8, fontWeight: 700, color: PUBLIC_THEME.inkPrimary }}>
          Accessibility &amp; ARIA Audit
        </div>
        {lines.map((line, i) => {
          const le = M.softLand(progress(f, 9 + i * 6, 19 + i * 6));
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
  );
};

export const CapWikiTeaser: React.FC<{ aspect: AspectKey }> = ({ aspect }) => {
  const frame = useCurrentFrame();
  const layout = getLayout(aspect);

  return (
    <AbsoluteFill style={{ background: PUBLIC_THEME.bgDeep, fontFamily: '"CapWikiSans", sans-serif' }}>
      <style>{FONT_CSS}</style>
      <WorldGround frame={frame} totalFrames={405} theme={PUBLIC_THEME} />

      <Sequence from={0} durationInFrames={90}>
        <TeaserFlood layout={layout} />
      </Sequence>
      <Sequence from={90} durationInFrames={32}>
        <TeaserPlate aspect={aspect} />
      </Sequence>
      <Sequence from={122} durationInFrames={115}>
        <TeaserDiscovery layout={layout} />
      </Sequence>
      <Sequence from={237} durationInFrames={87}>
        <TeaserReadSkill layout={layout} />
      </Sequence>
      <Sequence from={324} durationInFrames={81}>
        <BrandLockup layout={layout} durationInFrames={81} theme={PUBLIC_THEME} />
      </Sequence>

      <Audio src={staticFile("audio/proto-audio-13.5s.wav")} />
    </AbsoluteFill>
  );
};
