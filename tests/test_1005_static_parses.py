"""#1005: the readers of the game's own files give what they gave, from the generated-files
cache where a file is as the last start found it.

A responder's first read of a save cut every focus file twice, every ideas file, every
decisions file and the division names again at each start, about 12 s of its own CPU for files
that had not changed. Each reader here is held to the loop it had before (tests/before_1005.py)
with the cache off, with an empty cache and with a filled one; a filled cache means no game
file is opened; a file that changed is read again and no other; a file that cannot be read is
handled as it was and nothing of it is kept.
"""

from __future__ import annotations

import builtins
import contextlib
import dataclasses
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

import before_1005 as before
from hoi4_harness import dlc_page, focus_info, gencache, pathchoice, regions, savescan, spirits
from hoi4_harness.division_names import DivisionNames
from hoi4_harness.identifiers import IdentifierIndex, Playset

HERE = Path(__file__).resolve().parent
FIXTURE = HERE / "fixtures" / "paths" / "game"
TAG = "SWE"

SHARED_FOCUSES = """@short = 5
@long = 10.5

shared_focus = {
\tid = SHR_army_reform
\tcost = @short
\tx = 6
\ty = 0
\tavailable = { has_war = no }
\tbypass = { has_army_size = { size > 20 } }
\tcompletion_reward = { army_experience = 25 }
}
shared_focus = {
\tid = SHR_air_reform
\tcost = @long
\tprerequisite = { focus = SHR_army_reform }
\tcompletion_reward = {
\t\tif = { limit = { has_war = yes } air_experience = 25 }
\t\telse = { add_political_power = 10 }
\t}
}
"""

DANISH_FOCUSES = """focus_tree = {
\tid = danish_focus
\tcountry = {
\t\tfactor = 0
\t\tmodifier = {
\t\t\tadd = 10
\t\t\ttag = DEN
\t\t}
\t}
\tshared_focus = SHR_air_reform
\tfocus = {
\t\tid = DEN_dig_in
\t\tcost = 7
\t\tx = 0
\t\ty = 0
\t\tcompletion_reward = { add_stability = 0.05 }
\t}
}
"""

IDEAS = """ideas = {
\tcountry = {
\t\tSWE_industry_idea = {
\t\t\tallowed = { always = no }
\t\t\tmodifier = {
\t\t\t\tproduction_factory_max_efficiency_factor = 0.05
\t\t\t\tconsumer_goods_factor = -0.02
\t\t\t}
\t\t\tresearch_bonus = { industry = 0.03 }
\t\t}
\t\tSWE_neutral_tradition = {
\t\t\tmodifier = { stability_factor = 0.1 }
\t\t\trule = { can_join_factions = no }
\t\t}
\t}
\teconomy = {
\t\tlaw = yes
\t\tcivilian_economy = { modifier = { consumer_goods_factor = 0.35 } }
\t\twar_economy = { modifier = { consumer_goods_factor = 0.2 } }
\t}
}
"""

LATER_IDEAS = """ideas = {
\tcountry = {
\t\tSWE_neutral_tradition = {
\t\t\tmodifier = { stability_factor = 0.15 }
\t\t}
\t\tSWE_iron_exports = {
\t\t\tmodifier = { local_resources_factor = 0.1 }
\t\t}
\t}
}
"""

DYNAMIC = """SWE_plan_dynamic_modifier = {
\tenable = { always = yes }
\ticon = GFX_idea_plan
\tproduction_factory_efficiency_gain_factor = SWE_plan_gain
\tconsumer_goods_factor = SWE_plan_goods
}
"""

MISSIONS = """SWE_missions = {
\tSWE_hold_the_north = {
\t\ticon = generic
\t\tdays_mission_timeout = 90
\t\tis_good = no
\t}
\tSWE_plain_decision = {
\t\tcost = 25
\t}
}
"""

MORE_DECISIONS = """SWE_other = {
\tSWE_another_plain_decision = {
\t\tcost = 10
\t}
\tSWE_winter_readiness = {
\t\tdays_mission_timeout = 30
\t}
}
"""

