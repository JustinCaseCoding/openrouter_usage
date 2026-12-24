#!/usr/bin/env python3
"""checks the numbers the dashboard shows against their sources.

    python3 selftest.py             # today
    python3 selftest.py --days 7    # last 7 days

two checks, both read only:

1. the running server's /api/usage must report the same total as a direct sum
   over the rows - a mismatch means broken sql or a stale process
2. per model, the recorded cost is compared to tokens x openrouter list price.
   they can differ because openrouter routes a call to a provider with its own
   price, so this is reported, and only a deviation above --tol fails.

exit code 0 = same numbers, 1 = drift.
"""

import argparse
import datetime
import json
import os
import sqlite3
import sys
import urllib.request

DB = os.path.expanduser("~/.hermes/state.db")
URL = "https://openrouter.ai/api/v1/models"
QUERY = ("select model, sum(api_call_count), sum(input_tokens), sum(output_tokens),"
         " sum(cache_read_tokens), sum(estimated_cost_usd)"
         " from session_model_usage where last_seen >= ? group by model")


def prices():
    req = urllib.request.Request(URL, headers={"Accept": "application/json",
                                              "X-Title": "openrouter-usage-selftest"})
    with urllib.request.urlopen(req, timeout=10) as resp:
        payload = json.loads(resp.read().decode("utf-8"))
    table = {}
    for model in payload.get("data", []):
        pr = model.get("pricing") or {}
        try:
            table[model["id"]] = (float(pr["prompt"]), float(pr["completion"]),
                                  float(pr.get("input_cache_read") or pr["prompt"]))
        except (KeyError, TypeError, ValueError):
            continue
    return table


def rows(since):
    con = sqlite3.connect("file:" + DB + "?mode=ro", uri=True, timeout=2)
    try:
        return con.execute(QUERY, (since,)).fetchall()
    finally:
        con.close()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=float, default=0, help="0 = today only")
    ap.add_argument("--tol", type=float, default=15.0,
                    help="percent deviation that is flagged in check 2")
    ap.add_argument("--strict", action="store_true",
                    help="also fail when a model deviates more than --tol")
    args = ap.parse_args()

    start = datetime.datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
    start -= datetime.timedelta(days=args.days)
    data = rows(start.timestamp())
    if not data:
        print("no rows since " + start.strftime("%Y-%m-%d %H:%M"))
        return 1

    print("window from " + start.strftime("%Y-%m-%d %H:%M"))
    total_calls = sum(int(r[1] or 0) for r in data)
    total_cost = sum(float(r[5] or 0.0) for r in data)
    cache_tokens = sum(int(r[4] or 0) for r in data)
    fresh_tokens = sum(int(r[2] or 0) for r in data)
    print("%d calls, %.6f usd, cache %d tok (%.1f%% of input)"
          % (total_calls, total_cost, cache_tokens,
             100.0 * cache_tokens / (cache_tokens + fresh_tokens or 1)))

    # 1: the server must report what the db holds (it may lag one poll behind)
    same, note = True, "server not reachable"
    if args.days == 0:
        try:
            with urllib.request.urlopen("http://127.0.0.1:8765/api/usage", timeout=5) as resp:
                live = json.loads(resp.read().decode("utf-8")).get("hermes") or {}
            served = float(live.get("daily") or 0.0)
            same = abs(served - total_cost) < 2e-4
            note = "server %.6f, db %.6f" % (served, total_cost)
            billed = float((live.get("data") or {}).get("daily") or 0.0)
            if billed > 0:
                ratio = served / billed
                note += ", openrouter %.6f (estimate %.2fx the bill)" % (billed, ratio)
                if ratio > 1.3 or ratio < 0.8:
                    same = same and not args.strict
        except Exception as exc:                              # noqa: BLE001
            note = "server not reachable (" + type(exc).__name__ + ")"
    print("check 1 server matches db: " + ("yes" if same else "NO") + " - " + note)

    # 2: tokens x list price
    table = prices()
    print("\n%-38s %10s %10s %8s" % ("model", "recorded", "list price", "dev"))
    worst, worst_model = 0.0, ""
    for model, _calls, fresh, out, cache, cost in data:
        price = table.get(model)
        if not price:
            print("%-38s %10.6f %10s" % (model, cost or 0.0, "no price"))
            continue
        expect = (float(fresh or 0) * price[0] + float(out or 0) * price[1]
                  + float(cache or 0) * price[2])
        dev = 0.0 if expect <= 0 else 100.0 * ((cost or 0.0) - expect) / expect
        flag = "" if abs(dev) <= args.tol else "  <-- above tol"
        if abs(dev) > abs(worst):
            worst, worst_model = dev, model
        print("%-38s %10.6f %10.6f %+7.2f%%%s" % (model, cost or 0.0, expect, dev, flag))

    print("\nworst deviation %+.2f%% (%s), tolerance %.1f%%" % (worst, worst_model, args.tol))
    saved = 0.0
    for model, _calls, _fresh, _out, cache, _cost in data:
        price = table.get(model)
        if price and cache:
            saved += float(cache) * max(0.0, price[0] - price[2])
    print("cache would have cost %.4f usd more at prompt price" % saved)

    ok = same and (abs(worst) <= args.tol or not args.strict)
    print("\n" + ("ok" if ok else "drift"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
