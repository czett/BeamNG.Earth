"""Generate original German village soundscape WAV assets (pure Python, stdlib only).

Produces:
- mod/beamng_earth/levels/beamng_earth/art/sound/church_bell.wav
    3.2 s decaying bronze church bell strike (44.1 kHz, 16-bit mono PCM)
    with realistic inharmonic partials (hum, prime, tierce, quint, nominal, superquint).
- mod/beamng_earth/levels/beamng_earth/art/sound/cobble_roll_loop.wav
    1.8 s seamless low-frequency cobblestone tire-roll rumble loop (44.1 kHz, 16-bit mono PCM)
    synthesized strictly from integer-period harmonics so loop boundaries wrap sample-exact.
"""

from __future__ import annotations

import math
import os
import random
import struct
import wave


SAMPLE_RATE = 44100


def _write_mono_wav(path: str, samples: list[float], sample_rate: int = SAMPLE_RATE) -> None:
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    peak = max((abs(s) for s in samples), default=1.0)
    scale = 0.80 / max(peak, 1e-9)
    pcm = bytearray()
    for s in samples:
        v = int(round(max(-1.0, min(1.0, s * scale)) * 32767.0))
        pcm.extend(struct.pack("<h", v))
    with wave.open(path, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(bytes(pcm))


def synthesize_church_bell(duration_s: float = 3.2, f0: float = 220.0) -> list[float]:
    """Synthesize a bronze village church bell strike with inharmonic partials."""
    n = int(round(duration_s * SAMPLE_RATE))
    # Classic European bronze bell partial ratios (hum, prime, minor tierce, quint, nominal, upper partials)
    # tuple: (freq_ratio, amplitude, decay_tau_s, mod_hz, mod_depth)
    partials = (
        (0.500, 0.55, 2.40, 0.7, 0.08),   # Hum (octave below)
        (1.000, 1.00, 1.85, 1.1, 0.12),   # Prime
        (1.189, 0.68, 1.35, 1.6, 0.14),   # Minor tierce (inharmonic signature)
        (1.498, 0.42, 0.95, 2.1, 0.10),   # Quint
        (2.000, 0.58, 0.85, 1.8, 0.12),   # Nominal
        (2.514, 0.30, 0.48, 2.7, 0.08),   # Deciem
        (3.012, 0.22, 0.32, 3.2, 0.06),   # Undeciem
        (4.115, 0.15, 0.18, 0.0, 0.00),   # Strike brightness
    )
    attack_n = max(1, int(0.005 * SAMPLE_RATE))
    tail_n = max(1, int(0.060 * SAMPLE_RATE))
    out = [0.0] * n
    two_pi = 2.0 * math.pi

    for i in range(n):
        t = i / SAMPLE_RATE
        # Strike clapper transient (first ~15 ms)
        clapper = 0.28 * math.exp(-t / 0.006) * (
            math.sin(two_pi * 880.0 * t) + 0.6 * math.sin(two_pi * 1430.0 * t)
        )
        acc = clapper
        for ratio, amp, tau, mod_hz, mod_depth in partials:
            env = math.exp(-t / tau)
            if mod_hz > 0.0:
                env *= 1.0 + mod_depth * math.sin(two_pi * mod_hz * t)
            acc += amp * env * math.sin(two_pi * (f0 * ratio) * t)
        if i < attack_n:
            acc *= i / float(attack_n)
        elif i >= n - tail_n:
            acc *= (n - 1 - i) / float(tail_n)
        out[i] = acc
    return out


def synthesize_cobble_roll_loop(duration_s: float = 1.8) -> list[float]:
    """Synthesize a seamless periodic low-frequency cobblestone tire-roll rumble loop."""
    n = int(round(duration_s * SAMPLE_RATE))
    rng = random.Random(20261203)
    # Build purely from integer-cycle harmonics f_k = k / duration_s so t=0 and t=duration_s wrap identically.
    k_min = max(1, int(round(36.0 * duration_s)))
    k_max = int(round(620.0 * duration_s))
    modes: list[tuple[int, float, float]] = []
    for k in range(k_min, k_max + 1):
        freq = k / duration_s
        # Shaped tire-cavity + granite-paver spectrum: strong 55..140 Hz body, gentle roll-off above 220 Hz
        body = math.exp(-0.5 * ((freq - 82.0) / 36.0) ** 2)
        paver = 0.55 * math.exp(-0.5 * ((freq - 148.0) / 52.0) ** 2)
        grit = 0.22 * math.exp(-freq / 320.0)
        amp = (body + paver + grit) * (0.65 + 0.70 * rng.random())
        phase = rng.uniform(0.0, 2.0 * math.pi)
        modes.append((k, amp, phase))

    # Periodic stone-joint modulation (exact integer cycles per loop)
    mod1_k = max(1, int(round(16.0 * duration_s)))  # ~16 Hz stone joint cadence
    mod2_k = max(1, int(round(27.0 * duration_s)))  # ~27 Hz secondary irregularity
    two_pi_over_n = 2.0 * math.pi / float(n)

    out = [0.0] * n
    for i in range(n):
        ang = two_pi_over_n * i
        mod = 1.0 + 0.16 * math.sin(mod1_k * ang) + 0.10 * math.sin(mod2_k * ang + 1.1)
        s = 0.0
        for k, amp, phase in modes:
            s += amp * math.sin(k * ang + phase)
        out[i] = s * mod
    return out


def main() -> None:
    repo_root = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
    sound_dir = os.path.join(repo_root, "mod", "beamng_earth", "levels", "beamng_earth", "art", "sound")
    bell_path = os.path.join(sound_dir, "church_bell.wav")
    cobble_path = os.path.join(sound_dir, "cobble_roll_loop.wav")

    _write_mono_wav(bell_path, synthesize_church_bell())
    _write_mono_wav(cobble_path, synthesize_cobble_roll_loop())
    print(f"Wrote {bell_path} and {cobble_path}")


if __name__ == "__main__":
    main()
