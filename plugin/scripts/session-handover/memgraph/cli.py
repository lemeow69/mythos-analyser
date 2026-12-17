"""CLI fallback: python3 -m memgraph.cli <tool> [--json '{...}']  (tool name with or without mem_)."""
import argparse
import json
import sys

from .tools import TOOLS, call_tool


def main(argv=None):
    ap = argparse.ArgumentParser(prog="memgraph", description="Session memory graph CLI")
    ap.add_argument("tool", choices=sorted({t["name"][4:] for t in TOOLS} | {t["name"] for t in TOOLS}))
    ap.add_argument("--json", default="{}", help="tool arguments as JSON")
    a = ap.parse_args(argv)
    name = a.tool if a.tool.startswith("mem_") else "mem_" + a.tool
    try:
        print(call_tool(name, json.loads(a.json)))
    except Exception as e:
        print("%s: %s" % (type(e).__name__, e), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
