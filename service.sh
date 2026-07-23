#!/bin/zsh
# Manage the Speaker Button background app (macOS login agent).
#
#   ./service.sh install      # start now + on every login
#   ./service.sh uninstall    # stop and remove
#   ./service.sh status       # is it running?
#   ./service.sh log          # tail the app log
#
# launchd runs the runtime Python DIRECTLY (not via an .app bundle): a bundle launch
# hides the menu-bar status item on this setup, while a direct launch shows it — same as
# running it from a terminal. The runtime lives outside ~/Desktop because that folder is
# permission-protected, and its venv is built fresh (a copied venv breaks PyObjC).

set -e
DIR="$(cd "$(dirname "$0")" && pwd)"
LABEL="com.speakerbutton"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
RUNTIME="$HOME/Library/Application Support/SpeakerButton"
LOG="$HOME/Library/Logs/speakerbutton.log"
UID_N="$(id -u)"

case "${1:-}" in
  install)
    mkdir -p "$HOME/Library/LaunchAgents" "$HOME/Library/Logs" "$RUNTIME"
    cp "$DIR"/menubar.py "$DIR"/engine.py "$DIR"/audio.py "$DIR"/musicgate.py "$RUNTIME"/
    if [ ! -f "$RUNTIME/.venv/.sb_ok" ]; then
      echo "creating python environment in runtime (one-time; downloads packages)…"
      rm -rf "$RUNTIME/.venv"
      python3 -m venv "$RUNTIME/.venv"
      "$RUNTIME/.venv/bin/pip" install -q --upgrade pip
      "$RUNTIME/.venv/bin/pip" install -q -r "$DIR/requirements.txt"
      touch "$RUNTIME/.venv/.sb_ok"
    fi

    cat > "$PLIST" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>$LABEL</string>
  <key>ProgramArguments</key>
  <array>
    <string>$RUNTIME/.venv/bin/python</string>
    <string>$RUNTIME/menubar.py</string>
  </array>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>LimitLoadToSessionType</key><string>Aqua</string>
  <key>StandardOutPath</key><string>$LOG</string>
  <key>StandardErrorPath</key><string>$LOG</string>
</dict>
</plist>
EOF

    pkill -f "menubar.py" 2>/dev/null || true
    launchctl bootout "gui/$UID_N/$LABEL" 2>/dev/null || true
    for _ in 1 2 3 4 5 6 7 8; do
      launchctl print "gui/$UID_N/$LABEL" >/dev/null 2>&1 || break
      sleep 0.5
    done
    launchctl bootstrap "gui/$UID_N" "$PLIST" 2>/dev/null || { sleep 1; launchctl bootstrap "gui/$UID_N" "$PLIST"; }
    echo "installed and started."
    echo "  status:  ./service.sh status"
    echo "  log:     ./service.sh log"
    ;;

  uninstall)
    launchctl bootout "gui/$UID_N/$LABEL" 2>/dev/null || true
    rm -f "$PLIST"
    pkill -f "menubar.py" 2>/dev/null || true
    echo "stopped and removed."
    ;;

  status)
    if pgrep -f "menubar.py" >/dev/null 2>&1; then
      echo "running (pid $(pgrep -f menubar.py | head -1))"
    else
      echo "not running"
    fi
    ;;

  log)
    tail -n 40 -f "$LOG"
    ;;

  *)
    echo "usage: ./service.sh install|uninstall|status|log"
    exit 1
    ;;
esac
