#!/usr/bin/env python3
"""PreCompact / SessionEnd hook: archive the transcript losslessly into the local graph."""
from _common import guarded, read_payload, project_root, db  # noqa: E402
from memgraph import capture  # noqa: E402


def main():
    p = read_payload()
    root = project_root(p)
    conn = db.connect(root)
    n = capture.archive_session(conn, p["session_id"], p["transcript_path"])
    conn.close()
    if p.get("hook_event_name") == "PreCompact":
        print("Context is being compacted. Session archived losslessly (%d new chunks). Run /session-handover now "
              "to record decisions, tasks, dead ends and next step before detail is lost." % n)
    else:
        print("session-handover: archived %d new chunks." % n)


if __name__ == "__main__":
    guarded(main)
