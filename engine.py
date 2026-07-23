"""Core DSP for Speaker Button.

Onset detection, tap feature extraction, and double-tap gating. Deliberately has
no audio-device or UI dependencies: you feed it blocks of mono float32 samples and
it emits Tap / Gesture events. That keeps it unit-testable offline (see smoke_test.py)
and reusable from both calibrate.py and monitor.py.
"""

from __future__ import annotations

from dataclasses import dataclass
import numpy as np
from scipy.signal import butter, sosfilt, sosfilt_zi


@dataclass
class Config:
    samplerate: int = 48000
    blocksize: int = 512          # frames per audio callback

    # onset detection
    highpass_hz: float = 1800.0   # emphasize the tap "click", reject rumble / most music
    hop: int = 128                # onset analysis frame (~2.7 ms @ 48k)
    noise_tc_sec: float = 0.5     # noise-floor tracker time constant
    onset_ratio: float = 12.0     # fire when frame energy > ratio * noise floor
    onset_abs_floor: float = 2e-4 # absolute energy floor (don't trigger on silence)
    refractory_ms: float = 70.0   # ignore new onsets for this long after one

    # tap window captured around each onset (for feature extraction)
    pre_ms: float = 6.0
    post_ms: float = 60.0

    # double-tap gate
    doubletap_min_ms: float = 90.0
    doubletap_max_ms: float = 450.0

    # spectral fingerprint
    n_bands: int = 32
    band_lo_hz: float = 250.0

    @property
    def refractory_samples(self) -> int:
        return int(self.refractory_ms * 1e-3 * self.samplerate)

    @property
    def pre_samples(self) -> int:
        return int(self.pre_ms * 1e-3 * self.samplerate)

    @property
    def post_samples(self) -> int:
        return int(self.post_ms * 1e-3 * self.samplerate)


@dataclass
class Tap:
    t: float                 # onset time in seconds (global stream clock)
    peak_db: float           # onset peak level
    features: np.ndarray     # spectral fingerprint used for L/R classification


@dataclass
class Gesture:
    kind: str                # "double" or "single"
    t: float
    features: np.ndarray
    peak_db: float
    gap_ms: float | None = None   # inter-tap gap for double taps


def _db(x: float) -> float:
    return float(20.0 * np.log10(max(x, 1e-9)))


