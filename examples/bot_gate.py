"""A gate in front of your bot: it reads the terminal and answers one question, may this trade go out?

    python terminal.py                      (leave it running)
    python examples/bot_gate.py NVDA KO BTC-USD

It blocks when the market is closed, when earnings, the Fed or a GDP/PCE release are close, and when options
expect a bigger move than your limit. It places no orders. Your bot calls allowed() and stays out on False.
"""
import sys
from datetime import date

import requests

API = "http://127.0.0.1:8777/api"


def panel(cmd):
    p = requests.get(API, params={"cmd": cmd}, timeout=180).json()
    if "error" in p:
        raise RuntimeError(p["error"])
    return p


def days_to_earnings(sym):
    try:
        return panel(f"{sym} ERN")["days_left"]
    except RuntimeError as e:
        if "has no earnings" in str(e):            # a fund, so there is nothing to wait for
            return 10 ** 6
        raise


def allowed(sym, max_move=0.08, days_before=1):
    """True or False, plus the reasons. No data means no trade."""
    why = []
    try:
        if not sym.endswith("-USD"):               # coins trade all day and have no earnings
            o, left = panel(f"{sym} OMON"), days_to_earnings(sym)
            if not o["live"]:
                why.append(f"the market is closed, option quotes are from {o['as_of']}")
            elif o["priced_move"] is None:
                why.append("no bids on the options at this price")
            elif o["priced_move"] > max_move:
                why.append(f"options expect +/- {o['priced_move']:.1%} by {o['expiry']}, your limit is {max_move:.0%}")
            if left is None:
                why.append("the next earnings date is unknown")
            elif left <= days_before:
                why.append(f"earnings in {left} days")

        for e in panel("ECO")["events"]:
            left = (date.fromisoformat(e["date"]) - date.today()).days
            if 0 <= left <= days_before:
                why.append(f"{e['event']} on {e['date']} at {e['time']}")
    except Exception as e:
        why.append(f"no data from the terminal: {e}")
    return not why, why


if __name__ == "__main__":
    if panel("ECO")["missing"]:
        print("note: CPI and jobs report dates are not checked, add a free FRED_API_KEY to .env")
    for sym in [s.upper() for s in sys.argv[1:]] or ["NVDA"]:
        ok, why = allowed(sym)
        print(f"{sym}: {'ALLOW' if ok else 'BLOCK'}", *why, sep="\n  ")
