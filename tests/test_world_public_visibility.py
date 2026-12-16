"""What a person sees of the world that the public brief used to miss or get wrong (the 12-16
visibility audit against a 1.20.2 save of 1940.1.1): capitulations, the tension log by date,
the names the game shows, governments by ideology, subjects' autonomy, pacts' end dates,
truces, expeditionary forces, war goals anywhere, and which save is read."""

import os
import time

from hoi4_harness import world_public as P

# Paths and value shapes as in the real save, cut to what is read.
SAVE = b'''HOI4txt
date="1940.1.1.1"
countries={
\tGER={
\t\tcapital=64
\t\toriginal_capital=64
\t\tpolitics={ ruling_party=fascism }
\t\tunits={ division={ name="1" } division={ name="2" expeditionary_owner="RKB" } }
\t\tdiplomacy={
\t\t\tactive_relations={
\t\t\t\tGRE={ puppet={ autonomy_state="autonomy_reichsprotectorate" first="GER" second="GRE"
\t\t\t\t\tstart_date="1939.12.24.7" } }
\t\t\t\tPOR={ truce_until="1940.4.16.1" }
\t\t\t\tLUX={ truce_until="1939.7.1.1" }
\t\t\t}
\t\t\twargoals={
\t\t\t\ttake_state_focus={ id={ id=18475 type=4713 } wargoaldata_actor="GER"
\t\t\t\t\twargoaldata_recipient="HOL" states={ 7 } type=take_state_focus expire="1940.11.18.1" }
\t\t\t}
\t\t}
\t}
\tSOV={
\t\tcosmetic_tag="SOV_left_opposition"
\t\tpolitics={ ruling_party=communism }
\t\tunits={ division={ name="a" } }
\t\tdiplomacy={ active_relations={ TUR={ non_aggression_pact={ first="SOV" second="TUR"
\t\t\tstart_date="1938.11.16.2" end_date="1942.11.16.2" } } } }
\t}
\tFRA={
\t\tcapital=320
\t\toriginal_capital=16
\t\tcosmetic_tag="FRA_FREE"
\t\tpolitics={ ruling_party=democratic }
\t\tdiplomacy={
\t\t\tlast_surrender_date="1939.1.2.1"
\t\t\tcapitulated=yes
\t\t\tcapitulated_date="1938.12.26.1"
\t\t\tactive_relations={ ROM={ guarantee={ first="FRA" second="ROM" start_date="1938.1.1.1" } } }
\t\t}
\t}
\tMAN={ politics={ ruling_party=fascism } units={ division={ } } }
\tD08={ original_tag="FRA" politics={ ruling_party=fascism } units={ division={ } } }
\tD06={ original_tag="FIN" civil_war_target="FIN" politics={ ruling_party=neutrality }
\t\tunits={ division={ } }
\t\tdiplomacy={ active_relations={ FIN={ war_relation={ first="D06" second="FIN"
\t\t\tstart_date="1939.6.27.1" } } } }
\t}
\tFIN={ civil_war_target="D06" politics={ ruling_party=fascism } units={ division={ } } }
}
states={
\t16={ owner="GER" }
\t320={ owner="FRA" }
\t64={ owner="GER" }
\t200={ owner="SOV" }
\t201={ owner="TUR" }
\t202={ owner="GRE" }
\t203={ owner="POR" }
\t204={ owner="ROM" }
\t205={ owner="HOL" }
\t206={ owner="RKB" }
\t207={ owner="MAN" }
\t208={ owner="D08" }
\t209={ owner="D06" }
\t210={ owner="FIN" }
\t211={ owner="LUX" }
}
faction={ name="Axis" ideology=fascism members={ "GER" "GRE" } }
threat={
\tthreat={ threat=8.59 tag="GER" date="1937.11.25.24" label="Anschluss" }
\tthreat={ threat=-40.6 tag="GER" date="1939.1.2.1" label="Peace - Treaty of Paris" }
\tthreat={ threat=14.8 tag="GER" date="1938.12.16.1" label="Declared war on France" }
\tthreat={ threat=1.9 tag="MEX" date="1939.12.6.1" label="Mexico Marching Southwards" }
\tthreat={ threat=0.5 tag="ITA" date="1937.2.1.1" label="Old Italian entry" }
}
'''
NAMES = {"GER": "Germany", "GER_fascism": "German Reich", "SOV": "Russia",
         "SOV_communism": "Soviet Union", "SOV_left_opposition_communism": "Union of Soviet Republics",
         "FRA": "France", "FRA_FREE_democratic": "Free France", "MAN": "Manchukuo",
         "MAN_fascism": "Qing China", "FIN": "Finland", "GRE": "Greece", "HOL": "Netherlands",
         "TUR": "Turkey", "POR": "Portugal", "ROM": "Romania", "RKB": "Belgien", "MEX": "Mexico",
         "ITA": "Italy", "LUX": "Luxembourg"}
