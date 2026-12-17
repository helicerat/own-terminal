# FEDDAY
# asked: how QQQ moved on every Fed decision day in the last 2 years
# asked: put the comparison with other days first
import math

import pandas as pd

NY = "America/New_York"
MAX_ROWS = 14
FIELDS = ["open", "high", "low", "close", "adjclose"]


def _pct(x, sign=True):
    v = round(float(x) * 100, 2)
    if v == 0:
        return "0.00%"
    return f"{v:+.2f}%" if sign else f"{v:.2f}%"


def _no_data(api, title, reason):
    return {
        "type": "table",
        "title": title,
        "source": "daily price bars, FOMC calendar",
        "as_of": str(api.now()),
        "data": [["no data", str(reason)[:160]]],
    }


def _session_day(stamp):
    # Bars are stamped in UTC. A stamp at exactly midnight is a plain date label,
    # anything else is a moment in time and is moved to New York first.
    ts = pd.Timestamp(stamp)
    if ts.tzinfo is None:
        ts = ts.tz_localize("UTC")
    if ts.hour == 0 and ts.minute == 0 and ts.second == 0:
        return ts.date()
    return ts.tz_convert(NY).date()


def _stats(moves):
    n = len(moves)
    if n == 0:
        return ["0"] + ["no days"] * 6
    up = int((moves > 0).sum())
    return [
        str(n),
        f"{_pct(moves.mean())} (n={n})",
        f"{_pct(moves.median())} (n={n})",
        f"{_pct(moves.abs().mean(), sign=False)} (n={n})",
        f"{up / n * 100:.0f}% ({up} of {n})",
        f"{_pct(moves.max())} on {moves.idxmax()}",
        f"{_pct(moves.min())} on {moves.idxmin()}",
    ]


def run(api, symbol="QQQ", years=2):
    sym = str(symbol or "QQQ").strip().upper()
    try:
        years = int(float(years))
    except (TypeError, ValueError, OverflowError):
        years = 0
    unit = "year" if years == 1 else "years"
    title = f"{sym} on Fed decision days, last {years} {unit}"[:60]
    if not 1 <= years <= 9:
        return _no_data(api, f"{sym} on Fed decision days"[:60],
                        "years must be a whole number from 1 to 9")

    # Ask for more history than the window, so the first event has a prior close.
    rng = "5y" if years <= 4 else "10y"
    try:
        df = api.bars(sym, rng=rng, interval="1d")
    except Exception as e:
        return _no_data(api, title, f"price call failed: {e}")
    if df is None or len(df) < 2:
        return _no_data(api, title, f"no daily bars for {sym}")
    absent = [c for c in FIELDS if c not in df.columns]
    if absent:
        return _no_data(api, title, f"bars have no column: {', '.join(absent)}")

    try:
        fed = sorted({pd.Timestamp(d).date() for d in api.fomc()})
    except Exception as e:
        return _no_data(api, title, f"FOMC calendar call failed: {e}")
    if not fed:
        return _no_data(api, title, "FOMC calendar is empty")

    attrs = dict(df.attrs)
    df = df.sort_index()
    f = df[FIELDS].astype(float)
    f.index = [_session_day(t) for t in df.index]
    f = f[~f.index.duplicated(keep="last")]

    # Today's bar counts only after the 16:00 New York close, plus 15 minutes
    # for the closing print to arrive.
    now = pd.Timestamp.now(tz=NY)
    today = now.date()
    after_close = now.hour * 60 + now.minute >= 16 * 60 + 15
    forming = f.index[-1] >= today and not after_close
    if forming:
        f = f.iloc[:-1]

    # Returns use adjclose; same-day measures use the split-adjusted prices.
    f = f.assign(
        move=f["adjclose"] / f["adjclose"].shift(1) - 1,
        intraday=f["close"] / f["open"] - 1,
        span=(f["high"] - f["low"]) / f["close"].shift(1),
    ).dropna()
    if f.empty:
        return _no_data(api, title, f"not enough finished sessions for {sym}")
    last_done = f.index[-1]

    asked = (pd.Timestamp(today) - pd.DateOffset(years=years)).date()
    start = max(asked, fed[0], f.index[0])
    f = f[[d >= start for d in f.index]]
    if f.empty:
        return _no_data(api, title, f"no finished sessions since {start}")

    sessions = set(f.index)
    due = [d for d in fed if start <= d <= today]
    pending = [d for d in due if d > last_done]
    missing = [d for d in due if d <= last_done and d not in sessions]
    used = {d for d in due if d in sessions}
    if not used:
        return _no_data(api, title,
                        f"no finished Fed decision day from {start} to {last_done}")

    is_fed = [d in used for d in f.index]
    events = f[is_fed].iloc[::-1]
    others = f[[not flag for flag in is_fed]]

    # The comparison with all other days comes first.
    labels = [
        "Days counted",
        "Average day move",
        "Median day move",
        "Average size, up or down",
        "Closed higher",
        "Best day",
        "Worst day",
    ]
    summary = [
        [label, a, b]
        for label, a, b in zip(labels, _stats(events["move"]), _stats(others["move"]))
    ]
    summary.append([
        "Left out, session not finished",
        str(len(pending)),
        "1" if forming and today not in pending else "0",
    ])
    if missing:
        summary.append(["Left out, price missing", str(len(missing)), "-"])
    if start > asked:
        summary.append(["Shorter than asked", f"data starts {start}", f"data starts {start}"])
    sections = [{
        "title": f"Fed days against all other days, {start} to {last_done}",
        "cols": ["Measure", "Fed days", "Other days"],
        "rows": summary,
    }]

    # One row per decision day, newest first, split evenly to fit the row limit.
    currency = attrs.get("currency")
    close_col = f"Close, {currency}" if currency else "Close"
    n = len(events)
    size = math.ceil(n / math.ceil(n / MAX_ROWS))
    for i in range(0, n, size):
        part = events.iloc[i:i + size]
        sections.append({
            "title": f"Decision days {part.index[-1]} to {part.index[0]} (n={len(part)})",
            "cols": ["Decision day", close_col, "Day move, close to close",
                     "Open to close", "High-low range"],
            "rows": [
                [
                    str(day),
                    f"{row['close']:,.2f}",
                    _pct(row["move"]),
                    _pct(row["intraday"]),
                    _pct(row["span"], sign=False),
                ]
                for day, row in part.iterrows()
            ],
        })

    price_source = attrs.get("source") or "api.bars"
    return {
        "type": "sheet",
        "title": title,
        "source": f"{price_source}, {sym} daily bars; FOMC calendar",
        "as_of": f"{last_done} close",
        "sections": sections,
    }
