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
  PUBLIC_THEME,
  ThemeTokens,
  WorldGround,
  getLayout,
} from "./primitives";

import searchA11y from "./data/search_react_a11y.json";
import searchPg from "./data/search_postgres_exclusion.json";
import searchAbstain from "./data/search_abstain.json";
import setupPlan from "./data/setup_plan.json";
import mcpRun from "./data/mcp_astryx_run.json";
import readA11y from "./data/read_skill_a11y.json";
import initDoctor from "./data/init_doctor.json";
import graphTesting from "./data/graph_testing.json";
import memoryFeedback from "./data/memory_feedback.json";
import assistMatrix from "./data/assist_hook_matrix.json";
import dashboard from "./data/dashboard_endpoints.json";
import wikiIngest from "./data/wiki_ingest_lint.json";

type Tone = "accent" | "warm" | "dim" | "ink" | "bad";
type Line = { t: string; c?: Tone };
type Item = { name: string; id: string; desc: string; tag?: string };

type Block =
  | { kind: "term"; cmd: string; out: Line[]; prompt?: boolean; pill?: string }
  | { kind: "cards"; cmd: string; items: Item[]; meta?: string; pill?: string }
  | { kind: "plate"; file: string; caption: string };

export interface DemoSpec {
  id: string;
  theme: ThemeTokens;
  frames: number;
  headline: [string, string];
  tagline: string;
  blocks: Block[];
  audio: string;
}

const demoSkillCount = dashboard.endpoints.inventory.count.toLocaleString("en-US");

const lat = Math.round(mcpRun.result.structuredContent.run.latencyMs);
const a11yItems: Item[] = searchA11y.parsed.items.slice(0, 3).map((i) => ({
  name: i.name,
  id: i.canonical_id,
  desc: i.description,
}));
const pgItem = searchPg.parsed.items[0];
const dstatus = dashboard.endpoints.status;
const ddoctor = dashboard.endpoints.doctor;
const dmem = dashboard.endpoints.memory;
const adv = memoryFeedback.stats.advisory;
const aCases = assistMatrix.cases;

