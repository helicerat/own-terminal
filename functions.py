"""Built-in functions, named the way a Bloomberg user already types them.

Every function returns one panel: a dict with type, title, source, as_of and the data.
"""
import math
from concurrent.futures import ThreadPoolExecutor

import numpy as np
import pandas as pd

import data as D


def panel(kind, title, source, as_of, **body):
    return {"type": kind, "title": title, "source": source, "as_of": as_of, **body}


def money(x):
    if x is None or (isinstance(x, float) and not math.isfinite(x)):
        return "n/a"
    a = abs(x)
    for div, unit in ((1e12, "T"), (1e9, "B"), (1e6, "M"), (1e3, "K")):
        if a >= div:
            return f"{x / div:,.1f}{unit}"
    return f"{x:,.0f}"


# --------------------------------------------------------------------- GP
def levels(d):
    """Where the last 120 days of volume sat: most traded price and the 70% value area."""
    d = d.tail(120)
    lo, hi, n = d.low.min(), d.high.max(), 46
    edges, vol = np.linspace(lo, hi, n + 1), np.zeros(n)
    for _, x in d.iterrows():
        a, b = np.searchsorted(edges, [x.low, x.high])
        a, b = max(a - 1, 0), min(max(b, a), n)
        vol[a:b] += x.volume / max(b - a, 1)
    poc = int(vol.argmax())
    a = b = poc
    while vol[a:b + 1].sum() < .7 * vol.sum():
        up, dn = (vol[b + 1] if b + 1 < n else -1), (vol[a - 1] if a else -1)
        a, b = (a, b + 1) if up >= dn else (a - 1, b)
    mid = (edges[:-1] + edges[1:]) / 2
    return {"price": [round(float(x), 2) for x in mid], "vol": [float(x) for x in vol], "poc": round(float(mid[poc]), 2),
            "va": [round(float(edges[a]), 2), round(float(edges[b + 1]), 2)]}


def name_line(sym):
    """NVDA US Equity for a stock, the bare symbol for an index, a coin or a future."""
    return f"{sym} US Equity" if sym.replace("-", "").isalpha() and not sym.endswith("-USD") else sym


RANGES = ("1mo", "3mo", "6mo", "1y", "2y", "5y", "10y", "max")


def GP(sym, rng="1y"):
    """Price chart with volume, 50 and 200 day averages. NVDA GP 5y"""
    rng = rng.lower()
    if rng not in RANGES:
        raise D.NoData(f"GP takes 1 ticker and a range: {' '.join(RANGES)}. To compare tickers, type COMP NVDA AMD")
    sym = D.ticker(sym)
    d = D.bars(sym, {"1mo": "2y", "3mo": "2y", "6mo": "2y", "1y": "2y", "2y": "5y", "5y": "10y"}.get(rng, "max"))
    ma50, ma200 = d.close.rolling(50).mean(), d.close.rolling(200).mean()
    back = {"1mo": 1, "3mo": 3, "6mo": 6, "1y": 12, "2y": 24, "5y": 60, "10y": 120}.get(rng)
    since = d.index[-1] - pd.DateOffset(months=back) if back else d.index[0]
    day = lambda i: i.strftime("%Y-%m-%d")
    tail = d[d.index >= since]
    line = lambda m: [[day(i), round(v, 4)] for i, v in m[m.index >= since].dropna().items()]
    return panel("candles", f"{name_line(sym)}  GP  {rng}", d.attrs["source"], d.attrs["as_of"],
                 name=d.attrs["name"], price=d.attrs["price"], currency=d.attrs["currency"],
                 data=[{"time": day(i), "open": r.open, "high": r.high, "low": r.low, "close": r.close, "volume": r.volume}
                       for i, r in tail.iterrows()],
                 ma={"50d": line(ma50), "200d": line(ma200)},
                 levels=levels(d) if d.volume.tail(120).sum() > 0 and len(tail) > 60 else None)   # currencies have no volume


