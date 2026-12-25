"""#575: with no brief, the situation read from the files covers a total-conversion mod: its start
date (the playset's default bookmark when it has none on the asked date), the mods and the
bookmark's own text, the intro events fired at game start, the country's decision categories,
custom windows and balance of power bars, its name under its ideology and the mod's game rules.

The fixture mod (tests/fixtures/mod_situation) sits on the demo install; the last tests read the
installed workshop copies of KaiserreduX, TNO and Old World Blues and skip without them."""

from __future__ import annotations

import os
import time
from pathlib import Path

import pytest

from hoi4_harness import situation
from hoi4_harness.fakegame import write_demo_playset
from hoi4_harness.identifiers import IdentifierIndex, Playset
from test_467_llm_in_charge import _index as _vanilla_index

MOD = Path(__file__).parent / "fixtures" / "mod_situation"


def _index(tmp_path: Path, mod: Path = MOD) -> IdentifierIndex:
    game = write_demo_playset(tmp_path / "game")
    return IdentifierIndex.build(Playset.from_paths(game, [mod]))


@pytest.fixture(scope="module")
def ger(tmp_path_factory) -> str:
    return situation.situation_text(_index(tmp_path_factory.mktemp("mod")), "GER", "1936")


# --- (a) the start date --------------------------------------------------------------------------


def test_575_a_no_bookmark_on_the_asked_date_takes_the_default_bookmark(ger):
    assert ("Start date 1962.1.1 (inferred: the playset has no bookmark on 1936.1.1, so the start is "
            "the bookmark marked default, 1962.1.1).") in ger
    # the default bookmark's entry, not the earlier 1955 one
    assert ("Bookmark text (the country-select screen): The Fuhrer is dying and his heirs sharpen "
            "their knives.") in ger
    assert "A triumphant Reich" not in ger
    assert "Focuses the bookmark features: GER_succession (The Succession)" in ger
    # the history blocks applied are those up to 1962, not 1936 and not 1970
    assert "Parties at the start (history file): National Socialist 80% ruling; Democratic 20%" in ger
    assert "Succession Crisis [ger_succession_crisis]: Four factions wait for the Fuhrer to die." in ger
    assert "ger_too_late" not in ger and "From the Future" not in ger


def test_575_a_a_year_picks_that_years_bookmark_and_a_present_date_is_kept(tmp_path):
    index = _index(tmp_path)
    when, book, note = situation.start_bookmark(index, "1955")
    assert when == (1955, 1, 1) and book["name"] == "FTC_EARLY_NAME" and note == ""
    early = situation.situation_text(index, "GER", "1955")
    assert "Start date" not in early and "A triumphant Reich" in early
    assert "Succession Crisis" not in early          # its 1962 block is after the start
    # a playset with a bookmark on the asked date keeps it, with no inferred note (#467's vanilla case)
    vanilla = _vanilla_index(tmp_path / "v")
    assert situation.start_bookmark(vanilla, "1936")[0] == (1936, 1, 1)
    text = situation.situation_text(vanilla, "SWE", "1936")
    assert "Start date" not in text and "Sweden watches the Baltic" in text
    # what start_completed reads follows the same date
    assert situation.start_completed(index, "GER", "1936") == []


# --- (b) mods and bookmark ------------------------------------------------------------------------


def test_575_b_the_mods_and_the_bookmark_name_and_description(ger, tmp_path):
    assert "Mods loaded, in load order (descriptor.mod): Fixture Total Conversion 2.1" in ger
    assert ("Bookmark (the start-date screen): The Long Night: Twenty years after the war, the Reich "
            "rots from within.") in ger
    vanilla = situation.situation_text(_vanilla_index(tmp_path), "SWE", "1936")
    assert "Mods loaded, in load order (descriptor.mod): none, the base game" in vanilla


# --- (c) intro events -----------------------------------------------------------------------------


def test_575_c_intro_events_that_reach_the_country_are_listed_with_their_text(ger):
    line = next(x for x in ger.splitlines() if x.startswith("Events fired at the game's start"))
    # a tag scope, an every_country limited to the tag, a scripted effect, the history file, a news event
    assert ("ftc_intro.1 (event, on_startup, names the country, after 1 day) 'The Fuhrer Collapses': "
            "The Fuhrer has fallen ill at the Berghof.") in line
    assert "ftc_intro.2 (event, on_startup, names the country) 'A Tense Morning'" in line
    assert "ftc_intro.4 (event, on_startup, names the country) 'Setup Complete'" in line
    assert "ftc_intro.3 (event, history file, names the country) 'The Heirs Gather': Four men" in line
    assert ("ftc_news.1 (news, on_startup) 'The World in 1962': Three powers glare across a cold "
            "world.") in line
    # another tag's, one behind a condition the files cannot settle, and one after the start: not
    for gone in ("ftc_fin.1", "ftc_fin.2", "ftc_rule.1", "ftc_intro.9"):
        assert gone not in line, gone
    # the country's own come before the news, and those at once before a delayed one
    assert line.index("ftc_intro.3") < line.index("ftc_news.1")
    assert line.index("ftc_intro.2") < line.index("ftc_intro.1") < line.index("ftc_news.1")