export const DEMOS: DemoSpec[] = [
  {
    id: "01-quick-start",
    theme: PUBLIC_THEME,
    frames: 720,
    headline: ["Install.", "Plan. Verify."],
    tagline: "Consent-first setup, local by default.",
    audio: "feature-audio-24s.wav",
    blocks: [
      {
        kind: "term",
        cmd: "uv tool install git+https://github.com/BVDTRIP/agent-capability-wiki.git",
        out: [{ t: "One isolated CLI. No global site-packages.", c: "dim" }],
      },
      {
        kind: "term",
        cmd: "capwiki setup --plan --client codex",
        out: [
          { t: `detected: ${setupPlan.parsed.detected_clients.join(" · ")}`, c: "accent" },
          { t: `selected: ${setupPlan.parsed.selected_clients.join(", ")}`, c: "ink" },
          { t: `mode: ${setupPlan.parsed.mode}`, c: "warm" },
          { t: "preview only — nothing written until --apply", c: "dim" },
        ],
      },
      {
        kind: "term",
        cmd: "capwiki doctor",
        out: [
          { t: `status: ${initDoctor.parsed.status}`, c: "accent" },
          { t: `lint: ${initDoctor.parsed.lint.files_checked} files · ${initDoctor.parsed.lint.broken_links_count} broken links`, c: "ink" },
          { t: `curation: ${initDoctor.parsed.curation_queue.done} of ${initDoctor.parsed.curation_queue.total} done · ${initDoctor.parsed.curation_queue.failed} failed`, c: "ink" },
        ],
      },
    ],
  },
  {
    id: "02-skill-discovery",
    theme: PUBLIC_THEME,
    frames: 600,
    headline: ["Find the", "right skill."],
    tagline: "Ranked candidates. Zero bodies loaded.",
    audio: "feature-audio-20s.wav",
    blocks: [
      {
        kind: "cards",
        cmd: 'capwiki search "accessibility aria keyboard contrast" --context React',
        items: a11yItems,
        meta: `hybrid · local_hash · ${lat} ms  ·  ${a11yItems.length} of ${demoSkillCount} · 0 bodies loaded`,
      },
      {
        kind: "term",
        cmd: 'capwiki search "database schema migration rollback" --excluded mysql-schema-ops',
        out: [
          { t: `top: ${pgItem.name}`, c: "accent" },
          { t: "mysql-schema-ops excluded by request", c: "bad" },
        ],
      },
      {
        kind: "term",
        cmd: `capwiki search "${searchAbstain.parsed.query}"`,
        out: [
          { t: `abstained: ${searchAbstain.parsed.abstained}`, c: "warm" },
          { t: "Review candidate relevance before loading instructions.", c: "dim" },
        ],
      },
    ],
  },
  {
    id: "03-agent-integration",
    theme: PUBLIC_THEME,
    frames: 780,
    headline: ["Inside your", "agent."],
    tagline: "MCP tools. Skills on demand.",
    audio: "feature-audio-26s.wav",
    blocks: [
      {
        kind: "term",
        prompt: false,
        cmd: 'MCP · search_skills(query="accessibility aria keyboard contrast", context="React TypeScript")',
        out: [
          { t: `Skill Discovery · Trovata · ${lat} ms`, c: "accent" },
          { t: "UI label shown as shipped (Italian badge)", c: "dim" },
        ],
      },
      { kind: "cards", cmd: "agent receives ranked metadata", items: a11yItems },
      {
        kind: "term",
        prompt: false,
        cmd: `MCP · read_skill("${readA11y.identifier}")`,
        out: [
          { t: "Accessibility & ARIA Audit", c: "ink" },
          { t: "1. Verify Tab / Shift+Tab order and focus rings", c: "ink" },
          { t: "2. WCAG 2.2 AA contrast >= 4.5:1", c: "ink" },
          { t: `sha256 · ${readA11y.content_sha256.slice(0, 8)}`, c: "warm" },
        ],
      },
    ],
  },
  {
    id: "04-graph-navigation",
    theme: PUBLIC_THEME,
    frames: 540,
    headline: ["Follow the", "relations."],
    tagline: "Graphify-backed skill graph.",
    audio: "feature-audio-18s.wav",
    blocks: [
      {
        kind: "term",
        cmd: 'capwiki graph query "testing"',
        out: [
          { t: `graph: ${graphTesting.node_count} nodes · ${graphTesting.edge_count} edges`, c: "accent" },
          { t: "traversal: BFS depth=2", c: "ink" },
          { t: "start: Domain: testing · playwright-axe-testing", c: "ink" },
        ],
      },
      { kind: "plate", file: "graphify-path", caption: "Domains link related skills" },
    ],
  },
  {
    id: "05-capability-wiki",
    theme: PUBLIC_THEME,
    frames: 600,
    headline: ["A wiki your", "agents can read."],
    tagline: "Plain Markdown. Obsidian-compatible.",
    audio: "feature-audio-20s.wav",
    blocks: [
      {
        kind: "term",
        cmd: "capwiki wiki ingest docs/adr-routing-notes.md",
        out: [
          { t: `version: ${wikiIngest.ingest_result.version}`, c: "accent" },
          { t: `sha256: ${wikiIngest.ingest_result.sha256.slice(0, 12)}…`, c: "warm" },
          { t: "wiki card created under wiki/sources", c: "ink" },
        ],
      },
      {
        kind: "term",
        cmd: "capwiki lint",
        out: [
          { t: `files_checked: ${wikiIngest.lint_result.files_checked}`, c: "ink" },
          { t: `broken_links: ${wikiIngest.lint_result.broken_links_count}`, c: "accent" },
        ],
      },
      {
        kind: "term",
        prompt: false,
        cmd: "wiki/entities/capabilities/a11y-aria-audit.md",
        out: [
          { t: "registry_id: skill::a11y-aria-audit", c: "accent" },
          { t: `source_revision: ${readA11y.content_sha256.slice(0, 12)}…`, c: "warm" },
          { t: "validation_status: VERIFIED", c: "ink" },
        ],
      },
    ],
  },
  {
    id: "06-skill-memory",
    theme: PUBLIC_THEME,
    frames: 600,
    headline: ["Remember what", "actually worked."],
    tagline: "Revision-bound, advisory-only feedback.",
    audio: "feature-audio-20s.wav",
    blocks: [
      {
        kind: "term",
        prompt: false,
        cmd: 'record_skill_feedback(skill="skill::a11y-aria-audit", outcome="used")',
        out: [
          { t: `event: ${memoryFeedback.feedback_result.lifecycle_event}`, c: "accent" },
          { t: `provenance: ${memoryFeedback.feedback_result.provenance}`, c: "ink" },
          { t: `sha256: ${memoryFeedback.feedback_result.content_sha256.slice(0, 12)}…`, c: "warm" },
        ],
      },
      {
        kind: "term",
        cmd: "capwiki memory stats --suggest-promotions",
        out: [
          { t: `events: ${memoryFeedback.stats.events}`, c: "ink" },
          { t: `mode: ${adv.mode}`, c: "warm" },
          { t: `a11y-aria-audit · selected_used ${adv.skills[0].selected_used}`, c: "accent" },
          { t: `promote_to_hot: ${JSON.stringify(adv.promote_to_hot)} (threshold ${adv.promote_threshold})`, c: "dim" },
        ],
      },
    ],
  },
  {
    id: "07-discovery-assist",
    theme: PUBLIC_THEME,
    frames: 660,
    headline: ["Discovery that", "stays quiet."],
    tagline: "Opt-in routing hints for technical tasks.",
    audio: "feature-audio-22s.wav",
    blocks: [
      {
        kind: "term",
        prompt: false,
        pill: "OPT-IN · EXPERIMENTAL (CODEX & ANTIGRAVITY)",
        cmd: `prompt: "${aCases.technical.prompt}"`,
        out: [
          { t: `activated: ${aCases.technical.activated}`, c: "accent" },
          { t: `reason: ${aCases.technical.reason}`, c: "ink" },
          { t: "injects a short hint — never skill bodies", c: "dim" },
        ],
      },
      {
        kind: "term",
        prompt: false,
        pill: "OPT-IN · EXPERIMENTAL (CODEX & ANTIGRAVITY)",
        cmd: `prompt: "${aCases.small_talk.prompt}"`,
        out: [
          { t: `activated: ${aCases.small_talk.activated}`, c: "warm" },
          { t: `reason: ${aCases.small_talk.reason}`, c: "ink" },
        ],
      },
      {
        kind: "term",
        prompt: false,
        pill: "OPT-IN · EXPERIMENTAL (CODEX & ANTIGRAVITY)",
        cmd: `prompt: "${aCases.opt_out.prompt}"`,
        out: [
          { t: `activated: ${aCases.opt_out.activated}`, c: "warm" },
          { t: `reason: ${aCases.opt_out.reason}`, c: "ink" },
          { t: "hook output only — not proof of native host activation", c: "dim" },
        ],
      },
    ],
  },
  {
    id: "08-dashboard",
    theme: PUBLIC_THEME,
    frames: 600,
    headline: ["See the state", "at a glance."],
    tagline: "Local dashboard. Read-only diagnostics.",
    audio: "feature-audio-20s.wav",
    blocks: [
      {
        kind: "term",
        prompt: false,
        cmd: `dashboard · ${dashboard.url}`,
        out: [
          { t: `status: ${dstatus.status} · wiki_pages ${dstatus.wiki_pages}`, c: "accent" },
          { t: `inventory: ${dashboard.endpoints.inventory.count} skills`, c: "ink" },
          { t: `memory: ${dmem.events_count} events`, c: "warm" },
        ],
      },
      {
        kind: "term",
        prompt: false,
        cmd: "doctor",
        out: [
          { t: `status: ${ddoctor.status}`, c: "accent" },
          { t: `lint: ${ddoctor.lint.files_checked} files · ${ddoctor.lint.broken_links_count} broken links`, c: "ink" },
          { t: `ingestion: ${ddoctor.ingestion.ready_versions} ready · ${ddoctor.ingestion.pending_versions} pending`, c: "ink" },
        ],
      },
      { kind: "plate", file: "ecosystem-world", caption: "One local layer, five views" },
    ],
  },
];

