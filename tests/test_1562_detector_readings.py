"""#1562: what a detector read from a save is read once, and the alerts stay what they were.

The tree's detectors compare two saves and read their facts from both texts. ``readings.kept``
keeps a save's reading until the save after it has been compared, so the first build from a new
save reads only the new one and a build from the log reads none. Here: the keeping itself (what
names a reading, copies, how many texts stay, what a save pass lets go, the switch), and each of
the seven detectors over three builds (a new save, the next one, a build from the log) with its
reader counted, the alerts compared with the ones nothing kept gives.
"""

from __future__ import annotations

import dataclasses
from types import SimpleNamespace

import pytest

from hoi4_harness import (
    air_idle_alert,
    armies_view,
    dlc_page,
    hooks,
    navy_page,
    outdated_alert,
    projects_raids,
    readings,
    spy_page,
)


@pytest.fixture(autouse=True)
def _nothing_kept(monkeypatch):
    monkeypatch.delenv("HOI4_DETECTOR_READINGS", raising=False)
    monkeypatch.setattr(readings, "TEXTS_KEPT", 2)      # what goes is told with two; #1642 keeps a third
    readings.forget()
    yield
    readings.forget()


def text_of(day: int, fill: str = "x") -> str:
    """A save's text of one length for every day (only what it says differs)."""
    return f'HOI4txt\ndate="1942.4.{day:02d}.12"\n' + fill * 64 + "\n"


def again(text: str) -> str:
    """The same words in another text (another object in memory)."""
    return "".join(list(text))


class Reader:
    """A reader that counts what it is asked: ``facts[text]`` for each text."""

    def __init__(self, facts: dict):
        self.facts, self.asked = facts, []

    def __call__(self, text, *rest):
        self.asked.append(text)
        return self.facts[text]


# --- the keeping ------------------------------------------------------------------------------------


def test_1562_a_reading_is_read_once_for_a_text():
    a, asked = text_of(1), []

    def make():
        asked.append(1)
        return {"planes": 3}

    first = readings.kept(a, "r", make, "GER")
    second = readings.kept(a, "r", make, "GER")
    assert first == second == {"planes": 3} and len(asked) == 1
    assert readings.COUNTS["kept"] >= 1


def test_1562_a_reading_is_told_by_what_its_text_says_not_by_where_the_text_lies():
    a, b = text_of(1), text_of(2)
    assert len(a) == len(b) and a[:9] == b[:9] and a[-9:] == b[-9:]
    reader = Reader({a: {"day": 1}, b: {"day": 2}})
    assert readings.kept(a, "r", lambda: reader(a)) == {"day": 1}
    # the same save read into another text is that save: nothing is read again
    twin = again(a)
    assert twin is not a and readings.kept(twin, "r", lambda: reader(twin)) == {"day": 1}
    assert reader.asked == [a]
    # another save of the same length, with the same first and last words, is another save
    assert readings.kept(b, "r", lambda: reader(b)) == {"day": 2}
    assert reader.asked == [a, b]


def test_1562_another_country_side_or_index_is_read_anew():
    a, asked = text_of(1), []
    first_index, other_index = object(), object()

    def make(what):
        asked.append(what)
        return [what]

    for _ in range(2):
        readings.kept(a, "r", lambda: make("GER"), "GER", frozenset({"ITA"}), objects=(first_index,))
    assert asked == ["GER"]
    readings.kept(a, "r", lambda: make("SOV"), "SOV", frozenset({"ITA"}), objects=(first_index,))
    readings.kept(a, "r", lambda: make("side"), "GER", frozenset({"ITA", "JAP"}), objects=(first_index,))
    readings.kept(a, "r", lambda: make("index"), "GER", frozenset({"ITA"}), objects=(other_index,))
    readings.kept(a, "other reading", lambda: make("name"), "GER", frozenset({"ITA"}), objects=(first_index,))
    assert asked == ["GER", "SOV", "side", "index", "name"]