NAMES = """SWE_INF_01 = {
\tname = "Infantry Divisions"
\tfor_countries = { SWE }
\tdivision_types = { "infantry" }
\tfallback_name = "%d. Infanteridivisionen"
\tordered = {
\t\t1 = { "%d. Armefordelningen" }
\t\t2 = { "Norrlandsdivisionen" }
\t}
}
SWE_CAV_01 = {
\tname = "Cavalry"
\tfallback_name = "%d. Kavalleribrigaden"
}
"""

MOD_NAMES = """SWE_INF_01 = {
\tname = "Infantry Divisions"
\tfallback_name = "%d. Fordelningen"
\tordered = {
\t\t1 = { "Livgardet" }
\t}
}
"""

DEFINITIONS = """0;0;0;0;land;false;unknown;0
1;10;0;0;land;true;plains;1
2;20;0;0;land;false;forest;1
3;30;0;0;sea;false;ocean;0
4;40;0;0;sea;false;ocean;0
5;50;0;0;lake;false;lakes;1
"""

LAND_REGION = """strategic_region={
\tid=1 # id=9 is a comment
\tname="STRATEGICREGION_1"
\tprovinces={
\t\t1 2 5
\t}
}
"""

SEA_REGION = """strategic_region={
\tid=2
\tname="STRATEGICREGION_2"
\tprovinces={
\t\t3 4 1
\t}
}
"""

NAMELESS_REGION = """strategic_region={
\tname="STRATEGICREGION_X"
\tprovinces={ 2 }
}
"""

MORE_LOC = """l_english:
 SWE_expand_industry:0 "A second definition, which does not hold"
 SHR_army_reform:0 "Army Reform"
 SHR_air_reform:1 "Air \\"Reform\\""
 STRATEGICREGION_1:0 "Svealand"
"""

REPLACED_LOC = """l_english:
 SWE_north_root:0 "Northern Mines, replaced"
"""

MOD_LOC = """l_english:
 SWE_red_turn:0 "The Red Turn, by the mod"
"""

FRENCH_LOC = """l_french:
 SWE_expand_industry:0 "Pas lu"
"""


def build_game(root: Path) -> tuple[Path, Path]:
    """A small game and one mod over it, with files for every reader of #1005."""
    game, mod = root / "game", root / "mod"
    shutil.copytree(FIXTURE, game)
    files = {
        game / "common/national_focus/00_shared.txt": SHARED_FOCUSES,
        game / "common/national_focus/denmark.txt": DANISH_FOCUSES,
        game / "common/ideas/sweden.txt": IDEAS,
        game / "common/ideas/zz_later.txt": LATER_IDEAS,
        game / "common/dynamic_modifiers/dyn.txt": DYNAMIC,
        game / "common/decisions/missions.txt": MISSIONS,
        game / "common/units/names_divisions/SWE_names.txt": NAMES,
        game / "map/definition.csv": DEFINITIONS,
        game / "map/strategicregions/1-Svealand.txt": LAND_REGION,
        game / "map/strategicregions/2-Baltic.txt": SEA_REGION,
        game / "map/strategicregions/3-Nameless.txt": NAMELESS_REGION,
        game / "localisation/english/more_l_english.yml": MORE_LOC,
        game / "localisation/english/replace/r_l_english.yml": REPLACED_LOC,
        game / "localisation/french/x_l_french.yml": FRENCH_LOC,
        mod / "common/decisions/zz_mod_decisions.txt": MORE_DECISIONS,
        mod / "common/units/names_divisions/zz_mod_names.txt": MOD_NAMES,
        mod / "localisation/english/replace/mod_l_english.yml": MOD_LOC,
    }
    for path, text in files.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    # the Swedish tree takes a shared focus, so the shared file is read for it
    sweden = game / "common/national_focus/sweden.txt"
    text = sweden.read_text(encoding="utf-8")
    assert "\tid = swedish_paths_focus\n" in text
    sweden.write_text(text.replace("\tid = swedish_paths_focus\n",
                                   "\tid = swedish_paths_focus\n\tshared_focus = SHR_army_reform\n"),
                      encoding="utf-8")
    return game, mod


def index_of(game: Path, mod: Path):
    return IdentifierIndex.build(Playset.from_paths(game, [mod]))


