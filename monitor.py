#!/usr/bin/env python3
"""
openrouter-usage-monitor

live view of the spend of one openrouter api key.
stdlib only: tkinter + urllib, no pip install needed.

run:      python3 monitor.py
demo:     python3 monitor.py --demo        (synthetic data, no key needed)
refresh:  python3 monitor.py --interval 1  (seconds between api calls)

the api key is read from $OPENROUTER_API_KEY or
~/.config/openrouter-usage-monitor/key (chmod 600). it is never written
into this file and never logged.
"""

import argparse
import json
import os
import queue
import random
import threading
import time
import tkinter as tk
import urllib.error
import urllib.request
from collections import deque
from datetime import datetime, timezone

API_URL = "https://openrouter.ai/api/v1/key"
KEY_FILE = os.path.expanduser("~/.config/openrouter-usage-monitor/key")

# ---- look ----
BG = "#0a0c10"
CARD = "#12161d"
CARD_HI = "#171d27"
BORDER = "#212836"
TEXT = "#e8ecf4"
MUTED = "#7d8798"
ACCENT = "#7c6cff"
ACCENT_DIM = "#2a2547"
GREEN = "#3ddc97"
AMBER = "#ffb454"
RED = "#ff5c6c"
GRID = "#1a2029"


# ---------------------------------------------------------------- key

def load_key():
    key = os.environ.get("OPENROUTER_API_KEY", "").strip()
    if key:
        return key
    try:
        with open(KEY_FILE) as fh:
            key = fh.read().strip()
    except OSError:
        key = ""
    return key


