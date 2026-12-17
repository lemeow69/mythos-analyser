"""Health check and cleanup across every project's memory db (mem_doctor / `memgraph.cli doctor`).

Checks only read. `fix` removes redundant data, never the only copy of anything:
- transcript copies filed under the wrong project (older hooks keyed memory by the folder a chat
  had cd'd into, so one workspace's chats were copied into a db per subfolder). A copy goes only
  when the session's home db (its launch folder) holds at least as many chunks, and stays when a
  note in that db cites the session;
- screenshots stored as base64 (replaced by "[image]"), sessions with no turns, dead space;
- dbs left with nothing of their own (no sessions, notes or repo map: just a code index that is
  rebuilt on demand).
The raw transcripts under ~/.claude/projects are never touched.
"""
import os
import re
import shutil
import sqlite3
from pathlib import Path
from urllib.parse import quote

from . import brief, capture, db

_CITE = re.compile(r"session:([\w-]+)")
VACUUM_MIN_BYTES = 8 * 1024 * 1024
VACUUM_MIN_SHARE = 0.25
_BLOBS = "kind in ('image','document') and length(text) > 64"


def _open(path, ro=True):
    c = sqlite3.connect("file:%s%s" % (quote(str(path)), "?mode=ro" if ro else ""), uri=True,
                        timeout=1 if ro else db.busy_timeout())
    c.row_factory = sqlite3.Row
    return c


def _try(c, sql, args=(), default=0):
    try:
        r = c.execute(sql, args).fetchone()
        return r[0] if r else default
    except sqlite3.Error:  # e.g. a db created before that table existed
        return default


def _scan():
    """({repo_id: info}, {session_id: {repo_id: (chunks, text_bytes, transcript_path)}})"""
    projects, holders = {}, {}
    home = db.home()
    ph = ",".join("?" * len(capture.NOTE_TYPES))
    for f in sorted(home.glob("*/memory.db")) if home.is_dir() else []:
        rid = f.parent.name
        info = {"id": rid, "path": f, "root": "?", "bytes": f.stat().st_size, "sessions": {}, "cited": set(),
                "notes": 0, "modules": 0, "free": 0, "blobs": (0, 0), "unread": set(), "exists": True}
        try:
            c = _open(f)
            try:
                info["root"] = _try(c, "select value from meta where key='root'", default="?")
                info["exists"] = Path(info["root"]).is_dir()
                info["free"] = _try(c, "pragma freelist_count") * _try(c, "pragma page_size")
                info["notes"] = _try(c, "select count(*) from nodes where origin != 'team' and type in (%s)" % ph, capture.NOTE_TYPES)
                info["modules"] = _try(c, "select count(*) from modules")
                info["blobs"] = tuple(c.execute("select count(*), coalesce(sum(length(text)), 0) from chunks where " + _BLOBS).fetchone())
                info["unread"] = {r["id"] for r in brief._unread(c)}
                for (s,) in c.execute("select sources from nodes where sources like '%%session:%%' and type in (%s)" % ph, capture.NOTE_TYPES):
                    info["cited"].update(_CITE.findall(s or ""))
                sizes = {r[0]: (r[1], r[2]) for r in c.execute("select session_id, count(*), sum(length(text)) from chunks group by session_id")}
                for r in c.execute("select id, transcript_path from sessions"):
                    n, b = sizes.get(r["id"], (0, 0))
                    info["sessions"][r["id"]] = (n, b, r["transcript_path"])
                    holders.setdefault(r["id"], {})[rid] = (n, b, r["transcript_path"])
            finally:
                c.close()
        except sqlite3.Error as e:
            info["error"] = str(e)
        projects[rid] = info
    return projects, holders


GONE = "<launch folder gone>"


def _home_of(held, projects, cache):
    """(repo_id, root) of the db a session belongs in: the project it was launched in."""
    for _, _, tp in held.values():
        cwd = capture.launch_cwd(tp)
        if cwd:
            if cwd not in cache:
                cache[cwd] = db.repo_root(cwd)
            if not Path(cache[cwd]).is_dir():
                return GONE, None  # project moved or deleted: its old path is no home to file anything under
            return db.repo_id(cache[cwd]), cache[cwd]
    # transcript gone: if one holder's root contains all the others, that workspace is home
    roots = {rid: Path(projects[rid]["root"]) for rid in held}
    tops = [rid for rid, r in roots.items() if all(o == r or r in o.parents for o in roots.values())]
    if len(tops) == 1 and len(roots) > 1:
        return tops[0], roots[tops[0]]
    return None, None


