"""The data door. Every number on the screen comes in through this file.

Free sources only, no keys needed:
  Yahoo Finance   prices, quotes, options, headlines   (unofficial, can be delayed)
  SEC EDGAR       company profile, filings, financials, earnings dates  (needs a User-Agent with a contact)
  FRED            macro series as CSV
  US Treasury     daily yield curve
  Federal Reserve FOMC meeting dates
  BEA             GDP and spending release dates
  Polymarket      prediction market prices and volume
Optional key: FRED_API_KEY adds CPI and jobs release dates.
"""
import json, math, os, re, threading, time
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from urllib.parse import quote

import pandas as pd
import requests

SEC_UA = os.getenv("SEC_USER_AGENT", "own-terminal research-client admin@example.com")
WEB_UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"
_cache, _lock, _last = {}, threading.Lock(), {}
_web = requests.Session()
_web.headers["User-Agent"] = WEB_UA


def _pace(host, gap):
    """SEC allows 10 requests a second. Stay under it instead of getting blocked."""
    with _lock:
        wait = _last.get(host, 0) + gap - time.time()
        _last[host] = time.time() + max(wait, 0)
    if wait > 0:
        time.sleep(wait)


class NoData(ValueError):
    """A source answered, and it doesn't have what you asked for. The message is written for the screen."""


def _store(key, value):
    with _lock:
        if len(_cache) > 400:                      # a terminal stays open for days, so old answers have to go
            for k, _ in sorted(_cache.items(), key=lambda kv: kv[1][0])[:200]:
                _cache.pop(k, None)
        _cache[key] = (time.time(), value)


def get(url, ttl=60, kind="json", params=None, keep=None):
    """One door to the outside: cached, paced, with the right User-Agent per host.
    keep is a function that trims a big answer before it is remembered."""
    key = url + json.dumps(params or {}, sort_keys=True)
    with _lock:
        hit = _cache.get(key)
    if hit and time.time() - hit[0] < ttl:
        return hit[1]
    sec = "sec.gov" in url
    yahoo = "yahoo.com" in url
    for attempt in range(3):                       # free servers are slow sometimes, not down
        if sec:
            _pace("sec", 0.12)
        try:
            # Yahoo wants a browser. Government sites want the opposite: a client that says who it is.
            # FRED stalls a fake browser for 40 seconds and answers a declared client in 1.
            r = (_web.get(url, params=params, timeout=45) if yahoo
                 else requests.get(url, params=params, headers={"User-Agent": SEC_UA}, timeout=45))
        except (requests.ConnectionError, requests.Timeout):
            if attempt == 2:
                raise NoData(f"{url.split('/')[2]} did not answer, try again in a minute")
        else:
            if r.status_code not in (429, 500, 502, 503, 504):
                break
            if attempt == 2:
                raise NoData(f"{url.split('/')[2]} is {'limiting requests' if r.status_code == 429 else 'down'}, "
                             "try again in a minute")
        time.sleep(2 * (attempt + 1))
    r.raise_for_status()
    out = r.json() if kind == "json" else r.text
    if keep:
        out = keep(out)
    _store(key, out)
    return out


def today():
    """The date in New York. Your computer may already be in tomorrow."""
    return pd.Timestamp.now(tz="America/New_York").tz_localize(None).normalize()


def stamp(ts=None):
    """Time a number was true, in New York time, the way a desk reads it."""
    t = datetime.fromtimestamp(ts, timezone.utc) if ts else datetime.now(timezone.utc)
    return t.astimezone(pd.Timestamp.now(tz="America/New_York").tz).strftime("%Y-%m-%d %H:%M NY")


# ------------------------------------------------------------------ prices
def ticker(sym):
    """BRK.B on paper is BRK-B at Yahoo and at the SEC. Foreign listings such as RY.TO keep the dot."""
    sym = sym.upper().lstrip("$")
    return re.sub(r"^([A-Z]{1,5})\.([AB])$", r"\1-\2", sym)


def _chart(sym, ttl=60, **params):
    sym = ticker(sym)
    try:
        d = get(f"https://query1.finance.yahoo.com/v8/finance/chart/{quote(sym)}", ttl, params=params)
    except requests.HTTPError as e:
        if e.response.status_code in (400, 404, 422):
            raise NoData(f"{sym}: no such ticker on Yahoo Finance") from None
        raise
    return (d["chart"]["result"] or [{}])[0]


