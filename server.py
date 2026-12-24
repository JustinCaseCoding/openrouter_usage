#!/usr/bin/env python3
"""
openrouter-usage-monitor

local live dashboard for the spend of one openrouter api key.
stdlib only - no pip, no npm, no tkinter.

    python3 server.py                # then open http://127.0.0.1:8765
    python3 server.py --open         # same, opens the browser
    python3 server.py --demo         # synthetic data, no api calls
    python3 server.py --interval 2   # seconds between upstream api calls

the key is read from $OPENROUTER_API_KEY, else from
~/.config/openrouter-usage-monitor/key (chmod 600). it is never logged
and never sent to the browser.
"""

import argparse
import json
import os
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

API_URL = "https://openrouter.ai/api/v1/key"
KEY_FILE = os.path.expanduser("~/.config/openrouter-usage-monitor/key")
HERE = os.path.dirname(os.path.abspath(__file__))
INDEX = os.path.join(HERE, "index.html")

STATE = {"key": "", "interval": 1.0, "demo": False,
         "data": None, "ts": 0.0, "error": None, "error_ts": 0.0,
         "t0": time.time(), "calls": 0}
LOCK = threading.Lock()


# ---------------------------------------------------------------- key

def load_key():
    key = os.environ.get("OPENROUTER_API_KEY", "").strip()
    if key:
        return key
    try:
        with open(KEY_FILE) as fh:
            return fh.read().strip()
    except OSError:
        return ""


# ---------------------------------------------------------------- api

def num(d, *names, default=0.0):
    for name in names:
        val = d.get(name)
        if isinstance(val, (int, float)):
            return float(val)
    return default


def parse(data):
    fmd = data.get("free_model_daily_requests") or {}
    limit = data.get("limit")
    has_limit = isinstance(limit, (int, float))
    out = {
        "label": str(data.get("label") or "api key"),
        "usage": num(data, "usage"),
        "daily": num(data, "usage_daily"),
        "weekly": num(data, "usage_weekly"),
        "monthly": num(data, "usage_monthly"),
        "byok_daily": num(data, "byok_usage_daily"),
        "limit": float(limit) if has_limit else None,
        "remaining": num(data, "limit_remaining") if has_limit else None,
        "reset": str(data.get("limit_reset") or ""),
        "free_tier": bool(data.get("is_free_tier")),
        "free_used": int(fmd.get("used") or 0),
        "free_limit": int(fmd.get("limit") or 0),
        "resets_at": None,
    }
    eb = data.get("effective_budget") or {}
    if isinstance(eb, dict):
        if out["remaining"] is None and isinstance(eb.get("remaining_usd"), (int, float)):
            out["remaining"] = float(eb["remaining_usd"])
            if out["limit"] is None and isinstance(eb.get("limit_usd"), (int, float)):
                out["limit"] = float(eb["limit_usd"])
        if eb.get("resets_at"):
            out["resets_at"] = str(eb["resets_at"])
        if eb.get("reset_interval") and not out["reset"]:
            out["reset"] = str(eb["reset_interval"])
    return out


def demo(t0):
    el = time.time() - t0
    # synthetic random walk, monotonic
    drift = el * 0.00035
    wobble = 0.0016 * (1 - abs((el % 90) / 45.0 - 1))
    base = 0.0287 + drift + wobble
    return {
        "label": "sk-or-v1-...9f3c (demo)",
        "usage": 41.9283 + base,
        "daily": base,
        "weekly": 3.4182 + base,
        "monthly": 12.8841 + base,
        "byok_daily": 0.0,
        "limit": 25.0,
        "remaining": 25.0 - base,
        "reset": "daily",
        "free_tier": False,
        "free_used": 137,
        "free_limit": 1000,
        "resets_at": "2026-11-30T00:00:00.000Z",
    }


def upstream(key):
    req = urllib.request.Request(
        API_URL,
        headers={"Authorization": "Bearer " + key,
                 "Accept": "application/json",
                 "X-Title": "openrouter-usage-monitor"},
    )
    with urllib.request.urlopen(req, timeout=8) as resp:
        payload = json.loads(resp.read().decode("utf-8"))
    return parse(payload.get("data", payload))


