"""Shared hook plumbing: never fail the session, log errors."""
import json
import os
import sys
import traceback
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from memgraph import db  # noqa: E402
from memgraph.capture import launch_cwd  # noqa: E402


def read_payload():
    return json.loads(sys.stdin.read() or "{}")


def project_root(payload):
    """One memory per project: key it by where the chat was launched, not by the folder it has
    cd'd into since. (The payload's cwd follows `cd`, which used to split one workspace's memory
    across a database per subfolder and copy every transcript into each of them.)"""
    cwd = (os.environ.get("CLAUDE_PROJECT_DIR") or launch_cwd(payload.get("transcript_path"))
           or payload.get("cwd") or os.getcwd())
    return db.repo_root(cwd)


LOG_MAX_BYTES = 512 * 1024


def log(text):
    """Append to ~/.claude/memgraph/hook.log, keeping only the newest half once it passes the cap."""
    try:
        p = db.home()
        p.mkdir(parents=True, exist_ok=True)
        path = p / "hook.log"
        try:
            if path.stat().st_size > LOG_MAX_BYTES:
                data = path.read_bytes()[-LOG_MAX_BYTES // 2:]
                path.write_bytes(data[data.find(b"\n") + 1:])
        except OSError:
            pass
        fd = os.open(str(path), os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
        with os.fdopen(fd, "a") as f:
            f.write("%s %s\n%s\n" % (datetime.now().isoformat(), os.path.basename(sys.argv[0]), text))
    except Exception:
        pass


def guarded(fn):
    try:
        fn()
    except Exception:
        log(traceback.format_exc())
    sys.exit(0)