def bars(sym, rng="1y", interval="1d"):
    """Candles for anything Yahoo knows. close is split-adjusted, adjclose also adds back dividends."""
    res = _chart(sym, range=rng, interval=interval, events="div,splits")
    if not res.get("timestamp"):
        raise NoData(f"{ticker(sym)}: Yahoo Finance has no prices for {rng} in {interval} bars")
    q, meta = res["indicators"]["quote"][0], res["meta"]
    df = pd.DataFrame({k: q[k] for k in ("open", "high", "low", "close", "volume")},
                      index=pd.to_datetime(res["timestamp"], unit="s"))
    adj = res["indicators"].get("adjclose")
    df["adjclose"] = adj[0]["adjclose"] if adj else df["close"]
    df = df.dropna(subset=["close"])
    df["volume"] = df["volume"].fillna(0)
    df.attrs = {"price": meta.get("regularMarketPrice"), "name": meta.get("longName") or meta.get("shortName", sym),
                "currency": meta.get("currency") or "", "exchange": meta.get("fullExchangeName", ""),
                "as_of": stamp(meta.get("regularMarketTime")), "source": "Yahoo Finance"}
    return df


def splits(sym):
    """Every stock split as (date, ratio): 10.0 for 10-for-1, 0.125 for a 1-for-8 reverse split."""
    ev = (_chart(sym, 86400, range="max", interval="3mo", events="splits").get("events") or {}).get("splits") or {}
    day = lambda t: (pd.Timestamp(0) + pd.Timedelta(seconds=t)).strftime("%Y-%m-%d")     # works before 1970 on Windows too
    return sorted((day(x["date"]), x["numerator"] / x["denominator"]) for x in ev.values())


def headlines(sym, n=12):
    xml = get("https://feeds.finance.yahoo.com/rss/2.0/headline", 300, "text",
              {"s": ticker(sym), "region": "US", "lang": "en-US"})
    def ny(t):
        try:
            return pd.Timestamp(t).tz_convert("America/New_York").strftime("%b %d %H:%M NY")
        except (ValueError, TypeError):
            return t[5:22]
    when = lambda i: pd.to_datetime(i.findtext("pubDate", ""), utc=True, errors="coerce")
    items = sorted((i for i in ET.fromstring(xml).iter("item") if when(i) is not pd.NaT), key=when, reverse=True)
    return [{"time": ny(i.findtext("pubDate", "")), "title": i.findtext("title", "")} for i in items[:n]]


_crumb = {"t": 0, "v": ""}


def _yahoo(path, ttl, **params):
    """The Yahoo pages that need a session cookie and a crumb, the same way a browser gets them."""
    for attempt in range(2):
        if time.time() - _crumb["t"] > 3600:
            try:
                _web.get("https://fc.yahoo.com", timeout=20)
            except requests.RequestException:
                pass
            v = _web.get("https://query1.finance.yahoo.com/v1/test/getcrumb", timeout=20).text.strip()
            if not v or len(v) > 30 or " " in v or "<" in v:       # an error page is not a crumb
                raise NoData("Yahoo Finance is limiting requests, try again in a minute")
            _crumb.update(t=time.time(), v=v)
        try:
            return get("https://query1.finance.yahoo.com" + path, ttl, params={**params, "crumb": _crumb["v"]})
        except requests.HTTPError as e:
            if e.response.status_code in (401, 403) and attempt == 0:
                _crumb["t"] = 0                                     # the crumb went stale, get a new one once
                continue
            raise


def options(sym, expiry=None):
    """Option chain from Yahoo, with the state of the market: outside REGULAR hours the quotes are old."""
    sym = ticker(sym)
    res = _yahoo(f"/v7/finance/options/{quote(sym)}", 120, **({"date": int(expiry)} if expiry else {}))["optionChain"]["result"]
    if not res or not res[0].get("options") or not res[0].get("expirationDates"):
        raise NoData(f"{sym}: no listed options on Yahoo Finance")
    res, q = res[0], res[0].get("quote", {})
    return {"price": q.get("regularMarketPrice"), "as_of": stamp(q.get("regularMarketTime")),
            "market": q.get("marketState", ""),
            "expiries": res["expirationDates"], "calls": res["options"][0]["calls"], "puts": res["options"][0]["puts"],
            "expiry": res["options"][0]["expirationDate"], "source": "Yahoo Finance options"}


def summary(sym):
    """Market cap, trailing P/E and the next earnings date, as Yahoo has them. Empty when it has nothing."""
    try:
        r = _yahoo(f"/v10/finance/quoteSummary/{quote(ticker(sym))}", 900, modules="price,summaryDetail,calendarEvents")
        r = r["quoteSummary"]["result"][0]
    except (requests.HTTPError, KeyError, IndexError, TypeError):
        return {}
    e = r.get("calendarEvents", {}).get("earnings", {})
    day = (e.get("earningsDate") or [{}])[0].get("fmt")
    return {"kind": r.get("price", {}).get("quoteType", ""), "market_cap": r.get("price", {}).get("marketCap", {}).get("raw"),
            "pe": r.get("summaryDetail", {}).get("trailingPE", {}).get("raw"),
            "next_earnings": day, "estimate": bool(e.get("isEarningsDateEstimate"))}


