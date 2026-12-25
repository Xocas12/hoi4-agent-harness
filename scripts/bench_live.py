"""The live benchmark (#572): scenarios x arms x seeds, unattended, with no input.

    python scripts/bench_live.py plan   --rig C:/dev/hoi4-rehearse [--scenarios FILE]
    python scripts/bench_live.py run    --rig C:/dev/hoi4-rehearse --dll <built llmb_cmd.dll>
                                        [--runs DIR] [--only ger_1939] [--source DIR]
    python scripts/bench_live.py report [--runs DIR] [--md FILE]

``plan`` prints every run's play-ai command and writes nothing. ``run`` plays each scenario x arm
x seed not yet scored in ``<runs>/results.jsonl`` (seeds outermost), one after the other, and can
be stopped and started again. ``report`` prints the per-arm statistics and the differences from
the plain AI. docs/benchmark.md is the runbook. Never run against a game a person is playing.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from hoi4_harness import bench_live as BL  # noqa: E402
from hoi4_harness import save_prep  # noqa: E402

DEFAULT_RUNS = "bench-live"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("step", choices=("plan", "run", "report"))
    ap.add_argument("--rig", type=Path, default=Path("C:/dev/hoi4-rehearse"))
    ap.add_argument("--scenarios", type=Path, default=BL.SCENARIOS_FILE)
    ap.add_argument("--runs", type=Path, default=None, help=f"default <rig>/{DEFAULT_RUNS}")
    ap.add_argument("--dll", type=Path, default=None, help="the built llmb_cmd.dll")
    ap.add_argument("--game-dir", type=Path, default=None)
    ap.add_argument("--source", type=Path, default=None,
                    help="where scenario saves named without a path are (default: the rig's save games)")
    ap.add_argument("--only", action="append", default=[], help="a scenario key (repeatable)")
    ap.add_argument("--md", type=Path, default=None, help="report: also write it here")
    args = ap.parse_args(argv)
    runs = args.runs or args.rig / DEFAULT_RUNS
    if args.step == "report":
        text = BL.report(BL.read_results(runs))
        print(text)
        if args.md:
            args.md.write_text(text + "\n", encoding="utf-8")
        return 0
    plan = BL.load_plan(args.scenarios)
    rig = BL.RigPaths(user_dir=args.rig / "user", dll=args.dll or Path("<llmb_cmd.dll>"),
                      game_dir=args.game_dir, source_dir=args.source)
    if args.step == "plan":
        for seed in plan.seeds:
            for scn in plan.scenarios:
                if args.only and scn.key not in args.only:
                    continue
                head = save_prep.header(save_prep.read_text_save(rig.source(scn))[:save_prep.HEAD_SCAN])
                for arm in plan.arms:
                    name = BL.run_name(scn, arm, seed)
                    cmd = BL.play_ai_argv(scn, arm, seat=head.get("player", "?"),
                                          save_name=f"BENCH_{scn.key}_s{seed}.hoi4", rig=rig,
                                          runs=runs / name / "session")
                    print(f"{name}: to {scn.end_date}\n  " + " ".join(cmd))
        return 0
    if args.dll is None or not args.dll.is_file():
        ap.error("run needs --dll, a built llmb_cmd.dll")
    rows = BL.run_all(plan, rig=rig, runs_root=runs, only=args.only)
    print(BL.report(BL.read_results(runs)))
    return 0 if all(r.get("status") == "ok" for r in rows) else 1


if __name__ == "__main__":
    sys.exit(main())
