"""The whole terminal as one tool for any AI that speaks MCP (Claude Code, Claude Desktop, Cursor, ...).

    claude mcp add terminal -- python /path/to/mcp_server.py

Then ask the model anything that needs the terminal, e.g. "check ECO before you size this trade".
It calls the same run() the screen uses, so the AI sees exactly what you see, with source and time.
Plain JSON-RPC over stdin/stdout, no extra packages.
"""
import json, sys

import terminal

TOOLS = [{
    "name": "terminal",
    "description": ("Run one command on a market terminal that uses Bloomberg's function names, and get the panel back as JSON "
                    "with its source and as_of time. On a ticker: 'NVDA GP' daily prices, 'NVDA GIP' intraday, 'NVDA DES' company, "
                    "size and P/E, 'NVDA FA' financials from SEC filings, 'NVDA ERN' earnings dates and reactions, "
                    "'NVDA OMON' options, 'NVDA CN' news, 'NVDA RISK'. Markets: 'ECO' economic calendar, 'WEI' world markets, "
                    "'GC' Treasury curve, 'FRED UNRATE' any economic series, 'EQS growth 20 margin 10 revenue 500' screener, "
                    "'COMP NVDA AMD SPY', 'PORT NVDA KO GLD', 'PM FED' Polymarket odds. 'HELP' lists everything, including panels "
                    "the user had written. 'NEW <what to show>' writes a new panel and can take a minute."),
    "inputSchema": {"type": "object", "properties": {"command": {"type": "string"}}, "required": ["command"]},
}]


def short(panel, limit=40000):
    """Panels as the model needs them: no source code, and a long series thinned until the JSON fits whole."""
    panel = {k: v for k, v in panel.items() if k not in ("code", "levels")}
    if panel["type"] == "candles":
        panel["cols"] = ["time", "open", "high", "low", "close", "volume"]
        panel["data"] = [[b["time"], *(round(b[k], 4) for k in ("open", "high", "low", "close")), int(b["volume"])] for b in panel["data"]][-130:]
        panel["ma"] = {k: v[-1:] for k, v in panel["ma"].items()}
    while len(json.dumps(panel, default=str)) > limit and panel["type"] == "lines" and len(panel["x"]) > 20:
        panel["x"], panel["data"] = panel["x"][::-2][::-1], {k: v[::-2][::-1] for k, v in panel["data"].items()}
    return json.dumps(panel, default=str)


def reply(msg_id, result=None, error=None):
    out = {"jsonrpc": "2.0", "id": msg_id}
    out.update({"error": error} if error else {"result": result})
    stdout = sys.__stdout__
    stdout.write(json.dumps(out, default=str) + "\n")
    stdout.flush()


def handle(m):
    method, mid = m.get("method"), m.get("id")
    if mid is None:                                # a notification, nothing to answer
        return
    if method == "initialize":
        reply(mid, {"protocolVersion": m.get("params", {}).get("protocolVersion", "2025-06-18"),
                    "capabilities": {"tools": {}}, "serverInfo": {"name": "terminal", "version": "1.0"}})
    elif method == "tools/list":
        reply(mid, {"tools": TOOLS})
    elif method == "tools/call":
        cmd = m["params"].get("arguments", {}).get("command", "HELP")
        try:
            reply(mid, {"content": [{"type": "text", "text": short(terminal.run(cmd))}]})
        except Exception as e:
            text = str(e) if isinstance(e, terminal.D.NoData) else f"{type(e).__name__}: {e}"
            reply(mid, {"content": [{"type": "text", "text": text}], "isError": True})
    elif method == "ping":
        reply(mid, {})
    else:
        reply(mid, error={"code": -32601, "message": f"unknown method {method}"})


if __name__ == "__main__":
    out, sys.stdout = sys.stdout, sys.stderr       # nothing but JSON-RPC may reach stdout
    out.reconfigure(encoding="utf-8")
    sys.stdin.reconfigure(encoding="utf-8")
    for line in sys.stdin:
        try:
            handle(json.loads(line))
        except ValueError:
            continue                               # an empty or broken line is not worth dying for
