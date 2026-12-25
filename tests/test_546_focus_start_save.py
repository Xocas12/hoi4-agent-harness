"""#546: the focus desk offered and accepted GER_remilitarize_the_rhineland, a focus the save the
game was loaded from (1939-08-15) lists as completed; the game refused it 34 days later.

At the first questions no save of the running game had been read, and ``([], None)`` was taken as
"nothing completed". Now the desk takes the completed list from the save the game was started
from (GameFocus) and asks nothing while neither is known. The fixture is GER's focus block of
rehearsal 9's start save (TEST_FAIL_AUS_seyss_inquart_not_hired_1939_8_15.hoi4) with the save's
own header and last lines: 43 completed, GER_establish_production_targets running, as the whole
save reads.
"""

import json
import os
import shutil
import threading
from pathlib import Path
from types import SimpleNamespace

from hoi4_harness import decisions
from hoi4_harness.identifiers import Focus
from hoi4_harness.world_public import WorldWatch

START = Path(__file__).parent / "fixtures" / "r9_start" / "ger_focus_1939_8_15.hoi4"
RHINE, TREATY, RUNNING = "GER_remilitarize_the_rhineland", "GER_treaty_with_the_ussr", \
    "GER_establish_production_targets"
SWEDEN = "GER_trade_deal_with_sweden"


def tree() -> dict:
    return {RHINE: Focus(RHINE, cost=5), TREATY: Focus(TREATY, cost=10),
            RUNNING: Focus(RUNNING, cost=5), SWEDEN: Focus(SWEDEN)}


def line(date: str, body: str) -> str:
    y, m, d = date.split("-")
    return f"[10:00:00][{int(y)}.{int(m)}.{int(d)}.24]: LLMB|v5|{body}"


def desk_for(tmp_path, answers, focus_state):
    asked, delivered = [], []

    def ask(prompt):
        asked.append(prompt)
        return answers.pop(0) if answers else None

    def deliver(order):
        delivered.append(order)
        return SimpleNamespace(channel="live", ok=True, text="ok")

    desk = decisions.Desk("GER", decisions.parse("all=game_ai,focus=llm"), ask=ask, deliver=deliver,
                          index=SimpleNamespace(focuses_for=lambda tag: tree()), run_dir=tmp_path,
                          focus_state=focus_state)
    return desk, asked, delivered


def rows(tmp_path) -> list[dict]:
    path = tmp_path / decisions.LOG_FILE
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []


def save_dir(tmp_path) -> Path:
    folder = tmp_path / "save games"
    folder.mkdir()
    shutil.copy(START, folder / "TEST_FAIL_AUS_seyss_inquart_not_hired_1939_8_15.hoi4")
    old = folder / "autosave.hoi4"                    # the last session's 1945 autosave: not this game
    old.write_text('HOI4txt\ndate="1945.6.1.12"\ncountries={\n\tGER={\n\t}\n}\n', encoding="utf-8")
    return folder


def picks(delivered):
    return [o["arguments"].get("focus") for o in delivered if o["arguments"].get("focus")]


def test_546_the_start_saves_completed_focuses_are_read_from_its_focus_block():
    completed, current = decisions.save_focus(START, "GER")
    assert RHINE in completed and len(completed) == 43 and current == RUNNING
    assert decisions.save_focus(START, "SOV") is None              # no block for the country


def test_546_a_focus_completed_in_the_start_save_is_never_offered_nor_accepted(tmp_path):
    loaded = ["1939-08-16"]                             # the log's first date: a day after the save
    state = decisions.GameFocus("GER", lambda: None, save_dir(tmp_path), lambda: loaded[0])
    desk, asked, delivered = desk_for(tmp_path, [{"focus": RHINE, "why": "not yet remilitarized"},
                                                 {"focus": TREATY}], state)
    desk.begin()
    assert desk.current == RUNNING
    desk.step()
    assert "when GER_establish_production_targets completes" in asked[0]
    assert f"- {RHINE}" not in asked[0] and f"- {TREATY}" in asked[0]
    assert RHINE not in picks(delivered)
    refused = [r for r in rows(tmp_path) if r["what"] == "answer refused"]
    assert refused and f"{RHINE} is completed already in this game" in refused[0]["why"]
    desk.step()
    assert f"{RHINE} is completed already in this game" in asked[1]     # the LLM is told why
    assert picks(delivered) == [TREATY]