def GIP(sym, interval="5m"):
    """Intraday chart, the last 5 sessions in 5 minute bars. NVDA GIP 15m"""
    if interval not in ("5m", "15m", "30m", "60m"):
        raise D.NoData("GIP bars: 5m 15m 30m 60m")
    sym = D.ticker(sym)
    d = D.bars(sym, "5d", interval)
    ny = pd.to_datetime(d.index, utc=True).tz_convert("America/New_York").tz_localize(None)     # the chart shows New York time
    sec = [int((t - pd.Timestamp(0)).total_seconds()) for t in ny]
    d["day"] = ny.normalize()
    typical = (d.high + d.low + d.close) / 3 * d.volume
    vwap = typical.groupby(d.day).cumsum() / d.volume.groupby(d.day).cumsum().replace(0, np.nan)
    return panel("candles", f"{name_line(sym)}  GIP  {interval}", d.attrs["source"], d.attrs["as_of"], intraday=True,
                 name=d.attrs["name"], price=d.attrs["price"], currency=d.attrs["currency"],
                 data=[{"time": t, "open": r.open, "high": r.high, "low": r.low, "close": r.close, "volume": r.volume}
                       for t, (_, r) in zip(sec, d.iterrows())],
                 ma={"VWAP": [[t, round(v, 4)] for t, v in zip(sec, vwap) if v == v]}, levels=None)


def COMP(*syms):
    """Several tickers on one chart, all starting at 0%. COMP NVDA AMD SPY"""
    if len(syms) < 2:
        raise D.NoData("COMP needs 2 to 6 tickers, e.g. COMP NVDA AMD SPY")
    syms = [D.ticker(x) for x in syms[:6]]
    px = pd.DataFrame({x: D.bars(x).adjclose.groupby(lambda i: i.date()).last() for x in syms}).dropna()
    pct = (px / px.iloc[0] - 1) * 100
    return panel("lines", "COMP  " + "  ".join(f"{x} {pct[x].iloc[-1]:+.1f}%" for x in syms),
                 "Yahoo Finance, dividends included", str(px.index[-1]), unit="%",
                 x=[d.strftime("%b %d %y") for d in px.index], data={x: [round(v, 2) for v in pct[x]] for x in syms})


# -------------------------------------------------------------------- DES
def pe(sym, f=None):
    """Price divided by the last 4 quarters of diluted EPS, from the filings. (value, text) or (None, reason)."""
    try:
        f = f or D.facts(sym)
        t, sp = D.ttm(f, ("EarningsPerShareDiluted",), "USD/shares"), D.splits(sym)
        if not t:
            return None, "no EPS for the last 4 quarters"
        eps = t[0] / math.prod([k for day, k in sp if day > t[1]])
        if eps <= 0:
            return None, f"loss of {abs(eps):.2f} a share, 4 quarters to {t[1]}"
        v = D.bars(sym).attrs["price"] / eps
        return v, f"{v:.1f} on EPS {eps:.2f}, 4 quarters to {t[1]}"
    except D.NoData as e:
        return None, str(e)


def DES(sym):
    """Company page: size, P/E, next earnings, latest filings."""
    sym = D.ticker(sym)
    p, d, y = D.profile(sym), D.bars(sym, "1y"), D.summary(sym)
    recent = p["filings"]["recent"]
    kinds = ("10-K", "10-Q", "8-K", "DEF 14A", "20-F", "40-F", "6-K")
    filings = [[f, day] for f, day in zip(recent["form"], recent["filingDate"]) if f in kinds][:6]
    chg, fy = d.close.iloc[-1] / d.close.iloc[0] - 1, p.get("fiscalYearEnd") or ""
    nxt = f"{y['next_earnings']}{', estimate' if y['estimate'] else ''}" if y.get("next_earnings") else "n/a"
    about = [["name", p.get("name", "")], ["tickers", ", ".join(p.get("tickers", [])[:4])],
             ["exchange", ", ".join(dict.fromkeys(x for x in p.get("exchanges", []) if x))], ["industry", p.get("sicDescription") or "n/a"],
             ["fiscal year ends", f"{fy[:2]}/{fy[2:]}" if len(fy) == 4 else "n/a"], ["SEC number (CIK)", D.cik(sym)]]
    price = [["last price", f"{d.attrs['price']:,.2f} {d.attrs['currency']}"], ["market cap", money(y.get("market_cap"))],
             ["P/E", pe(sym)[1]], ["next earnings", nxt], ["1 year", f"{chg:+.1%}"],
             ["52 week range", f"{d.low.min():,.2f} to {d.high.max():,.2f}"]]
    return panel("sheet", f"{name_line(sym)}  DES", "SEC EDGAR + Yahoo Finance", d.attrs["as_of"],
                 price=d.attrs["price"], market_cap=y.get("market_cap"), next_earnings=y.get("next_earnings"),
                 sections=[{"title": "COMPANY", "rows": about}, {"title": "PRICE", "rows": price},
                           {"title": "LATEST FILINGS", "cols": ["form", "filed"], "rows": filings}])