def _plan(projects, holders):
    cache = {}
    plan = {"copies": [], "rehome": [], "kept": [], "stuck": []}
    for sid, held in sorted(holders.items()):
        home_rid, home_root = _home_of(held, projects, cache)
        if home_rid is None:
            continue
        if home_rid == GONE:
            # Leave live projects' copies alone. A copy in a db whose own folder is gone can go once a
            # live project holds the chat in full: no chat can open that db any more.
            live = [n for rid, (n, _, _) in held.items() if projects[rid]["exists"]]
            for rid, (n, b, _) in held.items():
                if not projects[rid]["exists"] and live and max(live) >= n and sid not in projects[rid]["cited"]:
                    plan["copies"].append((sid, rid, n, b))
            continue
        strays = [(rid, n, b) for rid, (n, b, _) in held.items() if rid != home_rid]
        if not strays:
            continue
        home_n = held.get(home_rid, (0, 0, None))[0]
        if home_n < max(n for _, n, _ in strays):  # home lacks (part of) it: fill home first
            tp = next((tp for _, _, tp in held.values() if tp and os.path.exists(tp)), None)
            if tp is None:
                plan["stuck"] += [(sid, rid) for rid, _, _ in strays]
                continue
            plan["rehome"].append((sid, home_root, tp))
        for rid, n, b in strays:
            if sid in projects[rid]["cited"]:
                plan["kept"].append((sid, rid))
            else:
                plan["copies"].append((sid, rid, n, b))
    return plan


def _short(path):
    h = str(Path.home())
    return "~" + path[len(h):] if path.startswith(h) else path


def _hook_errors():
    try:
        text = (db.home() / "hook.log").read_text(errors="replace")
    except OSError:
        return 0, ""
    stamps = re.findall(r"^(\d{4}-\d\d-\d\dT[\d:.]+) \S+$", text, re.M)
    last = [l for l in text.strip().splitlines() if l.strip()]
    return len(stamps), ("%s: %s" % (stamps[-1][:16], last[-1].strip()[:120]) if stamps and last else "")


def check():
    projects, holders = _scan()
    plan = _plan(projects, holders)
    going = {}
    for sid, rid, _, _ in plan["copies"]:
        going.setdefault(rid, set()).add(sid)
    empty_after = []
    for rid, p in projects.items():
        left = [s for s, (n, _, _) in p["sessions"].items() if n and s not in going.get(rid, ())]
        if not left and not p["notes"] and not p["modules"] and "error" not in p:
            empty_after.append(_short(p["root"]))
    nerr, last_err = _hook_errors()
    return {
        "dbs": len(projects),
        "bytes": sum(p["bytes"] for p in projects.values()),
        "sessions": len(holders),
        "notes": sum(p["notes"] for p in projects.values()),
        "unread": len(set().union(*[p["unread"] for p in projects.values()])) if projects else 0,
        "copies": {"sessions": len(plan["copies"]), "chunks": sum(n for _, _, n, _ in plan["copies"]),
                   "bytes": sum(b or 0 for _, _, _, b in plan["copies"]), "dbs": len(going)},
        "rehome": len(plan["rehome"]),
        "kept_cited": len(plan["kept"]),
        "stuck": len(plan["stuck"]),
        "blobs": {"chunks": sum(p["blobs"][0] for p in projects.values()), "bytes": sum(p["blobs"][1] for p in projects.values())},
        "free_bytes": sum(p["free"] for p in projects.values()),
        "empty_sessions": sum(1 for p in projects.values() for n, _, _ in p["sessions"].values() if n == 0),
        "empty_after": sorted(empty_after),
        "gone": sorted(_short(p["root"]) for p in projects.values()
                       if not p["exists"] and "error" not in p and _short(p["root"]) not in empty_after),
        "unreadable": [_short(str(p["path"])) + ": " + p["error"] for p in projects.values() if "error" in p],
        "hook_errors": nerr,
        "last_hook_error": last_err,
        "largest": [(_short(p["root"]), p["bytes"], p["notes"], len(p["sessions"]), p["modules"])
                    for p in sorted(projects.values(), key=lambda p: -p["bytes"])[:8]],
    }


