"""A Bloomberg-style terminal that writes the functions it doesn't have yet.

    pip install -r requirements.txt
    python terminal.py              then open http://127.0.0.1:8777

Type the way a Bloomberg user types:  NVDA US Equity GP <GO>,  or just  NVDA GP.
NEW <what you want to see> writes a new function. HELP lists all of them.
Your bot or any AI reads the same screen: GET /api?cmd=NVDA%20OMON, or mcp_server.py.
"""
import inspect, os, re
from pathlib import Path

from flask import Flask, jsonify, request, send_from_directory

ROOT = Path(__file__).parent
for line in (ROOT / ".env").read_text(encoding="utf-8").splitlines() if (ROOT / ".env").exists() else []:
    if "=" in line and not line.lstrip().startswith("#"):
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip())

import ai, alerts, new                            # noqa: E402  (after .env is read)
import functions as F                              # noqa: E402
import data as D                                   # noqa: E402

# functions that take a ticker, in the order HELP shows them
ON_TICKER = {"GP": F.GP, "GIP": F.GIP, "DES": F.DES, "FA": F.FA, "ERN": F.ERN, "CN": F.NEWS, "OMON": F.OMON, "RISK": F.RISK,
             "DESK": ai.DESK, "BUFFETT": ai.BUFFETT, "WHY": ai.WHY}
ON_MARKET = {"ECO": F.ECO, "WEI": F.WEI, "GC": F.CURVE, "FRED": F.FRED, "EQS": F.EQS, "COMP": F.COMP, "PORT": F.PORT, "PM": F.PM,
             "ALERT": alerts.ALERT, "ALERTS": alerts.ALERTS}
BUILTIN = {**ON_TICKER, **ON_MARKET}
OTHER = {"NEW": "Write a new panel: NEW and what you want to see", "EDIT": "Change one: EDIT DROPWEEK add 20 days later",
         "DELETE": "Remove one: DELETE DROPWEEK", "HELP": "This list"}
SAME = {"NEWS": "CN", "CURVE": "GC", "CRVF": "GC", "ECST": "FRED", "GRAPH": "GP"}
NOISE = {"US", "EQUITY", "INDEX", "CURNCY", "COMDTY", "CORP", "<GO>"}
# what Bloomberg calls it, what Yahoo calls it
NICK = {"SPX": "^GSPC", "NDX": "^NDX", "INDU": "^DJI", "RTY": "^RUT", "VIX": "^VIX", "XBTUSD": "BTC-USD", "XETUSD": "ETH-USD",
        "EURUSD": "EURUSD=X", "GBPUSD": "GBPUSD=X", "USDJPY": "USDJPY=X", "CL1": "CL=F", "GC1": "GC=F", "ES1": "ES=F", "NQ1": "NQ=F"}


def made():
    return sorted(p.stem.upper() for p in new.PANELS.glob("*.py"))


def HELP():
    """Every function, with an example."""
    first = lambda f: (f.__doc__ or "").strip().split("\n")[0]
    asked = lambda n: next((x[9:] for x in (new.PANELS / f"{n.lower()}.py").read_text(encoding="utf-8").splitlines()
                            if x.startswith("# asked: ")), "")
    return F.panel("sheet", "HELP  functions", "this terminal", D.stamp(), sections=[
        {"title": "ON A TICKER   type NVDA GP", "rows": [[k, first(f)] for k, f in ON_TICKER.items()]},
        {"title": "MARKETS", "rows": [[k, first(f)] for k, f in ON_MARKET.items()]},
        {"title": "YOUR OWN", "rows": [[k, v] for k, v in OTHER.items()]},
        {"title": "WRITTEN BY NEW", "rows": [[n, asked(n)] for n in made()] or [["none yet", "type NEW and what you want to see"]]}])


