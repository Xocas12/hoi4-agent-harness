"""#467: the LLM is in charge. No persona: it is told it is its country in HOI4 1.20, in full
control, doing as it pleases. Its lines go out in its own words, checked only for truth. With no
pre-game instructions it reads its focus tree and its situation (a brief, or what the files show)
and sets its own goals and path before the game; it may change both whenever it likes."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

from hoi4_harness import baked, focus_tree, situation
from hoi4_harness import perception as P
from hoi4_harness.chat import ChatChannel, ChatLog
from hoi4_harness.fakegame import write_demo_playset
from hoi4_harness.identifiers import IdentifierIndex, Playset
from test_371_chat_fact_guard import FACTS
from test_371_war_ledger import _lines
from test_baked_chat import News, World
from test_baked_plan import FakeChannel

#: Persona and tone words the prompts carried before #467.
PERSONA = ("player at the keyboard", "talk as a player", "a good human player", "Like this (a player",
           "Not like this", "lowercase is fine", "Never name your own next operation",
           "the others only see a player", "don't report on your orders or your plan",
           "Never mention files, rules, orders", "Say what a player",
           "never as a historical figure", "a player stays quiet", "deflect like a player",
           "a player in this game talking to another player",
           "Never name a directive or an order in the chat", "aim the line at them",
           "as a player would")

# --- a playset with a country whose tree, bookmark, history and events say something -------------

TREE = """focus_tree = {
	id = swe_demo_tree
	country = { factor = 0 modifier = { add = 10 tag = SWE } }
	focus = { id = SWE_root cost = 5 x = 0 y = 0 completion_reward = { add_political_power = 120 } }
	focus = { id = SWE_march_east cost = 10 x = 0 y = 1 prerequisite = { focus = SWE_root }
		mutually_exclusive = { focus = SWE_neutral_path }
		completion_reward = { create_wargoal = { type = annex_everything target = FIN } } }
	focus = { id = SWE_neutral_path cost = 10 x = 1 y = 1 prerequisite = { focus = SWE_root }
		mutually_exclusive = { focus = SWE_march_east }
		completion_reward = { add_stability = 0.1 } }
	focus = { id = SWE_baltic_empire cost = 10 x = 0 y = 2 prerequisite = { focus = SWE_march_east }
		completion_reward = { set_politics = { ruling_party = fascism } } }
	focus = { id = SWE_industry cost = 7 x = 3 y = 0
		completion_reward = { add_research_slot = 1 } }
}
"""
FILES = {
    "common/national_focus/swe.txt": TREE,
    "localisation/english/swe_l_english.yml": "\ufeffl_english:\n"
        ' SWE_root:0 "Stockholm Accord"\n'
        ' SWE_march_east:0 "March East"\n'
        ' SWE_march_east_desc:0 "Finland was ours once."\n'
        ' SWE_neutral_path:0 "Armed Neutrality"\n'
        ' SWE_baltic_empire:0 "Baltic Empire"\n'
        ' SWE_industry:0 "Bofors Works"\n'
        ' SWE_BOOKMARK_DESC:0 "Sweden watches the Baltic and keeps its own counsel."\n'
        ' fascism:0 "Fascist"\n'
        ' fascism_ideology_desc:0 "Devotion to the state under a strong leader."\n'
        ' democratic:0 "Democratic"\n'
        ' SWE_democratic_party:0 "SAP"\n'
        ' SWE_fascism_party:0 "NSAP"\n'
        ' SWE_per_hansson:0 "Per Albin Hansson"\n'
        ' swe_neutral_spirit:0 "Neutral Tradition"\n'
        ' swe_neutral_spirit_desc:0 "A hundred years without a war."\n'
        ' swe.1.t:0 "The Aland Question"\n'
        ' swe.1.d:0 "Finland fortifies the islands."\n',
    "common/bookmarks/the_gathering_storm.txt": """bookmarks = { bookmark = {
	name = GATHERING_STORM_NAME date = 1936.1.1.12 default_country = SWE
	SWE = { history = "SWE_BOOKMARK_DESC" ideology = democratic ideas = { } focuses = { SWE_march_east } }
} }
""",
    "history/countries/SWE - Sweden.txt": """capital = 10
