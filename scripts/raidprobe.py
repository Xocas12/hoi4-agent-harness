"""Plan, launch and cancel a raid in a rig game through deskcmd.RaidRoute, for the #1022/#1023/#1024
rig checks: the same route the LLM's orders take (a save asked for now, the screen's checks, the
raids screen's command, the phase the next save shows).

    python scripts/raidprobe.py --pid N --pids <pids.json> --dll <dir>/llmb_cmd.dll ^
        --user-dir C:/dev/hoi4-rehearse/user --tag GER view [type]
    python scripts/raidprobe.py ... plan type=facility_strike target_province=11333 ^
        target_building=air_facility air_wing=13
    python scripts/raidprobe.py ... launch raid=480
    python scripts/raidprobe.py ... cancel raid=480

``view`` prints the raids view of a save asked for now (one type's detail with its id). The
layouts are posted as read (``unproven``): this is the rig run that confirms them. Rig only: never
the person's game.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from hoi4_harness import cmdchannel  # noqa: E402

INSTALL = Path("C:/Program Files (x86)/Steam/steamapps/common/Hearts of Iron IV")


def _value(text: str):
    try:
        return int(text, 0)
    except ValueError:
        return {"true": True, "false": False}.get(text.lower(), text)


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--pid", type=int, required=True)
    ap.add_argument("--pids", type=Path, required=True)
    ap.add_argument("--dll", type=Path, required=True)
    ap.add_argument("--user-dir", type=Path, required=True)
    ap.add_argument("--tag", default="GER")
    ap.add_argument("--game-dir", type=Path, default=INSTALL)
    ap.add_argument("what", choices=("view", "plan", "launch", "cancel"))
    ap.add_argument("rest", nargs="*")
    a = ap.parse_args(argv)

    from hoi4_harness import baked, deskcmd, prodcmd, projects_raids
    from hoi4_harness import savescan as S

    autosave = a.user_dir / "save games" / "autosave.hoi4"
    channel = cmdchannel.connect(a.pid, pid_files=[a.pids], save=autosave, dll=a.dll.resolve())
    index = baked.offline_channel(a.game_dir, a.tag).index
    tags = prodcmd.tag_indexes(a.game_dir, [])
    said: list[str] = []
    route = deskcmd.RaidRoute(a.tag, lambda order, rule=None: None, lambda: channel, autosave,
                              lambda: dict(tags), index, unproven=True, log=said.append)
    if a.what == "view":
        text = route._save(channel)                           # noqa: SLF001 - a probe
        view = projects_raids.raids(S.SaveScan(text), index, a.tag, a.rest[0] if a.rest else None)
        print(json.dumps(view, indent=1, default=str)[:20000])
        return 0
    args = {k: _value(v) for k, v in (kv.split("=", 1) for kv in a.rest)}
    name = {"plan": "plan_raid", "launch": "launch_raid", "cancel": "cancel_raid"}[a.what]
    got = route({"name": name, "arguments": args})
    for line in said:
        print("log:", line)
    print(json.dumps({"ok": got.ok, "guard": got.guard, "pending": got.pending, "text": got.text}))
    return 0 if got.ok else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
