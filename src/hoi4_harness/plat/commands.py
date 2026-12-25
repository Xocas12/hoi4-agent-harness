"""The platform layer's commands, registered on the harness's parser by one call (cli.py), so
the layer adds commands without further edits there.

* ``hoi4-harness platform``  what this OS is, what was found on it and what is missing: the
  first live probe of docs/platforms.md. Reads only.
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
