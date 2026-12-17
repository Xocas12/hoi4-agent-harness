"""S11: compare an LLM-managed front run with the game-AI baseline run (docs/s11-front-eval.md).

    PYTHONPATH=src python scripts/front_eval.py --tag SOV --enemy GER \
        --llm-saves <start.hoi4> <end.hoi4> [...] --llm-log <run A>/game.log \
        --base-saves <start.hoi4> <end.hoi4> [...] --base-log <run B>/game.log \
        [--staged 123 124] [--pockets --game-dir "<Hearts of Iron IV folder>"] [--out report.md]

Reads only: the saves and logs given, and with --pockets the game's map files. Prints the
comparison as Markdown (and writes it with --out); exit code 0 on PASS, 1 on FAIL, 2 when a
required criterion could not be measured (INCOMPLETE). ``--skip casualties`` (repeatable) names a
criterion this comparison leaves out on purpose; the report lists it.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from hoi4_harness import front_eval as FE


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--tag", required=True)
    ap.add_argument("--enemy", action="append", required=True)
    ap.add_argument("--llm-saves", nargs="+", required=True, type=Path)
    ap.add_argument("--base-saves", nargs="+", required=True, type=Path)
    ap.add_argument("--llm-log", type=Path)
    ap.add_argument("--base-log", type=Path)
    ap.add_argument("--staged", nargs="*", type=int, default=None,
                    help="the states the rig handed the enemy; reaction is timed on these only")
    ap.add_argument("--pockets", action="store_true", help="count divisions cut off (slow)")
    ap.add_argument("--game-dir", type=Path)
    ap.add_argument("--out", type=Path)
    ap.add_argument("--skip", action="append", default=[], choices=FE.CRITERIA,
                    help="a criterion left out on purpose (it then does not block a PASS)")
    args = ap.parse_args(argv)
    layer = None
    if args.pockets or args.game_dir:
        if not args.game_dir:
            ap.error("--pockets needs --game-dir")
        from hoi4_harness.identifiers import Playset
        from hoi4_harness.mapdata import MapLayer

        layer = MapLayer.load(Playset.from_paths(args.game_dir))
    staged = set(args.staged) if args.staged else None
    llm = FE.run_facts("llm", args.tag, args.enemy, args.llm_saves, args.llm_log, layer=layer,
                       pockets=args.pockets, staged=staged)
    base = FE.run_facts("base", args.tag, args.enemy, args.base_saves, args.base_log, layer=layer,
                        pockets=args.pockets)
    result = FE.compare(llm, base, skip=args.skip)
    text = FE.report_md(result)
    print(text)
    if args.out:
        args.out.write_text(text + "\n", encoding="utf-8")
    return {"PASS": 0, "FAIL": 1}.get(result["verdict"], 2)


if __name__ == "__main__":
    sys.exit(main())
