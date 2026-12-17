"""ALERT: the terminal watches while you're away and writes to Telegram when a condition hits.

    ALERT NVDA below 120      price crosses under 120
    ALERT NVDA above 140      price crosses over 140
    ALERT NVDA move 5         moves 5% or more from yesterday's close, either way
    ALERT NVDA off            stop watching NVDA
    ALERTS                    what's being watched

Telegram is optional: set TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID in .env. Without them alerts
still fire and show up in ALERTS.
"""
import json, os, threading, time
from pathlib import Path

import requests

import data as D
from functions import panel

FILE = Path(__file__).parent / "alerts.json"
_lock = threading.Lock()


def _read():
    return json.loads(FILE.read_text(encoding="utf-8")) if FILE.exists() else []


def _write(items):
    FILE.write_text(json.dumps(items, indent=1), encoding="utf-8")


def notify(text):
    token, chat = os.getenv("TELEGRAM_BOT_TOKEN"), os.getenv("TELEGRAM_CHAT_ID")
    if token and chat:
        requests.post(f"https://api.telegram.org/bot{token}/sendMessage", data={"chat_id": chat, "text": text}, timeout=20)
        return "sent to Telegram"
    return "logged (no Telegram keys in .env)"


HOW = "ALERT NVDA below 120, ALERT NVDA above 140, ALERT NVDA move 5, ALERT NVDA off"


def ALERT(sym="", kind="", level=""):
    """Watch a price: ALERT NVDA below 120, above 140, move 5, off"""
    kind, sym = kind.lower(), D.ticker(sym)
    if kind == "off":
        with _lock:
            _write([a for a in _read() if a["sym"] != sym])
        return ALERTS()
    try:
        level = float(level)
    except ValueError:
        raise D.NoData(HOW) from None
    if not sym or kind not in ("above", "below", "move") or level <= 0:
        raise D.NoData(HOW)
    D.bars(sym, "5d")                              # a typo in the ticker should fail now, not stay silent forever
    with _lock:
        items = [a for a in _read() if (a["sym"], a["kind"], a["level"]) != (sym, kind, level)]
        _write(items + [{"sym": sym, "kind": kind, "level": level, "set": D.stamp(), "fired": None}])
    return ALERTS()


def ALERTS():
    """What is being watched, and what already fired."""
    rows = [[f"{a['sym']} {a['kind']} {a['level']:g}{'%' if a['kind'] == 'move' else ''}", a["fired"] or "watching"] for a in _read()][-14:]
    return panel("table", "ALERTS", "checked every 60 s against Yahoo Finance", D.stamp(), data=rows or [["none set", HOW]])


def hit(a):
    d = D.bars(a["sym"], "5d", "1d")
    px, prev = d.attrs["price"], d.close.iloc[-2]
    if a["kind"] == "above" and px >= a["level"]:
        return f"{a['sym']} is at {px:,.2f}, above {a['level']:g}"
    if a["kind"] == "below" and px <= a["level"]:
        return f"{a['sym']} is at {px:,.2f}, below {a['level']:g}"
    today = d.attrs["as_of"][:10] == D.stamp()[:10]        # before the open the last move is yesterday's
    if a["kind"] == "move" and today and abs(px / prev - 1) * 100 >= a["level"]:
        return f"{a['sym']} is {(px / prev - 1) * 100:+.1f}% today at {px:,.2f}"
    return None


def check_once():
    with _lock:                                    # held for the whole pass, so a new ALERT can't be lost
        items, changed = _read(), False
        for a in items:
            if a["fired"]:
                continue
            try:
                msg = hit(a)
            except Exception:
                continue
            if msg:
                a["fired"] = f"{D.stamp()}: {msg}, {notify(msg)}"
                changed = True
        if changed:
            _write(items)


def watch(every=60):
    def loop():
        while True:
            check_once()
            time.sleep(every)
    threading.Thread(target=loop, daemon=True).start()