const toneColor = (t: Tone | undefined, th: ThemeTokens): string =>
  t === "accent" ? th.accent : t === "warm" ? th.warm : t === "bad" ? "#fca5a5" : t === "dim" ? th.inkSecondary : th.inkPrimary;

const Pill: React.FC<{ text: string; th: ThemeTokens; size: number }> = ({ text, th, size }) => (
  <div
    style={{
      alignSelf: "center",
      fontFamily: '"CapWikiMono", monospace',
      fontWeight: 700,
      fontSize: size,
      color: "#171420",
      background: th.warm,
      padding: "8px 20px",
      borderRadius: 999,
      textAlign: "center",
      letterSpacing: "0.02em",
    }}
  >
    {text}
  </div>
);

const Stage: React.FC<{
  layout: LayoutMetrics;
  dur: number;
  children: React.ReactNode;
}> = ({ layout, dur, children }) => {
  const f = useCurrentFrame();
  const enter = M.whip(progress(f, 0, 14));
  const exit = M.accelExit(progress(f, dur - 12, dur));
  const drift = lerp(1.0, 1.045, progress(f, 0, dur));
  return (
    <AbsoluteFill
      style={{
        display: "flex",
        flexDirection: "column",
        justifyContent: "center",
        alignItems: "center",
        gap: 22,
        padding: layout.isVert ? "200px 80px 340px" : layout.aspect === "16x9" ? "60px 190px" : "60px 80px",
        transform: `translate3d(${(1 - enter) * 160 - exit * 150}px, 0, 0) scale(${drift * lerp(1, 0.94, exit)})`,
        opacity: enter * (1 - exit),
        filter: exit > 0 ? `blur(${exit * 8}px)` : undefined,
      }}
    >
      {children}
    </AbsoluteFill>
  );
};