HERMES_DB = os.path.expanduser("~/.hermes/state.db")
PRICE_URL = "https://openrouter.ai/api/v1/models"
PRICE_TTL = 6 * 3600
PRICE_STATE = {"ts": 0.0, "map": {}, "error": None}
# (time, daily) samples of hermes' own total, kept for the burn rate
SERIES = []


def prices():
    """model id -> (prompt, completion, cache_read) per token, cached 6h."""
    now = time.time()
    if PRICE_STATE["map"] and now - PRICE_STATE["ts"] < PRICE_TTL:
        return PRICE_STATE["map"]
    try:
        req = urllib.request.Request(PRICE_URL, headers={"Accept": "application/json",
                                                        "X-Title": "openrouter-usage-monitor"})
        with urllib.request.urlopen(req, timeout=8) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
        table = {}
        for model in payload.get("data", []):
            pr = model.get("pricing") or {}
            try:
                table[model["id"]] = (float(pr["prompt"]), float(pr["completion"]),
                                      float(pr.get("input_cache_read") or pr["prompt"]))
            except (KeyError, TypeError, ValueError):
                continue
        PRICE_STATE.update(ts=now, map=table, error=None)
    except Exception as exc:                                  # noqa: BLE001
        PRICE_STATE.update(ts=now, error=type(exc).__name__)
    return PRICE_STATE["map"]


def burn_rate(daily, now):
    """usd per hour from the last 15 min of samples; 0 while nothing moves."""
    SERIES.append((now, daily))
    while len(SERIES) > 1 and now - SERIES[0][0] > 3 * 3600:
        SERIES.pop(0)
    if len(SERIES) > 1 and daily < SERIES[0][1] - 1e-6:
        SERIES.clear()                       # midnight, the day restarted
        SERIES.append((now, daily))
    first = SERIES[0]
    for t, v in SERIES:
        if now - t <= 900:
            first = (t, v)
            break
    span = now - first[0]
    if span < 30 or daily <= first[1]:
        return 0.0
    return round((daily - first[1]) / span * 3600, 4)


def hermes_today():
    """spend hermes recorded locally for today - updates with every api call,
    unlike the openrouter counter which lags 15-60s. read only."""
    try:
        import datetime
        import sqlite3
        day = datetime.datetime.now().replace(
            hour=0, minute=0, second=0, microsecond=0).timestamp()
        con = sqlite3.connect("file:" + HERMES_DB + "?mode=ro", uri=True, timeout=0.3)
        try:
            # per model and task: sessions.estimated_cost_usd only holds the main
            # row, compression and review calls live in their own rows
            rows = con.execute(
                "select model, sum(api_call_count), sum(input_tokens), sum(output_tokens),"
                " sum(cache_read_tokens), sum(estimated_cost_usd), sum(actual_cost_usd)"
                " from session_model_usage where last_seen >= ? group by model",
                (day,)).fetchall()
        finally:
            con.close()
        daily = round(sum(r[5] or 0.0 for r in rows), 6)
        calls = int(sum(r[1] or 0 for r in rows))
        fresh = int(sum(r[2] or 0 for r in rows))
        cached = int(sum(r[4] or 0 for r in rows))
        table = prices()
        saved = 0.0
        recalc = 0.0
        priced = 0
        for model, _calls, fresh_t, out_t, cache_tokens, _cost, _act in rows:
            price = table.get(model)
            if not price:
                continue
            priced += 1
            recalc += fresh_t * price[0] + out_t * price[1] + cache_tokens * price[2]
            if cache_tokens:
                saved += cache_tokens * max(0.0, price[0] - price[2])
        actuals = [r[6] for r in rows if r[6] is not None]
        now = time.time()
        return {"ok": True, "daily": daily, "calls": calls,
                "actual": float(sum(actuals)) if actuals else None,
                # same tokens priced at the current openrouter list: what the day
                # should have cost. the page corrects it against the real counter
                # whenever that one delivers.
                "recalc": round(recalc, 6), "recalc_models": priced,
                "models": len(rows),
                "cache_saved": round(saved, 6),
                "cache_tokens": cached, "fresh_tokens": fresh,
                "cache_hit": round(cached / (cached + fresh), 4) if cached + fresh else 0.0,
                "rate": burn_rate(daily, now),
                "prices": PRICE_STATE["error"] or "ok"}
    except Exception as exc:                                  # noqa: BLE001
        return {"ok": False, "daily": 0.0, "calls": 0, "actual": None,
                "error": type(exc).__name__ + ": " + str(exc)[:60]}



