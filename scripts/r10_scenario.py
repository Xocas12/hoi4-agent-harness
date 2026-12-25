"""Rehearsal 10's leftover live checks as scenarios: peace, surrender, mods (#571).

    python scripts/r10_scenario.py list
    python scripts/r10_scenario.py peace prepare --save <1936 text save> --rig C:/dev/hoi4-rehearse
        [--out C:/dev/hoi4-rehearse/rehearsal10/scenarios] [--dll PATH] [--seed N]
    python scripts/r10_scenario.py mods prepare --save <save> --rig R --game-dir G --mod-folder M
    python scripts/r10_scenario.py peace post --rig R [--run-posts]
    python scripts/r10_scenario.py peace check --rig R [--saves S ...]

``prepare`` writes the save copy into the rig and ``<out>/<name>/plan.md`` (launch command, the
person's hand steps, post and check commands). ``post`` marks the LLM country's responder as
stopped on purpose and prints the mailbox posts (``--run-posts`` runs them). ``check`` grades the
session on the scenario's clauses. Nothing here starts the game or sends input; docs/rehearsal10.md
places each scenario in the run plan.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from hoi4_harness import r10_scenarios as SC  # noqa: E402
from hoi4_harness import rehearsal_grade as RG  # noqa: E402
from hoi4_harness.save_prep import SaveRefused  # noqa: E402

DEFAULT_OUT = "rehearsal10/scenarios"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("name", choices=("list", *SC.SCENARIOS))
    ap.add_argument("step", nargs="?", choices=("prepare", "post", "check"))
    ap.add_argument("--rig", type=Path, default=Path("C:/dev/hoi4-rehearse"))
    ap.add_argument("--out", type=Path, default=None, help=f"default <rig>/{DEFAULT_OUT}")
    ap.add_argument("--save", type=Path, help="prepare: the start save (a text save)")
    ap.add_argument("--dll", default=SC.DLL_DEFAULT)
    ap.add_argument("--seed", type=int)
    ap.add_argument("--game-dir", type=Path)
    ap.add_argument("--mod-folder", type=Path, action="append", default=[])
    ap.add_argument("--run-posts", action="store_true", help="post: run the mailbox posts")
    ap.add_argument("--saves", nargs="*", type=Path, default=[], help="check: saves to read")
    ap.add_argument("--game-log", type=Path, help="check: default <rig>/user/logs/game.log")
    ap.add_argument("--error-log", type=Path, help="check: default <rig>/user/logs/error.log")
    ap.add_argument("--dll-log", type=Path, help="check: default llmb_cmd.log beside the scenario's DLL")
    ap.add_argument("--dlc-load", type=Path, help="check: default <rig>/user/dlc_load.json")
    args = ap.parse_args(argv)
    if args.name == "list":
        for sc in SC.SCENARIOS.values():
            print(f"{sc.name:10} {sc.title}\n{'':10} start: {sc.save_hint}\n{'':10} clauses: "
                  f"{', '.join(sc.clauses)}")
        return 0
    if not args.step:
        ap.error("give a step: prepare, post or check")
    out = args.out or args.rig / DEFAULT_OUT
    if args.step == "prepare":
        if not args.save:
            ap.error("prepare needs --save")
        try:
            state = SC.prepare(args.name, save=args.save, rig=args.rig, out=out, dll=args.dll,
                               game_dir=args.game_dir, mod_folders=args.mod_folder, seed=args.seed)
        except SaveRefused as exc:
            print(f"r10_scenario: {exc}", file=sys.stderr)
            return 2
        print(f"wrote {out / args.name / 'plan.md'} and the start save {state['save']}")
        return 0
    try:
        state = json.loads((out / args.name / "scenario.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        print(f"r10_scenario: run '{args.name} prepare' first (no {out / args.name / 'scenario.json'})",
              file=sys.stderr)
        return 2
    session = Path(state["session"])
    if args.step == "post":
        stop = SC.mark_stopped(session, state["llm"])
        print(f"marked {stop}: now stop {state['llm']}'s responder process (play-ai will not restart it)")
        pid = SC.game_pid(session)
        if pid is None:
            print("no game pid in pids.json yet: start the session first", file=sys.stderr)
            return 2
        rc = 0
        journal = session / state["llm"].lower() / RG.POSTS_LOG
        cmds = SC.post_commands(state["orders"], session=session, rig=args.rig, tag=state["llm"])
        for order, cmd in zip(state["orders"], cmds, strict=True):
            cmd = [str(pid) if c.startswith("<game pid") else c for c in cmd]
            cmd[0] = sys.executable
            print(SC._cmd(cmd))
            if args.run_posts:
                proc = subprocess.run(cmd, capture_output=True, text=True)
                print(proc.stdout.strip(), proc.stderr.strip(), sep="\n" if proc.stderr.strip() else "")
                try:
                    report = json.loads(proc.stdout.strip().splitlines()[-1])
                except (IndexError, ValueError):
                    report = {"passed": False, "reason": (proc.stderr or proc.stdout)[-300:]}
                SC.journal_post(journal, tag=state["llm"], order=order, rc=proc.returncode, report=report)
                rc |= proc.returncode
        return rc
    sc = SC.SCENARIOS[args.name]
    user = args.rig / "user"
    dll_log = args.dll_log or (Path(state["dll"]).parent / "llmb_cmd.log" if state.get("dll") else None)
    run = RG.Run(session, saves=args.saves,
                 game_log=args.game_log or RG._first(user / "logs" / "game.log"),
                 error_log=args.error_log or RG._first(user / "logs" / "error.log"),
                 dll_log=args.dll_log or (RG._first(dll_log) if dll_log else None),
                 dlc_load=args.dlc_load or RG._first(user / "dlc_load.json"))
    if run.missing():
        print("r10_scenario: not a file: " + ", ".join(run.missing()), file=sys.stderr)
        return 2
    results = RG.grade(run, sc.clauses)
    print(RG.render_text(results))
    extra = SC.scenario_check(state, args.saves)
    for line in extra:
        print(line)
    (out / args.name / "grade.md").write_text(RG.render_md(results, f"Scenario {args.name}")
                                              + "\n".join(f"- {x}" for x in extra) + "\n", encoding="utf-8")
    print(f"(game.log {run.game_log}, error.log {run.error_log}, dll log {run.dll_log}, "
          f"dlc_load {run.dlc_load})")
    failed = any(r.verdict == RG.FAIL for r in results) or any(x.startswith("FAIL") for x in extra)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
