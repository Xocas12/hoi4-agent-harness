"""Plan, launch and cancel a raid in a rig game through deskcmd.RaidRoute, for the #1022/#1023/#1024
rig checks: the same route the LLM's orders take (a save asked for now, the screen's checks, the
raids screen's command, the phase the next save shows).

    python scripts/raidprobe.py --pid N --pids <pids.json> --dll <dir>/llmb_cmd.dll ^
        --user-dir C:/dev/hoi4-rehearse/user --tag GER view [type]
    python scripts/raidprobe.py ... plan type=facility_strike target_province=11333 ^
        target_building=air_facility air_wing=13
    python scripts/raidprobe.py ... launch raid=480
    python scripts/raidprobe.py ... cancel raid=480
    python scripts/raidprobe.py ... hold 900
    python scripts/raidprobe.py ... odds raid=491
    python scripts/raidprobe.py ... reach raid=491
    python scripts/raidprobe.py scan <save.hoi4> [GER ENG ...]

``hold`` keeps the country's raid AI held (#1120) for that many seconds, renewed as the responder
does, so a prepared raid waits for launch_raid instead of the AI launching or cancelling it.
``scan`` reads a save offline, no game (#1213): per country, the raids still to launch with their
victim, the war and how far prepared, bombs in stock and strategic bomber wings. ``odds`` reads
one raid's chances from the game (#1247, read only): compare them with the raids screen.
``reach`` reads whether one raid's unit reaches its target, from the game (#1256, read only).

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
    ap.add_argument("--pid", type=int)
    ap.add_argument("--pids", type=Path)
    ap.add_argument("--dll", type=Path)
    ap.add_argument("--user-dir", type=Path)
    ap.add_argument("--tag", default="GER")
    ap.add_argument("--game-dir", type=Path, default=INSTALL)
    ap.add_argument("what", choices=("view", "plan", "launch", "cancel", "hold", "scan", "odds",
                                       "reach", "risk", "auto"))
    ap.add_argument("rest", nargs="*")
    a = ap.parse_args(argv)

    from hoi4_harness import baked, deskcmd, prodcmd, projects_raids, raid_plan
    from hoi4_harness import savescan as S

    if a.what == "scan":
        if not a.rest:
            ap.error("scan takes a save path, then the countries (default: --tag)")
        index = baked.offline_channel(a.game_dir, a.tag).index
        types, _cats = projects_raids._raid_defs(index)       # noqa: SLF001 - a probe
        text = Path(a.rest[0]).read_text(encoding="utf-8", errors="replace")
        print(json.dumps(raid_plan.candidates(text, types, index, a.rest[1:] or [a.tag]),
                         indent=1, default=str))
        return 0
    missing = [k for k in ("pid", "pids", "dll", "user_dir") if getattr(a, k) is None]
    if missing:
        ap.error(f"{a.what} needs --{', --'.join(m.replace('_', '-') for m in missing)}")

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
    if a.what in ("odds", "reach"):
        args = {k: _value(v) for k, v in (kv.split("=", 1) for kv in a.rest)}
        got = getattr(route, a.what)(int(args.get("raid", 0)))
        print(json.dumps(got, indent=1) if isinstance(got, dict) else got)
        return 0 if isinstance(got, dict) else 1
    if a.what == "hold":
        return _hold(route, int(a.rest[0]) if a.rest else 900, said)
    args = {k: _value(v) for k, v in (kv.split("=", 1) for kv in a.rest)}
    name = {"plan": "plan_raid", "launch": "launch_raid", "cancel": "cancel_raid",
            "risk": "set_raid_risk", "auto": "set_raid_auto_launch"}[a.what]     # #1290
    got = route({"name": name, "arguments": args})
    for line in said:
        print("log:", line)
    print(json.dumps({"ok": got.ok, "guard": got.guard, "pending": got.pending, "text": got.text}))
    return 0 if got.ok else 1


def _hold(route, seconds: int, said: list[str], sleep=None, clock=None) -> int:
    """Renew the raid AI hold every HOLD_RENEW_S for ``seconds``, printing each answer. The hold
    lapses by itself HOLD_LEASE_S after the last renewal (the DLL then logs the call is the
    game's own again)."""
    import time

    from hoi4_harness import projects_raids

    sleep, clock = sleep or time.sleep, clock or time.monotonic
    end, ok = clock() + seconds, False
    while clock() < end:
        got = route.keep_hold()
        if got:
            print(f"hold: {got}", flush=True)
        counts = getattr(route, "last_hold", None)
        if counts and counts != getattr(route, "_printed", None):
            route._printed = counts                                    # noqa: SLF001 - a probe
            print(f"hold: patched={counts.get('patched')} skipped={counts.get('skipped')}",
                  flush=True)
        ok = ok or route.tag in projects_raids.HELD
        for line in said:
            print("log:", line)
        said.clear()
        sleep(min(route.HOLD_RENEW_S, max(0.0, end - clock())) or 1)
    print(f"hold: stopped renewing; it lapses {route.HOLD_LEASE_S} s after the last renewal",
          flush=True)
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
