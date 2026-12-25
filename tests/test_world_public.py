"""The public world from a save, and the views the chat model can open before it answers."""

import json
import os
import time
from types import SimpleNamespace

from hoi4_harness import baked
from hoi4_harness import world_public as P

# The shape of a 1.20 text save (paths as in the 12-16 autosave), cut to what is read.
SAVE = b'''HOI4txt
player="GER"
date="1937.6.1.12"
countries={
\tGER={
\t\tpolitics={ ruling_party=fascism }
\t\tfocus={ current="GER_bribe_senior_officers" progress=10 }
\t\tunits={ division={ name="1. Infanterie" } division={ name="2. Infanterie" } }
\t\tvolunteers_sent={ { id=30 type=51 } { id=5 type=51 } }
\t\ttheatres={ theatre={ volunteers_theatre="D04" } }
\t\tdiplomacy={ active_relations={ POL={ cached_sum=-10
\t\t\tnon_aggression_pact={ first="GER" second="POL" start_date="1936.3.1.1" } } } }
\t}
\tSOV={
\t\tpolitics={ ruling_party=communism }
\t\tunits={ division={ name="Strelkovaya" } }
\t\tdiplomacy={ active_relations={ LAT={ puppet={ autonomy_state="autonomy_puppet"
\t\t\tfirst="SOV" second="LAT" start_date="1936.1.1.12" } } } }
\t}
\tLAT={ politics={ ruling_party=communism } units={ division={ name="a" } }
\t\tdiplomacy={ active_relations={ D04={ war_relation={ first="D04" second="LAT" start_date="1937.1.20.1"
\t\t\twar_score_first_vs_second={ first="D04" second="LAT" } first_casualties=10 } } } }
\t}
\tD04={ original_tag="LAT" civil_war_target="LAT" politics={ ruling_party=neutrality }
\t\tunits={ division={ name="b" } }
\t}
\tPOL={ units={ division={ name="c" } } }
\tDDD={ politics={ ruling_party=fascism } }
}
faction={ name="Comintern" ideology=communism members={ "SOV" "LAT" } upgrades={ slots={ { name="x" } } } }
threat={ threat={ threat=0.1 tag="GER" label="Sent 2 volunteer divisions" } }
'''
NAMES = {"GER": "Germany", "SOV": "Russia", "LAT": "Latvia", "POL": "Poland"}


def test_reads_the_public_world():
    world = P.parse(SAVE)
    assert world.date == "1937.6.1.12"
    assert world.countries["GER"].divisions == 2 and world.countries["GER"].volunteers_sent == 2
    assert world.countries["GER"].volunteer_theatres == {"D04"}
    assert world.relations[("war_relation", "D04", "LAT")] == "1937.1.20.1"
    assert ("puppet", "SOV", "LAT") in world.relations
    assert world.factions == [("Comintern", "communism", ["SOV", "LAT"])]
    assert world.tension == [("GER", "Sent 2 volunteer divisions", 0.1)]
    assert not world.alive("DDD")                  # a country with no army is not on the map
    facts = P.facts(world, NAMES)
    assert ("Germany (GER) has 2 volunteer division(s) fighting for Latvia rebels "
            "(D04, neutrality)") in facts
    assert "Latvia rebels (D04, neutrality) at war with Latvia (LAT) (since 1937.1.20)" in facts
    assert "civil war in Latvia: Latvia (LAT) against Latvia rebels (D04, neutrality)" in facts
    assert "Russia (SOV) has as a subject Latvia (LAT) (puppet)" in facts
    # The other player's current focus shows from 70% civilian intel (fog audit F3).
    brief = P.brief(world, NAMES, "GER", me="SOV")
    about, elsewhere = brief.split("Elsewhere:")
    assert "volunteer division" in about and "GER_bribe_senior_officers" not in about
    assert "working on a national focus: ???" in about
    assert "subject Latvia" in elsewhere
    from hoi4_harness import fog
    from hoi4_harness.world import Intel

    fog.publish("SOV", {"GER": Intel(civilian=0.75)}, "1937.6.1")
    assert "GER_bribe_senior_officers" in P.brief(world, NAMES, "GER", me="SOV").split("Elsewhere:")[0]


def test_changes_and_binary_saves(tmp_path):
    assert P.changes(["a", "b"], ["b", "c"]) == ["new: c", "ended: a"]
    binary = tmp_path / "x.hoi4"
    binary.write_bytes(b"HOI4bin\x00\x01")
    try:
        P.read(binary)
    except P.SaveUnreadable as exc:
        assert "binary" in str(exc)
    else:
        raise AssertionError("a binary save must be refused, not misread")