# --------------------------------------------------------------------- FA
LINES = [("Revenue", D.REVENUE_TAGS, "USD", "flow"),
         ("Gross profit", ("GrossProfit",), "USD", "flow"),
         ("Net income", ("NetIncomeLoss",), "USD", "flow"),
         ("EPS, diluted", ("EarningsPerShareDiluted",), "USD/shares", "flow"),
         ("Operating cash flow", ("NetCashProvidedByUsedInOperatingActivities",), "USD", "flow"),
         ("Cash", ("CashAndCashEquivalentsAtCarryingValue",), "USD", "stock"),
         ("Long-term debt", ("LongTermDebtNoncurrent", "LongTermDebt"), "USD", "stock")]


def FA(sym, years=5):
    """Financials from the 10-Ks, plus the last 4 quarters. A year that changed after it was filed gets a mark."""
    sym = D.ticker(sym)
    f, sp = D.facts(sym), D.splits(sym)
    years = max(1, min(int(years), 12))
    now, latest, notes, table, ends, raw = {}, [], [], {}, None, {}
    for label, tags, unit, kind in LINES:
        df = D.annual(f, tags, unit) if kind == "flow" else D.instant(f, tags, unit)
        if df.empty:
            continue
        per_share = unit == "USD/shares"
        show = (lambda x: f"{x:,.2f}") if per_share else money
        t = D.ttm(f, tags, unit) if kind == "flow" else None
        if t:
            now[label] = (t[0] / (math.prod([k for day, k in sp if day > t[1]]) if per_share else 1), t[1])
        adj = D.adjust_splits(df, sp) if per_share else df
        if ends is None:
            if label != "Revenue":
                break
            ends = list(df.index[-years:])
        vals = {}
        for end in [e for e in ends if e in df.index]:
            v, txt = adj.latest[end], show(adj.latest[end])
            if kind == "flow" and df["first"][end]:
                moved = show(adj["first"][end]) != show(v) and abs(adj["first"][end] - v) > max(.011 if per_share else 0, abs(v) * .001)
                split = per_share and df["first_filed"][end] < max([day for day, _ in sp], default="")
                txt += "*" if moved else "s" if split else ""
                if moved or split:
                    k = math.prod([k for day, k in sp if day > df["first_filed"][end]])
                    why = "changed in a later 10-K" if moved else f"{k:g}-for-1 stock split" if k >= 1 else f"1-for-{1 / k:g} reverse split"
                    notes.append((0 if moved else 1, [f"{label}, year to {end}", f"{show(df['first'][end])} as filed {df['first_filed'][end]}",
                                                      f"{show(v)} now, {why}"]))
            vals[end] = txt
            raw.setdefault(label, {})[end] = v
        table[label] = vals
    if not ends:
        forms = {x for x in D.profile(sym)["filings"]["recent"]["form"]}
        raise D.NoData(f"{sym}: files a 20-F as a foreign company, FA reads only 10-Ks" if forms & {"20-F", "40-F"}
                       else f"{sym}: no 10-K revenue in machine-readable form")
    last = max((e for _, e in now.values()), default="")
    now = {k: v for k, (v, e) in now.items() if e == last and last > ends[-1]}          # only lines that reach the last quarter
    col = lambda label, txt: [txt] if now else []
    rows = [[label] + [v.get(e, "") for e in ends]
            + col(label, (f"{now[label]:,.2f}" if label.startswith("EPS") else money(now[label])) if label in now else "")
            for label, v in table.items() if v]
    growth = D.growth(f, D.REVENUE_TAGS)
    pct = lambda a, b: f"{a / b:.0%}" if a is not None and b else ""
    for name, top in (("Gross margin", "Gross profit"), ("Net margin", "Net income")):
        if top in raw:
            rows.append([name] + [pct(raw[top].get(e), raw["Revenue"].get(e)) for e in ends] + col(name, pct(now.get(top), now.get("Revenue"))))
    rows.append(["Revenue growth"] + [f"{growth[e]:+.0%}" if e in growth else "" for e in ends] + col("", ""))
    secs = [{"title": "FISCAL YEARS ENDING" + (f", and the 4 quarters to {last}" if now else ""),
             "cols": [""] + [e[:7] for e in ends] + (["4 qtrs"] if now else []), "rows": rows}]
    if notes:
        secs.append({"title": "CHANGED AFTER FIRST FILING   * = a later 10-K has another number   s = stock split", "rows": [n for _, n in sorted(notes, key=lambda x: x[0])][:5]})
    return panel("sheet", f"{name_line(sym)}  FA", "SEC EDGAR, 10-K and 10-Q filings", D.stamp(), sections=secs)


