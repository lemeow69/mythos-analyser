#!/usr/bin/env python3
"""memgraph MCP server: newline-delimited JSON-RPC 2.0 over stdio, stdlib only."""
import json
import os
import sys
import traceback

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from memgraph.tools import TOOLS, call_tool  # noqa: E402

DEFAULT_PROTOCOL = "2025-06-18"


def _out(msg):
    sys.stdout.write(json.dumps(msg, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def handle(msg):
    mid = msg.get("id")
    method = msg.get("method")
    params = msg.get("params") or {}
    if mid is None:
        return None  # notification
    if method == "initialize":
        res = {"protocolVersion": params.get("protocolVersion") or DEFAULT_PROTOCOL,
               "capabilities": {"tools": {}},
               "serverInfo": {"name": "memgraph", "version": "0.1.0"}}
    elif method == "ping":
        res = {}
    elif method == "tools/list":
        res = {"tools": TOOLS}
    elif method == "tools/call":
        try:
            text = call_tool(params.get("name"), params.get("arguments") or {})
            res = {"content": [{"type": "text", "text": text}], "isError": False}
        except Exception as e:  # tool errors are results, never crashes
            traceback.print_exc(file=sys.stderr)
            res = {"content": [{"type": "text", "text": "%s: %s" % (type(e).__name__, e)}], "isError": True}
    else:
        return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": "Method not found: %s" % method}}
    return {"jsonrpc": "2.0", "id": mid, "result": res}


def main():
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except ValueError:
            _out({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}})
            continue
        if not isinstance(msg, dict):
            _out({"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid Request"}})
            continue
        try:
            reply = handle(msg)
        except Exception as e:
            traceback.print_exc(file=sys.stderr)
            reply = {"jsonrpc": "2.0", "id": msg.get("id"), "error": {"code": -32603, "message": str(e)}}
        if reply is not None:
            _out(reply)


if __name__ == "__main__":
    main()
