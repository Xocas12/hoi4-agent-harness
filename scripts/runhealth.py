"""How healthy a play-ai session is, or was, per LLM country (#1105). Only reads.

``python scripts/runhealth.py FOLDER``, where FOLDER is a session folder (``play-...-vs-...``) or a
soak run folder (the one with ``session/``). Safe to run while the game is running: files are read
whole and closed at once, and a half-written last line is left out.

Per country: model calls, errors and timeouts (usage.jsonl, the turns that reached the model; the
turns the responder marked failed in timeline.jsonl and chat.out are counted beside them), the
longest stretch without a successful call, the last chat reply, the live channel, orders posted
through it against orders acknowledged ok=1, restarts, and failures that keep repeating (#1199: the
responder's failures.json, else the same error line many times in chat.out).
"""

from __future__ import annotations

import argparse
import bisect
import json
import sys
import time
from collections import Counter
from datetime import date
from pathlib import Path


def text_of(path: Path) -> str:
    try:
        return path.read_bytes().decode("utf-8", "replace")
    except OSError:
        return ""


def rows(path: Path) -> list[dict]:
    """A JSON lines file's rows; a line that does not parse (being written) is left out."""
    out = []
    for line in text_of(path).split("\n"):
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict):
            out.append(row)
    return out


def one(path: Path) -> dict:
    try:
        value = json.loads(text_of(path))
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


def sessions_in(folder: Path) -> list[Path]:
    if (folder / "session.json").is_file():
        return [folder]
    found = [p.parent for pattern in ("session/*/session.json", "*/session.json")
             for p in folder.glob(pattern)]
    return sorted(set(found))


def countries(session: Path) -> list[str]:
    named = [str(t).upper() for t in one(session / "session.json").get("ais") or []]
    if named:
        return named
    return sorted(p.name.upper() for p in session.iterdir()
                  if p.is_dir() and ((p / "usage.jsonl").is_file() or (p / "chat.out").is_file()))


class Dates:
    """The game date at a wall time: the last dated row written at or before it."""

    def __init__(self, stamped: list[tuple[float, str]]):
        self.ts, self.dates = [], []
        for ts, when in sorted(stamped):
            self.ts.append(ts)
            self.dates.append(when)

    def at(self, ts: float) -> str | None:
        i = bisect.bisect_right(self.ts, ts)
        return self.dates[i - 1] if i else (self.dates[0] if self.dates else None)


def game_days(a: str | None, b: str | None) -> int | None:
    try:
        return (date.fromisoformat(b) - date.fromisoformat(a)).days
    except (TypeError, ValueError):
        return None


def stamped(found: list[dict]) -> list[tuple[float, str]]:
    return [(r["ts"], r["date"]) for r in found
            if isinstance(r.get("ts"), (int, float)) and isinstance(r.get("date"), str) and r["date"]]


def clock_time(ts: float) -> str:
    return time.strftime("%H:%M:%S", time.localtime(ts))


def longest_gap(successes: list[float], start: float, end: float) -> tuple[float, float]:
    """``(from, to)`` of the longest stretch with no successful call, the start and the stretch
    since the last one included."""
    marks = [start, *sorted(successes), end]
    return max(zip(marks, marks[1:], strict=False), key=lambda pair: pair[1] - pair[0])


def restart_lines(session: Path, tag: str) -> list[str]:
    """play-ai's lines about this country's responder ending (its output is beside or above the
    session folder)."""
    found = []
    for folder in list(session.parents)[:2]:
        for path in sorted([*folder.glob("*play*.log"), *folder.glob("*play*.out")]):
            found += [line.strip() for line in text_of(path).splitlines()
                      if f"{tag}'s chat responder" in line]
    return found


def channel_lines(found: list[dict], chat_out: str, tag: str) -> list[str]:
    states = [r for r in found if r.get("kind") == "state"]
    attached = sum(r.get("kind") == "attached" for r in found)
    ready = sum(r.get("kind") == "ready" for r in found)
    drops = [r for r in states if r.get("was") == "ready" and r.get("state") != "ready"]
    exits = chat_out.count(f"live channel {tag}: detaching:")
    acked = any(r.get("kind") == "ack" and r.get("ok") == 1 for r in found)
    now = (f"last state {states[-1].get('state')} ({states[-1].get('reason')})" if states
           else "no state recorded")
    if not ready and not acked:
        return [f"live channel: NEVER CONNECTED; {now}"]
    out = [f"live channel: attached {attached} time(s), ready {ready} time(s), dropped from ready "
           f"{len(drops)} time(s), detach lines in chat.out {exits}; {now}"]
    out += [f"  dropped to {r.get('state')}: {r.get('reason')}" for r in drops[-3:]]
    return out


