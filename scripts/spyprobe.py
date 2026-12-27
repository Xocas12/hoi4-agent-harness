"""Run the intelligence orders, and the hold on the AI's spies, in a rig game through
spycmd.SpyRoute, for the #1073/#1074/#1075 rig checks: the same route the LLM's orders take (a save
asked for now, the screen's checks, the screen's command, what the next save shows).

    python scripts/spyprobe.py --pid N --pids <pids.json> --dll <dir>/llmb_cmd.dll ^
        --user-dir C:/dev/hoi4-rehearse/user --tag GER view
    python scripts/spyprobe.py ... hold 7200            (0 gives the spies back to the AI)
    python scripts/spyprobe.py ... save B0              (a save now, copied to B0.hoi4 beside it)
    python scripts/spyprobe.py ... order set_operative_mission operatives=7977,11428 ^
        mission=build_intel_network state=126
    python scripts/spyprobe.py compare <before.hoi4> <after.hoi4> --tag GER

``compare`` needs no game: it prints what changed between two saves in the spies of ``--tag`` and,
for contrast, of how many other countries. The layouts are posted as read (``unproven``): this is
the rig run that confirms them. Rig only: never the person's game.
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from hoi4_harness import cmdchannel  # noqa: E402

INSTALL = Path("C:/Program Files (x86)/Steam/steamapps/common/Hearts of Iron IV")
LISTS = {"operatives"}


def _value(key: str, text: str):
    if key in LISTS:
        return [int(x) for x in text.split(",")]
    try:
        return int(text, 0)
    except ValueError:
        return {"true": True, "false": False}.get(text.lower(), text)


def picture(scan, tag: str) -> dict:
    """What the hold protects, of one country in one save: who is employed and at what, the
    ciphers being worked on, the upgrades queued, the operations being prepared or run."""
    from hoi4_harness import espionage as E
    from hoi4_harness import spy_plan

    w = spy_plan.World(tag)
    spy_plan._agency(scan, w)                                   # noqa: SLF001 - a probe
    running, _finished = E.read_operations({"operations": scan.country(tag, "operations") or {}})
    return {"operatives": {o.id: f"{o.mission} {o.target} {o.state or ''}".strip()
                           for o in w.operatives.values()},
            "states": {o.id: o.status for o in w.operatives.values()},
            "ciphers": sorted(c.target for c in w.ciphers.values() if c.working),
            "in_use": sorted(c.target for c in w.ciphers.values() if c.in_use),
            "agency": [w.founded, w.founding],
            "upgrades": {"level": w.upgrades, "now": w.upgrading, "queue": list(w.queue)},
            "operations": {r["id"]: f"{r['operation']} {r.get('target')} "
                                    f"{r.get('status') or 'started'}" for r in running}}


def compare(before: Path, after: Path, tag: str) -> dict:
    from hoi4_harness.savescan import SaveScan

    old, new = (SaveScan(p.read_text(encoding="utf-8", errors="replace")) for p in (before, after))
    changed = {}
    for t in old.order():
        a, b = picture(old, t), picture(new, t)
        diff = {k: {"was": a[k], "is": b[k]} for k in a if a[k] != b[k]}
        if diff:
            changed[t] = diff
    others = {t: d for t, d in changed.items() if t != tag}
    return {"tag": tag, "changed": changed.get(tag, {}), "other_countries_changed": len(others),
            "others_with_new_missions": sum("operatives" in d for d in others.values())}


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--pid", type=int)
    ap.add_argument("--pids", type=Path)
    ap.add_argument("--dll", type=Path)
    ap.add_argument("--user-dir", type=Path)
    ap.add_argument("--tag", default="GER")
    ap.add_argument("--game-dir", type=Path, default=INSTALL)
    ap.add_argument("what", choices=("view", "hold", "save", "order", "compare"))
    ap.add_argument("rest", nargs="*")
    a = ap.parse_args(argv)
    if a.what == "compare":
        print(json.dumps(compare(Path(a.rest[0]), Path(a.rest[1]), a.tag), indent=1))
        return 0
    if not (a.pid and a.pids and a.dll and a.user_dir):
        ap.error(f"{a.what} needs --pid, --pids, --dll and --user-dir")

    from hoi4_harness import baked, prodcmd, spy_ops, spy_plan, spycmd

    autosave = a.user_dir / "save games" / "autosave.hoi4"
    channel = cmdchannel.connect(a.pid, pid_files=[a.pids], save=autosave, dll=a.dll.resolve())
    index = baked.offline_channel(a.game_dir, a.tag).index
    tags = prodcmd.tag_indexes(a.game_dir, [])
    said: list[str] = []
    route = spycmd.SpyRoute(a.tag, lambda order, rule=None: None, lambda: channel, autosave,
                            lambda: dict(tags), index, unproven=True, log=said.append)
    if a.what == "hold":
        seconds = int(a.rest[0]) if a.rest else spycmd.HOLD_S
        ack = channel.post_wait(cmdchannel.hold(spycmd.WHAT, tags[a.tag], seconds,
                                                allow_static=True), 10.0)
        print(json.dumps({"ok": bool(ack) and not ack.refused, "held_slots": getattr(ack, "held", None),
                          "skipped": getattr(ack, "skipped", None), "ack": getattr(ack, "line", "")}))
        return 0 if ack and not ack.refused else 1
    if a.what in ("view", "save"):
        text = route._save(channel)                             # noqa: SLF001 - a probe
        if a.what == "save":
            to = autosave.with_name(f"{a.rest[0]}.hoi4")
            if to.exists():
                raise SystemExit(f"{to} exists already")
            shutil.copy2(autosave, to)
            print(to)
            return 0
        w, b = spy_plan.world(text, a.tag), spy_ops.board(text, a.tag)
        print(json.dumps({"date": w.date, "founded": w.founded, "founding": w.founding,
                          "slots": [len(w.operatives), w.slots, w.slots_max],
                          "operatives": {o.id: f"{o.name}: {o.doing}" for o in w.operatives.values()},
                          "on_offer": {o.id: o.name for o in w.recruits.values()},
                          "upgrades": w.upgrades, "upgrading": w.upgrading, "queue": w.queue,
                          "ciphers": {c.target: ["working"] * c.working + ["broken"] * c.broken
                                      + ["in use"] * c.in_use for c in w.ciphers.values()},
                          "networks": w.networks, "strength": w.strength, "tokens":
                          {t: sorted(n) for t, n in b.tokens.items()},
                          "operations": {o.id: [o.text, list(o.slots), spy_ops.lacks(o, w, index)]
                                         for o in b.ops.values()}}, indent=1))
        return 0
    args = {k: _value(k, v) for k, v in (kv.split("=", 1) for kv in a.rest[1:])}
    got = route({"name": a.rest[0], "arguments": args})
    for line in said:
        print("log:", line)
    print(json.dumps({"ok": got.ok, "guard": got.guard, "pending": got.pending, "text": got.text}))
    return 0 if got.ok else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