def test_1562_a_caller_that_changes_its_answer_changes_nobody_elses():
    a = text_of(1)

    def make():
        return {"wings": [1, 2], "seen": {("ENG", 7)}}

    first = readings.kept(a, "r", make)
    first["wings"].append(99)            # the answer the reading was made for
    second = readings.kept(a, "r", make)
    assert second == {"wings": [1, 2], "seen": {("ENG", 7)}}
    second["seen"].clear()               # an answer from what was kept
    second["wings"] = None
    assert readings.kept(a, "r", make) == {"wings": [1, 2], "seen": {("ENG", 7)}}


def test_1562_the_readings_of_two_texts_stay_and_the_one_asked_about_first_goes():
    a, b, c = text_of(1), text_of(2), text_of(3)
    reader = Reader({a: 1, b: 2, c: 3})
    for text in (a, b, a, b):
        readings.kept(text, "r", lambda text=text: reader(text))
    assert reader.asked == [a, b] and readings.texts_kept() == 2
    readings.kept(c, "r", lambda: reader(c))
    assert readings.texts_kept() == 2
    readings.kept(b, "r", lambda: reader(b))     # the save before: still kept
    assert reader.asked == [a, b, c]
    readings.kept(a, "r", lambda: reader(a))     # the one before that is gone
    assert reader.asked == [a, b, c, a]


def test_1562_after_a_save_pass_only_the_texts_still_read_keep_their_readings():
    a, b = text_of(1), text_of(2)
    reader = Reader({a: 1, b: 2})
    for text in (a, b):
        readings.kept(text, "r", lambda text=text: reader(text))
    hooks.settle_texts(b, None)
    assert readings.texts_kept() == 1
    readings.kept(b, "r", lambda: reader(b))
    assert reader.asked == [a, b]                # the new save's reading stayed
    readings.kept(a, "r", lambda: reader(a))
    assert reader.asked == [a, b, a]             # the old one's went with the pass
    hooks.settle_texts()
    assert readings.texts_kept() == 0


def test_1562_a_reading_holds_no_text():
    a = text_of(1, fill="y")
    readings.kept(a, "r", lambda: {"date": "1942-04-01", "rows": [1, 2, 3]}, "GER")

    def walk(obj, seen):
        if id(obj) in seen:
            return
        seen.add(id(obj))
        assert obj is not a and not (isinstance(obj, str) and len(obj) >= len(a))
        if isinstance(obj, dict):
            for key, value in obj.items():
                walk(key, seen)
                walk(value, seen)
        elif isinstance(obj, (list, tuple, set, frozenset)):
            for value in obj:
                walk(value, seen)

    for at, of in readings._KEPT.items():
        walk(at, set())
        walk(of.facts, set())


def test_1562_turned_off_every_reading_is_read_from_its_text(monkeypatch):
    monkeypatch.setenv("HOI4_DETECTOR_READINGS", "0")
    a, asked = text_of(1), []
    for _ in range(3):
        readings.kept(a, "r", lambda: asked.append(1) or {"n": 1})
    assert len(asked) == 3 and readings.texts_kept() == 0


def test_1562_what_a_reader_raises_passes_through_and_is_not_kept():
    a, asked = text_of(1), []

    def make():
        asked.append(1)
        if len(asked) == 1:
            raise ValueError("a save this reader cannot place")
        return {"n": 1}

    with pytest.raises(ValueError):
        readings.kept(a, "r", make)
    assert readings.kept(a, "r", make) == {"n": 1} and len(asked) == 2
    assert readings.kept("", "r", lambda: "no save") == "no save" and readings.texts_kept() == 1


# --- the seven detectors ----------------------------------------------------------------------------

A, B, C = text_of(5), text_of(10), text_of(15)


def ctx_of(text: str, **more):
    return SimpleNamespace(save_text=text, tag="GER", index=None, **more)


def builds(detect, make_ctx=ctx_of):
    """The detector over a first save, the save after it, a build from the log and one more save
    (which is the first one again: a load of an earlier save)."""
    pairs = [(None, A), (A, B), (B, B), (B, C), (C, A)]
    return [[dataclasses.astuple(alert) for alert in
             detect(make_ctx(old) if old is not None else None, make_ctx(new))] for old, new in pairs]


