"""Clean terminal UI for the single-button monitor (rich)."""

from __future__ import annotations

import time
from collections import deque
from datetime import datetime

from rich.panel import Panel
from rich.table import Table
from rich.text import Text

ACCENT = "cyan"
_SPARK = " ▁▂▃▄▅▆▇█"
_FLASH_S = 0.8   # how long the big indicator stays lit after a fire


def level_bar(db: float, thr_db: float, width: int = 36, lo: float = -60.0, hi: float = 0.0) -> Text:
    """Horizontal meter from lo..hi dB with a threshold tick."""
    def pos(x):
        return int(round((min(max(x, lo), hi) - lo) / (hi - lo) * (width - 1)))
    fill = pos(db)
    tick = pos(thr_db)
    t = Text()
    for i in range(width):
        if i == tick:
            t.append("│", style="bold white")
        elif i <= fill:
            style = "red" if db > thr_db else ("yellow" if i > width * 0.55 else "green")
            t.append("█", style=style)
        else:
            t.append("─", style="grey37")
    t.append(f"  {max(db, lo):6.1f} dB", style="grey70")
    t.append(f"   thr {thr_db:5.1f}", style="grey50")
    return t


def sparkline(values, width: int = 48, lo: float = -60.0, hi: float = 0.0) -> Text:
    t = Text()
    for v in list(values)[-width:]:
        frac = (min(max(v, lo), hi) - lo) / (hi - lo)
        ch = _SPARK[int(frac * (len(_SPARK) - 1))]
        style = "red" if v > -12 else ("yellow" if v > -30 else "cyan")
        t.append(ch, style=style)
    return t


class Dashboard:
    def __init__(self, cfg, device_name: str, action_label: str):
        self.cfg = cfg
        self.device_name = device_name
        self.action_label = action_label
        self.env_hist: deque = deque(maxlen=64)
        self.events: deque = deque(maxlen=10)
        self.counts = {"fired": 0, "muted": 0, "ignored": 0, "rejected": 0}
        self.fired_at = -100.0
        self.muted = False

    def push_event(self, kind: str, peak_db: float, gap_ms: float | None) -> None:
        now = datetime.now().strftime("%H:%M:%S.%f")[:-3]
        if kind == "fired":
            self.counts["fired"] += 1
            self.fired_at = time.monotonic()
            label = Text("DOUBLE-TAP  →  ", style="grey70")
            label.append(self.action_label, style="bold white")
        elif kind == "muted":
            self.counts["muted"] += 1
            label = Text("double-tap · muted (audio playing)", style="yellow")
        elif kind == "rejected":
            self.counts["rejected"] += 1
            label = Text("double-tap rejected (too faint)", style="grey50")
        else:  # single onset
            self.counts["ignored"] += 1
            label = Text("single onset · ignored", style="grey50")
        self.events.appendleft(
            (now, label, f"{gap_ms:.0f} ms" if gap_ms else "—", f"{peak_db:.0f} dB"))

    def render(self, detector) -> Panel:
        db, thr = detector.meter()
        self.env_hist.append(db)

        grid = Table.grid(padding=(0, 2))
        if self.muted:
            header = Text("◌ MUTED — audio playing   ", style="bold yellow")
        else:
            header = Text("● LISTENING   ", style="bold green")
        header.append(f"{self.device_name}   ", style="grey70")
        header.append(f"{self.cfg.samplerate // 1000} kHz mono", style="grey50")
        grid.add_row(header)
        grid.add_row(Text(""))

        grid.add_row(Text("LEVEL", style="grey50"))
        grid.add_row(level_bar(db, thr))
        grid.add_row(Text("SCOPE", style="grey50"))
        grid.add_row(sparkline(self.env_hist))
        grid.add_row(Text(""))

        lit = (time.monotonic() - self.fired_at) < _FLASH_S
        if lit:
            indicator = Text(f"  ◉  TAP   →   {self.action_label}  ", style=f"bold black on {ACCENT}")
        elif self.muted:
            indicator = Text("  ◌  muted — taps ignored while audio plays", style="yellow")
        else:
            indicator = Text("  ○  ready — double-tap the left speaker", style="grey50")
        grid.add_row(indicator)
        grid.add_row(Text(""))

        c = self.counts
        stats = Text()
        stats.append(f"fired {c['fired']}", style=f"bold {ACCENT}")
        stats.append(f"    muted {c['muted']}", style="yellow" if c["muted"] else "grey50")
        stats.append(f"    ignored {c['ignored']}    rejected {c['rejected']}", style="grey50")
        grid.add_row(stats)
        grid.add_row(Text(""))

        log = Table(expand=True, box=None, pad_edge=False)
        log.add_column("time", style="grey50", width=13)
        log.add_column("event")
        log.add_column("gap", justify="right", width=8)
        log.add_column("peak", justify="right", width=8)
        for row in self.events:
            log.add_row(*row)
        grid.add_row(log)

        return Panel(grid, title="Speaker Button", border_style=ACCENT, padding=(1, 2))
