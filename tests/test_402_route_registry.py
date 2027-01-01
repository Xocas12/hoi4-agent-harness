"""#402 (parity audit wave 0a): the live routes are derived from the ops mb_ops installs, and the
domain modules register themselves by defining LIVE_OPS, so a per-domain PR edits neither
live_routes.py nor mb_ops.py."""

from __future__ import annotations

import json
import sys
import types
from pathlib import Path

import pytest

from hoi4_harness import live_routes, mb_ops, projectcmd, spycmd, tools

SNAPSHOT = Path(__file__).parent / "fixtures" / "live_routes_6f63bb5.json"


def fake_body(tag, order):
    return "", 0.0


@pytest.fixture
def fresh_routes():
    live_routes.refresh()
    yield
    live_routes.refresh()


def test_402_every_route_and_op_number_matches_origin_main(fresh_routes, monkeypatch):
    # #1164: the office ops exist only with a bound playset that has idea offices; an index an
    # earlier test left bound (a fixture mod with designer slots) must not decide this table
    from hoi4_harness import politics_live

    monkeypatch.setattr(politics_live, "_index", lambda: None)
    snap = json.loads(SNAPSHOT.read_text(encoding="utf-8"))
    kinds = sorted(set(tools.kinds(include_refused=True)) | {"agency_branch", "x"})
    now = {}
    for kind in kinds:
        found = live_routes.route(kind)
        now[kind] = [type(found).__name__, getattr(found, "op", None) or getattr(found, "reason", None)]
    # #428 (wave 3b) adds op surface_ops.surface after the snapshot and two plan kinds, press and
    # click_gui_button; with its install wired (baked.install_live_for) the op carries those two
    # and take_decision live
    expected = {**snap["routes"], **{k: ["Live", "surface_ops.surface"]
                                     for k in ("press", "click_gui_button", "take_decision")},
                # #437 (wave 2c): steer_patch's want op carries answer_events live
                "answer_events": ["Live", "steer_patch.want"]}
    # #440 (wave 2d): peace_aims is live through peace.aims
    expected["peace_aims"] = ["Live", "peace.aims"]
    # parity 2b (#439): the focus path goes live as steer_patch wants (focus_steer.deliver_live)
    expected["set_focus_path"] = ["Live", "steer_patch.want"]
    # #459: release_subject is no plan order any more (no 1.20 button frees a subject)
    expected.pop("release_subject", None)
    # #641: doctrine weights are steered through the same want op
    expected["steer_doctrine"] = ["Live", "steer_patch.want"]
    # #1023: the raid orders have no mailbox op; only the command DLL's raid route carries them
    expected.update({k: ["Hidden", live_routes.HIDDEN[k].reason]
                     for k in ("plan_raid", "launch_raid", "cancel_raid", "answer_request", "send_request",
                               "set_research", "set_raid_risk", "set_raid_auto_launch")})
    # #1020: carried only by the command DLL's project route, never by a mailbox op
    expected.update({k: ["Hidden", live_routes.HIDDEN[k].reason] for k in projectcmd.ORDERS})
    # #1084: so do the air and navy orders (the command DLL's air and navy route)
    expected.update({k: ["Hidden", live_routes.HIDDEN[k].reason]
                     for k in ("wing_order", "fleet_order")})
    # #1233: a list order for the command DLL's template route
    expected["set_template"] = ["Hidden", live_routes.HIDDEN["set_template"].reason]
    # #1244: a deal by hand, carried only by the command DLL's trade route
    expected["trade_resource"] = ["Hidden", live_routes.HIDDEN["trade_resource"].reason]
    # #1075: carried only by the command DLL's intelligence route
    expected.update({k: ["Hidden", live_routes.HIDDEN[k].reason] for k in spycmd.ORDERS})
    # #1164: a mod's idea-held offices; a vanilla playset has none, so the ops stay plan-only
    expected.update({k: ["Hidden", "no live route yet"]
                     for k in ("set_idea_slot", "clear_idea_slot", "check_office_slot")})
    # #1348: the production screen's line commands, only the command DLL's line route
    expected.update({k: ["Hidden", live_routes.HIDDEN[k].reason]
                     for k in ("set_line_factories", "move_line", "close_line")})
    # #1551: a new live op, an officer corps spirit taken as set_doctrine takes a doctrine
    expected["take_spirit"] = ["Live", "politics_live.take_spirit"]
    assert now == expected
    # Modules added after the snapshot (surface_ops 3b, steer_patch 2a, ...) take numbers in
    # (module, name) order: every op that existed keeps its place in the order, and those that
    # sort before the first new module keep their number.
    old = {name.split(".")[0] for _n, name in snap["ops"] if "." in name}
    ops = [[op.op, op.name] for op in mb_ops.all_ops(fake_body)]
    kept = [o for o in ops if "." not in o[1] or o[1].split(".")[0] in old]
    assert [o[1] for o in kept] == [o[1] for o in snap["ops"]]
    new = sorted({o[1].split(".")[0] for o in ops if "." in o[1]} - old)
    first_new = new[0] if new else "~"
    assert [o for o in kept if "." not in o[1] or o[1].split(".")[0] < first_new] == \
        [o for o in snap["ops"] if "." not in o[1] or o[1].split(".")[0] < first_new]
    numbers = [o[0] for o in ops]
    assert numbers == sorted(numbers) and len(set(numbers)) == len(numbers)


