"""#627: in rehearsal 10 S5 (three LLM countries) the person asked everyone a question. It woke
nobody, so speak turns answered it: own lines with no reply_to, under the talk budget."""

from __future__ import annotations

import json

import pytest

from hoi4_harness import chat_policy
from hoi4_harness import rehearsal_grade as RG
from test_baked_chat import World

ASK = "GER, SOV, ENG: each tell me one thing you will do this month"
LLMS = ("GER", "SOV", "ENG")


def _says(*lines):
    def chat(text, session, **_):
        if session.role in ("chat", "quick") and "wrote to" in text:
            return {"messages": [{"to": to, "text": said} for to, said in lines],
                    "wants_plan_change": False}
        return {"messages": [], "wants_plan_change": False}
    return chat


def _country(w, tag, chat):
    r = w.responder(tag, chat)
    r.policy.llm_tags = list(LLMS)
    return r


def _from(w, tag):
    return [m for m in w.log.messages() if m.frm == tag]


def _spent(w, r):
    """The talk budget used up, so only a reply gets through."""
    for text in ("first thing of my own", "a second, quite different matter"):
        w.log.post(r.tag, "global", text, "1939-08-15", own=True)
    assert r.policy.day_count(r.tag, "1939-08-15") >= r.policy.daily_credits


def test_627_a_global_line_answered_by_two_countries_is_a_reply_from_each(tmp_path, monkeypatch):
    w = World(tmp_path, monkeypatch, llm=LLMS, person="HAI")
    sov = _country(w, "SOV", _says(("global", "SOV here. I will mass troops in the west.")))
    eng = _country(w, "ENG", _says(("person", "ENG: radar goes up first this month.")))
    for r in (sov, eng):
        _spent(w, r)
        r.initiative.set_quiet("1939-08-15", 30)                # quiet holds own lines only
    ask = w.log.post("person", "global", ASK, "1939-08-15")
    for r, to in ((sov, "global"), (eng, "person")):
        count = r.policy.day_count(r.tag, "1939-08-15")
        result = r.chat_turn()
        assert [s.message.to for s in result.sent] == [to]
        answer = _from(w, r.tag)[-1]
        assert (answer.reply_to, answer.own) == (ask.id, False)
        assert r.policy.day_count(r.tag, "1939-08-15") == count     # not counted
        assert len(r.quick_session.prompts) == 0                    # answered: not asked again
        assert r.chat.wakes(policy=r.policy) == []


def test_627_a_second_line_to_everyone_beside_the_answer_is_the_countrys_own(tmp_path,
                                                                              monkeypatch):
    w = World(tmp_path, monkeypatch, llm=LLMS, person="HAI")
    ger = _country(w, "GER", _says(("person", "GER: I will finish Poland."),
                                   ("global", "Berlin wishes all a calm month.")))
    ask = w.log.post("person", "global", ASK, "1939-08-15")
    ger.chat_turn()
    assert [(m.to, m.reply_to, m.own) for m in _from(w, "GER")] == [
        ("person", ask.id, False), ("global", None, True)]


def test_627_a_direct_and_a_global_line_owed_are_each_answered(tmp_path, monkeypatch):
    w = World(tmp_path, monkeypatch, llm=LLMS, person="HAI")
    ger = _country(w, "GER", _says(("global", "GER: Poland first, as I told everyone."),
                                   ("person", "Yes, the pact comes before it.")))
    ask = w.log.post("person", "global", ASK, "1939-08-15")
    direct = w.log.post("person", "GER", "and is there a pact?", "1939-08-15")
    ger.chat_turn()
    assert {(m.to, m.reply_to) for m in _from(w, "GER")} == {
        ("global", ask.id), ("person", direct.id)}


def test_627_no_speak_turn_runs_ahead_of_the_answer_to_everyone(tmp_path, monkeypatch):
    w = World(tmp_path, monkeypatch, llm=LLMS, person="HAI")
    ger = _country(w, "GER", _says())
    w.log.post("person", "global", ASK, "1939-08-15")
    assert not ger._may_speak()


@pytest.mark.parametrize("llms,woke", [(LLMS, True), (("SOV", "ENG"), False), (None, False)])
def test_627_the_persons_global_line_wakes_the_sessions_llm_countries(llms, woke):
    line = chat_policy.Message(1, 0, None, "person", "global", ASK)
    assert chat_policy.wakes(line, "GER", llms) is woke


def test_627_the_s5_shape_passes_482a(tmp_path, monkeypatch):
    w = World(tmp_path, monkeypatch, llm=LLMS, person="HAI")
    countries = [_country(w, "ENG", _says(("person", "ENG: the fighter build-up."))),
                 _country(w, "SOV", _says(("global", "SOV: the Stalin Line."))),
                 _country(w, "GER", _says(("global", "GER: finish the Polish campaign.")))]
    w.log.post("person", "global", ASK, "1939-08-15")
    for r in countries:
        r.chat_turn()
    run = tmp_path / "s5" / "run"
    run.mkdir(parents=True)
    (run / "chat.jsonl").write_bytes(w.log.path.read_bytes())
    assert [json.loads(x).get("own") for x in w.log.path.read_text("utf-8").splitlines()
            ] == [None] * 4
    got = RG.grade(RG.Run(run), only=["#482a"])
    [result] = got
    assert result.verdict == RG.PASS, result.evidence