LABELS = {16: "Ile de France", 320: "French India"}


def world():
    return P.parse(SAVE)


def test_capitulation_is_read_and_said_everywhere():
    w = world()
    assert w.countries["FRA"].capitulated and w.countries["FRA"].capital == 320
    facts = P.facts(w, NAMES)
    assert "Free France (FRA) capitulated on 1938.12.26" in facts
    fallen = P.capitulations(w, NAMES, LABELS)
    assert fallen == ["Free France (FRA) capitulated on 1938.12.26; holds 1 state(s): French India "
                      "(320); capital French India (320), was Ile de France (16)"]
    brief = P.brief(w, NAMES, "GER", labels=LABELS)
    # A later fact about France says it capitulated, so it does not read as a working power.
    assert "- Free France (FRA, capitulated) guarantees Romania (ROM)" in brief
    assert "you capitulated on 1938.12.26" in P.government(w, NAMES, "FRA", None)


def test_a_new_capitulation_is_news():
    before = P.facts(P.parse(SAVE.replace(b"capitulated=yes", b"capitulated=no")), NAMES)
    after = P.facts(world(), NAMES)
    assert "new: Free France (FRA) capitulated on 1938.12.26" in P.changes(before, after)


def test_tension_is_newest_first_with_dates_and_the_total():
    lines = P.tension_lines(world(), NAMES, "GER")
    first = lines[0]
    assert first.startswith("World tension 0% (the log's 5 entries summed); newest first: "
                            "Mexico (MEX): Mexico Marching Southwards 1939.12.6 (+1.9); "
                            "German Reich (GER): Peace - Treaty of Paris 1939.1.2 (-40.6); ")
    assert first.index("Declared war on France") < first.index("Anschluss") < first.index("Old Italian")
    assert "+-" not in first
    assert lines[1].startswith("Tension raised by German Reich (GER), newest first: "
                               "Peace - Treaty of Paris 1939.1.2 (-40.6); Declared war on France")


def test_names_are_the_ones_the_game_shows():
    w = world()
    assert P.name(w, NAMES, "SOV") == "Union of Soviet Republics (SOV)"
    assert P.name(w, NAMES, "MAN") == "Qing China (MAN)"
    assert P.name(w, NAMES, "GER") == "German Reich (GER)"
    assert P.name(w, NAMES, "GRE") == "Greece (GRE)"          # no ideology form: the plain name
    # At war with the government it broke from: rebels.
    assert P.name(w, NAMES, "D06") == "Finland rebels (D06, neutrality)"
    # France still exists and there is no war: not rebels.
    assert P.name(w, NAMES, "D08") == "France (D08, fascism; broke from FRA, that civil war is over)"
    facts = P.facts(w, NAMES)
    assert any(f.startswith("civil war in Finland") for f in facts)
    assert not any("civil war in France" in f for f in facts)
    assert P.government(w, NAMES, "SOV", None).startswith("Your country, Union of Soviet Republics (SOV)")


def test_display_names_resolve_references(tmp_path):
    loc = tmp_path / "localisation" / "english"
    loc.mkdir(parents=True)
    (loc / "countries_cosmetic_l_english.yml").write_text(
        'l_english:\n FRA_FREE_democratic: "Free $FRA$"\n', encoding="utf-8-sig")
    (loc / "countries_l_english.yml").write_text('l_english:\n FRA:0 "France"\n', encoding="utf-8-sig")
    names = P.country_names(tmp_path)
    assert P.name(world(), names, "FRA") == "Free France (FRA)"


def test_governments_line_groups_by_ruling_ideology():
    line = P.governments(world(), {"GER", "SOV"})
    assert line.startswith("Governments by ruling ideology (tags): fascism: ")
    assert "fascism: D08, FIN, GER, MAN" in line and "communism: SOV" in line
    assert line in P.brief(world(), NAMES, "GER", me="SOV")


def test_subjects_pacts_truces_expeditionaries_and_faction_leader():
    w = world()
    facts = P.facts(w, NAMES)
    assert "German Reich (GER) has as a subject Greece (GRE) (reichsprotectorate)" in facts
    assert ("Union of Soviet Republics (SOV) has a non-aggression pact with Turkey (TUR) "
            "(until 1942.11.16)") in facts
    assert "German Reich (GER) has a truce until 1940.4.16 with Portugal (POR)" in facts
    assert not any("Luxembourg" in f and "truce" in f for f in facts)   # ended before the save
    assert "Belgien (RKB) has lent 1 division(s) as expeditionary forces to German Reich (GER)" in facts
    assert ("faction Axis (fascism), led by German Reich (GER): German Reich (GER), Greece (GRE)"
            in facts)


def test_war_goals_anywhere_are_public_facts():
    facts = P.facts(world(), NAMES)
    assert ("German Reich (GER) holds a war goal on Netherlands (HOL) (take state focus, 1 state(s), "
            "expires 1940.11.18)") in facts