def test_546_before_any_picture_of_this_game_the_desk_waits_then_asks_knowing_what_is_done(tmp_path):
    loaded: list = [None]                               # the game is still at the menu
    state = decisions.GameFocus("GER", lambda: None, save_dir(tmp_path), lambda: loaded[0])
    desk, asked, delivered = desk_for(tmp_path, [{"focus": RHINE}], state)
    desk.begin()
    assert desk.pending() == [] and picks(delivered) == []
    assert delivered[0] == {"name": "pick_focus", "arguments": {"wait": True}}     # the slot is held
    assert [r for r in rows(tmp_path) if r["what"].startswith("question waits")]
    loaded[0] = "1939-08-16"
    desk.feed([line("1939-08-16", "focus|tag=GER|id=" + RUNNING)])
    assert desk.pending() == ["focus"]
    desk.step()
    assert f"- {RHINE}" not in asked[0] and "when GER_establish_production_targets completes" in asked[0]
    assert RHINE not in picks(delivered)


def test_546_a_focus_state_that_knows_nothing_yet_means_no_question(tmp_path):
    """WorldWatch.focus_state before a save of this game is read. The old desk asked at once with
    nothing marked done and took the Rhineland."""
    known: list = [None]
    desk, asked, delivered = desk_for(tmp_path, [{"focus": RHINE}, {"focus": TREATY}], lambda: known[0])
    desk.begin()
    desk.step()
    assert asked == [] and picks(delivered) == []
    known[0] = decisions.save_focus(START, "GER")
    desk.feed([line("1939-08-16", "state|tag=GER")])
    desk.step()
    desk.step()
    assert picks(delivered) == [TREATY] and f"- {RHINE}" not in asked[0]


def test_546_the_watchs_save_of_this_game_comes_before_the_start_save(tmp_path):
    seen = [None]
    state = decisions.GameFocus("GER", lambda: seen[0], save_dir(tmp_path), lambda: "1939-08-16")
    assert RHINE in state()[0] and "started from" in state.source
    seen[0] = ([RHINE, RUNNING], "GER_trade_deal_with_sweden")
    assert state() == ([RHINE, RUNNING], "GER_trade_deal_with_sweden")


def test_546_a_1936_start_with_no_save_has_completed_nothing_and_another_date_is_not_known(tmp_path):
    empty = tmp_path / "save games"
    empty.mkdir()
    assert decisions.GameFocus("GER", None, empty, lambda: "1936-01-02")() == ([], None)
    assert decisions.GameFocus("GER", None, empty, lambda: "1939-08-16")() is None
    # a save of another date is not the start of this game
    shutil.copy(START, empty / "start.hoi4")
    assert decisions.GameFocus("GER", None, empty, lambda: "1940-01-01")() is None


def test_546_the_question_is_asked_after_a_month_with_no_picture_and_says_so(tmp_path):
    desk, asked, _ = desk_for(tmp_path, [{"focus": TREATY}], lambda: None)
    desk.feed([line("1939-08-16", "state|tag=GER")])
    desk.begin()
    desk.feed([line("1939-09-10", "state|tag=GER")])
    assert desk.pending() == []
    desk.feed([line("1939-09-17", "state|tag=GER")])
    assert desk.pending() == ["focus"]
    desk.step()
    assert "completed focuses are not known" in asked[0]


def test_546_the_watch_says_nothing_before_it_has_read_a_save():
    watch = WorldWatch.__new__(WorldWatch)
    watch._lock, watch._seen, watch._completed, watch._current = threading.Lock(), None, [], None
    assert watch.focus_state() is None
    watch._seen, watch._completed, watch._current = ("x", 1.0, 2), [RHINE], RUNNING
    assert watch.focus_state() == ([RHINE], RUNNING)


