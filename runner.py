"""Runs 1 generated panel in its own process: python runner.py panels/dropweek.py NVDA 5

new.py starts it with a time limit it can enforce (a stuck thread can't be killed, a process can) and without your
keys in its environment. The panel comes back as 1 line of JSON.
"""
import json, sys, types
from pathlib import Path


def main(path, *args):
    import new
    out = sys.stdout
    sys.stdout = sys.stderr                        # a stray print() in a panel must not end up in the JSON
    code = Path(path).read_text(encoding="utf-8")
    new.check(code)
    mod = types.ModuleType("panel_code")
    exec(compile(code, str(path), "exec"), mod.__dict__)       # the same text that was just checked
    try:
        result = {"panel": new.validate(new.plain(mod.run(new.Api, *args)))}
    except Exception as e:
        result = {"error": f"{type(e).__name__}: {e}"}
    out.write(json.dumps(result, ensure_ascii=True))


if __name__ == "__main__":
    main(*sys.argv[1:])
