"""Tool definitions + dispatch shared by the MCP server and the CLI."""
import json
import os
import re
from collections import Counter
from pathlib import Path

from . import db, brief, capture, codeindex, mdgraph, repomap
from .redact import redact


def _s(**props):
    req = [k for k, v in props.items() if v.pop("required", False)]
    props["cwd"] = {"type": "string", "description": "Project dir (defaults to server cwd)"}
    sch = {"type": "object", "properties": props}
    if req:
        sch["required"] = req
    return sch


STR = lambda d, req=False: {"type": "string", "description": d, "required": req}
INT = lambda d: {"type": "integer", "description": d}

TOOLS = [
    {"name": "mem_brief", "description": "Compact project brief: goal, next step, open tasks, recent decisions, gotchas, pending sessions. Read this first.",
     "inputSchema": _s()},
    {"name": "mem_search", "description": "Full-text search over memory nodes (decisions, tasks, gotchas, files, symbols, commits, team notes) and raw session transcripts.",
     "inputSchema": _s(q=STR("Search words", True),
                       kinds={"type": "array", "items": {"type": "string"}, "description": "Filter: node types and/or 'transcript'"},
                       limit=INT("Max hits per kind (default 10)"))},
    {"name": "mem_node", "description": "Get one node with its graph neighbors.",
     "inputSchema": _s(id=STR("Node id, e.g. decision:use-fts5", True), depth=INT("Neighbor depth 1-3 (default 1)"))},
    {"name": "mem_add", "description": "Create or update a memory node. Types: goal, next_step, task, decision, gotcha, dead_end, question, module, standard. Always set sources to session:<id>#turns a-b.",
     "inputSchema": _s(type=STR("Node type", True), title=STR("Short title", True), body=STR("Details; for decisions include Why and rejected alternatives"),
                       status=STR("open|in_progress|blocked|done|dropped|accepted|active"), sources=STR("session:<id>#turns a-b"),
                       links={"type": "array", "items": {"type": "object", "properties": {"dst": {"type": "string"}, "rel": {"type": "string"}}},
                              "description": "Outgoing edges [{dst, rel}]"})},
    {"name": "mem_link", "description": "Add an edge src -rel-> dst (touches, decided_by, blocks, supersedes, fixes, derived_from, links).",
     "inputSchema": _s(src=STR("Source id", True), dst=STR("Target id", True), rel=STR("Relation", True))},
    {"name": "mem_update_status", "description": "Change a node's status (e.g. task done).",
     "inputSchema": _s(id=STR("Node id", True), status=STR("New status", True))},
    {"name": "mem_trace", "description": "Raw, lossless transcript excerpt of a past session (redacted of secrets).",
     "inputSchema": _s(session=STR("Session id", True), turn_from=INT("First turn (inclusive)"), turn_to=INT("Last turn (inclusive)"),
                       max_chars=INT("Truncate output (default 8000)"))},
    {"name": "mem_ingest_next", "description": "Next page of a not-yet-ingested session, to turn into notes: the user/assistant conversation with long messages clipped and tool calls tallied (full: true for every raw chunk). Advances the cursor.",
     "inputSchema": _s(session=STR("Session id (default: newest un-ingested)"), page_size=INT("Messages per page (default 40)"),
                       full={"type": "boolean", "description": "Every raw chunk incl. tool calls, results and thinking (costly; default false)"})},
    {"name": "mem_code", "description": "Find files and symbols (functions/classes) by name.",
     "inputSchema": _s(query=STR("Name or path fragment", True), limit=INT("Max hits (default 20)"))},
    {"name": "mem_promote", "description": "Write a node as a team Markdown note under .claude/memory/ (for review in git). Only when the user asks.",
     "inputSchema": _s(id=STR("Node id", True))},
    {"name": "mem_map", "description": "Repo map: with no module, the one-screen overview plus every module's purpose and stale flag; with module, that module's note (purpose, entry points, key functions, deps, rules, gotchas, tests). Read this before exploring code.",
     "inputSchema": _s(module=STR("Module path as listed in the overview, e.g. src/auth"))},
    {"name": "mem_map_plan", "description": "For /map-repo: refresh the code index and list modules with state unmapped|fresh|stale (+ changed files) and a todo list.",
     "inputSchema": _s(only_todo={"type": "boolean", "description": "List only stale/unmapped modules (counts still cover all). Use on big repos and at handover."})},
    {"name": "mem_map_context", "description": "For /map-repo: facts for writing one module note: files, symbols with line numbers, computed depends-on/used-by, candidate tests.",
     "inputSchema": _s(module=STR("Module path from mem_map_plan", True))},
    {"name": "mem_map_write", "description": "For /map-repo: store one module note (deps and commit are added automatically), or the overview with module='overview' and the text in purpose. Keep notes short (~250 words).",
     "inputSchema": _s(module=STR("Module path from mem_map_plan, or 'overview'", True), purpose=STR("What the module is for (1-3 sentences); for the overview, the whole overview text"),
                       entry_points={"type": "array", "items": {"type": "string"}, "description": "Entry-point files"}, key_functions={"type": "array", "items": {"type": "string"}, "description": "Key function/class names (resolved to file:line)"}, invariants=STR("Rules/invariants that must hold"),
                       gotchas=STR("Surprises, traps"), tests=STR("Where its tests are, how to run them"), notes=STR("Anything else worth knowing (optional)"),
                       paths={"type": "array", "items": {"type": "string"}, "description": "Optional: custom directories that make up this module (overrides detection)"})},
    {"name": "mem_reindex", "description": "Refresh the code index (files, symbols, commits) and re-import team Markdown notes.",
     "inputSchema": _s()},
    {"name": "mem_doctor", "description": "Health check across every project's memory: misfiled transcript copies, wasted space, hook errors, chats without notes. Read-only unless fix is true.",
     "inputSchema": _s(fix={"type": "boolean", "description": "Clean up: remove redundant copies and dead space (never the only copy; raw transcripts untouched). Only when the user asks."})},
]
_NAMES = {t["name"] for t in TOOLS}