const panel = (th: ThemeTokens, layout: LayoutMetrics): React.CSSProperties => ({
  width: "100%",
  background: th.bgCanvas,
  border: `2px solid ${th.accent}`,
  borderRadius: 22,
  padding: `${layout.padY}px ${layout.padX}px`,
  boxShadow: "0 36px 96px rgba(4,10,18,0.78)",
});

const TermBlock: React.FC<{
  b: Extract<Block, { kind: "term" }>;
  layout: LayoutMetrics;
  th: ThemeTokens;
  dur: number;
}> = ({ b, layout, th, dur }) => {
  const f = useCurrentFrame();
  const typeEnd = Math.min(70, 14 + Math.round(b.cmd.length * 0.8));
  const cmd = typeText(b.cmd, f, 12, typeEnd);
  const cmdSize = b.cmd.length > 60 ? layout.cmdSize - 7 : layout.cmdSize - 2;
  return (
    <Stage layout={layout} dur={dur}>
      {b.pill && <Pill text={b.pill} th={th} size={layout.monoSize} />}
      <div style={panel(th, layout)}>
        <div
          style={{
            fontFamily: '"CapWikiMono", monospace',
            fontSize: cmdSize,
            lineHeight: 1.35,
            color: th.inkPrimary,
            paddingBottom: 22,
            borderBottom: `1.5px solid ${th.borderMuted}`,
            wordBreak: "break-word",
          }}
        >
          {b.prompt !== false && <span style={{ color: th.accent, fontWeight: 700 }}>$ </span>}
          {cmd}
          <span
            style={{
              display: "inline-block",
              width: 12,
              height: cmdSize + 2,
              background: th.accent,
              verticalAlign: "middle",
              marginLeft: 4,
              opacity: f < typeEnd + 4 || Math.floor(f / 8) % 2 === 0 ? 1 : 0,
            }}
          />
        </div>
        {b.out.map((l, i) => {
          const e = M.softLand(progress(f, typeEnd + 8 + i * 10, typeEnd + 22 + i * 10));
          return (
            <div
              key={i}
              style={{
                marginTop: 18,
                fontFamily: '"CapWikiMono", monospace',
                fontSize: layout.bodySize + 3,
                lineHeight: 1.35,
                color: toneColor(l.c, th),
                opacity: e,
                transform: `translate3d(${(1 - e) * -24}px, 0, 0)`,
              }}
            >
              {l.t}
            </div>
          );
        })}
      </div>
    </Stage>
  );
};

