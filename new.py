"""NEW: the terminal writes the function it doesn't have yet. EDIT: it changes one it wrote before.

    NEW show every day NVDA fell more than 5% and what it did the week after
    EDIT DROPWEEK add what it did 20 days later

1. the request goes to the model together with CONTRACT below, the rules live in that prompt
2. the code it sends back is read as a syntax tree before it can run (check)
3. it runs in its own process, against the data door only, with a time limit and without your keys (runner.py)
4. the panel it returns is checked against the contract (validate)
5. anything that fails goes back to the model with its code and the error, up to 3 times
6. a panel that passes is saved under its own name and works as a command from then on
"""
import ast, importlib, json, math, os, re, subprocess, sys, time, types
from pathlib import Path

import pandas as pd

import data as D
from ai import ask

PANELS = Path(__file__).parent / "panels"


class Api:
    """The only object a generated panel is allowed to touch."""
    bars = staticmethod(D.bars)
    headlines = staticmethod(D.headlines)
    curve = staticmethod(D.curve)
    fred = staticmethod(D.fred)
    fomc = staticmethod(D.fomc)
    polymarket = staticmethod(D.polymarket)

    @staticmethod
    def earnings(symbol):
        return [{"date": e["date"], "when": e["when"]} for e in D.earnings(symbol)]

    @staticmethod
    def next_earnings(symbol):
        y = D.summary(symbol)
        day = pd.Timestamp(y["next_earnings"]) if y.get("next_earnings") else None
        return {"date": day, "estimate": y["estimate"]} if day is not None and day >= D.today() else None
    now = staticmethod(D.stamp)

    @staticmethod
    def options(symbol, expiry=None):
        day = lambda e: pd.Timestamp(e, unit="s").strftime("%Y-%m-%d")
        o = D.options(symbol, pd.Timestamp(expiry).timestamp() if expiry is not None else None)
        return {**o, "expiries": [day(e) for e in o["expiries"]], "expiry": day(o["expiry"])}

    LINES = {"revenue": D.REVENUE_TAGS, "gross_profit": ("GrossProfit",), "net_income": ("NetIncomeLoss",),
             "operating_cash_flow": ("NetCashProvidedByUsedInOperatingActivities",),
             "eps": ("EarningsPerShareDiluted",)}

    @staticmethod
    def annual(symbol, line):
        unit = "USD/shares" if line == "eps" else "USD"
        df = D.annual(D.facts(symbol), Api.LINES[line], unit)
        return D.adjust_splits(df, D.splits(symbol)) if line == "eps" else df