def test_watch_reads_new_saves_reports_changes_and_answers_views(tmp_path):
    save = tmp_path / "autosave.hoi4"
    save.write_bytes(SAVE)
    old = time.time() - 60
    os.utime(save, (old, old))
    watch = P.WorldWatch(tmp_path, None, "GER", own=lambda path: "Your own country: fine",
                         own_query=lambda view, ident: {"view": view, "id": ident})
    assert watch.check() and watch.text.startswith("Your own country: fine")
    assert not watch.check()                       # the same save is not read twice
    assert watch.news() == []                      # the first read is the baseline, not news
    save.write_bytes(SAVE.replace(b'volunteers_sent={ { id=30 type=51 } { id=5 type=51 } }', b""))
    os.utime(save, (old + 1, old + 1))
    assert watch.check()
    assert watch.news() == ["ended: GER (GER) has 2 volunteer division(s) fighting for "
                            "LAT rebels (D04, neutrality)"]
    public = watch.query("public", "LAT")
    assert public["facts"] and all("LAT" in f for f in public["facts"])
    assert watch.query("divisions", None) == {"view": "divisions", "id": None}


class Client:
    def __init__(self, *answers):
        self.answers, self.asked = list(answers), []

    def complete(self, system, messages, tools=None, max_tokens=None):
        self.asked.append(messages[-1].text)
        return SimpleNamespace(text=json.dumps(self.answers.pop(0)))


def test_the_model_can_look_before_it_answers():
    looked = []

    def lookup(view, ident):
        looked.append((view, ident))
        return {"facts": [f"{ident} sends volunteers"]}

    client = Client({"look": [{"view": "public", "id": "GER"}]}, {"reply": "I see your volunteers."})
    data = baked.ask_looking(client, "SOV", "GER", "the chat...", None, "", lookup)
    assert data == {"reply": "I see your volunteers."} and looked == [("public", "GER")]
    assert "GER sends volunteers" in client.asked[1]
    # It cannot look forever: the last round tells it to answer, and a look asked for anyway is
    # opened and followed by one last call for the answer, with no more looking on offer.
    client = Client(*([{"look": [{"view": "battles"}]}] * (baked.LOOK_ROUNDS + 2)))
    baked.ask_looking(client, "SOV", "GER", "x", None, "", lambda v, i: {})
    assert len(client.asked) == baked.LOOK_ROUNDS + 2 and "answer now" in client.asked[-2]
    assert "last call" in client.asked[-1] and "you may look" not in client.asked[-1]



def test_government_comes_first_and_says_what_the_game_shows():
    save = SAVE.replace(b'\tSOV={\n', b'\tSOV={\n\t\tfocus={ completed="SOV_left_opposition_coup" '
                                         b'current="SOV_vanguard" }\n', 1)
    save = save.replace(b'\tPOL={', b'\tD07={ original_tag="SOV" civil_war_target="SOV" '
                                     b'politics={ ruling_party=communism } units={ division={ } }\n'
                                     b'\t\tdiplomacy={ active_relations={ SOV={ war_relation={ first="D07" '
                                     b'second="SOV" start_date="1937.5.1.1" } } } } }\n\tPOL={')
    world = P.parse(save)
    politics = {"ruling_party": "communism", "parties": {"communism": 88.0},
                "leaders": {"communism": "Ivan Smirnov (marxism)"}, "spirits": ["SOV_x"]}
    text = P.government(world, NAMES, "SOV", politics)
    assert "led by Ivan Smirnov" in text and "you are working on the national focus SOV_vanguard" in text
    assert "you have completed 1 focuses" in text and "SOV_left_opposition_coup" in text
    assert "CIVIL WAR: Russia rebels (D07, communism) broke away from you" in text
    assert "you are the side that broke away" not in text


def test_weekly_volunteer_watch_compiles_and_reads_as_news(tmp_path):
    text = baked.volunteer_watch("SOV", ("GER",))
    assert text.count("{") == text.count("}")
    assert "PREV" not in text and "ROOT" not in text      # the 11-22 crash came with nested scopes
    assert "if = { limit = { country_exists = GER }" in text
    assert "has_volunteers_amount_from = { tag = GER count > 0 }" in text
    assert text.index("tag = GER") < text.index("tag = SOV")     # the person first
    log = tmp_path / "game.log"

    def week(date, *lines):
        with log.open("a", encoding="utf-8") as handle:
            handle.write(f"[17:00:00][{date}.01]: LLMB|v5|volbegin|tag=SOV\n")
            for line in lines:
                handle.write(f"[17:00:00][{date}.01]: LLMB|v5|vol|{line}\n")
            handle.write(f"[17:00:01][{date[:-2]}{int(date[-2:]) + 1:02d}.01]: LLMB|v5|other\n")

    log.write_text("", encoding="utf-8")
    news = baked.GameNews(log, "SOV", "GER")
    news.read()
    week("1937.10.04", "from=GER|to=D04|n=5+")
    assert news.read() == []                               # the first week is the baseline
    week("1937.10.11", "from=GER|to=D04|n=10+", "from=GER|to=D05|n=1+")
    assert news.read() == ["volunteers: GER has 10+ volunteer division(s) with D04 (was 5+)",
                           "volunteers: GER has 1+ volunteer division(s) with D05 (new)"]
    week("1937.10.18")                                     # all recalled: an empty week counts
    assert news.read() == ["volunteers: GER no longer has volunteers with D04",
                           "volunteers: GER no longer has volunteers with D05"]



