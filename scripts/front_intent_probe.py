"""Drive the front intent controller against a rig game, for the #530 live clauses.

    python scripts/front_intent_probe.py --pid N --pids <pids.json> --save <text save> \\
        --dll <dir>/llmb_cmd.dll --game-dir <install> --tag GER --run-dir <dir> \\
        --allow-static move state=64 to_state=65 divisions=3

    python scripts/front_intent_probe.py --save <later save> --game-dir <install> --tag GER \\
        --run-dir <dir> outcomes

The first form reads the divisions of ``--tag`` from ``--save`` (the newest save of the running
game), states the intent, and gives the controller one pass per in-game hour for ``--hours``
hours, reading the hour from ``--game-log``; without a log it gives one pass. It prints every row
the controller logged (they are in <run-dir>/micro_decisions.jsonl too). The mod-route orders are
printed, not delivered: this probe posts unit commands only, through a DLL that is already
injected (scripts/cmdpost.py inject). It is therefore the unpaired arm by construction
(``FrontDesk(pair=False)``): a session posts the steering first and gives no unit order without
it (#540). To state a move in a running play-ai session, with its steering, use
``scripts/front_move_eval.py state``.

The second form reads a later save and prints what became of the divisions each intent ordered:
arrived, on the way, back at the source.

Rig only: never the person's game. ``--allow-static`` posts a layout the rig has not confirmed.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from hoi4_harness import cmdchannel, front_intent, watch, world  # noqa: E402
from hoi4_harness.identifiers import Playset  # noqa: E402
from hoi4_harness.mapdata import MapLayer  # noqa: E402
from hoi4_harness.micro import tactical  # noqa: E402


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--pid", type=int)
    ap.add_argument("--pids", type=Path)
    ap.add_argument("--save", type=Path, required=True)
    ap.add_argument("--dll", type=Path)
    ap.add_argument("--game-dir", type=Path, required=True)
    ap.add_argument("--game-log", type=Path)
    ap.add_argument("--tag", required=True)
    ap.add_argument("--run-dir", type=Path, required=True)
    ap.add_argument("--hours", type=int, default=1)
    ap.add_argument("--per-hour", type=int, default=tactical.PER_HOUR)
    ap.add_argument("--allow-static", action="store_true")
    ap.add_argument("action")
    ap.add_argument("rest", nargs="*")
    a = ap.parse_args(argv)
    tag = a.tag.upper()
    layer = MapLayer.load(Playset(a.game_dir))
    divisions = world.read_world(a.save, tag, layer=layer).countries[tag].divisions
    print(f"{len(divisions)} divisions of {tag} in {a.save.name}")
    if a.action == "outcomes":
        desk = front_intent.FrontDesk(tag, a.run_dir, deliver=lambda order: None)
        for intent in desk.book.intents:
            print(intent.id, intent.words(), json.dumps(tactical.outcomes(intent, divisions, layer)))
        return 0
    if a.pid is None or a.pids is None or a.dll is None:
        ap.error("--pid, --pids and --dll are needed to post")
    dll = a.dll.resolve()
    transport = cmdchannel.WindowsTransport(a.pid, pid_files=[a.pids], save=a.save, log_dir=dll.parent)
    transport.attach()                     # injected once already (cmdpost.py inject)
    if transport.signatures_matched() is not True:
        print("the DLL is not ready in this game (scripts/cmdpost.py inject first)")
        return 1
    channel = cmdchannel.CommandChannel(transport, dll, _injected=True)

    def now():
        # with a log and no stamp in its tail the hour is unknown, and the controller waits
        return None, watch.log_hour(a.game_log) if a.game_log else 0

    def deliver(order):
        print("mod route (not delivered by this probe):", json.dumps(order))

    desk = front_intent.FrontDesk(
        tag, a.run_dir, deliver=deliver,
        command=tactical.command_route(channel, allow_static=a.allow_static),
        divisions=lambda: divisions, layer=layer, per_hour=a.per_hour, now=now, log=print,
        pair=False)
    args = {"action": a.action, **{k: int(v) if v.lstrip("-").isdigit() else v
                                   for k, v in (kv.split("=", 1) for kv in a.rest)}}
    ok, text = desk.call(args)
    print(text)
    if not ok:
        return 1
    seen: set[int] = set()
    deadline = time.monotonic() + 600
    while len(seen) < a.hours and time.monotonic() < deadline:
        hour = now()[1]
        if hour is not None and hour not in seen:
            seen.add(hour)
            for row in desk.tick(hour):
                print(json.dumps(row, sort_keys=True))
        if not a.game_log or not any(i.status == "standing" for i in desk.book.intents):
            break
        time.sleep(0.2)
    print(desk.listing())
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
