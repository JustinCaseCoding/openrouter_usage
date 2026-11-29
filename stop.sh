#!/usr/bin/env sh
# stop the background dashboard
if fuser -k 8765/tcp 2>/dev/null; then
    echo "stopped"
else
    echo "not running"
fi
