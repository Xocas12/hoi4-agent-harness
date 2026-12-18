"""Real-model smoke check of the chat with the person, no game (#338, #333).

Pushes the person's lines of a recorded chat (by default the 12-18 test,
tests/fixtures/chat_1218/chat.jsonl) through one real ``Responder``: the chat, quick and speak
sessions are the real ``claude`` CLI on the subscription (ANTHROPIC_API_KEY removed, as the
harness always does), with the chat tools over MCP, ``cwd`` a COPY of a country's world tree.
The plan session is a stand-in that stays busy for ``--plan-busy`` seconds per job, so a plan
job runs beside every chat turn as in the game, without spending sonnet turns.

For each line it measures the wall-clock seconds from the person's line to GER's first line
back, and prints them with the replies, and the unprompted lines. Everything it writes (the chat
file, the harness home, the run dir) goes under ``--out``; nothing touches the game or its
Documents folder.

    PYTHONPATH=src python scripts/chat_smoke.py --tree <copy of world/GER_vs_POL> --out <dir>
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import statistics
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "tests" / "fixtures" / "chat_1218" / "chat.jsonl"


class News:
    """The game's date, moved one step per line (a month change every few lines)."""

    def __init__(self, dates):
        self.dates, self.lines = list(dates), []
        self.set(self.dates[0])

    def set(self, date):
        self.date = date
        year, month, _ = (int(x) for x in date.split("-"))
        self.month = (year, month)

    def read(self):
        return []


class BusyPlan:
    """A plan session that takes ``seconds`` and stages nothing: a plan job beside the chat."""

    def __init__(self, seconds):
        self.seconds, self.jobs = seconds, 0

    def ask(self, text, images=(), deadline_s=600.0, **_):
        from hoi4_harness.agent.llm.claude_session import Reply

        self.jobs += 1
        time.sleep(self.seconds)
        return Reply(structured={"rules": [], "summary": "Take Danzig.", "messages": []}, text="")

    def new_month(self, month):
        return False

    def close(self):
        pass