class OnsetDetector:
    """Detects impulsive onsets in a mono stream and extracts a fingerprint per tap."""

    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.sos = butter(4, cfg.highpass_hz / (cfg.samplerate / 2), btype="high", output="sos")
        self._zi = sosfilt_zi(self.sos)
        self._zi_ready = False

        self.n = 0                                   # total samples seen
        self.nf = cfg.onset_abs_floor                # noise-floor energy estimate
        self._alpha = 1.0 - np.exp(-cfg.hop / (cfg.samplerate * cfg.noise_tc_sec))
        self._last_onset_n = -10 ** 9

        self._maxhist = int(0.5 * cfg.samplerate)
        self.history = np.zeros(0, dtype=np.float32)
        self._pending: list[dict] = []               # onsets awaiting their post-window

        self.cur_env = 0.0                           # smoothed amplitude, for the meter

        self._edges = np.logspace(
            np.log10(cfg.band_lo_hz),
            np.log10(cfg.samplerate / 2 * 0.98),
            cfg.n_bands + 1,
        )

    # -- public ----------------------------------------------------------------

    def process_block(self, block: np.ndarray) -> list[Tap]:
        cfg = self.cfg
        block = np.asarray(block, dtype=np.float32).ravel()
        if block.size == 0:
            return []

        block_start = self.n
        hp = self._highpass(block)

        # scan hops for onsets
        h = cfg.hop
        n_hops = len(hp) // h
        for k in range(n_hops):
            frame = hp[k * h:(k + 1) * h]
            e = float(np.mean(frame * frame))
            amp = np.sqrt(e)
            self.cur_env = max(amp, self.cur_env * 0.90)   # fast attack, slow release
            gi = block_start + k * h + h // 2
            thresh = max(cfg.onset_abs_floor, self.nf * cfg.onset_ratio)
            if e > thresh and (gi - self._last_onset_n) > cfg.refractory_samples:
                self._last_onset_n = gi
                self._pending.append({"n": gi, "peak": amp})
            else:
                self.nf += self._alpha * (e - self.nf)
                self.nf = max(self.nf, 1e-9)

        # store history and advance the clock
        self.history = np.concatenate([self.history, block])[-self._maxhist:]
        self.n += len(block)
        n0 = self.n - len(self.history)     # global index of history[0]
        latest = self.n - 1

        # resolve any onset that now has a full post-window available
        taps: list[Tap] = []
        still: list[dict] = []
        for p in self._pending:
            if latest >= p["n"] + cfg.post_samples:
                start = p["n"] - cfg.pre_samples
                end = p["n"] + cfg.post_samples
                rs = max(0, start - n0)
                re = end - n0
                win = self.history[rs:re]
                if len(win) >= 16:
                    taps.append(Tap(t=p["n"] / cfg.samplerate,
                                    peak_db=_db(p["peak"]),
                                    features=self._features(win)))
            else:
                still.append(p)
        self._pending = still
        return taps

    def meter(self) -> tuple[float, float]:
        """Return (input_db, threshold_db) for display."""
        thresh_amp = np.sqrt(max(self.cfg.onset_abs_floor, self.nf * self.cfg.onset_ratio))
        return _db(self.cur_env), _db(thresh_amp)

    @property
    def noise_floor_db(self) -> float:
        return _db(np.sqrt(self.nf))

    # -- internals -------------------------------------------------------------

    def _highpass(self, block: np.ndarray) -> np.ndarray:
        if not self._zi_ready:
            self._zi = self._zi * block[0]
            self._zi_ready = True
        y, self._zi = sosfilt(self.sos, block, zi=self._zi)
        return y

    def _features(self, win: np.ndarray) -> np.ndarray:
        cfg = self.cfg
        w = win - np.mean(win)
        n = len(w)

        rms = float(np.sqrt(np.mean(w * w)) + 1e-9)
        peak = float(np.max(np.abs(w)) + 1e-9)
        crest = peak / rms
        zcr = float(np.mean(np.abs(np.diff(np.sign(w)))) / 2.0)
        half = n // 2
        decay = float((np.sum(w[half:] ** 2) + 1e-9) / (np.sum(w[:half] ** 2) + 1e-9))

        mag = np.abs(np.fft.rfft(w * np.hanning(n)))
        power = mag * mag
        freqs = np.fft.rfftfreq(n, 1.0 / cfg.samplerate)
        centroid = float(np.sum(freqs * power) / (np.sum(power) + 1e-12))

        idx = np.digitize(freqs, self._edges) - 1
        bands = np.zeros(cfg.n_bands)
        for b in range(cfg.n_bands):
            sel = idx == b
            if np.any(sel):
                bands[b] = np.sum(power[sel])
        bands = np.log(bands + 1e-8)

        scalars = np.array([np.log(rms), crest, zcr, np.log(centroid + 1.0), np.log(decay + 1e-6)])
        return np.concatenate([bands, scalars]).astype(np.float32)


class GestureRecognizer:
    """Turns a stream of Taps into double-tap gestures (single taps are surfaced but ignored)."""

    def __init__(self, cfg: Config):
        self.cfg = cfg
        self._pending: Tap | None = None

    def update(self, taps: list[Tap]) -> list[Gesture]:
        events: list[Gesture] = []
        for tap in taps:
            if self._pending is not None:
                gap = tap.t - self._pending.t
                lo = self.cfg.doubletap_min_ms / 1000.0
                hi = self.cfg.doubletap_max_ms / 1000.0
                if lo <= gap <= hi:
                    feats = (self._pending.features + tap.features) / 2.0
                    events.append(Gesture("double", t=tap.t, features=feats,
                                          peak_db=max(self._pending.peak_db, tap.peak_db),
                                          gap_ms=gap * 1000.0))
                    self._pending = None
                    continue
                events.append(self._as_single(self._pending))
            self._pending = tap
        return events

    def tick(self, now: float) -> list[Gesture]:
        """Flush a lone tap once its double-tap window has elapsed."""
        if self._pending is not None and (now - self._pending.t) > self.cfg.doubletap_max_ms / 1000.0:
            g = self._as_single(self._pending)
            self._pending = None
            return [g]
        return []

    @staticmethod
    def _as_single(tap: Tap) -> Gesture:
        return Gesture("single", t=tap.t, features=tap.features, peak_db=tap.peak_db)
