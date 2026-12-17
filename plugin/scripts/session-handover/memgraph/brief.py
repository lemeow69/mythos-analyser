"""Build the compact session-start brief (hard token cap)."""
import os
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import quote

from .capture import NOTE_TYPES

FOOTER = "_Use mem_node/mem_search/mem_trace for detail; do not reread files blindly._"
OPEN = ("open", "in_progress", "blocked")


def _est(text):
    """Rough token count: ~4 chars per token for ASCII, about one per character for CJK and the like."""
    ascii_chars = len(text.encode("ascii", "ignore"))
    return ascii_chars // 4 + (len(text) - ascii_chars)


TITLE_MAX = 120


def _clip(s, n=TITLE_MAX):
    s = (s or "").replace("\n", " ")
    return s if len(s) <= n else s[: n - 1] + "…"


def _line(r):
    return "- [%s] %s (%s)" % (_clip(r["id"], 80), _clip(r["title"]), r["status"])


def _q(conn, sql, args=()):
    return conn.execute(sql, args).fetchall()


MAP_SUGGEST_MIN_CODE_FILES = 20


def _repo_map_lines(conn, root, next_step):
    from . import codeindex, repomap
    if not _q(conn, "select 1 from modules limit 1"):
        ncode = sum(1 for (p,) in _q(conn, "select path from code_files") if Path(p).suffix in codeindex.CODE_EXT)
        if ncode >= MAP_SUGGEST_MIN_CODE_FILES:
            return ["- No repo map yet (%d code files). Suggest /map-repo in a fresh chat: later chats then read short module notes instead of exploring." % ncode]
        return []
    pl = repomap.plan(conn, root, reindex=False)
    stale = [m["module"] for m in pl["modules"] if m["state"] == "stale"]
    st = "%d stale%s" % (len(stale), (": " + ", ".join(stale[:5]) + (" …" if len(stale) > 5 else "")) if stale else "")
    lines = ["- %d module(s) mapped (%s, %d unmapped)%s: read mem_map before exploring code%s"
             % (pl["mapped"], st, pl["unmapped"], "" if pl["overview"] else ", no overview yet",
                "; /map-repo --update refreshes stale notes" if stale or pl["unmapped"] else "")]
    if next_step is not None:
        mods = repomap.modules_for(conn, root, "%s %s" % (next_step["title"], next_step["body"] or ""))
        if mods:
            lines.append("- Next step is in %s: read %s first" % (", ".join(mods[:3]), ", ".join("mem_map {module: %s}" % m for m in mods[:3])))
    return lines


def live_session(current=None):
    """Id of the chat that is asking, when known: it is recorded from context, never offered for ingest."""
    return current or os.environ.get("CLAUDE_CODE_SESSION_ID") or ""


def _unread(conn, current=None):
    """Sessions that still have transcript nobody turned into notes, newest first. `current`
    (the chat that is asking) is left out."""
    return _q(conn, """select s.id, s.turn_count, s.updated, n.title from sessions s
                       left join nodes n on n.id = 'session:' || s.id
                       where s.status = 'pending_ingest' and s.id != ? and exists(
                         select 1 from chunks c where c.session_id = s.id and c.id > coalesce(
                           (select last_chunk_id from ingest_cursor i where i.session_id = s.id), 0))
                       order by s.updated desc, s.rowid desc""", (current or "",))


def _last_session_lines(conn, unread, current=None):
    """A restart point for when the last chat ended without /session-handover: what was asked and
    how it ended, straight from the archive. Returns (lines, session id shown)."""
    if not unread:
        return [], None
    s = unread[0]
    newest = _q(conn, "select id from sessions where turn_count > 0 and id != ? order by updated desc, rowid desc limit 1",
                (current or "",))
    if not newest or newest[0]["id"] != s["id"]:
        return [], None  # the latest chat was handed over; older unread ones are backlog, listed below
    end = _q(conn, "select text from chunks where session_id=? and role='assistant' and kind='text' "
                   "order by turn desc, part desc limit 1", (s["id"],))
    nfiles = _q(conn, "select count(*) c from edges where src=? and rel='touches'", ("session:" + s["id"],))[0]["c"]
    lines = ['- %s "%s" (%d turns%s), no notes recorded for it yet'
             % ((s["updated"] or "")[:10], _clip(s["title"] or s["id"], 100), s["turn_count"] or 0,
                ", %d files edited" % nfiles if nfiles else "")]
    if end:
        lines.append("- Ended with: %s" % _clip(end[0]["text"], 300))
    lines.append('- If today continues it, turn it into notes first: mem_ingest_next {session: "%s"}' % s["id"])
    return lines, s["id"]


NESTED_MAX = 5
BACKLOG_DAYS = 14  # older un-noted chats are just searchable archive, not worth a line in every brief


