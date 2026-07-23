"""Microphone capture. Thin wrapper over sounddevice that yields mono float32 blocks."""

from __future__ import annotations

import queue

import numpy as np
import sounddevice as sd

from engine import Config


def list_devices() -> str:
    return str(sd.query_devices())


def default_input_name() -> str:
    try:
        idx = sd.default.device[0]
        return sd.query_devices(idx)["name"]
    except Exception:
        return "default"


class MicStream:
    """Context manager. Iterate `.blocks()` to get mono float32 numpy arrays."""

    def __init__(self, cfg: Config, device=None):
        self.cfg = cfg
        self.device = device
        self._q: queue.Queue = queue.Queue()
        self._stream: sd.InputStream | None = None

    def __enter__(self) -> "MicStream":
        self._stream = sd.InputStream(
            samplerate=self.cfg.samplerate,
            blocksize=self.cfg.blocksize,
            channels=1,
            dtype="float32",
            device=self.device,
            callback=self._callback,
        )
        self._stream.start()
        return self

    def __exit__(self, *exc) -> None:
        if self._stream is not None:
            self._stream.stop()
            self._stream.close()

    def _callback(self, indata, frames, time_info, status) -> None:
        # status flags (overflows etc.) are non-fatal for our purposes; drop them.
        self._q.put(indata[:, 0].copy())

    def blocks(self):
        """Yield captured blocks. Blocks briefly waiting for audio; safe to break out of."""
        while True:
            try:
                yield self._q.get(timeout=0.2)
            except queue.Empty:
                yield np.zeros(0, dtype=np.float32)
