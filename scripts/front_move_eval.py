"""What became of a run's front moves, from its saves (#540, docs/front-intent.md).

    python scripts/front_move_eval.py state --run-dir <the country's responder run folder> \\
        move state=452 to_state=447 divisions=15

    python scripts/front_move_eval.py report --tag ENG --game-dir <install> --run-dir <run> \\
        --save <before or at the intent> --save <about 1 game day later> --save <about 2 weeks> \\
        --label paired --json paired.json [--out paired.md]

    python scripts/front_move_eval.py compare paired.json unpaired.json [--out compare.md]

``report`` reads the intents of ``<run>/front_intents.json`` and the country's divisions in each
save, and prints per intent and per save: divisions at the source and at the destination, and of
the divisions the intent ordered how many arrived, are on the way, are back at the source or are
gone. ``compare`` puts two such reports side by side, moment by moment.

``state`` gives a running session's front desk one ``front_intent`` call without a model: it
appends a row to ``<run>/front-intent-probe.jsonl``, which that country's responder reads at its
next tick (responder.FRONT_PROBE_FILE), and prints the desk's answer. It is the rig's way to
state the same move in both arms of the pairing check.

``report`` and ``compare`` read only: the saves, the run folder's JSON and the game's map files.
Nothing here attaches to a game. A text save is needed (``save_as_binary=no``).
"""

from __future__ import annotations

import argparse
import json
import sys
import time
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from hoi4_harness import front_intent, world  # noqa: E402
from hoi4_harness.micro import move_eval  # noqa: E402


def read_save(path: Path, tag: str, layer) -> move_eval.Save:
    seen = world.read_world(path, tag, layer=layer)
    if tag not in seen.countries:
        raise SystemExit(f"{path.name} has no country {tag}")
    return move_eval.Save(path.name, seen.date, list(seen.countries[tag].divisions))


def state(run_dir: Path, args: dict, wait_s: float, *, out=print, sleep=time.sleep,
          clock=time.monotonic) -> int:
    """Append one front_intent call for the responder of ``run_dir`` and wait for its answer."""
    from hoi4_harness.responder import FRONT_PROBE_FILE, FRONT_PROBE_OUT

    front_intent.parse(args)                # a malformed call is refused here, before the file
    ident = uuid.uuid4().hex[:8]
    if not run_dir.is_dir():
        out(f"{run_dir} is not a folder: give the country's responder run folder "
            "(<session>/<tag in lower case>)")
        return 2
    with (run_dir / FRONT_PROBE_FILE).open("a", encoding="utf-8") as handle:
        handle.write(json.dumps({"id": ident, "front_intent": args}) + "\n")
    answers, end = run_dir / FRONT_PROBE_OUT, clock() + wait_s
    while True:
        if answers.is_file():
            for line in answers.read_text(encoding="utf-8").splitlines():
                try:
                    row = json.loads(line)
                except ValueError:
                    continue                # a line still being written
                if row.get("id") == ident:
                    out(row["text"])
                    return 0 if row.get("ok") else 1
        if clock() >= end:
            out(f"no answer within {wait_s:g}s: is a responder with the live channel running on "
                f"{run_dir}? The row stays in {FRONT_PROBE_FILE} and is read when one is.")
            return 2
        sleep(0.5)


def main(argv: list[str] | None = None, *, out=print, read=read_save, layer_for=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="verb", required=True)
    rep = sub.add_parser("report")
    rep.add_argument("--tag", required=True)
    rep.add_argument("--game-dir", type=Path, required=True)
    rep.add_argument("--run-dir", type=Path, required=True)
    rep.add_argument("--save", type=Path, action="append", required=True)
    rep.add_argument("--label", default="")
    rep.add_argument("--json", type=Path, help="write the report as JSON (compare reads it)")
    rep.add_argument("--out", type=Path, help="write the Markdown too")
    cmp = sub.add_parser("compare")
    cmp.add_argument("a", type=Path)
    cmp.add_argument("b", type=Path)
    cmp.add_argument("--out", type=Path)
    st = sub.add_parser("state")
    st.add_argument("--run-dir", type=Path, required=True)
    st.add_argument("--wait", type=float, default=60.0)
    st.add_argument("action")
    st.add_argument("rest", nargs="*", metavar="key=value")
    a = ap.parse_args(argv)
    if a.verb == "state":
        try:
            args = {"action": a.action, **{k: int(v) if v.lstrip("-").isdigit() else v
                                           for k, v in (kv.split("=", 1) for kv in a.rest)}}
            return state(a.run_dir, args, a.wait, out=out)
        except ValueError as exc:
            out(f"not a front_intent call: {exc}")
            return 1
    if a.verb == "compare":
        text = move_eval.render_compare(move_eval.compare(
            json.loads(a.a.read_text(encoding="utf-8")), json.loads(a.b.read_text(encoding="utf-8"))))
    else:
        if len(a.save) < 2:
            ap.error("give at least two saves: one at the intent, one later")
        if not (a.run_dir / front_intent.FILE).is_file():
            out(f"no {front_intent.FILE} in {a.run_dir}: that run stated no front intent")
            return 1
        tag = a.tag.upper()
        if layer_for is None:
            from hoi4_harness.identifiers import Playset
            from hoi4_harness.mapdata import MapLayer

            layer = MapLayer.load(Playset(a.game_dir))
        else:
            layer = layer_for(a.game_dir)
        book = front_intent.Book(a.run_dir)
        got = move_eval.report(book.intents, [read(p, tag, layer) for p in a.save], layer,
                               label=a.label)
        if a.json:
            a.json.write_text(json.dumps(got, indent=1), encoding="utf-8")
        text = move_eval.render(got)
    out(text)
    if a.out:
        a.out.write_text(text, encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