#: The condition question (mb_ops.OP_COND, live_rules): its ok=2 is the answer "no", not a refusal.
COND_OP = 25


def order_lines(folder: Path, found: list[dict]) -> list[str]:
    posted = [r for r in found if r.get("kind") == "post" and not r.get("echo")]
    acks = [r for r in found if r.get("kind") == "ack" and not r.get("echo")]
    asked = [r for r in acks if r.get("op") == COND_OP]
    asked_posts = [r for r in posted if r.get("op") == COND_OP]
    posted = [r for r in posted if r.get("op") != COND_OP]
    acks = [r for r in acks if r.get("op") != COND_OP]
    by_ok = Counter(r.get("ok") for r in acks)
    answers = Counter(r.get("ok") for r in asked)
    delivered = Counter(str(r.get("channel")) for r in rows(folder / "deliver.jsonl"))
    waiting = one(folder / "live_queue_stats.json").get("waiting")
    names = {2: "refused by the game (ok=2)", 0: "unknown op or argument (ok=0)"}
    other = ", ".join(f"{names.get(k, f'ok={k}')} {v}" for k, v in sorted(by_ok.items(), key=str)
                      if k != 1)
    cond = []
    if asked_posts or asked:
        # #1171: a rule's condition asked of the game: ok=1 is "yes", ok=2 "no"; neither is an order
        cond = [f"conditions asked: {len(asked_posts)}, answered yes {answers[1]}, no {answers[2]}"
                + (f", other {sum(v for k, v in answers.items() if k not in (1, 2))}"
                   if any(k not in (1, 2) for k in answers) else "")]
    return [f"orders: posted {len(posted)}, acknowledged ok=1 {by_ok[1]}"
            + (f", {other}" if other else "")
            + f", no ack {max(0, len(posted) - len(acks))}; still queued "
            f"{'unknown' if waiting is None else waiting}",
            "  deliver.jsonl rows by channel: "
            + (", ".join(f"{k} {v}" for k, v in sorted(delivered.items())) or "none")] + cond


#: The same error line this many times in chat.out is reported as a repeating failure (#1199), for
#: runs from before failures.json.
REPEAT_LINES = 20


def failure_lines(folder: Path, chat_out: str) -> list[str]:
    """Failures a responder swallowed again and again: its failures.json (#1199), and for an older
    run the error lines chat.out repeats at least REPEAT_LINES times. [] when there are none."""
    found: dict[str, int] = {}
    try:
        recorded = json.loads(text_of(folder / "failures.json") or "[]")
    except ValueError:
        recorded = []
    for row in recorded if isinstance(recorded, list) else []:
        if isinstance(row, dict) and int(row.get("count") or 0) >= 2:
            found[f"{row.get('where')}: {row.get('error')}"] = int(row["count"])
    said = Counter(line.strip() for line in chat_out.splitlines() if "Error" in line)
    for line, n in said.items():
        text = line.split(": ", 1)[1] if line.startswith("responder ") and ": " in line else line
        if n >= REPEAT_LINES and not any(text.startswith(k) or k in text for k in found):
            found[text] = n
    if not found:
        return []
    out = [f"REPEATED FAILURES: {len(found)} kind(s), {sum(found.values())} time(s) in all"]
    out += [f"  {n}x {text[:200]}" for text, n in sorted(found.items(), key=lambda kv: -kv[1])[:5]]
    return out


