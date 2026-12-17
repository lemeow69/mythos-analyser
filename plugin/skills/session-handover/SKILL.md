---
name: session-handover
description: Use when the user says handover, hand off, wrap up, save context, "remember this", resume, "where were we", "where we at", "what were we doing", "continue from last session", or asks whether session memory is working or why it is large; when a "Session memory (session-handover)" brief is in context; when a PreCompact message asks for /session-handover; or before reading many files to rebuild context that may already be recorded. Session memory and handover for projects, kept in a local knowledge graph (MCP tools `mem_*`) plus team Markdown notes.
---

# Session handover

Memory has two tiers. Both are local; nothing leaves the machine.
- **Local graph** (`~/.claude/memgraph/<repo-id>/memory.db`, private): every session's transcript (secrets redacted, screenshots kept as `[image]`), nodes, edges, code index. Hooks archive transcripts automatically at PreCompact and SessionEnd, so the raw record is never lost.
- **Team notes** (`<repo>/.claude/memory/**.md`, committed by the user): standards, decisions, modules, gotchas. Written **only** by `mem_promote`, and only when the user asks.

**One memory per project**: the folder the chat was launched in (its git root), wherever the chat has `cd`'d since. Call the tools without `cwd`; that is this project's memory, the one the brief came from. Pass `cwd` only to reach a different project's memory, such as one the brief lists under **Nested project memories**.

The SessionStart hook injects a brief of at most 1.5k tokens. Treat it as the index: pull detail on demand and never reread the whole history.

## Tools (MCP server `memgraph`)
| Need | Tool |
|---|---|
| Overview | `mem_brief` |
| Find anything (nodes, team notes, past transcripts) | `mem_search {q, kinds?}` |
| Follow the graph | `mem_node {id, depth?}` |
| Exact original wording | `mem_trace {session, turn_from, turn_to}` |
| Where is function/file X | `mem_code {query}` |
| Record | `mem_add {type, title, body, status, sources, links:[{dst, rel}]}`, `mem_link`, `mem_update_status` |
| Turn one old session into notes | `mem_ingest_next {session}`: compact pages (the conversation, long messages clipped, tool calls tallied). `full: true` gives raw chunks and costs about 15x more |
| Share with team | `mem_promote {id}` (only on request) |
| Refresh code index | `mem_reindex` |
| Repo map (module notes) | `mem_map {module?}`; build or refresh with `/map-repo` (`--update`) |
| Is memory healthy, why is it large | `mem_doctor` (read-only report); `{fix: true}` cleans up, only when the user asks |

If the MCP tools are missing, use the CLI with the same names and args:
`PYTHONPATH="${CLAUDE_PLUGIN_ROOT}/scripts/session-handover" python3 -m memgraph.cli search --json '{"q":"auth"}'`

Node ids are `<type>:<slug-of-title>`, e.g. `decision:use-jwt-rotation`. Files are `file:<relpath>`, symbols `symbol:<relpath>::<Name>`, sessions `session:<id>`.

## Resume mode (start of session / "where were we")
1. Read the injected brief (or call `mem_brief`). Do **not** reread files or transcripts wholesale.
2. If the brief shows a **Repo map**, read `mem_map` (overview) and `mem_map {module}` for the area you're working in **before exploring code** (the brief names the next step's module when it can). The note ends with **Related memory**: the decisions, gotchas and open tasks linked to that module. Open only the functions the note points to. A STALE note lists the files to double-check. If the brief says **No repo map yet**, suggest `/map-repo` once; don't run it unasked.
3. For the task at hand, `mem_node` the goal, the open tasks and the relevant decisions (depth 1–2), and `mem_search` for specifics. Open source files only once the graph points at them.
4. **Last session** in the brief means the previous chat ended without a handover; the brief shows what it was about and how it ended. If today's task continues it, run `mem_ingest_next {session: "<that id>"}` until it says fully ingested, recording what matters as you go (types below) with `sources: session:<id>#turns a-b`. If today's task is unrelated, leave it.
5. **Pending ingest** lists older chats without notes. Ingest one only when today's task needs its history: one session, by id. The list is a backlog, not a to-do; everything in it stays searchable with `mem_search`.
6. **Nested project memories**: when the task lives in one of the listed projects, read its brief too with `mem_brief {cwd: "<its path>"}`.
7. Need the exact wording of an earlier exchange? Use `mem_trace` on the turn range from a node's `sources`.

## Handover mode (/session-handover, "wrap up", or after a PreCompact warning)
Write from **your current context**; do not reread the conversation. Go through every item. Skipping one is how information gets lost.

1. **goal**: what this line of work is for (update the existing goal node if unchanged).
2. **next_step**: the exact next action, concrete enough to start cold ("run `pytest tests/auth -k rotate`, then fix the expiry off-by-one in `auth/jwt.py:refresh`").
3. **task**: every task touched, with its status (`open | in_progress | blocked | done | dropped`). Mark finished ones done with `mem_update_status`.
4. **decision**: each decision with **Why** and **Rejected alternatives** in the body; link it to the files and symbols it touches (`touches`), to its module (`module:<slug>`) if the repo is mapped, and to anything it supersedes. Link gotchas and dead ends to files or modules the same way, so they show up when that module's note is read.
5. **gotcha**: surprising behaviour, environment quirks, flaky tests, config traps.
6. **dead_end**: approaches tried that failed, and why (prevents retrying them).
7. **question**: anything unresolved or waiting on the user. Open questions appear in the next brief.
8. **Cross-check files**: `mem_node session:<current-id>` lists the files the hooks saw edited. Every file that matters should be linked from a task or decision.
9. **Repo map** (only if the brief shows one): `mem_map_plan {only_todo: true}`. For each stale module whose changed files **you edited this session**, and each new module you created, rewrite its note with `mem_map_write` from your current context. Call `mem_map {module}` first and keep what's still true. Leave modules changed by others alone and mention `/map-repo --update` instead. Say which notes you updated.
10. Every node gets `sources: session:<id>#turns a-b`. Get the id with `echo $CLAUDE_CODE_SESSION_ID`; add the turn range if you know it, otherwise just `session:<id>`. This citation is what marks the chat as recorded: without it, the next brief reports this chat as having no notes and offers it for ingest again.
11. Call `mem_brief` and check it reads as a complete restart point. Show it to the user in at most 10 lines.

Ask before calling `mem_promote`: "Promote decision X to the team notes in `.claude/memory/`?" The user commits it themselves.

## While working (cheap, continuous)
- After Claude pulls or merges new code, the after-pull hook may list stale module notes: refresh them as the map-repo skill says.
- Record a decision or gotcha with `mem_add` **when it happens**, not only at handover.
- Before exploring the codebase, try `mem_map` (repo map), `mem_search` and `mem_code` first.
- Prefer updating an existing node (same type + title gives the same id) over creating near-duplicates.
- Asked whether memory is working, or why it takes so much space: `mem_doctor`, and relay its report.

## Edge types
`touches` (task/decision/session → file/symbol), `decided_by` (task → decision), `blocks`, `supersedes`, `fixes` (commit/task → task/gotcha), `derived_from` (node → session), `links` (generic; team notes' `[[wikilinks]]`).

## Never
- Put secrets in nodes on purpose (mem_add redacts common key formats, but not everything).
- Write to `.claude/memory/` except through `mem_promote` at the user's request.
- Paste whole transcripts back into context; trace narrow turn ranges.
- Ingest the chat you are in; record it from context.
- Run `mem_doctor {fix: true}` unless the user asked for a cleanup.
