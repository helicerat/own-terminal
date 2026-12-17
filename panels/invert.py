# INVERT
# asked: the 2 year and 10 year Treasury yields and the gap between them for 10 years, with the days it was below 0
# 2 year and 10 year Treasury yields, the gap between them, and the days the gap was below 0.
import pandas as pd

SOURCE = "FRED DGS10 and DGS2, daily; gap = 10Y minus 2Y; days without both yields left out"


def _no_data(api, reason):
    return {
        "type": "table",
        "title": "10Y-2Y Treasury gap",
        "source": SOURCE,
        "as_of": str(api.now()),
        "data": [["no data", reason]],
    }


def _load(api, series_id):
    s = pd.to_numeric(pd.Series(api.fred(series_id)), errors="coerce").dropna()
    s.index = pd.to_datetime(s.index)
    s = s[~s.index.duplicated(keep="last")]
    return s.sort_index()


def run(api, years=10):
    try:
        years = int(float(years))
    except Exception:
        return _no_data(api, "years must be a whole number")
    if years < 1 or years > 50:
        return _no_data(api, "years must be between 1 and 50")

    loaded = {}
    for series_id in ("DGS10", "DGS2"):
        try:
            s = _load(api, series_id)
        except Exception as err:
            return _no_data(api, f"{series_id} failed: {str(err)[:80]}")
        if s.empty:
            return _no_data(api, f"{series_id} came back empty")
        loaded[series_id] = s

    # Only days on which both yields were published.
    both = pd.concat(loaded, axis=1, join="inner").dropna().sort_index()
    if both.empty:
        return _no_data(api, "no day has both yields")

    last_day = both.index[-1]
    start = last_day - pd.DateOffset(years=years)
    first_day = both.index[0]
    if first_day > start + pd.Timedelta(days=7):
        return _no_data(api, f"history starts {first_day:%Y-%m-%d}, too short for {years} years")

    both = both[both.index >= start]
    n_days = len(both)
    if n_days < 200 * years:
        return _no_data(api, f"only {n_days} days with both yields in {years} years")

    # Yields are published to 2 decimals, so the gap is rounded the same way before the test.
    gap = (both["DGS10"] - both["DGS2"]).round(2)
    below = gap < 0
    n_below = int(below.sum())

    data = {
        "10Y yield, %": [round(float(v), 2) for v in both["DGS10"]],
        "2Y yield, %": [round(float(v), 2) for v in both["DGS2"]],
        "Gap 10Y-2Y, pp": [round(float(v), 2) for v in gap],
    }
    if n_below > 0:
        last_below = gap.index[below][-1]
        data[f"Gap below 0 (last {last_below:%Y-%m-%d})"] = [
            round(float(v), 2) if v < 0 else None for v in gap
        ]

    return {
        "type": "lines",
        "title": f"10Y-2Y Treasury gap, {years}y: below 0 on {n_below} of {n_days} days",
        "source": SOURCE,
        "as_of": f"{last_day:%Y-%m-%d}",
        "x": [f"{d:%Y-%m-%d}" for d in both.index],
        "data": data,
    }
