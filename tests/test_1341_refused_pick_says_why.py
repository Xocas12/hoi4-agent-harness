"""#1341: V1-B, FRA and SOV change_law and ENG hire_advisor orders were refused by the game's
guard, rightly, and the model was told only "political power, or the order's own condition" and
"it takes effect at the next launch". The numbers below are the run's."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from hoi4_harness import baked, memchannel, picks, policy_effects
from hoi4_harness import politics_live as P
from hoi4_harness.modcontext import script as S

WAR = ["has_war_support", ">", "0.5"]


@pytest.fixture
def fra(monkeypatch):
    index = SimpleNamespace(name="stub")
    catalog = {("l", "war_economy"): picks.Pick("l", "war_economy", "economy", 150.0, "pp",
                                                {"available": WAR}, None),
               ("a", "louis_mountbatten"): picks.Pick("a", "louis_mountbatten", "high_command",
                                                      200.0, "pp", {}, "louis_mountbatten")}
    monkeypatch.setattr(picks, "catalog_by_id", lambda idx: catalog)
    monkeypatch.setattr(picks, "_index", lambda: index)
    monkeypatch.setattr(S, "readable", lambda blocks, limit=4: "war support over 50%")
    monkeypatch.setattr(policy_effects, "slot_capacity", lambda idx: {})
    monkeypatch.setattr(P, "_role_token", lambda tag, args: args["advisor_id"])
    picks._STATES.pop("FRA", None)
    probe = picks.probe_for("FRA")

    def feed(rows, pp):
        stamp = "[03:00:00][1939.8.30.12]: "
        for kind, ident, s in rows:
            probe.feed(picks.parse_line(f"{stamp}LLMB|v5|pick|tag=FRA|k={kind}|id={ident}|s={s}"))
        probe.feed(picks.parse_line(f"{stamp}LLMB|v5|pickend|tag=FRA|n={len(rows)}|full=1|pp={pp}|"
                                    "army=0|navy=0|air=0"))

    yield feed
    picks._STATES.pop("FRA", None)


def _refused(name, args):
    delivery = SimpleNamespace(tag="FRA", _plan=baked.Delivery._plan, session=None)
    ack = memchannel.Ack(seq=1, op=11, args=(33,), ok=2, wall_s=1.0, game_hours=1)
    return baked.Delivery._outcome(delivery, name, ack, {"name": name, "arguments": args})


def test_1341_a_refused_law_names_the_price_the_funds_and_what_it_needs(fra):
    fra([("l", "war_economy", 0)], 24.284)
    out, why, final = _refused("change_law", {"law": "war_economy"})
    assert final and out.guard
    assert "it costs 150 political power and you had 24.284" in why
    assert "greyed out; it needs war support over 50%" in why
    assert why in out.text and "next launch" not in out.text


def test_1341_a_refused_hire_of_someone_already_held_says_so(fra):
    fra([("a", "louis_mountbatten", 2)], 199.19)
    out, why, _final = _refused("hire_advisor", {"advisor_id": "louis_mountbatten"})
    assert why.startswith("FRA already has louis_mountbatten")
    assert "next launch" not in out.text


def test_1341_with_nothing_on_the_probe_the_general_reason_stands(fra):
    _out, why, _final = _refused("change_law", {"law": "war_economy"})
    assert why.startswith("the game's guard said no")
