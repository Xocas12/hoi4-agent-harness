"""The world file: a tree of Markdown built from a synthetic save and a synthetic game.log.

The save is test_world_full's (Sweden at war with Germany, two factions, a guarantee, a subject);
the log is a handful of LLM Bridge lines. Sweden is the LLM's country, Germany the person's.
"""

from __future__ import annotations

import os

import pytest

from hoi4_harness import world_file as WF
from orders_helpers import load_layer, write_grid_game
from test_world_full import full_save

#: Germany's guarantee of Austria in the save, and the same block as an embargo on Sweden.
GUARANTEE = 'guarantee={\n\t\t\t\t\t\tfirst="GER"\n\t\t\t\t\t\tsecond="AUS"'
EMBARGO = 'embargo={\n\t\t\t\t\t\tfirst="GER"\n\t\t\t\t\t\tsecond="SWE"'


def log_lines(day="1936.03.05", focus="SWE_rearm", army_intel=50, extra=()):
    stamp = f"[10:00:00][{day}.12]: LLMB|v5|"
    return "".join(stamp + line + "\n" for line in (
        "state|date=x|tag=SWE|pp=42|stab=63|ws=18|civ=12|mil=5|doc=2|mp=50000|ai=1|techs=10|rslots=2|surr=0",
        f"focus|tag=SWE|id={focus}",
        "research|tag=SWE|id=radio",
        f"intel|tag=SWE|of=GER|civ=50|army={army_intel}|navy=50|air=50",
        "tension|tag=SWE|threat=12.5",
        *extra))


def with_ledger(text, civ=50, army=50, navy=50, air=50):
    """The save with Sweden's intel ledger on Germany (the save's country order is SWE, GER:
    entry 0 is a placeholder, 1 is SWE, 2 is GER). The gates read this, never the log line."""
    block = ("\t\tintel={\n\t\t\tintel={\n\t\t\t\t{\n\t\t\t\t}\n\t\t\t\t{\n\t\t\t\t}\n"
             f"\t\t\t\t{{\n\t\t\t\t\tcivilian={civ}\n\t\t\t\t\tarmy={army}\n"
             f"\t\t\t\t\tnavy={navy}\n\t\t\t\t\tairforce={air}\n\t\t\t\t}}\n\t\t\t}}\n\t\t}}\n")
    return text.replace("\n\tSWE={\n", "\n\tSWE={\n" + block, 1)


@pytest.fixture
def game(tmp_path):
    """A game folder: the map, a save folder with one autosave, a game.log, country names."""
    root = tmp_path / "game"
    layer = load_layer(write_grid_game(root))
    saves = tmp_path / "save games"
    saves.mkdir()
    (saves / "autosave.hoi4").write_text(with_ledger(full_save()), encoding="utf-8")
    log = tmp_path / "game.log"
    log.write_text(log_lines(), encoding="utf-8")
    loc = root / "localisation" / "english"
    loc.mkdir(parents=True, exist_ok=True)
    (loc / "countries_l_english.yml").write_text(
        'l_english:\n GER:0 "Germany"\n SWE:0 "Sweden"\n NOR:0 "Norway"\n', encoding="utf-8")
    return {"root": root, "layer": layer, "saves": saves, "log": log, "out": tmp_path / "world"}


def build(game, **kwargs):
    world = WF.WorldFile(game["out"], "SWE", "GER", save_dir=game["saves"], log_path=game["log"],
                         game_dir=game["root"], layer=game["layer"], **kwargs)
    report = world.refresh()
    return world, report


def read(game, path):
    return (game["out"] / path).read_text(encoding="utf-8")


def new_save(game, text, day="1936.4.1.12"):
    """The game wrote the next autosave: a later date, and a later modification time."""
    path = game["saves"] / "autosave.hoi4"
    path.write_text(text.replace('date="1936.3.1.12"', f'date="{day}"'), encoding="utf-8")
    later = path.stat().st_mtime + 60
    os.utime(path, (later, later))


# --- the layout ---------------------------------------------------------------------------------


