"""The live check of #1198: do the command DLL's country numbers name the right countries in a mod
with its own country tags? Two orders, the less risky first, each judged from two saves of the
paused game; it stops at the first wrong country.

    python scripts/country_index_probe.py --pid N --pids <pids.json> --dll <dir>/llmb_cmd.dll ^
        --user-dir C:/dev/hoi4-rehearse/user --tag GER --target RUS

0. Reads the list from a save asked for now and compares it with the playset's files. Posts no
   country number.
1. Opens one production line for --tag, of a design it already builds. Pass: exactly one new line in
   the whole world, and it is --tag's. The line is removed again (by its own id, no country number).
2. Asks --target for docking rights (or military access) as --tag. Pass: exactly one new waiting
   request from --tag, addressed to --target. An answer that leaves nothing in the save while the
   game is paused is INCONCLUSIVE, not a pass.

A wrong number shows as: a line opened under another country (the report names it and how many
places off it is), a line that appears nowhere, a request to another country, or a refusal.

Needs a paused game with nothing else posting for --tag. Uses its own numbers, whatever the switch
says, and does not touch the switch. Exit 0 pass, 1 fail, 2 not run, 3 inconclusive.
Rig only: never the person's game.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from hoi4_harness import cmdchannel, country_index, deskcmd, diplomacy_claims, prodcmd  # noqa: E402

INSTALL = Path("C:/Program Files (x86)/Steam/steamapps/common/Hearts of Iron IV")
REQUESTS = ("docking_rights", "military_access")
_START = re.compile(r"\n\s*([A-Z][A-Z0-9]{2})=\{\s*instances_counter=")
_LINE = re.compile(r"military_lines=\{\s*id=\{\s*id=(\d+)\s+type=(\d+)\s*\}.*?"
                   r"equipment_variant_index=\{\s*id=(\d+)\s+type=(\d+)\s*\}", re.S)


class Stop(Exception):
    def __init__(self, code: int, why: str):
        super().__init__(why)
        self.code = code


def lines(text: str) -> dict[int, tuple[str, int]]:
    """Every military production line of a save: line id -> (country, design id)."""
    at = text.find("\ncountries={")
    starts = [(m.start(), m.group(1)) for m in _START.finditer(text, max(at, 0))]
    out = {}
    for (a, tag), (b, _next) in zip(starts, [*starts[1:], (len(text), "")], strict=True):
        for m in _LINE.finditer(text, a, b):
            out[int(m.group(1))] = (tag, int(m.group(3)))
    return out


def requests(text: str, tag: str) -> set[tuple[str, str, str]]:
    """(action, recipient, date) of the requests ``tag`` has waiting."""
    return {(r.action, r.recipient, r.date) for r in diplomacy_claims.parse(text).requests
            if r.actor == tag}


def probe(save, post, paused, files: list[str], tag: str, target: str, say=print) -> int:
    """``save()`` is the text of a save written now, ``post(name, **values)`` an Ack, ``paused()``
    the clock, ``files`` the playset's list. The exit code."""
    def index(t: str) -> int:
        if t not in files:
            raise Stop(2, f"{t} is not in the playset's country tags")
        return files.index(t) + 1

    def still_paused() -> None:
        if paused() is not True:
            raise Stop(2, "the game is not paused: other countries' own orders would be counted. "
                          "Pause it (cmdpost.py clock pause) and run again")

    try:
        me, them = index(tag), index(target)
        still_paused()
        before = save()
        order = country_index.save_order(before.encode("utf-8"))
        why = country_index.difference(order, files)
        if why:
            raise Stop(1, f"step 0: {why}")
        around = ", ".join(f"{t} {n}" for n, t in enumerate(files, 1) if abs(n - me) <= 1)
        say(f"step 0 PASS: {len(files)} countries, the same in the save and the files; {tag} is {me} "
            f"({around}), {target} is {them}")

        had = lines(before)
        designs = [design for _line, (owner, design) in sorted(had.items()) if owner == tag]
        if not designs:
            raise Stop(2, f"{tag} has no production line to copy a design from")
        ack = post(prodcmd.ADD, country=me, design_type=prodcmd.DESIGN_TYPE, design_id=designs[0])
        after = save()
        new = {k: v for k, v in lines(after).items() if k not in had}
        for ident in new:                               # by its own id: right or wrong, it goes
            gone = post("CRemoveProductionLineCommand", line_type=prodcmd.LINE_TYPE, line_id=ident)
            say(f"line {ident} removed: {bool(gone and gone.posted)}")
        still_paused()
        owners = sorted(owner for owner, _design in new.values())
        if owners != [tag]:
            off = "".join(f"; {o} is number {files.index(o) + 1}, {files.index(o) + 1 - me:+d} from "
                          f"{tag}" for o in owners if o in files and o != tag)
            raise Stop(1, f"step 1: a line posted for {tag} ({me}) opened under "
                          f"{', '.join(owners) or 'no country'}{off} (ack: {ack})")
        say(f"step 1 PASS: one new production line in the world, and it is {tag}'s")

        waiting = requests(after, tag)
        for action in REQUESTS:
            ack = post(deskcmd.ACTION, action=action, actor=me, target=them)
            if ack and ack.posted:
                break
            say(f"step 2: the game refused {action} to {target} ({ack})")
        else:
            raise Stop(3, f"step 2: the game refused every request to {target}; try another --target")
        sent = requests(save(), tag) - waiting
        still_paused()
        wrong = sorted({r[1] for r in sent if r[1] != target})
        if wrong:
            raise Stop(1, f"step 2: {action} for {target} ({them}) went to {', '.join(wrong)}")
        if not sent:
            raise Stop(3, f"step 2: {action} was taken, and the save shows no waiting request")
        say(f"step 2 PASS: {action} is waiting with {target} and with nobody else")
    except Stop as exc:
        say(f"{ {1: 'FAIL', 2: 'NOT RUN', 3: 'INCONCLUSIVE'}[exc.code]}: {exc}")
        return exc.code
    say("PASS. Turn the orders on: python -m hoi4_harness.country_index on --user-dir <dir>")
    return 0


def main(argv: list[str]) -> int:
    from hoi4_harness import playset_names
    from hoi4_harness.playset_files import enabled_mod_dirs

    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--pid", type=int, required=True)
    ap.add_argument("--pids", type=Path, required=True)
    ap.add_argument("--dll", type=Path, required=True)
    ap.add_argument("--user-dir", type=Path, required=True)
    ap.add_argument("--tag", required=True)
    ap.add_argument("--target", required=True)
    ap.add_argument("--game-dir", type=Path, default=INSTALL)
    a = ap.parse_args(argv)
    mods = [f for f in enabled_mod_dirs(a.user_dir)[1] if f.is_dir()]
    files = country_index.file_order(playset_names.playset_of(a.game_dir, mods))
    autosave = a.user_dir / "save games" / "autosave.hoi4"
    channel = cmdchannel.connect(a.pid, pid_files=[a.pids], save=autosave, dll=a.dll.resolve())
    reader = deskcmd.EventRoute(a.tag, None, lambda: channel, autosave, dict)

    def post(name: str, **values):
        ack = channel.post_wait(cmdchannel.recipe_for(name, allow_static=True, **values), 10.0)
        print(json.dumps({"posted": name, **values}), ack)
        return ack

    def paused():
        state = channel.state()
        return state.paused if state else None

    return probe(lambda: reader._save(channel), post, paused, files,       # noqa: SLF001
                 a.tag.upper(), a.target.upper())


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
