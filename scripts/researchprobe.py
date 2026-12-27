"""Put a technology in a research slot of a rig game's country, by the LLM's own route (#1089): the
rig check of docs/research-commands.md. ``set`` goes through researchcmd.ResearchRoute; ``show``
prints the slots and the country's research bonuses from a save asked for now.

    python scripts/researchprobe.py --pid N --pids <pids.json> --dll <dir>/llmb_cmd.dll ^
        --user-dir C:/dev/hoi4-rehearse/user --tag GER show
    python scripts/researchprobe.py ... set improved_infantry_weapons --slot 2

Posts a layout only read from the executable (``unproven``). Rig only: never the person's game.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from hoi4_harness import cmdchannel  # noqa: E402

INSTALL = Path("C:/Program Files (x86)/Steam/steamapps/common/Hearts of Iron IV")


def show(text: str, tag: str) -> dict:
    """``tag``'s slots in order and its research bonuses, as a save's ``text`` has them."""
    from hoi4_harness import deskcmd, tech_view
    from hoi4_harness import savescan as S

    block = S.SaveScan(text).country(tag, "technology") or {}
    return {"date": tech_view.save_date(text),
            "slots": tech_view.slots(block, text, deskcmd._country(text, tag)),    # noqa: SLF001
            "bonuses": tech_view.bonuses(block, None)}


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--pid", type=int, required=True)
    ap.add_argument("--pids", type=Path, required=True)
    ap.add_argument("--dll", type=Path, required=True)
    ap.add_argument("--user-dir", type=Path, required=True)
    ap.add_argument("--tag", required=True)
    ap.add_argument("--game-dir", type=Path, default=INSTALL)
    ap.add_argument("what", choices=("show", "set"))
    ap.add_argument("technology", nargs="?")
    ap.add_argument("--slot", type=int, help="from 1; default the first empty one")
    ap.add_argument("--no-bonus", action="store_true")
    a = ap.parse_args(argv)

    from types import SimpleNamespace

    from hoi4_harness import prodcmd, researchcmd, tech_view

    if a.what == "set" and not a.technology:
        ap.error("set needs a technology")
    # tech_view.tree reads the install's files: the rig game is vanilla
    from hoi4_harness.identifiers import Playset

    index = SimpleNamespace(playset=Playset(game_dir=a.game_dir))
    autosave = a.user_dir / "save games" / "autosave.hoi4"
    channel = cmdchannel.connect(a.pid, pid_files=[a.pids], save=autosave, dll=a.dll.resolve())
    tags = prodcmd.tag_indexes(a.game_dir, [])
    route = researchcmd.ResearchRoute(a.tag, lambda: channel, autosave, lambda: tags,
                                      lambda: tech_view.tree(index), unproven=True,
                                      log=lambda line: print("log:", line))
    if a.what == "show":
        print(json.dumps(show(route._save(channel), a.tag), indent=1))              # noqa: SLF001
        return 0
    args = {"technology": a.technology, "use_bonus": not a.no_bonus}
    if a.slot is not None:
        args["slot"] = a.slot
    got = route({"name": researchcmd.ORDER, "arguments": args})
    print(json.dumps({"ok": got.ok, "guard": got.guard, "text": got.text}))
    return 0 if got.ok else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
