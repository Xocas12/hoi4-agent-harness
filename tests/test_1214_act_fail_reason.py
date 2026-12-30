"""#1214 A press the game's guard stopped tells the country which condition failed.

The lines are V1-B's (vanilla, game.log): the guarded press logs the first clause that did
not hold, and nothing read it."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from hoi4_harness import hooks, surface_ops
from hoi4_harness.modcontext.catalog import Clause

SOV_EST = ("[01:02:03][1940.07.01.12]: LLMB|v5|act|tag=SOV|item=SOV_send_ultimatum_to_country_baltic|"
           "target=EST|ok=0|fail=category.visible")
GER_MEFO = "[01:02:03][1937.03.01.12]: LLMB|v5|act|tag=GER|item=GER_cancel_mefos|ok=0|fail=visible"
OK = ("[01:02:03][1940.07.01.12]: LLMB|v5|act|tag=SOV|item=SOV_send_ultimatum_to_country_baltic|"
      "target=EST|ok=1")


class _Cat:
    def item(self, tag, ident):
        if (tag, ident) != ("SOV", "SOV_send_ultimatum_to_country_baltic"):
            return None
        return SimpleNamespace(guard=(
            Clause("category.allowed", "original_tag = SOV"),
            Clause("category.visible", "has_completed_focus = SOV_baltic_security is_subject = no")))


@pytest.fixture
def cat(monkeypatch):
    monkeypatch.setitem(surface_ops._BOUND, "catalog", _Cat())


def test_1214_the_failed_clause_and_its_text_reach_the_country(cat):
    note = surface_ops.news(SOV_EST, "SOV")
    assert note is not None
    assert "SOV_send_ultimatum_to_country_baltic on EST" in note
    assert "category.visible" in note and "has_completed_focus = SOV_baltic_security" in note


def test_1214_without_the_catalog_row_the_label_still_reaches_it(cat):
    note = surface_ops.news(GER_MEFO, "GER")
    assert note is not None and "GER_cancel_mefos" in note and "visible" in note


def test_1214_other_countries_and_taken_presses_give_no_note(cat):
    assert surface_ops.news(SOV_EST, "GER") is None
    assert surface_ops.news(OK, "SOV") is None


def test_1214_the_chat_news_carries_it(cat):
    assert any("category.visible" in n for n in hooks.notes(SOV_EST, "SOV"))
