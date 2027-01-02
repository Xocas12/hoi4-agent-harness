"""#1564: an early check of a running or finished session, seat by seat, for the run scripts.

In the war run U1459S every seat's deliveries raised a harness bug from the first minute and no
order of an LLM reached the game for 284 game days; nothing said so until the run was read after.
This reads a session folder and nothing else (read only) and says, per seat:

* orders acked: through the live channel (``deliver.jsonl``, channel ``live`` and ok) and through
  the command DLL (``cmd-posts.jsonl`` orders, not upkeep, whose sequence the DLL's
  ``llmb_cmd.log`` acked as posted);
* the watch: live when an entry was last read from the game;
* harness exceptions: chat.out lines with an AttributeError or TypeError (a delivery, a watch, a
  tool, a launch request: in U1459S they were all one rebound name), or where the harness said
  HARNESS BUG. U1459R has none.

It exits 1 when a seat has a harness exception, or has no acked order within ``--minutes`` of
its start (once that long has gone by), else 0.

    python -m hoi4_harness.seat_check <session folder> [--minutes 10] [--dll-log PATH]
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
from pathlib import Path

#: command DLL posts that keep the harness going, not an LLM's order
UPKEEP = re.compile(r"^(ai filter|hold |raid sweep|likely answer|raid odds|raid reach|CAutosave)")
#: a programming error the harness logged (#1564), or its own word for one
BUG_LINE = re.compile(r"HARNESS BUG|\b(AttributeError|TypeError)\b")
_ACK = re.compile(r"\|ack\|seq=(\d+)\|.*?\|posted=1\|")


def _rows(path: Path):
    try:
        with path.open(encoding="utf-8", errors="replace") as handle:
            for line in handle:
                try:
                    yield json.loads(line)
                except ValueError:
                    continue
    except OSError:
        return


def _acked_seqs(dll_log: Path | None) -> set[int]:
    if dll_log is None or not dll_log.is_file():
        return set()
    seqs = set()
    with dll_log.open(encoding="utf-8", errors="replace") as handle:
        for line in handle:
            match = _ACK.search(line)
            if match:
                seqs.add(int(match.group(1)))
    return seqs


def _start(seat: Path) -> float | None:
    for row in _rows(seat / "timeline.jsonl"):
        if isinstance(row.get("ts"), (int, float)):
            return float(row["ts"])
    try:
        return (seat / "chat.out").stat().st_ctime
    except OSError:
        return None


def seat_report(seat: Path, posts: list[dict], acked: set[int], minutes: float,
                now: float) -> dict:
    tag = seat.name.upper()
    start = _start(seat)
    live = [r for r in _rows(seat / "deliver.jsonl") if r.get("channel") == "live"]
    live_ok = [r for r in live if r.get("ok")]
    orders = [p for p in posts if str(p.get("tag", "")).upper() == tag
              and not UPKEEP.match(str(p.get("cmd", "")))]
    orders_ok = [p for p in orders if p.get("seq") in acked]
    times = [r["ts"] for r in (*live_ok, *orders_ok) if isinstance(r.get("ts"), (int, float))]
    first = min(times) if times else None
    bugs, example = 0, ""
    try:
        with (seat / "chat.out").open(encoding="utf-8", errors="replace") as handle:
            for line in handle:
                if BUG_LINE.search(line):
                    bugs += 1
                    example = example or line.strip()[:200]
    except OSError:
        pass
    try:
        entries = json.loads((seat / "watch.json").read_text(encoding="utf-8")).get("entries", [])
    except (OSError, ValueError):
        entries = []
    watch = ("live" if any("live:" in str(e.get("last_as_of") or "") for e in entries)
             else "not live" if entries else "none")
    problems = []
    if bugs:
        problems.append(f"{bugs} harness exceptions (first: {example})")
    if start is not None and now - start >= minutes * 60 and (
            first is None or first - start > minutes * 60):
        problems.append(f"no acked order within {minutes:g} minutes of its start")
    return {"seat": tag, "live_posted": len(live), "live_acked": len(live_ok),
            "cmd_orders": len(orders), "cmd_acked": len(orders_ok), "watch": watch,
            "harness_exceptions": bugs,
            "first_ack_s": None if first is None or start is None else round(first - start, 1),
            "problems": problems}


def check(session: Path, minutes: float = 10.0, dll_log: Path | None = None,
          now: float | None = None) -> list[dict]:
    session = Path(session)
    if dll_log is None:
        for near in (session.parent / "llmb_cmd.log", session.parent.parent / "llmb_cmd.log"):
            if near.is_file():
                dll_log = near
                break
    posts = list(_rows(session / "cmd-posts.jsonl"))
    acked = _acked_seqs(dll_log)
    seats = sorted(p for p in session.iterdir() if p.is_dir() and (p / "chat.out").is_file())
    return [seat_report(s, posts, acked, minutes, time.time() if now is None else now)
            for s in seats]


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="python -m hoi4_harness.seat_check",
                                     description=__doc__.split("\n\n")[0])
    parser.add_argument("session", type=Path, help="the play-ai session folder (seats inside)")
    parser.add_argument("--minutes", type=float, default=10.0)
    parser.add_argument("--dll-log", type=Path, default=None)
    args = parser.parse_args(argv)
    if not args.session.is_dir():
        print(f"not a folder: {args.session}")
        return 2
    rows = check(args.session, args.minutes, args.dll_log)
    if not rows:
        print(f"no seats in {args.session}")
        return 1
    bad = 0
    for r in rows:
        print(f"{r['seat']}: live orders {r['live_acked']}/{r['live_posted']} acked, command orders "
              f"{r['cmd_acked']}/{r['cmd_orders']} acked, first ack "
              f"{'-' if r['first_ack_s'] is None else str(r['first_ack_s']) + ' s'}, watch "
              f"{r['watch']}, harness exceptions {r['harness_exceptions']}"
              + ("" if not r["problems"] else "  FAIL: " + "; ".join(r["problems"])))
        bad += bool(r["problems"])
    print("FAIL" if bad else "OK")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
