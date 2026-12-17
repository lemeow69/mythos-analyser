"""Lossless, deterministic capture of Claude Code transcript JSONL into SQLite."""
import json
import os
import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote
from typing import List

from . import db
from .redact import redact

EDIT_TOOLS = ("Edit", "Write", "MultiEdit", "NotebookEdit")
BINARY_BLOCKS = ("image", "document")
NOTE_TYPES = ("goal", "next_step", "task", "decision", "gotcha", "dead_end", "question", "standard")


_CWD_FIELD = re.compile(r'"cwd"\s*:\s*("(?:[^"\\]|\\.)*")')


def _project_dir_name(path):
    """How Claude Code names the folder it files a project's transcripts under."""
    return re.sub(r"[^A-Za-z0-9]", "-", path)


def launch_cwd(transcript_path, max_lines=200):
    """The folder a chat was started in. Claude Code files each transcript under a folder named
    after the launch folder, so a cwd on record that encodes to that name wins: a resumed chat
    begins with history recorded wherever the earlier chat ran. Otherwise the first cwd on record
    (within the first `max_lines` lines)."""
    if not transcript_path:
        return None
    want = os.path.basename(os.path.dirname(str(transcript_path)))
    first, seen = None, set()
    try:
        with open(transcript_path, encoding="utf-8", errors="replace") as f:
            for i, line in enumerate(f):
                if '"cwd"' not in line:
                    continue
                if first is None and i < max_lines:
                    try:
                        first = json.loads(line).get("cwd") or None
                    except (ValueError, AttributeError):
                        first = None
                    if first and _project_dir_name(first) == want:
                        return first
                    if first:
                        seen.add(first)
                    continue
                if not want.startswith("-"):  # not a Claude Code project folder: nothing to match against
                    if first is not None or i >= max_lines:
                        break
                    continue
                m = _CWD_FIELD.search(line)
                if not m or m.group(1) in seen:
                    continue
                seen.add(m.group(1))
                try:
                    cwd = json.loads(m.group(1))
                except ValueError:
                    continue
                if _project_dir_name(cwd) == want:
                    return cwd
    except OSError:
        pass
    return first


def _flatten(content):
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for b in content:
            if isinstance(b, dict):
                if b.get("type") == "text":
                    parts.append(b.get("text", ""))
                elif b.get("type") in BINARY_BLOCKS:
                    parts.append("[%s]" % b["type"])
                else:
                    parts.append(json.dumps(b, ensure_ascii=False))
            else:
                parts.append(str(b))
        return "\n".join(parts)
    return json.dumps(content, ensure_ascii=False)


def parse_transcript(path):
    """Return one chunk per content block of every user/assistant line."""
    chunks = []
    try:
        f = open(path, encoding="utf-8", errors="replace")
    except OSError:
        return chunks
    with f:
        for turn, line in enumerate(f):
            try:
                o = json.loads(line)
            except ValueError:
                continue
            if not isinstance(o, dict) or o.get("type") not in ("user", "assistant"):
                continue
            msg = o.get("message")
            if not isinstance(msg, dict):
                continue
            role = msg.get("role") or o["type"]
            ts = o.get("timestamp", "")
            content = msg.get("content")
            if isinstance(content, str):
                chunks.append({"turn": turn, "part": 0, "role": role, "kind": "text", "text": content, "ts": ts})
                continue
            if not isinstance(content, list):
                continue
            for part, b in enumerate(content):
                if not isinstance(b, dict):
                    continue
                t = b.get("type")
                if t == "text":
                    kind, text = "text", b.get("text", "")
                elif t == "thinking":
                    kind, text = "thinking", b.get("thinking", "")
                elif t == "tool_use":
                    kind = "tool_use"
                    text = "%s %s" % (b.get("name", ""), json.dumps(b.get("input", {}), ensure_ascii=False))
                elif t == "tool_result":
                    kind = "tool_result"
                    text = _flatten(b.get("content"))
                    if b.get("is_error"):
                        text = "[ERROR] " + text
                elif t in BINARY_BLOCKS:  # base64 payloads are useless for search and were most of the db
                    kind, text = t, "[%s]" % t
                else:
                    kind, text = t or "other", json.dumps(b, ensure_ascii=False)
                if not text:
                    continue
                chunks.append({"turn": turn, "part": part, "role": role, "kind": kind, "text": text, "ts": ts})
    return chunks


def _tool(chunk):
    name, _, rest = chunk["text"].partition(" ")
    try:
        return name, json.loads(rest)
    except ValueError:
        return name, {}


def extract_facts(chunks, raw_path):
    files, commands, errors = set(), [], []
    for c in chunks:
        if c["kind"] == "tool_use":
            name, inp = _tool(c)
            if name in EDIT_TOOLS:
                fp = inp.get("file_path") or inp.get("notebook_path")
                if fp:
                    files.add(fp)
            elif name == "Bash" and inp.get("command"):
                commands.append(inp["command"])
        elif c["kind"] == "tool_result" and c["text"].startswith("[ERROR] "):
            errors.append(c["text"][8:308])
    return {"files": sorted(files), "commands": commands, "errors": errors}