def _req(args, k):
    v = args.get(k)
    if v in (None, ""):
        raise ValueError("missing required argument: %s" % k)
    return v


def _trace(conn, session, a, b):
    sql = "select turn, part, role, kind, text from chunks where session_id=?"
    args = [session]
    if a is not None:
        sql += " and turn >= ?"
        args.append(int(a))
    if b is not None:
        sql += " and turn <= ?"
        args.append(int(b))
    rows = conn.execute(sql + " order by turn, part", args).fetchall()
    return rows


def _fmt(rows, max_chars, with_count=False):
    """Format chunks up to max_chars. Returns text (and how many rows were shown)."""
    out, n, shown = [], 0, 0
    for r in rows:
        line = "[%d.%d %s/%s] %s" % (r["turn"], r["part"], r["role"], r["kind"], r["text"])
        if n + len(line) > max_chars:
            if shown == 0:  # a single oversized chunk: show its head, point at the full text
                out.append(line[:max_chars] + "… [chunk is %d chars; full text via mem_trace turn %d]" % (len(line), r["turn"]))
                shown = 1
            else:
                out.append("… truncated at %d chars; narrow turn_from/turn_to" % max_chars)
            break
        out.append(line)
        n += len(line) + 1
        shown += 1
    text = "\n".join(out)
    return (text, shown) if with_count else text


SPINE_CLIP = {"user": 800, "assistant": 600}
NOISE_CLIP = 100
PAGE_CHARS = 24000
# Injected text that is not the user talking: shown as a one-line stub.
_NOISE = ("Base directory for this skill:", "<system-reminder>", "<local-command-stdout>", "<local-command-stderr>",
          "<task-notification>", "Caveat:")
_FILE_RX = re.compile(r'"(?:file_path|notebook_path)":\s*"((?:[^"\\]|\\.)*)"')


