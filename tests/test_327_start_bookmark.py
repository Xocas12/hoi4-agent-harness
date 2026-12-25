"""#327: the first plan is written for the bookmark the person will pick, 1936 or 1939."""

import json
from types import SimpleNamespace

import pytest

from hoi4_harness import baked, cli, play_session


class Client:
    """Answers one empty plan and keeps the system prompt it was given."""

    def __init__(self):
        self.systems = []

    def complete(self, system, messages, tools=None, max_tokens=None):
        self.systems.append(system)
        return SimpleNamespace(text=json.dumps({"rules": [], "summary": "wait"}))


CHANNEL = SimpleNamespace(config=SimpleNamespace(effect_command="eval_effect"),
                          index=SimpleNamespace(tags={"GER", "POL"}))


def test_327_plan_prompt_names_the_chosen_bookmark():
    late = baked.system_prompt("GER", "POL", start="1939")
    assert "starting 14 August 1939 (the 1939 bookmark)" in late
    assert "as they happened in history" in late and "starting 1936" not in late
    assert "played by the game's AI" not in late       # the 1939 setup is scripted history
    assert "starting 1 January 1936" in baked.system_prompt("GER", "POL")      # the default
    with pytest.raises(ValueError):
        baked.system_prompt("GER", "POL", start="1941")


def test_327_make_plan_sends_the_start_to_the_model():
    client = Client()
    baked.make_plan(client, CHANNEL, "GER", "POL", start="1939")
    assert client.systems and all("14 August 1939" in s for s in client.systems)


def test_327_play_ai_and_baked_take_start():
    parser = cli.build_parser()
    assert parser.parse_args(["play-ai", "--me", "POL", "--ai", "GER", "--start", "1939"]).start == "1939"
    assert parser.parse_args(["baked", "--tag", "GER", "--player", "POL", "--game-dir", "x",
                              "--start", "1939"]).start == "1939"
    assert parser.parse_args(["play-ai"]).start is None     # the saved plans' bookmark, else 1936
    with pytest.raises(SystemExit):
        parser.parse_args(["play-ai", "--start", "1940"])


def _session(tmp_path, spawned, said, start):
    def spawn(argv, **kw):
        spawned.append(argv)
        return SimpleNamespace(poll=lambda: None, terminate=lambda: None)

    return play_session.Session("POL", ["GER"], game_dir=tmp_path, user_dir=tmp_path,
                                run_root=tmp_path / "runs", out=said.append, spawn=spawn,
                                running=lambda: False, launch_game=False, start=start)


def test_327_session_plans_for_its_start_tells_the_responder_and_the_person(tmp_path, monkeypatch):
    spawned, said, asked = [], [], {}
    session = _session(tmp_path, spawned, said, "1939")
    monkeypatch.setattr(baked, "offline_channel", lambda game_dir, tag: CHANNEL)
    monkeypatch.setattr(baked, "install", lambda *a, **k: [])

    def make_plan(*a, **k):
        asked.update(k)
        return {"rules": [], "summary": ""}, baked.compile_plan({"rules": []}, "GER", CHANNEL)

    monkeypatch.setattr(baked, "make_plan", make_plan)
    session.plans()
    assert asked["start"] == "1939"
    session.start_helpers()
    responder = next(a for a in spawned if "baked" in a)
    assert responder[responder.index("--start") + 1] == "1939"
    try:
        session.launch()
    finally:
        session.game_pids.stop()       # launch() starts the pids.json poll; it ends here (#604)
    assert any("Single Player -> 1939 -> POL" in s for s in said)
    with pytest.raises(ValueError):
        _session(tmp_path, [], [], "1937")


AUSTRIA = """state = { id = 4 name = "STATE_4" provinces = { 11666 }
    history = { owner = AUS add_core_of = AUS
        1938.3.12 = { owner = GER controller = GER add_core_of = GER } } }"""
