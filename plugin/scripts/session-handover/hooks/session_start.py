#!/usr/bin/env python3
"""SessionStart hook: sweep un-archived transcripts, refresh team notes, print the brief.
The code index refresh runs detached so startup never waits on a large repo."""
import os
import sqlite3
import subprocess
import sys
import json
import time
from datetime import datetime
from pathlib import Path

from _common import guarded, log, read_payload, project_root, db  # noqa: E402
from memgraph import brief, capture, mdgraph  # noqa: E402

BUDGET_S = 20


def _grew(path, updated):
    """True if the transcript changed after we last archived it (e.g. SessionEnd never ran)."""
    try:
        return path.stat().st_mtime > datetime.fromisoformat(updated).timestamp()
    except (TypeError, ValueError, OSError):
        return True


def main():
    t0 = time.time()
    p = read_payload()
    cwd = p.get("cwd") or os.getcwd()
    root = project_root(p)
    conn = db.connect(root)
    tp = p.get("transcript_path")
    current = p.get("session_id")
    try:
        if tp:
            known = {r[0]: r[1] for r in conn.execute("select id, updated from sessions")}
            for f in sorted(Path(tp).parent.glob("*.jsonl"), key=lambda x: x.stat().st_mtime):
                if time.time() - t0 > BUDGET_S:
                    break
                sid = f.stem
                if sid == current:
                    continue
                if sid in known and not _grew(f, known[sid]):
                    continue
                capture.archive_session(conn, sid, str(f))  # idempotent: only new chunks are added
        mdgraph.sync_team(conn, root, Path(cwd))
    except sqlite3.OperationalError as e:
        # Another chat holds the write lock. The sweep is retried at the next start; the brief
        # below needs only reads, so it must still be printed.
        conn.rollback()
        log("session start: skipped archive sweep (%s)" % e)
    out = brief.build_brief(conn, root, current=current)
    conn.close()
    scripts = str(Path(__file__).resolve().parent.parent)
    subprocess.Popen([sys.executable, "-m", "memgraph.cli", "reindex", "--json", json.dumps({"cwd": str(root)})],
                     cwd=scripts, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     start_new_session=True, env=dict(os.environ, PYTHONPATH=scripts))
    print("# Session memory (session-handover)\n")
    print(out)


if __name__ == "__main__":
    guarded(main)
