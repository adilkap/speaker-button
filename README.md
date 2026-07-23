# Speaker Button

Turn your MacBook's speaker grille into a physical button. **Double-tap the left speaker**
and it fires an action — by default, launching the Claude app. It lives in the menu bar
and starts automatically at login.

No extra hardware: the built-in microphone hears the sharp transient of a tap on the
chassis, and a small DSP pipeline decides whether you meant it.

## How it works

```
mic (mono 48 kHz) → high-pass + onset detection → double-tap gate → action
```

A tap on the aluminium chassis is a broadband impulse. The detector high-passes the mic
signal, tracks an adaptive noise floor, and flags an onset when a transient clears the
threshold. Two onsets inside a short window (~120–450 ms) count as a double-tap and fire
the action; a single tap is ignored so you don't trigger it by accident.

**Why only the left side?** The MacBook Pro mic array sits on the *left* of the chassis, so
left-grille taps arrive loud and reliable while right-grille taps are too quiet to detect
consistently. Rather than fight that, this uses the left side only — one gesture, one
button — which needs no calibration and no per-side classifier.

## Requirements

- macOS (developed on macOS 26, Apple Silicon)
- Python 3.10+ (`python3` with `venv`)
- Built-in microphone

## Setup

```bash
git clone https://github.com/adilkap/speaker-button.git
cd speaker-button
./service.sh install
```

`install` builds a self-contained runtime under `~/Library/Application Support/SpeakerButton`
(a fresh venv + the app code — kept outside `~/Desktop` because that folder is
permission-protected), then registers a login agent so the app starts at every login and
runs in the menu bar. Grant **microphone access** when macOS asks.

That's a one-time step. From then on it just runs.

## Using it

Click the **👆** menu-bar icon:

- **Enabled** — turn the button on/off without quitting
- **Input** meter + **Last tap** level — live feedback for tuning
- **Fire above … dB** — a slider to set how loud a tap must be to count (higher = stricter)
- **Action ▸** — Launch Claude, Mission Control, Screenshot, or a **Custom command…**
- **Mute while audio plays** — ignore taps while the Mac is playing sound

Settings persist in `config.json`.

## Managing the service

```bash
./service.sh status      # is it running?
./service.sh log         # tail the log
./service.sh uninstall   # stop and remove (agent + runtime stay unless you delete them)
```

## Changing the action

Pick a preset or **Custom command…** from the menu, or edit `ACTION_LABEL` / `fire()` in
`menubar.py`. The action is just a shell command (e.g. `open -a Claude`,
`shortcuts run "My Shortcut"`, an `osascript` one-liner).

## Tuning

Detector knobs live in `Config` in `engine.py`: `onset_ratio` and `onset_abs_floor`
(sensitivity), `highpass_hz`, `refractory_ms`, and the `doubletap_min_ms` / `doubletap_max_ms`
window. If real taps don't fire, lower the fire threshold in the menu; if typing triggers
it, raise it.

## Development

The detection engine has no audio or UI dependencies, so it's testable offline, and there's
a terminal dashboard for live tuning:

```bash
python smoke_test.py     # offline pipeline check on synthesized taps (no mic)
python monitor.py        # live terminal dashboard: waveform, level, event log
python analyze.py        # summary report over a session log
```

Don't run `monitor.py` while the menu-bar app is active — both would hear the same tap.

## Layout

| File | Role |
|------|------|
| `menubar.py` | The menu-bar app (rumps) — detection loop, UI, actions |
| `engine.py` | Core DSP: onset detection, tap fingerprint, double-tap gating |
| `audio.py` | Microphone capture (`sounddevice`) |
| `musicgate.py` | CoreAudio "is the Mac playing audio?" check |
| `service.sh` | Install / uninstall / status / log |
| `monitor.py`, `dashboard.py`, `analyze.py`, `smoke_test.py` | Terminal debugging tools |

## Notes & limitations

- **Left side only**, by design (mic placement).
- **Music:** taps are muted while audio plays, since percussive sound can resemble a tap.
- **Sleep/wake:** the app self-restarts if the mic stream stalls after wake.
- Not code-signed — it's a personal utility, run at your own discretion.

Built with [Claude Code](https://claude.com/claude-code).