def test_575_c_the_other_country_gets_its_own(tmp_path):
    index = _index(tmp_path)
    fired = {ident for _k, ident, _w in situation.intro_events(index, "FIN", (1962, 1, 1))}
    assert {"ftc_fin.1", "ftc_fin.2", "ftc_news.1"} <= fired
    assert not fired & {"ftc_intro.1", "ftc_intro.2", "ftc_intro.4", "ftc_rule.1"}


# --- (d) the country's mechanics --------------------------------------------------------------------


def test_575_d_decision_categories_windows_and_balance_of_power(ger):
    assert ("Decision categories GER can see (common/decisions; inferred from their tag tests, the "
            "country's own first; 1 of 1 are written for it): The Succession Struggle "
            "[GER_succession_category]: Back a faction before the Fuhrer dies.") in ger
    assert ("Custom windows written for GER (common/scripted_guis; inferred from their tag tests): "
            "GER_succession_window (Succession Board)") in ger
    assert "Party against Army [GER_succession_bop]: The Party against The Wehrmacht" in ger
    for other in ("Winter Preparations", "FIN_winter_category", "FIN_winter_window", "Winter Board",
                  "FIN_winter_bop", "Snow against Ice"):
        assert other not in ger, other


# --- (e) name and game rules ------------------------------------------------------------------------


def test_575_e_the_country_name_under_its_ideology_and_the_mods_game_rules(ger):
    assert ("Country name under its ruling ideology (localisation GER_national_socialism): Greater "
            "Germanic Reich (the Greater Germanic Reich)") in ger
    assert ("Game rules the mods add (common/game_rules; set on the game-rules screen, the settings "
            "chosen are not read), 1 in all: Nuclear War Allowed") in ger


# --- (f) guarded and bounded ------------------------------------------------------------------------


def test_575_f_a_failing_reader_or_a_broken_file_leaves_the_rest(tmp_path, monkeypatch):
    index = _index(tmp_path)

    def broken(*_a, **_k):
        raise RuntimeError("unreadable")

    monkeypatch.setattr(situation, "intro_events", broken)
    monkeypatch.setattr(type(index.mod_context()), "decision_for", broken)
    text = situation.situation_text(index, "GER", "1936")
    assert "Events fired at the game's start" not in text and "Decision categories" not in text
    for kept in ("Start date 1962.1.1", "Mods loaded", "The Long Night", "Greater Germanic Reich",
                 "Succession Board", "Party against Army", "Nuclear War Allowed", "no start save"):
        assert kept in text, kept
    monkeypatch.undo()
    # a broken on_actions file: the history file's intro event still shows
    mod = tmp_path / "mod"
    import shutil

    shutil.copytree(MOD, mod)
    (mod / "common/on_actions/ftc_on_actions.txt").write_bytes(b"on_actions = { on_startup = { \xff{{")
    text = situation.situation_text(_index(tmp_path / "b", mod), "GER", "1936")
    assert "ftc_intro.3 (event, history file" in text and "The Long Night" in text


def test_575_f_the_section_is_cut_to_the_cap_and_keeps_its_frame(tmp_path, monkeypatch):
    index = _index(tmp_path)
    monkeypatch.setattr(situation, "SITUATION_MAX", 1500)
    text = situation.situation_text(index, "GER", "1936")
    assert len(text) <= 1500
    lines = text.splitlines()
    assert lines[0].startswith("Situation of GER at the start") and lines[-1].startswith("The world")
    monkeypatch.setattr(situation, "SITUATION_MAX", 400)
    tiny = situation.situation_text(index, "GER", "1936")
    assert len(tiny) <= 400 and tiny.splitlines()[-1].startswith("The world")


# --- (g) the installed mods -------------------------------------------------------------------------

INSTALL = Path(os.environ.get("HOI4_GAME_DIR")
               or "C:/Program Files (x86)/Steam/steamapps/common/Hearts of Iron IV")
WORKSHOP = INSTALL.parent.parent / "workshop" / "content" / "394360"
REAL = {"kx": "2076426030", "tno": "2438003901", "owb": "2265420196"}


