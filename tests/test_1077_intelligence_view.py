"""#1077: the view shows a country that runs its agency by command what a player sees when choosing:
the operations it can prepare against a country and why not the others, what those in hand still
lack, where a network can start, and the upgrades it can queue. The split is made by the orders' own
checks, so nothing is offered that an order would refuse."""

from __future__ import annotations

import json

import pytest

from hoi4_harness import espionage, spy_view
from test_1075_intelligence_orders import ctx, index, op, remember  # noqa: F401

RUNNING = [{"kind": "operation_infiltrate", "id": 500, "done": 54, "started": False, "target": "ENG",
            "slots": [100, 0]}]


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    monkeypatch.setattr(spy_view, "_CACHE", {})
    monkeypatch.setattr(espionage, "_CACHE", {})


def look(index, ident=None, routed=True, **kw):  # noqa: F811
    if routed:
        espionage.ROUTED.add("GER")
    c = ctx(index, **kw)
    c.save_path = "a.hoi4"
    return espionage.view(c, ident)


def test_1077_operations_against_a_country_are_split_as_the_orders_would(index):  # noqa: F811
    out = look(index, "ENG")
    can = " | ".join(out["operations_you_can_prepare"])
    assert ("operation_infiltrate: 2 operative(s), network 40, 60 days, base risk 10%, "
            "base chance of a bonus result 25%, before traits, upgrades and advisors") in can
    assert "operation_heist" not in can and "operation_french" not in json.dumps(out)
    why = " | ".join(out["operations_not_yet"])
    assert "operation_steal: it needs token_army in ENG" in why
    assert "operation_contacts: no state of theirs has the active resistance" in why
    assert "operation_heist: you do not have the required network strength of 90" in why


def test_1077_networks_and_where_one_can_start(index):  # noqa: F811
    out = look(index, "ENG")
    assert out["network_by_state"] == ["2 STATE_2: 40"]
    assert out["network_strength_for_operations"] == 40
    assert out["network_can_start_in"] == ["2 STATE_2 (city worth 50)"]
    assert look(index, "SWE")["network_can_start_in"] == ["5 STATE_5 (city worth 3)"]
    assert "ally" in look(index, "ITA")["network_can_start_in"]


def test_1077_the_overview_shows_the_operations_in_hand_and_what_they_lack(index):  # noqa: F811
    out = look(index, running=RUNNING, queue=["upgrade_passive_defense"])
    mine, = out["your_operations"]
    assert mine["id"] == 500 and mine["crew"] == [{"id": 100, "name": "Anna"}, "empty slot"]
    assert "civilian factory work 54 of 60; 1 operative(s) not assigned" in mine["status"]
    assert "operations_in_progress" not in out and out["upgrade_queue"] == ["upgrade_passive_defense"]
    assert out["free_slots"] == 1 and out["operatives"][0]["id"] == 100


def test_1077_the_upgrades_that_can_be_queued(index):  # noqa: F811
    out = look(index, "upgrades")
    assert out["you_can_queue_now"] == ["upgrade_passive_defense"]     # the other is at its last level
    assert "run_agency" in out["note"]


def test_1077_one_operation_with_its_chances_and_the_missions_rules(index):  # noqa: F811
    one = look(index, "operation_infiltrate")
    assert one["risk_chance"] == "0.1" and one["bonus_result_chance"] == 0.25
    assert look(index, "operation_contacts")["aims_at"] == "state with active resistance"
    assert "city worth 15" in look(index, "missions")["missions"]["build_intel_network"]


def test_1077_without_the_route_the_view_is_as_it_was(index):  # noqa: F811
    out = look(index, routed=False, running=RUNNING)
    assert "your_operations" not in out and out["operations_in_progress"]
    assert "operations_you_can_prepare" not in look(index, "ENG", routed=False)
    assert "you_can_queue_now" not in look(index, "upgrades", routed=False)