def test_402_the_live_entries_come_from_the_ops_not_a_hand_list(fresh_routes):
    assert not any(isinstance(v, live_routes.Live) for v in live_routes.HIDDEN.values())
    derived = live_routes.live_ops_routes(mb_ops.all_ops())
    assert derived["steer_market"] == live_routes.Live("steer")
    assert derived["steer_production"] == live_routes.Live("steer")     # op 16, not v1 op 12
    assert "steer_air" not in derived
    assert derived["recruit_operative"] == live_routes.Live("espionage.recruit_operative")
    assert live_routes.ROUTES == live_routes.routes()


def test_402_domain_modules_are_discovered_from_live_ops(tmp_path):
    # The wave-0 modules, plus whatever later waves add (each defines LIVE_OPS; sorted).
    found = mb_ops.domain_modules()
    assert {"air_navy", "espionage", "faction_detail", "front_orders", "mio", "politics_live",
            "projects_raids", "diplo_live", "steer_patch", "surface_ops",
            "surface_probe"} <= set(found) and list(found) == sorted(found)
    assert mb_ops.DOMAIN_MODULES == mb_ops.domain_modules()
    (tmp_path / "zz_new.py").write_text("X = 1\nLIVE_OPS = []\n", encoding="utf-8")
    (tmp_path / "zz_typed.py").write_text("LIVE_OPS: list = []\n", encoding="utf-8")
    (tmp_path / "zz_not.py").write_text("def f():\n    LIVE_OPS = []\n# LIVE_OPS = x\n",
                                        encoding="utf-8")
    assert mb_ops.scan_domain_modules(tmp_path) == ("zz_new", "zz_typed")


def test_402_a_new_module_with_live_ops_makes_its_kind_live_untouched(monkeypatch, fresh_routes):
    name = "zz_wave0a_fake"
    module = types.ModuleType(f"hoi4_harness.{name}")
    module.LIVE_OPS = [mb_ops.LiveOp("zz_op", {"level": {"type": "string", "enum": ["a", "b"]}},
                                     lambda tag, args: "log = x", order="zz_new_kind")]
    monkeypatch.setitem(sys.modules, f"hoi4_harness.{name}", module)
    monkeypatch.setattr(mb_ops, "_DOMAIN_CACHE", [(*mb_ops.domain_modules(), name)])
    assert live_routes.route("zz_new_kind") == live_routes.Live(f"{name}.zz_op")
    assert live_routes.is_live("zz_new_kind")
    # a kind in the hand list goes live the same way: the derived route wins
    module.LIVE_OPS.append(mb_ops.LiveOp("zz_adv", {"level": {"type": "string", "enum": ["a"]}},
                                         lambda tag, args: "log = y", order="design_equipment"))
    live_routes.refresh()
    assert live_routes.route("design_equipment") == live_routes.Live(f"{name}.zz_adv")
    # and mb_ops.order_to_op follows it
    op, _args = mb_ops.order_to_op({"name": "design_equipment", "arguments": {"level": "a"}})
    assert op == f"{name}.zz_adv"


def test_402_two_ops_claiming_one_kind_raise():
    a = mb_ops.LiveOp("a", (), order="steer_market")
    b = mb_ops.LiveOp("b", (), routes=("steer_market",))
    with pytest.raises(live_routes.RouteConflict):
        live_routes.live_ops_routes([a, b])
    assert live_routes.live_ops_routes([a, mb_ops.LiveOp("c", (), order="x", routes=())]) == {
        "steer_market": live_routes.Live("a")}


def test_402_threads_wait_for_the_first_build_instead_of_seeing_hidden(monkeypatch, fresh_routes):
    import threading
    import time

    real = mb_ops.all_ops
    started = threading.Event()

    def slow(*a, **k):
        started.set()
        time.sleep(0.3)
        return real(*a, **k)

    monkeypatch.setattr(mb_ops, "all_ops", slow)
    builder = threading.Thread(target=live_routes.routes)
    builder.start()
    assert started.wait(5)
    assert live_routes.route("steer_research") == live_routes.Live("research")
    builder.join()
