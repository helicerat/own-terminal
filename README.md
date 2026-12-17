# own-terminal

A Bloomberg-style terminal built from free data and open-source code, with a command that writes the panels it doesn't have yet.

![The terminal](docs/overview.png)

`NEW` writes a panel from 1 sentence, checks it and keeps it as a command:

![NEW writing a panel](docs/new.png)

```
git clone https://github.com/helicerat/own-terminal
cd own-terminal
pip install -r requirements.txt
python terminal.py          # open http://127.0.0.1:8777
```

Python 3.10 or newer. Type the way a Bloomberg user types: `NVDA US Equity GP <GO>`, or just `NVDA GP`.

| on a ticker | what you get | data |
|---|---|---|
| `NVDA GP`, `NVDA GP 5y` | price chart, volume, 50 and 200 day averages, most traded price | Yahoo Finance |
| `NVDA GIP` | intraday chart with VWAP, last 5 sessions | Yahoo Finance |
| `NVDA DES` | company page: size, P/E on the last 4 quarters, next earnings, filings | SEC EDGAR, Yahoo Finance |
| `NVDA FA` | 5 years of financials plus the last 4 quarters, changed numbers marked | SEC EDGAR |
| `NVDA ERN` | next earnings, the last 8 releases and the move after each | SEC EDGAR 8-K, Yahoo Finance |
| `NVDA OMON` | options around the price and the move they expect | Yahoo Finance |
| `NVDA CN` | news | Yahoo Finance RSS |
| `NVDA RISK` | volatility, drawdown, VaR | math on Yahoo prices |
| `NVDA DESK`, `NVDA BUFFETT`, `NVDA WHY` | AI panels | a model reading this terminal |

| markets | what you get | data |
|---|---|---|
| `ECO` | Fed, GDP and PCE dates, the last CPI, jobs and rates | Federal Reserve, BEA, FRED |
| `WEI` | world markets | Yahoo Finance |
| `GC` | Treasury curve today and a month ago | US Treasury |
| `FRED UNRATE` | any economic series as a chart | FRED |
| `EQS growth 20 margin 10 revenue 500` | screen every SEC filer, the top 30 checked against their own 10-K | SEC EDGAR |
| `COMP NVDA AMD SPY` | several tickers on one chart | Yahoo Finance |
| `PORT NVDA AAPL KO` | risk parity weights | math on Yahoo prices |
| `PM FED` | Polymarket odds on a topic | Polymarket |
| `ALERT NVDA below 120`, `ALERT NVDA off` | watches a price and writes to Telegram | Yahoo Finance |

| your own | |
|---|---|
| `NEW <what you want to see>` | writes a panel and keeps it as a command |
| `EDIT DROPWEEK add 20 days later` | changes a panel, the old version stays as `.bak` |
| `DELETE DROPWEEK` | removes a panel, also kept as `.bak` |

Arrow up brings back the last command, Alt+1 to Alt+4 picks a pane. Prices refresh every minute, and the page remembers what was open.

## For your bot and your AI

- `GET http://127.0.0.1:8777/api?cmd=NVDA%20OMON` returns the same panel as JSON, with `source` and `as_of`.
- `python examples/bot_gate.py NVDA` is a gate a bot can call before a trade. It blocks on a closed market, near earnings, Fed and GDP dates, on a big expected move, and when there is no data.
- `claude mcp add terminal -- python /path/to/mcp_server.py` gives Claude Code (or any MCP client) one tool, `terminal`, that runs any command.

## Keys, all optional

Copy `.env.example` to `.env`.

- `SEC_USER_AGENT`: the SEC asks every client to say who it is, e.g. `your-name your@email.com`.
- `FRED_API_KEY`: free at fred.stlouisfed.org, adds CPI and jobs report dates to `ECO`.
- `ANTHROPIC_API_KEY`: only if you don't use Claude Code. Without it the AI panels and `NEW` call `claude -p`, so run `claude auth login` once.
- `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`: for `ALERT`.

## What NEW can and can't do

Generated code is read as a syntax tree before it runs, runs in its own process without your keys, has 90 seconds, and must return a panel with a source and a time. This is a fence and not a sandbox: run the terminal on your own machine, keep it on 127.0.0.1, and read the files in `panels/`. `python tests.py` checks the fence, the filings math and the command line without a network.

Yahoo's data is unofficial and can be delayed. Not investment advice. Not affiliated with Bloomberg, TradingView, Anthropic, Polymarket, the SEC or any project named here.

| piece | from | license |
|---|---|---|
| charts | tradingview/lightweight-charts | Apache-2.0 |
| risk parity weights | PyPortfolio/PyPortfolioOpt | MIT |
| risk formulas | ranaroussi/quantstats | Apache-2.0 |
| 4 analyst briefs | TauricResearch/TradingAgents | Apache-2.0 |
| Buffett persona | virattt/ai-hedge-fund | MIT |

Their licenses are in `vendor/licenses`. The rest is MIT.
