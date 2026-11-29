#!/usr/bin/env sh
# start the dashboard in the background and open it as its own window
cd "$(dirname "$0")" || exit 1

PORT=8765
URL="http://127.0.0.1:$PORT/"
CACHE="${XDG_CACHE_HOME:-$HOME/.cache}/openrouter-usage"
LOG="$CACHE/server.log"
APPLOG="$CACHE/app.log"
mkdir -p "$CACHE"

note() {
    command -v notify-send >/dev/null && notify-send -a "OpenRouter Usage" "$1" >/dev/null 2>&1
}

# chromium-family browsers can show the page without tabs and toolbars
browser_cmd() {
    id=$(xdg-settings get default-web-browser 2>/dev/null)
    app=${id%.desktop}
    case "$app" in
        *Chrome*|*chrome*|*Chromium*|*chromium*|*Edge*|*edge*|*Brave*|*brave*|*Vivaldi*)
            if command -v flatpak >/dev/null && flatpak info "$app" >/dev/null 2>&1; then
                echo "flatpak run $app --app=$URL"
                return
            fi
            ;;
    esac
    echo ""
}

open_window() {
    cmd=$(browser_cmd)
    if [ -n "$ORUM_PRINT" ]; then
        echo "${cmd:-xdg-open $URL}"
        return
    fi
    # the launcher exits right away, so the child needs its own session
    if [ -n "$cmd" ]; then
        nohup setsid $cmd >>"$APPLOG" 2>&1 &
        sleep 3
        if pgrep -f -- "--app=$URL" >/dev/null 2>&1; then
            note "dashboard window should be up"
            return
        fi
        echo "$(date '+%H:%M:%S') app window died, falling back to a tab" >>"$APPLOG"
    fi
    nohup setsid xdg-open "$URL" >>"$APPLOG" 2>&1 &
    note "opened in your browser"
}

if curl -sf -o /dev/null --max-time 1 "$URL"; then
    note "dashboard is running"
else
    nohup setsid python3 server.py --port "$PORT" "$@" >"$LOG" 2>&1 &
    i=0
    while [ "$i" -lt 40 ]; do
        curl -sf -o /dev/null --max-time 1 "$URL" && break
        i=$((i + 1))
        sleep 0.25
    done
    if [ "$i" -ge 40 ]; then
        note "server did not come up, see $LOG"
        exit 1
    fi
fi

open_window