def test_every_file_says_where_it_came_from_and_the_index_lists_it(game):
    world, report = build(game)
    assert world.error is None
    index = read(game, "INDEX.md")
    assert index.startswith("# World file: you play Sweden (SWE); a person plays Germany (GER)")
    assert "LOG sections are live to 1936-03-05" in index
    assert "SAVE sections are the autosave of 1936-03-01, 4 days old" in index
    files = sorted(str(p.relative_to(game["out"])).replace("\\", "/") for p in game["out"].rglob("*.md"))
    assert {"INDEX.md", "changes.md", "events.md", "you/now.md", "you/army.md", "world/wars.md",
            "world/countries.md", "countries/GER.md", "countries/SWE.md"} <= set(files)
    for path in files:
        if path == "INDEX.md":
            continue
        head = read(game, path).splitlines()
        assert head[0].startswith("# "), path
        assert head[1].startswith("source: ") and " | as of " in head[1] and head[1].endswith(path), path
        if not path.startswith("countries/"):
            # past INDEX_CHARS the index folds the registered pages into one "more pages:" line
            # (its level 4); a page named there is listed too (#577 tipped this fixture over)
            folded = (index.split("\nmore pages: ", 1)[1].split("\n", 1)[0].split()
                      if "\nmore pages: " in index else [])
            assert f"\n{path}" in index or path in folded, f"{path} is not in the index"
    assert "source: log | as of 1936-03-05" in read(game, "you/now.md")
    assert "source: save | as of 1936-03-01" in read(game, "you/politics.md")
    assert report.files == len(files) and report.written == len(files)
    assert report.index_chars == len(index) <= WF.INDEX_CHARS


def test_the_index_names_the_person_first_and_says_how_to_look(game):
    build(game)
    index = read(game, "INDEX.md")
    countries = index.split("## Countries", 1)[1]
    assert countries.splitlines()[1].startswith("- GER Germany (the person): fascism; axis; AT WAR WITH YOU")
    assert '{"view": "file", "id": "GER"}' in index and '"view": "find"' in index


def test_the_public_world_is_grouped_not_one_sentence_per_fact(game):
    assert GUARANTEE in full_save()
    (game["saves"] / "autosave.hoi4").write_text(full_save().replace(GUARANTEE, EMBARGO), encoding="utf-8")
    build(game)
    wars = read(game, "world/wars.md")
    assert "- GER vs SWE (since 1939-09-01)" in wars
    treaties = read(game, "world/treaties.md")
    assert "## embargoes\n- GER: SWE" in treaties
    assert "guarantees" not in treaties            # Norway and Austria have no army: not on the map
    factions = read(game, "world/factions.md")
    assert "- axis (fascism): Germany (GER), ITA (ITA)" in factions
    table = read(game, "world/countries.md")
    assert "SWE Sweden (YOU) | democratic | nordic | - | GER |" in table


# --- intel --------------------------------------------------------------------------------------


@pytest.mark.parametrize("army_intel, shown", [(2, "at least 2 seen"), (90, "2")])
def test_a_foreign_army_is_shown_as_the_readers_intel_allows(game, army_intel, shown):
    # Germany has 2 divisions, both next to Swedish land. Under 5% army intel the reader knows
    # only the ones it sees on the map (world.py's wording); from 70% it knows the total. The
    # level comes from the save's ledger; the log line says the opposite and is ignored (F1).
    (game["saves"] / "autosave.hoi4").write_text(with_ledger(full_save(), army=army_intel),
                                                 encoding="utf-8")
    game["log"].write_text(log_lines(army_intel=100 - army_intel), encoding="utf-8")
    build(game)
    page = read(game, "countries/GER.md")
    assert f"divisions: {shown} |" in page
    row = next(line for line in read(game, "world/countries.md").splitlines() if line.startswith("GER "))
    assert row.split(" | ")[5] == shown
    assert f"army {army_intel}%" in page


def test_a_range_never_prints_the_true_number_alone(game):
    build(game)                                                    # army intel 50%: an estimate
    page = read(game, "countries/GER.md")
    line = next(ln for ln in page.splitlines() if ln.startswith("divisions: "))
    shown = line.split("divisions: ", 1)[1].split(" |")[0]
    assert shown != "2" and ("-" in shown or shown.startswith("~"))
    assert "army 50% (estimate)" in page


def test_the_save_ledger_covers_countries_the_log_has_no_line_for(tmp_path):
    save = tmp_path / "s.hoi4"
    save.write_text('HOI4txt\ndate="1936.3.1.12"\ncountries={\n\tSWE={\n\t\tintel={\n\t\t\tintel={\n'
                    '\t\t\t\t{\n\t\t\t\t}\n\t\t\t\t{\n\t\t\t\t\tcivilian=40\n\t\t\t\t\tarmy=7.5\n'
                    '\t\t\t\t\tnavy=30\n\t\t\t\t\tairforce=10\n\t\t\t\t}\n\t\t\t}\n\t\t}\n\t}\n}\n',
                    encoding="utf-8")
    ledger = WF.read_ledger(save, "SWE", ["GER", "SWE"])
    assert set(ledger) == {"GER"}
    assert (ledger["GER"].civilian, ledger["GER"].army, ledger["GER"].air) == (0.4, 0.075, 0.1)


# --- changes ------------------------------------------------------------------------------------


