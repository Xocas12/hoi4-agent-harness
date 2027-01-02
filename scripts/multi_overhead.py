"""Measure, offline, what each added LLM country costs a single-player game (#576).

No game runs and no model is called. For 1..N countries (GER, SOV, ENG, FRA by default) it
installs each country's live op tables into one temporary llm_bridge mod, as the responders do
(baked.install_live_for, one per country), and measures:

* the install time per country and the mod's size after each;
* each country's op-file size against the 12 MB budget (multi_llm.op_budget);
* the resident memory of one responder process before any session starts (a Python process
  with the harness imported), the floor of what each added country adds;
* the time one command post spends in the session's rate limit (multi_llm.CommandGate) and one
  background turn in the model slots (multi_llm.ModelSlots), with nothing else waiting.

It prints a Markdown table. Usage::

    python scripts/multi_overhead.py [--game-dir DIR] [--tags GER,SOV,ENG,FRA]
"""

from __future__ import annotations

import argparse
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))


def _mod_bytes(mod: Path) -> int:
    return sum(p.stat().st_size for p in mod.rglob("*") if p.is_file())


def _responder_rss_mb() -> float | None:
    """RSS of a fresh Python process that has imported the responder and the CLI."""
    try:
        import psutil
    except ImportError:
        return None
    code = ("import hoi4_harness.responder, hoi4_harness.cli, hoi4_harness.memchannel, "
            "hoi4_harness.world_file, sys; sys.stdout.write('ok'); sys.stdout.flush(); sys.stdin.read()")
    env = {"PYTHONPATH": str(ROOT / "src")}
    import os

    proc = subprocess.Popen([sys.executable, "-c", code], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            env={**os.environ, **env})
    try:
        proc.stdout.read(2)
        return psutil.Process(proc.pid).memory_info().rss / 1e6
    finally:
        proc.stdin.close()
        proc.wait(timeout=30)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--game-dir", default=None)
    ap.add_argument("--tags", default="GER,SOV,ENG,FRA")
    args = ap.parse_args(argv)
    from hoi4_harness import baked, multi_llm
    from hoi4_harness.setup_model import find_install

    game = Path(args.game_dir) if args.game_dir else find_install()
    tags = [t.strip().upper() for t in args.tags.split(",") if t.strip()]
    rows = []
    if game is None or not Path(game).is_dir():
        print("no game install found: the mod part is skipped")
    else:
        with tempfile.TemporaryDirectory(prefix="multi-overhead-") as tmp:
            mod = Path(tmp) / "llm_bridge"
            (mod / "common").mkdir(parents=True)
            before = _mod_bytes(mod)
            for i, tag in enumerate(tags):
                others = [t for t in tags if t != tag]
                channel = baked.offline_channel(Path(game), tag)
                start = time.perf_counter()
                baked.install_live_for(mod, tag, channel, plan={"rules": []}, person=None,
                                       first=others)
                took = time.perf_counter() - start
                after = _mod_bytes(mod)
                sizes = multi_llm.op_sizes(mod)
                rows.append((i + 1, tag, took, (after - before) / 1e6, after / 1e6,
                             sizes.get(tag, 0) / 1e6, multi_llm.op_budget(mod)))
                before = after
    rss = _responder_rss_mb()
    with tempfile.TemporaryDirectory(prefix="multi-gate-") as tmp:
        gate = multi_llm.CommandGate(Path(tmp), "GER", per_country=10_000, per_session=10_000)
        start = time.perf_counter()
        for i in range(200):
            gate.take("bench")
            gate.record(i, "bench")
        post_ms = (time.perf_counter() - start) / 200 * 1000
        gate.close()
        slots = multi_llm.ModelSlots(Path(tmp) / "slots", 3)
        start = time.perf_counter()
        for _ in range(200):
            with slots.hold("plan"):
                pass
        slot_ms = (time.perf_counter() - start) / 200 * 1000
    print("| countries | added | install s | mod grew MB | mod MB | its op files MB | over budget |")
    print("|---|---|---|---|---|---|---|")
    for n, tag, took, grew, total, own, over in rows:
        over_text = "; ".join(over) or "none"
        print(f"| {n} | {tag} | {took:.1f} | {grew:.2f} | {total:.2f} | {own:.2f} | {over_text} |")
    print()
    print(f"responder process floor (harness imported, no session): "
          f"{'n/a' if rss is None else f'{rss:.0f} MB'} RSS")
    print(f"command gate: {post_ms:.2f} ms per post (take + journal); model slot: {slot_ms:.2f} ms "
          "per background turn, uncontended")
    print(f"default model slots on this machine for 1..{len(tags)} countries: "
          + ", ".join(str(multi_llm.default_slots(n)) for n in range(1, len(tags) + 1)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
