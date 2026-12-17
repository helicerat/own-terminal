# EARNMOVE
# asked: TSLA: the move options price for the next earnings, next to the moves after the last 8 earnings
# The move options price for the next earnings, next to the moves after the last reports.
import math
import statistics

import numpy as np
import pandas as pd


def _day(value):
    stamp = pd.Timestamp(value)
    if stamp.tz is not None:
        stamp = stamp.tz_convert("America/New_York").tz_localize(None)
    return stamp.normalize()


def _weekdays(start, end):
    # sessions after start, up to and including end; market holidays are not removed
    return int(np.busday_count(start.date(), end.date()))


def _num(value):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _quote(row, kind):
    if kind == "last trade":
        last = _num(row.get("lastPrice"))
        return last if last and last > 0 else None
    bid, ask = _num(row.get("bid")), _num(row.get("ask"))
    if bid and ask and 0 < bid <= ask:
        return (bid + ask) / 2
    return None


def _straddle(api, symbol, expiry, today):
    # call + put at the strike closest to the share price, as a share of that price
    day, raw = expiry
    chain = api.options(symbol, raw)
    spot = _num(chain.get("price"))
    if not spot or spot <= 0:
        return None
    calls = {_num(row.get("strike")): row for row in chain.get("calls") or []}
    puts = {_num(row.get("strike")): row for row in chain.get("puts") or []}
    strikes = sorted((k for k in calls if k and k in puts), key=lambda k: abs(k - spot))[:3]
    for kind in ("bid/ask mid", "last trade"):
        for strike in strikes:
            call, put = _quote(calls[strike], kind), _quote(puts[strike], kind)
            if call and put:
                return {"day": day, "left": _weekdays(today, day), "spot": spot, "strike": strike,
                        "call": call, "put": put, "kind": kind, "size": (call + put) / spot,
                        "as_of": chain.get("as_of"), "source": chain.get("source")}
    return None


def _no_data(api, symbol, reason):
    return {"type": "table", "title": f"{symbol}: earnings move in options vs past moves",
            "source": "options, daily bars, earnings dates", "as_of": str(api.now()),
            "data": [["no data", str(reason)[:120]]]}


