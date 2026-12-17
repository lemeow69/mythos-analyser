"""Repo map: one short note per module, an overview, and staleness tracking (used by /map-repo)."""
import ast
import json
import os
import posixpath
import re
from pathlib import Path

from . import db, codeindex

SPLIT_AT = 60
MAX_DEPTH = 3
NOTE_WARN_CHARS = 3000
TEST_DIRS = {"tests", "test", "__tests__", "spec", "specs"}
JS_EXT = (".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs")
OVERVIEW_ID = "repo_map:overview"
_JS_RX = re.compile(r"""(?:\bfrom\s+|\brequire\(\s*|\bimport\(\s*|^\s*import\s+)['"](\.{1,2}/[^'"]*|\.{1,2})['"]""", re.M)
_TEST_NAME = re.compile(r"(^test_.*\.py$|_test\.(py|go)$|\.(test|spec)\.[jt]sx?$|Test\.(java|kt)$)")


# ---------- detection ----------

def is_code(rel):
    return Path(rel).suffix in codeindex.CODE_EXT


def is_test(rel):
    parts = rel.split("/")
    return any(p in TEST_DIRS for p in parts[:-1]) or bool(_TEST_NAME.search(parts[-1]))


def _group(prefix, files, depth, split_at, out):
    """files: paths relative to repo root, all under prefix."""
    plen = len(prefix) + 1 if prefix else 0
    direct = [f for f in files if "/" not in f[plen:]]
    sub = {}
    for f in files:
        rest = f[plen:]
        if "/" in rest:
            sub.setdefault(rest.split("/", 1)[0], []).append(f)
    if prefix and (len(files) <= split_at or depth >= MAX_DEPTH or not sub):
        out[prefix] = sorted(files)
        return
    if direct:
        out[prefix or "root"] = sorted(direct)
    for name, fs in sub.items():
        _group(prefix + "/" + name if prefix else name, fs, depth + 1, split_at, out)


def detect_modules(files, split_at=SPLIT_AT):
    """Group code files (tests excluded) into modules: {module_path: [files]}; root-level files -> 'root'."""
    code = [f for f in files if is_code(f) and not is_test(f)]
    out = {}
    _group("", code, 0, split_at, out)
    return dict(sorted(out.items()))


def module_of(path, modules):
    for name, fs in modules.items():
        if path in fs:
            return name
    best = None
    for name in modules:
        if name != "root" and path.startswith(name + "/") and (best is None or len(name) > len(best)):
            best = name
    return best


# ---------- imports / dependencies ----------

def suffix_index(files):
    idx = {}
    for f in files:
        parts = f.split("/")
        for i in range(len(parts)):
            idx.setdefault("/".join(parts[i:]), []).append(f)
    return idx


def _resolve_py(parts, files, idx, exact_only=False):
    if not parts:
        return None
    base = "/".join(parts)
    for cand in (base + ".py", base + "/__init__.py"):
        if cand in files:
            return cand
    if exact_only:
        return None
    for cand in (base + ".py", base + "/__init__.py"):
        hits = idx.get(cand)
        if hits:
            return min(hits, key=len)
    return None


def _py_imports(rel, src, files, idx):
    try:
        tree = ast.parse(src)
    except (SyntaxError, ValueError):
        return set()
    out = set()
    here = rel.split("/")[:-1]
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            for a in n.names:
                r = _resolve_py(a.name.split("."), files, idx)
                if r:
                    out.add(r)
        elif isinstance(n, ast.ImportFrom):
            rel_level = n.level or 0
            mod = (n.module or "").split(".") if n.module else []
            if rel_level:
                base = here[: len(here) - (rel_level - 1)] if rel_level > 1 else list(here)
                parts, exact = base + mod, True
            else:
                parts, exact = mod, False
            subs = [_resolve_py(parts + [a.name], files, idx, exact) for a in n.names if a.name != "*"]
            subs = [s for s in subs if s]
            if subs:
                out.update(subs)
            else:
                r = _resolve_py(parts, files, idx, exact)
                if r:
                    out.add(r)
    return out


def _js_imports(rel, src, files):
    out = set()
    d = posixpath.dirname(rel)
    for spec in _JS_RX.findall(src):
        p = posixpath.normpath(posixpath.join(d, spec))
        for cand in [p] + [p + e for e in JS_EXT] + [p + "/index" + e for e in JS_EXT]:
            if cand in files:
                out.add(cand)
                break
    return out