# -------------------------------------------------------------------- ERN
def reactions(sym, n=8):
    """What the stock did on the first session that could trade each earnings release."""
    d = D.bars(sym, "5y").adjclose
    d.index = d.index.normalize()
    out = []
    for e in D.earnings(sym):
        i = d.index.searchsorted(e["date"], side="right" if e["when"] == "after close" else "left")
        if 0 < i < len(d):
            out.append({**e, "session": d.index[i], "move": float(d.iloc[i] / d.iloc[i - 1] - 1)})
    return out[:n]


def ERN(sym):
    """Earnings: the next date, the last 8 releases and what the stock did after each."""
    sym = D.ticker(sym)
    y = D.summary(sym)
    if y and y["kind"] != "EQUITY":
        raise D.NoData(f"{sym} has no earnings, only companies do")
    past = reactions(sym)
    if not past and not y.get("next_earnings"):
        raise D.NoData(f"{sym}: no earnings releases at the SEC and no next date on Yahoo Finance")
    size = [abs(x["move"]) for x in past]
    nxt, left = y.get("next_earnings"), None
    if nxt:
        left = (pd.Timestamp(nxt) - D.today()).days
        if left < 0:
            nxt, left = None, None
    head = [["next release", f"{nxt}, in {left} days{', Yahoo estimate' if y['estimate'] else ''}" if nxt else "no date yet"]]
    if past:
        head += [
            [f"average move, last {len(past)}", f"+/- {sum(size) / len(size):.1%}"],
            ["biggest move", f"{max(past, key=lambda x: abs(x['move']))['move']:+.1%}"],
            ["up after the release", f"{sum(x['move'] > 0 for x in past)} of {len(past)}"]]
    return panel("sheet", f"{name_line(sym)}  ERN  earnings", "SEC EDGAR 8-K item 2.02, Yahoo Finance", D.stamp(),
                 next_earnings=nxt, days_left=left, average_move=round(sum(size) / len(size), 4) if past else None,
                 sections=[{"title": "NEXT", "rows": head},
                           {"title": "PAST RELEASES", "cols": ["released", "time", "first session", "move"],
                            "rows": [[f"{x['date']:%Y-%m-%d}", x["when"], f"{x['session']:%Y-%m-%d}", f"{x['move']:+.1%}"] for x in past]
                            or [["foreign companies file these as a 6-K, without a mark", "", "", ""]]}])


# -------------------------------------------------------------------- ECO
MACRO = [("CPI, year on year", "CPIAUCSL", "yoy"), ("Core CPI, year on year", "CPILFESL", "yoy"),
         ("Unemployment rate", "UNRATE", "level"), ("Payrolls, monthly change (K)", "PAYEMS", "diff"),
         ("Fed funds, effective", "DFF", "level"), ("2 year Treasury", "DGS2", "level"), ("10 year Treasury", "DGS10", "level")]