def both_ways(monkeypatch, detect, make_ctx=ctx_of):
    """(alerts with readings kept, alerts with nothing kept)."""
    kept = builds(detect, make_ctx)
    monkeypatch.setenv("HOI4_DETECTOR_READINGS", "0")
    plain = builds(detect, make_ctx)
    monkeypatch.delenv("HOI4_DETECTOR_READINGS")
    return kept, plain


def test_1562_the_air_reserve_and_the_idle_wings_of_a_save_are_read_once(monkeypatch):
    planes = Reader({A: {}, B: {"fighter_equipment_1": 120}, C: {}})
    wing = {"wing": "1. Jagdgeschwader", "type": "fighter", "planes": 100, "mission": "idle", "region": 0,
            "base": 64}
    idle = Reader({A: {}, B: {("1. Jagdgeschwader", 64): wing}, C: {}})
    monkeypatch.setattr(air_idle_alert, "reserve_planes", planes)
    monkeypatch.setattr(air_idle_alert, "idle_wings", idle)
    kept = builds(air_idle_alert.detect)
    # the save before is never read again, a build from the log reads nothing; the fifth build
    # reads the first save once more (two saves' readings stay, not a history)
    assert planes.asked == [A, B, C, A] and idle.asked == [A, B, C, A]
    assert [len(found) for found in kept] == [0, 2, 0, 0, 0]
    planes.asked.clear()
    idle.asked.clear()
    readings.forget()
    kept, plain = both_ways(monkeypatch, air_idle_alert.detect)
    assert kept == plain
    assert planes.asked[4:] == [A, B, B, B, B, C, C, A]      # with nothing kept: both sides, each time


def test_1562_the_outdated_lines_of_a_save_are_read_once(monkeypatch):
    lines = Reader({A: {}, B: {"7": ("12", "infantry_equipment_0 (line 7, 5 factories)")},
                    C: {"7": ("12", "infantry_equipment_0 (line 7, 5 factories)"),
                        "9": ("14", "artillery_equipment_1 (line 9, 2 factories)")}})
    monkeypatch.setattr(outdated_alert, "outdated_lines", lines)
    kept = builds(outdated_alert.detect)
    assert lines.asked == [A, B, C, A]
    assert [len(found) for found in kept] == [0, 1, 0, 1, 0]
    readings.forget()
    kept, plain = both_ways(monkeypatch, outdated_alert.detect)
    assert kept == plain


def spy_facts(operatives: dict, free: int = 0) -> dict:
    return {"date": "1942-04-10", "operatives": operatives, "finished": {}, "decrypted": set(),
            "upgrades": 1, "free": free, "captured": 0, "founded": True, "bands": {}}


def test_1562_the_spy_snapshot_of_a_save_is_read_once(monkeypatch):
    facts = {A: spy_facts({"Anna": "", "Bruno": ""}), B: spy_facts({"Anna": ""}, free=1),
             C: spy_facts({"Anna": "on capture"}, free=1)}
    asked = []

    def snapshot(ctx):
        asked.append(ctx.save_text)
        return facts[ctx.save_text]

    monkeypatch.setattr(spy_page, "snapshot", snapshot)
    kept = builds(spy_page.detect_save)
    assert asked == [A, B, C, A]
    assert [len(found) for found in kept] == [0, 2, 0, 1, 0]
    asked.clear()
    readings.forget()
    kept, plain = both_ways(monkeypatch, spy_page.detect_save)
    assert kept == plain
    # another index is another reading of the same save
    readings.forget()
    spy_page.detect_save(ctx_of(A), ctx_of(B))
    asked.clear()
    spy_page.detect_save(ctx_of(A), SimpleNamespace(save_text=B, tag="GER", index=object()))
    assert asked == [B]


def navy_facts(ships: int) -> dict:
    return {"date": "1942-04-10", "ships": ships, "capitals": 2, "spotted": set(), "supremacy": {},
            "convoys_lost": {}, "combats": set(), "combat_rows": [], "names": {}}


