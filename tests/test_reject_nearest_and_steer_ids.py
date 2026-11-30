"""Live 11-29/30 bench: a wrong law id got suggestions that missed the law meant, and the model
sent steer_production / steer_army without the id seven times. The nearest-id hint now ranks
shared words first, and the id descriptions say when the id is required."""

from __future__ import annotations

from hoi4_harness.actions.catalog import ACTIONS
from hoi4_harness.identifiers import _nearest

LAWS = ["civilian_economy", "low_economic_mobilisation", "partial_economic_mobilisation",
        "war_economy", "tot_economic_mobilisation", "autarkic_economy", "totaler_krieg_economy",
        "volunteer_only", "limited_conscription"]


def test_the_law_meant_is_first():
    near = _nearest("partial_mobilization_economy", LAWS)
    assert near[0] == "partial_economic_mobilisation"
    assert len(near) <= 5


def test_plain_misspellings_still_match():
    assert _nearest("war_econmy", LAWS)[0] == "war_economy"


def test_nothing_close_gives_nothing():
    assert _nearest("zzz", LAWS) == []


def _spec(name):
    return next(a for a in ACTIONS if a.name == name)


def test_the_steer_ids_say_when_they_are_required():
    for name, example in (("steer_production", "kind=equipment id=fighter"),
                          ("steer_army", "kind=template id=infantry")):
        text = _spec(name).parameters["properties"]["id"]["description"]
        assert "REQUIRED" in text and example in text
