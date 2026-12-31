"""Change a division template in a rig game by the LLM's own route (#1233): the rig check of
docs/template-commands.md. Every call is a new process, so a debt left open by one is what a
restarted responder finds.

    python scripts/templateprobe.py --pid N --pids <pids.json> --dll <dir>/llmb_cmd.dll ^
        --user-dir C:/dev/hoi4-rehearse/user --mod-dir <its llm_bridge> ^
        --run <folder> --tag GER show
    python scripts/templateprobe.py ... order ^
        "{\\"action\\": \\"copy\\", \\"template\\": \\"X\\", \\"name\\": \\"Y\\"}"
    python scripts/templateprobe.py ... --leave owed order "..."     (paid by the next ``settle``)
    python scripts/templateprobe.py ... settle

``show`` prints, from a save asked for now, the army experience, the last order paid and every
template with its battalions and the divisions and training lines that use it; the same goes to
``<run>/show-<n>.json``. ``--seat`` is for the country the person's seat holds, which has no mailbox:
the game takes the full price there, and an order that leaves a debt says so. Posts layouts only read
from the executable (``unproven``). The country's responder must not run. Rig only: never the
person's game.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

INSTALL = Path("C:/Program Files (x86)/Steam/steamapps/common/Hearts of Iron IV")


def show(text: str, tag: str) -> dict:
    from hoi4_harness import designs, tech_view, templatecmd
    from hoi4_harness import template_designer as T

    used = templatecmd.in_use(text, tag)
    rows = []
    for t in T.read_templates(text, tag):
        divisions, lines = used.get(t.ident[1], (0, 0))
        rows.append({"id": t.ident[1], "name": t.name, "shape": T._shape(t),            # noqa: SLF001
                     "divisions": divisions, "training": lines,
                     **({"regimental": [f"{k} (column {x + 1})" for k, x, _y in t.regimental]}
                        if t.regimental else {}),
                     **{k: True for k in ("locked", "obsolete") if getattr(t, k)}})
    return {"date": tech_view.save_date(text), "army_xp": designs.read_own(text, tag).xp.get("army"),
            "last_paid": templatecmd.paid_in(text, tag), "templates": rows}


def charge_for(args, link) -> object:
    """The route's ``charge``: over the mailbox, held back (``--leave``) or, at the person's seat,
    only when there is nothing to collect."""
    from hoi4_harness import baked, templatecmd

    if args.seat:
        return lambda order, centi: "paid" if not centi else f"{centi / 100:g} owed and no mailbox here"
    real = templatecmd.charger(baked.Delivery(args.tag, lambda: link.session, enabled=True,
                                              run_dir=args.run), args.tag)
    if args.leave:
        return lambda order, centi: real(0, 0) if order == 0 else "held back by the probe"
    return real


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--pid", type=int, required=True)
    ap.add_argument("--pids", type=Path, required=True)
    ap.add_argument("--dll", type=Path, required=True)
    ap.add_argument("--user-dir", type=Path, required=True)
    ap.add_argument("--mod-dir", type=Path, help="the llm_bridge the game runs (not with --seat)")
    ap.add_argument("--run", type=Path, required=True, help="keeps the debts and what show printed")
    ap.add_argument("--tag", required=True, type=str.upper)
    ap.add_argument("--game-dir", type=Path, default=INSTALL)
    ap.add_argument("--mod", type=Path, action="append", default=[], help="a playset mod's folder")
    ap.add_argument("--seat", action="store_true")
    ap.add_argument("--leave", choices=("posted", "owed"),
                    help="stop once the command is posted, or once what is owed is known")
    ap.add_argument("what", choices=("show", "order", "settle"))
    ap.add_argument("arguments", nargs="?", help="set_template's arguments, as JSON")
    a = ap.parse_args(argv)
    if (a.what == "order") != bool(a.arguments):
        ap.error("order, and only order, needs the arguments as JSON")
    needs_box = a.what != "show" and not a.seat
    if needs_box and a.mod_dir is None:
        ap.error("--mod-dir is needed to collect the price")

    from hoi4_harness import cmdchannel, prodcmd, templatecmd
    from hoi4_harness.identifiers import IdentifierIndex, Playset
    from hoi4_harness.responder import LiveLink

    def say(line: str) -> None:
        print("log:", line, flush=True)

    a.run.mkdir(parents=True, exist_ok=True)
    autosave = a.user_dir / "save games" / "autosave.hoi4"
    channel = cmdchannel.connect(a.pid, pid_files=[a.pids], save=autosave, dll=a.dll.resolve())
    tags = prodcmd.tag_indexes(a.game_dir, a.mod)
    link = None
    if needs_box:
        link = LiveLink(a.tag, pid_files=[a.pids], save_dir=a.user_dir / "save games",
                        game_log=a.user_dir / "logs" / "game.log", mod_dir=a.mod_dir, run_dir=a.run,
                        log=say).start()
    try:
        index = IdentifierIndex.build(Playset.from_paths(a.game_dir, a.mod))
        route = templatecmd.TemplateRoute(
            a.tag, lambda: channel, autosave, lambda: tags, index, charge_for(a, link), a.run,
            unproven=True, log=say, **({"apply_s": 0.0} if a.leave == "posted" else {}))
        deadline = time.monotonic() + 180
        while needs_box and (why := route.charge(0, 0)) != "paid":
            if time.monotonic() > deadline:
                print(json.dumps({"ok": False, "text": why}))
                return 1
            time.sleep(1)
        if a.what == "show":
            got = show(route._save(channel), a.tag)                                    # noqa: SLF001
            out = a.run / f"show-{len(list(a.run.glob('show-*.json'))) + 1}.json"
            out.write_text(json.dumps(got, indent=1, ensure_ascii=False), encoding="utf-8")
            print(json.dumps(got, indent=1))
            return 0
        if a.what == "settle":
            why = route.settle(channel, wait_s=8.0)
            print(json.dumps({"ok": not why, "text": why or "nothing is owed"}))
            return 0 if not why else 1
        got = route({"name": templatecmd.ORDER, "arguments": json.loads(a.arguments)})
        print(json.dumps({"ok": got.ok, "text": got.text}))
        return 0 if got.ok else 1
    finally:
        if link is not None:
            link.stop()


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