def test_the_first_build_is_the_baseline_and_an_idle_refresh_writes_nothing(game):
    world, first = build(game)
    assert first.changes == 0
    assert "first look: nothing to compare with yet" in read(game, "INDEX.md")
    settled = world.refresh()          # the first look's front alerts leave INDEX once (#1429)
    assert settled.changes == 0
    stamp = (game["out"] / "you/now.md").stat().st_mtime_ns
    again = world.refresh()
    assert (again.written, again.generation, again.changes) == (0, settled.generation, 0)
    assert (game["out"] / "you/now.md").stat().st_mtime_ns == stamp


def test_what_changed_between_two_saves_and_in_the_log_is_listed_until_it_is_read(game):
    world, _ = build(game)
    world.mark_read()
    changed = full_save().replace("ruling_party=fascism", "ruling_party=democratic").replace(
        GUARANTEE, EMBARGO)
    new_save(game, changed)
    with game["log"].open("a", encoding="utf-8") as handle:
        handle.write(log_lines("1936.04.03", focus="SWE_build_the_fleet", extra=(
            "evt|tag=GER|other=AUS|kind=23|detail=0",)))
    report = world.refresh()
    assert report.generation == 2 and report.changes >= 3
    log = read(game, "changes.md")
    assert "[log] you/now.md: national focus: SWE_rearm -> SWE_build_the_fleet" in log
    assert "[log] events.md: GER annexed AUS" in log
    assert "[save] world/countries.md: ruling ideology of Germany (GER): fascism -> democratic" in log
    assert "[save] world/treaties.md: new: Germany (GER) embargoes Sweden (SWE)" in log
    index = read(game, "INDEX.md")
    since = index.split("## Changed since you last looked", 1)[1].split("## Files", 1)[0]
    assert "(build 1, game date 1936-03-05)" in since
    assert "1936-04-03 [log] GER annexed AUS" in since
    assert "ruling ideology of Germany (GER): fascism -> democratic (world/countries.md)" in since
    assert "\nyou/now.md* |" in index and "- GER* Germany" in index
    world.mark_read()                                   # the model has now seen all of it
    index = read(game, "INDEX.md")
    assert "## Changed since you last looked (build 2, game date 1936-04-03)\n- nothing" in index
    assert "\nyou/now.md |" in index
    assert "GER annexed AUS" in read(game, "changes.md")   # the log keeps it


def test_a_relation_that_ended_is_reported_as_ended(game):
    world, _ = build(game)
    assert "- GER vs SWE" in read(game, "world/wars.md")
    # Dated beyond any telemetry interval after the log (world.LOG_LAG_DAYS): another game's.
    new_save(game, full_save().replace("war_relation=", "old_war="), day="1936.5.1.12")
    world.refresh()
    assert "- GER vs SWE" in read(game, "world/wars.md")     # a save from the future is not read
    with game["log"].open("a", encoding="utf-8") as handle:
        handle.write(log_lines("1936.05.03"))
    world.refresh()
    assert "- GER vs SWE" not in read(game, "world/wars.md")
    assert ("[save] world/wars.md: ended: war between Germany (GER) and Sweden (SWE)"
            in read(game, "changes.md"))


def test_a_number_inside_its_tolerance_is_not_news_until_the_drift_adds_up():
    tol = {"manpower": 1000}
    found, kept = WF.diff_facts({"manpower": 50000}, {"manpower": 50600}, tol)
    assert found == [] and kept == {"manpower": 50000}             # the old reading is remembered
    found, kept = WF.diff_facts(kept, {"manpower": 51200}, tol)
    assert found == ["manpower: 50000 -> 51200"] and kept == {"manpower": 51200}
    found, _ = WF.diff_facts({"law a": True, "focus": "x"}, {"law b": True, "focus": "y"}, {})
    assert found == ["new: law b", "focus: x -> y", "ended: law a"]


def test_a_peace_that_moves_many_states_is_one_line_of_the_feed(game):
    states = [f"evt|tag=SWE|other=GER|kind=26|detail=State {n}" for n in range(30)]
    game["log"].write_text(log_lines(extra=states), encoding="utf-8")
    build(game)
    feed = read(game, "events.md")
    assert feed.count("took control from GER") == 1
    assert "(30 states: State 0, State 1, State 2, State 3, +26 more)" in feed


def test_war_groups_are_two_sides_and_a_three_way_war_is_listed_by_pair():
    pairs = {("CHI", "JAP"): "1937-07-04", ("JAP", "SHX"): "1937-07-05", ("CHI", "MAN"): "1937-07-05"}
    assert WF.war_groups(pairs) == [("1937-07-04", ["CHI", "SHX"], ["JAP", "MAN"])]
    triangle = {("AAA", "BBB"): "1940-01-01", ("BBB", "CCC"): "1940-01-02", ("AAA", "CCC"): "1940-01-03"}
    assert WF.war_groups(triangle) == [("1940-01-01", ["AAA"], ["BBB"]), ("1940-01-02", ["BBB"], ["CCC"]),
                                       ("1940-01-03", ["AAA"], ["CCC"])]


