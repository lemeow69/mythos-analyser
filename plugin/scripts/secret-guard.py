#!/usr/bin/env python3
"""PostToolUse hook: tell Claude when a file it just wrote holds a hardcoded credential.

Reads the hook's JSON from stdin, scans only the file that was written, and, if
a high-confidence credential pattern is found, prints a JSON message that
Claude sees next to the tool result.

It never blocks, never prints a credential's value, makes no network calls, and
exits 0 on any error so that it cannot interfere with editing.

Turn it off with the environment variable ULTRONALYSER_GUARD=off.
Silence one line with a comment containing "ultronalyser-guard: allow".
"""
import json
import os
import re
import sys

MAX_BYTES = 1000000
MAX_HITS = 5
ALLOW_MARKER = "ultronalyser-guard: allow"

# High-precision patterns only: a noisy guard gets switched off.
PATTERNS = [
    ("private key block", re.compile(r"-----BEGIN (?:[A-Z]+ )*PRIVATE KEY-----")),
    ("AWS access key id", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")),
    ("GitHub token", re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{36,}|github_pat_[A-Za-z0-9_]{50,})")),
    ("Slack token", re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{20,}")),
    ("Stripe live key", re.compile(r"\b[sr]k_live_[A-Za-z0-9]{20,}")),
    ("Google API key", re.compile(r"\bAIza[0-9A-Za-z_\-]{35}\b")),
    ("Anthropic API key", re.compile(r"\bsk-ant-[A-Za-z0-9_\-]{20,}")),
    ("OpenAI API key", re.compile(r"\bsk-(?:proj-)?[A-Za-z0-9_\-]{40,}")),
]
URL_CREDENTIALS = re.compile(
    r"\b[a-z][a-z0-9+.\-]*://[^\s:/@'\"]+:([^\s@/'\"]{8,})@([^\s/:'\"]+)"
)
PLACEHOLDER = re.compile(
    r"example|placeholder|changeme|dummy|redacted|your[_-]|<[^>]+>|\$\{|\{\{|%\(|x{6,}|0{8,}|\*{4,}",
    re.I,
)
ENV_REFERENCE = re.compile(r"^\$[A-Za-z_][A-Za-z0-9_]*$")
WEAK_DEFAULTS = {"password", "postgres", "passw0rd", "secret123", "changeit", "rootroot"}
LOCAL_HOSTS = ("localhost", "127.0.0.1", "0.0.0.0", "host.docker.internal")
ENV_FILE = re.compile(r"^\.env(\..*)?$")
ENV_TEMPLATE = re.compile(r"\.(example|sample|template|dist)$")


def scan_line(line):
    """Return [(label, masked)] for credential-looking text on one line."""
    if ALLOW_MARKER in line:
        return []
    hits, taken = [], []
    for label, pattern in PATTERNS:
        for match in pattern.finditer(line):
            if any(match.start() < end and start < match.end() for start, end in taken):
                continue
            text = match.group(0)
            if PLACEHOLDER.search(text):
                continue
            taken.append((match.start(), match.end()))
            masked = "" if label == "private key block" else text[:4] + "..."
            hits.append((label, masked))
    for match in URL_CREDENTIALS.finditer(line):
        password, host = match.group(1), match.group(2).lower()
        if PLACEHOLDER.search(password) or ENV_REFERENCE.match(password):
            continue
        if password.lower() in WEAK_DEFAULTS:
            continue
        if host.startswith(LOCAL_HOSTS):
            continue
        hits.append(("password inside a connection URL", ""))
    return hits


def scan_file(path):
    name = os.path.basename(path)
    if ENV_FILE.match(name) and not ENV_TEMPLATE.search(name):
        return []  # local env files are where secrets are meant to live
    if not os.path.isfile(path) or os.path.getsize(path) > MAX_BYTES:
        return []
    with open(path, "rb") as handle:
        raw = handle.read()
    if b"\0" in raw[:4096]:
        return []
    found = []
    for number, line in enumerate(raw.decode("utf-8", "replace").splitlines(), 1):
        for label, masked in scan_line(line):
            found.append((number, label, masked))
            if len(found) >= MAX_HITS:
                return found
    return found


def main():
    if os.environ.get("ULTRONALYSER_GUARD", "").lower() in ("off", "0", "false", "no"):
        return
    event = json.load(sys.stdin)
    path = (event.get("tool_input") or {}).get("file_path")
    if not path:
        return
    if not os.path.isabs(path):
        path = os.path.join(event.get("cwd") or os.getcwd(), path)
    found = scan_file(path)
    if not found:
        return
    details = "; ".join(
        "line %d: %s%s" % (number, label, " (%s)" % masked if masked else "")
        for number, label, masked in found
    )
    message = (
        "ultronalyser secret guard: %s now appears to contain hardcoded credentials "
        "(%s). The write has already happened. Replace each one with an environment "
        "variable or secret-manager reference, and tell the user that any real "
        "credential that reached disk or a commit must be rotated. Do not repeat the "
        "values. If a line is a false positive, add a comment containing '%s' to it."
        % (path, details, ALLOW_MARKER)
    )
    json.dump(
        {"hookSpecificOutput": {"hookEventName": "PostToolUse", "additionalContext": message}},
        sys.stdout,
    )


if __name__ == "__main__":
    try:
        main()
    except Exception:
        pass  # a guard that crashes must not get in the way of editing
    sys.exit(0)
