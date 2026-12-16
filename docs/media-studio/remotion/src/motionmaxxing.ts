/**
 * Measured Motionmaxxing easing curves & deterministic timing helpers.
 * Zero Math.random() — 100% frame-deterministic across parallel workers.
 */

export const clamp = (v: number, lo = 0, hi = 1): number =>
  v < lo ? lo : v > hi ? hi : v;

export const progress = (frame: number, start: number, end: number): number =>
  end <= start ? (frame >= start ? 1 : 0) : clamp((frame - start) / (end - start));

export const lerp = (a: number, b: number, t: number): number => a + (b - a) * t;

const cubicBezier = (x1: number, y1: number, x2: number, y2: number) => (t: number): number => {
  const u = clamp(t);
  // Newton-Raphson solve for parameter s given x(s) = u
  let s = u;
  for (let i = 0; i < 6; i++) {
    const cx = 3 * (1 - s) * (1 - s) * s * x1 + 3 * (1 - s) * s * s * x2 + s * s * s - u;
    const dx =
      3 * (1 - s) * (1 - s) * x1 +
      6 * (1 - s) * s * (x2 - x1) +
      3 * s * s * (1 - x2);
    if (Math.abs(dx) < 1e-6) break;
    s = clamp(s - cx / dx);
  }
  return 3 * (1 - s) * (1 - s) * s * y1 + 3 * (1 - s) * s * s * y2 + s * s * s;
};

export const M = {
  softLand: cubicBezier(0.16, 1.0, 0.3, 1.0),
  snapSettle: cubicBezier(0.18, 1.0, 0.22, 1.0),
  whip: cubicBezier(0.22, 1.0, 0.36, 1.0),
  accelExit: cubicBezier(0.55, 0.0, 0.85, 0.35),
  glide: cubicBezier(0.25, 0.8, 0.25, 1.0),
  softInOut: cubicBezier(0.42, 0.0, 0.58, 1.0),
};

/**
 * Natural irregular-burst command typing with guaranteed exact full-string landing
 * at frame >= endFrame (fixes Phase-A truncation defect).
 */
export const typeText = (
  full: string,
  frame: number,
  startFrame: number,
  endFrame: number
): string => {
  if (frame < startFrame) return "";
  if (frame >= endFrame) return full;
  const p = progress(frame, startFrame, endFrame);
  const raw = Math.floor(Math.pow(p, 0.92) * full.length + Math.sin(p * 16) * 1.1);
  return full.slice(0, clamp(raw, 0, full.length));
};