# --- how the model reads it ---------------------------------------------------------------------


def test_lookup_opens_files_by_path_tag_or_name_and_passes_other_views_on(game):
    asked = []
    world, _ = build(game, fallback=lambda view, ident: asked.append((view, ident)) or {"view": view})
    assert world.text() == read(game, "INDEX.md")
    assert world.lookup("file", "you/economy.md")["text"].startswith("# Economy and production")
    assert world.lookup("file", "economy")["id"] == "you/economy.md"
    assert world.lookup("file", "GER")["id"] == "countries/GER.md"
    assert world.lookup("file", "germany")["id"] == "countries/GER.md"
    assert world.lookup("changes", None)["id"] == "changes.md"
    missing = world.lookup("file", "nothing/here.md")
    assert "error" in missing and "you/now.md" in missing["files"]
    found = world.lookup("find", "Jaktflottilj")
    assert found["matches"] >= 1 and found["lines"][0].startswith("you/navy-air.md:")
    assert "error" in world.lookup("find", "a")
    assert world.lookup("odds", None) == {"view": "odds"} and asked == [("odds", None)]


def test_a_long_file_comes_in_pages_cut_at_line_ends():
    text = "\n".join(f"line {n} " + "x" * 90 for n in range(400))
    pages = WF.paginate(text, 12000)
    assert len(pages) > 1 and all(len(page) <= 12000 for page in pages)
    assert "\n".join(pages) == text


def test_a_long_list_entry_is_spread_over_lines_and_state_ids_become_names():
    lines = WF.render({"hubs": [{"province": 3, "state": 10}], "note": "", "view": "x",
                       "battles": [{"state": "Skane", "attacker": {"divisions": 4, "templates": {"Inf": 4}},
                                    "text": "y" * 230}]}, name=lambda sid: f"State {sid}")
    assert lines[:2] == ["hubs:", "  - province 3; state State 10"]
    assert lines[3].startswith("  - state Skane; text yyy") and lines[4] == "    attacker:"


# --- on disk ------------------------------------------------------------------------------------


def test_a_write_is_atomic_and_an_unchanged_file_is_left_alone(tmp_path):
    path = tmp_path / "a" / "b.md"
    assert WF.write_atomic(path, "one\n") is True
    stamp = path.stat().st_mtime_ns
    assert WF.write_atomic(path, "one\n") is False and path.stat().st_mtime_ns == stamp
    assert WF.write_atomic(path, "two\n") is True and path.read_text(encoding="utf-8") == "two\n"
    assert [p.name for p in path.parent.iterdir()] == ["b.md"]           # no temporary file left


def test_the_state_survives_a_restart(game):
    world, _ = build(game)
    world.mark_read()
    with game["log"].open("a", encoding="utf-8") as handle:
        handle.write(log_lines("1936.03.20", focus="SWE_build_the_fleet"))
    again, report = build(game)                              # a new process reads the old state
    assert report.generation == 2
    assert "national focus: SWE_rearm -> SWE_build_the_fleet" in read(game, "INDEX.md")


# --- missing sources ----------------------------------------------------------------------------


def test_without_a_save_the_log_sections_stand_and_the_others_say_why(game):
    (game["saves"] / "autosave.hoi4").unlink()
    world, _ = build(game)
    assert "political power 42" in read(game, "you/now.md")
    assert WF.NO_SAVE in read(game, "you/army.md") and WF.NO_SAVE in read(game, "world/wars.md")
    index = read(game, "INDEX.md")
    assert "no save read yet" in index and "you/army.md | " in index and "save not yet" in index


def test_without_a_log_the_save_sections_stand(game):
    game["log"].write_text("", encoding="utf-8")
    (game["saves"] / "autosave.hoi4").write_text(full_save(), encoding="utf-8")    # no ledger
    world, _ = build(game)
    assert WF.NO_LOG in read(game, "you/now.md")
    assert "- GER vs SWE" in read(game, "world/wars.md")
    assert "your intel: no reading" in read(game, "countries/GER.md")
    assert "divisions: at least 2 seen | factories civ/mil/dock: ???" in read(game, "countries/GER.md")


def test_a_section_that_fails_costs_only_itself(game, monkeypatch):
    def broken(c):
        raise RuntimeError("no such key")

    monkeypatch.setattr(WF, "politics_section", broken)
    build(game)
    assert "RuntimeError: no such key" in read(game, "errors/broken.md")
    assert "- GER vs SWE" in read(game, "world/wars.md")