def ECO():
    """US calendar: the next Fed, GDP, inflation and jobs dates, and the last numbers."""
    with ThreadPoolExecutor(8) as ex:              # one by one these take 15 seconds the first time
        jobs = [ex.submit(D.fomc), ex.submit(D.bea_schedule), *(ex.submit(D.fred, sid) for _, sid, _ in MACRO)]
    for j in jobs:
        j.result()
    today = D.today()
    events = [(d, "2:00 PM", "FOMC rate decision") for d in D.fomc() if d >= today][:2]
    for d, hour, title in D.bea_schedule():
        if d >= today and any(k in title for k in ("GDP", "Personal Income", "Trade in Goods")):
            events.append((d, hour, title[:60]))
    missing = []
    for rid, name in ((10, "CPI"), (50, "Jobs report")):
        dates = D.fred_release_dates(rid)
        if dates is None:
            missing.append(["date needs FRED_API_KEY", "", name])
        elif dates:
            events.append((dates[0], "8:30 AM", name))
    events.sort()
    up = [[d.strftime("%a %b %d"), hour, title] for d, hour, title in events][:8] + missing
    last = []
    for label, sid, how in MACRO:
        s = D.fred(sid)
        now, day = s.iloc[-1], s.index[-1]
        if how == "yoy":                           # by date, because a month can be missing (no CPI for October 2025)
            ago = s.get(day - pd.DateOffset(years=1))
            txt = f"{now / ago - 1:+.1%}" if ago else "n/a"
        elif how == "diff":
            ago = s.get(day - pd.DateOffset(months=1))
            txt = f"{now - ago:+,.0f}" if ago else "n/a"
        else:
            txt = f"{now:.2f}%" if sid != "UNRATE" else f"{now:.1f}%"
        last.append([label, txt, day.strftime("%b %d" if sid in ("DFF", "DGS2", "DGS10") else "%b %Y")])
    return panel("sheet", "ECO  US calendar", "Federal Reserve, BEA, FRED", D.stamp(),
                 events=[{"date": d.strftime("%Y-%m-%d"), "time": hour, "event": title} for d, hour, title in events],
                 missing=[name for _, _, name in missing],
                 sections=[{"title": "COMING UP", "cols": ["date", "time NY", "event"], "rows": up},
                           {"title": "LAST PRINT", "cols": ["", "value", "for"], "rows": last}])


