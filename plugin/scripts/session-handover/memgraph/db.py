"""Local SQLite graph store: schema, nodes/edges, full-text search."""
import hashlib
import os
import re
import sqlite3
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import List, Optional
from urllib.parse import quote

SCHEMA = """
create table if not exists sessions(
  id text primary key, transcript_path text, status text, turn_count int,
  started text, updated text);
create table if not exists chunks(
  id integer primary key, session_id text, turn int, part int, role text,
  kind text, text text, ts text, unique(session_id, turn, part));
create virtual table if not exists chunks_fts using fts5(text, content='chunks', content_rowid='id');
create trigger if not exists chunks_ai after insert on chunks begin
  insert into chunks_fts(rowid, text) values (new.id, new.text); end;
create table if not exists nodes(
  id text primary key, type text, title text, body text, status text,
  sources text, origin text, created text, updated text);
create index if not exists nodes_type on nodes(type, updated);
create virtual table if not exists nodes_fts using fts5(id unindexed, title, body);
create table if not exists edges(src text, dst text, rel text, primary key(src, dst, rel));
create index if not exists edges_dst on edges(dst);
create table if not exists ingest_cursor(session_id text primary key, last_chunk_id int);
create table if not exists code_files(path text primary key, mtime real);
create table if not exists meta(key text primary key, value text);
create table if not exists modules(id text primary key, name text unique, paths text, files text,
  commit_sha text, mapped_at text);
create table if not exists file_imports(path text primary key, mtime real, imports text);
"""


def now():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def home():
    return Path(os.environ.get("MEMGRAPH_HOME") or Path.home() / ".claude" / "memgraph")


def repo_root(cwd):
    try:
        out = subprocess.run(["git", "-C", str(cwd), "rev-parse", "--show-toplevel"],
                             capture_output=True, text=True, timeout=5)
        if out.returncode == 0 and out.stdout.strip():
            return Path(out.stdout.strip()).resolve()
    except Exception:
        pass
    return Path(cwd).resolve()


def repo_id(root):
    return hashlib.sha1(str(Path(root).resolve()).encode()).hexdigest()[:12]


def db_path(root):
    return home() / repo_id(root) / "memory.db"


# nodes_fts rows share the rowid of their nodes row, so the triggers delete by
# rowid (an index lookup). Deleting by the unindexed id column scanned the whole
# table on every node update/delete, which made reindex of large repos quadratic.
NODES_FTS_VERSION = "2"
NODES_FTS_TRIGGERS = """
create trigger if not exists nodes_ai after insert on nodes begin
  insert into nodes_fts(rowid, id, title, body) values (new.rowid, new.id, new.title, new.body); end;
create trigger if not exists nodes_au after update on nodes begin
  delete from nodes_fts where rowid = old.rowid;
  insert into nodes_fts(rowid, id, title, body) values (new.rowid, new.id, new.title, new.body); end;
create trigger if not exists nodes_ad after delete on nodes begin
  delete from nodes_fts where rowid = old.rowid; end;
"""


def _migrate_nodes_fts(conn):
    row = conn.execute("select value from meta where key='nodes_fts_version'").fetchone()
    if row and row[0] == NODES_FTS_VERSION:
        conn.executescript(NODES_FTS_TRIGGERS)
        return
    conn.execute("begin immediate")
    try:
        row = conn.execute("select value from meta where key='nodes_fts_version'").fetchone()
        if not (row and row[0] == NODES_FTS_VERSION):
            for t in ("nodes_ai", "nodes_au", "nodes_ad"):
                conn.execute("drop trigger if exists %s" % t)
            conn.execute("drop table if exists nodes_fts")
            conn.execute("create virtual table nodes_fts using fts5(id unindexed, title, body)")
            conn.execute("insert into nodes_fts(rowid, id, title, body) select rowid, id, title, body from nodes")
            conn.execute("insert into meta(key,value) values('nodes_fts_version',?) "
                         "on conflict(key) do update set value=excluded.value", (NODES_FTS_VERSION,))
        conn.execute("commit")
    except BaseException:
        conn.execute("rollback")
        raise
    conn.executescript(NODES_FTS_TRIGGERS)