def curve():
    """US Treasury par yield curve, newest day first."""
    def year(y):
        csv = get("https://home.treasury.gov/resource-center/data-chart-center/interest-rates/daily-treasury-rates.csv/"
                  f"{y}/all?type=daily_treasury_yield_curve&field_tdr_date_value={y}&page&_format=csv", 3600, "text")
        rows = [[c.strip('"') for c in ln.split(",")] for ln in csv.strip().splitlines()]
        return (rows[0][1:], rows[1:]) if rows else ([], [])
    y = today().year
    names, rows = year(y)
    if len(rows) < 25:                             # in January a month ago is still last year
        old_names, old = year(y - 1)
        if not names:
            names = old_names
        rows += [[r[0]] + [dict(zip(old_names, r[1:])).get(n, "") for n in names] for r in old]
    return names, rows


# ------------------------------------------------------------- SEC EDGAR
def cik(sym):
    """Ticker to the 10-digit number the SEC files everything under."""
    sym = ticker(sym)
    m = get("https://www.sec.gov/files/company_tickers.json", 86400)
    for row in m.values():
        if row["ticker"].upper() == sym:
            return f"{row['cik_str']:010d}"
    raise NoData(f"{sym}: nothing under this ticker at the SEC. Indexes, coins, currencies and futures don't file there")


def tickers_by_cik():
    m = get("https://www.sec.gov/files/company_tickers.json", 86400)
    out = {}
    for row in m.values():
        out.setdefault(row["cik_str"], row["ticker"])
    return out


def profile(sym):
    return get(f"https://data.sec.gov/submissions/CIK{cik(sym)}.json", 3600)


REVENUE_TAGS = ("Revenues", "RevenueFromContractWithCustomerExcludingAssessedTax", "SalesRevenueNet",
                "RevenuesNetOfInterestExpense")                     # the last one is how banks file it in a 10-Q
TAGS = REVENUE_TAGS + ("GrossProfit", "NetIncomeLoss", "EarningsPerShareDiluted", "NetCashProvidedByUsedInOperatingActivities",
                       "CashAndCashEquivalentsAtCarryingValue", "LongTermDebtNoncurrent", "LongTermDebt")


# A reorganization can give a company a new SEC number, and its history stays under the old one.
OLD_NUMBER = {"0002115436": "0000034088", "0002012383": "0001364742"}      # ExxonMobil, BlackRock


def facts(sym):
    """Everything a company filed as numbers. The full file is tens of megabytes, so only the lines we use are kept."""
    def keep(d):
        g = d.get("facts", {}).get("us-gaap", {})
        return {"facts": {"us-gaap": {t: g[t] for t in TAGS if t in g}}}
    number, url = cik(sym), "https://data.sec.gov/api/xbrl/companyfacts/CIK{}.json"
    try:
        now = get(url.format(number), 3600, keep=keep)
    except requests.HTTPError:
        raise NoData(f"{ticker(sym)}: no financials at the SEC. Funds and ETFs don't file a 10-K") from None
    if number not in OLD_NUMBER:
        return now
    a, b = get(url.format(OLD_NUMBER[number]), 86400, keep=keep)["facts"]["us-gaap"], now["facts"]["us-gaap"]
    units = lambda g, t: g.get(t, {}).get("units", {})
    return {"facts": {"us-gaap": {t: {"units": {u: units(a, t).get(u, []) + units(b, t).get(u, [])
                                                for u in {*units(a, t), *units(b, t)}}} for t in {*a, *b}}}}


def last_period(f):
    """The end of the newest period in any 10-K or 10-Q."""
    return max((x["end"] for tag in f["facts"]["us-gaap"].values() for u in tag["units"].values() for x in u
                if x.get("form") in ("10-K", "10-Q")), default="")


