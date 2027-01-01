"""Answer a request as the LLM's country, and send one as the seat's, in a rig game (#1028, #1042):
the rig check of docs/person-requests.md. ``answer`` goes through deskcmd.RequestRoute, as the LLM's
order does; ``send`` posts the request the seat's diplomacy screen would post (no click), so the
answer can be read back; ``likely`` posts nothing and prints what ``look view=likely_answers`` gives
the LLM's country about a request to the seat's (#1475); ``show`` prints both countries' waiting
requests, the access pairs between them and the LLM country's automatic responses, from a save
asked for now.

    python scripts/requestprobe.py --pid N --pids <pids.json> --dll <dir>/llmb_cmd.dll ^
        --user-dir C:/dev/hoi4-rehearse/user --tag SOV --seat GER show
    python scripts/requestprobe.py ... answer military_access refuse
    python scripts/requestprobe.py ... send military_access
    python scripts/requestprobe.py ... likely [docking_rights]

Everything posts layouts only read from the executable (``unproven``). Rig only: never the person's
game.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from hoi4_harness import cmdchannel  # noqa: E402

INSTALL = Path("C:/Program Files (x86)/Steam/steamapps/common/Hearts of Iron IV")


def show(text: str, tag: str, seat: str) -> dict:
    """What a save's ``text`` holds between ``tag`` and ``seat``, and ``tag``'s own setting."""
    from hoi4_harness import deskcmd, diplomacy_claims
    from hoi4_harness import industry_save as save

    d = diplomacy_claims.parse(text)
    pair = {tag, seat}
    own = deskcmd._country(text, tag)                         # noqa: SLF001 - a probe
    block = save.find(text, "diplomacy", 2, *own) if own else None
    kept = re.search(r"\n\t\t\tdiplo_action_acceptance=\{.*?\n\t\t\t\}", text[block[0]:block[1]],
                     re.S) if block else None
    return {"date": d.date,
            "waiting": [vars(r) for r in d.requests if {r.actor, r.recipient} == pair],
            "access": [vars(a) for a in d.access if {a.first, a.second} == pair],
            "automatic_responses": kept.group(0).split() if kept else None}


def gate_save(user_dir: Path, pids: Path, given: Path | None = None) -> Path:
    """The save the ironman gate reads (#1467): ``--gate-save`` when given, else the save the
    launch started the game on (``continue_save`` in session.json beside the pid file), else
    the autosave. Never the autosave first: after a late harness save it can be missing a
    while, and the gate then refused every probe although the game runs on a text save."""
    if given is not None:
        return Path(given)
    folder = Path(user_dir) / "save games"
    try:
        name = json.loads((Path(pids).parent / "session.json").read_text(encoding="utf-8")).get(
            "continue_save")
    except (OSError, ValueError, AttributeError):
        name = None
    if isinstance(name, str) and name.strip():
        start = folder / (name if name.lower().endswith(".hoi4") else name + ".hoi4")
        if start.is_file():
            return start
    return folder / "autosave.hoi4"


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--pid", type=int, required=True)
    ap.add_argument("--pids", type=Path, required=True)
    ap.add_argument("--dll", type=Path, required=True)
    ap.add_argument("--user-dir", type=Path, required=True)
    ap.add_argument("--state-dir", type=Path, help="where request_answers.json is kept (default: "
                                                   "beside --pids)")
    ap.add_argument("--tag", required=True, help="the LLM's country")
    ap.add_argument("--seat", required=True, help="the person's country")
    ap.add_argument("--game-dir", type=Path, default=INSTALL)
    ap.add_argument("--gate-save", type=Path, help="the save the game was started on (default: "
                                                   "the launch's, from session.json)")
    ap.add_argument("what", choices=("show", "answer", "send", "likely"))
    ap.add_argument("rest", nargs="*")
    a = ap.parse_args(argv)

    from hoi4_harness import deskcmd, prodcmd

    autosave = a.user_dir / "save games" / "autosave.hoi4"
    channel = cmdchannel.connect(a.pid, pid_files=[a.pids], save=gate_save(a.user_dir, a.pids, a.gate_save),
                                 dll=a.dll.resolve())
    tags = prodcmd.tag_indexes(a.game_dir, [])
    if a.what == "show":
        reader = deskcmd.EventRoute(a.tag, None, lambda: channel, autosave, lambda: tags)
        print(json.dumps(show(reader._save(channel), a.tag, a.seat), indent=1))   # noqa: SLF001
        return 0
    if a.what == "likely":
        from hoi4_harness import likely_answer

        route = likely_answer.AnswerRoute(a.tag, None, lambda: channel, lambda: tags, unproven=True)
        got = {k: likely_answer.text(route.ask(a.seat, k)) for k in a.rest or likely_answer.KINDS}
        print(json.dumps({"from": a.tag, "to": a.seat, "likely": got}, indent=1))
        return 0 if all(not str(v).startswith("not available") for v in got.values()) else 1
    if a.what == "send":
        recipe = cmdchannel.recipe_for(deskcmd.ACTION, allow_static=True, action=a.rest[0],
                                       actor=tags[a.seat], target=tags[a.tag])
        ack = channel.post_wait(recipe, 10.0)
        print(ack)
        return 0 if ack and ack.posted else 1
    route = deskcmd.RequestRoute(a.tag, lambda: channel, lambda: tags, a.state_dir or a.pids.parent,
                                 unproven=True, log=lambda line: print("log:", line))
    got = route({"name": "answer_request", "arguments": {
        "country": a.seat, "request": a.rest[0], "answer": a.rest[1]}})
    print(json.dumps({"ok": got.ok, "guard": got.guard, "text": got.text}))
    return 0 if got.ok else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