def _mb(n):
    return "%.0f MB" % (n / 1e6) if n >= 10e6 else "%.1f MB" % (n / 1e6)


def render(r):
    out = ["Memory health: %d project database(s), %s on disk, %d chat(s) archived, %d note(s)."
           % (r["dbs"], _mb(r["bytes"]), r["sessions"], r["notes"])]
    problems = []
    c = r["copies"]
    if c["sessions"]:
        problems.append("- %d misfiled transcript copies (%d chunks, about %s of text) in %d database(s): chats filed under "
                        "a subfolder they cd'd into, already held by the project they were launched in."
                        % (c["sessions"], c["chunks"], _mb(c["bytes"]), c["dbs"]))
    if r["rehome"]:
        problems.append("- %d chat(s) exist only under the wrong project; fix files them under their launch folder first." % r["rehome"])
    if r["blobs"]["chunks"]:
        problems.append("- %d screenshot(s)/document(s) stored as base64, %s: useless for search." % (r["blobs"]["chunks"], _mb(r["blobs"]["bytes"])))
    if r["free_bytes"] >= VACUUM_MIN_BYTES:
        problems.append("- %s of dead space inside the databases." % _mb(r["free_bytes"]))
    if r["empty_sessions"]:
        problems.append("- %d session record(s) with no turns." % r["empty_sessions"])
    if r["empty_after"]:
        problems.append("- %d database(s) hold nothing of their own (no chats, notes or repo map; fix removes them): %s%s"
                        % (len(r["empty_after"]), ", ".join(r["empty_after"][:6]), " …" if len(r["empty_after"]) > 6 else ""))
    if r["gone"]:
        problems.append("- %d database(s) belong to a folder that no longer exists (project moved or deleted): %s. Their chats "
                        "and notes are kept; read them with cwd set to that old path."
                        % (len(r["gone"]), ", ".join(r["gone"][:4]) + (" …" if len(r["gone"]) > 4 else "")))
    if r["stuck"]:
        problems.append("- %d misfiled copy(ies) left alone: the transcript file is gone, so it may be the only copy." % r["stuck"])
    if r["kept_cited"]:
        problems.append("- %d misfiled copy(ies) kept on purpose: notes in that project cite them." % r["kept_cited"])
    if r["unreadable"]:
        problems.append("- Unreadable: %s" % "; ".join(r["unreadable"]))
    if r["hook_errors"]:
        problems.append("- %d hook error(s) in hook.log, last %s" % (r["hook_errors"], r["last_hook_error"]))
    out += problems or ["No problems found."]
    if r["unread"]:
        out.append("- %d chat(s) have no notes yet. That is normal: they stay searchable (mem_search); "
                   "mem_ingest_next turns one into notes when a task needs it." % r["unread"])
    out.append("Largest: " + "; ".join("%s %s (%d notes, %d chats%s)" % (root, _mb(b), notes, ses, ", mapped" if mods else "")
                                        for root, b, notes, ses, mods in r["largest"][:5]))
    if any(l.startswith("- ") for l in problems) and (c["sessions"] or r["rehome"] or r["blobs"]["chunks"] or r["empty_sessions"]
                                                       or r["empty_after"] or r["free_bytes"] >= VACUUM_MIN_BYTES):
        out.append("Clean up with mem_doctor {fix: true} (removes only redundant copies; raw transcripts are never touched).")
    return "\n".join(out)