def test_live_view_renders_the_game_log_and_gives_intel(tmp_path):
    log = tmp_path / "game.log"
    log.write_text(
        "[10:00:00][1937.10.01.01][m.cpp:1]: LLMB|v5|state|date=1937.10.1|tag=SOV|pp=112|stab=17|ws=58\n"
        "[10:00:00][1937.10.01.01][m.cpp:1]: LLMB|v5|intel|tag=SOV|of=GER|civ=40|army=55|navy=10|air=20\n"
        "[10:00:01][1937.10.02.01][m.cpp:1]: LLMB|v5|state|date=1937.10.2|tag=SOV|pp=113|stab=17|ws=58\n",
        encoding="utf-8")
    live = baked.LiveView(log, "SOV")
    text = live.text()
    assert text and "SOV" in text and "political power 11" in text
    # The mod's raw intel line is not trusted (it logs the same numbers for every target, fog
    # audit F1): without a save ledger published for SOV nobody is known.
    from hoi4_harness import fog
    from hoi4_harness import world as W

    fog.forget()
    assert W.intel_from(live.state()) == {}
    fog.publish("SOV", {"GER": W.Intel(army=0.55)}, "1937.10.1")
    try:
        assert W.intel_from(live.state())["GER"].army == 0.55
    finally:
        fog.forget()


MAP_SAVE = b'''HOI4txt
date="1940.1.1.1"
countries={
\tSOV={ units={ division={ id=1 } } }
\tGER={ units={ division={ id=2 } } }
\tEST={ }
\tD05={ original_tag="EST" politics={ ruling_party="fascism" } }
\tPOL={ }
\tGEN={ }
\tFIN={ }
}
states={
\t13={ owner="D05" }
\t11={ owner="GER" }
\t10={ owner="GEN" }
\t85={ owner="GER" controller="SOV" }
\t146={ owner="FIN" }
}
'''


def test_the_map_says_which_countries_are_gone_and_who_holds_their_land():
    world = P.parse(MAP_SAVE)
    start = {13: "EST", 11: "LIT", 10: "POL", 85: "POL", 146: "FIN"}
    labels = {13: "Parnu", 11: "Kaunas", 10: "Warszawa", 85: "Danzig"}
    names = {"EST": "Estonia", "LIT": "Lithuania", "POL": "Poland", "GER": "Germany",
             "GEN": "Generalgouvernement", "SOV": "Russia", "FIN": "Finland"}
    # A country without divisions that owns land exists; one without land does not.
    assert world.alive("GEN") and world.alive("FIN") and not world.alive("EST")
    # The side that won a civil war is named as the country's government, not as rebels.
    assert "won Estonia's civil war" in P.name(world, names, "D05")
    land = P.territory(world, names, start, labels)
    assert any(line.startswith("Estonia (EST) no longer exists") and "Parnu (13)" in line
               for line in land)
    assert any(line.startswith("Lithuania (LIT) no longer exists") and "Germany (GER)" in line
               for line in land)
    assert any("Poland (POL) no longer exists" in line and "Generalgouvernement (GEN): 1" in line
               and "Germany (GER): 1" in line for line in land)
    assert any(line.startswith("Russia (SOV) occupies 1 state(s) owned by Germany (GER)")
               for line in land)
    facts = P.facts(world, names, start)
    assert "Estonia (EST) no longer exists" in facts
    assert "Germany (GER) holds land that was Lithuania (LIT)'s in 1936" in facts
    text = P.brief(world, names, "GER", start, labels)
    assert "The map (who holds what" in text and "Kaunas (11)" in text


def test_start_map_reads_history_owners_not_dated_blocks(tmp_path):
    states = tmp_path / "history" / "states"
    states.mkdir(parents=True)
    (states / "13-Estonia.txt").write_text(
        'state={\n\tid=13\n\thistory={\n\t\t1939.1.1 = { owner = SOV }\n\t\towner = EST # here\n'
        '\t\tbuildings = { infrastructure = 3 }\n\t}\n}\n')
    loc = tmp_path / "localisation" / "english"
    loc.mkdir(parents=True)
    (loc / "state_names_l_english.yml").write_text('l_english:\n STATE_13:0 "Parnu"\n',
                                                     encoding="utf-8-sig")
    P._MAP_CACHE.clear()
    assert P.start_map(tmp_path) == ({13: "EST"}, {13: "Parnu"})


def test_watch_with_a_game_dir_still_starts(tmp_path):
    """Live 12-16: the 1936 map stored as ``watch.start`` hid ``start()`` and the chat crashed."""
    (tmp_path / "history" / "states").mkdir(parents=True)
    watch = P.WorldWatch(tmp_path, tmp_path, "GER", me="SOV", poll_seconds=3600)
    assert watch.start() is watch
    watch.stop()