def readers(tag: str) -> dict:
    """reader -> (the reader as it is, the loop it had before #1005), for ``tag``'s focus tree."""
    def ids(index) -> set[str]:
        return {t.id for t in index.trees_for(tag)}

    return {
        "focus_info.raw": (focus_info.raw, before.raw),
        "pathchoice._focus_blocks": (lambda index: pathchoice._focus_blocks(index, ids(index)),
                                     lambda index: before.focus_blocks(index, ids(index))),
        "pathchoice._tree": (lambda index: pathchoice._tree(index, tag),
                             lambda index: before.tree(index, tag)),
        "pathchoice._all_localisation": (pathchoice._all_localisation, before.all_localisation),
        "savescan._all_loc": (savescan._all_loc, before.all_loc),
        "spirits._ideas": (spirits._ideas, before.ideas),
        "dlc_page.mission_ids": (dlc_page.mission_ids, before.mission_ids),
        "DivisionNames.from_playset": (lambda index: DivisionNames.from_playset(index.playset).groups,
                                       before.division_groups),
        "regions.read_regions": (lambda index: regions.read_regions(index.playset), before.read_regions),
    }


#: The five readers the issue names (the path choice's in its parts), and the two that came with
#: them: the save scan's text and the strategic regions.
READERS = readers(TAG)
NAMES_OF = list(READERS)


def shape(value):
    """``value`` in a form whose equality sees the order of a dict's keys and a dataclass's fields."""
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return (type(value).__name__, shape(dataclasses.asdict(value)))
    if isinstance(value, dict):
        return [(repr(k), shape(v)) for k, v in value.items()]
    if isinstance(value, (set, frozenset)):
        return sorted(repr(v) for v in value)
    if isinstance(value, (list, tuple)):
        return [shape(v) for v in value]
    return repr(value)


def forget(index=None) -> None:
    """What the readers hold in memory goes, as in a process that has just started."""
    pathchoice._TREES.clear()
    pathchoice._LOC_CACHE.clear()
    savescan._LOC_CACHE.clear()
    spirits._IDEAS_HELD = None
    for name in ("_focus_raw", "_llmb_missions"):
        if index is not None:
            vars(index).pop(name, None)


def restart(index=None) -> None:
    """A new process with the cache folder as the last one left it: what was computed is
    written, and nothing of it is held in memory."""
    gencache.flush()
    gencache._BUNDLES.clear()
    forget(index)


@pytest.fixture
def game(tmp_path, monkeypatch):
    """The small game with a cache folder of its own, the cache on."""
    monkeypatch.delenv(gencache.ENV_OFF, raising=False)
    monkeypatch.setenv(gencache.ENV_DIR, str(tmp_path / "cache"))
    game, mod = build_game(tmp_path)
    forget()
    yield SimpleNamespace(game=game, mod=mod, index=lambda: index_of(game, mod))
    forget()


@pytest.fixture
def opened(tmp_path, monkeypatch):
    """``with opened() as names:`` lists the files under the test's folder that are opened
    inside it, by path from that folder; the cache's own files are not game files."""
    root = os.path.realpath(tmp_path)
    cache = os.path.join(root, "cache")
    seen: list[str] = []
    on = [False]
    real_open, real_path_open = builtins.open, Path.open

    def note(target) -> None:
        if not on[0] or isinstance(target, int):
            return
        try:
            path = os.path.realpath(os.fspath(target))
        except (TypeError, ValueError, OSError):
            return
        if path.startswith(root + os.sep) and not path.startswith(cache + os.sep):
            seen.append(os.path.relpath(path, root).replace("\\", "/"))

    def spy_open(file, *args, **kwargs):
        note(file)
        return real_open(file, *args, **kwargs)

    def spy_path_open(self, *args, **kwargs):
        note(self)
        return real_path_open(self, *args, **kwargs)

    monkeypatch.setattr(builtins, "open", spy_open)
    monkeypatch.setattr(Path, "open", spy_path_open)

    @contextlib.contextmanager
    def watching():
        del seen[:]
        on[0] = True
        try:
            yield seen
        finally:
            on[0] = False

    return watching


def primed(index, tag: str = TAG):
    """The index's own late reads (which trees a country has) are done before a count starts."""
    index.trees_for(tag)
    index.focuses_for(tag)
    return index