def snapshot():
    """one shared upstream call for all browser tabs, never faster than interval."""
    with LOCK:
        now = time.time()
        fresh = STATE["data"] is not None and now - STATE["ts"] < STATE["interval"]
        if not fresh and not (STATE["error"] and now - STATE["error_ts"] < 3):
            try:
                if STATE["demo"]:
                    data = demo(STATE["t0"])
                elif not STATE["key"]:
                    raise RuntimeError("no key")
                else:
                    data = upstream(STATE["key"])
                STATE["data"], STATE["ts"], STATE["error"] = data, time.time(), None
                STATE["calls"] += 1
            except urllib.error.HTTPError as exc:
                STATE["error"] = {401: "invalid key", 403: "access denied",
                                  429: "rate limit"}.get(exc.code, f"http {exc.code}")
                STATE["error_ts"] = time.time()
            except Exception as exc:                              # noqa: BLE001
                STATE["error"] = ("no key" if isinstance(exc, RuntimeError)
                                  else type(exc).__name__ + ": " + str(exc)[:80])
                STATE["error_ts"] = time.time()
        if STATE["data"] is None:
            return {"ok": False, "error": STATE["error"] or "no data"}
        return {"ok": STATE["error"] is None, "error": STATE["error"],
                "age": round(time.time() - STATE["ts"], 2),
                "interval": STATE["interval"], "calls": STATE["calls"],
                "demo": STATE["demo"], "data": STATE["data"]}


# ---------------------------------------------------------------- server

class Handler(BaseHTTPRequestHandler):
    server_version = "openrouter-usage-monitor"

    def log_message(self, fmt, *args):        # keep the terminal quiet
        pass

    def _send(self, code, body, ctype="application/json"):
        raw = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        try:
            self.wfile.write(raw)
        except BrokenPipeError:
            pass

    def do_GET(self):
        path = self.path.split("?")[0]
        if path in ("/", "/index.html"):
            try:
                with open(INDEX, "rb") as fh:
                    self._send(200, fh.read(), "text/html; charset=utf-8")
            except OSError:
                self._send(500, {"ok": False, "error": "index.html missing"})
        elif path == "/api/usage":
            body = snapshot()
            body["hermes"] = hermes_today()
            self._send(200, body)
        elif path == "/api/health":
            self._send(200, {"ok": True, "ts": time.time()})
        else:
            self._send(404, {"ok": False, "error": "not found"})


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--interval", type=float, default=1.0,
                    help="seconds between upstream api calls (default 1)")
    ap.add_argument("--demo", action="store_true", help="synthetic data")
    ap.add_argument("--open", action="store_true", help="open the browser")
    args = ap.parse_args()

    STATE["key"] = "" if args.demo else load_key()
    STATE["interval"] = max(0.5, args.interval)
    STATE["demo"] = args.demo

    srv = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    url = f"http://127.0.0.1:{args.port}"
    print(f"openrouter usage monitor -> {url}")
    if args.demo:
        print("demo mode: no api calls")
    elif not STATE["key"]:
        print(f"no key: put it in {KEY_FILE} (chmod 600) "
              f"or set $OPENROUTER_API_KEY")
    if args.open:
        import webbrowser
        threading.Timer(0.8, lambda: webbrowser.open(url)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\nbye")


if __name__ == "__main__":
    main()