def save_key(key):
    os.makedirs(os.path.dirname(KEY_FILE), exist_ok=True)
    fd = os.open(KEY_FILE, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as fh:
        fh.write(key.strip() + "\n")
    os.chmod(KEY_FILE, 0o600)


# ---------------------------------------------------------------- api

def fetch_key_data(key, timeout=8.0):
    req = urllib.request.Request(
        API_URL,
        headers={
            "Authorization": "Bearer " + key,
            "Accept": "application/json",
            "X-Title": "openrouter-usage-monitor",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        payload = json.loads(resp.read().decode("utf-8"))
    return payload.get("data", payload)


def num(d, *names, default=0.0):
    for name in names:
        val = d.get(name)
        if isinstance(val, (int, float)):
            return float(val)
    return default


def parse(data):
    """turn the api answer into the flat dict the ui works with."""
    fmd = data.get("free_model_daily_requests") or {}
    limit = data.get("limit")
    out = {
        "label": str(data.get("label") or "api key"),
        "usage": num(data, "usage"),
        "daily": num(data, "usage_daily"),
        "weekly": num(data, "usage_weekly"),
        "monthly": num(data, "usage_monthly"),
        "byok_daily": num(data, "byok_usage_daily"),
        "limit": float(limit) if isinstance(limit, (int, float)) else None,
        "remaining": num(data, "limit_remaining") if isinstance(limit, (int, float)) else None,
        "reset": str(data.get("limit_reset") or "-"),
        "free_tier": bool(data.get("is_free_tier")),
        "free_used": int(fmd.get("used") or 0),
        "free_limit": int(fmd.get("limit") or 0),
        "resets_at": None,
        "limit_usd": None,
    }
    eb = data.get("effective_budget") or {}
    if isinstance(eb, dict):
        if isinstance(eb.get("limit_usd"), (int, float)):
            out["limit_usd"] = float(eb["limit_usd"])
        if eb.get("resets_at"):
            out["resets_at"] = str(eb["resets_at"])
        if out["remaining"] is None and isinstance(eb.get("remaining_usd"), (int, float)):
            out["remaining"] = float(eb["remaining_usd"])
    return out


def demo_data(t0):
    """synthetic but plausible numbers so the ui can be looked at without a key."""
    el = time.time() - t0
    base = 0.0331 + el * 0.00042 + random.uniform(-0.00008, 0.00018)
    return {
        "label": "sk-or-v1-...9f3c  (DEMO)",
        "usage": 41.92 + base,
        "daily": base,
        "weekly": 3.417 + base,
        "monthly": 12.884 + base,
        "byok_daily": 0.0,
        "limit": 25.0,
        "remaining": 25.0 - base,
        "reset": "daily",
        "free_tier": False,
        "free_used": 137,
        "free_limit": 1000,
        "resets_at": "2026-11-30T00:00:00.000Z",
        "limit_usd": 25.0,
    }


# ---------------------------------------------------------------- ui

def money(v, places=4):
    return f"${v:,.{places}f}" if v is not None else "--"


def ago(ts):
    if not ts:
        return "nie"
    s = int(time.time() - ts)
    if s < 2:
        return "jetzt"
    if s < 60:
        return f"vor {s}s"
    return f"vor {s // 60}m {s % 60}s"


class Monitor:
    def __init__(self, root, key, interval, demo=False):
        self.root = root
        self.key = key
        self.interval = max(0.5, float(interval))
        self.demo = demo
        self.t0 = time.time()

        self.samples = deque(maxlen=7200)      # (ts, daily, weekly)
        self.snapshot = None
        self.last_ok = None
        self.last_error = None
        self.errors = 0
        self.paused = False
        self.eventq = queue.Queue()
        self.alive = True

        self.build()
        self.worker = threading.Thread(target=self.poll_loop, daemon=True)
        self.worker.start()
        self.root.after(50, self.tick)

    # ---------- layout
    def build(self):
        r = self.root
        r.title("openrouter usage")
        r.configure(bg=BG)
        r.geometry("1020x720")
        r.minsize(860, 600)

        head = tk.Frame(r, bg=BG)
        head.pack(fill="x", padx=26, pady=(22, 0))

        left = tk.Frame(head, bg=BG)
        left.pack(side="left", anchor="w")
        tk.Label(left, text="OPENROUTER", bg=BG, fg=MUTED,
                 font=("Sans", 9, "bold")).pack(anchor="w")
        tk.Label(left, text="API-Verbrauch live", bg=BG, fg=TEXT,
                 font=("Sans", 17, "bold")).pack(anchor="w", pady=(2, 0))

        right = tk.Frame(head, bg=BG)
        right.pack(side="right", anchor="e")
        self.dot = tk.Canvas(right, width=10, height=10, bg=BG, highlightthickness=0)
        self.dot.pack(side="left", padx=(0, 6))
        self.dot_id = self.dot.create_oval(1, 1, 9, 9, fill=MUTED, outline="")
        self.status = tk.Label(right, text="warte auf daten", bg=BG, fg=MUTED,
                               font=("Sans", 10))
        self.status.pack(side="left", padx=(0, 16))
        self.pause_btn = self.flat_btn(right, "Pause", self.toggle_pause)
        self.pause_btn.pack(side="left", padx=6)
        self.flat_btn(right, "Jetzt", self.force_refresh).pack(side="left")

        # hero
        hero = tk.Frame(r, bg=BG)
        hero.pack(fill="x", padx=26, pady=(18, 0))
        self.big = tk.Label(hero, text="--", bg=BG, fg=TEXT, font=("Sans", 44, "bold"))
        self.big.pack(side="left", anchor="s")
        sub = tk.Frame(hero, bg=BG)
        sub.pack(side="left", anchor="s", padx=(14, 0), pady=(0, 12))
        tk.Label(sub, text="heute", bg=BG, fg=MUTED, font=("Sans", 11)).pack(anchor="w")
        self.rate = tk.Label(sub, text="--", bg=BG, fg=ACCENT, font=("Sans", 12, "bold"))
        self.rate.pack(anchor="w", pady=(2, 0))

        self.balance = tk.Label(hero, text="", bg=BG, fg=MUTED, font=("Sans", 12))
        self.balance.pack(side="right", anchor="s", pady=(0, 14))
        self.keylabel = tk.Label(hero, text="", bg=BG, fg=MUTED, font=("Sans", 9))
        self.keylabel.pack(side="right", anchor="s", padx=(0, 22), pady=(0, 16))

        # cards
        cards = tk.Frame(r, bg=BG)
        cards.pack(fill="x", padx=26, pady=(16, 0))
        self.cards = {}
        for i, (cid, title) in enumerate([
            ("weekly", "WOCHE"), ("monthly", "MONAT"), ("total", "GESAMT"),
            ("remaining", "GUTHABEN"), ("reset", "RESET IN"),
        ]):
            c = tk.Frame(cards, bg=CARD, highlightthickness=1,
                         highlightbackground=BORDER)
            c.grid(row=0, column=i, sticky="nsew", padx=(0 if i == 0 else 8, 0))
            cards.columnconfigure(i, weight=1, uniform="c")
            tk.Label(c, text=title, bg=CARD, fg=MUTED,
                     font=("Sans", 8, "bold")).pack(anchor="w", padx=14, pady=(11, 0))
            val = tk.Label(c, text="--", bg=CARD, fg=TEXT, font=("Sans", 15, "bold"))
            val.pack(anchor="w", padx=14, pady=(1, 12))
            self.cards[cid] = (c, val)

        # chart
        box = tk.Frame(r, bg=CARD, highlightthickness=1, highlightbackground=BORDER)
        box.pack(fill="both", expand=True, padx=26, pady=(14, 0))
        chead = tk.Frame(box, bg=CARD)
        chead.pack(fill="x", padx=16, pady=(12, 0))
        tk.Label(chead, text="VERLAUF HEUTE", bg=CARD, fg=MUTED,
                 font=("Sans", 8, "bold")).pack(side="left")
        self.span_lbl = tk.Label(chead, text="", bg=CARD, fg=MUTED, font=("Sans", 9))
        self.span_lbl.pack(side="right")
        self.canvas = tk.Canvas(box, bg=CARD, highlightthickness=0, bd=0)
        self.canvas.pack(fill="both", expand=True, padx=8, pady=(4, 10))
        self.canvas.bind("<Configure>", lambda e: self.draw_chart())

        # footer
        foot = tk.Frame(r, bg=BG)
        foot.pack(fill="x", padx=26, pady=(12, 18))
        self.foot_lbl = tk.Label(foot, text="", bg=BG, fg=MUTED, font=("Sans", 9))
        self.foot_lbl.pack(side="left")
        self.free_bar = tk.Canvas(foot, width=150, height=6, bg=BG, highlightthickness=0)
        self.free_bar.pack(side="right", pady=(2, 0))
        self.free_lbl = tk.Label(foot, text="", bg=BG, fg=MUTED, font=("Sans", 9))
        self.free_lbl.pack(side="right", padx=(0, 8))
        r.protocol("WM_DELETE_WINDOW", self.close)

    def flat_btn(self, parent, text, cmd):
        b = tk.Button(parent, text=text, command=cmd, bg=CARD, fg=TEXT,
                      activebackground=CARD_HI, activeforeground=TEXT,
                      relief="flat", bd=0, highlightthickness=0,
                      font=("Sans", 9), padx=12, pady=5, cursor="hand2")
        return b

    # ---------- polling
    def poll_loop(self):
        while self.alive:
            if not self.paused:
                if self.demo:
                    self.eventq.put(("ok", demo_data(self.t0)))
                else:
                    try:
                        self.eventq.put(("ok", parse(fetch_key_data(self.key))))
                    except urllib.error.HTTPError as exc:
                        msg = {401: "key ungültig", 403: "zugriff verweigert",
                               429: "rate limit"}.get(exc.code, f"http {exc.code}")
                        self.eventq.put(("err", msg))
                    except Exception as exc:                     # noqa: BLE001
                        self.eventq.put(("err", f"{type(exc).__name__}"))
            wait = self.interval * (1 if self.errors == 0 else min(2 ** self.errors, 30))
            end = time.time() + wait
            while self.alive and time.time() < end:
                time.sleep(min(0.1, wait))

    def force_refresh(self):
        self.errors = 0
        self.paused = False
        self.pause_btn.configure(text="Pause")
        self.status.configure(text="lade ...", fg=ACCENT)
        self.dot.itemconfigure(self.dot_id, fill=ACCENT)

    def toggle_pause(self):
        self.paused = not self.paused
        self.pause_btn.configure(text="Weiter" if self.paused else "Pause")
        if self.paused:
            self.set_status("pausiert", AMBER)
        else:
            self.set_status("lade ...", ACCENT)

    def close(self):
        self.alive = False
        self.root.destroy()

    def set_status(self, text, colour):
        self.status.configure(text=text, fg=colour)
        self.dot.itemconfigure(self.dot_id, fill=colour)

    # ---------- main loop
    def tick(self):
        if not self.alive:
            return
        dirty = False
        while True:
            try:
                kind, payload = self.eventq.get_nowait()
            except queue.Empty:
                break
            if kind == "ok":
                self.errors = 0
                self.last_error = None
                self.snapshot = payload
                self.last_ok = time.time()
                self.samples.append((self.last_ok, payload["daily"], payload["weekly"]))
                self.set_status("live", GREEN)
                dirty = True
            else:
                self.errors += 1
                self.last_error = payload
                self.set_status(payload, RED if self.errors > 1 else AMBER)
                dirty = True
        self.update_text()
        if dirty or self.canvas.winfo_exists():
            self.draw_chart()
        self.root.after(1000, self.tick)

    def burn_rate(self):
        """usd per hour over the sampled window."""
        pts = [s for s in self.samples if self.last_ok and s[0] > self.last_ok - 900]
        if len(pts) < 2:
            return None
        first, last = pts[0], pts[-1]
        dt = last[0] - first[0]
        if dt < 3:
            return None
        return (last[1] - first[1]) / dt * 3600.0

    def update_text(self):
        s = self.snapshot
        if not s:
            self.foot_lbl.configure(
                text=("demo-modus: keine api-aufrufe" if self.demo
                      else f"kein key gefunden - lege ihn in {KEY_FILE} ab "
                           f"(chmod 600) oder starte mit $OPENROUTER_API_KEY"))
            return
        self.big.configure(text=money(s["daily"]))
        rate = self.burn_rate()
        if rate is None:
            self.rate.configure(text="-- / h · messe ...", fg=MUTED)
        else:
            self.rate.configure(text=f"{money(rate, 2)} / h", fg=ACCENT)

        lim = s["limit"]
        if lim and s["remaining"] is not None:
            pct = 100.0 * s["remaining"] / lim if lim else 0
            col = GREEN if pct > 40 else (AMBER if pct > 15 else RED)
            self.balance.configure(
                text=f"{money(s['remaining'], 2)} von {money(lim, 0)} übrig · {pct:.0f}%",
                fg=col)
        else:
            self.balance.configure(text="kein limit gesetzt", fg=MUTED)
        self.keylabel.configure(text=s["label"])

        for cid, val in (("weekly", money(s["weekly"], 3)),
                         ("monthly", money(s["monthly"], 2)),
                         ("total", money(s["usage"], 2)),
                         ("remaining", money(s["remaining"], 2) if s["remaining"] is not None else "∞")):
            self.cards[cid][1].configure(text=val)
        self.cards["reset"][1].configure(text=self.reset_text(s))

        if s["free_limit"]:
            self.free_lbl.configure(text=f"free-model requests {s['free_used']}/{s['free_limit']}")
            self.free_bar.delete("all")
            w = int(self.free_bar.winfo_width() or 150)
            self.free_bar.create_rectangle(0, 0, w, 6, fill=BORDER, outline="")
            frac = min(1.0, s["free_used"] / s["free_limit"])
            self.free_bar.create_rectangle(0, 0, int(w * frac), 6, fill=ACCENT, outline="")
        else:
            self.free_lbl.configure(text="")

        self.foot_lbl.configure(
            text=f"zuletzt {ago(self.last_ok)}  ·  {len(self.samples)} messpunkte  ·  "
                 f"abfrage alle {self.interval:g}s"
                 + (f"  ·  letzter fehler: {self.last_error}" if self.last_error else ""))

    def reset_text(self, s):
        ts = s.get("resets_at")
        if ts:
            try:
                when = datetime.fromisoformat(ts.replace("Z", "+00:00"))
                left = when - datetime.now(timezone.utc)
                secs = int(left.total_seconds())
                if secs <= 0:
                    return "jetzt"
                h, m = secs // 3600, (secs % 3600) // 60
                return f"{h}h {m:02d}m" if h < 48 else f"{h // 24}t {h % 24}h"
            except ValueError:
                pass
        return s.get("reset", "-")

    # ---------- chart
    def draw_chart(self):
        c = self.canvas
        if not c.winfo_exists():
            return
        c.delete("all")
        W, H = c.winfo_width(), c.winfo_height()
        if W < 80 or H < 60:
            return
        pad_l, pad_r, pad_t, pad_b = 62, 16, 14, 28
        x0, y0 = pad_l, pad_t
        x1, y1 = W - pad_r, H - pad_b

        pts = [p for p in self.samples]
        if len(pts) < 2:
            c.create_text(W / 2, H / 2, text="sammle daten ...", fill=MUTED,
                          font=("Sans", 11))
            self.span_lbl.configure(text="")
            return

        t_now = pts[-1][0]
        t_span = max(120.0, min(1800.0, t_now - pts[0][0]))
        t_lo = t_now - t_span
        vis = [p for p in pts if p[0] >= t_lo] or pts[-2:]

        vals = [p[1] for p in vis]
        vmax = max(vals)
        vmin = min(vals)
        if vmax - vmin < 0.0006:                    # nearly flat -> open the window
            vmin, vmax = vmin - 0.0004, vmax + 0.0004
        span = vmax - vmin
        lo = max(0.0, vmin - span * 0.25)
        hi = vmax + span * 0.25

        def sx(t):
            return x0 + (t - t_lo) / t_span * (x1 - x0)

        def sy(v):
            return y1 - (v - lo) / (hi - lo) * (y1 - y0)

        # horizontal grid + labels
        for i in range(5):
            v = lo + (hi - lo) * i / 4
            y = sy(v)
            c.create_line(x0, y, x1, y, fill=GRID)
            c.create_text(x0 - 10, y, text=f"${v:.4f}", fill=MUTED,
                          anchor="e", font=("Sans", 8))
        # vertical grid + local time labels
        for i in range(5):
            t = t_lo + t_span * i / 4
            x = sx(t)
            c.create_line(x, y0, x, y1, fill=GRID)
            lbl = datetime.fromtimestamp(t).strftime("%H:%M:%S")
            c.create_text(x, y1 + 14, text=lbl, fill=MUTED, font=("Sans", 8))

        line = [(sx(p[0]), sy(p[1])) for p in vis]
        area = [(x0, y1)] + line + [(line[-1][0], y1)]
        c.create_polygon(area, fill=ACCENT_DIM, outline="", stipple="gray25")
        c.create_line(line, fill=ACCENT, width=2, smooth=True, splinesteps=24)

        lx, ly = line[-1]
        c.create_oval(lx - 9, ly - 9, lx + 9, ly + 9, outline=ACCENT_DIM, width=1)
        c.create_oval(lx - 4, ly - 4, lx + 4, ly + 4, fill=ACCENT, outline=BG)

        rate = self.burn_rate()
        span_txt = f"fenster {int(t_span // 60)}m {int(t_span % 60):02d}s"
        if rate is not None:
            span_txt += f"  ·  tempo {money(rate, 2)}/h"
        self.span_lbl.configure(text=span_txt)


# ---------------------------------------------------------------- entry

def ask_key(root):
    import tkinter.simpledialog as sd
    key = sd.askstring("openrouter key", 
                       "API-Key (sk-or-v1-...):\n\nwird lokal in\n" + KEY_FILE +
                       "\ngespeichert (chmod 600).", show="*", parent=root)
    if key and key.strip():
        save_key(key)
        return key.strip()
    return ""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--interval", type=float, default=1.0,
                    help="seconds between api calls (default 1)")
    ap.add_argument("--demo", action="store_true", help="synthetic data, no api calls")
    ap.add_argument("--geometry", default=None, help="tk geometry, e.g. 1020x720+40+40")
    args = ap.parse_args()

    key = "" if args.demo else load_key()
    root = tk.Tk()
    if args.geometry:
        root.geometry(args.geometry)
    if not args.demo and not key:
        key = ask_key(root)
        if not key:
            root.destroy()
            print("no api key - abort")
            return

    app = Monitor(root, key, args.interval, demo=args.demo)
    if args.geometry:
        root.geometry(args.geometry)
    root.mainloop()


if __name__ == "__main__":
    main()
