# OpenRouter

`openrouter_usage` shows the live OpenRouter API key usage with a nice GUI.

Two frontends, same data:

- `server.py` + `index.html` - local web dashboard, opens in the browser (this is the GUI)
- `monitor.py` - small tkinter window, no browser needed

Both read the same single API endpoint (`/api/v1/key`) and need nothing but python3.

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

## Note on update speed

OpenRouter recalculates a key's spend roughly once per minute, so the values step instead of
running smoothly. The dashboard polls the local server once per second and draws the curve as a
monotone ramp between the real samples; the samples themselves are never smoothed away.