def _spine_line(r):
    text, n = r["head"], r["n"]
    if text.lstrip().startswith(_NOISE):
        text = " | ".join(l.strip() for l in text.splitlines() if l.strip())[:NOISE_CLIP]
        return "[%d.%d %s/%s] %s… [injected, %d chars]" % (r["turn"], r["part"], r["role"], r["kind"], text, n)
    limit = SPINE_CLIP.get(r["role"], 600)
    if n > limit:
        text = text[:limit].rstrip() + "… [+%d chars: mem_trace turn %d]" % (n - limit, r["turn"])
    return "[%d.%d %s/%s] %s" % (r["turn"], r["part"], r["role"], r["kind"], text)


def _ingest_compact(conn, sid, last, size):
    """The conversation only: user/assistant text, clipped; everything else is tallied.
    Reading a session this way costs a few percent of its raw transcript."""
    rows = conn.execute("select id, turn, part, role, kind, substr(text, 1, 1500) as head, length(text) as n "
                        "from chunks where session_id=? and id>? order by turn, part", (sid, last))
    out, used, shown, skipped, errors = [], 0, 0, 0, 0
    calls, files = Counter(), []
    for r in rows:
        if r["kind"] == "text":
            line = _spine_line(r)
            if shown and (shown >= size or used + len(line) > PAGE_CHARS):
                break
            out.append(line)
            used += len(line) + 1
            shown += 1
        else:
            skipped += 1
            if r["kind"] == "tool_use":
                name = r["head"].split(" ", 1)[0]
                calls[name] += 1
                m = _FILE_RX.search(r["head"]) if name in capture.EDIT_TOOLS else None
                if m and m.group(1) not in files:
                    files.append(m.group(1))
            elif r["kind"] == "tool_result" and r["head"].startswith("[ERROR] "):
                errors += 1
        last = r["id"]
    rows.close()
    if not conn.execute("select 1 from chunks where session_id=? and id>? and kind='text' limit 1", (sid, last)).fetchone():
        tail = conn.execute("select count(*), max(id) from chunks where session_id=? and id>?", (sid, last)).fetchone()
        if tail[0]:  # only tool noise is left: finish the session instead of costing another call
            skipped += tail[0]
            last = tail[1]
    if skipped:
        what = ", ".join("%s×%d" % (k, v) for k, v in calls.most_common(8))
        out.append("(skipped %d tool/thinking chunk(s)%s%s%s; exact text via mem_trace {session, turn_from, turn_to})"
                   % (skipped, ": " + what if what else "",
                      " [edited: %s]" % ", ".join(files[:10]) if files else "",
                      "; %d error%s" % (errors, "" if errors == 1 else "s") if errors else ""))
    return "\n".join(out), shown, last


def call_tool(name, args, cwd=None):
    if name not in _NAMES:
        raise ValueError("unknown tool: %s" % name)
    args = dict(args or {})
    cwd = args.pop("cwd", None) or cwd or os.getcwd()
    if name == "mem_doctor":  # looks at every project's db; must not create one for this folder
        from . import doctor
        if args.get("fix"):
            return doctor.render_fix(doctor.fix()) + "\n\n" + doctor.render(doctor.check())
        return doctor.render(doctor.check())
    root = db.repo_root(cwd)
    conn = db.connect(root)
    try:
        return _dispatch(conn, root, name, args, cwd)
    finally:
        conn.close()


