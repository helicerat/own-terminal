# DROPWEEK
# asked: show me every day NVDA fell more than 5% and what it did the week after
# asked: add how much it moved 20 trading days later
import statistics

import numpy as np
import pandas as pd

RANGES = ("1mo", "3mo", "6mo", "1y", "2y", "5y", "10y", "max")
MAX_ROWS = 14
MAX_TITLE = 60
LATER = 20


def _day(ts):
    try:
        return pd.Timestamp(ts).strftime("%Y-%m-%d")
    except Exception:
        return str(ts)[:10]


def _pct(x):
    return f"{x * 100:+.1f}%"


def _dated(event, key):
    return f"{_pct(event[key])} ({event['date']})"


def _no_data(title, source, as_of, reason):
    return {"type": "table", "title": title[:MAX_TITLE], "source": source, "as_of": as_of,
            "data": [["no data", reason]]}


def run(api, *args):
    symbol, threshold, rng, horizon = "NVDA", 5.0, "5y", 5
    bad = None
    try:
        if len(args) > 0 and str(args[0]).strip():
            symbol = str(args[0]).strip().upper()
        if len(args) > 1 and str(args[1]).strip():
            threshold = abs(float(str(args[1]).strip().rstrip("%")))
        if len(args) > 2 and str(args[2]).strip():
            rng = str(args[2]).strip().lower()
        if len(args) > 3 and str(args[3]).strip():
            horizon = int(float(str(args[3]).strip()))
    except (TypeError, ValueError) as e:
        bad = f"could not read arguments {list(args)}: {e}"
    if bad is None and threshold <= 0:
        bad = "threshold must be above 0"
    if bad is None and rng not in RANGES:
        bad = f"range must be one of {', '.join(RANGES)}"
    if bad is None and not 1 <= horizon <= 60:
        bad = "days after must be between 1 and 60"

    thr = f"{threshold:g}%"
    span = "week" if horizon == 5 else f"{horizon} trading days"
    later_span = f"{LATER} trading days"
    short = "week" if horizon == 5 else f"{horizon} days"
    windows = short if horizon == LATER else f"{short} and {LATER} days"
    title = f"{symbol}: days down over {thr}, {windows} after"
    call = f"api.bars({symbol}, rng={rng}, interval=1d)"

    try:
        now = str(api.now())
    except Exception:
        now = ""

    if bad is not None:
        return _no_data(title, call, now, bad)

    try:
        df = api.bars(symbol, rng=rng, interval="1d")
    except Exception as e:
        return _no_data(title, call, now, f"bars call failed: {e}")
    if df is None or len(df) == 0:
        return _no_data(title, call, now, f"no daily bars returned for {symbol}")
    for col in ("close", "adjclose"):
        if col not in df.columns:
            return _no_data(title, call, now, f"bars have no {col} column")

    attrs = dict(df.attrs)
    name = attrs.get("name")
    label = f"{name} ({symbol})" if name else symbol
    source = (f"{attrs.get('source') or 'api.bars'}: {label} daily bars, {rng}; "
              f"returns close to close on adjclose, price level from close")

    px = df[["close", "adjclose"]].apply(pd.to_numeric, errors="coerce").dropna()
    px = px[(px["close"] > 0) & (px["adjclose"] > 0)]
    px = px[~px.index.duplicated(keep="last")].sort_index()
    if len(px) < horizon + 2:
        return _no_data(title, source, now,
                        f"only {len(px)} usable daily bars, need at least {horizon + 2}")

    last_used = px.index[-1]
    as_of = _day(last_used)
    if attrs.get("as_of") and last_used == df.index.max():
        as_of = str(attrs["as_of"])

    adj = px["adjclose"].to_numpy(dtype=float)
    close = px["close"].to_numpy(dtype=float)
    dates = px.index
    n_bars = len(adj)

    ret = np.full(n_bars, np.nan)
    ret[1:] = adj[1:] / adj[:-1] - 1.0
    cut = -threshold / 100.0

    events = []
    prev_i = None
    for i in range(1, n_bars):
        if not ret[i] < cut:
            continue
        after = n_bars - 1 - i
        ev = {
            "date": _day(dates[i]),
            "close": float(close[i]),
            "drop": float(ret[i]),
            "after": after,
            "complete": after >= horizon,
            "overlap": prev_i is not None and i - prev_i <= horizon,
            "next": float(adj[i + 1] / adj[i] - 1.0) if after >= 1 else None,
            "later_complete": after >= LATER,
            "later_overlap": prev_i is not None and i - prev_i <= LATER,
        }
        if ev["complete"]:
            ev["week"] = float(adj[i + horizon] / adj[i] - 1.0)
            ev["worst"] = float(adj[i + 1:i + horizon + 1].min() / adj[i] - 1.0)
        if ev["later_complete"]:
            ev["later"] = float(adj[i + LATER] / adj[i] - 1.0)
        events.append(ev)
        prev_i = i

    period = f"{_day(dates[0])} to {_day(dates[-1])}"
    days_checked = n_bars - 1

    if not events:
        return {
            "type": "table",
            "title": f"{title}, {rng}"[:MAX_TITLE],
            "source": source,
            "as_of": as_of,
            "data": [
                ["period", period],
                ["trading days checked", str(days_checked)],
                [f"days down more than {thr}", "0"],
            ],
        }

    done = [e for e in events if e["complete"]]
    left = [e for e in events if not e["complete"]]
    m = len(done)

    later_done = [e for e in events if e["later_complete"]]
    later_left = [e for e in events if not e["later_complete"]]
    later_m = len(later_done)

    fwd = adj[horizon:] / adj[:n_bars - horizon] - 1.0
    base_n = len(fwd)
    base_up = int((fwd > 0).sum())

    if n_bars > LATER:
        later_fwd = adj[LATER:] / adj[:n_bars - LATER] - 1.0
    else:
        later_fwd = np.array([])
    later_base_n = len(later_fwd)
    later_base_up = int((later_fwd > 0).sum())

    def stat(fn, count=m):
        return fn() if count else "none complete yet"

    left_txt = str(len(left))
    if left:
        left_txt += " (" + ", ".join(e["date"] for e in left) + ")"

    later_left_txt = str(len(later_left))
    if later_left:
        later_left_txt += f" (every drop since {later_left[0]['date']})"

    summary = [
        ["period", period, days_checked],
        [f"days down more than {thr}", str(len(events)), ""],
        [f"left out, {span} not over yet", left_txt, ""],
        ["avg drop on the day", _pct(statistics.mean(e["drop"] for e in events)), len(events)],
        ["avg next day", stat(lambda: _pct(statistics.mean(e["next"] for e in done))), m],
        [f"avg {span} after", stat(lambda: _pct(statistics.mean(e["week"] for e in done))), m],
        [f"median {span} after", stat(lambda: _pct(statistics.median(e["week"] for e in done))), m],
        [f"higher a {span} later", stat(lambda: f"{sum(1 for e in done if e['week'] > 0)} of {m}"), m],
        [f"avg worst close within the {span}",
         stat(lambda: _pct(statistics.mean(e["worst"] for e in done))), m],
        [f"best {span} after",
         stat(lambda: _dated(max(done, key=lambda e: e["week"]), "week")), m],
        [f"worst {span} after",
         stat(lambda: _dated(min(done, key=lambda e: e["week"]), "week")), m],
        [f"drops inside an earlier drop's {span}",
         stat(lambda: f"{sum(1 for e in done if e['overlap'])} of {m}"), m],
        [f"any {horizon}-day stretch, avg", _pct(float(np.mean(fwd))), base_n],
        [f"any {horizon}-day stretch, higher", f"{base_up} of {base_n}", base_n],
    ]

    later_summary = [
        [f"left out, {later_span} not over yet", later_left_txt, ""],
        [f"avg {later_span} later",
         stat(lambda: _pct(statistics.mean(e["later"] for e in later_done)), later_m), later_m],
        [f"median {later_span} later",
         stat(lambda: _pct(statistics.median(e["later"] for e in later_done)), later_m), later_m],
        [f"higher {later_span} later",
         stat(lambda: f"{sum(1 for e in later_done if e['later'] > 0)} of {later_m}", later_m), later_m],
        [f"best {later_span} later",
         stat(lambda: _dated(max(later_done, key=lambda e: e["later"]), "later"), later_m), later_m],
        [f"worst {later_span} later",
         stat(lambda: _dated(min(later_done, key=lambda e: e["later"]), "later"), later_m), later_m],
        [f"drops inside an earlier drop's {later_span}",
         stat(lambda: f"{sum(1 for e in later_done if e['later_overlap'])} of {later_m}", later_m), later_m],
        [f"any {LATER}-day stretch, avg",
         stat(lambda: _pct(float(np.mean(later_fwd))), later_base_n), later_base_n],
        [f"any {LATER}-day stretch, higher",
         stat(lambda: f"{later_base_up} of {later_base_n}", later_base_n), later_base_n],
    ]

    currency = attrs.get("currency") or ""
    cols = ["date", f"close {currency}".strip(), "day", "next day",
            f"{span} after", f"worst close in {span}", f"{later_span} later"]

    ordered = list(reversed(events))
    sections = [
        {"title": f"Summary, {len(left)} recent drops left out of the stats",
         "cols": ["measure", "value", "n"], "rows": summary},
        {"title": f"{later_span} later, {len(later_left)} recent drops left out",
         "cols": ["measure", "value", "n"], "rows": later_summary},
    ]
    total = len(ordered)
    for k in range(0, total, MAX_ROWS):
        chunk = ordered[k:k + MAX_ROWS]
        rows = []
        for e in chunk:
            nxt = _pct(e["next"]) if e["next"] is not None else "open"
            if e["later_complete"]:
                later_cell = _pct(e["later"])
            else:
                later_cell = f"open, {e['after']} of {LATER} days"
            if e["complete"]:
                rows.append([e["date"], f"{e['close']:,.2f}", _pct(e["drop"]), nxt,
                             _pct(e["week"]), _pct(e["worst"]), later_cell])
            else:
                rows.append([e["date"], f"{e['close']:,.2f}", _pct(e["drop"]), nxt,
                             f"open, {e['after']} of {horizon} days", "open", later_cell])
        sections.append({
            "title": f"Drops {k + 1}-{k + len(chunk)} of {total}, newest first",
            "cols": cols,
            "rows": rows,
        })

    return {
        "type": "sheet",
        "title": f"{title}, {rng}"[:MAX_TITLE],
        "source": source,
        "as_of": as_of,
        "sections": sections,
    }
