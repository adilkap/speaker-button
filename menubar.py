"""Speaker Button — macOS menu-bar app.

A status-bar icon that lets you enable/disable the button, watch the live input level
(and each tap register), adjust the fire threshold in dB, and change the action — all
without a terminal. The detection engine is exactly the one from the CLI prototype; this
just wraps it in a rumps (PyObjC) menu-bar UI.

Run manually:   python menubar.py
As a service:   ./service.sh install   (runs this in the background at login)
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import threading
import time
from datetime import datetime

import rumps

from engine import Config, OnsetDetector, GestureRecognizer
from audio import MicStream
from musicgate import OutputActivity

HERE = os.path.dirname(os.path.abspath(__file__))
CONFIG_PATH = os.path.join(HERE, "config.json")
LOG_PATH = os.path.join(HERE, "events.jsonl")

PRESETS = {
    "Launch Claude": "open -a Claude",
    "Mission Control": 'open -a "Mission Control"',
    "Screenshot to clipboard": "screencapture -ic",
}

DEFAULTS = {
    "enabled": True,
    "min_peak_db": -32.0,
    "music_mute": True,
    "action_label": "Launch Claude",
    "action_cmd": "open -a Claude",
}

THR_MIN, THR_MAX = -50.0, -10.0    # threshold slider range (dBFS)

# Image (SF Symbol) icons render as a zero-width/invisible status item in this rumps
# setup, so we use text glyphs in the title instead — those show reliably.
USE_IMAGE_ICONS = False

# Menu-bar glyph per state. Any SF Symbol name works — swap these to taste
# (browse names in Apple's free "SF Symbols" app).
ICONS = {
    "idle": "hand.tap.fill",
    "fired": "bolt.fill",
    "muted": "speaker.slash.fill",
    "disabled": "hand.tap",
    "error": "exclamationmark.triangle.fill",
}


def _render_icons() -> dict | None:
    """Render each SF Symbol to a template PNG rumps can load. None if unavailable."""
    try:
        from AppKit import NSImage, NSBitmapImageRep, NSImageSymbolConfiguration
        try:
            from AppKit import NSBitmapImageFileTypePNG
        except ImportError:
            NSBitmapImageFileTypePNG = 4
    except Exception:
        return None
    cache = os.path.join(tempfile.gettempdir(), "speakerbutton-icons")
    os.makedirs(cache, exist_ok=True)
    paths = {}
    for name in set(ICONS.values()):
        img = NSImage.imageWithSystemSymbolName_accessibilityDescription_(name, None)
        if img is None:
            return None
        conf = NSImageSymbolConfiguration.configurationWithPointSize_weight_(15.0, 0.0)
        img = img.imageWithSymbolConfiguration_(conf)
        img.setTemplate_(True)
        rep = NSBitmapImageRep.imageRepWithData_(img.TIFFRepresentation())
        png = rep.representationUsingType_properties_(NSBitmapImageFileTypePNG, None)
        path = os.path.join(cache, name.replace(".", "_") + ".png")
        if not png.writeToFile_atomically_(path, True):
            return None
        paths[name] = path
    return paths


def load_config() -> dict:
    cfg = dict(DEFAULTS)
    try:
        with open(CONFIG_PATH) as f:
            cfg.update(json.load(f))
    except (FileNotFoundError, json.JSONDecodeError):
        pass
    return cfg


def save_config(cfg: dict) -> None:
    try:
        with open(CONFIG_PATH, "w") as f:
            json.dump(cfg, f, indent=2)
    except OSError:
        pass


class State:
    """Shared between the audio thread (writer) and the UI thread (reader)."""

    def __init__(self, cfg: dict):
        self.lock = threading.Lock()
        # settings (UI writes, worker reads)
        self.enabled = bool(cfg["enabled"])
        self.min_peak_db = float(cfg["min_peak_db"])
        self.music_mute = bool(cfg["music_mute"])
        self.action_cmd = str(cfg["action_cmd"])
        # live status (worker writes, UI reads)
        self.level_db = -80.0
        self.last_tap_db = None
        self.muted = False
        self.fired_at = -100.0
        self.error = None
        self.counts = {"fired": 0, "muted": 0, "rejected": 0, "disabled": 0, "ignored": 0}


def _bar(db: float, width: int, lo: float = -60.0, hi: float = 0.0) -> str:
    frac = max(0.0, min(1.0, (db - lo) / (hi - lo)))
    fill = int(round(frac * width))
    return "█" * fill + "·" * (width - fill)


def _title_meter(db: float, lo: float = -48.0, hi: float = -6.0, n: int = 4) -> str:
    frac = max(0.0, min(1.0, (db - lo) / (hi - lo)))
    return "█" * int(round(frac * n))


def _log(kind, g) -> None:
    try:
        with open(LOG_PATH, "a") as f:
            f.write(json.dumps(dict(
                ts=datetime.now().isoformat(timespec="milliseconds"),
                kind=kind,
                gap_ms=round(g.gap_ms, 1) if g.gap_ms else None,
                peak_db=round(g.peak_db, 1))) + "\n")
    except OSError:
        pass


def _restart_process() -> None:
    """Relaunch this app fresh — recovers both the audio stream and the menu-bar icon
    after a sleep/wake or audio-device change tears them down."""
    try:
        os.execv(sys.executable, [sys.executable] + sys.argv)
    except Exception:
        os._exit(0)   # launchd's KeepAlive relaunches us


STALL_SECONDS = 3.0        # no mic callbacks for this long after working = stream died
STARTUP_GRACE = 12.0       # allow this long for the mic to come up before flagging an error


def _worker(state: State, stop: threading.Event) -> None:
    cfg = Config()
    try:
        activity = OutputActivity()
    except OSError:
        activity = None

    # (Re)connect loop: if a working stream dies (sleep/wake), restart the whole process;
    # if it never comes up (permission/no device), back off and retry without thrashing.
    while not stop.is_set():
        detector = OnsetDetector(cfg)
        recognizer = GestureRecognizer(cfg)
        saw_audio = False
        warned_silent = False
        opened_at = time.monotonic()
        last_audio = opened_at
        last_poll = 0.0
        do_restart = False
        try:
            with MicStream(cfg) as mic:
                with state.lock:
                    state.error = None
                for block in mic.blocks():
                    if stop.is_set():
                        return
                    now = time.monotonic()
                    if block.size == 0:
                        if saw_audio and now - last_audio > STALL_SECONDS:
                            print("[audio] stream stalled -> restart", flush=True)
                            do_restart = True
                            break
                        if not saw_audio and now - opened_at > STARTUP_GRACE:
                            with state.lock:
                                state.error = "no audio from mic (check permission)"
                            if not warned_silent:
                                print("[audio] NO AUDIO after %ds — mic permission?" % STARTUP_GRACE,
                                      flush=True)
                                warned_silent = True
                        continue
                    last_audio = now
                    if not saw_audio:
                        saw_audio = True
                        with state.lock:
                            state.error = None

                    taps = detector.process_block(block)
                    gestures = recognizer.update(taps)
                    gestures += recognizer.tick(now=detector.n / cfg.samplerate)

                    db, _ = detector.meter()
                    with state.lock:
                        state.level_db = db
                        music_mute = state.music_mute
                    if activity is not None and now - last_poll > 0.5:
                        m = activity.output_active() if music_mute else False
                        with state.lock:
                            state.muted = m
                        last_poll = now

                    for g in gestures:
                        if g.kind == "single":
                            with state.lock:
                                state.counts["ignored"] += 1
                            continue
                        with state.lock:
                            enabled, muted, min_peak, cmd = (
                                state.enabled, state.muted, state.min_peak_db, state.action_cmd)
                        if not enabled:
                            kind = "disabled"
                        elif muted:
                            kind = "muted"
                        elif g.peak_db < min_peak:
                            kind = "rejected"
                        else:
                            kind = "fired"
                        if kind == "fired":
                            try:
                                subprocess.Popen(cmd, shell=True)
                            except Exception:
                                pass
                        with state.lock:
                            state.counts[kind] += 1
                            state.last_tap_db = g.peak_db
                            if kind == "fired":
                                state.fired_at = time.monotonic()
                        _log(kind, g)
        except Exception as e:
            print("[audio] error: %s" % e, flush=True)
            with state.lock:
                state.error = str(e)
            do_restart = saw_audio   # a stream that worked then threw = restart; else back off

        if stop.is_set():
            return
        if do_restart:
            _restart_process()       # never returns
        else:
            time.sleep(3.0)          # couldn't start a stream; retry the connect loop


class SpeakerButtonApp(rumps.App):
    def __init__(self, state: State, stop: threading.Event, cfg: dict):
        super().__init__("SpeakerButton", title="🎙", quit_button=None)
        self.state = state
        self.stop = stop
        self.cfg = cfg

        self.i_enabled = rumps.MenuItem("Enabled", callback=self.toggle_enabled)
        self.i_enabled.state = state.enabled
        self.i_input = rumps.MenuItem("Input")
        self.i_lasttap = rumps.MenuItem("Last tap: —")
        self.i_thr = rumps.MenuItem(self._thr_label())
        self.slider = rumps.SliderMenuItem(
            value=state.min_peak_db, min_value=THR_MIN, max_value=THR_MAX, callback=self.on_threshold)

        self.i_action = rumps.MenuItem("Action: %s" % cfg["action_label"])
        self.action_items = {}
        for label in PRESETS:
            mi = rumps.MenuItem(label, callback=self.on_preset)
            self.i_action.add(mi)
            self.action_items[label] = mi
        self.i_action.add(rumps.MenuItem("Custom command…", callback=self.on_custom))

        self.i_mute = rumps.MenuItem("Mute while audio plays", callback=self.toggle_mute)
        self.i_mute.state = state.music_mute

        self.menu = [
            self.i_enabled,
            None,
            self.i_input,
            self.i_lasttap,
            self.i_thr,
            self.slider,
            None,
            self.i_action,
            self.i_mute,
            None,
            rumps.MenuItem("Open event log", callback=self.open_log),
            rumps.MenuItem("Quit", callback=self.quit_app),
        ]
        self._refresh_action_checks()

        self._icon_paths = _render_icons() if USE_IMAGE_ICONS else None
        self._cur_state = None
        if self._icon_paths:
            self.template = True

        print("[startup] icons=%s" % bool(self._icon_paths), flush=True)

        self.timer = rumps.Timer(self.tick, 0.1)
        self.timer.start()

    # -- live refresh ----------------------------------------------------------

    def tick(self, _):
        with self.state.lock:
            level = self.state.level_db
            muted = self.state.muted
            enabled = self.state.enabled
            last = self.state.last_tap_db
            err = self.state.error
            lit = (time.monotonic() - self.state.fired_at) < 0.8

        if err:
            st = "error"
        elif not enabled:
            st = "disabled"
        elif lit:
            st = "fired"
        elif muted:
            st = "muted"
        else:
            st = "idle"

        if self._icon_paths:
            if st != self._cur_state:
                try:
                    self.icon = self._icon_paths[ICONS[st]]
                    self.title = None
                    self._cur_state = st
                except Exception:
                    self._icon_paths = None
        else:
            glyph = {"error": "⚠", "disabled": "⏸", "fired": "⚡", "muted": "🔇"}
            # idle: a tap glyph plus a live level meter (blank when quiet, bars on sound)
            self.title = glyph.get(st, "👆" + _title_meter(level))

        if err:
            self.i_input.title = "Input: mic error (check Microphone permission)"
        else:
            self.i_input.title = "Input  %s  %+d dB" % (_bar(level, 16), int(round(max(level, -60))))
        self.i_lasttap.title = ("Last tap: %d dB" % last) if last is not None else "Last tap: —"

    # -- callbacks -------------------------------------------------------------

    def toggle_enabled(self, sender):
        sender.state = not sender.state
        with self.state.lock:
            self.state.enabled = bool(sender.state)
        self.cfg["enabled"] = bool(sender.state)
        save_config(self.cfg)

    def on_threshold(self, sender):
        val = round(sender.value)
        with self.state.lock:
            self.state.min_peak_db = float(val)
        self.i_thr.title = self._thr_label()
        self.cfg["min_peak_db"] = float(val)
        save_config(self.cfg)

    def toggle_mute(self, sender):
        sender.state = not sender.state
        with self.state.lock:
            self.state.music_mute = bool(sender.state)
        self.cfg["music_mute"] = bool(sender.state)
        save_config(self.cfg)

    def on_preset(self, sender):
        self._set_action(sender.title, PRESETS[sender.title])

    def on_custom(self, _):
        win = rumps.Window(
            title="Custom action",
            message="Shell command to run on a double-tap:",
            default_text=self.cfg.get("action_cmd", ""),
            ok="Save", cancel="Cancel", dimensions=(320, 24))
        resp = win.run()
        if resp.clicked and resp.text.strip():
            self._set_action("Custom", resp.text.strip())

    def open_log(self, _):
        subprocess.Popen(["open", "-a", "Console", LOG_PATH] if os.path.exists(LOG_PATH)
                         else ["open", HERE])

    def quit_app(self, _):
        self.stop.set()
        rumps.quit_application()

    # -- helpers ---------------------------------------------------------------

    def _thr_label(self) -> str:
        with self.state.lock:
            v = self.state.min_peak_db
        return "Fire above %d dB  (higher = stricter)" % round(v)

    def _set_action(self, label: str, cmd: str) -> None:
        with self.state.lock:
            self.state.action_cmd = cmd
        self.cfg["action_label"] = label
        self.cfg["action_cmd"] = cmd
        self.i_action.title = "Action: %s" % label
        save_config(self.cfg)
        self._refresh_action_checks()

    def _refresh_action_checks(self) -> None:
        current = self.cfg.get("action_label")
        for label, item in self.action_items.items():
            item.state = (label == current)


def main() -> None:
    cfg = load_config()
    state = State(cfg)
    stop = threading.Event()
    threading.Thread(target=_worker, args=(state, stop), daemon=True).start()
    SpeakerButtonApp(state, stop, cfg).run()


if __name__ == "__main__":
    main()
