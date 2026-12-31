"""#1180 and #1176: the live route table follows the bound playset, and every op name the harness
posts by name is one an install has.

#1180: a table built before the playset is bound kept a mod's lazy ops (offices, #1164) "no
live route yet" for the whole game. #1176: the responder posted the forced surface probe as
"surface_probe", and an install names it "surface_probe.surface_probe", so it never reached
the game.
"""

from __future__ import annotations

import re
from pathlib import Path
from types import SimpleNamespace

from hoi4_harness import air_navy, live_routes, mb_ops, steer_patch
from hoi4_harness.identifiers import Mod, Playset

ROOT = Path(__file__).resolve().parent.parent
FIX = ROOT / "tests" / "fixtures"
SRC = ROOT / "src" / "hoi4_harness"
OFFICES = ("set_idea_slot", "clear_idea_slot", "check_office_slot")
ALWAYS = ("add_faction_goal", "set_faction_rule", "unlock_mio_trait", "attach_mio_policy",
          "prefer_special_project")


def test_1180_route_before_binding_then_the_playset_kinds_are_live():
    before = air_navy._LIVE_INDEX[0]
    live_routes.refresh()
    try:
        air_navy.bind_index(None)
        for kind in OFFICES:
            assert isinstance(live_routes.route(kind), live_routes.Hidden), kind
        index = SimpleNamespace(playset=Playset(FIX / "kx_playset" / "game",
                                                [Mod.load(FIX / "office_mod")]), tags=())
        air_navy.bind_index(index)          # what install_live and GameSight.build do
        for kind in OFFICES + ALWAYS:
            assert isinstance(live_routes.route(kind), live_routes.Live), kind
        air_navy.bind_index(None)           # unbound again: back to the vanilla table
        assert isinstance(live_routes.route("set_idea_slot"), live_routes.Hidden)
        for kind in ALWAYS:
            assert isinstance(live_routes.route(kind), live_routes.Live), kind
    finally:
        air_navy.bind_index(before)
        live_routes.refresh()


def test_1180_the_table_is_built_once_while_nothing_changes(monkeypatch):
    live_routes.refresh()
    calls = []
    real = mb_ops.all_ops
    monkeypatch.setattr(mb_ops, "all_ops", lambda *a, **k: calls.append(1) or real(*a, **k))
    try:
        for _ in range(3):
            live_routes.route("change_law")
        assert len(calls) == 1
    finally:
        live_routes.refresh()


def _posted_names() -> dict[str, str]:
    """``{op name: where}`` for every op the harness posts by a literal name or a named constant."""
    out: dict[str, str] = {}
    literal = re.compile(r"\.(?:probe|put_probe)\(\s*\"([A-Za-z_.]+)\"|"
                         r"session\.post\(\s*[^,()]+,\s*\"([A-Za-z_.]+)\"")
    for path in sorted(SRC.glob("*.py")):
        for i, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            for m in literal.finditer(line):
                out[m.group(1) or m.group(2)] = f"{path.name}:{i}"
    from hoi4_harness import responder, surface_probe

    for name in responder.PROBE_OPS:
        out[name] = "responder.PROBE_OPS"
    for const in ("OP_NAME", "PICK_OP_NAME", "ROWS_OP_NAME"):
        out[getattr(steer_patch, const)] = f"steer_patch.{const}"
    out[surface_probe.OP] = "surface_probe.OP"
    from hoi4_harness import picks

    out[picks.FULL_OP] = "picks.FULL_OP"
    return out


def test_1176_every_op_the_harness_posts_by_name_is_installed():
    installed = mb_ops.op_table(mb_ops.all_ops())
    posted = _posted_names()
    assert {"cond", "plan_off", "surface_probe.surface_probe"} <= set(posted)
    missing = {name: where for name, where in posted.items() if name not in installed}
    assert missing == {}
    for name in posted:
        spec = installed[name]
        if not spec["args"]:
            mb_ops.encode_installed(name, {}, mb_ops.Tables(), installed)
