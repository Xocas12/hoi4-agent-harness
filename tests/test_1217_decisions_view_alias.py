"""#1217 look view=decisions (and view=decision) opens the surfaces view, where decisions are.

V1-B's models asked for "decisions" 13 times and "decision" 7 times and got "unknown view"."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from hoi4_harness import hooks
from hoi4_harness.world_public import WorldWatch


def _watch(seen: list):
    watch = SimpleNamespace(spirits=None, focus_view=None, _context=lambda: "ctx",
                            own_query=lambda view, ident: {"error": f"unknown view {view!r}"})
    return watch


@pytest.fixture
def surfaces(monkeypatch):
    hooks.load()
    seen: list = []
    real = hooks.VIEWS["surfaces"]
    monkeypatch.setitem(hooks.VIEWS, "surfaces", hooks.View(
        real.name, real.description, lambda ctx, ident: seen.append(ident) or {"view": "surfaces"}))
    return seen


@pytest.mark.parametrize("name", ["decisions", "decision", "Decisions"])
def test_1217_the_decisions_names_open_the_surfaces_view(surfaces, name):
    out = WorldWatch._query(_watch(surfaces), name, "political_actions")
    assert out == {"view": "surfaces"} and surfaces == ["political_actions"]


def test_1217_another_unknown_name_still_says_so(surfaces):
    out = WorldWatch._query(_watch(surfaces), "decisionz", None)
    assert out["error"].startswith("unknown view") and not surfaces
