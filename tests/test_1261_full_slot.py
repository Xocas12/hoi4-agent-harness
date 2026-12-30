"""#1261: V1-B, GER's plan sent hire_advisor GER_viktor_schutze about 50 times in 1941 while its
high_command slot held 3 of 3 (Brauchitsch, Halder and Keitel here stand for the three holders).
Each refusal read "political power, or the order's own condition", and the rule fired again.

Now a hire refused while the probe shows its slot full is named as such (the slot, its seats,
who holds them), a live rule with that hire waits until a seat frees up or the model gives the
rule again, and the picks view prints the seats of each slot near its top."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from hoi4_harness import baked, live_rules, memchannel, picks, plan_readback, policy_effects
from hoi4_harness import politics_live as P
from hoi4_harness import savescan as SC
from hoi4_harness.responder import Responder

HOLDERS = ("GER_walther_von_brauchitsch", "GER_franz_halder", "GER_wilhelm_keitel")
SCHUTZE = "GER_viktor_schutze"
ORDER = {"name": "hire_advisor", "arguments": {"advisor_id": SCHUTZE}}


@pytest.fixture
def ger(monkeypatch):
    """GER's probe after one full run: the three holders held (s=2), Schutze takeable (s=1);
    the high_command slot holds 3, the political slot 3 (one held). No install: the catalog,
    the slot counts and the names are stubbed."""
    index = SimpleNamespace(name="stub")
    catalog = {("a", c): picks.Pick("a", c, "high_command", 100.0, "pp", {}, c)
               for c in (*HOLDERS, SCHUTZE)}
    catalog[("a", "GER_franz_seldte")] = picks.Pick("a", "GER_franz_seldte", "political_advisor",
                                                    150.0, "pp", {}, "GER_franz_seldte")
    monkeypatch.setattr(picks, "catalog_by_id", lambda idx: catalog if idx is index else {})
    monkeypatch.setattr(picks, "_index", lambda: index)
    monkeypatch.setattr(policy_effects, "slot_capacity",
                        lambda idx: {"high_command": 3, "political_advisor": 3})
    monkeypatch.setattr(SC, "name_of", lambda idx, key, fallback=None: key.split("_", 1)[1])
    monkeypatch.setattr(P, "_role_token", lambda tag, args: args["advisor_id"])
    picks._STATES.pop("GER", None)
    probe = picks.probe_for("GER")
    stamp = "[03:00:00][1941.3.4.12]: "
    rows = [(c, 2) for c in HOLDERS] + [(SCHUTZE, 1), ("GER_franz_seldte", 2)]
    for ident, s in rows:
        probe.feed(picks.parse_line(f"{stamp}LLMB|v5|pick|tag=GER|k=a|id={ident}|s={s}"))
    probe.feed(picks.parse_line(f"{stamp}LLMB|v5|pickend|tag=GER|n={len(rows)}|full=1|pp=500|"
                                "army=0|navy=0|air=0"))
    assert probe.runs
    yield SimpleNamespace(index=index, probe=probe)
    picks._STATES.pop("GER", None)


def _free_one(ger):
    """Keitel is fired: his row reads s=1 on the next run."""
    stamp = "[03:00:00][1941.8.30.12]: "
    ger.probe.feed(picks.parse_line(f"{stamp}LLMB|v5|pick|tag=GER|k=a|id=GER_wilhelm_keitel|s=1"))
    ger.probe.feed(picks.parse_line(f"{stamp}LLMB|v5|pickend|tag=GER|n=1|full=0|pp=500|"
                                    "army=0|navy=0|air=0"))


def test_1261_the_picks_view_prints_the_seats_of_each_slot_near_its_top(ger, monkeypatch):
    monkeypatch.setattr(SC, "cached", lambda idx, name, build: {} if name == "spirit_ideas"
                        else build(idx))
    monkeypatch.setattr(picks, "_advisor_traits", lambda index, groups: None)
    monkeypatch.setattr(picks, "_office_checks", lambda index, me, groups, probe: None)
    out = picks.view(ger.index, "GER", None)
    assert out["seats"] == {
        "high_command": "3 of 3 taken, 0 free: franz_halder, walther_von_brauchitsch, wilhelm_keitel",
        "political_advisor": "1 of 3 taken, 2 free: franz_seldte"}
    keys = list(out)
    assert keys.index("seats") < keys.index("advisors") and keys.index("seats") <= 4


def test_1261_a_hire_refused_into_a_full_slot_says_so_and_names_who_holds_it(ger):
    delivery = SimpleNamespace(tag="GER", _plan=baked.Delivery._plan, session=None)
    ack = memchannel.Ack(seq=1, op=130, args=(1414,), ok=2, wall_s=1.0, game_hours=1)
    out, why, final = baked.Delivery._outcome(delivery, "hire_advisor", ack, ORDER)
    assert final and out.guard
    assert why.startswith("the high_command slot is full: 3 of 3 seats taken, by "
                          "franz_halder, walther_von_brauchitsch, wilhelm_keitel")
    assert why in out.text and "political power" not in why
    assert picks.seat_of(out.text) == "high_command"
    # with a free seat the guard said no for something else: the general reason stands
    _free_one(ger)
    _out, why, _final = baked.Delivery._outcome(delivery, "hire_advisor", ack, ORDER)
    assert why.startswith("the game's guard said no")


def _rig(ger, tmp_path):
    sent: list[dict] = []
    rules = live_rules.LiveRules("GER", tmp_path, fire=sent.append, probe=lambda item, rid: None)
    rules.seat_free = lambda slot: picks.seat_free("GER", slot)
    rule = {"id": "schutze_mar41", "when": {"always": True}, "do": [dict(ORDER)]}
    rules.add(rule)
    resp = SimpleNamespace(live_rules=rules, mark=lambda *a, **k: None)
    return sent, rules, rule, resp


def _refused(ger, resp, rule, facts):
    why = baked.Delivery._plan("hire_advisor", picks.full_slot_refusal("GER", ORDER["arguments"])).text
    retry = Responder._refused(resp, rule, "schutze_mar41", [dict(ORDER)], why, "1941-03-04", facts)
    Responder._rearm(resp, "schutze_mar41", retry)


def test_1261_a_rule_whose_hire_hit_a_full_slot_waits_for_a_seat(ger, tmp_path):
    sent, rules, rule, resp = _rig(ger, tmp_path)
    rules.facts["hour"] = 0
    assert rules.tick() == ["schutze_mar41"] and len(sent) == 1
    facts: list[str] = []
    _refused(ger, resp, rule, facts)
    assert len(facts) == 1 and "the high_command slot is full" in facts[0]
    assert "wilhelm_keitel" in facts[0] and "until one frees up" in facts[0]
    # V1-B: March to August 1941, a tick each game hour; nothing more is sent while it is full
    for hour in range(1, 180 * 24, 6):
        rules.facts["hour"] = hour
        rules.tick()
    assert len(sent) == 1
    entry = rule["refused"][0]
    assert entry["waits"] and not entry.get("held") and rule["do"] == [ORDER]
    assert "Waiting for a free seat" in plan_readback.held_text([rule])
    # a seat frees up: the rule goes once more
    _free_one(ger)
    rules.facts["hour"] = 180 * 24
    assert rules.tick() == ["schutze_mar41"] and len(sent) == 2


def test_1261_the_model_changing_the_rule_sends_it_again(ger, tmp_path):
    sent, rules, rule, resp = _rig(ger, tmp_path)
    rules.facts["hour"] = 0
    rules.tick()
    _refused(ger, resp, rule, [])
    rules.facts["hour"] = 100
    assert rules.tick() == [] and len(sent) == 1
    rules.add({**rule, "when": {"always": True}})
    assert rules.tick() == ["schutze_mar41"] and len(sent) == 2


def test_1261_any_other_refusal_keeps_the_two_tries_rule(ger, tmp_path):
    """#1172 is unchanged for a reason that is not a full slot."""
    _sent, rules, rule, resp = _rig(ger, tmp_path)
    facts: list[str] = []
    why = "hire_advisor goes into the plan (the game's guard said no (political power, or ...))"
    assert Responder._refused(resp, rule, "schutze_mar41", [dict(ORDER)], why, "d1", facts) == [ORDER]
    assert Responder._refused(resp, rule, "schutze_mar41", [dict(ORDER)], why, "d2", facts) == []
    assert rule["refused"][0]["held"] and "wait_seat" not in rules.state.get("schutze_mar41", {})
