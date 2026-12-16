"""Event-locked 48 kHz stereo sound design & EBU R128 mastering for Phase-B deliverables.

Generates:
- showcase-audio-54s.wav     (54.0s, event-locked to Showcase S1..S8)
- teaser-audio-13.5s.wav     (13.5s, event-locked to Short Teaser P1..P4)
- feature-audio-{18,20,22,24,26}s.wav (clean musical beds + beat cues for modular demos)
"""
from __future__ import annotations

import math
import subprocess
import wave
from pathlib import Path
import os
import numpy as np

SR = 48000
AUDIO_DIR = Path(os.environ.get("CAPWIKI_MEDIA_BUILD", "media-build")) / "audio"


def _mix_add(left: np.ndarray, right: np.ndarray, t_sec: float, sig: np.ndarray, pan: float = 0.0, gain: float = 1.0) -> None:
    i0 = int(round(t_sec * SR))
    if i0 >= len(left) or i0 + len(sig) <= 0:
        return
    s0 = max(0, -i0)
    d0 = max(0, i0)
    count = min(len(sig) - s0, len(left) - d0)
    chunk = sig[s0 : s0 + count] * gain
    gl = math.cos((pan + 1.0) * math.pi / 4.0)
    gr = math.sin((pan + 1.0) * math.pi / 4.0)
    left[d0 : d0 + count] += chunk * gl
    right[d0 : d0 + count] += chunk * gr


def _bell(hz: float, dur: float, attack: float = 0.008) -> np.ndarray:
    n = int(dur * SR)
    t = np.arange(n, dtype=np.float64) / SR
    env = np.minimum(1.0, t / max(attack, 1e-4)) * np.exp(-t * (4.0 / max(dur, 0.1)))
    sig = (
        0.65 * np.sin(2 * math.pi * hz * t)
        + 0.25 * np.sin(2 * math.pi * hz * 2.0 * t) * np.exp(-t * 6.0)
        + 0.10 * np.sin(2 * math.pi * hz * 3.01 * t) * np.exp(-t * 9.0)
    )
    return sig * env


def _click(hz: float = 1400.0, dur: float = 0.026) -> np.ndarray:
    n = int(dur * SR)
    t = np.arange(n, dtype=np.float64) / SR
    rng = np.random.default_rng(int(hz) + n)
    noise = rng.standard_normal(n) * np.exp(-t * 160.0)
    body = np.sin(2 * math.pi * hz * np.exp(-t * 35.0) * t) * np.exp(-t * 95.0)
    return 0.55 * body + 0.45 * noise


def _whoosh(dur: float = 0.34, seed: int = 7) -> np.ndarray:
    n = int(dur * SR)
    t = np.arange(n, dtype=np.float64) / SR
    rng = np.random.default_rng(seed)
    white = rng.standard_normal(n)
    kernel = np.ones(48) / 48.0
    filt = np.convolve(white, kernel, mode="same")
    env = np.sin(math.pi * (t / dur)) ** 2.2
    sweep = np.sin(2 * math.pi * (140.0 + 380.0 * (t / dur)) * t) * 0.24
    return (filt * 0.85 + sweep) * env


def _warm_pad(dur: float, freqs: list[float], fade_in: float = 0.4, fade_out: float = 1.2) -> tuple[np.ndarray, np.ndarray]:
    n = int(round(dur * SR))
    t = np.arange(n, dtype=np.float64) / SR
    l = np.zeros(n, dtype=np.float64)
    r = np.zeros(n, dtype=np.float64)
    for idx, f in enumerate(freqs):
        detune = 1.0 + (0.0022 if idx % 2 == 0 else -0.0022)
        mod = 0.88 + 0.12 * np.sin(2 * math.pi * (0.20 + 0.06 * idx) * t)
        l += np.sin(2 * math.pi * f * t) * mod / len(freqs)
        r += np.sin(2 * math.pi * (f * detune) * t + 0.4 * idx) * mod / len(freqs)
    env = np.ones(n, dtype=np.float64)
    fi = min(n, int(fade_in * SR))
    fo = min(n, int(fade_out * SR))
    if fi > 0:
        env[:fi] *= np.linspace(0.0, 1.0, fi) ** 1.5
    if fo > 0:
        env[n - fo :] *= np.linspace(1.0, 0.0, fo) ** 1.8
    return l * env, r * env


