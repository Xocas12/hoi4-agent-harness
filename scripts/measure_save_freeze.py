"""How long a save freezes the game (#1082): post N autosaves to a running play-ai session through
the command DLL and time each one. Nothing is typed or clicked; the save is the game's own
``CAutosave``. Run it on the rig only, with the game RUNNING (speed 3 or more, not paused): the
freeze is read as the longest stretch game.log did not grow.

    python scripts/measure_save_freeze.py --run <session folder> --user-dir C:/dev/hoi4-rehearse/user
        [--command-dll <llmb_cmd.dll>] [--count 5] [--gap 30] [--out freeze.json]

Per save: ``written_s`` (post to a whole file: the same size and time on two looks 0.5 s apart),
``freeze_s`` (the longest stretch without a new game.log byte from the post until 2 s after the
file was whole), ``baseline_gap_s`` (the same measure over the 10 s before the post, the normal
quiet between lines) and ``size_mb``. The session's clock must be the harness's (play-ai
``--clock harness``): a clock a person owns refuses the save. Whether anything shows on screen
needs a game-window screenshot or the person's eyes; this script cannot tell.
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))


def _stamp(path: Path):
    try:
        st = path.stat()
    except OSError:
        return None
    return st.st_mtime_ns, st.st_size


def _size(path: Path) -> int:
    try:
        return path.stat().st_size
    except OSError:
        return 0


def longest_gap(times: list[float], start: float, end: float) -> float:
    """The longest stretch in [start, end] with no growth time in ``times``."""
    points = [start] + [t for t in times if start < t < end] + [end]
    return max((b - a for a, b in zip(points, points[1:], strict=False)), default=end - start)


def watch(log: Path, seconds: float, step: float = 0.05, until=None) -> tuple[list[float], float]:
    """Wall times the log grew at, for ``seconds`` or until ``until()`` is true."""
    grew, size, end = [], _size(log), time.monotonic() + seconds
    while time.monotonic() < end:
        now = _size(log)
        if now != size:
            grew.append(time.monotonic())
            size = now
        if until is not None and until():
            break
        time.sleep(step)
    return grew, time.monotonic()


def measure_one(save, autosave: Path, log: Path, wait_s: float = 90.0) -> dict:
    base_from = time.monotonic()
    base, base_to = watch(log, 10.0)
    before = _stamp(autosave)
    posted = time.monotonic()
    save()
    state = {"last": None, "done": None}

    def whole() -> bool:
        if state["done"] is not None:
            return time.monotonic() >= state["done"] + 2.0
        now = _stamp(autosave)
        if now is not None and now != before and now == state["last"]:
            state["done"] = time.monotonic()
        state["last"] = now
        return False

    grew, ended = [], posted
    while time.monotonic() < posted + wait_s and not whole():
        more, ended = watch(log, 0.5, until=whole)
        grew += more
    done = state["done"]
    return {"written_s": round(done - posted, 2) if done else None,
            "freeze_s": round(longest_gap(grew, posted, ended), 2),
            "baseline_gap_s": round(longest_gap(base, base_from, base_to), 2),
            "size_mb": round(_size(autosave) / 1e6, 1)}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--run", required=True, type=Path, help="the play-ai session folder")
    ap.add_argument("--user-dir", required=True, type=Path)
    ap.add_argument("--command-dll", type=Path, default=None)
    ap.add_argument("--count", type=int, default=5)
    ap.add_argument("--gap", type=float, default=30.0, help="wall seconds between saves")
    ap.add_argument("--out", type=Path, default=None)
    args = ap.parse_args(argv)
    from hoi4_harness import clock as game_clock

    clock = game_clock.for_session(args.run, dll=args.command_dll, user_dir=args.user_dir,
                                   log=lambda text: print(text, file=sys.stderr))
    autosave = args.user_dir / "save games" / "autosave.hoi4"
    log = args.user_dir / "logs" / "game.log"
    rows = []
    for n in range(args.count):
        row = measure_one(clock.save, autosave, log)
        rows.append(row)
        print(json.dumps({"save": n + 1, **row}), flush=True)
        if n + 1 < args.count:
            time.sleep(args.gap)
    freezes = [r["freeze_s"] for r in rows]
    summary = {"saves": rows, "freeze_median_s": statistics.median(freezes),
               "freeze_max_s": max(freezes),
               "baseline_gap_median_s": statistics.median(r["baseline_gap_s"] for r in rows),
               "size_mb": rows[-1]["size_mb"]}
    print(json.dumps(summary))
    if args.out:
        args.out.write_text(json.dumps(summary, indent=1), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
