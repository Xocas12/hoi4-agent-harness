from types import SimpleNamespace

from hoi4_harness import baked
from hoi4_harness import event_steer as E
from hoi4_harness.adapters.savegame import parse_clausewitz

EVENTS = """add_namespace = soviet
# Japanese Build-Up { not a brace that counts
country_event = {
\tid = soviet.1
\ttitle = soviet.1.t
\tdesc = soviet.1.d
\tis_triggered_only = yes
\toption = { # Push back
\t\tname = soviet.1.a
\t\tai_chance = { factor = 75 }
\t\tadd_political_power = -25
\t\tJAP = { country_event = { days = 1 id = japan.3 } }
\t}
\toption = {
\t\tname = soviet.1.b
\t\tadd_stability = 0.05
\t}
}
news_event = {
\tid = news.9
\ttitle = "news.9.t"
\thidden = yes
\ttrigger = { tag = SOV has_war = yes }
\toption = { name = news.9.a }
}
"""


def test_scan_reads_events_options_and_skips_comments():
    events = {e.id: e for e in E.scan(EVENTS, "x.txt")}
    assert set(events) == {"soviet.1", "news.9"}
    one = events["soviet.1"]
    assert one.triggered_only and [o.name for o in one.options] == ["soviet.1.a", "soviet.1.b"]
    assert "add_political_power = -25" in one.options[0].script
    assert events["news.9"].hidden and "has_war = yes" in events["news.9"].trigger


def test_patch_logs_every_option_and_weights_only_answered_events():
    patched, count = E.patch(EVENTS, {"soviet.1": {"SOV"}})
    assert count == 3
    assert patched.count('log = "LLMB|v5|event|') == 3
    assert 'log = "LLMB|v5|event|id=news.9|opt=1|tag=[ROOT.GetTag]"' in patched
    # the existing ai_chance keeps its factor and gains the plan's modifiers
    assert ("ai_chance = { factor = 75  modifier = { add = 100000 tag = SOV has_country_flag = "
            "llmb_ev_soviet_1_o1 }") in patched
    # an option without ai_chance gets one, neutral without the flags
    assert ("ai_chance = { factor = 1 modifier = { add = 100000 tag = SOV has_country_flag = "
            "llmb_ev_soviet_1_o2 }") in patched
    assert "llmb_ev_news_9" not in patched                  # not answered: the game's own weights
    tree = parse_clausewitz(patched)
    assert len(tree["country_event"]["option"]) == 2 and tree["news_event"]["id"] == "news.9"


def test_answer_sets_the_chosen_options_flag_and_clears_the_others():
    lines = E.answer_script("soviet.1", 2, 3)
    assert lines == ["clr_country_flag = llmb_ev_soviet_1_o1", "clr_country_flag = llmb_ev_soviet_1_o3",
                     "set_country_flag = llmb_ev_soviet_1", "set_country_flag = llmb_ev_soviet_1_o2"]
    event = E.scan(EVENTS)[0]
    assert E.resolve(event, 2) == 2 and E.resolve(event, "soviet.1.a") == 1
    assert E.resolve(event, 3) is None and E.resolve(event, "nope") is None


def test_view_and_news_line_name_the_event_and_option():
    events = E.Events(None, "SOV")
    events._catalog = {e.id: e for e in E.scan(EVENTS)}
    events._loc = {"soviet.1.t": "Japanese Build-Up", "soviet.1.d": "Tensions", "soviet.1.a": "Push back",
                   "soviet.1.b": "Yield", "news.9.t": "", "news.9.a": ""}
    one = events.view("soviet.1")
    assert one["title"] == "Japanese Build-Up" and one["options"][1]["name"] == "Yield"
    assert "only when another script" in one["fires"]
    # #1314: a hidden event shows no window, so it is on no screen of the country
    assert events.view("SOV")["events"] == []
    assert events.line("soviet.1", 1, "SOV") == (
        "event 'Japanese Build-Up' (soviet.1): you took option 1 'Push back'")