def call(name, fn, args):
    """Run a function, and if the words after it don't fit, say how it's used instead of showing a Python error."""
    try:
        inspect.signature(fn).bind(*args)
    except TypeError:
        raise D.NoData(f"{name} needs a ticker, e.g. NVDA {name}" if name in ON_TICKER and not args
                       else f"{name}: {(fn.__doc__ or '').strip().splitlines()[0]}") from None
    return fn(*args)


def run(cmd):
    """One command in, one panel out. The same function serves the screen, the API and the MCP server."""
    text = " ".join(cmd.split())
    head, _, rest = text.partition(" ")
    own = set(BUILTIN) | set(OTHER) | set(SAME) | NOISE | set(NICK)
    if not text or head.upper() == "HELP":
        return HELP()
    if head.upper() == "NEW":
        return new.NEW(rest, taken=own)
    if head.upper() == "EDIT":
        name, _, change = rest.partition(" ")
        return new.EDIT(name, change, taken=own)
    if head.upper() == "DELETE":
        return new.DELETE(rest.strip())
    words = [w for w in text.split() if w.upper() not in NOISE]
    if len(words) > 1 and words[-1].upper() == "GO":       # GO alone is also a ticker, Grocery Outlet
        words.pop()
    words = [NICK.get(w.upper(), w) for w in words]
    up = [SAME.get(w.upper(), w.upper()) for w in words]
    if not up:
        return HELP()
    panels = set(made())
    # "NVDA GP" and "GP NVDA" both work. A function on a ticker wins over a market one, so PM GP is the chart of
    # Philip Morris and PM FED is Polymarket.
    spots = ([i for i, w in enumerate(up) if w in ON_TICKER and len(up) > 1][-1:] + [i for i, w in enumerate(up) if w in panels][:1]
             + [i for i, w in enumerate(up) if w in ON_MARKET][:1] + [i for i, w in enumerate(up) if w in ON_TICKER][:1])
    if spots:
        i, args = spots[0], [a for j, a in enumerate(words) if j != spots[0]]
        args = [a.upper() if re.fullmatch(r"[A-Za-z.^=-]+", a) else a for a in args]
        if up[i] in BUILTIN:
            return call(up[i], BUILTIN[up[i]], args)
        return new.run_panel(new.PANELS / f"{up[i].lower()}.py", args)
    if len(words) == 1 and re.fullmatch(r"[\w.^=$-]{1,12}", words[0]):
        return F.GP(words[0])                      # a ticker alone opens its chart
    raise D.NoData(f"No function in: {text}. HELP lists them. To have one written, type NEW {text}")


app = Flask(__name__, static_folder=None)
app.json.sort_keys = False


def local():
    """Only this machine, and only this page or a script. A website open in your browser can't send commands here."""
    return (request.remote_addr in ("127.0.0.1", "::1")
            and request.host.split(":")[0] in ("127.0.0.1", "localhost")
            and request.headers.get("Sec-Fetch-Site", "none") in ("none", "same-origin"))


@app.get("/")
def index():
    return send_from_directory(ROOT / "static", "index.html")


@app.get("/static/<path:p>")
def static_file(p):
    return send_from_directory(ROOT / "static", p)


@app.post("/cmd")
def cmd():
    if not local():
        return jsonify(error="local only"), 403
    try:
        return jsonify(run(request.get_json()["cmd"]))
    except D.NoData as e:
        return jsonify(error=str(e), kind="note")
    except Exception as e:
        app.logger.exception(request.get_json().get("cmd"))
        return jsonify(error=f"{type(e).__name__}: {e}")


@app.get("/api")
def api():
    """For bots and scripts: GET /api?cmd=NVDA OMON returns the same panel as JSON."""
    if not local():
        return jsonify(error="local only"), 403
    try:
        return jsonify(run(request.args.get("cmd", "HELP")))
    except D.NoData as e:
        return jsonify(error=str(e)), 404
    except Exception as e:
        return jsonify(error=f"{type(e).__name__}: {e}"), 400


if __name__ == "__main__":
    new.PANELS.mkdir(exist_ok=True)
    alerts.watch()
    app.run("127.0.0.1", 8777, threaded=True)