# --- the small game says what its files say ---------------------------------------------------


def test_1005_the_small_game_has_something_for_every_reader(game):
    index = game.index()
    raw = focus_info.raw(index)
    assert list(raw)[:3] == ["SHR_army_reform", "SHR_air_reform", "DEN_dig_in"] and len(raw) == 9
    assert raw["SHR_army_reform"] == focus_info.Raw(35, "army_experience = 25", "has_war = no",
                                                     "has_army_size = { size > 20 }")
    assert raw["SHR_air_reform"].days == 74 and raw["DEN_dig_in"].days == 49
    assert raw["SWE_axis_pact"].days is None and "create_faction" in raw["SWE_axis_pact"].reward
    by_id, names = pathchoice._tree(index, TAG)
    assert list(by_id) == ["SWE_expand_industry", "SWE_north_root", "SWE_axis_pact", "SWE_take_norway",
                           "SWE_red_turn", "SWE_puppet_finland", "SHR_army_reform"]
    assert by_id["SHR_army_reform"]["_tree"] == "shared"
    assert names["SWE_expand_industry"] == "Expand Industry"           # the first definition holds
    assert names["SWE_north_root"] == "Northern Mines, replaced"       # replace/ wins
    assert names["SWE_red_turn"] == "The Red Turn, by the mod" and names["SHR_army_reform"] == "Army Reform"
    loc = pathchoice._all_localisation(index)
    assert loc == savescan._all_loc(index) and loc["SHR_air_reform"] == 'Air \\"Reform\\"'
    assert "Pas lu" not in loc.values()
    ideas = spirits._ideas(index)
    assert list(ideas) == ["SWE_industry_idea", "SWE_neutral_tradition", "civilian_economy", "war_economy",
                           "SWE_iron_exports", "SWE_plan_dynamic_modifier"]
    assert ideas["SWE_neutral_tradition"].effects == "modifier: stability_factor = 0.15"   # the later file
    assert ideas["civilian_economy"].law and not ideas["SWE_industry_idea"].law
    assert ideas["SWE_plan_dynamic_modifier"].keys == ("production_factory_efficiency_gain_factor",
                                                        "consumer_goods_factor")
    assert dlc_page.mission_ids(index) == {"SWE_hold_the_north", "SWE_winter_readiness"}
    groups = DivisionNames.from_playset(index.playset).groups
    assert list(groups) == ["SWE_INF_01", "SWE_CAV_01"]
    assert groups["SWE_INF_01"] == ({1: "Livgardet"}, "%d. Fordelningen")              # the mod's file
    found = regions.read_regions(index.playset)
    assert [(r.id, r.name_key, r.provinces, r.sea) for r in found.values()] == [
        (1, "STRATEGICREGION_1", [1, 2, 5], False), (2, "STRATEGICREGION_2", [3, 4, 1], True)]


# --- the same result three ways, and a filled cache opens no game file ------------------------


@pytest.mark.parametrize("name", NAMES_OF)
def test_1005_a_reader_gives_what_it_gave_with_the_cache_off_cold_and_warm(name, game, opened, monkeypatch):
    now, was = READERS[name]
    expected = shape(was(game.index()))
    assert expected, "the reader finds nothing in the small game"
    monkeypatch.setenv(gencache.ENV_OFF, "0")
    forget()
    assert shape(now(game.index())) == expected, "the cache off"
    monkeypatch.delenv(gencache.ENV_OFF)
    restart()
    index = primed(game.index())
    with opened() as cold:
        assert shape(now(index)) == expected, "an empty cache"
    # the focus files' parse is the index's own, made (and kept) when the index was built
    assert cold or name == "pathchoice._focus_blocks", "an empty cache reads the game's files"
    restart()                                             # the next start
    index = primed(game.index())
    with opened() as warm:
        assert shape(now(index)) == expected, "a filled cache"
    assert warm == [], "a filled cache opens no game file"
    forget(index)                                         # and again in the same process
    with opened() as again:
        assert shape(now(index)) == expected
    assert again == []