def test_game_news_reports_an_event_window_but_not_a_hidden_one(tmp_path):
    log = tmp_path / "game.log"
    log.write_text("", encoding="utf-8")
    news = baked.GameNews(log, "SOV", "GER")
    news.read()
    events = E.Events(None, "SOV")
    events._catalog = {e.id: e for e in E.scan(EVENTS)}
    events._loc = {"soviet.1.t": "Japanese Build-Up", "soviet.1.b": "Yield"}
    news.events = events
    with log.open("a", encoding="utf-8") as handle:
        handle.write("[1][1938.08.01.01]: LLMB|v5|event|id=soviet.1|opt=2|tag=SOV\n"
                     "[1][1938.08.01.01]: LLMB|v5|event|id=news.9|opt=1|tag=SOV\n"
                     "[1][1938.08.01.01]: LLMB|v5|event|id=soviet.1|opt=1|tag=GER\n")
    assert news.read() == ["event 'Japanese Build-Up' (soviet.1): you took option 2 'Yield'"]


def _game(tmp_path):
    """A real Playset: the game, a content mod and the bridge mod (where our copies go)."""
    from hoi4_harness.identifiers import IdentifierIndex, Playset

    game = tmp_path / "game"
    (game / "common").mkdir(parents=True)
    (game / "events").mkdir()
    (game / "events" / "Soviet.txt").write_text(EVENTS, encoding="utf-8")
    bridge = tmp_path / "llm_bridge"
    (bridge / "events").mkdir(parents=True)
    (bridge / "descriptor.mod").write_text('name="LLM Bridge"\n', encoding="utf-8")
    (bridge / "events" / "llm_bridge_inbox_events.txt").write_text(
        EVENTS.replace("soviet.", "llmb."), encoding="utf-8")
    playset = Playset.from_paths(game, [bridge])
    index = SimpleNamespace(playset=playset, tags={"SOV", "GER"})
    assert IdentifierIndex  # the real index is not needed: compile reads only the playset
    return index, bridge


def _answer(event, option):
    return {"rules": [{"id": "answers", "do": [
        {"name": "answer_events", "arguments": {"events": {event: option}}}]}]}


def test_plan_answer_compiles_to_flags_and_install_writes_the_patched_files(tmp_path):
    index, bridge = _game(tmp_path)
    channel = SimpleNamespace(index=index)
    compiled = baked.compile_plan(_answer("soviet.1", "soviet.1.b"), "SOV", channel)
    assert compiled.refused == [] and compiled.answers == {"soviet.1": 2}
    effects = compiled.files[baked.effects_file("SOV")]
    assert "set_country_flag = llmb_ev_soviet_1_o2" in effects
    assert "set_country_flag = llmb_event_watch" in effects
    bad = baked.compile_plan(_answer("soviet.1", 5), "SOV", channel)
    assert any("has no option 5" in r for r in bad.refused)

    baked.install(compiled, bridge, "SOV")
    patched = bridge / "events" / "Soviet.txt"
    assert E.owner(patched) == "" and "llmb_ev_soviet_1_o2" in patched.read_text(encoding="utf-8")
    # the bridge's own events are never touched
    assert "LLMB|v5|event|" not in (bridge / "events" / "llm_bridge_inbox_events.txt").read_text(
        encoding="utf-8")


def test_with_our_copy_in_the_playset_the_next_compile_still_reads_the_games_file(tmp_path):
    # review 12-16: layered() returned only our copy, which was skipped, so every other compile
    # refused every answer and deleted every patched file
    index, bridge = _game(tmp_path)
    channel = SimpleNamespace(index=index)
    for _ in range(3):
        compiled = baked.compile_plan(_answer("soviet.1", 2), "SOV", channel)
        assert compiled.refused == []
        baked.install(compiled, bridge, "SOV")
        text = (bridge / "events" / "Soviet.txt").read_text(encoding="utf-8")
        assert text.count("LLMB|v5|event|") == 3
        assert text.count("add = 100000 tag = SOV has_country_flag = llmb_ev_soviet_1_o2 }") == 1


def test_two_ai_countries_share_one_copy_with_both_answers(tmp_path):
    index, bridge = _game(tmp_path)
    channel = SimpleNamespace(index=index)
    sov = baked.compile_plan(_answer("soviet.1", 1), "SOV", channel)
    ger = baked.compile_plan(_answer("news.9", 1), "GER", channel)
    baked.install(sov, bridge, "SOV")
    baked.install(ger, bridge, "GER")
    assert sov.refused == [] and ger.refused == []
    text = (bridge / "events" / "Soviet.txt").read_text(encoding="utf-8")
    assert "llmb_ev_soviet_1_o1" in text and "llmb_ev_news_9_o1" in text
    assert text.startswith(E.HEADER + " tags=GER,SOV")
    # one country leaves: the files stay for the other; the last one out takes them
    assert baked.uninstall(bridge, "GER")[-1:] != [bridge / "events" / "Soviet.txt"]
    assert (bridge / "events" / "Soviet.txt").exists()
    gone = baked.uninstall(bridge, "SOV")
    assert bridge / "events" / "Soviet.txt" in gone and not (bridge / E.ANSWERS_FILE).exists()


