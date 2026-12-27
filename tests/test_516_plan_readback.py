"""#516: an order delivered live stays visible on its rule (when it went live and the game's ack),
is not compiled into the launch plan again, and the plan tool lists the orders in force and the
ones still waiting, flagging an order aimed at a state the country has since lost.

Rehearsal 8: the stored plan read ``production: why "Rifle stockpile empty..." -> convoy 5``; the
production targets that rule had set were gone from it, and the model re-sent west_clear 8 times."""

from __future__ import annotations

from hoi4_harness import baked, plan_readback, tools
from hoi4_harness.perception import Perception
from test_349_queue import Sess, delivery

RIFLES = {"name": "production_target", "arguments": {"equipment": "infantry_equipment", "factories": 6}}
AT = {"name": "production_target", "arguments": {"equipment": "anti_tank_equipment", "factories": 3}}
CONVOY = {"name": "production_target", "arguments": {"equipment": "convoy", "factories": 5}}
HOLD = {"name": "set_front_order", "arguments": {"state": "35", "order": "hold"}}


def wired(tmp_path, monkeypatch, sess, **kw):
    from test_baked_chat import World

    w = World(tmp_path, monkeypatch)
    r = w.responder("GER", live=sess)
    r.delivery = delivery(tmp_path / "run", sess, **kw)
    r.live = True
    r._wire_live()
    r._order_date = lambda: "1943.7.23"
    return r


def staged(rule):
    return type("H", (), {"changes": lambda self: {"rules": [rule], "drop": [], "say": []},
                          "refused": []})()


def test_516_orders_delivered_after_the_queue_settles_stay_visible_with_date_and_ack(tmp_path, monkeypatch):
    sess = Sess(ready=False)
    r = wired(tmp_path, monkeypatch, sess)
    rule = {"id": "production", "why": "Rifle stockpile empty and support gear badly short",
            "do": [RIFLES, AT, CONVOY]}
    r.apply(staged(rule), "test")
    sess.is_ready = True
    assert r.delivery.queue.step() and r.delivery.queue.step()      # rifles and AT land first
    r.apply_live_updates()
    (planned,) = r.plan["rules"]
    # the two that went live left ``do`` (a relaunch must not run them twice) ...
    assert [o["arguments"]["equipment"] for o in planned["do"]] == ["convoy"]
    # ... and are kept, with the date and the ack
    assert [d["arguments"]["equipment"] for d in planned["done"]] == ["infantry_equipment",
                                                                      "anti_tank_equipment"]
    assert all(d["at"] == "1943.7.23" and d["ack"] for d in planned["done"])
    assert r.delivery.queue.step()
    r.apply_live_updates()
    (planned,) = r.plan["rules"]
    assert planned["delivered"] == "live" and len(planned["done"]) == 3
    # the launch plan does not compile a delivered rule's orders again
    compiled = baked.compile_plan(r.plan, "GER", r.channel)
    assert "production" in compiled.live
    # the saved plan carries them too
    r._committer.flush(30)                  # the launch files are written off the turn (#595)
    assert len(baked.load(r.run_dir)["rules"][0]["done"]) == 3


def test_516_an_order_delivered_at_once_is_recorded_and_a_replaced_rule_keeps_it(tmp_path, monkeypatch):
    sess = Sess(ready=True)
    r = wired(tmp_path, monkeypatch, sess, start=True, quick_s=5.0)
    r.apply(staged({"id": "west_clear", "why": "hold the line, reserve at Berlin", "do": [HOLD]}), "t")
    (planned,) = r.plan["rules"]
    assert planned["delivered"] == "live" and planned["done"][0]["name"] == "set_front_order"
    # the model sends the rule again with another order: the hold is still in force in the game
    r.apply(staged({"id": "west_clear", "why": "air cover",
                    "do": [{"name": "air_mission", "arguments": {"mission": "interception",
                                                                 "region": 5, "level": "more"}}]}), "t")
    (planned,) = r.plan["rules"]
    assert [d["name"] for d in planned["done"]] == ["set_front_order", "air_mission"]
    r.delivery.close()


def test_516_a_later_order_on_the_same_target_replaces_the_older_entry():
    rule: dict = {"id": "p"}
    ok = type("R", (), {"channel": "live", "text": "production_target delivered live"})()
    plan_readback.record(rule, [AT], [ok], "1943.1.1")
    plan_readback.record(rule, [{**AT, "arguments": {**AT["arguments"], "factories": 8}}], [ok],
                         "1943.2.1")
    dropped = type("R", (), {"channel": "superseded", "text": "dropped"})()
    plan_readback.record(rule, [RIFLES], [dropped], "1943.2.2")       # never ran: not in force
    assert [(d["arguments"]["factories"], d["at"]) for d in rule["done"]] == [(8, "1943.2.1")]