def _dispatch(conn, root, name, a, cwd=None):
    J = lambda o: json.dumps(o, indent=1, ensure_ascii=False, default=str)
    if name == "mem_brief":
        return brief.build_brief(conn, root)
    if name == "mem_search":
        return J(db.search(conn, _req(a, "q"), a.get("kinds"), int(a.get("limit") or 10)))
    if name == "mem_node":
        g = db.get_node(conn, _req(a, "id"), min(3, int(a.get("depth") or 1)))
        if g is None:
            raise KeyError("no node %s (try mem_search)" % a["id"])
        return J(g)
    if name == "mem_add":
        ntype, title = _req(a, "type"), redact(_req(a, "title"))[:200]
        nid = db.node_id_for(conn, ntype, title)
        old = conn.execute("select * from nodes where id=?", (nid,)).fetchone()
        keep = lambda k, default: a.get(k) if a.get(k) not in (None, "") else (old[k] if old else default)
        db.add_node(conn, ntype, title, body=redact(keep("body", "")), status=keep("status", "open"),
                    sources=keep("sources", ""), origin=old["origin"] if old else "local", node_id=nid)
        for l in a.get("links") or []:
            db.link(conn, nid, l["dst"], l.get("rel") or "links")
        return J({"id": nid})
    if name == "mem_link":
        db.link(conn, _req(a, "src"), _req(a, "dst"), _req(a, "rel"))
        return J({"ok": True})
    if name == "mem_update_status":
        db.set_status(conn, _req(a, "id"), _req(a, "status"))
        return J({"ok": True})
    if name == "mem_trace":
        rows = _trace(conn, _req(a, "session"), a.get("turn_from"), a.get("turn_to"))
        if not rows:
            return "No transcript chunks for that session/range."
        return _fmt(rows, int(a.get("max_chars") or 8000))
    if name == "mem_ingest_next":
        sid = a.get("session")
        if not sid:
            unread = brief._unread(conn, brief.live_session())  # newest first; never the chat that is asking
            if not unread:
                return "No sessions pending ingest."
            sid = unread[0]["id"]
        cur = conn.execute("select last_chunk_id from ingest_cursor where session_id=?", (sid,)).fetchone()
        start = last = cur["last_chunk_id"] if cur else 0
        size = int(a.get("page_size") or 40)
        if a.get("full"):
            rows = conn.execute("select id, turn, part, role, kind, text from chunks where session_id=? and id>? order by id limit ?",
                                (sid, last, size)).fetchall()
            page, shown = _fmt(rows, 60000, with_count=True) if rows else ("", 0)
            if rows:
                last = rows[shown - 1]["id"]
        else:
            page, shown, last = _ingest_compact(conn, sid, last, size)
        if last != start:
            conn.execute("insert into ingest_cursor(session_id,last_chunk_id) values(?,?) on conflict(session_id) do update set last_chunk_id=excluded.last_chunk_id",
                         (sid, last))
        remaining = conn.execute("select count(*) from chunks where session_id=? and id>?", (sid, last)).fetchone()[0]
        text = "Session %s — %d chunk(s) this page, %d remaining.\n" % (sid, shown, remaining)
        text += page
        if remaining == 0:
            conn.execute("update sessions set status='ingested', updated=? where id=?", (db.now(), sid))
            conn.execute("update nodes set status='ingested', updated=? where id=?", (db.now(), "session:%s" % sid))
            text += "\nSession %s fully ingested. Record nodes with sources session:%s#turns a-b." % (sid, sid)
        conn.commit()
        return text
    if name == "mem_code":
        q = _req(a, "query")
        lim = int(a.get("limit") or 20)
        like = "%" + q.replace("%", "") + "%"
        rows = conn.execute("select id, type, title, body from nodes where type in ('symbol','file') and (id like ? or title like ?) "
                            "order by type desc, length(id) limit ?", (like, like, lim)).fetchall()
        return J([dict(r) for r in rows])
    if name == "mem_promote":
        return J({"written": str(mdgraph.promote(conn, _req(a, "id"), root))})
    if name == "mem_map":
        return repomap.read(conn, root, a.get("module"))
    if name == "mem_map_plan":
        return J(repomap.plan(conn, root, only_todo=bool(a.get("only_todo"))))
    if name == "mem_map_context":
        return repomap.context(conn, root, _req(a, "module"))
    if name == "mem_map_write":
        mod = _req(a, "module")
        if mod == "overview":
            return J(repomap.write_overview(conn, root, redact(_req(a, "purpose"))))
        fields = {k: a.get(k) for k in ("purpose", "entry_points", "key_functions", "invariants", "gotchas", "tests", "notes")}
        fields = {k: (redact(v) if isinstance(v, str) else v) for k, v in fields.items()}
        return J(repomap.write_module(conn, root, mod, fields, a.get("paths") or None))
    if name == "mem_reindex":
        r = codeindex.index_repo(conn, root)
        r["team_notes"] = mdgraph.sync_team(conn, root, Path(cwd or os.getcwd()))
        return J(r)
    raise ValueError(name)