def imports_of(rel, src, files, idx=None):
    """Repo files that rel imports (Python and JS/TS; other languages return an empty set)."""
    files = files if isinstance(files, (set, frozenset)) else set(files)
    ext = Path(rel).suffix
    if ext == ".py":
        return _py_imports(rel, src, files, idx if idx is not None else suffix_index(files)) - {rel}
    if ext in JS_EXT:
        return _js_imports(rel, src, files) - {rel}
    return set()


def _read(root, rel):
    try:
        p = Path(root) / rel
        if p.stat().st_size > codeindex.MAX_BYTES:
            return ""
        return p.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def _file_imports(conn, root, rels, files, idx):
    """{rel: set(imported files)}, cached in the db by mtime when conn is given."""
    out = {}
    for rel in rels:
        try:
            mt = (Path(root) / rel).stat().st_mtime
        except OSError:
            out[rel] = set()
            continue
        if conn is not None:
            r = conn.execute("select mtime, imports from file_imports where path=?", (rel,)).fetchone()
            if r and r[0] == mt:
                out[rel] = set(json.loads(r[1]))
                continue
        imp = imports_of(rel, _read(root, rel), files, idx)
        out[rel] = imp
        if conn is not None:
            conn.execute("insert into file_imports(path,mtime,imports) values(?,?,?) on conflict(path) do update "
                         "set mtime=excluded.mtime, imports=excluded.imports", (rel, mt, json.dumps(sorted(imp))))
    if conn is not None:
        conn.commit()
    return out


def dependencies(root, modules, conn=None, all_files=None):
    """{module: set(modules it imports)}."""
    files = set(all_files) if all_files is not None else {f for fs in modules.values() for f in fs}
    idx = suffix_index(files)
    rels = [f for fs in modules.values() for f in fs]
    imps = _file_imports(conn, root, rels, files, idx)
    deps = {m: set() for m in modules}
    owner = {f: m for m, fs in modules.items() for f in fs}
    for m, fs in modules.items():
        for f in fs:
            for t in imps.get(f, ()):
                tm = owner.get(t) or module_of(t, modules)
                if tm and tm != m:
                    deps[m].add(tm)
    return deps


# ---------- state ----------

def _rows(conn):
    return {r["name"]: r for r in conn.execute("select * from modules")}


def current_files(root):
    return codeindex.list_files(root)


def current_modules(conn, root, files=None, extra=None):
    """Detected modules, with custom-path modules (from the table, or `extra` {name: paths}) taking over their files."""
    files = files if files is not None else current_files(root)
    mods = detect_modules(files)
    custom = {n: json.loads(r["paths"]) for n, r in _rows(conn).items() if r["paths"]}
    custom.update(extra or {})
    if not custom:
        return mods
    code = [f for f in files if is_code(f) and not is_test(f)]
    covered = set()
    for name, paths in custom.items():
        paths = [p.strip("/") for p in paths]
        fs = sorted(f for f in code if any(p in (".", "") or f == p or f.startswith(p + "/") for p in paths))
        mods[name] = fs
        covered.update(fs)
    for name in list(mods):
        if name not in custom and mods[name] and set(mods[name]) <= covered:
            del mods[name]
    return dict(sorted(mods.items()))


def _head(root):
    out = codeindex._git(root, "rev-parse", "HEAD")
    return out.strip() if out else None


def _git_changed(root, sha, cache):
    """Files differing between sha and the working tree, or None if sha is unusable."""
    if sha in cache:
        return cache[sha]
    res = None
    if sha and codeindex.is_git(root) and codeindex._git(root, "cat-file", "-e", sha + "^{commit}") is not None:
        out = codeindex._git(root, "diff", "--name-only", sha)
        res = set(l for l in (out or "").splitlines() if l) if out is not None else None
    cache[sha] = res
    return res


