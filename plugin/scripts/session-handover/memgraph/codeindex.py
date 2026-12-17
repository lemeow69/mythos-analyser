"""Incremental code index: files, symbols, commits. Works with or without git."""
import ast
import os
import re
import subprocess
import time
from pathlib import Path

from . import db

SKIP_DIRS = {".git", "node_modules", ".venv", "venv", "__pycache__", "build", "dist", "target",
             ".next", ".idea", ".gradle", "vendor"}
MAX_FILES = 20000
MAX_BYTES = 1024 * 1024
# Indexing commits in batches: one commit per node made a first index crawl and re-take the
# write lock thousands of times, starving the hooks of other chats ("database is locked").
BATCH_FILES = 500
BATCH_SECONDS = 1.0
YIELD_SECONDS = 0.12  # just longer than sqlite's slowest busy-wait poll, so a waiting writer gets in
CODE_EXT = {".py", ".js", ".jsx", ".ts", ".tsx", ".go", ".java", ".rs", ".kt", ".mjs", ".cjs"}

_RX = [
    re.compile(r"^\s*(?:export\s+)?(?:default\s+)?(?:async\s+)?function\s*\*?\s*([A-Za-z_$][\w$]*)"),
    re.compile(r"^\s*(?:export\s+)?(?:default\s+)?(?:abstract\s+)?class\s+([A-Za-z_$][\w$]*)"),
    re.compile(r"^\s*(?:export\s+)?(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=\s*(?:async\s*)?(?:\(|function|[A-Za-z_$][\w$]*\s*=>)"),
    re.compile(r"^\s*func\s+(?:\([^)]*\)\s*)?([A-Za-z_]\w*)"),
    re.compile(r"^\s*(?:pub(?:\([^)]*\))?\s+)?(?:async\s+)?fn\s+([A-Za-z_]\w*)"),
    re.compile(r"^\s*(?:pub\s+)?(?:struct|enum|trait|interface)\s+([A-Za-z_]\w*)"),
    re.compile(r"^\s*(?:public|private|protected|internal)?\s*(?:static\s+)?(?:final\s+)?(?:data\s+)?(?:class|interface|enum|object)\s+([A-Za-z_]\w*)"),
    re.compile(r"^\s*(?:public|private|protected)\s+(?:static\s+)?(?:final\s+)?[\w<>\[\],\s]+?\s+([A-Za-z_]\w*)\s*\("),
    re.compile(r"^\s*(?:override\s+)?(?:suspend\s+)?fun\s+([A-Za-z_]\w*)"),
]


def _git(root, *args):
    try:
        out = subprocess.run(["git", "-C", str(root)] + list(args), capture_output=True, text=True, timeout=30)
        return out.stdout if out.returncode == 0 else None
    except Exception:
        return None


def is_git(root):
    top = _git(root, "rev-parse", "--show-toplevel")
    return bool(top) and Path(top.strip()).resolve() == Path(root).resolve()


def _ignored_prefixes(root):
    """Paths listed in <root>/.memgraphignore (one per line, relative to root, '#' comments)
    are left out of the code index, e.g. vendored upstream clones."""
    try:
        lines = (Path(root) / ".memgraphignore").read_text().splitlines()
    except OSError:
        return ()
    out = []
    for ln in lines:
        ln = ln.split("#", 1)[0].strip().strip("/")
        if ln:
            out.append(ln)
    return tuple(out)


def _is_ignored(rel, prefixes):
    rel = rel.replace(os.sep, "/")
    return any(rel == p or rel.startswith(p + "/") for p in prefixes)


def list_files(root):
    root = Path(root)
    ign = _ignored_prefixes(root)
    if is_git(root):
        out = _git(root, "ls-files", "-z", "--cached", "--others", "--exclude-standard") or ""
        files = [f for f in out.split("\0") if f and not _is_ignored(f, ign)]
    else:
        files = []
        for dp, dns, fns in os.walk(str(root)):
            reldp = os.path.relpath(dp, str(root))
            dns[:] = [d for d in dns if d not in SKIP_DIRS and not d.startswith(".")
                      and not _is_ignored(os.path.normpath(os.path.join(reldp, d)), ign)]
            for fn in fns:
                rel = os.path.normpath(os.path.join(reldp, fn))
                if _is_ignored(rel, ign):
                    continue
                files.append(rel)
                if len(files) >= MAX_FILES:
                    return files
    return files[:MAX_FILES]


