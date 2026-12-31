"""#1223: a launch-plan order that needs a save is tried again once one has been read, or the LLM is
told that it was dropped. V1-B: ENG's edit_template, the only template order in five years, was left
out at launch with "wait for an autosave", and nothing ever tried it again."""

from __future__ import annotations

from types import SimpleNamespace

from hoi4_harness import baked, designs, live_routes, plan_waiting, template_designer
from test_349_queue import Sess
from test_516_plan_readback import wired

EDIT = {"name": "edit_template", "arguments": {"template": "Infantry Division",
                                               "add_support": ["artillery", "anti_air"]}}
LAW = {"name": "change_law", "arguments": {"law": "limited_conscription"}}
RULE = {"id": "inf_artillery", "why": "guns", "do": [EDIT]}
UNITS = template_designer.UnitData({}, {}, {k: 5.0 for k in (*template_designer.COST_DEFINES,
                                                            *template_designer.GRID_DEFINES)})
CHANNEL = SimpleNamespace(index=SimpleNamespace(playset=SimpleNamespace(), _llmb_units=UNITS))


def launched(tmp_path, monkeypatch, rule, *, route):
    """A responder whose game was started with ``rule``, no save read yet; ``route``: whether
    set_template has its way into the game. Its orders land in ``r.given``."""
    monkeypatch.setattr(live_routes, "_COMMAND", {"set_template"} if route else set())
    r = wired(tmp_path, monkeypatch, Sess(ready=True))
    r.plan = {"rules": [dict(rule)]}
    plan_waiting.write(r.run_dir, [{"rule": rule["id"], "order": EDIT}])
    r.given, r.commits, saves = [], [], [None]
    r.delivery.command_routes["set_template"] = lambda order, rid=None: r.given.append((rid, order)) or \
        baked.Delivered("live", True, text="Infantry Division: saved, for 20 army experience")
    r._commit_plan = lambda plan: r.commits.append(plan) or setattr(r, "plan", plan) or []
    monkeypatch.setattr(designs, "own_save", lambda tag, ctx=None: saves[0])
    return r, saves


def test_1223_the_compile_keeps_an_order_that_only_lacks_a_save_apart(monkeypatch):
    monkeypatch.setattr(designs, "_SAVES", {})
    monkeypatch.setattr(template_designer, "load_units", lambda index: UNITS)
    done = baked.compile_plan({"rules": [RULE]}, "ENG", CHANNEL)
    assert done.waiting == [{"rule": "inf_artillery", "order": EDIT}]
    assert not any("inf_artillery" in r for r in done.refused), done.refused
    bad = {"name": "edit_template", "arguments": {"template": 'a"b'}}
    done = baked.compile_plan({"rules": [{"id": "bad", "do": [bad]}]}, "ENG", CHANNEL)
    assert done.waiting == [] and any("rule bad" in r for r in done.refused)


def test_1223_nothing_says_wait_for_an_autosave(monkeypatch):
    monkeypatch.setattr(designs, "_SAVES", {})
    monkeypatch.setattr(template_designer, "load_units", lambda index: UNITS)
    try:
        baked._order(CHANNEL, "ENG", EDIT)
    except baked.PlanError as exc:
        assert "none has been read yet" in str(exc) and "wait for" not in str(exc)
    else:
        raise AssertionError("compiled without a save")


def test_1223_the_order_goes_to_the_game_once_a_save_is_read(tmp_path, monkeypatch):
    r, saves = launched(tmp_path, monkeypatch, RULE, route=True)
    assert plan_waiting.settle(r) == [] and r.given == []       # no save yet: it waits
    assert plan_waiting.read(r.run_dir)
    saves[0] = object()
    r.waiting_tick().join(10)
    ((rid, order),) = r.given
    assert rid == "inf_artillery_late" and order == {"name": "set_template", "arguments": {
        "action": "edit", "template": "Infantry Division", "add_support": ["artillery", "anti_air"]}}
    assert any("for 20 army experience" in line for line in r._late_news)
    assert not any(EDIT in rule.get("do", []) for rule in r.plan["rules"])      # not again at a relaunch
    assert r.waiting_tick() is None and plan_waiting.settle(r) == [] and len(r.given) == 1


def test_1223_a_rule_with_a_condition_keeps_it_and_its_other_orders_stay(tmp_path, monkeypatch):
    rule = {**RULE, "when": {"after": "1937.1.1"}, "do": [LAW, EDIT]}
    r, saves = launched(tmp_path, monkeypatch, rule, route=True)
    saves[0] = object()
    plan_waiting.settle(r)
    assert r.given == []                                        # its condition is judged first
    held = r.live_rules.rules["inf_artillery_late"]
    assert held["when"] == {"after": "1937.1.1"} and held["do"][0]["name"] == "set_template"
    assert next(x for x in r.plan["rules"] if x["id"] == "inf_artillery")["do"] == [LAW]


def test_1223_without_a_live_route_the_llm_is_told_it_was_dropped(tmp_path, monkeypatch):
    r, saves = launched(tmp_path, monkeypatch, RULE, route=False)
    saves[0] = object()
    (said,) = plan_waiting.settle(r)
    assert "rule inf_artillery" in said and "was dropped" in said and "no save had been read" in said
    assert r.given == [] and r.plan["rules"] == [] and plan_waiting.read(r.run_dir) == []


def test_1223_the_note_reaches_the_chat(tmp_path, monkeypatch):
    r, _saves = launched(tmp_path, monkeypatch, RULE, route=False)
    r._late_news.append("The first save has been read. rule inf_artillery: was dropped")
    r.tick()
    assert any("rule inf_artillery" in str(n) for n in r.notes) and r._late_news == []


def test_1223_a_rule_the_llm_dropped_meanwhile_is_not_given(tmp_path, monkeypatch):
    r, saves = launched(tmp_path, monkeypatch, RULE, route=True)
    r.plan, saves[0] = {"rules": []}, object()
    assert plan_waiting.settle(r) == [] and r.given == []


def test_1223_it_waits_for_the_live_channel(tmp_path, monkeypatch):
    r, saves = launched(tmp_path, monkeypatch, RULE, route=True)
    saves[0], r.delivery.session.is_ready = object(), False
    assert plan_waiting.settle(r) == [] and plan_waiting.read(r.run_dir)
