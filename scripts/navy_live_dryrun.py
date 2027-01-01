"""Dry run of navy_live_check.py's retest plan on a real save, with a stand-in for the command DLL
(#1235). Every order goes through the real deskcmd.AirNavyRoute, planner and recipe builder; the
stand-in acks every post as taken and the save never changes, so each graded step comes out
"THE SAVE DOES NOT SHOW IT" or SETUP: what this run proves is that nothing in the plan crashes
and what each order builds, not that the game takes it.

    python scripts/navy_live_dryrun.py <save.hoi4> [--takes] [--game-dir <install>] [--out <dir>]

Prints the choices, every order with the command and values it built, each step's result, and
the filter's install/list/release posts. Exit 0 when the plan ran to its end and no step or
note ended in an exception (Session.step catches them, so the run alone would not stop).
No game, no DLL, nothing sent anywhere.
"""

from __future__ import annotations

import argparse
import re
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import navy_live_check as nlc  # noqa: E402

from hoi4_harness import cmdchannel, deskcmd  # noqa: E402

#: a step or note that ends in an exception (Session.step and trial catch them and go on)
CRASH = re.compile(r"\b[A-Z]\w*(Error|Exception)\b")


class StandIn:
    """The command DLL as the route sees it: class tests on, every post acked as taken."""

    def __init__(self):
        self.posts: list[tuple[int, dict]] = []
        self.seq = 0

    def class_tests_on(self, *a, **kw) -> bool:
        return True

    def post_wait(self, recipe, timeout: float = 5.0, **kw):
        self.seq += 1
        self.posts.append((self.seq, recipe))
        line = f"LLMB|v5|dll|ack|seq={self.seq}|ctor=0x0|posted=1|guard=0|check=wrapper"
        if getattr(recipe, "flags", 0) & getattr(cmdchannel, "FLAG_AI_FILTER", 0):
            line += "|filter=2|staged=0|classes=19|armed=1|held=0|blocked=0"
        return cmdchannel.parse_ack(line)


def route_for(text: str, index, indexes, standin: StandIn, log) -> deskcmd.AirNavyRoute:
    route = deskcmd.AirNavyRoute(nlc.TAG, lambda order, rule=None: None, lambda: standin,
                                 Path(tempfile.gettempdir()) / "autosave.hoi4", lambda: indexes,
                                 index, domains=("air", "navy"), unproven=("air", "navy"),
                                 log=log, filtered=())
    route._save = lambda channel: text                     # noqa: SLF001 - no game to ask
    return route


def run(save: Path, game_dir: Path, out: Path, say=print, takes: bool = False,
        plan: str = "retest") -> int:
    from hoi4_harness import baked, prodcmd

    text = save.read_text(encoding="utf-8", errors="replace")
    index = baked.offline_channel(game_dir, nlc.TAG).index
    indexes = prodcmd.tag_indexes(game_dir, [])
    standin, notes = StandIn(), []
    route = route_for(text, index, indexes, standin, notes.append)

    def filt(on: bool) -> None:
        route.filtered = {"air", "navy"} if on else set()
        notes.append(f"ai filter {'ON' if on else 'OFF'}: "
                     + (route.keep_filter() if on else route.release_filter()))

    session = nlc.Session(route, lambda: text, out, sleep=lambda s: None, say=say,
                          tick=route.keep_filter, filt=filt)
    # The save never moves. "refuses": a wait is met only if the save already shows it, as
    # when the game refuses every order. "takes": every wait is met, as if the game took every
    # order, so the steps that follow an accepted sweep (set/add/remove, held_10_days on and
    # off) are built and posted too; their grading then reads the unchanged save.
    session.wait = ((lambda days, until=None: True) if takes
                    else (lambda days, until=None: bool(until and until())))
    nlc.run(session, lambda s: nlc.PLANS[plan](s, index, nlc.positions(game_dir)))
    for seq, recipe in standin.posts:
        say(f"post {seq}: {getattr(recipe, 'name', '') or type(recipe).__name__} "
            f"flags={getattr(recipe, 'flags', 0)}")
    for line in notes:
        say(f"route: {line}")
    said = [f"{k}: {v['says']}" for k, v in session.report["steps"].items()]
    said += [f"{k}: {v}" for n in session.report["notes"] for k, v in n.items() if k != "date"]
    broke = [x for x in said if CRASH.search(x)]
    for x in broke:
        say(f"BROKE {x}")
    return 1 if broke or session.report.get("stopped") else 0


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("save", type=Path)
    ap.add_argument("--game-dir", type=Path, default=nlc.INSTALL)
    ap.add_argument("--out", type=Path, default=None)
    ap.add_argument("--takes", action="store_true", help="every wait met: build the later steps")
    ap.add_argument("--plan", choices=("retest", "holds", "move"), default="retest")
    a = ap.parse_args(argv)
    out = a.out or Path(tempfile.mkdtemp(prefix="p10r-dry-"))
    return run(a.save, a.game_dir, out, takes=a.takes, plan=a.plan)


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