def _save(folder, name, data, age):
    path = folder / name
    path.write_bytes(data)
    when = time.time() - age
    os.utime(path, (when, when))
    return path


def test_watch_skips_temp_and_other_campaigns_and_says_when_a_read_fails(tmp_path):
    _save(tmp_path, "autosave.hoi4", SAVE, 120)
    _save(tmp_path, "autosave_temp.hoi4", b"HOI4txt\ndate=\"1940.2.1.1\"\n{{{", 60)
    other = SAVE.replace(b'date="1940.1.1.1"', b'date="1936.6.9.1"')
    _save(tmp_path, "GER_1936_06_09_18.hoi4", other, 90)
    state = type("S", (), {"date": "1940.1.2", "known": lambda self, name: True})()
    watch = P.WorldWatch(tmp_path, None, "GER", me="SOV", state=lambda: state)
    assert P.newest_save(tmp_path, "1940.1.2").name == "autosave.hoi4"
    assert watch.check() and "1940.1.1" in watch.text
    # A newer save that cannot be read: the text says so above the last good one, and the
    # save is tried again (it may have been caught half-written), up to MAX_TRIES times.
    bad = _save(tmp_path, "autosave2.hoi4", b"HOI4txt\ndate=\"1940.1.3.1\"\n", 30)
    reads = []
    real = P.read

    def failing(path):
        reads.append(path)
        raise ValueError("cut short")

    P.read = failing
    try:
        for _ in range(P.MAX_TRIES + 2):
            assert not watch.check()
    finally:
        P.read = real
    assert len(reads) == P.MAX_TRIES and all(r == bad for r in reads)
    assert watch.error == "autosave2.hoi4: cut short"
    assert watch.text.startswith("(The newest save could not be read: autosave2.hoi4: cut short.")
    assert "1940.1.1" in watch.text
    # The same file rewritten (new mtime) is read again, and the note goes away.
    bad.write_bytes(SAVE.replace(b'date="1940.1.1.1"', b'date="1940.1.3.1"'))
    os.utime(bad, (time.time() - 20, time.time() - 20))
    assert watch.check() and watch.error is None and not watch.text.startswith("(The newest")


def test_own_view_without_a_live_game_does_not_claim_a_date():
    from hoi4_harness import baked

    state = baked.OwnView(None, "SOV", "GER")._state()
    assert not state.known("date") and P._game_date(state) is None


def test_tension_total_is_shown_within_the_games_range():
    # The log above sums to -14.8 and the game shows 0 %; a log past 100 shows 100 %.
    assert P.tension_lines(world(), NAMES)[0].startswith("World tension 0% ")
    high = P.parse(SAVE.replace(b"threat=14.8", b"threat=140.8"))
    assert P.tension_lines(high, NAMES)[0].startswith("World tension 100% ")


def test_a_rename_is_one_news_line_not_every_relation_ending():
    # A new government renames the country in every fact; the news says that once.
    old = P.parse(SAVE.replace(b"ruling_party=fascism }\n\t\tunits={ division={ name=",
                               b"ruling_party=neutrality }\n\t\tunits={ division={ name="))
    new = world()
    assert P.name(old, NAMES, "GER") == "Germany (GER)"
    renamed = {a: b for a, b in ((P.shown_names(old, NAMES)[t], P.shown_names(new, NAMES)[t])
                                 for t in new.countries)}
    news = P.changes(P.facts(old, NAMES), P.facts(new, NAMES), renamed)
    assert news == ["now called: Germany (GER) is shown as German Reich (GER)"]
    # Without the names every German relation would read as ended and new again.
    assert any(f.startswith("ended: Germany (GER)") for f in
               P.changes(P.facts(old, NAMES), P.facts(new, NAMES)))


def test_watch_news_carries_a_rename_once(tmp_path):
    save = tmp_path / "autosave.hoi4"
    save.write_bytes(SAVE.replace(b"ruling_party=fascism }\n\t\tunits={ division={ name=",
                                  b"ruling_party=neutrality }\n\t\tunits={ division={ name="))
    watch = P.WorldWatch(tmp_path, None, "GER")
    watch.names = NAMES
    assert watch.check(settle_seconds=0)
    save.write_bytes(SAVE)
    os.utime(save, (time.time() - 5, time.time() - 5))
    assert watch.check(settle_seconds=0)
    assert watch.news() == ["now called: Germany (GER) is shown as German Reich (GER)"]


def test_world_file_lists_only_civil_wars_being_fought():
    from hoi4_harness import world_file as F

    src = F.Sources("SOV", "GER", names=NAMES)
    src.public = world()
    src.public.countries["D08"].civil_war_target = "FRA"   # the save keeps it after the war
    text = "\n".join(F.wars_section(src).lines)
    civil = text.split("## Civil wars", 1)[1]
    assert "against" in civil and "D06" in civil      # Finland's war is still fought
    assert "D08" not in civil                         # Nation Francaise broke away long ago