def _rows(f, tags, unit, forms):
    """Every filed value of a line, with its length in days and the rank of its tag."""
    g = f["facts"].get("us-gaap", {})
    out = [{"start": x["start"], "end": x["end"], "val": x["val"], "filed": x["filed"], "rank": rank,
            "days": (pd.Timestamp(x["end"]) - pd.Timestamp(x["start"])).days}
           for rank, tag in enumerate(tags) for x in g.get(tag, {}).get("units", {}).get(unit, [])
           if x.get("form") in forms and x.get("start")]
    # Companies rename lines (Apple's 10-Ks for 2017, 2018 and 2019 use three names for revenue), so every tag counts.
    # When one filing has two of them, the bigger one is the total: Berkshire has a smaller "from contracts" line next
    # to it, BlackRock has it the other way round. The banks' line is used only when there is nothing else.
    df = pd.DataFrame(out, columns=["start", "end", "val", "filed", "rank", "days"])
    df["main"] = df["rank"] < 3
    return df.sort_values(["filed", "main", "val"], kind="stable")


def annual(f, tags, unit="USD"):
    """Yearly values from 10-K filings. Keeps the first number ever filed for a year and the latest one,
    so a restated year shows up instead of being silently replaced."""
    df = _rows(f, tags, unit, ("10-K", "10-K/A"))
    df = df[df.days.between(350, 380)]
    out = {}
    for end, g in df.groupby("end"):
        g = g[g["rank"] == g["rank"].iloc[-1]]     # compare a year only with itself under the same tag
        out[end] = {"first": g.val.iloc[0], "latest": g.val.iloc[-1],
                    "first_filed": g.filed.iloc[0], "latest_filed": g.filed.iloc[-1]}
    return pd.DataFrame.from_dict(out, orient="index", columns=["first", "latest", "first_filed", "latest_filed"]).sort_index()


def growth(f, tags):
    """Year over year change, with both years taken from the same 10-K. After a spin-off or a merger the old report
    and the new one describe different companies, and comparing across them invents growth or a collapse."""
    df, out = _rows(f, tags, "USD", ("10-K", "10-K/A")), {}
    df = df[df.days.between(350, 380)]
    for _, filing in df.groupby("filed"):          # oldest filing first, so the newest one has the last word
        g = filing.drop_duplicates("end", keep="last").sort_values("end")
        for (a, va), (b, vb) in zip(zip(g.end, g.val), zip(g.end[1:], g.val[1:])):
            if va > 0 and (pd.Timestamp(b) - pd.Timestamp(a)).days < 380:
                out[b] = vb / va - 1
    return pd.Series(out, dtype=float).sort_index()


def ttm(f, tags, unit="USD"):
    """The last 4 quarters: the last full year, plus this year so far, minus the same months a year earlier.
    Returns (value, end of the last quarter), or None. A P/E on last year's earnings can be off by half."""
    year = annual(f, tags, unit)
    if year.empty:
        return None
    y_end, y_val = year.index[-1], year["latest"].iloc[-1]
    q = _rows(f, tags, unit, ("10-Q", "10-Q/A"))
    gap = (pd.to_datetime(q.start) - pd.Timestamp(y_end)).dt.days
    now = q[gap.between(-3, 10) & (q.days < 300)].sort_values(["end", "filed", "main", "val"])
    if now.empty:                                  # fine if the 10-K is the newest thing they filed, unknown if not
        return (y_val, y_end) if y_end >= last_period(f) else None
    now = now.iloc[-1]
    back = q[(q.days - now.days).abs().le(10)
             & (pd.Timestamp(now.end) - pd.to_datetime(q.end)).dt.days.between(355, 375) & (q["rank"] == now["rank"])]
    if back.empty:
        return None
    return y_val + now.val - back.sort_values("filed").val.iloc[-1], now.end


def adjust_splits(df, sp):
    """Put per-share numbers into today's shares. A 10-K restates 3 years after a split, older years stay in old
    shares forever. A number filed before a split is divided by it, whatever year it describes."""
    df = df.copy()
    for col in ("first", "latest"):
        df[col] = [v / math.prod([k for day, k in sp if day > filed]) for v, filed in zip(df[col], df[col + "_filed"])]
    return df


def instant(f, tags, unit="USD"):
    """Balance-sheet items: the value on the last day of each fiscal year, from every tag in the list."""
    g = f["facts"].get("us-gaap", {})
    xs = [{**x, "rank": rank} for rank, tag in enumerate(tags) for x in g.get(tag, {}).get("units", {}).get(unit, [])
          if x.get("form") == "10-K" and x.get("fp") == "FY"]
    if not xs:
        return pd.DataFrame(columns=["latest"])
    return pd.DataFrame(xs).sort_values(["filed", "rank"], ascending=[True, False]).groupby("end").agg(
        latest=("val", "last")).sort_index()


