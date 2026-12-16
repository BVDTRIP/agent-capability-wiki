import React from "react";
import { AbsoluteFill, staticFile, useCurrentFrame } from "remotion";
import { M, lerp, progress } from "./motionmaxxing";

export type AspectKey = "16x9" | "9x16" | "4x5" | "1x1";

export interface ThemeTokens {
  id: "public";
  bgDeep: string;
  bgRadial: string;
  bgCanvas: string;
  bgSurface: string;
  bgSurfaceHi: string;
  borderMuted: string;
  accent: string;
  warm: string;
  tension: string;
  inkPrimary: string;
  inkSecondary: string;
  dotRgba: string;
  repoUrl: string;
  brandName: string;
}

export const PUBLIC_THEME: ThemeTokens = {
  id: "public",
  bgDeep: "#0b1522",
  bgRadial: "#152b42",
  bgCanvas: "#101d2d",
  bgSurface: "#16283b",
  bgSurfaceHi: "#1a334a",
  borderMuted: "#35516b",
  accent: "#65e6ea",
  warm: "#f6c67c",
  tension: "#f87171",
  inkPrimary: "#f5f7fa",
  inkSecondary: "#b8c5d5",
  dotRgba: "rgba(101, 230, 234, 0.14)",
  repoUrl: "github.com/BVDTRIP/agent-capability-wiki",
  brandName: "CapWiki",
};


export interface LayoutMetrics {
  aspect: AspectKey;
  W: number;
  H: number;
  isVert: boolean;
  isCompact: boolean;
  cardLeft: number;
  cardTop: number;
  cardWidth: number;
  padX: number;
  padY: number;
  h1Size: number;
  cmdSize: number;
  rowTitleSize: number;
  bodySize: number;
  monoSize: number;
  wordmarkSize: number;
  subSize: number;
  cursorSize: number;
}

export const getLayout = (aspect: AspectKey): LayoutMetrics => {
  switch (aspect) {
    case "9x16":
      // Strict social safe zone: x in [90, 930] (width 840), y in [200, 1580]
      return {
        aspect,
        W: 1080,
        H: 1920,
        isVert: true,
        isCompact: false,
        cardLeft: 96,
        cardTop: 520,
        cardWidth: 830,
        padX: 34,
        padY: 34,
        h1Size: 74,
        cmdSize: 30,
        rowTitleSize: 34,
        bodySize: 26,
        monoSize: 22,
        wordmarkSize: 98,
        subSize: 28,
        cursorSize: 84,
      };
    case "4x5":
      return {
        aspect,
        W: 1080,
        H: 1350,
        isVert: true,
        isCompact: true,
        cardLeft: 80,
        cardTop: 300,
        cardWidth: 920,
        padX: 34,
        padY: 32,
        h1Size: 70,
        cmdSize: 30,
        rowTitleSize: 34,
        bodySize: 24,
        monoSize: 21,
        wordmarkSize: 96,
        subSize: 28,
        cursorSize: 88,
      };
    case "1x1":
      return {
        aspect,
        W: 1080,
        H: 1080,
        isVert: false,
        isCompact: true,
        cardLeft: 76,
        cardTop: 200,
        cardWidth: 928,
        padX: 32,
        padY: 28,
        h1Size: 66,
        cmdSize: 28,
        rowTitleSize: 32,
        bodySize: 23,
        monoSize: 20,
        wordmarkSize: 90,
        subSize: 27,
        cursorSize: 86,
      };
    case "16x9":
    default:
      return {
        aspect: "16x9",
        W: 1920,
        H: 1080,
        isVert: false,
        isCompact: false,
        cardLeft: 210,
        cardTop: 230,
        cardWidth: 1500,
        padX: 42,
        padY: 36,
        h1Size: 92,
        cmdSize: 34,
        rowTitleSize: 38,
        bodySize: 26,
        monoSize: 23,
        wordmarkSize: 116,
        subSize: 34,
        cursorSize: 108,
      };
  }
};

export const FONT_CSS = `
@font-face {
  font-family: "CapWikiSans";
  src: url("${staticFile("fonts/InterVariable.woff2")}") format("woff2");
  font-weight: 100 900;
  font-style: normal;
  font-display: block;
}
@font-face {
  font-family: "CapWikiMono";
  src: url("${staticFile("fonts/CascadiaMono.ttf")}") format("truetype");
  font-weight: 200 700;
  font-style: normal;
  font-display: block;
}
* { box-sizing: border-box; }
`;

export const YMark: React.FC<{ size?: number; theme?: ThemeTokens }> = ({
  size = 112,
  theme = PUBLIC_THEME,
}) => (
  <svg width={size} height={size} viewBox="0 0 120 120" fill="none">
    <rect width="120" height="120" rx="28" fill={theme.accent} />
    <path
      d="M32 34L60 62L88 34M60 62V92"
      stroke={theme.bgCanvas}
      strokeWidth="8"
      strokeLinecap="round"
      strokeLinejoin="round"
    />
    <circle cx="32" cy="34" r="9" fill={theme.bgCanvas} />
    <circle cx="88" cy="34" r="9" fill={theme.bgCanvas} />
    <circle cx="60" cy="92" r="9" fill={theme.bgCanvas} />
    <circle cx="60" cy="62" r="10.5" fill={theme.bgCanvas} />
  </svg>
);

