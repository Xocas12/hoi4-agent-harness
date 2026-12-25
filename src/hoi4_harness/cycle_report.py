"""Where a plan cycle's wall time goes, from a responder's timeline.jsonl (#595).

``python -m hoi4_harness.cycle_report <timeline.jsonl> [--chat-out <chat.out>]``

A cycle is ``plan_start`` .. ``decided`` .. ``applied``:

* build: ``plan_start`` to the ask (the prompt; ``decided.ts - decided.seconds - plan_start.ts``);
* model: ``decided.seconds`` (the model's turn, its tool calls included);
* apply: ``decided`` to ``applied`` (delivery and, before #595, the launch files);
* total: ``plan_start`` to ``applied``.

The model time is split by the turn's tool calls and by whether its process was started for it.
A timeline from #595 on carries both in ``decided`` (``tools``, ``cold``). For an older one
(rehearsal 9) ``--chat-out`` reads them from the responder's console log: the ``tool <name>:``
lines and ``claude session started (<TAG> plan`` before each ``responder <TAG>: plan job`` line.
That log has no timestamps, so its jobs are paired with the timeline's ``decided`` marks in
order; when it has one job more (a job whose turn never decided), the one left out is the one
whose removal pairs tool counts and model seconds best, and the report says which.
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
from collections import defaultdict
from pathlib import Path


def cycles(events: list[dict]) -> list[dict]:
    out, cur = [], None
    for e in events:
        kind = e.get("kind")
        if kind == "plan_start":
            cur = {"start": e["ts"], "date": e.get("date", "")}
        elif kind == "decided" and cur is not None and "decided" not in cur:
            cur["decided"] = e["ts"]
            cur["model"] = float(e.get("seconds") or 0.0)
            for key in ("tools", "turns", "cold", "first_event_s", "context_tokens", "prompt_chars",
                        "rules_chars"):
                if key in e:
                    cur[key] = e[key]
        elif kind == "applied" and cur is not None and "decided" in cur:
            cur["applied"] = e["ts"]
            if "apply_s" in e:
                cur["apply_s"] = e["apply_s"]
            cur["build"] = max(0.0, cur["decided"] - cur["model"] - cur["start"])
            cur["apply"] = cur["applied"] - cur["decided"]
            cur["total"] = cur["applied"] - cur["start"]
            cur["changed"] = bool(e.get("applied"))
            out.append(cur)
            cur = None
    return out


def chat_out_jobs(text: str, tag: str) -> list[tuple[bool, int]]:
    """``(cold, tool calls)`` per plan job, in order, from a responder's console log."""
    jobs, cold, tools = [], False, 0
    for line in text.splitlines():
        if line.startswith(f"claude session started ({tag} plan"):
            cold = True
        elif line.startswith("tool "):
            tools += 1
        elif line.startswith(f"responder {tag}: plan job: "):     # not "plan job line ..."
            jobs.append((cold, tools))
            cold, tools = False, 0
    return jobs


def pair_jobs(rows: list[dict], jobs: list[tuple[bool, int]]) -> int | None:
    """Put ``cold`` and ``tools`` from ``jobs`` on ``rows``; the index of the job left out, or None."""
    left_out = None
    if len(jobs) == len(rows) + 1 and len(rows) > 2:
        best = None
        for k in range(len(jobs)):
            rest = jobs[:k] + jobs[k + 1:]
            try:
                r = statistics.correlation([t for _c, t in rest], [row["model"] for row in rows])
            except statistics.StatisticsError:
                continue
            if best is None or r > best[0]:
                best = (r, k)
        if best is not None:
            left_out = best[1]
            jobs = jobs[:left_out] + jobs[left_out + 1:]
    if len(jobs) != len(rows):
        return None
    for row, (cold, tools) in zip(rows, jobs, strict=True):
        row.setdefault("cold", cold)
        row.setdefault("tools", tools)
    return left_out


def _tool_count(value) -> int | None:
    if isinstance(value, dict):
        return sum(int(v) for v in value.values())
    if isinstance(value, int):
        return value
    return None


