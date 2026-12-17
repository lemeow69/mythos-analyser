#!/usr/bin/env python3
"""PostToolUse(Bash) hook: after Claude runs git pull/merge/rebase/switch/checkout in a mapped repo,
tell it which module notes the new code made stale, so it refreshes them right away.
Silent (no output, no db created) for other commands, unmapped repos, or when nothing is stale."""
import json
import re
import shlex

from _common import guarded, read_payload, db  # noqa: E402
from memgraph import codeindex, repomap  # noqa: E402

SUBCOMMANDS = {"pull", "merge", "rebase", "switch", "checkout"}
OPTS_WITH_ARG = {"-C", "-c", "--git-dir", "--work-tree", "--namespace"}
AUTO_LIMIT = 8


def is_pull_like(command):
    for part in re.split(r"&&|\|\||;|\|", command or ""):
        try:
            toks = shlex.split(part)
        except ValueError:
            toks = part.split()
        i = 0
        while i < len(toks):
            if toks[i] == "git" or toks[i].endswith("/git"):
                j = i + 1
                while j < len(toks) and toks[j].startswith("-"):
                    j += 2 if toks[j] in OPTS_WITH_ARG else 1
                if j < len(toks) and toks[j] in SUBCOMMANDS:
                    return True
            if toks[i] == "gh" and toks[i + 1:i + 3] == ["pr", "checkout"]:
                return True
            i += 1
    return False


def _added_since(root, shas):
    """Files added since the oldest recorded map commit (to tell new modules from never-mapped ones)."""
    out = set()
    for sha in shas:
        r = codeindex._git(root, "diff", "--name-only", "--diff-filter=A", sha)
        if r is not None:
            out |= set(l for l in r.splitlines() if l)
    return out


def message(conn, root):
    if not conn.execute("select 1 from modules limit 1").fetchone():
        return None
    pl = repomap.plan(conn, root, reindex=False)
    stale = [m for m in pl["modules"] if m["state"] == "stale"]
    unmapped = [m["module"] for m in pl["modules"] if m["state"] == "unmapped"]
    new = []
    if unmapped:
        shas = {r[0] for r in conn.execute("select commit_sha from modules where commit_sha is not null")}
        added = _added_since(root, shas)
        mods = repomap.current_modules(conn, root)
        new = [m for m in unmapped if any(f in added for f in mods.get(m, []))]
    todo = [m["module"] for m in stale] + new
    if not todo:
        return None
    parts = ["Repo map: that git command changed code in %d mapped module(s)." % len(todo)]
    if stale:
        parts.append("Stale notes: " + "; ".join("%s (%s)" % (m["module"], ", ".join(m["changed"][:5])) for m in stale) + ".")
    if new:
        parts.append("New modules without notes: %s." % ", ".join(new))
    if len(todo) > AUTO_LIMIT:
        parts.append("That's more than %d, so ask the user before refreshing (it costs tokens); if they agree, follow "
                     "the map-repo skill's --update steps." % AUTO_LIMIT)
    else:
        parts.append("Following the map-repo skill's --update steps, refresh just these now: mem_map_context {module}, "
                     "read the changed files, then rewrite the note with mem_map_write (keep what's still true). "
                     "Then tell the user in one line which notes you refreshed.")
    return " ".join(parts)


def main():
    p = read_payload()
    if p.get("tool_name") not in (None, "Bash"):
        return
    if not is_pull_like((p.get("tool_input") or {}).get("command", "")):
        return
    root = db.repo_root(p.get("cwd") or ".")
    if not db.db_path(root).exists():
        return
    conn = db.connect(root)
    try:
        msg = message(conn, root)
    finally:
        conn.close()
    if msg:
        print(json.dumps({"hookSpecificOutput": {"hookEventName": "PostToolUse", "additionalContext": msg}}))


if __name__ == "__main__":
    guarded(main)
