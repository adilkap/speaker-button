"""Live single-button monitor: detect a left-side double-tap, fire one action.

    python monitor.py
    python monitor.py --min-peak-db -20      # stricter: only loud, direct grille taps fire

No calibration or model needed — left-side taps are loud and reliable, so we just
detect the double-tap and act. The action is a single swappable stub (see fire()).
"""

from __future__ import annotations

import argparse
import json
import subprocess
import time
from datetime import datetime

from rich.console import Console
from rich.live import Live

from engine import Config, OnsetDetector, GestureRecognizer
from audio import MicStream, default_input_name
from dashboard import Dashboard
from musicgate import OutputActivity

console = Console()

# The one button. Rename the label and swap the command to change what it does.
ACTION_LABEL = "Launch Claude"


def fire() -> None:
    # `open -a` launches Claude, or focuses it if already running. Popen: don't block audio.
    subprocess.Popen(["open", "-a", "Claude"])


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--device", default=None)
    ap.add_argument("--min-peak-db", type=float, default=-32.0,
                    help="reject double-taps whose peak is below this (dBFS); "
                         "raise toward -20 if typing still fires, lower if real taps get rejected; "
                         "-999 disables")
    ap.add_argument("--no-music-mute", action="store_true",
                    help="fire even while the Mac is playing audio")
    ap.add_argument("--headless", action="store_true",
                    help="no dashboard; one line per event on stdout (for the launchd service)")
    ap.add_argument("--onset-ratio", type=float, default=None, help="lower = more sensitive")
    ap.add_argument("--onset-floor-db", type=float, default=None, help="absolute detection floor, dBFS")
    ap.add_argument("--log", default="events.jsonl")
    args = ap.parse_args()

    cfg = Config()
    if args.onset_ratio is not None:
        cfg.onset_ratio = args.onset_ratio
    if args.onset_floor_db is not None:
        cfg.onset_abs_floor = 10 ** (args.onset_floor_db / 10.0)

    device = int(args.device) if (args.device and args.device.isdigit()) else args.device
    detector = OnsetDetector(cfg)
    recognizer = GestureRecognizer(cfg)
    dash = Dashboard(cfg, default_input_name(), ACTION_LABEL)
    logf = open(args.log, "a")

    activity = None
    if not args.no_music_mute:
        try:
            activity = OutputActivity()
        except OSError as e:
            console.print(f"[yellow]music-mute unavailable ({e}); firing regardless of playback[/yellow]")

    def handle(gesture):
        if gesture.kind == "single":
            dash.push_event("single", gesture.peak_db, None)
            return
        if dash.muted:
            kind = "muted"
        elif gesture.peak_db < args.min_peak_db:
            kind = "rejected"
        else:
            kind = "fired"
        if kind == "fired":
            fire()
        dash.push_event(kind, gesture.peak_db, gesture.gap_ms)
        if args.headless:
            print(f"{datetime.now().isoformat(timespec='milliseconds')} {kind} "
                  f"peak={gesture.peak_db:.0f}dB", flush=True)
        logf.write(json.dumps(dict(
            ts=datetime.now().isoformat(timespec="milliseconds"),
            kind=kind,
            action=ACTION_LABEL if kind == "fired" else None,
            gap_ms=round(gesture.gap_ms, 1) if gesture.gap_ms else None,
            peak_db=round(gesture.peak_db, 1))) + "\n")
        logf.flush()

    state = {"last_render": 0.0, "last_poll": 0.0}

    def run_loop(mic, live):
        for block in mic.blocks():
            taps = detector.process_block(block)
            for g in recognizer.update(taps):
                handle(g)
            for g in recognizer.tick(now=detector.n / cfg.samplerate):
                handle(g)
            now = time.monotonic()
            if activity is not None and now - state["last_poll"] > 0.5:
                dash.muted = activity.output_active()
                state["last_poll"] = now
            if live is not None and now - state["last_render"] > 0.05:
                live.update(dash.render(detector))
                state["last_render"] = now

    try:
        with MicStream(cfg, device=device) as mic:
            if args.headless:
                print(f"speaker-button listening (headless) → {ACTION_LABEL}", flush=True)
                run_loop(mic, None)
            else:
                console.print("[grey50]Listening. Double-tap the left speaker. Ctrl+C to stop.[/grey50]")
                with Live(dash.render(detector), console=console,
                          refresh_per_second=20, screen=False) as live:
                    run_loop(mic, live)
    except KeyboardInterrupt:
        pass
    except Exception as e:
        console.print(f"[red]audio input failed: {e}[/red]")
        console.print("[yellow]If running in the background, grant mic access under "
                      "System Settings → Privacy & Security → Microphone (enable python3).[/yellow]")
        return 1
    finally:
        logf.close()

    c = dash.counts
    console.print(f"\n[bold]session[/bold]  fired {c['fired']}   muted {c['muted']}   "
                  f"ignored {c['ignored']}   rejected {c['rejected']}   →  logged to {args.log}")
    console.print("[grey50]Run  python analyze.py  for a breakdown.[/grey50]")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