def _panel(api, symbol, count):
    df = api.bars(symbol, rng="5y", interval="1d")
    if df is None or len(df) < 2:
        return _no_data(api, symbol, "daily bars are missing or too short")
    info = dict(df.attrs)
    df = df.dropna(subset=["close", "adjclose"]).sort_index()
    # a US session starts and ends on the same UTC date, so the UTC date is the session date
    df = df[~df.index.normalize().duplicated(keep="last")]
    if len(df) < 2:
        return _no_data(api, symbol, "daily bars are missing or too short")
    days = df.index.normalize()
    today = days[-1]

    upcoming = api.next_earnings(symbol)
    if not upcoming:
        return _no_data(api, symbol, "no date for the next earnings")
    report = _day(upcoming["date"])
    if report < today:
        return _no_data(api, symbol, f"the next earnings date on file, {report.date()}, has passed")

    # An expiry after the report date always holds the reaction, one before it never does.
    # An expiry on the date itself depends on the hour of the release, so it is not used.
    expiries = sorted(((_day(e), e) for e in api.options(symbol).get("expiries") or []), key=lambda x: x[0])
    after = [x for x in expiries if x[0] > report]
    if not after:
        return _no_data(api, symbol, f"no listed expiry after the earnings on {report.date()}")
    before = [x for x in expiries if x[0] < report and _weekdays(today, x[0]) >= 3]
    later = [x for x in after if _weekdays(after[0][0], x[0]) >= 5]

    target = _straddle(api, symbol, after[0], today)
    if target is None:
        return _no_data(api, symbol, f"no usable call and put quotes for expiry {after[0][0].date()}")
    other = _straddle(api, symbol, before[-1], today) if before else None
    if other is None and later:
        other = _straddle(api, symbol, later[0], today)

    # The straddle also pays for the normal days until expiry. Squared moves add up over days,
    # so the second expiry gives the normal day, and what is left over is the earnings session.
    normal = None
    if other is not None:
        if other["day"] < report:
            normal = other["size"] ** 2 / other["left"]
        else:
            normal = (other["size"] ** 2 - target["size"] ** 2) / (other["left"] - target["left"])
    priced = None
    if normal is not None and normal >= 0:
        rest = target["size"] ** 2 - normal * (target["left"] - 1)
        if rest > 0:
            priced = math.sqrt(rest)

    # Past moves: last close before the release to the close of the first session that can react.
    # The newest bar may still be forming, so a reaction that falls on it is left out and counted.
    close, adjusted = df["close"].tolist(), df["adjclose"].tolist()
    past, left_out = [], 0
    for event in api.earnings(symbol) or []:
        day = _day(event["date"])
        if day >= report:
            continue
        side = "right" if event["when"] == "after close" else "left"
        pos = int(days.searchsorted(day, side=side))
        if pos >= len(days) - 1:
            left_out += 1
            continue
        if pos < 1:
            break
        past.append({"day": day, "when": event["when"], "before": close[pos - 1], "after": close[pos],
                     "move": adjusted[pos] / adjusted[pos - 1] - 1})
        if len(past) == count:
            break
    if not past:
        return _no_data(api, symbol, "no past earnings with a full session after them")

    n = len(past)
    moves = [p["move"] for p in past]
    sizes = [abs(m) for m in moves]

    if priced is None:
        reason = "no second expiry to compare" if other is None else "earnings not separable"
        summary = [["Priced for the next earnings alone", "no data", reason]]
    else:
        summary = [["Priced for the next earnings alone", f"{priced:.1%}", "2 straddles"],
                   ["Priced for a normal weekday", f"{math.sqrt(normal):.1%}", "2 straddles"]]
    summary.append(["Average size of past earnings moves", f"{statistics.mean(sizes):.1%}", f"n={n}"])
    summary.append(["Median size of past earnings moves", f"{statistics.median(sizes):.1%}", f"n={n}"])
    if priced is not None:
        larger = sum(1 for s in sizes if s > priced)
        summary.append(["Past moves larger than priced now", f"{larger} of {n}", f"n={n}"])
    summary.append(["Range of past moves", f"{min(moves):+.1%} to {max(moves):+.1%}", f"n={n}"])
    summary.append(["Recent earnings left out", str(left_out), "session after not complete"])

    legs = sorted([target] + ([other] if other else []), key=lambda leg: leg["day"])
    quotes = [
        ["Covers the earnings"] + ["yes" if leg["day"] > report else "no" for leg in legs],
        ["Weekdays left"] + [str(leg["left"]) for leg in legs],
        ["Share price"] + [f"{leg['spot']:,.2f}" for leg in legs],
        ["Strike"] + [f"{leg['strike']:,.2f}" for leg in legs],
        ["Call + put"] + [f"{leg['call']:,.2f} + {leg['put']:,.2f}" for leg in legs],
        ["Quotes used"] + [leg["kind"] for leg in legs],
        ["Call + put, share of price"] + [f"{leg['size']:.1%}" for leg in legs],
    ]

    history_cols = ["report", "released", "close before", "close after", "move"]
    history = [[str(p["day"].date()), str(p["when"]), f"{p['before']:,.2f}", f"{p['after']:,.2f}",
                f"{p['move']:+.1%}"] for p in past]
    if priced is not None:
        history_cols.append("vs priced now")
        for row, size in zip(history, sizes):
            row.append("larger" if size > priced else "smaller")

    status = "estimated date" if upcoming.get("estimate") else "confirmed date"
    currency = info.get("currency")
    unit = f", closes in {currency}" if currency else ""
    sources = [str(s) for s in (target["source"], info.get("source")) if s] + ["earnings dates"]
    return {
        "type": "sheet",
        "title": f"{symbol}: earnings move in options vs the last {n}",
        "source": ", ".join(dict.fromkeys(sources)),
        "as_of": str(target["as_of"] or info.get("as_of") or today.date()),
        "sections": [
            {"title": f"Next earnings {report.date()}, {status}",
             "cols": ["measure", "value", "based on"], "rows": summary},
            {"title": f"Moves after the last {n} earnings{unit}",
             "cols": history_cols, "rows": history},
            {"title": "The straddles behind the priced move",
             "cols": ["at the money"] + [f"expiry {leg['day'].date()}" for leg in legs], "rows": quotes},
        ],
    }


def run(api, symbol="TSLA", count=8):
    symbol = str(symbol).strip().upper()
    try:
        return _panel(api, symbol, max(1, min(14, int(count))))
    except Exception as err:
        return _no_data(api, symbol, f"{type(err).__name__}: {err}")
