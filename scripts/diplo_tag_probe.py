"""The rig check of #1184: a live diplomacy order reaches the right country of a mod's playset, and
a post numbered from another table reaches none.

    python scripts/diplo_tag_probe.py --pid N --pids <pids.json> --save <save> --log <game.log> ^
        --mod <installed llm_bridge> --run <run dir> --tag GER --target RUS

Two posts, both ``diplomacy_steer improve_relation answer=stop``: "no standing steer", which is
already so. It sets one variable on the target and changes nothing a player can see; no political
power, no relation, no AI strategy. The second post has its check number changed by one, as a
session of another mod version would send it. Rig only: never the person's game.
"""

from __future__ import annotations

import argparse
import json
import random
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from hoi4_harness import mb_ops, memchannel  # noqa: E402

OP = "diplo_live.diplomacy_steer"


def probe(session, tag: str, target: str, *, wait_s: float = 600.0) -> dict:
    """Both posts and what they should give, over an attached ``memchannel.Session``."""
    ch = session.channels[tag]
    memchannel._wait_ready(session, ch, wait_s, 0.05, time.time, time.sleep)     # noqa: SLF001
    if not ch.ready():
        return {"passed": False, "reason": ch.status()}
    op, cells = session.encode(tag, OP, {"action": "improve_relation", "target": target,
                                         "answer": "stop"})
    tables, table = session.tables_for(tag)
    names = [a[0] for a in table[OP]["args"]]
    if mb_ops.CHECK_ARG not in names:
        return {"passed": False, "reason": "the installed mod has vanilla's country table"}
    at = names.index(mb_ops.CHECK_ARG)
    wrong = [*cells]
    wrong[at] = cells[at] - 1 if cells[at] > 1 else cells[at] + 1
    out: dict = {"target": target, "number": cells[1], "check": cells[at]}
    for name, numbers, want in (("right", cells, mb_ops.OK_RAN), ("wrong", wrong, mb_ops.OK_TABLE)):
        with session.lock:
            got = ch.post(op, numbers)
        out[name] = {"got": repr(got), "want_ok": want, "ok": getattr(got, "ok", None)}
    out["passed"] = all(out[n]["ok"] == out[n]["want_ok"] for n in ("right", "wrong"))
    return out


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--pid", type=int, required=True)
    ap.add_argument("--pids", type=Path, action="append", required=True)
    for name in ("--save", "--log", "--mod", "--run"):
        ap.add_argument(name, type=Path, required=True)
    ap.add_argument("--tag", default="GER")
    ap.add_argument("--target", default="RUS")
    a = ap.parse_args(argv)
    tag, target = a.tag.upper(), a.target.upper()
    session = memchannel.Session.start(pid=a.pid, pid_files=a.pids, save=a.save, game_log=a.log,
                                       tags=[tag], mod_dir=a.mod, run_dir=a.run,
                                       cache_dir=a.pids[0].parent, rng=random.Random())
    try:
        out = probe(session, tag, target)
    finally:
        session.close()
    print(json.dumps(out, indent=1))
    return 0 if out["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