CONTRACT = '''Write one Python file for a market terminal. Output only code, no fences.

It must define  run(api, *args)  and return ONE of:
  {"type": "table", "title": str, "source": str, "as_of": str, "data": [[label, value], ...]}
  {"type": "bars",  "title": str, "source": str, "as_of": str, "data": [[label, number], ...]}
  {"type": "lines", "title": str, "source": str, "as_of": str, "x": [label, ...], "data": {name: [number or None, ...]}}
  {"type": "sheet", "title": str, "source": str, "as_of": str,
   "sections": [{"title": str, "cols": [str, ...], "rows": [[cell, ...], ...]}, ...]}

THE DATA DOOR, the only place data comes from:
  api.bars(symbol, rng="1y", interval="1d") -> DataFrame open high low close adjclose volume.
      The index is UTC without a time zone, convert it to America/New_York for hours of the day.
      While the market is open the last bar is still forming.
      close is split-adjusted, adjclose also adds back dividends. df.attrs has name, price, currency, as_of, source.
      rng: 1mo 3mo 6mo 1y 2y 5y 10y max. interval: 1d 1wk 1mo, or 5m 15m 1h for rng up to 1mo.
  api.headlines(symbol, n) -> [{"time", "title"}]
  api.options(symbol, expiry=None) -> {"price", "as_of", "market", "expiries", "expiry", "calls", "puts", "source"}
      expiries is a list of "YYYY-MM-DD", pass one of them as expiry. market is "REGULAR" while it is open.
      calls and puts are lists of dicts: strike bid ask lastPrice impliedVolatility volume openInterest
  api.curve() -> (maturity names, rows newest first; row[0] is the date, the rest are yields as strings)
  api.fred(series_id) -> pandas Series of a FRED series, e.g. "CPIAUCSL", "UNRATE", "DGS10"
  api.fomc() -> list of FOMC decision days as Timestamps, past and future
  api.earnings(symbol) -> [{"date": Timestamp, "when": "before open" | "after close" | "in session"}], newest first.
      After an "after close" release the first session that can react is the next one.
  api.polymarket(text="", n=14) -> [{"question", "yes" (0 to 1), "volume_24h", "ends"}], open markets, most traded first
  api.annual(symbol, line) -> DataFrame by fiscal year end, columns latest, first, first_filed, latest_filed
      line: revenue gross_profit net_income operating_cash_flow eps. From 10-K filings at the SEC.
      Only past releases. api.next_earnings(symbol) -> {"date": Timestamp, "estimate": True if not confirmed} or None
  api.now() -> the current time as a string

THE RULES:
1. Every number on the panel comes from the data door. Never type in a price, a date or a result you expect.
2. Fill "source" with the data you used and "as_of" with the time of the newest data point you used
   (df.attrs["as_of"], the last date in the index, or api.now()).
3. If data is missing, too short, or a call fails, return {"type": "table", ..., "data": [["no data", reason]]}.
   Never fill a gap with a guess, a default value or a made-up row.
4. No look-ahead. When you measure what happened after an event, use only events that have the full
   window after them, and say in the title or a row how many recent events were left out for that.
5. Use close for price levels and adjclose for returns over time.
6. Next to every average, rate or percentage, show how many cases it rests on (n).
7. Write changes with a sign, e.g. +4.2%. Sizes, shares and levels go without one, e.g. 59%. Round to what the data supports.
8. At most 14 rows on screen per table or section.
9. Imports allowed: math, statistics, datetime, re, json, numpy, pandas. Nothing else. No files, no network of your own.
   The file is refused if it uses open, eval, exec, getattr, setattr, globals, .format(), or a name that starts with an underscore
   on an object (x._y). Use f-strings. Your own helper functions may start with one underscore.
10. Give args sensible defaults. First line: a comment with a NAME of 3 to 8 capital letters. Title: at most 60 characters.

Request: '''

ALLOWED = {"math", "statistics", "datetime", "re", "json", "numpy", "pandas"}
BANNED = {"open", "exec", "eval", "compile", "input", "globals", "locals", "vars", "dir", "getattr", "setattr", "delattr",
          "breakpoint", "exit", "quit", "help", "memoryview"}
BANNED_ATTR = {"eval", "query", "pipe", "plot", "hist", "boxplot", "style", "dump", "format", "format_map", "modules",
               "load", "save", "savez", "savez_compressed", "savetxt", "loadtxt", "genfromtxt", "fromfile", "fromregex", "tofile",
               "memmap", "DataSource", "ExcelFile", "ExcelWriter", "HDFStore", "show_versions", "test", "f2py",
               "gi_frame", "cr_frame", "ag_frame", "tb_frame", "f_back", "f_globals", "f_locals", "f_builtins"}
SAFE_TO = {"to_datetime", "to_numpy", "to_list", "to_dict", "to_period", "to_frame", "to_timedelta", "to_numeric",
           "to_pydatetime", "to_series", "to_timestamp", "to_records"}
SAFE_SUB = {"linalg", "random", "fft", "offsets"}  # the only modules inside the allowed modules a panel may reach
# json.codecs.open, statistics.random and pandas.io all lead out of the fence, so every module that hides
# inside an allowed module is off limits. The list is built from the installed versions.
HIDDEN = {name for m in [*ALLOWED, "numpy.linalg", "numpy.random", "numpy.fft", "pandas.tseries.offsets"]
          for name, v in vars(importlib.import_module(m)).items() if isinstance(v, types.ModuleType)} - SAFE_SUB - ALLOWED
TYPES = {"table", "bars", "lines", "sheet"}


def unsafe(name):
    if name == "__name__":                         # type(e).__name__ in an error message is harmless, and models love it
        return False
    return (name.startswith(("_", "read_")) or name in BANNED_ATTR or name in HIDDEN
            or (name.startswith("to_") and name not in SAFE_TO))


