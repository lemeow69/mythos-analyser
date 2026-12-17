---
name: map-repo
description: Use when the user types /map-repo or /map-repo --update, says "map this repo", "study the codebase once" or "refresh the repo map"; after pulling or merging new code; or when a hook or brief says the repo map has stale or unmapped modules. Builds or refreshes a token-saving repo map (one short note per module plus a one-screen overview) in the session-handover memory graph, which later chats read with mem_map instead of exploring the code.
---

# map-repo

Study the repo **once** and write a short note per module, so later chats read a few hundred tokens instead of
exploring the code. Notes live in the local memory graph (session-handover's `memgraph` MCP server, private, never
committed). Best run in a **fresh chat**: mapping reads a lot of code, and that should not crowd out real work.

Tools: `mem_map_plan`, `mem_map_context {module}`, `mem_map_write {...}`, `mem_map {module?}`.
The map belongs to the project the chat was launched in (the memory the start-of-chat brief came from), so call
them without `cwd`. To map a different repo, such as a nested one with its own memory, pass `cwd: "<repo path>"` on
every `mem_map_*` call.
If they are missing, use the CLI with the same names and args:
`PYTHONPATH="${CLAUDE_PLUGIN_ROOT}/scripts/session-handover" python3 -m memgraph.cli map_plan --json '{}'`

## /map-repo (first map, or continue an unfinished one)
1. `mem_map_plan` (on big repos `{only_todo: true}` keeps the list short). It lists modules (auto-detected from directories; big directories are split) with state
   `unmapped | fresh | stale`, plus `todo`. If the module split looks wrong for this codebase, say so in a
   line and use `paths` on `mem_map_write` to define a module yourself.
2. For each module in `todo`, **up to 8 per session**:
   - `mem_map_context {module}` gives its files, symbols with line numbers, computed depends-on and used-by, and candidate tests.
   - Read only what you need to understand it: entry points, the main types and functions, and the README or docstrings. Skim; don't read every file.
   - `mem_map_write` with:
     - `purpose`: 1-3 sentences.
     - `entry_points`: files.
     - `key_functions`: names, which are resolved to file:line.
     - `invariants`: rules that must hold.
     - `gotchas`.
     - `tests`: where they are and how to run them.

     Aim for about 250 words; deps and the commit are added automatically.
3. If `todo` still has modules after 8 (or your context is getting heavy), stop and tell the user:
   "Mapped N of M modules. Run /map-repo again in a fresh chat to continue." The next run picks up the unmapped ones.
4. When every module is mapped, write the overview: `mem_map_write {module: "overview", purpose: "<text>"}`.
   It must fit on one screen (at most 25 lines): what the system does, the main flow through the modules (A → B → C),
   where to start for common changes, and cross-cutting rules. The module list with purposes is appended
   automatically when it's read.
5. Show the user `mem_map` (the overview) and say it's done.

## /map-repo --update
1. `mem_map_plan {only_todo: true}`. Only modules with state `stale` (files changed since the note's commit or mtime) or `unmapped`
   (new) need work; `changed` lists the files.
2. For each, `mem_map_context`, read the **changed files** (and enough around them), and rewrite the note with
   `mem_map_write`. Keep what's still true.
3. If modules were added or removed, or the flow changed, rewrite the overview too. Report what was refreshed.

## After a pull (automatic)
When Claude runs `git pull`, `merge`, `rebase`, `switch`/`checkout` (or `gh pr checkout`) in a mapped repo, a hook tells it
which notes went stale and which new modules arrived. Refresh exactly those, using the --update steps above, without
waiting to be asked, then say in one line which notes were refreshed. If the hook says there are more than 8, ask the
user first. Pulls the user runs in their own terminal aren't seen by the hook; the next chat's brief lists those stale modules.

## Working with session-handover
- `/session-handover` keeps the map fresh: at handover Claude rewrites the notes of modules it changed that session, so with the after-pull hook you rarely need `--update` at all (only for pulls made outside Claude).
- Decisions, gotchas, dead ends and open tasks recorded by session-handover that touch a module's files show up under **Related memory** when the note is read.
- The start-of-chat brief names stale modules, points the next step at its module's note, and suggests `/map-repo` when a code repo has no map.

## Using the map (any later chat)
- Start with `mem_map` (overview), then `mem_map {module}` for the module the task touches. Open only the files and
  functions the note points to (`key_functions` carry file:line).
- A note marked **STALE** lists the changed files: trust the rest, but check those files before relying on the note.
  Offer `/map-repo --update` if many notes are stale.
- When you learn something a note should say (a new gotcha or rule), rewrite that note with `mem_map_write`.

## Sharing
Only when the user asks: `mem_promote {id: "module:<slug>"}` (or `repo_map:overview`) writes
`<repo>/.claude/memory/modules/<slug>.md` for them to review and commit.
