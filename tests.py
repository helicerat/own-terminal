"""python tests.py   no network, a few seconds. Run it after you change the door, the fence or the router."""
import os, tempfile, unittest
from pathlib import Path

import pandas as pd

import alerts, data as D, new, terminal as T

REFUSED = {
    "a file through builtins": 'def run(api):\n    return __builtins__["open"]',
    "a file through json": 'import json\ndef run(api):\n    return json.codecs.open("x", "w")',
    "the system through statistics": 'import statistics\ndef run(api):\n    return statistics.random._os',
    "a submodule of pandas": 'import pandas.io.common as c\ndef run(api):\n    return c',
    "a name from a submodule": 'from pandas.io.common import get_handle\ndef run(api):\n    return get_handle',
    "a frame": 'def run(api):\n    return (i for i in ()).gi_frame.f_builtins',
    "an Excel writer": 'import pandas as pd\ndef run(api):\n    return pd.ExcelWriter("x.xlsx")',
    "a numpy file reader": 'import numpy as np\ndef run(api):\n    return np.fromregex("x", "", [])',
    "the environment through format": 'def run(api):\n    return "{0.bars.__globals__}".format(api)',
    "os": 'import os\ndef run(api):\n    return os',
    "getattr": 'def run(api):\n    return getattr(api, "bars")',
    "a pickle": 'import pandas as pd\ndef run(api):\n    return pd.read_pickle("x")',
    "no run()": 'x = 1',
}
FINE = '''# OK
import numpy as np, pandas as pd
def _pct(x): return f"{x:+.1%}"
def run(api, sym="NVDA"):
    d = api.bars(sym)
    gap = d.open / d.close.shift() - 1
    after = d.index + pd.offsets.BDay(5)
    try: api.headlines(sym, 3)
    except Exception as e: return {"error": f"{type(e).__name__}: {e}"}
    return {"type": "table", "title": "t", "source": "s", "as_of": "a", "data": [["gap", _pct(np.linalg.norm(gap.dropna()))]]}
'''


def fact(start, end, val, form, filed):
    return {"start": start, "end": end, "val": val, "form": form, "filed": filed, "fp": "FY"}


def company(**tags):
    return {"facts": {"us-gaap": {t: {"units": {"USD": rows}} for t, rows in tags.items()}}}


class Fence(unittest.TestCase):
    def test_refused(self):
        for what, code in REFUSED.items():
            with self.subTest(what), self.assertRaises(ValueError):
                new.check(code)

    def test_normal_code_passes(self):
        new.check(FINE)

    def test_contract(self):
        ok = {"type": "table", "title": "t", "source": "s", "as_of": "a", "data": [["x", "1"]]}
        new.validate(ok)
        for bad in ({"source": ""}, {"as_of": None}, {"data": []}, {"data": [["x", float("nan")]]}, {"data": [["x", "nan%"]]},
                    {"data": [["x", "1"]] * 15}, {"type": "chart"}, {"type": "bars"}, {"type": "lines"}, {"type": "sheet"}):
            with self.subTest(bad), self.assertRaises(ValueError):
                new.validate({**ok, **bad})


