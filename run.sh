#!/usr/bin/env sh
# start the dashboard in the background and open it in the browser
cd "$(dirname "$0")" || exit 1

PORT=8765
URL="http://127.0.0.1:$PORT/"
LOG="${XDG_CACHE_HOME:-$HOME/.cache}/openrouter-usage/server.log"
mkdir -p "$(dirname "$LOG")"

if ! curl -sf -o /dev/null --max-time 1 "$URL"; then
    nohup python3 server.py --port "$PORT" "$@" >"$LOG" 2>&1 &
    i=0
    while [ "$i" -lt 40 ]; do
        curl -sf -o /dev/null --max-time 1 "$URL" && break
        i=$((i + 1))
        sleep 0.25
    done
    if [ "$i" -ge 40 ]; then
        echo "server did not come up, see $LOG" >&2
        exit 1
    fi
fi

xdg-open "$URL" >/dev/null 2>&1 &