def country_report(session: Path, tag: str, dates: Dates, start: float, end: float) -> list[str]:
    folder = session / tag.lower()
    usage = [r for r in rows(folder / "usage.jsonl") if isinstance(r.get("ts"), (int, float))]
    timeline = rows(folder / "timeline.jsonl")
    chat_out = text_of(folder / "chat.out")
    errors = sum(bool(r.get("error")) and not r.get("timed_out") for r in usage)
    timeouts = sum(bool(r.get("timed_out")) for r in usage)
    failed_turns = sum(bool(r.get("error") or r.get("timed_out")) for r in timeline)
    said_timed_out = sum("timed out" in line.lower() for line in chat_out.splitlines())
    out = [f"== {tag}",
           f"model calls: {len(usage)}, errors {errors}, timeouts {timeouts} (also: timeline rows "
           f"marked failed {failed_turns}, chat.out lines saying 'timed out' {said_timed_out})"]
    good = [r["ts"] for r in usage if not (r.get("error") or r.get("timed_out"))]
    if not good:
        out.append("longest gap: NO successful model call")
    else:
        a, b = longest_gap(good, start, end)
        days = game_days(dates.at(a), dates.at(b))
        out.append(f"longest gap between successful calls: {(b - a) / 60:.1f} real min, "
                   f"{'?' if days is None else days} game days ({clock_time(a)} to {clock_time(b)}); "
                   f"last success {(end - max(good)) / 60:.1f} min before the newest record")
    replies = [r for r in timeline if r.get("kind") == "chat_reply" and r.get("ts")]
    lines = [r for r in rows(session / "chat.jsonl")
             if str(r.get("from", "")).upper() == tag and r.get("ts")]
    reply = f"{clock_time(replies[-1]['ts'])}, game {replies[-1].get('date')}" if replies else "none"
    sent = (f"{clock_time(lines[-1]['ts'])}, game {lines[-1].get('date')}, to {lines[-1].get('to')}"
            if lines else "none")
    out.append(f"last chat reply: {reply}; last chat line sent: {sent}")
    channel = rows(folder / "memchannel.jsonl")
    out += channel_lines(channel, chat_out, tag)
    out += order_lines(folder, channel)
    starts = len(one(folder / "startup.json").get("starts") or [])
    said = restart_lines(session, tag)
    out.append(f"restarts: responder starts recorded {starts or 'none'} (restarts "
               f"{max(0, starts - 1)}; the file keeps the last 20), play-ai lines about its "
               f"responder ending {len(said)}")
    out += [f"  {line}" for line in said[-3:]]
    out += failure_lines(folder, chat_out)
    return out


def report(session: Path) -> str:
    tags = countries(session)
    meta = one(session / "session.json")
    every = rows(session / "chat.jsonl")
    for tag in tags:
        every += rows(session / tag.lower() / "timeline.jsonl")
    times = [r["ts"] for r in every if isinstance(r.get("ts"), (int, float))]
    for tag in tags:
        for name in ("usage.jsonl", "deliver.jsonl"):
            times += [r["ts"] for r in rows(session / tag.lower() / name)
                      if isinstance(r.get("ts"), (int, float))]
    start = meta.get("started") or min(times, default=0.0)
    end = max(times, default=start)
    dates = Dates(stamped(every) + stamped([one(session / "game_date.json")]))
    games = [r for r in _list(session / "pids.json") if r.get("role") == "game"]
    head = [f"# {session}",
            f"from {clock_time(start)} to {clock_time(end)} ({(end - start) / 60:.1f} min), game date "
            f"{one(session / 'game_date.json').get('date', 'unknown')}; games in pids.json {len(games)}"]
    for folder in list(session.parents)[:2]:
        legs = one(folder / "soak.json").get("legs")
        if legs is not None:
            head.append(f"soak: {len(legs)} leg(s) ended"
                        + "".join(f"; leg {leg.get('n')}: {leg.get('why')}" for leg in legs))
            break
    for tag in tags:
        head += ["", *country_report(session, tag, dates, start, end)]
    return "\n".join(head)


def _list(path: Path) -> list[dict]:
    try:
        value = json.loads(text_of(path))
    except ValueError:
        return []
    return [r for r in value if isinstance(r, dict)] if isinstance(value, list) else []


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("folder", type=Path, help="a session folder, or a soak run folder")
    args = ap.parse_args(argv)
    found = sessions_in(args.folder) if args.folder.is_dir() else []
    if not found:
        print(f"no session.json in or under {args.folder}", file=sys.stderr)
        return 2
    print("\n\n".join(report(s) for s in found))
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.exit(main())