def FRED(series="DGS10", years=10):
    """Any economic series as a chart. FRED UNRATE, FRED T10Y2Y 20"""
    series, years = series.upper(), float(years)
    try:
        s = D.fred(series)
    except (D.requests.HTTPError, ValueError, IndexError):
        raise D.NoData(f"FRED has no series {series}. Look up the code at fred.stlouisfed.org") from None
    s = s[s.index >= s.index[-1] - pd.DateOffset(months=int(years * 12))]
    step = max(1, len(s) // 600)
    s = s.iloc[::-1].iloc[::step].iloc[::-1]       # keep the newest point when thinning a long daily series
    return panel("lines", f"FRED  {series}  {s.iloc[-1]:,.2f}", "FRED, St. Louis Fed", s.index[-1].strftime("%Y-%m-%d"),
                 x=[d.strftime("%b %Y") for d in s.index], data={series: [round(float(v), 3) for v in s]})


# -------------------------------------------------------------------- EQS
def EQS(*args):
    """Screen every company that files with the SEC. EQS growth 20 margin 10 revenue 500"""
    rule = {"growth": 20.0, "margin": 10.0, "revenue": 500.0}
    how = "EQS takes growth %, margin % and revenue in $M, e.g. EQS growth 20 margin 10 revenue 500"
    if len(args) % 2:
        raise D.NoData(how)
    for k, v in zip(args[::2], args[1::2]):
        try:
            rule[{k: k for k in rule}[k.lower()]] = float(v)
        except (KeyError, ValueError):
            raise D.NoData(how) from None
    year = D.today().year - 1
    if len(D.frame("Revenues", f"CY{year}")) < 1500:          # in winter last year's 10-Ks are not filed yet
        year -= 1
    rev, prev, names, ends = {}, {}, {}, {}
    for tag in D.REVENUE_TAGS:                        # several names for the same line, the biggest one is the total
        for x in D.frame(tag, f"CY{year}"):
            c, bank = x["cik"], tag == D.REVENUE_TAGS[-1]
            if c not in rev or (x["val"] > rev[c] and not bank):
                rev[c], ends[c], names[c] = x["val"], x["end"], " ".join(x["entityName"].split())
        for x in D.frame(tag, f"CY{year - 1}"):
            c, bank = x["cik"], tag == D.REVENUE_TAGS[-1]
            if c not in prev or (x["val"] > prev[c] and not bank):
                prev[c] = x["val"]
    ni, tick = {x["cik"]: x["val"] for x in D.frame("NetIncomeLoss", f"CY{year}")}, D.tickers_by_cik()
    rough = []
    for c, r in rev.items():
        if c in prev and c in ni and prev[c] > 0 and r >= rule["revenue"] * 1e6 and c in tick:
            g, m = r / prev[c] - 1, ni[c] / r
            if g * 100 >= rule["growth"] and m * 100 >= rule["margin"]:
                rough.append((g, m, r, c))
    rough.sort(reverse=True)

    # Screen wide on the frames, then check each name against its own 10-K before showing it.
    def own(c):
        try:
            return D.growth(D.facts(tick[c]), D.REVENUE_TAGS).get(ends[c])
        except Exception:
            return None

    top = rough[:30]
    with ThreadPoolExecutor(6) as ex:
        checked = list(ex.map(own, [c for *_, c in top]))
    hits, dropped = [], 0
    for (g, m, r, c), g2 in zip(top, checked):
        if g2 is None or g2 * 100 < rule["growth"]:
            dropped += 1
            continue
        hits.append((g2, [tick[c], names[c][:28], f"{g2:+.0%}", f"{m:.0%}", money(r)]))
    hits = [h for _, h in sorted(hits, key=lambda x: -x[0])][:14]
    head = [["screened", f"{len(rev):,} companies with {year} revenue"], ["passed the frames", f"{len(rough)}"],
            ["checked against own 10-K", f"top {len(top)} by growth, {dropped} dropped"],
            ["rule", f"growth >= {rule['growth']:g}%, net margin >= {rule['margin']:g}%, revenue >= ${rule['revenue']:g}M"]]
    return panel("sheet", f"EQS  {year} fundamentals", f"SEC EDGAR XBRL frames CY{year}, CY{year - 1}", D.stamp(),
                 sections=[{"title": "SCREEN", "rows": head},
                           {"title": "RESULTS, fastest growth first", "cols": ["ticker", "name", "growth", "margin", "revenue"],
                            "rows": hits or [["nothing passed", "", "", "", ""]]}])


# ------------------------------------------------------------------- OMON
def OMON(sym, nth=1):
    """Options around the price, and the move they expect. NVDA OMON 2 is the next expiry"""
    sym, nth = D.ticker(sym), int(nth)
    o = D.options(sym)
    today = D.today()
    left = lambda e: (pd.Timestamp(e, unit="s").normalize() - today).days
    later = [e for e in o["expiries"] if left(e) >= 7] or o["expiries"][-1:]
    if not 1 <= nth <= len(later):
        raise D.NoData(f"{sym} has {len(later)} expiries a week or more away, pick 1 to {len(later)}")
    if later[nth - 1] != o["expiry"]:
        o = D.options(sym, later[nth - 1])
    px, live = o["price"], o["market"] == "REGULAR"
    calls, puts = ({x["strike"]: x for x in o[side]} for side in ("calls", "puts"))
    strikes = sorted(sorted(set(calls) & set(puts), key=lambda k: abs(k - px))[:13])
    if not strikes:
        raise D.NoData(f"{sym}: no strikes with both a call and a put for this expiry")
    bid, ask = (lambda x: x.get("bid") or 0), (lambda x: x.get("ask") or 0)
    iv = lambda x: f"{x['impliedVolatility']:.0%}" if bid(x) > 0 else "-"          # no bid, no price, no volatility
    rows = [[f"{bid(calls[k]):.2f}", f"{ask(calls[k]):.2f}", iv(calls[k]), f"{k:g}", f"{bid(puts[k]):.2f}", f"{ask(puts[k]):.2f}", iv(puts[k]),
             f"{(calls[k].get('openInterest') or 0) + (puts[k].get('openInterest') or 0):,}"] for k in strikes]
    atm = min(strikes, key=lambda k: abs(k - px))
    mid = lambda x: (bid(x) + ask(x)) / 2
    quoted = bid(calls[atm]) > 0 and bid(puts[atm]) > 0
    move = round((mid(calls[atm]) + mid(puts[atm])) / px, 4) if quoted else None      # no bids is no data, never 0%
    exp, days = pd.Timestamp(o["expiry"], unit="s").strftime("%b %d %Y"), left(o["expiry"])
    smile = {side: [round(book[k]["impliedVolatility"] * 100, 1) if bid(book[k]) > 0 else None for k in strikes]
             for side, book in (("calls", calls), ("puts", puts))}
    text = f"+/- {move:.1%}" if move else "no bids"
    return panel("sheet", f"{name_line(sym)}  OMON" + ("" if live else "  market closed, old quotes"), o["source"], o["as_of"],
                 price=px, expiry=exp, days=days, priced_move=move, live=live,
                 sections=[{"title": f"EXPIRY {exp}, {days} days   price {px:,.2f}   priced move {text}",
                            "cols": ["call bid", "ask", "iv", "strike", "put bid", "ask", "iv", "open int"], "rows": rows, "mark": f"{atm:g}"},
                           {"title": "IV BY STRIKE, %", "lines": {"x": [f"{k:g}" for k in strikes], "data": smile}}])


# ---------------------------------------------------------------- markets
WATCH = {"S&P 500": "^GSPC", "Nasdaq 100": "^NDX", "Dow": "^DJI", "Russell 2000": "^RUT", "VIX": "^VIX",
         "Euro Stoxx 50": "^STOXX50E", "DAX": "^GDAXI", "FTSE 100": "^FTSE", "Nikkei 225": "^N225",
         "Hang Seng": "^HSI", "Gold": "GC=F", "WTI oil": "CL=F", "EUR/USD": "EURUSD=X", "Bitcoin": "BTC-USD"}


def WEI():
    """World markets on one screen, with the time of each price."""
    def row(item):
        name, sym = item
        try:
            d = D.bars(sym, "1mo")
            c, px = d.close, d.attrs["price"]
            return [name, f"{c.iloc[-1]:,.4f}" if px < 10 else f"{c.iloc[-1]:,.2f}", f"{(c.iloc[-1] / c.iloc[-2] - 1) * 100:+.2f}%",
                    f"{(c.iloc[-1] / c.iloc[0] - 1) * 100:+.1f}%", d.attrs["as_of"][5:16]]
        except Exception:
            return [name, "n/a", "", "", ""]
    with ThreadPoolExecutor(5) as ex:
        rows = list(ex.map(row, WATCH.items()))
    return panel("sheet", "WEI  world markets", "Yahoo Finance", D.stamp(),
                 sections=[{"title": "", "cols": ["market", "last", "day", "month", "time NY"], "rows": rows}])


def NEWS(sym):
    """Company news, newest first."""
    sym = D.ticker(sym)
    news = D.headlines(sym)
    if not news:
        raise D.NoData(f"{sym}: no headlines on Yahoo Finance")
    return panel("news", f"{sym}  CN  news", "Yahoo Finance RSS", D.stamp(), data=news)


def CURVE():
    """US Treasury yield curve today and a month ago, with the 2s10s spread."""
    names, rows = D.curve()
    num = lambda r: [float(x) if x else None for x in r[1:]]
    back = rows[min(21, len(rows) - 1)]
    now = num(rows[0])
    spread = now[names.index("10 Yr")] - now[names.index("2 Yr")] if "10 Yr" in names and "2 Yr" in names else None
    return panel("lines", f"GC  US Treasury curve   2s10s {spread:+.2f}" if spread is not None else "GC  US Treasury curve",
                 "US Treasury daily par yield curve", rows[0][0], x=names, data={rows[0][0]: now, back[0]: num(back)})


def risk_stats(close):
    """Volatility, Sharpe, Sortino and drawdown the way QuantStats (Apache-2.0) counts them, VaR from the history."""
    r = close.pct_change().dropna()
    year = 365 if len(r) > 300 else 252            # coins trade every day, stocks about 252 days a year
    down = math.sqrt((r[r < 0] ** 2).sum() / len(r))
    dd = close / close.cummax() - 1
    var = r.quantile(.05)                          # from the days that happened, no bell curve assumed
    return [["return, 1 year", f"{close.iloc[-1] / close.iloc[0] - 1:+.1%}"],
            ["volatility", f"{r.std() * math.sqrt(year):.1%}"],
            ["sharpe", f"{r.mean() / r.std() * math.sqrt(year):.2f}"],
            ["sortino", f"{r.mean() / down * math.sqrt(year):.2f}"],
            ["max drawdown", f"{dd.min():.1%}"],
            ["daily VaR 95%", f"{var:.2%}"],
            ["average of the worst 5% of days", f"{r[r <= var].mean():.2%}"],
            ["best / worst day", f"{r.max():+.1%} / {r.min():+.1%}"],
            ["days up", f"{(r > 0).mean():.0%}"]]


def PM(*words):
    """Polymarket: the most traded open markets, their price and volume. PM FED filters by a word."""
    ms = D.polymarket(" ".join(words))
    rows = [[m["question"][:88], f"{m['yes']:.1%}", money(m["volume_24h"]), m["ends"]] for m in ms]
    return panel("sheet", "PM  Polymarket " + " ".join(words).upper(), "Polymarket Gamma API", D.stamp(), markets=ms,
                 sections=[{"title": "", "cols": ["market", "yes", "24h volume", "ends"],
                            "rows": rows or [["no open market matches", "", "", ""]]}])


def RISK(sym):
    """One year of risk: volatility, Sharpe, drawdown, VaR."""
    sym = D.ticker(sym)
    d = D.bars(sym)
    if len(d) < 60:
        raise D.NoData(f"{sym}: only {len(d)} days of prices, too few for risk numbers")
    return panel("table", f"{sym}  RISK  1 year", "Yahoo Finance, adjusted for dividends", d.attrs["as_of"],
                 data=risk_stats(d.adjclose))


def hrp(returns):
    """Hierarchical risk parity, taken from PyPortfolioOpt (MIT), HRPOpt.optimize."""
    import scipy.cluster.hierarchy as sch
    import scipy.spatial.distance as ssd
    corr, cov = returns.corr(), returns.cov()
    dist = ssd.squareform(np.sqrt(np.clip((1.0 - corr) / 2.0, 0.0, 1.0)), checks=False)
    names = corr.index[sch.to_tree(sch.linkage(dist, "single"), rd=False).pre_order()].tolist()

    def cluster_var(items):
        c = cov.loc[items, items]
        w = 1 / np.diag(c)
        w /= w.sum()
        return np.linalg.multi_dot((w, c, w))

    w, groups = pd.Series(1.0, index=names), [names]
    while groups:
        groups = [g[a:b] for g in groups for a, b in ((0, len(g) // 2), (len(g) // 2, len(g))) if len(g) > 1]
        for i in range(0, len(groups), 2):
            a, b = cluster_var(groups[i]), cluster_var(groups[i + 1])
            alpha = 1 - a / (a + b)
            w[groups[i]] *= alpha
            w[groups[i + 1]] *= 1 - alpha
    return w


def PORT(*syms):
    """Risk parity weights for a list of tickers, the PyPortfolioOpt way."""
    syms = list(dict.fromkeys(D.ticker(x) for x in syms)) or ["NVDA", "AAPL", "JPM", "XOM", "KO", "GLD"]
    if len(syms) < 2:
        raise D.NoData("PORT needs 2 or more tickers, e.g. PORT NVDA AAPL KO")
    px = pd.DataFrame({s: D.bars(s).adjclose.groupby(lambda i: i.date()).last() for s in syms}).dropna()
    w = hrp(px.pct_change().dropna()).sort_values(ascending=False)
    return panel("bars", "PORT  risk parity weights, %", "Yahoo Finance, 1 year of daily returns", str(px.index[-1]),
                 data=[[k, round(v * 100, 1)] for k, v in w.items()])