def test_1562_the_navy_snapshot_of_a_save_is_read_once_for_the_sides_of_its_build(monkeypatch):
    facts = {A: navy_facts(40), B: navy_facts(37), C: navy_facts(37)}
    asked = []

    def snapshot(text, me, world, index=None):
        asked.append((text, tuple(sorted(world.relations))))
        return facts[text]

    monkeypatch.setattr(navy_page, "snapshot", snapshot)
    at_peace = SimpleNamespace(factions=[], relations={})

    def make(text):
        return ctx_of(text, public=at_peace)

    kept = builds(navy_page.detect, make)
    assert [text for text, _ in asked] == [A, B, C, A]
    assert [len(found) for found in kept] == [0, 1, 0, 0, 0]
    asked.clear()
    readings.forget()
    kept, plain = both_ways(monkeypatch, navy_page.detect, make)
    assert kept == plain
    # the log begins a war between two builds from one save: the sides changed, the snapshot
    # of that save is read with them
    asked.clear()
    at_war = SimpleNamespace(factions=[], relations={("war_relation", "GER", "ENG"): "1942.4.11"})
    navy_page.detect(make(C), ctx_of(C, public=at_war))
    assert asked == [(C, (("war_relation", "GER", "ENG"),))]


def dlc_facts(missions: dict, peace: bool = False) -> dict:
    return {"date": "1942-04-10", "bop": {}, "missions": missions, "resistance": {}, "exiled_in": "",
            "mio_points": {}, "projects": set(), "contracts": 0, "incoming": 0, "peace": peace}


def test_1562_the_dlc_snapshot_of_a_save_is_read_once(monkeypatch):
    facts = {A: dlc_facts({}), B: dlc_facts({"prove_worth": 20}), C: dlc_facts({}, peace=True)}
    asked = []

    def snapshot(ctx):
        asked.append(ctx.save_text)
        return facts[ctx.save_text]

    monkeypatch.setattr(dlc_page, "snapshot", snapshot)
    kept = builds(dlc_page.detect_save)
    assert asked == [A, B, C, A]
    assert [len(found) for found in kept] == [0, 1, 1, 1, 0]
    readings.forget()
    kept, plain = both_ways(monkeypatch, dlc_page.detect_save)
    assert kept == plain


def test_1562_the_empty_battle_plans_of_a_save_are_read_once(monkeypatch):
    plans = {A: [], B: ["Heeresgruppe A: front line"], C: []}
    asked = []

    def armies(scan, index, me):
        asked.append(scan)
        if scan == C:
            raise ValueError("a save this reader cannot place")
        return {"plans": plans[scan]}

    monkeypatch.setattr(armies_view, "_scan_of_text", lambda text: text)
    monkeypatch.setattr(armies_view, "armies", armies)
    monkeypatch.setattr(armies_view, "empty_plans", lambda got: got["plans"])
    kept = builds(armies_view.detect_empty_plans)
    # a save the reader could not place is not kept: it is tried at each build, as before
    assert asked == [A, B, C, C]
    assert [len(found) for found in kept] == [0, 1, 0, 0, 0]
    readings.forget()
    kept, plain = both_ways(monkeypatch, armies_view.detect_empty_plans)
    assert kept == plain
    # what empty_plans itself raises is the detector's failure, kept or not
    monkeypatch.setattr(armies_view, "empty_plans", lambda got: got["no such key"])
    readings.forget()
    with pytest.raises(KeyError):
        armies_view.detect_empty_plans(ctx_of(A), ctx_of(B))


def test_1562_the_bomb_stock_of_a_save_is_read_once(monkeypatch):
    stock = Reader({A: {"nuclear_bomb": 0, "thermonuclear_bomb": None},
                    B: {"nuclear_bomb": 1, "thermonuclear_bomb": None},
                    C: {"nuclear_bomb": 3, "thermonuclear_bomb": None}})
    monkeypatch.setattr(projects_raids, "bomb_stock", stock)
    kept = builds(projects_raids.detect_bombs)
    assert stock.asked == [A, B, C, A]
    assert [len(found) for found in kept] == [0, 1, 0, 1, 0]
    readings.forget()
    kept, plain = both_ways(monkeypatch, projects_raids.detect_bombs)
    assert kept == plain