DANZIG = """state = { id = 85 name = "STATE_85" provinces = { 6332 }
    history = { owner = DNZ 1939.9.1 = { owner = GER } } }"""


def _index(tmp_path):
    from hoi4_harness.fakegame import write_demo_playset
    from hoi4_harness.identifiers import IdentifierIndex, Playset

    playset = write_demo_playset(tmp_path / "playset")
    for name, text in (("4-Austria.txt", AUSTRIA), ("85-Danzig.txt", DANZIG)):
        path = playset / "history" / "states" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return IdentifierIndex.build(Playset.from_paths(playset))


def _owned(sheet, tag="GER"):
    head = f"States {tag} owns at the start"
    line = next(p.strip() for p in sheet.split("\n\n") if p.strip().startswith(head))
    return {item.split(" ")[0] for item in line.split("\n", 1)[1].split(", ")}


def test_327_the_1939_state_list_has_the_states_owned_on_that_date(tmp_path):
    index = _index(tmp_path)
    assert index.states["4"].owner == "AUS"
    assert index.states["4"].owner_changes == (((1938, 3, 12), "GER"),)
    early, late = (_owned(baked.reference(index, "GER", start=s)) for s in ("1936", "1939"))
    assert "4" not in early and "4" in late           # Austria was annexed in March 1938
    assert "85" not in late                           # Danzig only after the bookmark
    assert "4" not in _owned(baked.reference(index, "GER"))     # no start: 1936


def test_327_make_plan_sends_the_1939_state_list(tmp_path):
    client = Client()
    channel = SimpleNamespace(config=CHANNEL.config, index=_index(tmp_path))
    baked.make_plan(client, channel, "GER", "POL", start="1939")
    # The plan call carries the reference sheet; the goal-setting call before it (#467) reads
    # the focus tree in its request instead.
    sheets = [s for s in client.systems if "States GER owns at the start" in s]
    assert sheets and all("4 " in s.split("States GER owns at the start")[1].split("\n")[1]
                          for s in sheets)


def test_327_a_plan_saved_for_another_start_is_not_kept(tmp_path, monkeypatch):
    run_dir = tmp_path / "runs" / "play-pol-vs-ger" / "ger"
    compiled = baked.compile_plan({"rules": []}, "GER", CHANNEL)
    baked.save(run_dir, {"rules": [], "summary": "the 1936 plan"}, compiled)      # recorded as 1936
    assert baked.load(run_dir, "1936")["summary"] == "the 1936 plan"
    assert baked.load(run_dir, "1939") is None
    said, asked = [], []
    session = _session(tmp_path, [], said, "1939")
    monkeypatch.setattr(baked, "offline_channel", lambda game_dir, tag: CHANNEL)
    monkeypatch.setattr(baked, "install", lambda *a, **k: [])

    def make_plan(*a, **k):
        asked.append(k["start"])
        return {"rules": [], "summary": "the 1939 plan"}, compiled

    monkeypatch.setattr(baked, "make_plan", make_plan)
    session.plans()
    assert asked == ["1939"]
    assert any("written for the 1936 start, not 1939" in line for line in said)
    assert baked.saved_start(run_dir) == "1939"
    session.plans()                                   # the same start again: kept
    assert asked == ["1939"] and any("kept its plan" in line for line in said)
    baked.save(run_dir, {"rules": [], "summary": "revised"}, compiled)    # a revision keeps the start
    assert baked.saved_start(run_dir) == "1939"


def test_327_an_old_plan_file_without_a_start_counts_as_1936(tmp_path):
    (tmp_path / baked.PLAN_FILE).write_text(json.dumps({"plan": {"rules": []}, "rules": []}))
    assert baked.saved_start(tmp_path) == "1936"
    assert baked.load(tmp_path, "1939") is None and baked.load(tmp_path, "1936") == {"rules": []}
    assert baked.load(tmp_path) == {"rules": []}