const CardsBlock: React.FC<{
  b: Extract<Block, { kind: "cards" }>;
  layout: LayoutMetrics;
  th: ThemeTokens;
  dur: number;
}> = ({ b, layout, th, dur }) => {
  const f = useCurrentFrame();
  const typeEnd = Math.min(70, 14 + Math.round(b.cmd.length * 0.7));
  const cmd = typeText(b.cmd, f, 10, typeEnd);
  return (
    <Stage layout={layout} dur={dur}>
      <div style={panel(th, layout)}>
        <div
          style={{
            fontFamily: '"CapWikiMono", monospace',
            fontSize: b.cmd.length > 60 ? layout.cmdSize - 8 : layout.cmdSize - 3,
            lineHeight: 1.35,
            color: th.inkPrimary,
            paddingBottom: 18,
            borderBottom: `1.5px solid ${th.borderMuted}`,
            wordBreak: "break-word",
          }}
        >
          {b.cmd.startsWith("agent") ? null : <span style={{ color: th.accent, fontWeight: 700 }}>$ </span>}
          {cmd}
        </div>
        {b.meta && (
          <div
            style={{
              marginTop: 14,
              fontFamily: '"CapWikiMono", monospace',
              fontSize: layout.monoSize,
              color: th.accent,
              opacity: M.softLand(progress(f, typeEnd + 4, typeEnd + 14)),
            }}
          >
            {b.meta}
          </div>
        )}
        {b.items.map((it, i) => {
          const e = M.softLand(progress(f, typeEnd + 8 + i * 8, typeEnd + 22 + i * 8));
          return (
            <div
              key={it.id}
              style={{
                marginTop: 14,
                padding: "16px 22px",
                borderRadius: 14,
                background: i === 0 ? th.bgSurfaceHi : th.bgSurface,
                border: `2px solid ${i === 0 ? th.accent : th.borderMuted}`,
                opacity: e,
                transform: `translate3d(0, ${(1 - e) * 26}px, 0)`,
              }}
            >
              <div style={{ display: "flex", justifyContent: "space-between", gap: 12, flexWrap: "wrap", alignItems: "baseline" }}>
                <span style={{ fontSize: layout.rowTitleSize - 2, fontWeight: 700, color: th.inkPrimary }}>{it.name}</span>
                <span style={{ fontFamily: '"CapWikiMono", monospace', fontSize: layout.monoSize - 3, color: it.tag ? th.warm : th.accent }}>
                  {it.tag ?? it.id}
                </span>
              </div>
              <div style={{ marginTop: 6, fontSize: layout.bodySize - 2, color: th.inkSecondary, lineHeight: 1.32 }}>{it.desc}</div>
            </div>
          );
        })}
      </div>
    </Stage>
  );
};

