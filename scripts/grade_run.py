"""Grade a rehearsal from its artifacts: pass / fail / not-exercised / manual per live clause (#571).

    python scripts/grade_run.py <session folder> [--game-log PATH] [--error-log PATH]
        [--dll-log PATH] [--start-save PATH] [--saves PATH ...] [--dlc-load PATH]
        [--probe-pytest PATH ...] [--probe-results PATH ...] [--only #544,#481]
        [--md OUT.md] [--json OUT.json] [--span launch|all]

The session folder is play-ai's ``play-<me>-vs-<ais>`` (``session.json``, ``chat.jsonl``,
``<tag>/timeline.jsonl`` ...). game.log, error.log and the DLL's ``llmb_cmd*.log`` are found next
to it when not given (a rehearsal copy keeps them beside ``run/``) or in the session's user folder.
Reads only. Exit code 1 when any clause failed, else 0. docs/rehearsal10.md says which clauses
each session should exercise.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from hoi4_harness import rehearsal_grade as RG  # noqa: E402


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("run", type=Path, help="the play-ai session folder")
    ap.add_argument("--game-log", type=Path)
    ap.add_argument("--error-log", type=Path)
    ap.add_argument("--dll-log", type=Path)
    ap.add_argument("--start-save", type=Path, help="the save the game was started from")
    ap.add_argument("--saves", nargs="*", type=Path, default=[], help="later text saves to read")
    ap.add_argument("--dlc-load", type=Path, help="the user folder's dlc_load.json (#435)")
    ap.add_argument("--probe-pytest", nargs="*", type=Path, default=[])
    ap.add_argument("--probe-results", nargs="*", type=Path, default=[])
    ap.add_argument("--only", help="comma-separated clause ids or prefixes, e.g. #544,#481")
    ap.add_argument("--md", type=Path, help="write the markdown table here")
    ap.add_argument("--json", type=Path, help="write the verdicts as JSON here")
    ap.add_argument("--heading", default=None, help="a heading for the markdown table")
    ap.add_argument("--span", choices=("launch", "all"), default="launch",
                    help="launch (default): only the rows this launch of play-ai wrote, from "
                         "session.json's start (a leg continued in an earlier session's folder); "
                         "all: every row in the folder")
    args = ap.parse_args(argv)
    try:                        # a Windows console's code page cannot print every place name
        sys.stdout.reconfigure(errors="replace")
    except (AttributeError, ValueError):
        pass
    if not args.run.is_dir():
        print(f"grade_run: {args.run} is not a folder", file=sys.stderr)
        return 2
    run = RG.Run(args.run, game_log=args.game_log, error_log=args.error_log, dll_log=args.dll_log,
                 start_save=args.start_save, saves=args.saves, dlc_load=args.dlc_load,
                 probe_pytest=args.probe_pytest, probe_results=args.probe_results,
                 span=args.span)
    if run.missing():
        print("grade_run: not a file (a typo would read as a clean log): " + ", ".join(run.missing()),
              file=sys.stderr)
        return 2
    results = RG.grade(run, args.only.split(",") if args.only else None)
    print(f"session {run.folder}\n  game.log {run.game_log}\n  error.log {run.error_log}\n"
          f"  dll log {run.dll_log}\n  dlc_load {run.dlc_load}\n  start save {run.start_save}\n"
          f"  span {run.span_text()}\n")
    print(RG.render_text(results))
    if args.md:
        args.md.write_text(RG.render_md(results, args.heading) + f"\nSpan graded: {run.span_text()}.\n",
                           encoding="utf-8")
        print(f"\nwrote {args.md}")
    if args.json:
        args.json.write_text(json.dumps(RG.as_json(results), indent=2), encoding="utf-8")
    return 1 if any(r.verdict == RG.FAIL for r in results) else 0


if __name__ == "__main__":
    sys.exit(main())