def check(code):
    """A generated panel is read as a tree before it is ever run. A fence, not a sandbox."""
    tree = ast.parse(code)
    for n in ast.walk(tree):
        bad = set()
        if isinstance(n, ast.Import):
            bad = {a.name for a in n.names if a.name not in ALLOWED}
        elif isinstance(n, ast.ImportFrom):
            bad = {f"{n.module}.{a.name}" for a in n.names if n.level or n.module not in ALLOWED or unsafe(a.name) or a.name == "*"}
        elif isinstance(n, ast.Name) and (n.id in BANNED or n.id.startswith("__")):
            bad = {n.id}
        elif isinstance(n, ast.Attribute) and unsafe(n.attr):
            bad = {n.attr}
        elif isinstance(n, ast.Constant) and isinstance(n.value, str) and "__" in n.value:
            bad = {"a string with __ in it"}
        if bad:
            raise ValueError(f"not allowed in a panel: {', '.join(sorted(bad))}")
    if not any(isinstance(n, ast.FunctionDef) and n.name == "run" for n in tree.body):
        raise ValueError("no run() in the panel")


def plain(x):
    """numpy numbers and dates into plain ones, so the panel survives the trip through JSON."""
    if isinstance(x, dict):
        return {str(k): plain(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [plain(v) for v in x]
    if hasattr(x, "isoformat"):
        return x.isoformat()[:10]
    return x.item() if hasattr(x, "item") else x


def numbers(x):
    if isinstance(x, dict):
        for v in x.values():
            yield from numbers(v)
    elif isinstance(x, (list, tuple)):
        for v in x:
            yield from numbers(v)
    elif isinstance(x, (int, float)) and not isinstance(x, bool):
        yield x


def validate(p):
    """The panel that comes back must keep the contract, or it goes back to the model."""
    if not isinstance(p, dict) or p.get("type") not in TYPES:
        raise ValueError(f"return one of the 4 panel types, got {type(p).__name__} {p.get('type') if isinstance(p, dict) else ''}")
    for k in ("title", "source", "as_of"):
        if not isinstance(p.get(k), str) or not p[k].strip():
            raise ValueError(f'"{k}" is missing or empty, rule 2')
    kind, data = p["type"], p.get("data")
    if kind == "sheet":
        if not isinstance(p.get("sections"), list) or not p["sections"]:
            raise ValueError('a sheet needs "sections"')
        for sec in p["sections"]:
            rows, cols = sec.get("rows"), sec.get("cols")
            if not isinstance(rows, list) or not all(isinstance(r, list) for r in rows):
                raise ValueError('every section needs "rows", a list of lists')
            if len(rows) > 14:
                raise ValueError("a section has more than 14 rows, rule 8")
            if cols and any(len(r) != len(cols) for r in rows):
                raise ValueError("a row and its column names have different lengths")
        if not any(sec["rows"] for sec in p["sections"]):
            raise ValueError('an empty panel: return a "no data" row with the reason, rule 3')
    elif kind == "lines":
        if not isinstance(data, dict) or not data or not p.get("x") or any(len(v) != len(p["x"]) for v in data.values()):
            raise ValueError('lines need "x" and one value per x label in every line')
    else:
        if not isinstance(data, list) or not data or not all(isinstance(r, list) and len(r) == 2 for r in data):
            raise ValueError('"data" must be a list of [label, value] pairs, with at least one row')
        if len(data) > 14:
            raise ValueError(f"{len(data)} rows, rule 8 allows 14")
        if kind == "bars" and not all(isinstance(r[1], (int, float)) for r in data):
            raise ValueError("bars need a number in every row")
    if any(not math.isfinite(v) for v in numbers(p.get("sections") or data)):
        raise ValueError("NaN or infinity on the panel: show no data instead, rule 3")
    if re.search(r"\bnan\b|\binf\b", json.dumps(p.get("sections") or data), re.I):
        raise ValueError('the text "nan" or "inf" on the panel: show no data instead, rule 3')
    return p


def run_panel(path, args=(), limit=90):
    """Run a panel file in its own process. Returns the panel, or raises what went wrong."""
    keys = ("KEY", "TOKEN", "SECRET", "PASSWORD", "CHAT_ID")
    env = {k: v for k, v in os.environ.items() if not any(x in k.upper() for x in keys)}
    try:
        r = subprocess.run([sys.executable, str(Path(__file__).with_name("runner.py")), str(path), *map(str, args)],
                           capture_output=True, text=True, encoding="utf-8", timeout=limit, env=env,
                           cwd=str(Path(__file__).parent), stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        raise TimeoutError(f"the panel ran for more than {limit} s") from None
    try:
        out = json.loads(r.stdout)
    except ValueError:
        raise RuntimeError((r.stderr.strip().splitlines() or ["the panel crashed"])[-1]) from None
    if "error" in out:
        raise RuntimeError(out["error"])
    return out["panel"]


def clean(text):
    m = re.search(r"```\w*\n(.*?)```", text, re.S)          # models sometimes wrap the file in a fence anyway
    return (m.group(1) if m else text).strip() + "\n"


def name_of(code, taken):
    """The name on the first line, unless it would hide a command, a ticker or a panel you already have."""
    m = re.search(r"#\s*([A-Z]{3,8})\b", code.splitlines()[0])
    base = m.group(1) if m else "PANEL"
    used = {t.upper() for t in taken} | {f.stem.upper() for f in PANELS.glob("*.py")} | set(D.tickers_by_cik().values())
    return next(n for n in [base, *(f"{base}{i}" for i in range(2, 100))] if n not in used)


def write(text, taken, old=None):
    """The loop behind NEW and EDIT. Nothing is saved, and nothing old is touched, until a file passes every check."""
    if not text.strip():
        raise D.NoData("Say what you want to see, e.g. NEW every day NVDA fell more than 5% and what it did the week after")
    PANELS.mkdir(exist_ok=True)
    prompt = CONTRACT + text
    if old:
        prompt = CONTRACT + f"Change this panel: {text}\nKeep everything else and the NAME on the first line.\n\n{old.read_text(encoding='utf-8')}"
    start, err, tries, empty = time.time(), "", [], 0
    for attempt in range(1, 4):
        code = clean(ask(prompt + err, system="You write Python panels for a market terminal. Output code only."))
        draft = PANELS / "_draft.tmp"
        try:
            check(code)
            name = old.stem.upper() if old else name_of(code, taken)
            lines = [x for x in code.splitlines() if not x.startswith("# asked: ")]
            asked = [x for x in old.read_text(encoding="utf-8").splitlines() if x.startswith("# asked: ")] if old else []
            draft.write_text("\n".join([f"# {name}", *asked, f"# asked: {' '.join(text.split())}", *lines[1:]]) + "\n", encoding="utf-8")
            out = run_panel(draft)
            if out["type"] == "table" and str(out["data"][0][0]).lower() == "no data":
                empty += 1
                if empty == 2:                         # it looked twice, so believe it, and don't keep a dead command
                    raise D.NoData(f"The data for this isn't in the terminal: {out['data'][0][1]}. Nothing was saved")
                raise ValueError(f"the panel is empty: {out['data'][0][1]}. If the door has this data, get it. "
                                 "If it doesn't, return the same panel again")
            if old:
                old.replace(old.with_suffix(".py.bak"))      # the version before the edit stays next to it
            path = draft.replace(PANELS / f"{name.lower()}.py")
            return dict(out, name=name, code=path.read_text(encoding="utf-8"), ask=text,
                        attempts=attempt, seconds=round(time.time() - start, 1), errors=tries)
        except D.NoData:
            raise
        except Exception as e:
            tries.append(f"{type(e).__name__}: {e}")
            err = (f"\n\nYour last file:\n{code}\nIt failed with: {type(e).__name__}: {e}\n"
                   f"Send the whole corrected file.")
        finally:
            draft.unlink(missing_ok=True)
    raise RuntimeError("3 attempts failed: " + " | ".join(tries))


def NEW(text, taken=()):
    return write(text, taken)


def EDIT(name, text, taken=()):
    path = PANELS / f"{name.lower()}.py"
    if not name.isalnum() or not path.exists():
        raise D.NoData(f"{name}: no such panel. EDIT changes panels written by NEW, HELP lists them")
    return write(text, taken, old=path)


def DELETE(name):
    path = PANELS / f"{name.lower()}.py"
    if not name.isalnum() or not path.exists():
        raise D.NoData(f"{name}: no such panel. DELETE removes panels written by NEW, HELP lists them")
    path.replace(path.with_suffix(".py.bak"))
    return {"type": "table", "title": f"DELETED  {name.upper()}", "source": "this terminal", "as_of": D.stamp(),
            "data": [["kept as", f"panels/{name.lower()}.py.bak"], ["to bring it back", "rename the file to .py"]]}