def test_1005_what_one_caller_writes_into_its_regions_stays_out_of_the_next_ones(game):
    index = game.index()
    first = regions.read_regions(index.playset)
    regions.name_regions(first, lambda keys: {key: "named " + key for key in keys})
    first[1].provinces.append(99)
    assert first[1].name == "named STRATEGICREGION_1"
    second = regions.read_regions(index.playset)
    assert second[1].name == "" and second[1].provinces == [1, 2, 5] and second[1] is not first[1]
    assert shape(second) == shape(before.read_regions(index))


# --- a file that changed is read again, and no other -------------------------------------------

#: reader -> (the file to change, the text that goes, the text that comes)
CHANGES = {
    "focus_info.raw": ("game/common/national_focus/denmark.txt", "cost = 7", "cost = 12"),
    "pathchoice._focus_blocks": ("game/common/national_focus/sweden.txt", "add_political_power = 50",
                                 "add_political_power = 75"),
    "pathchoice._tree": ("game/localisation/english/more_l_english.yml", '"Army Reform"',
                         '"Army Reform, renamed"'),
    "pathchoice._all_localisation": ("mod/localisation/english/replace/mod_l_english.yml", "by the mod",
                                     "by the mod, again"),
    "savescan._all_loc": ("game/localisation/english/replace/r_l_english.yml", "replaced", "replaced twice"),
    "spirits._ideas": ("game/common/dynamic_modifiers/dyn.txt", "SWE_plan_goods", "SWE_plan_consumer_goods"),
    "dlc_page.mission_ids": ("mod/common/decisions/zz_mod_decisions.txt", "SWE_winter_readiness",
                             "SWE_winter_preparations"),
    "DivisionNames.from_playset": ("game/common/units/names_divisions/SWE_names.txt", "Kavalleribrigaden",
                                   "Kavalleriregementet"),
    "regions.read_regions": ("game/map/strategicregions/2-Baltic.txt", "3 4 1", "3 4 1 2 5"),
}


def rewrite(path: Path, old: str, new: str) -> None:
    """``old`` becomes ``new`` in the file, which is two seconds newer for it (a file system
    that keeps whole seconds sees the change too)."""
    text = path.read_text(encoding="utf-8")
    assert text.count(old) >= 1, (path.name, old)
    stat = path.stat()
    path.write_text(text.replace(old, new), encoding="utf-8")
    os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns + 2_000_000_000))


@pytest.mark.parametrize("name", NAMES_OF)
def test_1005_a_file_that_changed_is_read_again_and_no_other(name, game, opened, tmp_path):
    now, was = READERS[name]
    index = primed(game.index())
    first = shape(now(index))
    assert first == shape(was(index))
    relative, old, new = CHANGES[name]
    rewrite(tmp_path / relative, old, new)
    restart(index)
    with opened() as reads:
        second = shape(now(index))
    assert reads == [relative]
    assert second == shape(was(index)) and second != first
    restart(index)
    with opened() as reads:
        assert shape(now(index)) == second
    assert reads == []


def test_1005_the_definitions_are_read_again_when_they_change(game, opened, tmp_path):
    index = game.index()
    assert regions.read_regions(index.playset)[2].sea
    rewrite(tmp_path / "game/map/definition.csv", "3;30;0;0;sea", "3;30;0;0;land")
    restart(index)
    with opened() as reads:
        found = regions.read_regions(index.playset)
    assert reads == ["game/map/definition.csv"] and not found[2].sea       # one sea province of three
    assert shape(found) == shape(before.read_regions(index))


def test_1005_a_file_that_is_new_to_the_playset_is_the_only_one_read(game, opened, tmp_path):
    index = primed(game.index())
    for name in NAMES_OF:
        READERS[name][0](index)
    added = {
        "game/common/national_focus/zz_new.txt": DANISH_FOCUSES.replace("DEN_dig_in", "DEN_new_focus"),
        "game/common/ideas/zz_new.txt": LATER_IDEAS.replace("SWE_iron_exports", "SWE_new_idea"),
        "game/common/decisions/zz_new.txt": MORE_DECISIONS.replace("SWE_winter_readiness", "SWE_new_mission"),
        "game/common/units/names_divisions/zz_new.txt": NAMES.replace("SWE_CAV_01", "SWE_NEW_01"),
        "game/map/strategicregions/4-New.txt": SEA_REGION.replace("id=2", "id=4"),
    }
    for relative, text in added.items():
        (tmp_path / relative).write_text(text, encoding="utf-8")
    restart(index)
    with opened() as reads:
        assert "DEN_new_focus" in focus_info.raw(index)
        assert "SWE_new_idea" in spirits._ideas(index)
        assert "SWE_new_mission" in dlc_page.mission_ids(index)
        assert "SWE_NEW_01" in DivisionNames.from_playset(index.playset).groups
        assert 4 in regions.read_regions(index.playset)
    assert sorted(reads) == sorted(added)
    for name in ("focus_info.raw", "spirits._ideas", "dlc_page.mission_ids", "DivisionNames.from_playset",
                 "regions.read_regions"):
        forget(index)
        assert shape(READERS[name][0](index)) == shape(READERS[name][1](index)), name


