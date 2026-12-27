"""#496: every chat turn looks first at what the conversation names, and a drafted line about a
place is checked against the game before it is sent (prelook.py). The responder runs with fake
model sessions (test_baked_chat's rig) over the fake game's live sight (test_496_live_sight)."""

from __future__ import annotations

from hoi4_harness import prelook
from test_496_live_sight import Index, make_game, sight_for
from test_baked_chat import World


def _ger(tmp_path, monkeypatch, chat, live=True):
    w = World(tmp_path, monkeypatch, person="POL", llm=("GER",))
    r = w.responder("GER", chat)
    if live:
        g, s = make_game(tmp_path / "game")
        r.live_sight = sight_for(g, s)
    logged: list[str] = []
    r._log = logged.append
    return w, r, logged


def test_496_a_question_about_a_named_state_is_answered_from_a_look_of_the_same_turn(tmp_path, monkeypatch):
    seen = []

    def chat(text, session, **_):
        seen.append(text)
        assert "What the game shows now" in text
        return {"messages": [{"to": "person", "text": "soviets hold minsk, 3 of their divs sit there"}],
                "wants_plan_change": False}

    w, r, logged = _ger(tmp_path, monkeypatch, chat)
    w.log.post("person", "GER", "who holds minsk and how many divisions are there?")
    result = r.tick()["chat"]
    assert [s.message.text for s in result.sent] == ["soviets hold minsk, 3 of their divs sit there"]
    block = seen[0].split("What the game shows now", 1)[1]
    assert "Minsk (state 206): controlled by SOV" in block
    # #1150: the look shows the live border count (stubbed in test_496), not the state's 3
    assert "enemy: 2 on the border with your lines (live)" in block and "enemy 3" not in block
    assert "live: asked the game" in block                             # the as-of of this turn's look
    looks = [line for line in logged if "chat looks (" in line]
    assert looks and "states 206 (live," in looks[0]                    # the log names the look


def test_496_a_line_the_game_contradicts_goes_back_and_is_fixed(tmp_path, monkeypatch):
    answers = iter([
        {"messages": [{"to": "person", "text": "we lost vitebsk last week."}], "wants_plan_change": False},
        {"messages": [{"to": "person", "text": "we still hold vitebsk."}], "wants_plan_change": False},
    ])
    prompts = []

    def chat(text, session, **_):
        prompts.append(text)
        return next(answers)

    w, r, logged = _ger(tmp_path, monkeypatch, chat)
    w.log.post("person", "GER", "how is the east going?")
    result = r.tick()["chat"]
    assert [s.message.text for s in result.sent] == ["we still hold vitebsk."]
    assert "the game shows you control Vitebsk now" in prompts[1]      # the send-back carried the look
    assert any("states 207" in line for line in logged if "looked" in line or "looks" in line) or \
        any("contradicted" in line for line in logged)


def test_496_negative_control_without_live_sight_nothing_is_looked_at(tmp_path, monkeypatch):
    def chat(text, session, **_):
        assert "What the game shows now" not in text
        return {"messages": [{"to": "person", "text": "we lost vitebsk last week."}],
                "wants_plan_change": False}

    w, r, _logged = _ger(tmp_path, monkeypatch, chat, live=False)
    w.log.post("person", "GER", "how is the east going?")
    result = r.tick()["chat"]
    # The false line goes out: the look is what catches it.
    assert [s.message.text for s in result.sent] == ["we lost vitebsk last week."]


def test_496_claims_are_read_from_the_sentence_that_makes_them():
    looks = prelook.TurnLooks(None, "GER", index=Index())
    looks.states = {207: {"state": 207, "name": "Vitebsk", "controller": "GER"},
                    206: {"state": 206, "name": "Minsk", "controller": "SOV"}}
    assert looks.check("vitebsk is gone.")[1]
    assert looks.check("hmm, vitebsk's gone")[1]                       # the 12-25 "hessen's gone"
    assert looks.check("we lost vitebsk last week.")[1]
    assert looks.check("we still hold minsk!")[1]
    # true lines, and lines that claim nothing about our control now (PR #496 review)
    for line in ("vitebsk is not lost.", "we still hold vitebsk. minsk fell.",
                 "the soviets are holding minsk.", "the soviets lost vitebsk to us last month.",
                 "vitebsk is occupied, resistance is climbing.", "we have 3 divs pushing on minsk.",
                 "if we lose vitebsk the line goes.", "vitebsk fell to us in july.",
                 "we took vitebsk, minsk is next.", "is vitebsk lost?"):
        assert not looks.check(line)[1], line
    wrong = looks.check("we lost vitebsk. the rest holds.")[1]
    assert prelook.drop_wrong("we lost vitebsk. the rest holds.", wrong) == "the rest holds."


def test_496_a_mere_mention_is_looked_at_but_not_sent_back(tmp_path):
    g, s = make_game(tmp_path)
    looks = prelook.TurnLooks(sight_for(g, s), "GER", index=Index())
    new, wrong = looks.check("pushing past vitebsk now.")
    assert (new, wrong) == ([], []) and 207 in looks.states             # looked, nothing to revise
    new, wrong = looks.check("we lost minsk again.")
    assert new and not wrong                                            # a claim: the model sees the look
