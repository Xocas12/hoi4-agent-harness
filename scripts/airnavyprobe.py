"""Post one air or navy command (#1058) in a rig game and read the effect back from the next
save, for the rig check that turns a static layout confirmed.

    python scripts/airnavyprobe.py --pid N --pids <pids.json> --dll <dir>/llmb_cmd.dll ^
        --user-dir C:/dev/hoi4-rehearse/user --tag GER list
    python scripts/airnavyprobe.py ... post CStratAirDayNightCommand wing_id=28 period=0
    python scripts/airnavyprobe.py ... post CStratAirSetMissionCommand wing_type=69 ^
        wing_id=28,16 mission=4
    python scripts/airnavyprobe.py ... post CNavalMissionSetTypeCommand tf_type=61 ^
        tf_id=7156 mission=1

``list`` asks for a save now and prints the country's air wings (id, base, mission mask,
region, period) and task forces (id, fleet, mission, regions, engagement, repair mode, home
base). ``post`` needs the DLL's class tests on (a state read acked ``check=wrapper``), posts the
layout as read (static), asks for another save and prints the same lines again, so the change
shows side by side. A value with commas is a list (one array element each). Rig only: never
the person's game.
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


def _value(text: str):
    if "," in text:
        return [int(x, 0) for x in text.split(",") if x]
    return int(text, 0)


def wings(text: str, tag: str) -> list[str]:
    """One line per air wing of ``tag``: id, base, planes, mission mask, region, period."""
    from hoi4_harness import air_navy
    from hoi4_harness.adapters import savegame as sg

    body = air_navy._block_at(text, "strategic_air") or ""          # noqa: SLF001 - a probe
    out: list[str] = []
    for owner, block in air_navy._country_blocks(body):             # noqa: SLF001
        if owner != tag:
            continue
        for m in re.finditer(r"\n\t\tair_wing_pool=\{", block):
            open_at = block.index("{", m.start())
            pool = sg.parse_clausewitz(block[open_at + 1:sg.matching_brace(block, open_at) - 1])
            base = air_navy._ref(pool.get("air_base"))               # noqa: SLF001
            for w in sg._as_list(pool.get("air_wings")):             # noqa: SLF001
                if not isinstance(w, dict):
                    continue
                mission = w.get("mission") if isinstance(w.get("mission"), dict) else {}
                out.append(f"wing {air_navy._ref(w.get('id'))} base {base} "        # noqa: SLF001
                           f"{pool.get('definition')} x{w.get('count')} mission {mission.get('type', 0)} "
                           f"region {mission.get('strategic_region', 0)} period {mission.get('period')} "
                           f"aggressiveness {mission.get('aggressiveness', w.get('aggressiveness'))} "
                           f"name {w.get('name')!r}")
    return out


def task_forces(text: str, tag: str) -> list[str]:
    """One line per task force of ``tag``."""
    from hoi4_harness import air_navy

    return [f"task force {tf['id']} fleet {tf['fleet']!r} home {tf['home_base']} "
            f"mission {tf['mission']} regions {tf['mission_regions']} at {tf['location']} "
            f"name {tf['name']!r}"
            for tf in air_navy.read_fleets(text) if tf["tag"] == tag]


def rules(text: str, tf_id: int) -> str:
    """The task force's engagement rule and repair mode as the save writes them."""
    m = re.search(r"task_force=\{\s*id=\{ id=" + str(tf_id) + r" type=61 \}", text)
    if not m:
        return f"task force {tf_id}: not in the save"
    chunk = text[m.start():m.start() + 200000]
    eng = re.search(r"navy_engagement_rule=(\d+)", chunk)
    rep = re.search(r"\brepair_mode=(\d+)", chunk)
    at = text.rfind("fleet={", 0, m.start())
    fleet = re.match(r"fleet=\{\s*id=\{ id=(\d+) type=61 \}", text[at:at + 80]) if at >= 0 else None
    return (f"task force {tf_id}: fleet id {fleet.group(1) if fleet else '?'} "
            f"navy_engagement_rule={eng.group(1) if eng else '?'} "
            f"repair_mode={rep.group(1) if rep else '?'}")


def show(text: str, tag: str, values: dict) -> None:
    for line in wings(text, tag) + task_forces(text, tag):
        print(line)
    ids = values.get("tf_id")
    for tf in ([ids] if isinstance(ids, int) else ids or []):
        print(rules(text, tf))


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--pid", type=int, required=True)
    ap.add_argument("--pids", type=Path, required=True)
    ap.add_argument("--dll", type=Path, required=True)
    ap.add_argument("--user-dir", type=Path, required=True)
    ap.add_argument("--tag", default="GER")
    ap.add_argument("--game-dir", type=Path, default=INSTALL)
    ap.add_argument("what", choices=("list", "post"))
    ap.add_argument("rest", nargs="*")
    a = ap.parse_args(argv)

    from hoi4_harness import deskcmd, prodcmd

    autosave = a.user_dir / "save games" / "autosave.hoi4"
    channel = cmdchannel.connect(a.pid, pid_files=[a.pids], save=autosave, dll=a.dll.resolve())
    tags = prodcmd.tag_indexes(a.game_dir, [])
    said: list[str] = []
    saver = deskcmd.RaidRoute(a.tag, lambda order, rule=None: None, lambda: channel, autosave,
                              lambda: dict(tags), None, unproven=True, log=said.append)
    if a.what == "list":
        show(saver._save(channel), a.tag, {})                       # noqa: SLF001 - a probe
        return 0
    name, *pairs = a.rest
    values = {k: _value(v) for k, v in (kv.split("=", 1) for kv in pairs)}
    if "country" in values and values["country"] == 0:
        values["country"] = tags[a.tag]
    print("before:")
    show(saver._save(channel), a.tag, values)                       # noqa: SLF001
    if not channel.class_tests_on():
        print(json.dumps({"ok": False, "text": "the DLL's class tests are not on: nothing posted"}))
        return 1
    recipe = cmdchannel.recipe_for(name, allow_static=True, class_tests=True, **values)
    ack = channel.post_wait(recipe, 10.0)
    print("ack:", ack)
    print("after:")
    show(saver._save(channel), a.tag, values)                       # noqa: SLF001
    for line in said:
        print("log:", line)
    ok = bool(ack) and not getattr(ack, "refused", None) and getattr(ack, "posted", False)
    print(json.dumps({"ok": ok}))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