# --- a file that cannot be read ----------------------------------------------------------------

LATE_FOCUSES = """shared_focus = {
\tid = SHR_army_reform
\tcost = 2
\tcompletion_reward = { army_experience = 50 }
}
"""
LATE = "game/common/national_focus/zz_late.txt"

#: reader -> (the file that cannot be read, what the reader did about one before #1005). The
#: focus files' is one the index has not parsed: a focus file it cannot read stops the index.
LOCKED = {
    "focus_info.raw": (LATE, "skips it"),
    "pathchoice._focus_blocks": (LATE, "skips it"),
    "pathchoice._tree": (LATE, "skips it"),
    "pathchoice._all_localisation": ("game/localisation/english/more_l_english.yml", "fails"),
    "savescan._all_loc": ("game/localisation/english/more_l_english.yml", "skips it"),
    "spirits._ideas": ("game/common/ideas/sweden.txt", "skips it"),
    "dlc_page.mission_ids": ("game/common/decisions/missions.txt", "skips it"),
    "DivisionNames.from_playset": ("game/common/units/names_divisions/SWE_names.txt", "fails"),
    "regions.read_regions": ("game/map/strategicregions/1-Svealand.txt", "fails"),
}


@pytest.fixture
def lock(monkeypatch):
    """``lock(path)``: reading that file's text is refused, as a file another program holds;
    ``lock(None)`` lets it be read again. ``lock.refused`` counts the refusals."""
    held: list[Path | None] = [None]
    real = Path.read_text

    def read_text(self, *args, **kwargs):
        if held[0] is not None and os.path.realpath(self) == os.path.realpath(held[0]):
            hold.refused += 1
            raise PermissionError(13, "Permission denied", str(self))
        return real(self, *args, **kwargs)

    def hold(path) -> None:
        held[0] = path

    hold.refused = 0
    monkeypatch.setattr(Path, "read_text", read_text)
    return hold


def outcome(reader, index):
    try:
        return shape(reader(index))
    except OSError as exc:
        return f"fails: {type(exc).__name__}"


@pytest.mark.parametrize("name", NAMES_OF)
def test_1005_a_file_that_cannot_be_read_is_handled_as_before_and_not_kept(name, game, opened, lock,
                                                                           tmp_path, monkeypatch):
    now, was = READERS[name]
    relative, did = LOCKED[name]
    index = primed(game.index())
    if relative == LATE:
        (tmp_path / LATE).write_text(LATE_FOCUSES, encoding="utf-8")
    whole = shape(was(index))
    lock(tmp_path / relative)
    without = outcome(was, index)
    assert without != whole
    assert (without == "fails: PermissionError") == (did == "fails"), "what the old loop did"
    monkeypatch.setenv(gencache.ENV_OFF, "0")
    forget(index)
    assert outcome(now, index) == without, "the cache off"
    monkeypatch.delenv(gencache.ENV_OFF)
    restart(index)
    assert outcome(now, index) == without, "an empty cache"
    restart(index)
    refused = lock.refused
    assert outcome(now, index) == without, "a filled cache"
    assert lock.refused == refused + 1, "the file is tried again at the next start, and refused again"
    lock(None)
    restart(index)
    with opened() as reads:
        assert shape(now(index)) == whole, "nothing of the refused read was kept"
    assert relative in reads
    if did == "skips it":
        assert reads == [relative], "the files that were read are not read again"


