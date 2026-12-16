"""Deterministic local 48 kHz stereo sound design & EBU R128 mastering (0 API cost)."""
from __future__ import annotations

import math
import subprocess
import sys
import wave
from pathlib import Path
import os
import numpy as np

SR = 48000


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
    env = np.minimum(1.0, t / max(attack, 1e-4)) * np.exp(-t * (4.2 / max(dur, 0.1)))
    sig = (
        0.65 * np.sin(2 * math.pi * hz * t)
        + 0.25 * np.sin(2 * math.pi * hz * 2.0 * t) * np.exp(-t * 6.0)
        + 0.10 * np.sin(2 * math.pi * hz * 3.01 * t) * np.exp(-t * 9.0)
    )
    return sig * env


def _click(hz: float = 1400.0, dur: float = 0.028) -> np.ndarray:
    n = int(dur * SR)
    t = np.arange(n, dtype=np.float64) / SR
    rng = np.random.default_rng(int(hz) + n)
    noise = rng.standard_normal(n) * np.exp(-t * 160.0)
    body = np.sin(2 * math.pi * hz * np.exp(-t * 35.0) * t) * np.exp(-t * 95.0)
    return 0.55 * body + 0.45 * noise


def _whoosh(dur: float = 0.36, seed: int = 7) -> np.ndarray:
    n = int(dur * SR)
    t = np.arange(n, dtype=np.float64) / SR
    rng = np.random.default_rng(seed)
    white = rng.standard_normal(n)
    # Smooth simple moving average lowpass
    kernel = np.ones(48) / 48.0
    filt = np.convolve(white, kernel, mode="same")
    env = np.sin(math.pi * (t / dur)) ** 2.2
    sweep = np.sin(2 * math.pi * (140.0 + 380.0 * (t / dur)) * t) * 0.25
    return (filt * 0.85 + sweep) * env


def _warm_pad(dur: float, freqs: list[float], fade_in: float = 0.4, fade_out: float = 1.2) -> tuple[np.ndarray, np.ndarray]:
    n = int(dur * SR)
    t = np.arange(n, dtype=np.float64) / SR
    l = np.zeros(n, dtype=np.float64)
    r = np.zeros(n, dtype=np.float64)
    for idx, f in enumerate(freqs):
        detune = 1.0 + (0.0022 if idx % 2 == 0 else -0.0022)
        mod = 0.88 + 0.12 * np.sin(2 * math.pi * (0.22 + 0.07 * idx) * t)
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


def _write_wav(path: Path, left: np.ndarray, right: np.ndarray) -> None:
    peak = max(float(np.max(np.abs(left))), float(np.max(np.abs(right))), 1e-6)
    scale = min(1.0, 0.88 / peak)
    interleaved = np.empty(len(left) * 2, dtype=np.int16)
    interleaved[0::2] = np.clip(left * scale * 32767.0, -32767, 32767).astype(np.int16)
    interleaved[1::2] = np.clip(right * scale * 32767.0, -32767, 32767).astype(np.int16)
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(SR)
        wf.writeframes(interleaved.tobytes())


def _master_ebur128(raw_wav: Path, out_wav: Path, duration: float, target_lufs: float = -14.0) -> None:
    cmd = [
        "ffmpeg",
        "-y",
        "-i",
        str(raw_wav),
        "-af",
        f"loudnorm=I={target_lufs}:TP=-1.0:LRA=11,atrim=0:{duration:.4f},asetpts=PTS-STARTPTS",
        "-ar",
        str(SR),
        "-ac",
        "2",
        "-c:a",
        "pcm_s16le",
        str(out_wav),
    ]
    subprocess.run(cmd, check=True, capture_output=True)