def _py_symbols(src):
    out = []
    tree = ast.parse(src)
    for n in tree.body:
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
            out.append((n.name, n.lineno))
        elif isinstance(n, ast.ClassDef):
            out.append((n.name, n.lineno))
            for m in n.body:
                if isinstance(m, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    out.append(("%s.%s" % (n.name, m.name), m.lineno))
    return out


def _rx_symbols(src):
    out, seen = [], set()
    for i, line in enumerate(src.splitlines(), 1):
        for rx in _RX:
            m = rx.match(line)
            if m and m.group(1) not in ("if", "for", "while", "switch", "return", "new"):
                if m.group(1) not in seen:
                    seen.add(m.group(1))
                    out.append((m.group(1), i))
                break
    return out


def symbols_for(path, src):
    ext = Path(path).suffix
    if ext == ".py":
        try:
            return _py_symbols(src)
        except (SyntaxError, ValueError):
            return []
    return _rx_symbols(src)


def _index_file(conn, root, rel):
    fid = "file:%s" % rel
    old = [r[0] for r in conn.execute("select dst from edges where src=? and rel='defines'", (fid,))]
    for sid in old:
        conn.execute("delete from nodes where id=?", (sid,))
        conn.execute("delete from edges where src=? or dst=?", (sid, sid))
    db.add_node(conn, "file", rel, status="tracked", origin="code", node_id=fid, commit=False)
    if Path(rel).suffix not in CODE_EXT:
        return 0
    try:
        src = (Path(root) / rel).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return 0
    n = 0
    for name, line in symbols_for(rel, src):
        sid = "symbol:%s::%s" % (rel, name)
        db.add_node(conn, "symbol", name, body="%s:%d" % (rel, line), status="tracked", origin="code", node_id=sid,
                    commit=False)
        db.link(conn, fid, sid, "defines", commit=False)
        n += 1
    return n


def _index_commits(conn, root, max_commits):
    if not is_git(root):
        return 0
    last = conn.execute("select value from meta where key='last_commit'").fetchone()
    fmt = "--format=\x1e%H\x1f%s\x1f%an\x1f%aI"
    out = _git(root, "log", "--name-only", fmt, "%s..HEAD" % last[0]) if last else None
    if out is None:  # first run, or history rewritten: take the most recent commits
        out = _git(root, "log", "--name-only", "-n", str(max_commits), fmt)
        last = None
    if not out:
        return 0
    recs = [r for r in out.split("\x1e") if r.strip()]
    if not last:
        recs = recs[:max_commits]
    n = 0
    head = None
    for rec in recs:
        lines = rec.strip("\n").split("\n")
        sha, subject, author, date = (lines[0].split("\x1f") + ["", "", "", ""])[:4]
        head = head or sha
        cid = "commit:%s" % sha[:7]
        db.add_node(conn, "commit", subject, body="%s %s %s" % (sha, author, date), status="committed",
                    origin="code", node_id=cid, commit=False)
        for f in lines[1:]:
            f = f.strip()
            if f:
                fid = "file:%s" % f
                if conn.execute("select 1 from nodes where id=?", (fid,)).fetchone() is None:
                    db.add_node(conn, "file", f, status="historic", origin="code", node_id=fid, commit=False)
                db.link(conn, cid, fid, "touches", commit=False)
        n += 1
    if head:
        conn.execute("insert into meta(key,value) values('last_commit',?) on conflict(key) do update set value=excluded.value", (head,))
    conn.commit()
    return n


def index_repo(conn, root, max_commits=300):
    root = Path(root)
    files = list_files(root)
    present = set(files)
    nfiles = nsyms = 0
    known = {r[0]: r[1] for r in conn.execute("select path, mtime from code_files")}
    pending, last = 0, time.time()
    for rel in files:
        p = root / rel
        try:
            st = p.stat()
        except OSError:
            continue
        if st.st_size > MAX_BYTES:
            continue
        if known.get(rel) == st.st_mtime:
            continue
        nsyms += _index_file(conn, root, rel)
        conn.execute("insert into code_files(path,mtime) values(?,?) on conflict(path) do update set mtime=excluded.mtime",
                     (rel, st.st_mtime))
        nfiles += 1
        pending += 1
        if pending >= BATCH_FILES or time.time() - last > BATCH_SECONDS:
            conn.commit()
            time.sleep(YIELD_SECONDS)
            pending, last = 0, time.time()
    for rel in set(known) - present:  # deleted files
        conn.execute("delete from code_files where path=?", (rel,))
        fid = "file:%s" % rel
        for (sid,) in conn.execute("select dst from edges where src=? and rel='defines'", (fid,)).fetchall():
            conn.execute("delete from nodes where id=?", (sid,))
            conn.execute("delete from edges where src=? or dst=?", (sid, sid))
        conn.execute("update nodes set status='deleted' where id=?", (fid,))
    conn.commit()
    return {"files": nfiles, "symbols": nsyms, "commits": _index_commits(conn, root, max_commits)}