def module_state(conn, root, name, files_now, cache=None):
    """('unmapped'|'fresh'|'stale', changed files)."""
    cache = {} if cache is None else cache
    row = conn.execute("select * from modules where name=?", (name,)).fetchone()
    if row is None:
        return "unmapped", []
    if not files_now:
        return "stale", ["(module removed)"]
    rec = json.loads(row["files"])
    now = set(files_now)
    changed = (now ^ set(rec))
    diff = _git_changed(root, row["commit_sha"], cache)
    if diff is not None:
        changed |= diff & (now | set(rec))
    else:
        for f in now & set(rec):
            try:
                if (Path(root) / f).stat().st_mtime != rec[f]:
                    changed.add(f)
            except OSError:
                changed.add(f)
    return ("stale" if changed else "fresh"), sorted(changed)


def plan(conn, root, reindex=True, only_todo=False):
    if reindex:
        codeindex.index_repo(conn, root)
    mods = current_modules(conn, root)
    rows = _rows(conn)
    cache = {}
    out = []
    for name in sorted(set(mods) | set(rows)):
        fs = mods.get(name, [])
        st, ch = module_state(conn, root, name, fs, cache)
        out.append({"module": name, "id": "module:" + db.slug(name), "files": len(fs), "state": st, "changed": ch[:20]})
    count = lambda s: sum(1 for m in out if m["state"] == s)
    has_ov = conn.execute("select 1 from nodes where id=?", (OVERVIEW_ID,)).fetchone() is not None
    todo = [m["module"] for m in out if m["state"] != "fresh"]
    listed = [m for m in out if m["state"] != "fresh"] if only_todo else out
    return {"modules": listed, "mapped": count("fresh") + count("stale"), "fresh": count("fresh"), "stale": count("stale"),
            "unmapped": count("unmapped"), "overview": has_ov, "todo": todo}


# ---------- writing ----------

def _join(v):
    if v is None:
        return ""
    if isinstance(v, (list, tuple)):
        return ", ".join(str(x) for x in v if str(x).strip())
    return str(v).strip()


def _symbols(conn, files):
    """[(file, name, line)] for symbols defined in files."""
    out = []
    for f in files:
        for r in conn.execute("select n.id, n.title, n.body from edges e join nodes n on n.id=e.dst "
                              "where e.src=? and e.rel='defines' order by n.id", ("file:" + f,)):
            line = r["body"].rsplit(":", 1)[-1]
            out.append((f, r["title"], int(line) if line.isdigit() else 0, r["id"]))
    return sorted(out, key=lambda s: (s[0], s[2]))


def _resolve_keys(conn, files, keys):
    syms = _symbols(conn, files)
    res = []
    for k in keys:
        k = str(k).strip()
        if not k:
            continue
        name = k.split("::")[-1].split("(")[0].strip()
        hit = next((s for s in syms if s[1] == name or s[1].endswith("." + name)), None)
        res.append((k, hit))
    return res