set_politics = { ruling_party = democratic last_election = "1932.9.18" }
set_popularities = { democratic = 70 fascism = 30 }
add_ideas = { swe_neutral_spirit }
recruit_character = SWE_per_hansson
""",
    "common/ideologies/00_ideologies.txt": """ideologies = {
	democratic = { types = { social_democracy = { } } }
	fascism = { types = { nazism = { } } }
}
""",
    "common/characters/swe_leaders.txt": """characters = {
	SWE_per_hansson = { name = SWE_per_hansson country_leader = { ideology = social_democracy } }
}
""",
    "events/swe.txt": """add_namespace = swe
country_event = { id = swe.1 title = swe.1.t desc = swe.1.d
	trigger = { tag = SWE date > 1936.6.1 } mean_time_to_happen = { days = 30 }
	option = { name = swe.1.a } }
""",
}


def _index(tmp_path: Path) -> IdentifierIndex:
    playset = write_demo_playset(tmp_path / "playset")
    for relative, text in FILES.items():
        path = playset / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return IdentifierIndex.build(Playset.from_paths(playset))


def _channel(index):
    channel = FakeChannel()
    channel.index = index
    return channel


class Client:
    """Answers in turn and keeps what it was asked and the system prompt of each call."""

    def __init__(self, *answers):
        self.answers, self.asked, self.systems = list(answers), [], []

    def complete(self, system, messages, tools=None, max_tokens=None):
        self.systems.append(system)
        self.asked.append(messages[-1].text)
        return SimpleNamespace(text=json.dumps(self.answers.pop(0)))


GOALS = {"analysis": "Finland is weak and the east branch annexes it.",
         "goals": ["Take Finland by 1938", "Build the Bofors works first"],
         "path": {"focuses": ["SWE_industry", "SWE_root", "SWE_march_east", "SWE_nowhere"],
                  "goal": "SWE_baltic_empire", "avoid": ["SWE_neutral_path"]}}
PLAN = {"rules": [{"id": "a", "when": {"always": True},
                   "do": [{"name": "set_ai_directive",
                           "arguments": {"directive": "ally", "target": "FIN"}}]}],
        "summary": "Industry, then Finland."}


# --- (a) no persona ---------------------------------------------------------------------------------


def test_467_a_the_plan_prompt_is_the_country_in_full_control_and_nothing_about_tone():
    for person in (True, False):
        prompt = baked.system_prompt("GER", "POL", person=person)
        assert prompt.startswith("You are GER in Hearts of Iron IV 1.20, starting 1 January 1936 "
                                 "(the 1936 bookmark). You are in full control of GER and do as "
                                 "you please.")
        for words in PERSONA:
            assert words not in prompt, words
        # the factual and format parts stay
        assert '"rules": [{"id": "short_id"' in prompt and "set_focus_path" in prompt
        assert "A revised plan reaches the running game only when the harness says so" in prompt
        assert "your focus path and\nyour goals included, whenever you like" in prompt


def test_467_a_every_responder_role_is_the_country_in_full_control(tmp_path, monkeypatch):
    w = World(tmp_path, monkeypatch, person="POL", llm=("SOV",))
    ger = w.responder("GER")
    for session in (ger.chat_session, ger.speak_session, ger.plan_session, ger.quick_session):
        system = session.system
        assert system.startswith("You are GER in Hearts of Iron IV 1.20. You are in full control "
                                 "of GER and do as you please."), system[:120]
        for words in PERSONA:
            assert words not in system, (session.role, words)
        assert "whether you write, what you say and whether you keep your word is up to you" in system
        # the truth rules stay (#371, #401, #411)
        assert "State as a fact of this game only what" in system
        assert "you may change your focus path" in system.lower()
    speak = ger.speak_prompt(["war: GER declared war on POL"])
    for words in PERSONA:
        assert words not in speak, words


def test_467_a_chat_once_and_speak_up_drop_the_player_framing(tmp_path):
    log = ChatLog(tmp_path / "chat.jsonl")
    chat = ChatChannel(log, "SOV", seen_path=tmp_path / "seen.json")
    log.post("person", "SOV", "what are you going for?")
    client = Client({"reply": "Finland."}, {"message": ""})
    plan = {"rules": [], "summary": "hold", "goals": ["Take Finland"]}
    baked.chat_once(client, FakeChannel(), chat, "SOV", "GER", plan, None)
    baked.speak_up(client, chat, "SOV", "GER", plan, [], None, "1936-02-01")
    for text in client.asked:
        assert "You are SOV" in text and "Take Finland" in text
        for words in PERSONA + ("talking to another player", "another player"):
            assert words not in text, words
    assert "never tell the other player" not in client.asked[0]
    assert "change your focus path" in client.asked[0]


# --- (b) its own words go out; the fact guards stay ------------------------------------------------


def _world(tmp_path, monkeypatch, chat=None):
    w = World(tmp_path, monkeypatch, person="HAI", llm=())
    p = P.Perception(None, "GER")
    r = w.responder("GER", chat or (lambda *a, **k: {"messages": [], "wants_plan_change": False}),
                    news=News(), perception=p)
    p.set_interest(r.interest)
    p.feed(_lines("1939-11-01"))
    return w, r


#: Lines a tone filter refused or rewrote before #467: a holding line, the harness's words, an
#: ISO date and "you lot", a reply's opener and a self-quote on an own line, a next operation.
FORMERLY_REFUSED = [
    "Give me a moment, I'm looking into it and will answer properly shortly.",
    "Update on my orders: rule ger_push: set_front_order goes into the plan.",
    "you lot have until 1940-12-07 to decide.",
    "denmark and norway first, benelux right behind.",
]


def test_467_b_lines_the_tone_filters_refused_go_out_word_for_word(tmp_path, monkeypatch):
    for n, text in enumerate(FORMERLY_REFUSED):
        def chat(prompt, session, _text=text, **_):
            return {"messages": [{"to": "person", "text": _text}], "wants_plan_change": False}

        w, r = _world(tmp_path / str(n), monkeypatch, chat)
        w.log.post("person", "GER", f"question {n}?")
        result = r.chat_turn()
        assert [s.message.text for s in result.sent] == [text], (text, result.refused)
        assert len(r.chat_session.prompts) == 1          # not sent back to say it another way


def test_467_b_an_own_line_and_a_refrain_go_out_as_written(tmp_path, monkeypatch):
    w, r = _world(tmp_path, monkeypatch)
    own = "yeah the balkans thing went sideways, just like i said"
    sent, refused = r._send_own([{"to": "person", "text": own}], [], reply_ids={})
    assert [s.message.text for s in sent] == [own], refused
    # a refrain (#350) in a reply: once sent back to say it another way, now sent
    w, r = _world(tmp_path / "2", monkeypatch)
    r._send_own([{"to": "person", "text": "your side of the deal still stands, so relax"}], ["person"],
                reply_ids={})
    again = "fine. your side of the deal still stands, nothing more to say"
    sent, refused = r._send_own([{"to": "person", "text": again}], ["person"], reply_ids={})
    assert [s.message.text for s in sent] == [again], refused


def test_467_b_the_fact_guard_still_sends_back_an_unbacked_claim(tmp_path, monkeypatch):
    w, r = _world(tmp_path, monkeypatch)
    sent, refused = r._send_own([{"to": "person", "text": "soviets have been grabbing the baltic states"}],
                                ["person"], reply_ids={}, facts=FACTS)
    assert not sent and refused and "nothing you were shown" in refused[0].reason
    # a war under way called still to come is a factual error, and still goes back
    sent, refused = r._send_own([{"to": "global", "text": "poland is next on my list"}], [],
                                reply_ids={}, facts=FACTS)
    assert not sent and any("still to come" in x.reason for x in refused)


# --- (c) its own goals and path -----------------------------------------------------------------------


def test_467_c_the_focus_tree_reads_as_branches_with_what_they_commit_to(tmp_path):
    index = _index(tmp_path)
    text = focus_tree.tree_text(index, "SWE")
    assert text.startswith("Focus tree of SWE: 5 focuses in 2 branches")
    assert "Branch 1 of 2: SWE_root (Stockholm Accord), 4 focuses" in text
    assert "commits the country: SWE_march_east (March East): war goal" in text
    assert "SWE_baltic_empire (Baltic Empire): ideology fascism" in text
    assert "exclusive choices: SWE_march_east (March East) x SWE_neutral_path (Armed Neutrality)" in text
    assert "ends in: SWE_neutral_path (Armed Neutrality), SWE_baltic_empire (Baltic Empire)" in text
    assert "SWE_baltic_empire (Baltic Empire) <- SWE_march_east [70d]: set_politics" in text
    assert "Branch 2 of 2: SWE_industry (Bofors Works), 1 focuses, 49 days" in text
    done = focus_tree.tree_text(index, "SWE", completed=["SWE_root"])
    assert "SWE_root (Stockholm Accord) [35d] Done" in done
    # a tree too big for any focus line keeps every branch's summary
    short = focus_tree.tree_text(index, "SWE", max_chars=1000)
    assert "Branch 2 of 2: SWE_industry" in short and "  SWE_root (Stockholm" not in short


def test_467_c_with_no_instructions_it_sets_its_goals_from_the_tree_and_the_plan_carries_them(tmp_path):
    index = _index(tmp_path)
    client = Client(GOALS, PLAN)
    plan, compiled = baked.make_plan(client, _channel(index), "SWE", "FIN", world="THE WORLD")
    first = client.asked[0]
    assert "decide what SWE goes for" in first
    assert "Focus tree of SWE" in first and "exclusive choices" in first and "ends in" in first
    assert "Situation of SWE at the start" in first and "THE WORLD" in first
    assert plan["goals"] == GOALS["goals"] and plan["analysis"] == GOALS["analysis"]
    own = plan["rules"][0]
    assert own["id"] == baked.OWN_PATH_RULE and own["when"] == {"always": True}
    assert own["do"] == [{"name": "set_focus_path", "arguments": {
        "focuses": ["SWE_industry", "SWE_root", "SWE_march_east"], "goal": "SWE_baltic_empire",
        "avoid": ["SWE_neutral_path"]}}]
    assert baked.OWN_PATH_RULE in compiled.rules and "a" in compiled.rules
    assert "Take Finland by 1938" in client.asked[1] and "SWE_nowhere" in client.asked[1]


def test_467_c_with_instructions_no_goal_call_is_made(tmp_path):
    index = _index(tmp_path)
    client = Client(PLAN)
    plan, _compiled = baked.make_plan(client, _channel(index), "SWE", "FIN", instructions="Stay neutral.")
    assert len(client.asked) == 1 and "goals" not in plan
    assert "decide what SWE goes for" not in client.asked[0]


def test_467_c_the_situation_is_read_from_the_files_and_labelled(tmp_path):
    index = _index(tmp_path)
    text = situation.situation_text(index, "SWE", "1936")
    assert "no brief was given" in text
    assert "Bookmark text (the country-select screen): Sweden watches the Baltic" in text
    assert "Focuses the bookmark features: SWE_march_east (March East): Finland was ours once." in text
    assert "Parties at the start (history file): Democratic 70% (SAP) ruling; Fascist 30% (NSAP)" in text
    assert "Country leader (inferred:" in text and "Per Albin Hansson" in text
    assert "Neutral Tradition [swe_neutral_spirit]: A hundred years without a war." in text
    assert "swe.1 'The Aland Question': Finland fortifies the islands." in text
    assert "no start save was read" in text


# --- (d) the brief ------------------------------------------------------------------------------------


def test_467_d_a_brief_replaces_the_situation_and_stays_in_the_context(tmp_path, monkeypatch):
    index = _index(tmp_path)
    run_dir = tmp_path / "run"
    source = tmp_path / "brief.md"
    source.write_text("# Sweden in this mod\nThe mod gives Sweden a Kalmar Union path.", encoding="utf-8")
    situation.keep_brief(run_dir, str(source))
    brief = situation.read_brief(run_dir)
    client = Client(GOALS, PLAN)
    baked.make_plan(client, _channel(index), "SWE", "FIN", brief=brief)
    # in the standing context of every call, once (not repeated in the goal request)
    assert all("Kalmar Union path" in s for s in client.systems)
    assert "Kalmar Union path" not in client.asked[0] and "Situation of SWE" not in client.asked[0]
    assert "The brief you were given is above" in client.asked[0]
    # the responder reads it from its run folder
    w = World(tmp_path / "w", monkeypatch, person="POL", llm=())
    (w.tmp / "runs" / "ger").mkdir(parents=True)
    (w.tmp / "runs" / "ger" / situation.BRIEF_FILE).write_text("GER brief: the mod is Kaiserreich.",
                                                                 encoding="utf-8")
    ger = w.responder("GER")
    assert "GER brief: the mod is Kaiserreich." in ger.plan_session.system
    assert "GER brief: the mod is Kaiserreich." in ger.chat_session.system


def test_467_d_play_ai_and_baked_take_a_brief():
    from hoi4_harness import cli

    parser = cli.build_parser()
    args = parser.parse_args(["play-ai", "--me", "POL", "--ai", "GER,SOV", "--brief", "GER:ger.md",
                              "--brief", "C:/all.md"])
    assert args.brief == ["GER:ger.md", "C:/all.md"]
    assert parser.parse_args(["baked", "--tag", "GER", "--player", "POL", "--game-dir", "x",
                              "--brief", "b.md"]).brief == "b.md"
    from hoi4_harness.matchup_aside import KEEP_IN_COUNTRY

    assert situation.BRIEF_FILE in KEEP_IN_COUNTRY


# --- (e) re-planning mid-game ---------------------------------------------------------------------------


def test_467_e_mid_game_prompts_say_the_path_can_change_and_new_goals_are_kept(tmp_path, monkeypatch):
    w = World(tmp_path, monkeypatch, person="POL", llm=())

    def plan(text, session, **_):
        assert "You may change your focus path" in text
        return {"rules": [], "summary": "east", "goals": ["Take the Baltic"], "messages": []}

    ger = w.responder("GER", plan=plan)
    ger.queue_plan("the person asked")
    ger.run_pending_job()
    assert ger.plan["goals"] == ["Take the Baltic"]
    assert "goals" in ger.plan_session.system and "focus path" in ger.chat_session.system
    # saved with the plan though no rule changed, so a restart keeps them
    saved = json.loads((w.tmp / "runs" / "ger" / baked.PLAN_FILE).read_text(encoding="utf-8"))
    assert saved["plan"]["goals"] == ["Take the Baltic"]
    # the chat and speak turns see the goals in force, not the ones written into a system file
    assert "Take the Baltic" in ger.speak_prompt(["x"])


def test_467_e_chat_once_keeps_goals_an_empty_list_does_not_wipe(tmp_path):
    log = ChatLog(tmp_path / "chat.jsonl")
    chat = ChatChannel(log, "SOV", seen_path=tmp_path / "seen.json")
    log.post("person", "SOV", "change of plan?")
    rule = {"id": "b", "do": [{"name": "set_ai_directive",
                               "arguments": {"directive": "ally", "target": "FIN"}}]}
    client = Client({"reply": "maybe", "rules": [rule], "goals": []})
    plan, _ = baked.chat_once(client, FakeChannel(), chat, "SOV", "GER",
                              {"rules": [], "summary": "hold", "goals": ["Hold Leningrad"]}, None,
                              run_dir=tmp_path / "run")
    assert plan["goals"] == ["Hold Leningrad"] and plan["rules"][-1]["id"] == "b"
    assert '"analysis"' not in client.asked[0]


def test_467_c_a_path_with_nothing_left_to_take_puts_no_rule_and_says_so(tmp_path):
    index = _index(tmp_path)
    nothing = {"analysis": "", "goals": ["Wait"], "path": {"avoid": ["SWE_march_east"]}}
    client = Client(nothing, PLAN)
    plan, compiled = baked.make_plan(client, _channel(index), "SWE", "FIN")
    assert baked.OWN_PATH_RULE not in compiled.rules
    assert "no set_focus_path rule was put in" in client.asked[1]