const PlateBlock: React.FC<{
  b: Extract<Block, { kind: "plate" }>;
  layout: LayoutMetrics;
  th: ThemeTokens;
  dur: number;
}> = ({ b, layout, th, dur }) => {
  const f = useCurrentFrame();
  const enter = M.softLand(progress(f, 0, 16));
  const exit = M.accelExit(progress(f, dur - 12, dur));
  const cap = M.softLand(progress(f, 20, 38));
  const aspect = layout.aspect === "4x5" || layout.aspect === "1x1" ? "16x9" : layout.aspect;
  return (
    <AbsoluteFill style={{ opacity: enter * (1 - exit), transform: `translate3d(${-exit * 160}px,0,0) scale(${lerp(1, 0.95, exit)})` }}>
      <OffthreadVideo
        src={staticFile(`plates/${b.file}-${aspect}.mp4`)}
        muted
        style={{ width: "100%", height: "100%", objectFit: "cover" }}
      />
      <div
        style={{
          position: "absolute",
          left: 0,
          right: 0,
          bottom: layout.aspect === "9x16" ? 380 : 70,
          textAlign: "center",
          fontSize: layout.isCompact ? 42 : 48,
          fontWeight: 700,
          letterSpacing: "-0.03em",
          color: th.inkPrimary,
          textShadow: "0 14px 40px rgba(5,11,18,0.92)",
          opacity: cap,
        }}
      >
        {b.caption}
      </div>
    </AbsoluteFill>
  );
};

const Headline: React.FC<{ layout: LayoutMetrics; th: ThemeTokens; words: [string, string] }> = ({ layout, th, words }) => {
  const f = useCurrentFrame();
  const exit = M.accelExit(progress(f, 60, 75));
  const e1 = M.softLand(progress(f, 4, 20));
  const e2 = M.softLand(progress(f, 14, 30));
  return (
    <AbsoluteFill
      style={{
        display: "flex",
        flexDirection: "column",
        alignItems: "center",
        justifyContent: "center",
        padding: layout.isVert ? "200px 90px 340px" : "0 140px",
        gap: 8,
        fontSize: layout.h1Size + 10,
        fontWeight: 700,
        letterSpacing: "-0.045em",
        lineHeight: 1.06,
        textAlign: "center",
        textShadow: "0 18px 54px rgba(5,11,18,0.95)",
        transform: `scale(${lerp(1, 0.84, exit)})`,
        opacity: 1 - exit,
        filter: exit > 0 ? `blur(${exit * 10}px)` : undefined,
      }}
    >
      <div style={{ color: th.inkPrimary, opacity: e1, transform: `translate3d(0, ${(1 - e1) * 54}px, 0)` }}>{words[0]}</div>
      <div style={{ color: th.accent, opacity: e2, transform: `translate3d(0, ${(1 - e2) * 54}px, 0)` }}>{words[1]}</div>
    </AbsoluteFill>
  );
};

export const FeatureDemo: React.FC<{ demoId: string; aspect: AspectKey }> = ({ demoId, aspect }) => {
  const frame = useCurrentFrame();
  const layout = getLayout(aspect);
  const spec = DEMOS.find((d) => d.id === demoId)!;
  const th = spec.theme;
  const LOCK = 105;
  const HEAD = 75;
  const bodyFrames = spec.frames - HEAD - LOCK;
  const per = Math.floor(bodyFrames / spec.blocks.length);

  return (
    <AbsoluteFill style={{ background: th.bgDeep, fontFamily: '"CapWikiSans", sans-serif' }}>
      <style>{FONT_CSS}</style>
      <WorldGround frame={frame} totalFrames={spec.frames} theme={th} />
      <Sequence from={0} durationInFrames={HEAD}>
        <Headline layout={layout} th={th} words={spec.headline} />
      </Sequence>
      {spec.blocks.map((b, i) => {
        const dur = i === spec.blocks.length - 1 ? bodyFrames - per * i : per;
        const from = HEAD + per * i;
        return (
          <Sequence key={i} from={from} durationInFrames={dur}>
            {b.kind === "term" && <TermBlock b={b} layout={layout} th={th} dur={dur} />}
            {b.kind === "cards" && <CardsBlock b={b} layout={layout} th={th} dur={dur} />}
            {b.kind === "plate" && <PlateBlock b={b} layout={layout} th={th} dur={dur} />}
          </Sequence>
        );
      })}
      <Sequence from={spec.frames - LOCK} durationInFrames={LOCK}>
        <BrandLockup layout={layout} durationInFrames={LOCK} theme={th} tagline={spec.tagline} />
      </Sequence>
      <Audio src={staticFile(`audio/${spec.audio}`)} />
    </AbsoluteFill>
  );
};
