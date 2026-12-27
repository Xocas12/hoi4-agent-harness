"""#637: the ``tension`` look read the playset's whole ideas catalogue on every call.

Measured 12-27 on the 1.20 install and a 1941 save: 5.6 to 6.2 s of CPU per look, every look
(4.5 to 5.8 s in the end-to-end matrix). The view asks for the ``*_tension`` lines of the
country's own spirits and laws (world_public.idea_tension), and that read and parsed every file
of common/ideas and common/dynamic_modifiers again each time. With the catalogue kept per version
of its files (spirits._ideas) the first look of a process pays for the read and each later one
takes 0.03 s. The ideologies' thresholds were kept per playset already (savescan.cached)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from hoi4_harness import hooks
from hoi4_harness import savescan as S
from hoi4_harness import spirits as SP
from hoi4_harness import world_extras_view as V
from hoi4_harness import world_public as WP
from test_637_ideas_once import DYNAMIC, IDEAS, _Counted

IDEOLOGIES = """ideologies = {
\tdemocratic = {
\t\tmodifiers = {
\t\t\tgenerate_wargoal_tension = 1.00
\t\t\tjoin_faction_tension = 0.80
\t\t\tguarantee_tension = 0.25
\t\t}
\t}
\tfascism = {
\t\tmodifiers = {
\t\t\tgenerate_wargoal_tension = 0.50
\t\t}
\t}
}
"""


@pytest.fixture
def playset(tmp_path, monkeypatch):
    """A playset of three counted files, and nothing kept from another test."""
    files = {}
    for folder, name, text in (("common/ideologies", "ideologies.txt", IDEOLOGIES),
                               ("common/ideas", "ideas.txt", IDEAS),
                               ("common/dynamic_modifiers", "dyn.txt", DYNAMIC)):
        path = _Counted(tmp_path / name)
        path.write_text(text, encoding="utf-8")
        files[folder] = [path]
    index = SimpleNamespace(playset=SimpleNamespace(layered=lambda folder, *a: files.get(folder, [])))
    monkeypatch.setattr(_Counted, "reads", [])
    monkeypatch.setattr(SP, "_IDEAS_HELD", None, raising=False)
    monkeypatch.setattr(S, "_GAME_CACHE", {})
    return SimpleNamespace(index=index, reads=_Counted.reads)


def context(index):
    world = WP.PublicWorld(date="1939.1.1.1")
    world.countries["GER"] = WP.Country("GER", ruling_party="fascism", ideas=["GER_mefo_bills"])
    world.tension = [("GER", "annexed Austria", 30.0)]
    return hooks.ViewContext(index, "GER", "SOV", None, world)


def test_637_the_tension_look_reads_the_playsets_files_once_however_often_it_is_opened(playset):
    ctx = context(playset.index)
    first = V.tension_view(ctx, None)
    # a fascist country needs 50% to justify; the MEFO bills take 25 points off: open at 30%
    assert first["world_tension_percent"] == 30.0
    assert first["you"]["actions"]["justify a war goal"] == {
        "needs": "25%", "open_now": True, "from_spirits_and_laws": {"GER_mefo_bills": "-25%"}}
    assert first["by_ideology"]["democratic"]["join a faction"] == "80%"
    for _ in range(4):                                   # four more looks, as a chat round makes
        assert V.tension_view(ctx, None) == first
        assert V.tension_view(ctx, "democratic")["needs"]["guarantee independence"] == "25%"
    assert playset.reads == ["ideologies.txt", "ideas.txt", "dyn.txt"]


def test_637_a_new_context_for_the_same_playset_reads_nothing_again(playset):
    first = V.tension_view(context(playset.index), None)
    assert V.tension_view(context(playset.index), None) == first       # the next look's context
    assert playset.reads == ["ideologies.txt", "ideas.txt", "dyn.txt"]