def _stats(values: list[float]) -> str:
    if not values:
        return "n=0"
    v = sorted(values)
    p90 = v[min(len(v) - 1, int(len(v) * 0.9))]
    return (f"n={len(v)} median={statistics.median(v):.1f} p90={p90:.1f} "
            f"mean={statistics.mean(v):.1f} sum={sum(v):.0f}")


def report(rows: list[dict]) -> str:
    if not rows:
        return "no plan cycles (plan_start .. decided .. applied) in this timeline"
    total = sum(r["total"] for r in rows) or 1.0
    lines = [f"plan cycles: {len(rows)}", ""]
    for key in ("build", "model", "apply", "total"):
        share = "" if key == "total" else f"  ({100 * sum(r[key] for r in rows) / total:.1f}% of cycle time)"
        lines.append(f"{key:6s} {_stats([r[key] for r in rows])}{share}")
    some = [r["apply"] for r in rows if r["changed"]]
    none = [r["apply"] for r in rows if not r["changed"]]
    lines += ["", f"apply, turns that changed the plan: {_stats(some)}",
              f"apply, turns that changed nothing: {_stats(none)}"]
    with_tools = [r for r in rows if _tool_count(r.get("tools")) is not None]
    if with_tools:
        by = defaultdict(list)
        for r in with_tools:
            by[min(_tool_count(r["tools"]), 8)].append(r["model"])
        lines += ["", "model seconds by tool calls in the turn (8 = 8 or more):"]
        lines += [f"  {k}: n={len(by[k])} median={statistics.median(by[k]):.1f}" for k in sorted(by)]
        try:
            r = statistics.correlation([float(_tool_count(x["tools"])) for x in with_tools],
                                       [x["model"] for x in with_tools])
            lines.append(f"  correlation tool calls / model seconds: {r:.2f}")
        except statistics.StatisticsError:
            pass
    turns = [r["turns"] for r in rows if isinstance(r.get("turns"), int)]
    if turns:
        lines.append(f"round trips per turn: median {statistics.median(turns):.0f}, mean "
                     f"{statistics.mean(turns):.1f}")
    flagged = [r for r in rows if "cold" in r]
    if flagged:
        cold = [r["model"] for r in flagged if r["cold"]]
        warm = [r["model"] for r in flagged if not r["cold"]]
        lines += ["", f"model, new process: {_stats(cold)}", f"model, warm process: {_stats(warm)}",
                  f"new processes per 100 cycles: {100 * len(cold) / len(flagged):.1f}"]
    chars = [r["prompt_chars"] for r in rows if isinstance(r.get("prompt_chars"), int)]
    if chars:
        lines.append(f"prompt characters: {_stats([float(c) for c in chars])}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="python -m hoi4_harness.cycle_report",
                                description=__doc__.split("\n")[0])
    p.add_argument("timeline", type=Path)
    p.add_argument("--chat-out", type=Path, help="the responder's console log, for a timeline from "
                                                 "before #595 (tool calls and new processes)")
    p.add_argument("--tag", default=None, help="the country (default: the timeline's)")
    args = p.parse_args(argv)
    events = []
    for line in args.timeline.read_text(encoding="utf-8").splitlines():
        try:
            events.append(json.loads(line))
        except ValueError:
            continue
    rows = cycles(events)
    tag = args.tag or next((e.get("tag") for e in events if e.get("tag")), "")
    if args.chat_out is not None:
        jobs = chat_out_jobs(args.chat_out.read_text(encoding="utf-8", errors="replace"), tag)
        left = pair_jobs(rows, jobs)
        if left is not None:
            print(f"(chat.out has one plan job more than the timeline's cycles: job {left} left out)")
        elif len(jobs) != len(rows):
            print(f"(chat.out has {len(jobs)} plan jobs, the timeline {len(rows)} cycles: not paired)")
    print(report(rows))
    return 0


if __name__ == "__main__":
    sys.exit(main())