class Filings(unittest.TestCase):
    def test_total_revenue_wins_over_a_part_of_it(self):
        y = ("2022-01-01", "2022-12-31")
        f = company(Revenues=[fact(*y, 302, "10-K", "2023-02-27")],
                    RevenueFromContractWithCustomerExcludingAssessedTax=[fact(*y, 208, "10-K", "2023-02-27")])
        self.assertEqual(D.annual(f, D.REVENUE_TAGS).latest.iloc[0], 302)
        f = company(Revenues=[fact(*y, 11, "10-K", "2023-02-24")],              # BlackRock has the part under the main name
                    RevenueFromContractWithCustomerExcludingAssessedTax=[fact(*y, 18, "10-K", "2023-02-24")])
        self.assertEqual(D.annual(f, D.REVENUE_TAGS).latest.iloc[0], 18)

    def test_growth_stays_inside_one_filing(self):     # a spin-off halves the new report, the old one is untouched
        f = company(Revenues=[fact("2021-01-01", "2021-12-31", 74, "10-K", "2022-02-11"), fact("2021-01-01", "2021-12-31", 30, "10-K", "2023-02-10"),
                              fact("2022-01-01", "2022-12-31", 33, "10-K", "2023-02-10")])
        self.assertAlmostEqual(D.growth(f, D.REVENUE_TAGS)["2022-12-31"], .10)

    def test_last_4_quarters(self):
        f = company(Revenues=[fact("2025-01-01", "2025-12-31", 100, "10-K", "2026-02-10"), fact("2025-01-01", "2025-09-30", 70, "10-Q", "2025-11-01"),
                              fact("2026-01-01", "2026-09-30", 95, "10-Q", "2026-11-01"), fact("2026-07-01", "2026-09-30", 35, "10-Q", "2026-11-01")])
        self.assertEqual(D.ttm(f, D.REVENUE_TAGS), (125, "2026-09-30"))

    def test_splits(self):                             # 3.85 was filed before a 10-for-1 split and never again after it
        df = pd.DataFrame({"first": [3.85, 2.94], "latest": [3.85, 2.94], "first_filed": ["2022-03-18", "2025-02-26"],
                           "latest_filed": ["2024-02-21", "2026-02-25"]}, index=["2022-01-30", "2025-01-26"])
        out = D.adjust_splits(df, [("2021-07-20", 4.0), ("2024-06-10", 10.0)]).latest
        self.assertAlmostEqual(out.iloc[0], .385)
        self.assertEqual(out.iloc[1], 2.94)


class Router(unittest.TestCase):
    def setUp(self):
        self.seen, self.was = [], (dict(T.BUILTIN), T.F.GP)
        for k in T.BUILTIN:
            T.BUILTIN[k] = lambda *a, k=k: self.seen.append((k, *a))
        T.F.GP = lambda *a: self.seen.append(("GP", *a))

    def tearDown(self):
        T.BUILTIN.update(self.was[0])
        T.F.GP = self.was[1]

    def test_commands(self):
        for cmd, want in {"NVDA US Equity GP <GO>": ("GP", "NVDA"), "gp nvda": ("GP", "NVDA"), "NVDA": ("GP", "NVDA"),
                          "PM GP": ("GP", "PM"), "PM FED": ("PM", "FED"), "COMP NVDA AMD": ("COMP", "NVDA", "AMD"), "GO DES": ("DES", "GO"),
                          "SPX Index GP": ("GP", "^GSPC"), "NVDA OMON 2": ("OMON", "NVDA", "2"), "ALERT NVDA below 120": ("ALERT", "NVDA", "BELOW", "120"),
                          "NEWS NVDA": ("CN", "NVDA")}.items():
            with self.subTest(cmd):
                self.seen.clear()
                T.run(cmd)
                self.assertEqual(self.seen, [want])

    def test_unknown_words_suggest_new(self):
        for cmd in ("what is nvidia doing", "../../secrets"):
            with self.subTest(cmd), self.assertRaisesRegex(D.NoData, "type NEW"):
                T.run(cmd)

    def test_only_this_machine(self):
        c = T.app.test_client()
        self.assertEqual(c.get("/api?cmd=HELP", headers={"Host": "127.0.0.1:8777"}).status_code, 200)
        self.assertEqual(c.get("/api?cmd=HELP", headers={"Host": "evil.example"}).status_code, 403)
        self.assertEqual(c.get("/api?cmd=HELP", headers={"Host": "127.0.0.1:8777", "Sec-Fetch-Site": "cross-site"}).status_code, 403)


class Alerts(unittest.TestCase):
    def test_hits(self):
        def bars(px, prev, day):
            d = pd.DataFrame({"close": [prev, px]})
            d.attrs = {"price": px, "as_of": day}
            return lambda *a: d
        real = D.bars
        try:
            for kind, level, px, prev, day, want in (("below", 120, 119, 125, "now", True), ("below", 120, 121, 125, "now", False),
                                                     ("above", 140, 141, 139, "now", True), ("move", 5, 94, 100, "now", True),
                                                     ("move", 5, 96, 100, "now", False), ("move", 5, 94, 100, "2000-01-03 16:00 NY", False)):
                D.bars = bars(px, prev, D.stamp() if day == "now" else day)
                with self.subTest((kind, level, px, day)):
                    self.assertEqual(bool(alerts.hit({"sym": "X", "kind": kind, "level": level})), want)
        finally:
            D.bars = real


if __name__ == "__main__":
    unittest.main()