def _rel(path, root):
    try:
        return str(Path(path).resolve().relative_to(Path(root).resolve()))
    except (ValueError, OSError):
        return path


def _ts(s):
    try:
        s = (s or "").strip()
        d = datetime.fromisoformat(s[:-1] + "+00:00" if s.endswith("Z") else s)
        return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def mark_recorded(conn, session_id):
    """Set a session's ingest state from what is already recorded. Handover writes notes that cite
    the session (sources: session:<id>), from context; every turn before the newest such note
    needs no ingest, so the cursor moves past it. Returns how many chunks are still unread."""
    cites = re.compile(r"session:%s(?![\w-])" % re.escape(session_id))
    sql = "select sources, updated from nodes where type in (%s) and sources like ?" % ",".join("?" * len(NOTE_TYPES))
    args = NOTE_TYPES + ("%session:" + session_id + "%",)
    rows = [tuple(r) for r in conn.execute(sql, args)]
    root = conn.execute("select value from meta where key='root'").fetchone()
    for f, _ in (db.nested_dbs(root[0]) if root else []):  # handover may have been written to a nested repo's memory
        try:
            c = sqlite3.connect("file:%s?mode=ro" % quote(str(f)), uri=True, timeout=0.2)
            try:
                rows += c.execute(sql, args).fetchall()
            finally:
                c.close()
        except sqlite3.Error:
            continue
    cited = max((t for t in (_ts(u) for s, u in rows if cites.search(s or "")) if t), default=None)
    cur = conn.execute("select last_chunk_id from ingest_cursor where session_id=?", (session_id,)).fetchone()
    last = cur[0] if cur else 0
    if cited is not None:
        moved = last
        for r in conn.execute("select id, ts from chunks where session_id=? and id>? order by id", (session_id, last)):
            t = _ts(r["ts"])
            if t is None or t > cited:
                break
            moved = r["id"]
        if moved != last:
            last = moved
            conn.execute("insert into ingest_cursor(session_id,last_chunk_id) values(?,?) on conflict(session_id) "
                         "do update set last_chunk_id=excluded.last_chunk_id", (session_id, last))
    left = conn.execute("select count(*) from chunks where session_id=? and id>?", (session_id, last)).fetchone()[0]
    status = "pending_ingest" if left else "ingested"
    conn.execute("update sessions set status=? where id=? and status is not ?", (status, session_id, status))
    conn.execute("update nodes set status=? where id=? and status is not ?", (status, "session:%s" % session_id, status))
    conn.commit()
    return left


def archive_session(conn, session_id, transcript_path):
    chunks = parse_transcript(transcript_path)
    if not chunks and conn.execute("select 1 from sessions where id=?", (session_id,)).fetchone() is None:
        return 0  # a chat with no turns: nothing to remember, and nothing to nag about ingesting
    count = lambda: conn.execute("select count(*) from chunks where session_id=?", (session_id,)).fetchone()[0]
    before = count()
    for c in chunks:
        conn.execute(
            "insert or ignore into chunks(session_id,turn,part,role,kind,text,ts) values(?,?,?,?,?,?,?)",
            (session_id, c["turn"], c["part"], c["role"], c["kind"], redact(c["text"]), c["ts"]))
    new = count() - before
    t = db.now()
    prev = conn.execute("select status from sessions where id=?", (session_id,)).fetchone()
    status = "pending_ingest" if (prev is None or new > 0) else prev["status"]
    turns = (max(c["turn"] for c in chunks) + 1) if chunks else 0
    conn.execute(
        """insert into sessions(id,transcript_path,status,turn_count,started,updated) values(?,?,?,?,?,?)
           on conflict(id) do update set transcript_path=excluded.transcript_path, status=?,
             turn_count=excluded.turn_count, updated=excluded.updated""",
        (session_id, transcript_path, status, turns, t, t, status))
    conn.commit()
    root_row = conn.execute("select value from meta where key='root'").fetchone()
    root = root_row[0] if root_row else os.getcwd()
    facts = extract_facts(chunks, transcript_path)
    sid = "session:%s" % session_id
    existing = db.get_node(conn, sid)
    body = "turns=%d commands=%d errors=%d files=%d\n" % (turns, len(facts["commands"]), len(facts["errors"]), len(facts["files"]))
    if facts["errors"]:
        body += "last error: " + redact(facts["errors"][-1][:200])
    first_user = next((c["text"] for c in chunks if c["role"] == "user" and c["kind"] == "text"), "")
    title = existing["node"]["title"] if existing else (redact(first_user[:80]) or session_id)
    db.add_node(conn, "session", title, body=body, status=status, node_id=sid,
                sources="%s#turns 0-%d" % (sid, max(turns - 1, 0)))
    for fp in facts["files"]:
        rel = _rel(fp, root)
        fid = "file:%s" % rel
        if conn.execute("select 1 from nodes where id=?", (fid,)).fetchone() is None:
            db.add_node(conn, "file", rel, status="tracked", origin="code", node_id=fid)
        db.link(conn, sid, fid, "touches")
    mark_recorded(conn, session_id)
    return new
