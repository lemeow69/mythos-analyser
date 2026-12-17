#!/usr/bin/env python3
"""Entry point for the bundled session memory (the session-handover and map-repo skills).

    session-memory.py hook session_start|archive|after_pull     hook payload on stdin
    session-memory.py mcp                                       the memgraph MCP server

The code it starts lives in scripts/session-handover/, copied from the session-handover
repository (see SOURCE there). This file is the plugin's own and decides whether to start it:

- ULTRONALYSER_MEMORY=off turns the session memory off: hooks do nothing, the server offers no tools.
- A machine that also has the standalone session-handover install keeps using that one. Its
  hooks are in ~/.claude/settings.json and its server in ~/.claude.json; running both would
  print the start-of-chat brief twice and list every mem_* tool twice.

A hook must never break the session, so every path out of here exits 0.
"""
import json
import os
import re
import sys
from pathlib import Path

CODE = Path(__file__).resolve().parent / "session-handover"
HOOKS = ("session_start", "archive", "after_pull")
STANDALONE_HOOK = re.compile(r"hooks/(?:%s)\.py" % "|".join(HOOKS))


def switched_off():
    return os.environ.get("ULTRONALYSER_MEMORY", "").strip().lower() == "off"


def _json(path):
    try:
        data = json.loads(path.read_text())
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def standalone_hooks():
    """True if ~/.claude/settings.json already runs session-handover hooks from somewhere else."""
    hooks = _json(Path.home() / ".claude" / "settings.json").get("hooks")
    for entries in (hooks.values() if isinstance(hooks, dict) else []):
        for entry in (entries if isinstance(entries, list) else []):
            for h in (entry.get("hooks") if isinstance(entry, dict) else None) or []:
                cmd = h.get("command") if isinstance(h, dict) else None
                if isinstance(cmd, str) and STANDALONE_HOOK.search(cmd) and str(CODE) not in cmd:
                    return True
    return False


def standalone_server():
    """True if ~/.claude.json already registers a memgraph server from somewhere else."""
    servers = _json(Path.home() / ".claude.json").get("mcpServers")
    server = servers.get("memgraph") if isinstance(servers, dict) else None
    return bool(server) and str(CODE) not in json.dumps(server)


def run_hook(name):
    if name not in HOOKS or switched_off() or standalone_hooks():
        return
    script = CODE / "hooks" / (name + ".py")
    os.execv(sys.executable, [sys.executable, str(script)])  # same process, same stdin: the hook as shipped


def run_server():
    sys.path.insert(0, str(CODE))
    import mcp_server
    if switched_off() or standalone_server():
        mcp_server.TOOLS = []  # stay connected but offer nothing, instead of showing up as a failed server
    mcp_server.main()


def main(argv):
    if len(argv) >= 3 and argv[1] == "hook":
        try:
            run_hook(argv[2])
        except Exception:
            pass
    elif len(argv) >= 2 and argv[1] == "mcp":
        run_server()


if __name__ == "__main__":
    main(sys.argv)