def _clean_db(info, sids, done):
    empties = [s for s, (n, _, _) in info["sessions"].items() if n == 0]
    c = _open(info["path"], ro=False)
    try:
        for sid in sids + empties:
            n = c.execute("delete from chunks where session_id=?", (sid,)).rowcount
            node = "session:%s" % sid
            c.execute("delete from sessions where id=?", (sid,))
            c.execute("delete from ingest_cursor where session_id=?", (sid,))
            c.execute("delete from nodes where id=?", (node,))
            c.execute("delete from edges where src=? or dst=?", (node, node))
            if sid in sids:
                done["copies_removed"] += 1
                done["chunks_removed"] += n
            else:
                done["empty_sessions"] += 1
        blobs = c.execute("update chunks set text = '[' || kind || ']' where " + _BLOBS).rowcount
        done["blobs"] += blobs
        if sids or blobs:  # the transcript search index has no delete/update triggers
            c.execute("insert into chunks_fts(chunks_fts) values('rebuild')")
        c.commit()
        for (sid,) in c.execute("select id from sessions where status='pending_ingest'").fetchall():
            capture.mark_recorded(c, sid)
        size = c.execute("pragma page_count").fetchone()[0] * c.execute("pragma page_size").fetchone()[0]
        free = c.execute("pragma freelist_count").fetchone()[0] * c.execute("pragma page_size").fetchone()[0]
        if free >= VACUUM_MIN_BYTES or (size and free / size >= VACUUM_MIN_SHARE):
            c.isolation_level = None
            c.execute("vacuum")
            c.execute("pragma wal_checkpoint(truncate)")
            done["vacuumed"] += 1
    finally:
        c.close()


def fix():
    """Apply the cleanup. Returns counts of what was done."""
    done = {"rehomed": 0, "copies_removed": 0, "chunks_removed": 0, "blobs": 0, "empty_sessions": 0,
            "vacuumed": 0, "dbs_removed": [], "skipped": []}
    projects, holders = _scan()
    done["bytes_before"] = sum(p["bytes"] for p in projects.values())
    plan = _plan(projects, holders)
    for sid, home_root, tp in plan["rehome"]:  # 1. the home db gets every session before any copy goes
        conn = db.connect(home_root)
        try:
            capture.archive_session(conn, sid, tp)
        finally:
            conn.close()
        done["rehomed"] += 1
    if plan["rehome"]:
        projects, holders = _scan()
        plan = _plan(projects, holders)
    unsafe = {sid for sid, _, _ in plan["rehome"]}  # still not fully home (e.g. a truncated transcript)
    by_db = {}
    for sid, rid, _, _ in plan["copies"]:
        if sid not in unsafe:
            by_db.setdefault(rid, []).append(sid)
    for rid, info in projects.items():  # 2. per db: drop copies, shrink blobs, compact
        if "error" in info:
            continue
        try:
            _clean_db(info, by_db.get(rid, []), done)
        except sqlite3.Error as e:
            done["skipped"].append("%s (%s)" % (_short(info["root"]), e))
    projects, _ = _scan()
    for rid, info in projects.items():  # 3. dbs with nothing of their own
        if "error" not in info and not info["sessions"] and not info["notes"] and not info["modules"]:
            shutil.rmtree(str(info["path"].parent), ignore_errors=True)
            done["dbs_removed"].append(_short(info["root"]))
    home = db.home()
    done["bytes_after"] = sum(f.stat().st_size for f in home.glob("*/memory.db")) if home.is_dir() else 0
    return done


def render_fix(d):
    out = ["Cleanup done: %s → %s on disk." % (_mb(d["bytes_before"]), _mb(d["bytes_after"]))]
    if d["rehomed"]:
        out.append("- Filed %d chat(s) under their launch project." % d["rehomed"])
    if d["copies_removed"]:
        out.append("- Removed %d misfiled transcript copies (%d chunks)." % (d["copies_removed"], d["chunks_removed"]))
    if d["blobs"]:
        out.append("- Replaced %d stored screenshot(s)/document(s) with placeholders." % d["blobs"])
    if d["empty_sessions"]:
        out.append("- Dropped %d session record(s) with no turns." % d["empty_sessions"])
    if d["vacuumed"]:
        out.append("- Compacted %d database(s)." % d["vacuumed"])
    if d["dbs_removed"]:
        out.append("- Removed %d database(s) that held nothing of their own: %s" % (len(d["dbs_removed"]), ", ".join(d["dbs_removed"])))
    if d["skipped"]:
        out.append("- Skipped (busy; run again later): %s" % "; ".join(d["skipped"]))
    return "\n".join(out)