#: reader -> a file it has read by the time the file cannot be opened
HELD = {**{name: relative for name, (relative, _did) in LOCKED.items()},
        "focus_info.raw": "game/common/national_focus/denmark.txt",
        "pathchoice._focus_blocks": "game/common/national_focus/00_shared.txt",
        "pathchoice._tree": "game/common/national_focus/00_shared.txt"}


@pytest.mark.parametrize("name", NAMES_OF)
def test_1005_an_unchanged_file_read_at_an_earlier_start_is_not_opened_so_a_lock_on_it_does_not_show(
        name, game, opened, lock, tmp_path):
    """The one case that differs from before, and by design: the cache answers for a file by its
    size and time without opening it, so a file that is as it was and happens to be held by
    another program is not skipped (or an error) for that start, as it was when every start
    read it. A file that changed, or that no start has read, is opened, and handled as before
    (the test above)."""
    now, was = READERS[name]
    index = primed(game.index())
    whole = shape(now(index))
    assert whole == shape(was(index))
    lock(tmp_path / HELD[name])
    assert outcome(was, index) != whole, "the old loop needs the file"
    restart(index)
    with opened() as reads:
        assert outcome(now, index) == whole
    assert reads == []


def test_1005_a_focus_file_whose_constants_cannot_be_read_is_skipped_each_time(game, opened, tmp_path):
    """``@x = 1.2.3`` is no number: the text reader leaves the file out, as before, and tries it
    at every start; the parse of the same file (the path choice's) takes it, as before."""
    broken = tmp_path / "game/common/national_focus/broken.txt"
    broken.write_text("@x = 1.2.3\n" + DANISH_FOCUSES.replace("danish_focus", "broken_focus")
                      .replace("DEN_dig_in", "DEN_broken"), encoding="utf-8")
    for round_ in range(2):
        index = primed(game.index())
        with opened() as reads:
            raw = focus_info.raw(index)
        assert "DEN_broken" not in raw and shape(raw) == shape(before.raw(index))
        assert ("game/common/national_focus/broken.txt" in reads) and (round_ == 0 or len(reads) == 1)
        blocks = pathchoice._focus_blocks(index, {"broken_focus"})
        assert [b["id"] for b in blocks] == ["DEN_broken", "SHR_air_reform"]
        assert shape(blocks) == shape(before.focus_blocks(index, {"broken_focus"}))
        restart(index)


def test_1005_a_file_that_is_gone_when_its_turn_comes_is_skipped_and_read_once_it_is_back(tmp_path,
                                                                                          monkeypatch):
    monkeypatch.delenv(gencache.ENV_OFF, raising=False)
    monkeypatch.setenv(gencache.ENV_DIR, str(tmp_path / "cache"))
    here = tmp_path / "ideas.txt"
    gone = tmp_path / "gone.txt"
    here.write_text(IDEAS, encoding="utf-8")
    files = {"common/ideas": [here, gone], "common/national_focus": [gone], "localisation": []}
    index = SimpleNamespace(playset=SimpleNamespace(layered=lambda folder, *a: files.get(folder, [])))
    forget()
    assert list(spirits._ideas(index)) == ["SWE_industry_idea", "SWE_neutral_tradition", "civilian_economy",
                                           "war_economy"]
    assert focus_info.raw(index) == {}
    gone.write_text(LATER_IDEAS, encoding="utf-8")
    restart(index)
    assert "SWE_iron_exports" in spirits._ideas(index)
    forget()


# --- the loop over files, by itself ------------------------------------------------------------


