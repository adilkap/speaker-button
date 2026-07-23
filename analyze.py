"""Offline report over a monitor session log.

    python analyze.py                # reads events.jsonl

Shows how many double-taps fired, how many were rejected as too faint, the peak-level
spread, and the double-tap timing — the numbers you'd tune against, after the fact.
"""

from __future__ import annotations

import argparse
import json

from rich.console import Console
from rich.table import Table
from rich.text import Text

console = Console()


def load(path: str) -> list[dict]:
    rows = []
    with open(path) as f:
        for line in f:
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    return rows


def histogram(values, bins=10, width=28) -> Text:
    lo, hi = min(values), max(values)
    if hi - lo < 1e-6:
        hi = lo + 1.0
    counts = [0] * bins
    for v in values:
        b = min(bins - 1, max(0, int((v - lo) / (hi - lo) * bins)))
        counts[b] += 1
    peak = max(counts) or 1
    t = Text()
    for i, c in enumerate(counts):
        edge = lo + (i + 0.5) / bins * (hi - lo)
        t.append(f"{edge:6.1f} dB  ", style="grey50")
        t.append("█" * int(c / peak * width), style="cyan")
        t.append(f" {c}\n", style="grey70")
    return t


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--log", default="events.jsonl")
    args = ap.parse_args()

    try:
        rows = load(args.log)
    except FileNotFoundError:
        console.print(f"[red]No log at {args.log}. Run monitor.py first.[/red]")
        return 1
    if not rows:
        console.print("[yellow]Log is empty.[/yellow]")
        return 0

    fired = [r for r in rows if r["kind"] == "fired"]
    rejected = [r for r in rows if r["kind"] == "rejected"]
    muted = [r for r in rows if r["kind"] == "muted"]

    summary = Table(title="session summary", border_style="grey50")
    summary.add_column("metric", style="grey70")
    summary.add_column("value", justify="right")
    summary.add_row("double-taps fired", Text(str(len(fired)), style="bold cyan"))
    total = len(fired) + len(rejected) + len(muted)
    summary.add_row("muted (audio playing)", str(len(muted)))
    summary.add_row("rejected (too faint)", f"{len(rejected)}  ({len(rejected)/max(total,1):.0%})")
    if fired:
        peaks = [r["peak_db"] for r in fired]
        summary.add_row("peak level", f"{min(peaks):.0f} … {max(peaks):.0f} dB")
        gaps = [r["gap_ms"] for r in fired if r.get("gap_ms")]
        if gaps:
            summary.add_row("median double-tap gap", f"{sorted(gaps)[len(gaps)//2]:.0f} ms")
    console.print(summary)

    if fired:
        console.print("\n[grey70]peak-level distribution (fired taps)[/grey70]")
        console.print(histogram([r["peak_db"] for r in fired]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