def build_prototype_audio(out_dir: Path) -> Path:
    dur = 13.5
    n = int(round(dur * SR))
    left = np.zeros(n, dtype=np.float64)
    right = np.zeros(n, dtype=np.float64)

    # 1. Act 1 tension (0.0 - 2.78s), then 220ms silence dip before Turn at 3.0s
    pl, pr = _warm_pad(2.78, [65.41, 130.81, 196.0], fade_in=0.15, fade_out=0.22)
    left[: len(pl)] += pl * 0.24
    right[: len(pr)] += pr * 0.24
    for idx, t_tick in enumerate([0.35, 0.72, 1.05, 1.32, 1.56, 1.82, 2.08, 2.34]):
        _mix_add(left, right, t_tick, _click(920.0 + idx * 65.0, 0.022), pan=(-0.35 + 0.1 * idx), gain=0.16)

    # 2. Main warm harmonic bed from 3.0s to 13.35s (C major 9 / add9 technical calm)
    bl, br = _warm_pad(10.35, [65.41, 130.81, 196.0, 293.66, 329.63], fade_in=0.25, fade_out=1.45)
    i_bed = int(3.0 * SR)
    left[i_bed : i_bed + len(bl)] += bl * 0.28
    right[i_bed : i_bed + len(br)] += br * 0.28

    # 3. Turn hit at 3.0s (CapWiki Y-Graph crystallizes)
    _mix_add(left, right, 3.00, _bell(261.63, 1.4), pan=-0.15, gain=0.45)
    _mix_add(left, right, 3.04, _bell(392.00, 1.3), pan=0.15, gain=0.38)
    _mix_add(left, right, 3.08, _bell(587.33, 1.5), pan=0.0, gain=0.30)

    # 4. Irregular mechanical typing bursts (4.05s - 5.45s)
    key_times = [4.05, 4.12, 4.18, 4.30, 4.37, 4.44, 4.58, 4.64, 4.71, 4.86, 4.92, 5.00, 5.15, 5.22, 5.31, 5.40]
    for idx, kt in enumerate(key_times):
        _mix_add(left, right, kt, _click(1650.0 + (idx % 4) * 140.0, 0.018), pan=-0.08 + (idx % 3) * 0.08, gain=0.18)

    # 5. Discovery 3-candidate lock (6.00s)
    _mix_add(left, right, 5.82, _whoosh(0.32, seed=11), pan=0.0, gain=0.22)
    _mix_add(left, right, 6.00, _bell(523.25, 0.85), pan=-0.1, gain=0.36)
    _mix_add(left, right, 6.09, _bell(659.25, 0.85), pan=0.1, gain=0.30)

    # 6. Oversized cursor click on skill::a11y-aria-audit (7.90s) + SKILL.md bloom + sha256 lock (9.35s)
    _mix_add(left, right, 7.90, _click(1200.0, 0.032), pan=0.0, gain=0.48)
    _mix_add(left, right, 8.02, _bell(440.00, 1.1), pan=-0.12, gain=0.32)
    _mix_add(left, right, 9.35, _bell(659.25, 1.0), pan=0.12, gain=0.36)
    _mix_add(left, right, 9.43, _bell(880.00, 1.1), pan=0.0, gain=0.26)

    # 7. Brand Lockup resolve (10.80s) -> clean decay to silence by 13.35s
    _mix_add(left, right, 10.65, _whoosh(0.30, seed=19), pan=0.0, gain=0.18)
    _mix_add(left, right, 10.80, _bell(261.63, 2.2), pan=0.0, gain=0.42)
    _mix_add(left, right, 10.85, _bell(392.00, 2.1), pan=-0.18, gain=0.32)
    _mix_add(left, right, 10.90, _bell(659.25, 2.0), pan=0.18, gain=0.26)

    raw_path = out_dir / "proto-audio-13.5s-raw.wav"
    master_path = out_dir / "proto-audio-13.5s.wav"
    _write_wav(raw_path, left, right)
    _master_ebur128(raw_path, master_path, dur, target_lufs=-14.0)
    return master_path


def build_animatic_audio(out_dir: Path) -> Path:
    dur = 54.0
    n = int(round(dur * SR))
    left = np.zeros(n, dtype=np.float64)
    right = np.zeros(n, dtype=np.float64)
    bl, br = _warm_pad(53.4, [65.41, 130.81, 196.0, 293.66], fade_in=0.5, fade_out=1.8)
    left[: len(bl)] += bl * 0.25
    right[: len(br)] += br * 0.25
    # Scene boundary markers (S1..S8)
    for t_cut, hz in [(6.5, 392.0), (12.0, 440.0), (20.5, 523.25), (30.5, 587.33), (39.5, 440.0), (46.5, 523.25), (50.5, 261.63)]:
        _mix_add(left, right, t_cut, _bell(hz, 1.1), pan=0.0, gain=0.42)
    raw_path = out_dir / "animatic-audio-54s-raw.wav"
    master_path = out_dir / "animatic-audio-54s.wav"
    _write_wav(raw_path, left, right)
    _master_ebur128(raw_path, master_path, dur, target_lufs=-16.0)
    return master_path


if __name__ == "__main__":
    audio_dir = Path(os.environ.get("CAPWIKI_MEDIA_BUILD", "media-build")) / "audio"
    p1 = build_prototype_audio(audio_dir)
    p2 = build_animatic_audio(audio_dir)
    print(f"Synthesized & mastered: {p1} and {p2}")