def _write_and_master(name: str, left: np.ndarray, right: np.ndarray, duration: float, lufs: float = -14.0) -> Path:
    peak = max(float(np.max(np.abs(left))), float(np.max(np.abs(right))), 1e-6)
    scale = min(1.0, 0.88 / peak)
    interleaved = np.empty(len(left) * 2, dtype=np.int16)
    interleaved[0::2] = np.clip(left * scale * 32767.0, -32767, 32767).astype(np.int16)
    interleaved[1::2] = np.clip(right * scale * 32767.0, -32767, 32767).astype(np.int16)
    AUDIO_DIR.mkdir(parents=True, exist_ok=True)
    raw = AUDIO_DIR / f"{name}-raw.wav"
    out = AUDIO_DIR / f"{name}.wav"
    with wave.open(str(raw), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(SR)
        wf.writeframes(interleaved.tobytes())
    subprocess.run(
        [
            "ffmpeg", "-y", "-i", str(raw),
            "-af", f"loudnorm=I={lufs}:TP=-1.0:LRA=11,atrim=0:{duration:.4f},asetpts=PTS-STARTPTS",
            "-ar", str(SR), "-ac", "2", "-c:a", "pcm_s16le", str(out),
        ],
        check=True,
        capture_output=True,
    )
    return out


def build_showcase_54s() -> Path:
    dur = 54.0
    n = int(round(dur * SR))
    left = np.zeros(n, dtype=np.float64)
    right = np.zeros(n, dtype=np.float64)

    # S1 (0.0-6.25s): Context flood tension + irregular ticks, 250ms silence dip before S2 at 6.5s
    pl, pr = _warm_pad(6.25, [65.41, 130.81, 196.0], fade_in=0.25, fade_out=0.28)
    left[: len(pl)] += pl * 0.24
    right[: len(pr)] += pr * 0.24
    for idx in range(14):
        t_tick = 0.4 + idx * 0.40
        _mix_add(left, right, t_tick, _click(900.0 + idx * 45.0, 0.022), pan=-0.35 + 0.05 * idx, gain=0.14)

    # S2..S8 (6.5s-53.8s): Warm technical harmonic progression
    beds = [
        (6.5, 14.0, [65.41, 130.81, 196.0, 293.66, 329.63]),   # S2-S3 Cmaj9
        (20.5, 10.0, [87.31, 174.61, 220.0, 261.63, 329.63]),  # S4 Fmaj7
        (30.5, 9.0, [98.0, 196.0, 246.94, 293.66, 392.0]),     # S5 Gadd9
        (39.5, 14.3, [65.41, 130.81, 196.0, 261.63, 329.63]),  # S6-S8 C resolve
    ]
    for start, bdur, freqs in beds:
        bl, br = _warm_pad(bdur, freqs, fade_in=0.35, fade_out=1.6 if start > 35 else 0.45)
        i0 = int(round(start * SR))
        c = min(len(bl), n - i0)
        left[i0 : i0 + c] += bl[:c] * 0.27
        right[i0 : i0 + c] += br[:c] * 0.27

    # S2 Turn chime (6.5s)
    _mix_add(left, right, 6.50, _bell(261.63, 1.6), pan=-0.15, gain=0.45)
    _mix_add(left, right, 6.55, _bell(392.00, 1.5), pan=0.15, gain=0.38)
    _mix_add(left, right, 6.60, _bell(587.33, 1.7), pan=0.0, gain=0.30)

    # S3 CLI Discovery (12.0s-20.5s): typing bursts + lock chime + cursor click at 20.35s
    _mix_add(left, right, 11.82, _whoosh(0.32, seed=11), gain=0.22)
    for idx in range(20):
        kt = 12.35 + idx * 0.115 + (0.04 if idx % 5 == 0 else 0.0)
        _mix_add(left, right, kt, _click(1600.0 + (idx % 4) * 140.0, 0.018), pan=-0.08 + (idx % 3) * 0.08, gain=0.17)
    _mix_add(left, right, 15.80, _bell(523.25, 0.9), pan=-0.1, gain=0.36)
    _mix_add(left, right, 15.90, _bell(659.25, 0.9), pan=0.1, gain=0.30)
    _mix_add(left, right, 20.30, _click(1200.0, 0.032), gain=0.48)

    # S4 MCP & read_skill climax (20.5s-30.5s): warm bloom + sha256 amber lock (26.8s)
    _mix_add(left, right, 20.55, _bell(440.0, 1.2), pan=-0.12, gain=0.34)
    _mix_add(left, right, 24.40, _whoosh(0.28, seed=21), gain=0.18)
    _mix_add(left, right, 26.80, _bell(659.25, 1.1), pan=0.12, gain=0.38)
    _mix_add(left, right, 26.90, _bell(880.0, 1.2), pan=0.0, gain=0.28)

    # S5 Ecosystem (30.5s-39.5s): 4 pillar pings
    _mix_add(left, right, 30.35, _whoosh(0.32, seed=31), gain=0.20)
    for idx, hz in enumerate([392.0, 440.0, 523.25, 587.33]):
        _mix_add(left, right, 32.5 + idx * 1.55, _bell(hz, 0.85), pan=-0.2 + idx * 0.13, gain=0.26)

    # S6 Outcome & Abstention (39.5s-46.5s)
    _mix_add(left, right, 39.35, _whoosh(0.30, seed=41), gain=0.20)
    _mix_add(left, right, 40.60, _bell(523.25, 0.9), pan=-0.15, gain=0.30)
    _mix_add(left, right, 43.60, _bell(440.0, 0.9), pan=0.15, gain=0.30)

    # S7 Install & Runtimes (46.5s-50.5s)
    for idx in range(10):
        _mix_add(left, right, 46.85 + idx * 0.11, _click(1580.0 + (idx % 3) * 130.0, 0.018), gain=0.16)
    _mix_add(left, right, 48.60, _bell(659.25, 0.8), gain=0.28)

    # S8 Brand Lockup (50.5s-54.0s) -> decays cleanly before 53.8s
    _mix_add(left, right, 50.35, _whoosh(0.28, seed=51), gain=0.18)
    _mix_add(left, right, 50.50, _bell(261.63, 2.6), pan=0.0, gain=0.44)
    _mix_add(left, right, 50.56, _bell(392.00, 2.4), pan=-0.18, gain=0.34)
    _mix_add(left, right, 50.62, _bell(659.25, 2.3), pan=0.18, gain=0.28)

    return _write_and_master("showcase-audio-54s", left, right, dur, lufs=-14.0)


def build_feature_bed(dur: int) -> Path:
    n = int(round(dur * SR))
    left = np.zeros(n, dtype=np.float64)
    right = np.zeros(n, dtype=np.float64)
    bl, br = _warm_pad(dur - 0.25, [65.41, 130.81, 196.0, 293.66, 329.63], fade_in=0.35, fade_out=1.5)
    left[: len(bl)] += bl * 0.28
    right[: len(br)] += br * 0.28
    # Intro chime
    _mix_add(left, right, 0.25, _bell(392.0, 1.1), pan=-0.1, gain=0.32)
    # Typing burst in act 1
    for i in range(12):
        _mix_add(left, right, 1.4 + i * 0.11, _click(1600.0 + (i % 4) * 120.0, 0.018), gain=0.16)
    # Mid reveal chime
    mid = dur * 0.42
    _mix_add(left, right, mid - 0.16, _whoosh(0.28, seed=dur), gain=0.18)
    _mix_add(left, right, mid, _bell(523.25, 1.0), pan=0.1, gain=0.34)
    # Detail highlight
    hi = dur * 0.68
    _mix_add(left, right, hi, _bell(659.25, 0.9), pan=-0.1, gain=0.30)
    # Outro resolve
    out_t = dur - 3.0
    _mix_add(left, right, out_t, _bell(261.63, 2.2), pan=0.0, gain=0.38)
    _mix_add(left, right, out_t + 0.06, _bell(392.00, 2.0), pan=0.14, gain=0.28)
    return _write_and_master(f"feature-audio-{dur}s", left, right, float(dur), lufs=-14.0)


def main() -> None:
    out = [build_showcase_54s()]
    for d in (18, 20, 22, 24, 26):
        out.append(build_feature_bed(d))
    for p in out:
        print("Mastered:", p)


if __name__ == "__main__":
    main()