def person_lines(path: Path) -> list[str]:
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    return [r["text"] for r in rows if r.get("from") == "person"]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--tree", required=True, help="a country's world tree (copied, never written)")
    ap.add_argument("--out", required=True, help="where the chat, home and run dir go")
    ap.add_argument("--chat", default=str(FIXTURE), help="the recorded chat whose person lines to send")
    ap.add_argument("--tag", default="GER")
    ap.add_argument("--person", default="POL")
    ap.add_argument("--chat-model", default="haiku")
    ap.add_argument("--plan-busy", type=float, default=45.0)
    ap.add_argument("--gap", type=float, default=8.0, help="seconds the person waits after a reply")
    ap.add_argument("--limit", type=int, default=0, help="send only the first N lines")
    ap.add_argument("--speak", type=int, default=0,
                    help="then this many turns to speak first (#323), on key events of the 1939 war")
    ap.add_argument("--chat-deadline", type=float, default=None,
                    help="the chat turn's deadline (a small one makes the quick session answer)")
    args = ap.parse_args(argv)

    out = Path(args.out).resolve()
    if out.exists():
        shutil.rmtree(out)
    tree = out / "tree"
    shutil.copytree(args.tree, tree)
    os.environ["HOI4_HARNESS_HOME"] = str(out / "home")
    os.environ.pop("ANTHROPIC_API_KEY", None)

    from hoi4_harness import responder as R
    from hoi4_harness.chat import ChatChannel, ChatLog
    from hoi4_harness.chat_policy import Policy

    lines = person_lines(Path(args.chat))
    if args.limit:
        lines = lines[:args.limit]
    dates = ["1939-08-15", "1939-08-22", "1939-08-29", "1939-09-05", "1939-09-19", "1939-09-26",
             "1939-10-03", "1939-10-17", "1939-11-08", "1939-11-14", "1939-12-06", "1939-12-20"]
    news = News(dates)
    log = ChatLog(out / "home" / "chat.jsonl")
    run_dir = out / "run"
    plan = BusyPlan(args.plan_busy)
    real = R.default_session_factory(args.chat_model, "sonnet", log=print, tag=args.tag)

    def factory(role, system_file, cwd, schema, mcp_config):
        return plan if role == "plan" else real(role, system_file, cwd, schema, mcp_config)

    channel = SimpleNamespace(index=SimpleNamespace(tags=None),
                              config=SimpleNamespace(effect_command="eval_effect"))
    r = R.Responder(args.tag, chat=ChatChannel(log, args.tag, seen_path=run_dir / "seen.json"),
                    policy=Policy(run_dir, log), run_dir=run_dir, tree_dir=tree,
                    plan={"rules": [], "summary": "Take Danzig and the Corridor in September."},
                    channel=channel, person=args.person, news=news, session_factory=factory,
                    threaded=True, log=print,
                    chat_deadline_s=args.chat_deadline or R.CHAT_DEADLINE_S)
    stop = threading.Event()

    def ticker():
        while not stop.is_set():
            try:
                r.tick()
            except Exception as exc:  # noqa: BLE001 - report and go on
                print(f"tick failed: {type(exc).__name__}: {exc}")
            stop.wait(R.TICK_S)

    started = time.monotonic()
    r.warm()
    thread = threading.Thread(target=ticker, daemon=True)
    thread.start()
    time.sleep(20)                     # the person opens the chat a little after the game starts
    rows = []
    for i, text in enumerate(lines):
        news.set(dates[min(i, len(dates) - 1)])
        sent = log.post("person", args.tag, text)
        reply = None
        while time.time() - sent.ts < R.REPLY_BOUND_S + 30:
            got = [m for m in log.messages() if m.id > sent.id and m.frm == args.tag and m.to == "person"]
            if got:
                reply = got[0]
                break
            time.sleep(0.25)
        waited = round(reply.ts - sent.ts, 1) if reply else None
        rows.append({"line": text, "waited_s": waited, "reply": reply.text if reply else None,
                     "date": reply.date if reply else None})
        print(json.dumps(rows[-1], ensure_ascii=False), flush=True)
        time.sleep(args.gap)
    time.sleep(5)
    stop.set()
    thread.join(10)
    events = [["war: GER declared war on POL", "regular check of your neighbours and rivals"],
              ["state 85 (Danzig) went from POL to GER"],
              ["ENG declared war on GER", "FRA declared war on GER"],
              ["regular check of your neighbours and rivals"]]
    spoken = []
    for i in range(args.speak):
        news.set(dates[min(len(lines) + i, len(dates) - 1)])
        time.sleep(r.initiative.gap_s + 1)        # the initiative spaces a country's own lines
        begun = time.monotonic()
        result = r.speak_turn(events[i % len(events)])
        said = [(s.message.to, s.message.text) for s in (result.sent if result else [])]
        refused = [(x.text, x.reason) for x in (result.refused if result else [])]
        spoken.append({"reasons": events[i % len(events)], "seconds": round(time.monotonic() - begun, 1),
                       "said": said, "refused": refused,
                       "error": result.error if result else "budget"})
        print(json.dumps(spoken[-1], ensure_ascii=False), flush=True)
    r.close()
    waits = [row["waited_s"] for row in rows if row["waited_s"] is not None]
    timeline = (run_dir / R.TIMELINE_FILE).read_text(encoding="utf-8")
    marks = [json.loads(line) for line in timeline.splitlines()]
    summary = {
        "lines": len(rows), "answered": len(waits), "bound_s": R.REPLY_BOUND_S,
        "within_bound": sum(1 for w in waits if w <= R.REPLY_BOUND_S),
        "median_s": statistics.median(waits) if waits else None, "max_s": max(waits) if waits else None,
        "paths": [m.get("path") for m in marks if m.get("kind") == "chat_reply"],
        "plan_jobs": plan.jobs, "spoken": spoken, "minutes": round((time.monotonic() - started) / 60, 1),
        "all_lines": [(m.id, m.date, m.frm, m.to, m.text) for m in log.messages()],
    }
    (out / "summary.json").write_text(json.dumps({"rows": rows, **summary}, ensure_ascii=False, indent=1),
                                      encoding="utf-8")
    print(json.dumps({k: v for k, v in summary.items() if k != "all_lines"}))
    return 0 if len(waits) == len(rows) and summary["within_bound"] == len(rows) else 1


if __name__ == "__main__":
    sys.exit(main())