def write_module(conn, root, module, fields, paths=None):
    root = Path(root)
    codeindex.index_repo(conn, root)
    files = current_files(root)
    mods = current_modules(conn, root, files, extra={module: paths} if paths else None)
    if module not in mods or not mods[module]:
        raise KeyError("no module %r with code files (see mem_map_plan, or pass paths)" % module)
    mfiles = mods[module]
    deps = dependencies(root, mods, conn, all_files=[f for f in files if is_code(f)])
    uses = sorted(deps.get(module, ()))
    used_by = sorted(m for m, ds in deps.items() if module in ds)
    keys = fields.get("key_functions") or []
    if isinstance(keys, str):
        keys = [k for k in re.split(r"[,\n]", keys) if k.strip()]
    resolved = _resolve_keys(conn, mfiles, keys)
    sha = _head(root) if codeindex.is_git(root) else None
    t = db.now()
    key_txt = ", ".join("%s (%s:%d)" % (k, h[0], h[2]) if h else k for k, h in resolved)
    lines = [
        "Purpose: %s" % _join(fields.get("purpose")),
        "Entry points: %s" % _join(fields.get("entry_points")),
        "Key functions: %s" % key_txt,
        "Depends on: %s" % (", ".join(uses) or "(none)"),
        "Used by: %s" % (", ".join(used_by) or "(none)"),
        "Rules / invariants: %s" % (_join(fields.get("invariants")) or "(none noted)"),
        "Gotchas: %s" % (_join(fields.get("gotchas")) or "(none noted)"),
        "Tests: %s" % (_join(fields.get("tests")) or "(none found)"),
    ]
    if fields.get("notes"):
        lines.append("Notes: %s" % _join(fields.get("notes")))
    lines.append("Commit: %s · written %s · %d files" % (sha[:10] if sha else "(no git)", t[:10], len(mfiles)))
    body = "\n".join(lines)
    mid = "module:" + db.slug(module)
    old = conn.execute("select origin from nodes where id=?", (mid,)).fetchone()
    db.add_node(conn, "module", module, body=body, status="mapped", sources="map-repo",
                origin=old["origin"] if old else "local", node_id=mid)
    conn.execute("delete from edges where src=? and rel in ('touches','depends_on')", (mid,))
    for f in mfiles:
        conn.execute("insert or ignore into edges(src,dst,rel) values(?,?,'touches')", (mid, "file:" + f))
    for _, h in resolved:
        if h:
            conn.execute("insert or ignore into edges(src,dst,rel) values(?,?,'touches')", (mid, h[3]))
    for d in uses:
        conn.execute("insert or ignore into edges(src,dst,rel) values(?,?,'depends_on')", (mid, "module:" + db.slug(d)))
    mt = {}
    for f in mfiles:
        try:
            mt[f] = (root / f).stat().st_mtime
        except OSError:
            pass
    conn.execute("insert into modules(id,name,paths,files,commit_sha,mapped_at) values(?,?,?,?,?,?) "
                 "on conflict(id) do update set name=excluded.name, paths=excluded.paths, files=excluded.files, "
                 "commit_sha=excluded.commit_sha, mapped_at=excluded.mapped_at",
                 (mid, module, json.dumps(paths) if paths else None, json.dumps(mt), sha, t))
    conn.commit()
    r = {"id": mid, "chars": len(body)}
    if len(body) > NOTE_WARN_CHARS:
        r["warning"] = "note is %d chars; aim for under %d so reading it stays cheap" % (len(body), NOTE_WARN_CHARS)
    return r


def write_overview(conn, root, text):
    sha = _head(root) if codeindex.is_git(root) else None
    body = text.strip() + "\n\nCommit: %s · written %s" % (sha[:10] if sha else "(no git)", db.now()[:10])
    db.add_node(conn, "repo_map", "Repo map overview", body=body, status="mapped", sources="map-repo", node_id=OVERVIEW_ID)
    return {"id": OVERVIEW_ID, "chars": len(body)}


# ---------- reading ----------

def context(conn, root, module):
    """Facts for writing one module's note, so Claude needn't explore blindly."""
    files = current_files(root)
    mods = current_modules(conn, root, files)
    if module not in mods:
        raise KeyError("no module %r (see mem_map_plan)" % module)
    mfiles = mods[module]
    code_all = [f for f in files if is_code(f)]
    deps = dependencies(root, mods, conn, all_files=code_all)
    used_by = sorted(m for m, ds in deps.items() if module in ds)
    out = ["# Module %s (%d files)" % (module, len(mfiles)), "Depends on: %s" % (", ".join(sorted(deps[module])) or "(none)"),
           "Used by: %s" % (", ".join(used_by) or "(none)"), "", "## Files and symbols (name:line)"]
    by_file = {}
    for f, name, line, _ in _symbols(conn, mfiles):
        by_file.setdefault(f, []).append("%s:%d" % (name, line))
    for f in mfiles[:200]:
        s = by_file.get(f, [])
        out.append("- %s: %s%s" % (f, ", ".join(s[:25]), " …+%d" % (len(s) - 25) if len(s) > 25 else ""))
    if len(mfiles) > 200:
        out.append("… %d more files" % (len(mfiles) - 200))
    tests = [f for f in code_all if is_test(f)]
    mset = set(mfiles)
    timps = _file_imports(conn, root, tests, set(code_all), suffix_index(code_all))
    seg = module.split("/")[-1].lower()
    cands = [t for t in tests if timps.get(t, set()) & mset or (seg != "root" and seg in t.lower())]
    out += ["", "## Candidate tests", "\n".join("- " + t for t in cands[:30]) or "(none found)"]
    st, ch = module_state(conn, root, module, mfiles)
    out += ["", "State: %s%s" % (st, (" — changed: " + ", ".join(ch[:20])) if ch else "")]
    return "\n".join(out)


