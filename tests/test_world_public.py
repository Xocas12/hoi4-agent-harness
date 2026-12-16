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
    assert "Russia (SOV) has as a subject Latvia (LAT)" in facts
    brief = P.brief(world, NAMES, "GER")
    about, elsewhere = brief.split("Elsewhere:")
    assert "volunteer division" in about and "GER_bribe_senior_officers" in about
    assert "subject Latvia" in elsewhere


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
    # It cannot look forever: the last round tells it to answer.
    client = Client(*([{"look": [{"view": "battles"}]}] * (baked.LOOK_ROUNDS + 1)))
    baked.ask_looking(client, "SOV", "GER", "x", None, "", lambda v, i: {})
    assert len(client.asked) == baked.LOOK_ROUNDS + 1 and "answer now" in client.asked[-1]