def test_516_the_plan_tool_lists_orders_in_force_and_waiting_and_flags_a_lost_state():
    plan = {"rules": [
        {"id": "west_clear", "why": "hold the line behind, keep a reserve at Berlin",
         "delivered": "live", "do": [HOLD],
         "done": [{"name": "set_front_order", "arguments": {"state": "35", "order": "hold"},
                   "at": "1943.7.2", "ack": "set_front_order delivered live: the game ran it"},
                  {"name": "set_front_order", "arguments": {"state": "64", "order": "reserve"},
                   "at": "1943.7.2", "ack": "set_front_order delivered live: the game ran it"}]},
        {"id": "production", "why": "Rifle stockpile empty", "do": [CONVOY],
         "done": [{**RIFLES, "at": "1943.7.23", "ack": "production_target delivered live"}]},
    ]}
    host = tools.ToolHost("GER", lambda tag, p: {}, plan=plan)
    p = Perception(None, "GER")
    p.feed(["[x][1943.09.05.08]: LLMB|v5|ctl|state=35|to=HOL|from=GER|owner=HOL",
            "[x][1943.09.06.08]: LLMB|v5|ctl|state=64|to=GER|from=SOV|owner=GER"])
    host.controls_fn = p.controls
    text = host._plan({}).text
    lines = text.splitlines()
    west = lines.index(next(line for line in lines if line.startswith("- west_clear")))
    assert "why: hold the line behind" in lines[west]
    assert "in force: set_front_order state=35 order=hold (delivered 1943.7.2;" in lines[west + 1]
    assert "!! state 35 no longer yours" in lines[west + 1]
    assert "state=64" in lines[west + 2] and "!!" not in lines[west + 2]
    # a delivered rule's leftover ``do`` is not shown a second time as waiting
    assert sum("state=35" in line for line in lines) == 1
    assert "in force: production_target equipment=infantry_equipment factories=6 (delivered " \
        "1943.7.23" in text
    assert "in the plan: production_target equipment=convoy factories=5" in text
    # compact: one line per rule plus one per order
    assert len([line for line in lines if line.startswith(("- ", "    "))]) == 2 + 3 + 1


def test_516_an_order_replaced_from_another_rule_is_no_longer_in_force(tmp_path, monkeypatch):
    """Rehearsal 8: production, east_kit and rifles43 all set infantry_equipment targets."""
    sess = Sess(ready=True)
    r = wired(tmp_path, monkeypatch, sess, start=True, quick_s=5.0)
    try:
        r.apply(staged({"id": "production", "why": "rifles", "do": [RIFLES]}), "t")
        r.apply(staged({"id": "rifles43", "why": "more rifles",
                        "do": [{**RIFLES, "arguments": {**RIFLES["arguments"], "factories": 40}}]}), "t")
    finally:
        r.delivery.close()
    by_id = {rule["id"]: rule for rule in r.plan["rules"]}
    assert by_id["production"].get("done") == []
    assert by_id["rifles43"]["done"][0]["arguments"]["factories"] == 40
    text = tools.ToolHost("GER", lambda tag, p: {}, plan=r.plan)._plan({}).text
    assert text.count("in force: production_target equipment=infantry_equipment") == 1


def test_516_a_live_rule_that_fires_records_what_went_live_repeating_or_not(tmp_path, monkeypatch):
    r = wired(tmp_path, monkeypatch, Sess(ready=True))
    once = {"id": "once", "when": {"at_war": True}, "do": [AT, CONVOY], "live": True}
    weekly = {"id": "weekly", "when": {"at_war": True}, "every_weeks": 4, "do": [HOLD], "live": True}
    r.plan = {**r.plan, "rules": [once, weekly]}
    live = baked.Delivered("live", True, text="delivered live: the game ran it")
    fell = baked.Delivered("plan", False, text="into the plan")
    r._live_updates.append(("fired", "once", once, [live, fell]))
    r._live_updates.append(("fired", "weekly", weekly, [live]))
    r.apply_live_updates()
    by_id = {rule["id"]: rule for rule in r.plan["rules"]}
    assert [d["arguments"]["equipment"] for d in by_id["once"]["done"]] == ["anti_tank_equipment"]
    assert [o["arguments"]["equipment"] for o in by_id["once"]["do"]] == ["convoy"]
    assert by_id["weekly"]["done"][0]["name"] == "set_front_order"
    assert by_id["weekly"]["do"] == [HOLD]                 # a repeating rule keeps its orders


def test_516_a_newer_focus_path_replaces_the_older_one_in_force():
    """Rehearsal 9: own_path listed three set_focus_path orders as in force, two of them replaced
    (a new path clears the earlier one in the game, #439 live)."""
    ok = type("R", (), {"channel": "live", "text": "set_focus_path delivered live"})()
    rule: dict = {"id": "own_path"}
    for i, path in enumerate((["GER_a", "GER_b"], ["GER_c"], ["GER_d", "GER_e"])):
        plan_readback.record(rule, [{"name": "set_focus_path", "arguments": {"focuses": path}}], [ok],
                             f"1940.{i + 1}.1")
    assert [d["arguments"]["focuses"] for d in rule["done"]] == [["GER_d", "GER_e"]]
    # and across rules: a path set by another rule later replaces this one
    other: dict = {"id": "late", "done": []}
    plan_readback.record(other, [{"name": "set_focus_path", "arguments": {"goal": "GER_x"}}], [ok],
                         "1940.5.1")
    other["done"][0]["ts"] = rule["done"][0]["ts"] + 1
    plan_readback.dedupe([rule, other])
    assert rule["done"] == [] and len(other["done"]) == 1
    text = tools.ToolHost("GER", lambda tag, p: {}, plan={"rules": [rule, other]})._plan({}).text
    assert text.count("in force: set_focus_path") == 1


def test_516_other_orders_on_different_targets_still_stand_side_by_side():
    ok = type("R", (), {"channel": "live", "text": "ok"})()
    rule: dict = {"id": "p"}
    plan_readback.record(rule, [AT, RIFLES], [ok, ok], "1943.1.1")
    assert len(rule["done"]) == 2