def test_1005_of_files_keeps_the_order_leaves_out_a_skipped_file_and_writes_at_the_end(tmp_path, monkeypatch):
    monkeypatch.delenv(gencache.ENV_OFF, raising=False)
    monkeypatch.setenv(gencache.ENV_DIR, str(tmp_path / "cache"))
    paths = [tmp_path / f"{n}.txt" for n in ("c", "a", "b")]
    for path in paths:
        path.write_text(path.stem * 3, encoding="utf-8")
    calls: list[str] = []

    def read(path):
        calls.append(path.name)
        if path.stem == "a" and len(calls) <= 3:
            raise gencache.Skip(str(path))
        return [path.read_text(encoding="utf-8")]

    assert gencache.of_files("t1005", paths, read) == [["ccc"], ["bbb"]]
    assert calls == ["c.txt", "a.txt", "b.txt"]
    assert list((tmp_path / "cache" / "bundles").glob("t1005-*.pkl")), "the new entries are on disk"
    gencache._BUNDLES.clear()
    got = gencache.of_files("t1005", paths, read)
    assert got == [["ccc"], ["aaa"], ["bbb"]] and calls[3:] == ["a.txt"]    # the skipped one only
    got[0].append("a caller's own")
    assert gencache.of_files("t1005", paths, read) == [["ccc"], ["aaa"], ["bbb"]] and len(calls) == 4

    def fails(path):
        raise ValueError("not the cache's to catch")

    with pytest.raises(ValueError):
        gencache.of_files("t1005b", paths, fails)
    monkeypatch.setenv(gencache.ENV_OFF, "0")
    assert gencache.of_files("t1005", paths, read) == [["ccc"], ["aaa"], ["bbb"]] and len(calls) == 7


# --- a restart: another process ---------------------------------------------------------------

START = r'''
import builtins, hashlib, json, os, sys
from pathlib import Path

sys.path.insert(0, sys.argv[3])
import test_1005_static_parses as T
from hoi4_harness import gencache

root = Path(sys.argv[1])
index = T.primed(T.index_of(root / "game", root / "mod"))
top = os.path.realpath(root)
reads = []
real_open, real_path_open = builtins.open, Path.open


def note(target):
    if isinstance(target, int):
        return
    path = os.path.realpath(os.fspath(target))
    if path.startswith(top + os.sep) and not path.startswith(os.path.join(top, "cache") + os.sep):
        reads.append(os.path.relpath(path, top).replace("\\", "/"))


def spy_open(file, *a, **k):
    note(file)
    return real_open(file, *a, **k)


def spy_path_open(self, *a, **k):
    note(self)
    return real_path_open(self, *a, **k)


builtins.open, Path.open = spy_open, spy_path_open
before_stats = gencache.stats()
marks = {}
for name in T.NAMES_OF:
    text = json.dumps(T.shape(T.READERS[name][0](index)), sort_keys=True)
    marks[name] = hashlib.sha256(text.encode("utf-8")).hexdigest()
builtins.open, Path.open = real_open, real_path_open
after = gencache.stats()
print(json.dumps({"marks": marks, "reads": sorted(set(reads)), "times_read": len(reads),
                  "hits": after["hits"] - before_stats["hits"],
                  "misses": after["misses"] - before_stats["misses"]}))
'''


def _start(tmp_path: Path, cache: Path | None) -> dict:
    script = tmp_path / "start_1005.py"
    script.write_text(START, encoding="utf-8")
    env = {k: v for k, v in os.environ.items() if not k.startswith("ANTHROPIC")}
    env["PYTHONPATH"] = str(HERE.parent / "src")
    if cache is None:
        env[gencache.ENV_OFF] = "0"
    else:
        env.pop(gencache.ENV_OFF, None)
        env[gencache.ENV_DIR] = str(cache)
    done = subprocess.run([sys.executable, str(script), str(tmp_path), "-", str(HERE)],
                          capture_output=True, text=True, env=env, timeout=600)
    assert done.returncode == 0, done.stderr[-3000:]
    return json.loads(done.stdout.strip().splitlines()[-1])


def test_1005_a_restart_with_nothing_changed_opens_no_game_file_and_gives_the_same(tmp_path):
    build_game(tmp_path)
    off = _start(tmp_path, None)
    cold = _start(tmp_path, tmp_path / "cache")
    warm = _start(tmp_path, tmp_path / "cache")
    assert off["marks"] == cold["marks"] == warm["marks"] and len(off["marks"]) == len(NAMES_OF)
    assert off["hits"] == off["misses"] == 0 and off["times_read"] > cold["times_read"]
    # an empty cache reads each file once, though several readers want the focus and the text files
    assert cold["reads"] == off["reads"] and cold["times_read"] == len(cold["reads"]) >= 15
    assert cold["misses"] >= len(cold["reads"])
    assert warm["reads"] == [] and warm["misses"] == 0 and warm["hits"] > cold["hits"]