def test_every_ai_chance_block_of_an_option_gets_the_answer():
    # GOE_RAJ.46: two ai_chance blocks in one option
    text = ("country_event = { id = g.46 option = { name = g.46.a ai_chance = { factor = 100 } "
            "x = y ai_chance = { base = 5 } } option = { name = g.46.b } }")
    patched, _ = E.patch(text, {"g.46": {"SOV"}})
    assert patched.count("add = 100000 tag = SOV has_country_flag = llmb_ev_g_46_o1 }") == 2


def test_an_escaped_quote_with_a_brace_inside_a_string_is_still_a_string():
    text = ('country_event = { id = x.1 option = { name = x.1.a custom_effect_tooltip = '
            '"say \\"}\\" here" } option = { name = x.1.b } }')
    assert [len(e.options) for e in E.scan(text)] == [2]
    patched, count = E.patch(text, {})
    assert count == 2 and len(parse_clausewitz(patched)["country_event"]["option"]) == 2


def test_an_unchanged_install_rewrites_nothing(tmp_path):
    # review 12-16: on Windows the size check never matched, so all 9 MB were rewritten each time
    index, bridge = _game(tmp_path)
    compiled = baked.compile_plan(_answer("soviet.1", 2), "SOV", SimpleNamespace(index=index))
    assert E.install(bridge, index, "SOV", compiled.answers, []) != []
    assert E.install(bridge, index, "SOV", compiled.answers, []) == []


def test_a_broken_book_is_never_written_over(tmp_path):
    # review 12-16: a torn read became {} and erased the other countries' answers
    index, bridge = _game(tmp_path)
    channel = SimpleNamespace(index=index)
    baked.install(baked.compile_plan(_answer("soviet.1", 1), "SOV", channel), bridge, "SOV")
    torn = '{"SOV": {"soviet.1": 1}, "GE'
    (bridge / E.ANSWERS_FILE).write_text(torn, encoding="utf-8")
    ger = baked.compile_plan(_answer("news.9", 1), "GER", channel)
    baked.install(ger, bridge, "GER")
    assert any("not valid JSON" in r for r in ger.refused)
    assert (bridge / E.ANSWERS_FILE).read_text(encoding="utf-8") == torn
    assert "tag = SOV has_country_flag = llmb_ev_soviet_1_o1" in (
        bridge / "events" / "Soviet.txt").read_text(encoding="utf-8")


def test_an_answer_a_plan_drops_stops_even_when_another_country_keeps_its_own(tmp_path):
    # review 12-16: the dropped country's flags stay in the save; the modifiers now name the country
    index, bridge = _game(tmp_path)
    channel = SimpleNamespace(index=index)
    baked.install(baked.compile_plan(_answer("soviet.1", 1), "SOV", channel), bridge, "SOV")
    baked.install(baked.compile_plan(_answer("soviet.1", 2), "GER", channel), bridge, "GER")
    text = (bridge / "events" / "Soviet.txt").read_text(encoding="utf-8")
    assert "tag = SOV has_country_flag = llmb_ev_soviet_1_o1" in text
    assert "tag = GER has_country_flag = llmb_ev_soviet_1_o2" in text
    baked.install(baked.compile_plan(_answer("news.9", 1), "SOV", channel), bridge, "SOV")
    text = (bridge / "events" / "Soviet.txt").read_text(encoding="utf-8")
    assert "tag = SOV has_country_flag = llmb_ev_soviet_1" not in text
    assert "tag = GER has_country_flag = llmb_ev_soviet_1_o2" in text


def test_the_lock_holds_across_processes_and_a_stale_one_is_broken(tmp_path):
    lock = tmp_path / ".llmb_events.lock"
    lock.write_text("", encoding="utf-8")
    try:
        with E._locked(tmp_path, wait=0.3):
            raise AssertionError("a held lock was taken")
    except TimeoutError:
        pass
    import os
    os.utime(lock, (0, 0))                     # a crashed holder's lock
    with E._locked(tmp_path, wait=0.3):
        assert lock.exists()
    assert not lock.exists()