# Bump when SCHEMA changes: connect() only runs the schema script (which needs the write
# lock) when the db is new or older than this.
SCHEMA_VERSION = "3"


def busy_timeout():
    """Seconds a write waits for another writer (MEMGRAPH_BUSY_TIMEOUT overrides the default 10)."""
    try:
        return float(os.environ.get("MEMGRAPH_BUSY_TIMEOUT") or 10)
    except ValueError:
        return 10.0


def _ready(conn):
    """True if the db is fully set up, checked with reads only."""
    try:
        meta = {r[0]: r[1] for r in conn.execute(
            "select key, value from meta where key in ('schema_version','nodes_fts_version','root')")}
    except sqlite3.OperationalError:
        return False
    return (meta.get("schema_version") == SCHEMA_VERSION and meta.get("nodes_fts_version") == NODES_FTS_VERSION
            and "root" in meta)


def connect(root):
    """Open the project's db. An already set-up db is opened with reads only, so hooks and tools
    never queue behind another chat's write just to connect ('database is locked' at session start)."""
    p = db_path(root)
    old = os.umask(0o077)  # db, -wal and -shm files are private to the user
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        os.chmod(str(p.parent), 0o700)
        conn = sqlite3.connect(str(p), timeout=busy_timeout())
        conn.row_factory = sqlite3.Row
        conn.execute("pragma synchronous=normal")  # safe with WAL, far fewer fsyncs
        if not _ready(conn):
            conn.execute("pragma journal_mode=wal")
            conn.executescript(SCHEMA)
            _migrate_nodes_fts(conn)
            conn.execute("insert or ignore into meta(key,value) values('root',?)", (str(Path(root).resolve()),))
            conn.execute("insert into meta(key,value) values('schema_version',?) "
                         "on conflict(key) do update set value=excluded.value", (SCHEMA_VERSION,))
            conn.commit()
    finally:
        os.umask(old)
    for suffix in ("", "-wal", "-shm"):
        f = str(p) + suffix
        if os.path.exists(f):
            os.chmod(f, 0o600)
    return conn


SLUG_MAX = 60


def _slug_full(s):
    return "-".join(re.findall(r"[a-z0-9]+", (s or "").lower())) or "x"


def nested_dbs(root):
    """[(db file, project root)] of other projects' dbs whose root lies inside `root` (a workspace
    holding several repos). Read-only peek at each db's meta."""
    root = Path(root).resolve()
    here = repo_id(root)
    out = []
    try:
        dirs = sorted(home().iterdir())
    except OSError:
        return out
    for d in dirs:
        f = d / "memory.db"
        if d.name == here or not f.is_file():
            continue
        try:
            c = sqlite3.connect("file:%s?mode=ro" % quote(str(f)), uri=True, timeout=0.2)
            try:
                r = c.execute("select value from meta where key='root'").fetchone()
            finally:
                c.close()
            if r and root in Path(r[0]).parents:
                out.append((f, Path(r[0])))
        except sqlite3.Error:
            continue
    return out


def slug(s):
    return _slug_full(s)[:SLUG_MAX]


def node_id_for(conn, type, title):
    """The id a note with this title has. Ids are cut to SLUG_MAX chars, so two long titles can
    share one; when a note with a different title already owns the cut id, this one gets a
    hash-suffixed id instead of silently overwriting it."""
    full = _slug_full(title)
    nid = "%s:%s" % (type, full[:SLUG_MAX])
    if len(full) <= SLUG_MAX:
        return nid
    row = conn.execute("select title from nodes where id=?", (nid,)).fetchone()
    if row is None or _slug_full(row["title"]) == full:
        return nid
    return "%s:%s-%s" % (type, full[:SLUG_MAX - 8], hashlib.sha1(full.encode()).hexdigest()[:7])