def _real(key: str) -> IdentifierIndex:
    mod = WORKSHOP / REAL[key]
    if not (INSTALL / "common").is_dir() or not (mod / "descriptor.mod").is_file():
        pytest.skip(f"{mod} is not installed here")
    return IdentifierIndex.build(Playset.from_paths(INSTALL, [mod]))


def test_575_g_kaiserredux_germany_and_a_minor():
    index = _real("kx")
    started = time.time()
    ger = situation.situation_text(index, "GER", "1936")
    assert "Mods loaded, in load order (descriptor.mod): KaiserreduX" in ger
    assert "Start date" not in ger           # KX starts on 1936.1.1, the asked date
    assert "Bookmark (the start-date screen): Legacy of the Weltkrieg" in ger
    assert "Country name under its ruling ideology (localisation GER_" in ger
    assert ("gerdom.1 (event, history file, names the country, after 2 hours) 'The Ascension of the "
            "Adler'") in ger
    assert "[GER_kaiserwaffe_category]" in ger and "GER_KAISERWAFFE_DECISION_UI" in ger
    arg = situation.situation_text(index, "ARG", "1936")
    assert "argcar.1 (event, history file, names the country" in arg and "'Status of Argentina'" in arg
    assert "[ARG_autarky_decisions]" in arg and "GER_kaiserwaffe" not in arg
    assert len(ger) <= situation.SITUATION_MAX and len(arg) <= situation.SITUATION_MAX
    assert time.time() - started < 180


def test_575_g_the_new_order_germany():
    index = _real("tno")
    ger = situation.situation_text(index, "GER", "1936")
    assert "Mods loaded, in load order (descriptor.mod): The New Order: Last Days of Europe" in ger
    assert "Start date 1962.1.1 (inferred: the playset has no bookmark on 1936.1.1" in ger
    assert "Bookmark text (the country-select screen):" in ger
    assert "[GER_power_struggle_category]" in ger or "[GER_BoP_category]" in ger
    assert "Events fired at the game's start that reach this country" in ger
    assert len(ger) <= situation.SITUATION_MAX


def test_575_g_old_world_blues_ncr():
    index = _real("owb")
    ncr = situation.situation_text(index, "NCR", "1936")
    assert "Mods loaded, in load order (descriptor.mod): Old World Blues" in ncr
    assert "Start date 2275.1.1 (inferred: the playset has no bookmark on 1936.1.1" in ncr
    assert "Bookmark text (the country-select screen):" in ncr
    assert "[NCR_presidential_declarations]" in ncr or "[NCR_anti_corruption_campaigns]" in ncr
    assert len(ncr) <= situation.SITUATION_MAX


# --- review 12-25: the walker's edges --------------------------------------------------------------


def _reached(script: str, tag: str = "GER") -> dict[str, tuple[bool, bool]]:
    from hoi4_harness.modcontext import script as S

    hits: list = []
    situation._fired(S.parse(script), tag, {"GER", "ITA", "POL", "FIN"}, None, {}, hits)
    return {ident: (named, cond) for _k, ident, named, cond, _d in hits}


def test_575_c_else_chains_scope_triggers_chances_and_scope_changes():
    # an else after a branch ruled out for the tag is certain; after one naming it, never
    got = _reached("if = { limit = { tag = ITA } country_event = ita.1 } else = { country_event = gen.1 }")
    assert got == {"gen.1": (False, False)}
    assert _reached("if = { limit = { tag = GER } country_event = g.1 } else = { country_event = o.1 }") \
        == {"g.1": (True, False)}
    # a tag test inside a scope trigger is about another country
    assert _reached("every_country = { limit = { any_neighbor_country = { tag = GER } } "
                    "country_event = nb.1 }") == {}
    # a chance, and one random country, are conditions
    assert _reached("random = { chance = 10 country_event = r.1 }") == {}
    assert _reached("random = { chance = 10 GER = { country_event = r.2 } }") == {"r.2": (True, True)}
    assert _reached("random_country = { country_event = x.1 }") == {}
    # another country's scope that picks this one again
    assert _reached("POL = { every_country = { limit = { tag = GER } country_event = p.1 } }") \
        == {"p.1": (True, False)}
    assert _reached("POL = { country_event = p.2 news_event = p.3 }") == {"p.3": (False, False)}


def test_575_f_an_unknown_tag_reads_as_nothing_and_a_missing_year_says_so(tmp_path):
    vanilla = _vanilla_index(tmp_path)
    assert situation.situation_text(vanilla, "QQQ", "1936") == ""
    when, _book, note = situation.start_bookmark(vanilla, "1962")
    assert when == (1936, 1, 1) and note.startswith("inferred: the playset has no bookmark in 1962")
