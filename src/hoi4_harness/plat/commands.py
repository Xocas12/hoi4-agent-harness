"""The platform layer's commands, registered on the harness's parser by one call (cli.py), so
the layer adds commands without further edits there.

* ``hoi4-harness platform``  what this OS is, what was found on it and what is missing: the
  first live probe of docs/platforms.md. Reads only.
* ``hoi4-harness mem-probe``  which node layout a running game's mailbox has (memprobe.py).
  Opens the game read-only.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path


def register(sub) -> None:
    """Add the layer's sub-commands to ``sub`` (the harness parser's sub-parsers)."""
    platform = sub.add_parser(
        "platform", help="what play-ai finds on this OS: Steam, the game, its executable, the user "
                         "folder, the launcher's files (reads only; docs/platforms.md)")
    platform.add_argument("--game-dir", dest="game_dir", metavar="PATH",
                          help="the game folder, when it is not in a Steam library")
    platform.add_argument("--user-dir", dest="user_dir", metavar="PATH",
                          help="the game's user folder, when it is not in the usual place")
    platform.add_argument("--json", action="store_true", help="machine-readable output")
    platform.set_defaults(func=cmd_platform)

    probe = sub.add_parser(
        "mem-probe", help="which memory layout a running game's mailbox has, read-only (the live "
                          "channel's probe on Linux and macOS; docs/platforms.md)")
    probe.add_argument("--pid", type=int, help="the game's process id (default: the running game)")
    probe.add_argument("--save", action="store_true",
                       help="record the layout that passes, for the live channel")
    probe.add_argument("--dump", action="store_true",
                       help="print the bytes around the beacon's name (when no layout passes)")
    probe.add_argument("--json", action="store_true", help="machine-readable output")
    probe.set_defaults(func=cmd_mem_probe)


def cmd_platform(args: argparse.Namespace) -> int:
    from .. import setup_model
    from . import report

    # The game folder as play-ai finds it (--game-dir, HOI4_GAME_DIR, then the Steam libraries).
    game_dir = setup_model.find_install(args.game_dir) or (Path(args.game_dir) if args.game_dir else None)
    found = report.describe(game_dir=game_dir,
                            user_dir=Path(args.user_dir) if args.user_dir else None)
    if args.json:
        print(json.dumps(found, indent=2, default=str))
    else:
        for line in report.render(found):
            print(line)
    return 0 if not found["missing"] else 1


def cmd_mem_probe(args: argparse.Namespace, *, opener=None, games=None, out=print) -> int:
    from .. import memchannel, session_pids
    from . import memory, memprobe

    pid = args.pid
    if pid is None:
        running = (games or session_pids.list_processes)()
        if not running:
            out("mem-probe: no running game was found; start one (a save loaded, the AI mod on, "
                "the clock moved an hour) or pass --pid")
            return 2
        pid = max(running, key=lambda row: row[1])[0]          # the newest
    try:
        proc = (opener or memory.opener())(int(pid), read_only=True)
    except memchannel.ChannelError as exc:
        out(f"mem-probe: {exc}")
        return 3
    try:
        image = str(getattr(proc, "image", ""))
        default = memory.default_layout(executable=Path(image) if image else None).name
        result = memprobe.probe(proc)
        tried = result.pop("tried")
        result.update(pid=int(pid), image=image, default=default)
        alive = getattr(proc, "alive", None)
        if alive is not None and not alive():
            out(f"mem-probe: PID {pid} exited during the probe; nothing below can be relied on")
            return 3
        if args.dump or not result["passing"]:
            result["dump"] = memprobe.dump(proc) if args.dump else []
        saved = None
        if args.save and len(result["passing"]) == 1 and image:
            try:
                saved = memory.save_layout(tried[result["passing"][0]], Path(image))
                result["saved"] = str(saved)
            except OSError as exc:
                out(f"mem-probe: the layout could not be saved: {exc}")
    finally:
        memchannel.close_process(proc)
    if args.json:
        out(json.dumps(result, indent=2))
    else:
        out(f"game: PID {pid} {image}")
        for line in memprobe.render(result, default):
            out(line)
        for row in result.get("dump") or []:
            out(f"name at {row['name_at']} (address mod 8 = {row['aligned']}), bytes from "
                f"{row['bytes_from']}: {row['hex']}")
            for word in row["words"]:
                notes = [n for n, on in (("points at the name", word["points_at_name"]),
                                         (f"a beacon value at scale {word['beacon_at']}",
                                          word["beacon_at"])) if on]
                out(f"    {word['offset']:+4d}  {word['hex']}  {word['int']}"
                    + (f"   <- {', '.join(notes)}" if notes else ""))
        if saved:
            out(f"saved: {saved}")
    return 0 if len(result["passing"]) == 1 else 1
