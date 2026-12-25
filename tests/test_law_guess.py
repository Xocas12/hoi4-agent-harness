"""Live 12-15: all five change_law calls of two Spain runs were refused for the id
("partial_mobilisation", "partial_mobilization_law", "low_mobilisation"), and the model wrote that
political power blocked the law. The one law holding every word the model gave is used."""

from __future__ import annotations

from hoi4_harness.identifiers import law_guess

LAWS = ["civilian_economy", "low_economic_mobilisation", "partial_economic_mobilisation", "war_economy",
        "tot_economic_mobilisation", "volunteer_only", "limited_conscription", "extensive_conscription",
        "isolation", "export_focus"]


def test_the_12_15_ids_resolve():
    for given in ("partial_mobilisation", "partial_mobilization_law", "partial_mobilization"):
        assert law_guess(given, LAWS) == "partial_economic_mobilisation", given
    assert law_guess("low_mobilisation", LAWS) == "low_economic_mobilisation"
    assert law_guess("extensive", LAWS) == "extensive_conscription"


def test_an_ambiguous_or_unknown_id_stays_refused():
    assert law_guess("mobilisation", LAWS) is None          # four laws hold it
    assert law_guess("total_war", LAWS) is None
    assert law_guess("", LAWS) is None
