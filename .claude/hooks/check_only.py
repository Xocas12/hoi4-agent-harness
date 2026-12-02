#!/usr/bin/env python3
"""PreToolUse hook for the reviewer agent: let it run checks, never change code.

Bash: every segment of the command (split on ; && || | and newlines, outside quotes) must
be a read-only inspection or one of the offline checks in .claude/skills/verify-*.
Anything that could reach a paid model, the live game or the remote is refused.
Edit/Write: only docs/agentic/lessons.md.

Exit 0 allows the call, exit 2 blocks it and the stderr text goes back to the agent.
Test: python .claude/hooks/test_check_only.py
"""

from __future__ import annotations

import json
import re
import sys

LESSONS = "docs/agentic/lessons.md"

ALLOWED = [
    r"(\S*/)?ruff check( .*)?",
    r"(\S*/)?(pytest|python -m pytest)( .*)?",
    r"(\S*/)?hoi4-harness (doctor|prompt|play|eval|measure)( .*)?",
    r"(\S*/)?python3? \.github/scripts/check_run\.py( .*)?",
    r"git (diff|log|show|status|grep|rev-parse|merge-base|ls-files)( .*)?",
    r"(grep|rg|cat|head|tail|wc|ls|sed -n|sort|uniq|cut|tr|date|echo|true|test)( .*)?",
    r"find( .*)?",
    r"cd \S+",
    r"unset( [A-Z0-9_]+)+",
    r"[A-Z][A-Z0-9_]*=\S*",                       # a bare assignment (B=.venv/Scripts)
    r"for \w+ in .*", r"do( .*)?", r"done",
]

FORBIDDEN = [
    (r"--provider[ =](?!scripted\b)", "only --provider scripted is allowed"),
    (r"--adapter[ =](?!mock\b)", "only --adapter mock is allowed"),
    (r"HOI4_LLM_PROVIDER=|HOI4_ADAPTER=|HOI4_LIVE", "provider/adapter/live switches are off limits"),
    (r"tests/live", "tests/live needs a game or a paid key"),
    (r"live-model|gh workflow run", "the live-model workflow spends money"),
    (r"--fix\b|--unsafe-fixes|--write-baseline", "fixing flags write files"),
    (r"find .*-(delete|exec)", "find may not delete or exec"),
    (r"`|\$\((?!date )", "no command substitution except $(date ...)"),
    (r"\bsed (?!-n)", "sed is allowed only as sed -n"),
]


def segments(command: str) -> list[str]:
    """Split on ; && || | and newlines that are outside single or double quotes."""
    command = command.replace("\\\n", " ")
    parts, current, quote, i = [], [], None, 0
    while i < len(command):
        ch = command[i]
        if quote:
            current.append(ch)
            if ch == quote:
                quote = None
        elif ch in "'\"":
            quote = ch
            current.append(ch)
        elif ch in ";\n" or (ch == "|") or command.startswith("&&", i):
            parts.append("".join(current))
            current = []
            if command.startswith(("&&", "||"), i):
                i += 1
        else:
            current.append(ch)
        i += 1
    parts.append("".join(current))
    return [p.strip() for p in parts if p.strip() and not p.strip().startswith("#")]


def unquoted(segment: str) -> str:
    return re.sub(r"'[^']*'|\"[^\"]*\"", "''", segment)


def strip_redirects(segment: str) -> tuple[str, str | None]:
    """Drop harmless redirects; report a redirect that writes a file."""
    segment = re.sub(r"\s*(2>&1|[12]?>\s*/dev/null)", "", segment)
    if ">" in unquoted(segment):
        return segment, "writing files with > is not allowed"
    return segment, None


def strip_env_prefix(segment: str) -> str:
    return re.sub(r"^([A-Z][A-Z0-9_]*=\S*\s+)+(?=\S)", "", segment)


def check_bash(command: str) -> str | None:
    for pattern, reason in FORBIDDEN:
        if re.search(pattern, command):
            return reason
    command = re.sub(r"\$\(date \+[^)\s]*\)", "DATE", command)
    for raw in segments(command):
        raw = re.sub(r"\s+#[^'\"]*$", "", raw)      # a trailing comment
        seg, problem = strip_redirects(raw)
        if problem:
            return f"{problem}: {raw!r}"
        seg = strip_env_prefix(seg).replace("$B/", "")
        if not any(re.fullmatch(p, seg, flags=re.S) for p in ALLOWED):
            return f"not a check command: {raw!r}"
    return None


def check(data: dict, role: str = "reviewer") -> str | None:
    tool = data.get("tool_name", "")
    args = data.get("tool_input", {}) or {}
    if tool == "Bash":
        return check_bash(args.get("command", ""))
    if tool in ("Edit", "Write", "MultiEdit", "NotebookEdit"):
        path = str(args.get("file_path", "")).replace("\\", "/")
        if role == "planner":
            ok = "/docs/agentic/runs/" in path or path.startswith("docs/agentic/runs/")
            return None if ok else "the planner may only write docs/agentic/runs/<id>/plan.md"
        return None if path.endswith(LESSONS) else f"the reviewer may only edit {LESSONS}"
    return None


def main() -> int:
    role = sys.argv[1] if len(sys.argv) > 1 else "reviewer"
    problem = check(json.load(sys.stdin), role)
    if problem:
        print(f"{role} hook blocked this: {problem}. Report it instead of working around it.",
              file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
