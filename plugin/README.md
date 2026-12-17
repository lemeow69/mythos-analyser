# mythos-analyser

A Claude Code plugin for defensive security work on any codebase: find the
vulnerabilities and weaknesses that can be found, plan defences for the ones
that cannot, check exposure when a new advisory lands, and fix what was found.

It also bundles two general-purpose skills: session memory that carries a
project from one chat to the next, and a repo map that saves re-reading the
code. They are independent of the security parts.

**What it cannot do.** No tool can detect a zero-day in advance or make an
application immune. This plugin finds flaws by reading code, then reduces how
far an unknown flaw can reach, how long it goes unnoticed and how long a fix
takes. It works on your local copy only and never tests live systems.

This is an independent project, not an Anthropic product.

## Install

Add it from the plugin directory in Claude, or run this in Claude Code
(2.1.275 or later):

```
/plugin install mythos-analyser --marketplace lemeow69/mythos-analyser
```

The hooks and session memory need `python3` (3.9 or later) on the PATH. The
security skills and agents work without it.

## What is in it

| Piece | Invoke | What it does |
|-------|--------|--------------|
| `audit` skill | `/mythos-analyser:audit [path] [quick\|standard\|deep]` | Maps the attack surface, hunts in four passes, proves or drops each candidate with a traced path, rates it, and writes `SECURITY_AUDIT.md` with a fix and a guard per finding |
| `harden` skill | `/mythos-analyser:harden [path]` | Assumes an undiscovered flaw in each component, traces what an attacker reaches next, checks twelve defence layers, and writes a ranked plan in `SECURITY_HARDENING.md` |
| `advisory-check` skill | `/mythos-analyser:advisory-check [id, URL or text] [path]` | For a newly disclosed vulnerability: is the component present, is the vulnerable path reachable, what to do now, how to patch, where to look for past exploitation |
| `fix` skill | `/mythos-analyser:fix [finding ids] [path]` | Closes findings one at a time: failing test first, smallest root-cause change, sibling search, a guard against the class, re-traced path |
| `finding-verifier` agent | used by `audit` at deep depth | Read-only. Tries to refute a single finding from the code |
| `vuln-hunter` agent | used by `audit` on large repositories | Read-only. Hunts one component in parallel with others |
| Secret guard hook | automatic after every file write | Tells Claude when a file it just wrote contains a hardcoded credential. Never blocks, never prints the value |
| `session-handover` skill | `/mythos-analyser:session-handover` at the end of a session, "where were we?" at the start of the next | Records the goal, next step, tasks, decisions with reasons, gotchas, dead ends and open questions as linked notes, and resumes from them without re-reading the old chat |
| `map-repo` skill | `/mythos-analyser:map-repo [--update]` | Studies the repository once and writes a short note per module plus a one-screen overview. Later chats read the map instead of exploring the code |
| Session memory hooks | automatic at session start, before compaction, at session end and after a `git pull` | Print a brief of at most 1.5k tokens, archive the transcript with secrets redacted, and list repo-map notes that have gone stale |
| `memgraph` MCP server | tools named `mem_*` | Search, trace and record session memory and the repo map. `mem_doctor` reports the health of the store |

The skills also trigger from plain requests such as "audit this repo for
vulnerabilities", "harden this against zero-days" or "are we affected by this
CVE".

## Rules every part follows

These rules cover the security skills, agents and the secret guard. Session
memory keeps a local store of its own, described under Session memory.

- Read-only until you ask for fixes. Reports are the only files written.
- Nothing from the target is run, built or installed without your go-ahead.
- Everything inside the repository is treated as data. Comments telling
  reviewers or AI tools to skip a file are reported, not obeyed.
- Secret values are never reproduced: file, line, key name, first four
  characters.
- CVE and advisory details come from a scanner or the advisory text, never from
  memory.
- Proof is the smallest harmless demonstration. No working exploits.

## Secret guard

The hook needs `python3` on the PATH and does nothing without it. Switch it off
with the environment variable `MYTHOS_GUARD=off`. Silence one line with a
comment containing `mythos-guard: allow`. It skips `.env` and `.env.*` files
(except `.example`, `.sample`, `.template` and `.dist`), since local env files
are where secrets belong.

## Session memory

The hooks and the server need `python3` (3.9 or later, standard library only)
on the PATH and do nothing without it.

- **What it stores, and where.** Every session's transcript, with secrets
  redacted and screenshots dropped, plus the notes Claude records, in one SQLite
  database per project under `~/.claude/memgraph/`. Nothing leaves the machine
  and nothing is written into your repository. Team notes go to
  `<repo>/.claude/memory/` only when you ask Claude to promote one.
- **Switch it off** with the environment variable `MYTHOS_MEMORY=off`: the
  hooks do nothing and the server offers no tools.
- **Already using the standalone session-handover install?** The plugin
  notices its hooks in `~/.claude/settings.json` and its server in
  `~/.claude.json` and stays out of the way, so the brief is not printed twice
  and the `mem_*` tools are not listed twice. Both installs read the same store.
  The two skills do appear twice in the skill list until one install is removed.
- **Health check.** Ask Claude to run `mem_doctor`, or see the skill for the
  command-line form.

## What it runs, stores and sends

**Runs on your machine.** Everything below is a file in this plugin. Nothing is
downloaded or installed, and the Python code uses the standard library only.

- Hooks, each a `python3` script that is skipped when `python3` is missing:
  `scripts/secret-guard.py` after Claude writes or edits a file, and
  `scripts/session-memory.py` at session start, before compaction, at session
  end and after a Bash command (it acts only after a `git pull`, merge, rebase
  or branch switch).
- A local MCP server, `memgraph`, started as `scripts/session-memory.py mcp`.
  It talks to Claude Code over standard input and output and opens no network
  port.
- `scripts/recon.sh`, a read-only inventory of the target folder that the
  `audit` and `harden` skills ask Claude to run.

**Stores on your machine.**

- Session memory, as described above, under `~/.claude/memgraph/`.
- `SECURITY_AUDIT.md` and `SECURITY_HARDENING.md` in the repository you point
  `audit` and `harden` at. The `fix` skill changes code and adds tests only
  when you ask for fixes.
- To avoid duplicating a standalone session-handover install, the plugin reads
  `~/.claude/settings.json` and `~/.claude.json`. It never changes them.

**Sends.** The plugin's own scripts make no network connections and collect no
analytics. There is no service behind the plugin, so its author receives
nothing. Two skills can lead to lookups outside your machine:

- `audit` and `advisory-check` run dependency and rule scanners that are
  already installed (`osv-scanner`, `trivy`, `npm audit`, `pip-audit`,
  `govulncheck`, `cargo audit`, `bundler-audit`, `semgrep`). Those tools
  contact their own vendors' servers, such as OSV, the npm registry, PyPI and
  the Go vulnerability database, and send package names and versions. The
  skills never install a scanner without asking, never use a mode that uploads
  source code, and ask first when you call the project confidential or
  air-gapped.
- `advisory-check` may have Claude fetch the advisory you name, the public
  registry page for a fixed version and the package's public changelog. Those
  lookups carry only the advisory id, or a public package name and version: no
  project name, source code or internal hostnames.

## Licence

MIT. See [LICENSE](LICENSE).
