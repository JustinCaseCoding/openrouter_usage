# OpenRouter

`openrouter_usage` shows the live OpenRouter API key usage with a nice GUI.

Two frontends, same data:

- `server.py` + `index.html` - local web dashboard, opens in the browser (this is the GUI)
- `monitor.py` - small tkinter window, no browser needed

Both read the key endpoint (`/api/v1/key`) and need nothing but python3. The web
dashboard additionally reads hermes' own `~/.hermes/state.db` (read only, same
machine) so the day's spend is visible per model and per task, and it fetches
`/api/v1/models` once every 6 h for the price list.

## GUI

The GUI was made by Stitch https://stitch.google.com/

![dashboard](preview.png)

## Quick start

```sh
./run.sh              # starts the server in the background, opens the browser
./run.sh --demo       # synthetic data, no key needed
./stop.sh             # stops the background server
```

`run.sh` starts the server detached, so it keeps running after the launcher exits,
and opens the page as a chromeless window in the default chromium browser (falls back
to a normal tab). If the server is already up it just opens the window again.

Between two upstream samples the big number keeps moving: openrouter only refreshes
its own spend counter every 15-60s, so the page extrapolates with the last observed
burn rate. Extrapolated values carry a `~` and the footer says `live est`; as soon as
the api reports a new sum the page snaps back to the real value.

Logs: `~/.cache/openrouter-usage/server.log` and `app.log`.
A desktop entry (`openrouter-usage.desktop`) puts it into the app menu.

## Requirements

- python3 (stdlib only, no pip install)
- `monitor.py` additionally needs tkinter (`python3-tk` / `python3-tkinter`)

## API key

The key is read from `$OPENROUTER_API_KEY` or `~/.config/openrouter-usage-monitor/key`.

```sh
mkdir -p ~/.config/openrouter-usage-monitor
echo 'sk-or-v1-...' > ~/.config/openrouter-usage-monitor/key
chmod 600 ~/.config/openrouter-usage-monitor/key
```

The key is only sent to `openrouter.ai`, never written into a file by the tool and never logged.

## Run the web dashboard

```sh
python3 server.py               # serves http://127.0.0.1:8765
python3 server.py --open        # same, and opens the browser
python3 server.py --demo        # synthetic data, no key needed
python3 server.py --port 9000 --interval 2
```

It binds to 127.0.0.1 only. `--interval` is the shortest gap between two upstream calls
(all open tabs share one cached snapshot).

## Run the desktop window

```sh
python3 monitor.py
python3 monitor.py --demo
```

## Today's spend, cache and budget

`/api/usage` carries a `hermes` block next to the openrouter snapshot:

| field | meaning |
|---|---|
| `daily` | hermes' own cost estimate for today, summed over every model and task |
| `recalc` | the same tokens priced at the current openrouter list; this is what the page trusts |
| `recalc_models` / `models` | how many models had a price, and how many were in the window |
| `calls` | api calls today |
| `cache_tokens` / `fresh_tokens` | prompt tokens served from cache and sent fresh |
| `cache_hit` | share of prompt tokens that came from cache (0..1) |
| `cache_saved` | usd the cache saved against the prompt price |
| `rate` | burn rate in usd per hour, from the last 15 min of polls |
| `prices` | `ok` or the error of the last price list fetch |

Hermes only works its totals out when it wrote them, so the numbers move per call
and the day resets at local midnight. The hero shows the openrouter counter; the
line under it shows what the cache saved, and the budget field (kept in
localStorage) projects the day: `budget -> X at this pace`, red above the budget,
amber above 80 %.

**Hermes' estimate runs high.** On a real day it booked 0.78 usd while the key's own
`usage_daily` was 0.2855 usd and tokens x list price gave 0.277 usd, so the estimate
sits about 2.75x above the bill (reverse engineered rates ~0.024 / 0.13 / 0.0068 per
million against a list of 0.02 / 0.20 / 0.001). So `hermes.daily` is treated as
unreliable and the page uses `hermes.recalc` instead: the same token counts, priced
against the price list that is refetched every 6 h.

**Correction on every upstream step.** The display sits on the openrouter counter and
only moves by the spend hermes saw since that counter was published. Each time
openrouter delivers a new number the anchor is re-pinned, so a stale or wrong price
never accumulates: the error is wiped once a minute. The footer shows both sides -
`hermes $0.3335 list · openrouter $0.3268 · drift 0.98x` - and the drift factor is
truth / recalc at that moment. It reads below 1.00 whenever the local side already
counts the last minute openrouter has not published yet, and settles at ~1.00 when
the counter catches up.

```sh
python3 selftest.py          # today: server vs db, plus every model against the list
python3 selftest.py --days 7 --strict
```

`selftest.py` fails when the running server reports a different total than the db
holds, and reports (with `--strict` also fails on) models whose booked cost deviates
more than 15 % from tokens x list price - which is exactly the provider-routing gap
above.

## Note on update speed

OpenRouter recalculates a key's spend roughly once per minute, so the values step instead of
running smoothly. The dashboard polls the local server once per second and draws the curve as a
monotone ramp between the real samples; the samples themselves are never smoothed away.

The `hermes` block does not have that problem - it is a local sqlite read, so it can
lead the openrouter counter by up to a minute. Both numbers are shown; a gap is not a
bug.