RELATED_TYPES = ("decision", "gotcha", "dead_end", "task", "question")


def related(conn, mid, files, limit=10):
    """Decisions, gotchas, dead ends, open tasks and questions linked to the module, its files or their symbols."""
    targets = [mid] + ["file:" + f for f in files]
    for f in files:
        targets += [r[0] for r in conn.execute("select dst from edges where src=? and rel='defines'", ("file:" + f,))]
    seen, out = set(), []
    for i in range(0, len(targets), 500):
        chunk = targets[i:i + 500]
        rows = conn.execute(
            "select distinct n.id, n.type, n.title, n.status, n.updated from edges e join nodes n on n.id = e.src "
            "where e.dst in (%s) and n.type in (%s) and coalesce(n.status,'') not in ('done','dropped') "
            % (",".join("?" * len(chunk)), ",".join("?" * len(RELATED_TYPES))), chunk + list(RELATED_TYPES)).fetchall()
        for r in rows:
            if r["id"] not in seen:
                seen.add(r["id"])
                out.append(r)
    out.sort(key=lambda r: (RELATED_TYPES.index(r["type"]), r["updated"] or ""), reverse=False)
    return out[:limit], max(0, len(out) - limit)


def modules_for(conn, root, text):
    """Mapped modules that a piece of text (e.g. the next step) mentions, by module path or file path."""
    text = text or ""
    hits = set()
    for name, r in _rows(conn).items():
        if name != "root" and re.search(r"(?<![\w/.-])%s(?![\w-])" % re.escape(name), text):
            hits.add(name)
            continue
        if any(f in text for f in json.loads(r["files"] or "{}")):
            hits.add(name)
    return sorted(hits)


def _purpose(body):
    for l in (body or "").splitlines():
        if l.startswith("Purpose: "):
            return l[9:]
    return ""


def read(conn, root, module=None):
    rows = _rows(conn)
    ov = conn.execute("select body from nodes where id=?", (OVERVIEW_ID,)).fetchone()
    if not rows and not ov and not module:
        return "No repo map yet. Run /map-repo (ideally in a fresh chat) to build one."
    files = current_files(root)
    mods = current_modules(conn, root, files)
    cache = {}
    if module:
        name = module[7:] if module.startswith("module:") else module
        row = rows.get(name) or next((r for r in rows.values() if r["id"] == "module:" + db.slug(name)), None)
        if row is None:
            return "Module %r is not mapped yet. Mapped: %s. Run /map-repo to map it." % (name, ", ".join(sorted(rows)) or "(none)")
        node = conn.execute("select body from nodes where id=?", (row["id"],)).fetchone()
        st, ch = module_state(conn, root, row["name"], mods.get(row["name"], []), cache)
        head = "# Module %s" % row["name"]
        if st == "stale":
            head += ("\n⚠ STALE: %d file(s) changed since this note was written: %s%s. Check those against the code "
                     "before trusting this note; /map-repo --update refreshes it."
                     % (len(ch), ", ".join(ch[:10]), " …" if len(ch) > 10 else ""))
        text = head + "\n" + (node["body"] if node else "")
        rel, more = related(conn, row["id"], mods.get(row["name"]) or list(json.loads(row["files"] or "{}")))
        if rel:
            text += "\n\n## Related memory\n" + "\n".join("- [%s] %s (%s) — %s" % (r["type"], r["title"], r["status"], r["id"]) for r in rel)
            if more:
                text += "\n… %d more via mem_node %s" % (more, row["id"])
        return text
    out = ["# Repo map: %s" % Path(root).name]
    if ov:
        out += [ov["body"], ""]
    out.append("## Modules")
    for name in sorted(set(mods) | set(rows)):
        st, ch = module_state(conn, root, name, mods.get(name, []), cache)
        if st == "unmapped":
            out.append("- %s — (unmapped)" % name)
            continue
        node = conn.execute("select body from nodes where id=?", (rows[name]["id"],)).fetchone()
        out.append("- %s — %s%s" % (name, _purpose(node["body"] if node else "")[:140], " [STALE]" if st == "stale" else ""))
    out.append("\n_Read one note with mem_map {module}; open only the functions it points to._")
    return "\n".join(out)