def earnings(sym):
    """Past earnings releases from the SEC: an 8-K with item 2.02, stamped to the second.
    Returns dates with "before open", "after close" or "in session", newest first."""
    p, out, seen = profile(sym)["filings"], [], []
    r = {k: list(p["recent"][k]) for k in ("form", "acceptanceDateTime", "items")}
    for old in p.get("files", [])[:4]:             # banks file so much that a year fills the first page
        if sum("2.02" in i for i in r["items"]) >= 12:
            break
        more = get(f"https://data.sec.gov/submissions/{old['name']}", 86400)
        r = {k: r[k] + more[k] for k in r}
    for form, when, items in zip(r["form"], r["acceptanceDateTime"], r["items"]):
        if form != "8-K" or "2.02" not in items:
            continue
        t = pd.Timestamp(when).tz_convert("America/New_York").tz_localize(None)
        if seen and (seen[-1] - t).days < 45:      # some companies also file monthly numbers under 2.02
            continue
        seen.append(t)
        clock = t.hour * 60 + t.minute
        out.append({"date": t.normalize(), "when": "before open" if clock < 570 else "after close" if clock >= 955 else "in session"})
    return out


def frame(tag, period, unit="USD"):
    """One number for every company that filed it for a period, e.g. Revenues, CY2025. The screener's raw material."""
    try:
        return get(f"https://data.sec.gov/api/xbrl/frames/us-gaap/{tag}/{unit}/{period}.json", 86400)["data"]
    except requests.HTTPError:
        return []


# ------------------------------------------------------------------ macro
def fred(series):
    """Any FRED series as a pandas Series, no key needed."""
    csv = get("https://fred.stlouisfed.org/graph/fredgraph.csv", 3600, "text", {"id": series})
    lines = [ln.split(",") for ln in csv.strip().splitlines()[1:]]
    s = pd.Series({pd.Timestamp(d): float(v) for d, v in lines if v not in (".", "")})
    s.attrs = {"source": f"FRED {series}"}
    return s


def fomc():
    """FOMC meeting dates from the Fed's own calendar page."""
    page = get("https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm", 86400, "text")
    out = []
    for year, block in re.findall(r"(\d{4}) FOMC Meetings</a>(.*?)(?=\d{4} FOMC Meetings</a>|$)", page, re.S):
        for month, days in re.findall(r'fomc-meeting__month[^>]*><strong>([A-Za-z/]+)</strong>.*?fomc-meeting__date[^>]*>([^<]+)<',
                                      block, re.S):
            if "notation" in days:                 # a written vote between meetings, not a rate decision
                continue
            last = re.findall(r"\d+", days)[-1]
            mon = month.split("/")[-1]
            try:
                out.append(pd.Timestamp(f"{mon} {last} {year}"))
            except ValueError:
                continue
    return sorted(set(out))


def polymarket(text="", n=14):
    """Open yes/no markets on Polymarket, most traded in the last 24 hours first."""
    page = lambda n: get("https://gamma-api.polymarket.com/markets", 60, params={
        "active": "true", "closed": "false", "order": "volume24hr", "ascending": "false", "limit": 100, "offset": n * 100})
    with ThreadPoolExecutor(5) as ex:              # the API gives 100 at a time, a search looks at the top 500
        ms = sum(ex.map(page, range(5 if text else 1)), [])
    out = []
    for m in ms:
        if json.loads(m.get("outcomes") or "[]") == ["Yes", "No"] and text.lower() in m["question"].lower():
            out.append({"question": m["question"], "yes": float(json.loads(m["outcomePrices"])[0]),
                        "volume_24h": float(m.get("volume24hr") or 0), "ends": (m.get("endDate") or "")[:10]})
    return out[:n]


def bea_schedule():
    """BEA release dates: GDP, personal income and spending (PCE), trade."""
    page = get("https://www.bea.gov/news/schedule", 86400, "text")
    year = re.search(r"Year (\d{4})", page).group(1)
    rows = re.findall(r'release-date">([^<]+)</div>\s*<small[^>]*>([^<]+)</small>.*?release-title[^>]*>([^<]+)<', page, re.S)
    out = []
    for day, hour, title in rows:
        try:
            out.append((pd.Timestamp(f"{day.strip()} {year}"), hour.strip(), title.strip()))
        except ValueError:
            continue
    return out


def fred_release_dates(release_id):
    """Upcoming dates of one release (10 = CPI, 50 = jobs report). Needs a free FRED_API_KEY."""
    key = os.getenv("FRED_API_KEY")
    if not key:
        return None
    d = get("https://api.stlouisfed.org/fred/release/dates", 86400, params={
        "release_id": release_id, "api_key": key, "file_type": "json", "include_release_dates_with_no_data": "true",
        "realtime_start": today().strftime("%Y-%m-%d"), "sort_order": "asc", "limit": 3})
    return [pd.Timestamp(x["date"]) for x in d.get("release_dates", [])]
