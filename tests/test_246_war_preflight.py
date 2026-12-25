"""#246 item 18: the war pre-flight names a running truce with the target (read from the
country's relation entry) and what justifying a war goal costs."""

from __future__ import annotations

from types import SimpleNamespace

from hoi4_harness.env import HOI4Env
from hoi4_harness.world import truce_until

SAVE = ("date=\"1938.1.1.1\"\ncountries={\n"
        "\tCHI={\n\t\tcapital=1\n\t\tdiplomacy={\n\t\t\tMAN={\n\t\t\t\tcached_sum=-100\n"
        "\t\t\t\ttruce_until=\"1939.8.1.1\"\n\t\t\t\tattitude=\"attitude_neutral\"\n\t\t\t}\n"
        "\t\t\tJAP={\n\t\t\t\tcached_sum=-50\n\t\t\t}\n\t\t}\n\t}\n"
        "\tMAN={\n\t\tcapital=2\n\t}\n}\n")


def test_truce_until_reads_the_relation_entry_and_only_while_it_runs():
    assert truce_until(SAVE, "CHI", "MAN", "1938-01-01") == "1939-08-01"
    assert truce_until(SAVE, "CHI", "MAN", "1939-09-01") is None
    assert truce_until(SAVE, "CHI", "JAP", "1938-01-01") is None
    assert truce_until(SAVE, "GER", "MAN", "1938-01-01") is None


def test_the_preflight_names_the_truce_and_the_justification():
    env = SimpleNamespace(adapter=SimpleNamespace(read_state=lambda: None),
                          directives=SimpleNamespace(standing=set()),
                          world=SimpleNamespace(defenders=lambda state, tag: {
                              "guarantors": [], "faction": [], "faction_name": None,
                              "truce_until": "1939-08-01"}))
    text = HOI4Env._war_preflight(env, "MAN")
    assert "MAN has no guarantor and no faction" in text
    assert "A TRUCE with MAN runs until 1939-08-01" in text
    assert "0.2 political power a day" in text and "at least 10 days" in text