def add_node(conn, type, title, body="", status="open", sources="", origin="local", node_id=None, commit=True):
    nid = node_id or node_id_for(conn, type, title)
    t = now()
    conn.execute(
        """insert into nodes(id,type,title,body,status,sources,origin,created,updated)
           values(?,?,?,?,?,?,?,?,?)
           on conflict(id) do update set type=excluded.type, title=excluded.title,
             body=excluded.body, status=excluded.status, sources=excluded.sources,
             origin=excluded.origin, updated=excluded.updated""",
        (nid, type, title, body, status, sources, origin, t, t))
    if commit:
        conn.commit()
    return nid


def link(conn, src, dst, rel, commit=True):
    conn.execute("insert or ignore into edges(src,dst,rel) values(?,?,?)", (src, dst, rel))
    if commit:
        conn.commit()


def set_status(conn, node_id, status):
    cur = conn.execute("update nodes set status=?, updated=? where id=?", (status, now(), node_id))
    conn.commit()
    if cur.rowcount == 0:
        raise KeyError(node_id)


def _brief_node(row):
    return {"id": row["id"], "type": row["type"], "title": row["title"], "status": row["status"]}


MAX_NEIGHBORS = 60
# Shown as neighbors but never walked through: every note links to its session (and many files
# to a commit), so going through one at depth 2 returned most of the project.
HUB_TYPES = ("session", "commit")


def get_node(conn, node_id, depth=1, limit=MAX_NEIGHBORS):
    """A node with its neighbors up to `depth` hops. At most `limit` neighbors are returned
    (None: all); the rest are counted in more_neighbors."""
    row = conn.execute("select * from nodes where id=?", (node_id,)).fetchone()
    if row is None:
        return None
    seen = {node_id}
    neighbors = []
    more = 0
    frontier = [node_id]
    for _ in range(max(1, int(depth))):
        nxt = []
        for nid in frontier:
            rels = conn.execute(
                "select dst as other, rel, 'out' as dir from edges where src=? "
                "union all select src as other, rel, 'in' as dir from edges where dst=?",
                (nid, nid)).fetchall()
            for r in rels:
                if r["other"] in seen:
                    continue
                seen.add(r["other"])
                if limit is not None and len(neighbors) >= limit:
                    more += 1
                    continue
                n = conn.execute("select * from nodes where id=?", (r["other"],)).fetchone()
                info = _brief_node(n) if n else {"id": r["other"], "type": None, "title": None, "status": None}
                neighbors.append({"rel": r["rel"], "dir": r["dir"], "via": nid, "node": info})
                if n is None or n["type"] not in HUB_TYPES:
                    nxt.append(r["other"])
        frontier = nxt
    out = {"node": dict(row), "neighbors": neighbors}
    if more:
        out["more_neighbors"] = more
    return out


def fts_query(q):
    toks = re.findall(r"\w+", q or "")
    return " ".join('"%s"' % t for t in toks)


def search(conn, q, kinds=None, limit=10):
    fq = fts_query(q)
    if not fq:
        return []
    kinds = list(kinds) if kinds else None
    out = []
    node_types = [k for k in kinds if k != "transcript"] if kinds else None
    if kinds is None or node_types:
        sql = ("select n.id, n.type, n.title, snippet(nodes_fts, 2, '[', ']', '…', 12) as snip "
               "from nodes_fts join nodes n on n.id = nodes_fts.id where nodes_fts match ?")
        args = [fq]
        if node_types:
            sql += " and n.type in (%s)" % ",".join("?" * len(node_types))
            args += node_types
        sql += " order by rank limit ?"
        args.append(limit)
        for r in conn.execute(sql, args):
            out.append({"kind": "node", "id": r["id"], "type": r["type"], "title": r["title"], "snippet": r["snip"]})
    if kinds is None or "transcript" in kinds:
        sql = ("select c.session_id, c.turn, c.part, c.role, c.kind, "
               "snippet(chunks_fts, 0, '[', ']', '…', 16) as snip from chunks_fts "
               "join chunks c on c.id = chunks_fts.rowid where chunks_fts match ? order by rank limit ?")
        for r in conn.execute(sql, (fq, limit)):
            out.append({"kind": "transcript", "id": "session:%s#%d.%d" % (r["session_id"], r["turn"], r["part"]),
                        "type": "%s/%s" % (r["role"], r["kind"]), "title": None, "snippet": r["snip"]})
    return out
