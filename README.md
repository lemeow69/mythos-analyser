# ultronalyser

A Claude Code plugin for defensive security work on any codebase: find the
vulnerabilities and weaknesses that can be found, plan defences for the ones
that cannot, check exposure when a new advisory lands, and fix what was found.

**What it cannot do.** No tool can detect a zero-day in advance or make an
application immune. This plugin finds flaws by reading code, then reduces how
far an unknown flaw can reach, how long it goes unnoticed and how long a fix
takes. It works on your local copy only and never tests live systems.

It also bundles two general-purpose skills: session memory that carries a
project from one chat to the next, and a repo map that saves re-reading the
code. They are independent of the security parts.

What each skill, agent and hook does, the rules they follow, and what the
plugin runs, stores and sends are in [plugin/README.md](plugin/README.md). That
file ships with the plugin.

## Editions

- **Full** (`plugin/`): everything described above. Install it from this
  repository as shown below.
- **Skills only** (`skills-edition/`): the four security skills and the two
  agents, with no hooks, no MCP server and no scripts. This is the form that
  Anthropic's plugin directory accepts from an organization it has not
  verified. It is built from `plugin/`, and its own README says what it does.
  The directory also refuses commands, package tool names and the names of
  settings files in such a plugin's text, so this edition says those in words,
  and takes its inventory from a checklist where the full edition runs a
  script.

Install one or the other, not both: they share the skill names.

## Install

Before version 2.0.0 the plugin was called `mythos-analyser`. The repository
keeps that name; the plugin, its marketplace and its commands are now
`ultronalyser`. The switches and the allow marker were renamed with it:
`ULTRONALYSER_GUARD`, `ULTRONALYSER_MEMORY` and `ultronalyser-guard: allow`.
If you installed the earlier name, uninstall it and install again with the
lines below.

```
/plugin marketplace add lemeow69/mythos-analyser
/plugin install ultronalyser@ultronalyser-marketplace
```

From a shell:

```bash
claude plugin marketplace add lemeow69/mythos-analyser
```

```bash
claude plugin install ultronalyser@ultronalyser-marketplace
```

To try a local checkout without installing:

```bash
claude --plugin-dir ./plugin
```

### Without the terminal (desktop app)

The desktop app reads the same settings files as the terminal. Registering the
marketplace in `~/.claude/settings.json` is the documented route; the
`enabledPlugins` line follows the format Claude Code writes itself but has not
been tested from this repository:

```json
{
  "extraKnownMarketplaces": {
    "ultronalyser-marketplace": {
      "source": { "source": "github", "repo": "lemeow69/mythos-analyser" }
    }
  },
  "enabledPlugins": {
    "ultronalyser@ultronalyser-marketplace": true
  }
}
```

Then start a new session and look for the plugin under the + button next to
the prompt box (Plugins, then Manage plugins).

## Repository layout

```
.claude-plugin/marketplace.json   marketplace entry pointing at ./plugin
LICENSE                           MIT; plugin/LICENSE is the copy that ships
plugin/                           the plugin that gets installed
  .claude-plugin/plugin.json
  README.md                       what it does, and what it runs, stores and sends
  .claude-plugin/icon.png         listing icon
  .mcp.json                       starts the memgraph server
  skills/{audit,harden,advisory-check,fix}/
  skills/{session-handover,map-repo}/
  agents/{finding-verifier,vuln-hunter}.md
  hooks/hooks.json
  scripts/recon.sh                read-only inventory used by audit and harden
  scripts/secret-guard.py         the hook
  scripts/session-memory.py       starts the session memory hooks and server
  scripts/session-handover/       the session memory code
skills-edition/                   the skills-only edition: the four security skills and
                                  the two agents, no hooks, server or scripts
```

This repository holds released versions of the plugin. Its tests and evaluation
material are kept separately.

## Licence

MIT. See [LICENSE](LICENSE).
