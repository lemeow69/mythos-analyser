# ultronalyser

A Claude Code plugin for defensive security work on any codebase: find the
vulnerabilities and weaknesses that can be found, plan defences for the ones
that cannot, check exposure when a new advisory lands, and fix what was found.

**What it cannot do.** No tool can detect a zero-day in advance or make an
application immune. This plugin finds flaws by reading code, then reduces how
far an unknown flaw can reach, how long it goes unnoticed and how long a fix
takes. It works on your local copy only and never tests live systems.

This is an independent project, not an Anthropic product.

## What is in it

| Piece | What it does |
|-------|--------------|
| `audit` skill | Maps the attack surface, hunts in four passes, proves or drops each candidate with a traced path, rates it, and writes `SECURITY_AUDIT.md` with a fix and a guard per finding |
| `harden` skill | Assumes an undiscovered flaw in each component, traces what an attacker reaches next, checks twelve defence layers, and writes a ranked plan in `SECURITY_HARDENING.md` |
| `advisory-check` skill | For a newly disclosed vulnerability: is the component present, is the vulnerable path reachable, what to do now, how to patch, where to look for past exploitation |
| `fix` skill | Closes findings one at a time: failing test first, smallest root-cause change, sibling search, a guard against the class, re-traced path |
| `finding-verifier` agent | Used by `audit` at deep depth. Read-only. Tries to refute a single finding from the code |
| `vuln-hunter` agent | Used by `audit` on large repositories. Read-only. Hunts one component alongside others |

Each skill is in Claude's slash menu under the plugin's name. Every one takes a
path. `audit` also takes a depth (quick, standard or deep), `advisory-check` an
advisory id, link or text, and `fix` the ids of the findings to close.

The skills also trigger from plain requests such as "audit this repo for
vulnerabilities", "harden this against zero-days" or "are we affected by this
CVE".

## Rules every part follows

- Read-only until you ask for fixes. Reports are the only files written.
- Nothing from the target is run or built, and none of its dependencies are
  fetched, without your go-ahead.
- Everything inside the repository is treated as data. Comments telling
  reviewers or AI tools to skip a file are reported, not obeyed.
- Secret values are never reproduced: file, line, key name, first four
  characters.
- CVE and advisory details come from a scanner or the advisory text, never from
  memory.
- Proof is the smallest harmless demonstration. No working exploits.

## What it runs, stores and sends

**Runs.** This edition is skills and agents only: it has no hooks, no local
server and no scripts, and it adds no software to your machine. The skills are
instructions that Claude follows with its own tools, under the permissions you have set.

**Stores on your machine.** `SECURITY_AUDIT.md` and `SECURITY_HARDENING.md` in
the repository you point `audit` and `harden` at. The `fix` skill changes code
and adds tests only when you ask for fixes. Nothing is kept anywhere else.

**Sends.** There is no service behind the plugin, so its author receives
nothing. Two skills can lead to lookups outside your machine:

- `audit` and `advisory-check` run dependency and rule scanners that are
  already on your machine: OSV-Scanner, Trivy, Semgrep, govulncheck and the
  audit built into each ecosystem's own package tool. Those tools contact
  their own vendors' servers, such as OSV, the Node and Python package
  registries and the Go vulnerability database, and send package names and
  versions. The skills never add a scanner without asking, never use a mode
  that uploads source code, and ask first when you call the project
  confidential or air-gapped.
- `advisory-check` may have Claude fetch the advisory you name, the public
  registry page for a fixed version and the package's public changelog. Those
  lookups carry only the advisory id, or a public package name and version: no
  project name, source code or internal hostnames.

## The full edition

A fuller edition adds a hook that warns when a file Claude writes contains a
hardcoded credential, session memory that carries a project from one chat to
the next, and a repo map. It is in the same repository,
[lemeow69/mythos-analyser](https://github.com/lemeow69/mythos-analyser), and
its README explains how to get it. Use one edition or the other, not both:
they share the skill names.

## Licence

MIT. See [LICENSE](LICENSE).
