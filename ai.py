"""Panels with a model inside. The model reads only what the terminal hands it: the same panels you see.

The model is called through Claude Code (`claude -p`) if you are signed in, or through the Anthropic API if
ANTHROPIC_API_KEY is set in .env.
"""
import json, os, re, shutil, subprocess
from pathlib import Path

import data as D
from functions import ECO, ERN, FA, OMON, name_line, panel, pe, risk_stats

ROOT = Path(__file__).parent
VENDOR = ROOT / "vendor"
MODEL = "claude-opus-5-5"          # one line to change the model
SIGN_IN = "This command needs a model. Run `claude auth login` once, or put ANTHROPIC_API_KEY in .env"


def ask(prompt, system="You write for a market terminal. Plain English text, no markdown."):
    if os.getenv("ANTHROPIC_API_KEY"):
        return ask_api(prompt, system)
    exe = shutil.which("claude")
    if not exe:
        raise D.NoData(SIGN_IN)
    # no tools, and none of your own Claude Code settings: the prompt is all the model gets
    r = subprocess.run([exe, "-p", "--model", MODEL, "--tools", "", "--safe-mode", "--no-session-persistence",
                        "--system-prompt", system],
                       input=prompt, capture_output=True, text=True, encoding="utf-8", timeout=300, cwd=str(ROOT / "panels"))
    if r.returncode:
        why = (r.stderr.strip() or r.stdout.strip())[-400:]
        raise D.NoData(SIGN_IN) if re.search(r"authenticat|log ?in|sign in|api key", why, re.I) else RuntimeError(why)
    return r.stdout.strip()


def ask_api(prompt, system):
    import anthropic
    try:
        m = anthropic.Anthropic(timeout=300).messages.create(
            model=MODEL, max_tokens=16000, system=system, messages=[{"role": "user", "content": prompt}])
    except anthropic.AuthenticationError:
        raise D.NoData("The Anthropic API refused the key in .env") from None
    except anthropic.RateLimitError:
        raise D.NoData("The Anthropic API is limiting requests, try again in a minute") from None
    if m.stop_reason in ("refusal", "max_tokens"):
        raise RuntimeError("the model declined this request" if m.stop_reason == "refusal" else "the answer was cut off at the limit")
    return "".join(b.text for b in m.content if b.type == "text").strip()


def part(fn, *args):
    """One panel as plain rows. A panel that has no data says so, and the model is told."""
    try:
        p = fn(*args)
        return {"source": p["source"], "as_of": p["as_of"],
                "rows": [{"title": s["title"], "cols": s.get("cols"), "rows": s["rows"]} for s in p["sections"] if "rows" in s]}
    except Exception as e:
        return f"no data: {e}"


def context(sym):
    """Everything an AI panel is allowed to know, with the time it was true. The math is done here, in code:
    a model that has to compute a percentage in its head will sooner or later get one wrong."""
    df = D.bars(sym)
    day = df.close.pct_change()
    omon = part(OMON, sym)
    return json.dumps({
        "name": df.attrs["name"], "price": df.attrs["price"], "as_of": df.attrs["as_of"], "pe": pe(sym)[1],
        "last_10_sessions": {str(d.date()): f"{df.close[d]:.2f} ({day[d]:+.1%})" for d in df.index[-10:]},
        "change_over_these_sessions": f"{df.close.iloc[-1] / df.close.iloc[-11] - 1:+.1%}",
        "risk_1y": dict(risk_stats(df.adjclose)),
        "financials": part(FA, sym), "earnings": part(ERN, sym),
        "options": omon["rows"][0]["title"] if isinstance(omon, dict) else omon,
        "macro": part(ECO), "headlines": D.headlines(sym, 10)}, ensure_ascii=False)


def DESK(sym):
    """4 AI analysts on one stock: equity, macro, quant and risk."""
    sym = D.ticker(sym)
    briefs = "\n\n".join(p.read_text(encoding="utf-8") for p in sorted((VENDOR / "tradingagents/agents").glob("*.md")))
    text = ask(f"{briefs}\n\nYou are all 4 analysts above, working on {sym}. The tools they name are not available: "
               f"use only the data below. Give 4 paragraphs of at most 45 words, one per analyst, starting with the "
               f"analyst's name in capitals, then one line starting with OPEN QUESTION. Quote numbers exactly as given "
               f"and don't compute new ones.\n\n{context(sym)}")
    return panel("text", f"{name_line(sym)}  DESK  4 analysts", f"{MODEL} reading this terminal", D.stamp(), data=text)


def BUFFETT(sym):
    """A Buffett-style opinion. It may refuse to pick a side."""
    sym = D.ticker(sym)
    src = (VENDOR / "ai-hedge-fund/buffett.py").read_text(encoding="utf-8")
    persona = re.search(r'return """(.+?)"""', src, re.S).group(1)
    out = ask(f"{persona}\n\nQuote numbers exactly as given and don't compute new ones.\n\nDATA FOR {sym}\n{context(sym)}")
    try:
        j = json.loads(out[out.index("{"): out.rindex("}") + 1])
        out = f"{j['signal'].upper()}  {j['confidence']}\n\n{j['reasoning']}"
    except (ValueError, KeyError):
        pass                                       # not the format we asked for, show what it wrote
    return panel("text", f"{name_line(sym)}  BUFFETT", f"{MODEL} reading this terminal", D.stamp(), data=out)


def WHY(sym):
    """What moved a stock, tied to headlines. No headline, no reason."""
    sym = D.ticker(sym)
    text = ask(f"In at most 6 short lines, say what moved {sym} in the last sessions. Every reason must point at one "
               f"of the headlines below, with its time. A headline published after a move can't explain it. If no headline "
               f"explains a move, write: no reported cause. Quote numbers exactly as given and don't compute new ones.\n\n{context(sym)}")
    return panel("text", f"{name_line(sym)}  WHY", f"{MODEL} reading this terminal", D.stamp(), data=text)