export const WorldGround: React.FC<{
  frame: number;
  totalFrames: number;
  theme?: ThemeTokens;
}> = ({ frame, totalFrames, theme = PUBLIC_THEME }) => {
  const driftY = lerp(0, -110, frame / Math.max(1, totalFrames));
  const driftX = lerp(0, -36, frame / Math.max(1, totalFrames));
  return (
    <AbsoluteFill style={{ background: theme.bgDeep, overflow: "hidden" }}>
      <AbsoluteFill
        style={{
          background: `radial-gradient(ellipse 68% 58% at 50% 48%, ${theme.bgRadial} 0%, ${theme.bgDeep} 76%)`,
        }}
      />
      <AbsoluteFill
        style={{
          inset: -180,
          backgroundImage: `radial-gradient(${theme.dotRgba} 1.5px, transparent 1.5px)`,
          backgroundSize: "64px 64px",
          opacity: 0.58,
          transform: `translate3d(${driftX}px, ${driftY}px, 0)`,
        }}
      />
    </AbsoluteFill>
  );
};

export const OversizedCursor: React.FC<{
  size: number;
  x: number;
  y: number;
  scale?: number;
  rot?: number;
}> = ({ size, x, y, scale = 1, rot = 0 }) => (
  <svg
    width={size}
    height={size}
    viewBox="0 0 24 24"
    fill="none"
    style={{
      position: "absolute",
      left: x,
      top: y,
      transformOrigin: "16% 8%",
      transform: `scale(${scale}) rotate(${rot}deg)`,
      filter: "drop-shadow(0 12px 22px rgba(0,0,0,0.62))",
      zIndex: 50,
    }}
  >
    <path
      d="M4 2L20 12.5L12.5 14L9 21L4 2Z"
      fill="#f5f7fa"
      stroke="#0b1522"
      strokeWidth="2"
      strokeLinejoin="round"
    />
  </svg>
);

/**
 * Brand Lockup Sign-Off calibrated for Gate G3 PASS:
 * Motion settles strictly at (durationInFrames - 34) -> 1.13s resolved static hold (<= 1.4s).
 */
export const BrandLockup: React.FC<{
  layout: LayoutMetrics;
  durationInFrames: number;
  theme?: ThemeTokens;
  tagline?: string;
}> = ({ layout, durationInFrames, theme = PUBLIC_THEME, tagline }) => {
  const f = useCurrentFrame();
  const settleEnd = Math.max(36, durationInFrames - 34); // leaves exactly 34f (1.13s) static hold
  const brandE = M.snapSettle(progress(f, 0, 22));
  // Resolve the destination last, with a visible camera arrival rather than imperceptible drift.
  const tagE = M.softLand(progress(f, 14, Math.min(34, settleEnd - 12)));
  const arrive = progress(f, settleEnd - 16, settleEnd);
  const subE = arrive;
  const finalDrift = lerp(0.86, 1.0, arrive);

  return (
    <AbsoluteFill
      style={{
        display: "flex",
        flexDirection: "column",
        alignItems: "center",
        justifyContent: "center",
        gap: layout.isCompact ? 24 : 32,
        padding: layout.isVert ? "200px 96px 340px" : "80px",
        transform: `translate3d(0, ${(1 - arrive) * 100}px, 0) scale(${finalDrift})`,
      }}
    >
      <div
        style={{
          display: "flex",
          flexDirection: layout.isVert ? "column" : "row",
          alignItems: "center",
          justifyContent: "center",
          gap: 30,
          opacity: brandE,
          transform: `scale(${lerp(1.26, 1.0, brandE)})`,
        }}
      >
        <YMark size={layout.isCompact ? 104 : 118} theme={theme} />
        <div
          style={{
            fontFamily: '"CapWikiSans", sans-serif',
            fontSize: layout.wordmarkSize,
            fontWeight: 700,
            letterSpacing: "-0.045em",
            color: theme.inkPrimary,
            textAlign: "center",
          }}
        >
          {theme.brandName}
        </div>
      </div>

      {tagline && (
        <div
          style={{
            fontFamily: '"CapWikiSans", sans-serif',
            fontSize: layout.isCompact ? 30 : 36,
            fontWeight: 500,
            color: theme.inkSecondary,
            textAlign: "center",
            opacity: tagE,
            transform: `translate3d(0, ${(1 - tagE) * 18}px, 0)`,
          }}
        >
          {tagline}
        </div>
      )}

      <div
        style={{
          fontFamily: '"CapWikiMono", monospace',
          fontSize: layout.subSize,
          color: theme.accent,
          textAlign: "center",
          opacity: subE,
          transform: `translate3d(0, ${(1 - subE) * 22}px, 0)`,
        }}
      >
        {theme.repoUrl}
      </div>
    </AbsoluteFill>
  );
};
