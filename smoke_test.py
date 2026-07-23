"""Offline check of the detection + double-tap gating pipeline (no microphone).

Synthesizes tap-like transients, streams them through the real OnsetDetector in blocks,
and asserts that onsets are detected and double-taps are gated correctly.

Run:  python smoke_test.py
"""

from __future__ import annotations

import numpy as np

from engine import Config, OnsetDetector, GestureRecognizer

rng = np.random.default_rng(0)


def synth_tap(cfg: Config, freq: float = 3200.0, dur_s: float = 0.05, amp: float = 0.6) -> np.ndarray:
    n = int(dur_s * cfg.samplerate)
    t = np.arange(n) / cfg.samplerate
    body = np.sin(2 * np.pi * freq * t) * np.exp(-t / 0.012)
    click = rng.standard_normal(n) * np.exp(-t / 0.004)
    return (amp * (0.7 * body + 0.5 * click)).astype(np.float32)


def build_signal(cfg: Config, times, seconds: float) -> np.ndarray:
    sig = (rng.standard_normal(int(seconds * cfg.samplerate)) * 0.003).astype(np.float32)
    tap = synth_tap(cfg)
    for at_s in times:
        i = int(at_s * cfg.samplerate)
        sig[i:i + len(tap)] += tap[: len(sig) - i]
    return sig


def stream(detector, recognizer, signal, cfg):
    gestures = []
    for i in range(0, len(signal), cfg.blocksize):
        block = signal[i:i + cfg.blocksize]
        taps = detector.process_block(block)
        if recognizer is None:
            gestures += taps
        else:
            gestures += recognizer.update(taps)
    return gestures


def main() -> int:
    cfg = Config()
    ok = True

    # 1) detection: 6 taps spaced 0.4s apart -> ~6 onsets
    det = OnsetDetector(cfg)
    taps = stream(det, None, build_signal(cfg, [0.5 + 0.4 * i for i in range(6)], 4.0), cfg)
    print(f"[detection]   fired {len(taps)}/6 onsets")
    ok &= 5 <= len(taps) <= 7

    # 2) double-tap gate: two taps 0.2s apart -> one 'double'; a lone tap -> 'single'
    det, rec = OnsetDetector(cfg), GestureRecognizer(cfg)
    gestures = stream(det, rec, build_signal(cfg, [0.5, 0.7, 1.6], 2.5), cfg)
    gestures += rec.tick(now=10.0)
    kinds = [g.kind for g in gestures]
    print(f"[gate]        gestures = {kinds}")
    ok &= kinds.count("double") == 1 and kinds.count("single") == 1

    # 3) rejection: taps spaced too far apart are NOT a double-tap
    det, rec = OnsetDetector(cfg), GestureRecognizer(cfg)
    gestures = stream(det, rec, build_signal(cfg, [0.5, 1.3], 2.0), cfg)
    gestures += rec.tick(now=10.0)
    print(f"[spacing]     wide gap -> {[g.kind for g in gestures]}")
    ok &= all(g.kind == "single" for g in gestures)

    print("\nRESULT:", "PASS ✅" if ok else "FAIL ❌")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
