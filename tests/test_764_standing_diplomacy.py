"""#764: after every load about 80 diplomacy_steer items went into the live queue (rehearsal 10),
the answers the loaded save already held. The desk now reads them from the save and posts only
the answers that change."""

from __future__ import annotations

from types import SimpleNamespace

from hoi4_harness import decisions, diplo_live

#: as the game writes them: lowercased variables on each target country, after the states'
SAVE = b"""HOI4txt\r
date="1941.9.14.20"\r
states={
\t6={
\t\tvariables={
\t\t\tllmb_dl_ger_non_aggression_pact=3
\t\t}
\t}
}
countries={
\tSOV={
\t\tvariables={
\t\t\trandom={ 1 2 }
\t\t\tllmb_dl_ger_non_aggression_pact=2
\t\t\tllmb_dl_ger_offer_join_faction=3
\t\t\tllmb_dl_ger_improve_relation=4
\t\t\tllmb_dl_ita_offer_join_faction=2
\t\t}
\t}
\tITA={
\t\tunits={
\t\t\t{ 2 {
\t\t\t\t\t\t}
}
 {
\t\t}
\t\tvariables={
\t\t\tllmb_dl_ger_offer_join_faction=2
\t\t\tllmb_dl_ger_request_licensed_production=1
\t\t}
\t}
}
"""


def test_764_the_answers_a_save_holds_are_read_per_target():
    got = diplo_live.standing_from_save(SAVE, "GER")
    assert got == {("SOV", "non_aggression_pact"): "accept", ("SOV", "offer_join_faction"): "refuse",
                   ("ITA", "offer_join_faction"): "accept"}
    assert diplo_live.standing_from_save(SAVE, "ITA") == {("SOV", "offer_join_faction"): "accept"}
    assert diplo_live.standing_from_save(b"HOI4txt\r\n", "GER") == {}


def desk_for(tmp_path, answers, standing, monkeypatch):
    monkeypatch.setattr(diplo_live, "targets", lambda: ("GER", "SOV", "ITA", "ENG"))
    delivered = []

    def deliver(order):
        delivered.append(order)
        return SimpleNamespace(channel="live", ok=True, text="ok")

    def ask(prompt):
        return answers.pop(0) if answers else None

    desk = decisions.Desk("GER", decisions.parse("all=game_ai,diplomacy=llm"), ask=ask, deliver=deliver,
                          run_dir=tmp_path, standing=standing)
    return desk, delivered


SAME = {"answers": {"SOV": {"non_aggression_pact": "accept", "offer_join_faction": "refuse"},
                    "ITA": {"offer_join_faction": "accept"}}}


def test_764_answers_the_save_holds_are_not_posted_again(tmp_path, monkeypatch):
    desk, delivered = desk_for(tmp_path, [SAME], lambda: diplo_live.standing_from_save(SAVE, "GER"),
                               monkeypatch)
    desk.month()
    while desk.step():
        pass
    assert delivered == []


def test_764_an_answer_that_changes_is_sent(tmp_path, monkeypatch):
    changed = {"answers": {"SOV": {"non_aggression_pact": "refuse", "offer_join_faction": "refuse"},
                           "ENG": {"offer_military_access": "refuse"}}}
    desk, delivered = desk_for(tmp_path, [changed], lambda: diplo_live.standing_from_save(SAVE, "GER"),
                               monkeypatch)
    desk.month()
    while desk.step():
        pass
    sent = [(o["arguments"]["target"], o["arguments"]["action"], o["arguments"]["answer"])
            for o in delivered]
    assert sent == [("SOV", "non_aggression_pact", "refuse"), ("ENG", "offer_military_access", "refuse")]


def test_764_a_save_not_known_yet_is_read_when_the_answer_comes(tmp_path, monkeypatch):
    known = {"save": None}
    desk, delivered = desk_for(tmp_path, [SAME], lambda: known["save"], monkeypatch)
    desk.month()                         # asked before the game has loaded: nothing standing yet
    known["save"] = diplo_live.standing_from_save(SAVE, "GER")
    while desk.step():
        pass
    assert delivered == []


def test_764_a_load_reads_the_new_save_again(tmp_path, monkeypatch):
    holds = [diplo_live.standing_from_save(SAVE, "GER")]
    desk, delivered = desk_for(tmp_path, [SAME, SAME], lambda: holds[0], monkeypatch)
    desk.month()
    while desk.step():
        pass
    holds[0] = {}                        # the save loaded next holds no answers
    desk._new_timeline()
    desk.month()
    while desk.step():
        pass
    assert len(delivered) == 3           # all three are posted to the new timeline


def test_764_the_start_save_is_kept_for_the_answers_and_dropped_on_a_load(tmp_path):
    saves = tmp_path / "save games"
    saves.mkdir()
    text = ('HOI4txt\ndate="1941.9.14.20"\ncountries={\n\tGER={\n\t\tfocus={\n'
            '\t\t\tcompleted="GER_rhineland"\n\t\t}\n\t}\n}\n')
    (saves / "R10_S4d_1941.hoi4").write_text(text, encoding="utf-8")
    state = decisions.GameFocus("GER", None, saves, lambda: "1941-09-15", slack=lambda: 2)
    assert state() is not None and state.start_path == saves / "R10_S4d_1941.hoi4"
    state.reloaded()
    assert state.start_path is None