def _nested_lines(root):
    """Memories of projects inside this one (a workspace holding several repos), so they are not
    invisible from here. Read-only peek at the other project dbs."""
    from . import db
    root = Path(root).resolve()
    found = []
    for f, other in db.nested_dbs(root):
        try:
            c = sqlite3.connect("file:%s?mode=ro" % quote(str(f)), uri=True, timeout=0.2)
            try:
                notes = c.execute("select count(*) from nodes where origin != 'team' and type in (%s)"
                                  % ",".join("?" * len(NOTE_TYPES)), NOTE_TYPES).fetchone()[0]
                mods = c.execute("select count(*) from modules").fetchone()[0]
            finally:
                c.close()
        except sqlite3.Error:
            continue
        if notes or mods:
            found.append((notes, mods, other.relative_to(root).as_posix(), str(other)))
    found.sort(key=lambda x: (-x[0], -x[1], x[2]))
    lines = ['- %s: %d note%s%s — mem_brief {cwd: "%s"}'
             % (rel, notes, "" if notes == 1 else "s", ", %d module(s) mapped" % mods if mods else "", path)
             for notes, mods, rel, path in found[:NESTED_MAX]]
    if len(found) > NESTED_MAX:
        lines.append("- … %d more nested project(s)" % (len(found) - NESTED_MAX))
    return lines


def build_brief(conn, root, max_tokens=1500, current=None):
    """`current`: id of the chat the brief is printed into (defaults to $CLAUDE_CODE_SESSION_ID)."""
    current = live_session(current)
    ph = ",".join("?" * len(OPEN))
    sections = []  # (heading, lines) in priority order
    g = _q(conn, "select * from nodes where type='goal' and status not in ('done','dropped') order by updated desc limit 1")
    if g:
        sections.append(("## Goal", [_line(g[0])]))
    n = _q(conn, "select * from nodes where type='next_step' and status not in ('done','dropped') order by updated desc limit 1")
    if n:
        sections.append(("## Next step", [_line(n[0])]))
    unread = _unread(conn, current)
    last_lines, shown = _last_session_lines(conn, unread, current)
    if last_lines:
        sections.append(("## Last session", last_lines))
    try:
        sections_map = _repo_map_lines(conn, root, n[0] if n else None)
        if sections_map:
            sections.append(("## Repo map", sections_map))
    except Exception:
        pass
    t = _q(conn, "select * from nodes where type='task' and status in (%s) order by updated desc" % ph, OPEN)
    if t:
        sections.append(("## Open tasks", [_line(r) for r in t]))
    qs = _q(conn, "select * from nodes where type='question' and status in (%s) order by updated desc" % ph, OPEN)
    if qs:
        sections.append(("## Open questions", [_line(r) for r in qs]))
    d = _q(conn, "select * from nodes where type='decision' and origin != 'team' order by updated desc limit 5")
    if d:
        sections.append(("## Recent decisions", [_line(r) for r in d]))
    go = _q(conn, "select * from nodes where type='gotcha' and status in (%s) and origin != 'team' order by updated desc" % ph, OPEN)
    if go:
        sections.append(("## Gotchas", [_line(r) for r in go]))
    de = _q(conn, "select * from nodes where type='dead_end' order by updated desc limit 3")
    if de:
        sections.append(("## Dead ends", [_line(r) for r in de]))
    cutoff = (datetime.now(timezone.utc) - timedelta(days=BACKLOG_DAYS)).isoformat(timespec="milliseconds")
    p = [r for r in unread if r["id"] != shown and (r["updated"] or "") >= cutoff]
    if p:
        names = ", ".join('%s "%s"' % (r["id"], _clip(r["title"] or "", 40)) for r in p[:3])
        sections.append(("## Pending ingest", [
            "- %d %schat(s) without notes (newest first): %s%s. Ingest only what today's task needs "
            "(mem_ingest_next {session}); all of them stay searchable with mem_search"
            % (len(p), "older " if shown else "", names, " …" if len(p) > 3 else "")]))
    try:
        nested = _nested_lines(root)
        if nested:
            sections.append(("## Nested project memories", nested))
    except Exception:
        pass
    tm = _q(conn, "select type, count(*) c from nodes where origin='team' group by type order by type")
    if tm:
        sections.append(("## Team memory", ["- " + ", ".join("%s: %d" % (r["type"], r["c"]) for r in tm)
                                            + " (search with mem_search)"]))

    header = "Repo: %s" % Path(root).name
    if not sections:
        return "%s\nNo memory recorded yet. Run /session-handover at the end of this session.\n\n%s" % (header, FOOTER)

    dropped = 0

    def render():
        parts = [header]
        for h, ls in sections:
            if ls:
                parts.append(h)
                parts.extend(ls)
        if dropped:
            parts.append("… %d more via mem_search" % dropped)
        parts.append("")
        parts.append(FOOTER)
        return "\n".join(parts)

    text = render()
    i = len(sections) - 1
    while _est(text) > max_tokens and i >= 0:
        h, ls = sections[i]
        if len(ls) > 1 or (ls and i > 1):
            ls.pop()
            dropped += 1
        else:
            i -= 1
        text = render()
    if _est(text) > max_tokens:  # last resort: never exceed the cap
        room = max_tokens - _est(FOOTER) - 2
        while text and _est(text) > room:
            text = text[: int(len(text) * 0.9)]
        text += "…\n" + FOOTER
    return text