def test_546_play_ai_gives_the_desk_the_start_save_of_its_user_folder(tmp_path, monkeypatch):
    from hoi4_harness import cli

    got = {}

    class Desk:
        def __init__(self, tag, settings, **kw):
            got.update(kw)

        def start(self, tail):
            return self

    monkeypatch.setattr(decisions, "Desk", Desk)
    monkeypatch.setattr(decisions, "LogTail", lambda path: None)
    import hoi4_harness.responder as responder

    monkeypatch.setattr(responder, "default_session_factory", lambda *a, **k: lambda *a2, **k2: None)
    args = SimpleNamespace(decide="all=game_ai,focus=llm", live_channel=True, chat_model="m",
                           plan_model="m", command_dll=None, command_route=None)
    sight = SimpleNamespace(watch=SimpleNamespace(focus_state=lambda: None), lookup=None)
    responder_ = SimpleNamespace(_write_system=lambda kind: "", _world_text=lambda: "")
    user = tmp_path / "user"
    user.mkdir()
    shutil.copytree(save_dir(tmp_path), user / "save games")
    os.environ.pop("HOI4_DECIDE", None)
    cli._start_decisions(args, "GER", responder_, SimpleNamespace(deliver=lambda o: None),
                         SimpleNamespace(index=None), sight, tmp_path, tmp_path, tmp_path / "game.log",
                         [], None, lambda s: None, user=user)
    state = got["focus_state"]
    assert isinstance(state, decisions.GameFocus) and state.save_dir == user / "save games"


def test_546_after_the_wait_ran_out_the_next_questions_are_asked_at_once(tmp_path):
    desk, asked, delivered = desk_for(tmp_path, [{"focus": TREATY}, {"focus": SWEDEN}], lambda: None)
    desk.feed([line("1939-08-16", "state|tag=GER")])
    desk.begin()
    desk.feed([line("1939-09-17", "state|tag=GER")])
    desk.step()
    assert picks(delivered) == [TREATY]
    # the pick starts: the LLM's pick, followed, not "already running" (no picture, not synced)
    desk.feed([line("1939-09-18", "focus|tag=GER|id=" + TREATY)])
    started = [r for r in rows(tmp_path) if r.get("focus") == TREATY and "started" in r["what"]]
    assert started and started[0]["followed"] is True and desk.pick is None
    assert desk.pending() == ["focus"]                # asked again at once, not after 31 more days
    desk.step()
    assert picks(delivered) == [TREATY, SWEDEN]
    waits = [r for r in rows(tmp_path) if r["what"].startswith("question waits")]
    assert len(waits) == 1


def test_546_after_a_load_the_left_timelines_save_is_not_the_picture(tmp_path):
    folder = save_dir(tmp_path)
    loaded = ["1939-08-16"]
    watch = [([RUNNING], SWEDEN)]       # the left timeline's save, as the watch holds it after the load
    state = decisions.GameFocus("GER", lambda: watch[0], folder, lambda: loaded[0])
    desk, asked, delivered = desk_for(tmp_path, [{"focus": RHINE}, {"focus": TREATY}], state)
    desk.feed([line("1939-12-01", "focus|tag=GER|id=" + SWEDEN)])
    loaded[0] = "1939-08-16"
    desk.feed([line("1939-08-16", "focus|tag=GER|id=" + RUNNING)])    # the date went back: a load
    assert state() is not None and RHINE in state()[0]                 # the start save, not the watch
    desk.step()
    assert f"- {RHINE}" not in asked[-1]
    desk.step()
    assert RHINE not in picks(delivered)
    watch[0] = ([RHINE, RUNNING], TREATY)               # the watch reads a save of the new timeline
    assert state() == ([RHINE, RUNNING], TREATY)


def test_546_a_start_save_not_found_is_looked_for_again(tmp_path):
    folder = tmp_path / "save games"
    folder.mkdir()
    state = decisions.GameFocus("GER", None, folder, lambda: "1939-08-16")
    assert state() is None
    shutil.copy(START, folder / "late.hoi4")          # written after the first look
    assert RHINE in state()[0]
