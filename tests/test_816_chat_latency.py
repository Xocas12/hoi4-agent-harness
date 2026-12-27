"""#816: the reply to the person's chat line, stage by stage. The model was the smallest stage of the
12-27 live checks (median 2.5 s of a 26.9 s wait); the looks, the line checks after the model and
a turn answering another LLM country were the rest. These tests pin each cut and the measure.

No test spends a model call: the sessions are test_baked_chat's fakes, the game is
test_496_live_sight's fake game, and the slow sights below are stand-ins."""

from __future__ import annotations

import json
import threading
import time

from hoi4_harness import prelook, rehearsal_grade, world_sight
from test_496_live_sight import Index, make_game, sight_for
from test_baked_chat import World

# --- the measure -----------------------------------------------------------------------------------


def _clause(ident: str):
    return next(run for i, _title, run in rehearsal_grade.CHECKS if i == ident)


def _session(tmp_path, chat_rows, timeline_rows=()):
    folder = tmp_path / "play-pol-vs-ger"
    (folder / "ger").mkdir(parents=True)
    (folder / "session.json").write_text(json.dumps({"ais": ["GER"]}), encoding="utf-8")
    (folder / "chat.jsonl").write_text("".join(json.dumps(r) + "\n" for r in chat_rows),
                                       encoding="utf-8")
    (folder / "ger" / "timeline.jsonl").write_text(
        "".join(json.dumps(r) + "\n" for r in timeline_rows), encoding="utf-8")
    return rehearsal_grade.Run(folder, span="all")


def test_816_the_grader_reports_the_first_reply_median_and_max_against_a_target(tmp_path):
    chat = [{"id": 1, "ts": 100.0, "from": "person", "to": "GER", "text": "who holds minsk?"},
            {"id": 2, "ts": 104.0, "from": "SOV", "to": "person", "text": "we do", "reply_to": 1},
            {"id": 3, "ts": 108.0, "from": "GER", "to": "person", "text": "the soviets", "reply_to": 1},
            {"id": 4, "ts": 200.0, "from": "person", "to": "global", "text": "anyone?"},
            {"id": 5, "ts": 212.0, "from": "GER", "to": "person", "text": "yes", "reply_to": 4},
            {"id": 6, "ts": 300.0, "from": "person", "to": "GER", "text": "hello?"}]
    stages = {"pickup_s": 0.4, "looks_s": 2.0, "prompt_s": 0.5, "model_s": 2.5, "checks_s": 0.3}
    timeline = [{"ts": 108.0, "kind": "chat_reply", "to": ["person"], "stages": stages}]
    run = _session(tmp_path, chat, timeline)
    assert rehearsal_grade.chat_latency(run.chat()) == ([4.0, 12.0], 1)   # the first reply, any country
    got = _clause("#816")(run)
    assert got.verdict == rehearsal_grade.PASS
    assert "2 person lines answered (1 not): first reply median 8.0 s" in got.evidence[0]
    assert "max 12.0 s" in got.evidence[0]
    assert "looks 2.0/2.0" in got.evidence[1] and "model 2.5/2.5" in got.evidence[1]


def test_816_a_slow_median_or_one_reply_past_the_bound_fails(tmp_path):
    slow = [{"id": 1, "ts": 0.0, "from": "person", "to": "GER", "text": "a"},
            {"id": 2, "ts": 20.0, "from": "GER", "to": "person", "text": "b", "reply_to": 1}]
    assert _clause("#816")(_session(tmp_path / "a", slow)).verdict == rehearsal_grade.FAIL
    one_late = slow[:1] + [{**slow[1], "ts": 5.0}] + [
        {"id": 3, "ts": 100.0, "from": "person", "to": "GER", "text": "c"},
        {"id": 4, "ts": 103.0, "from": "GER", "to": "person", "text": "d", "reply_to": 3},
        {"id": 5, "ts": 200.0, "from": "person", "to": "GER", "text": "e"},
        {"id": 6, "ts": 290.0, "from": "GER", "to": "person", "text": "f", "reply_to": 5}]
    got = _clause("#816")(_session(tmp_path / "b", one_late))
    assert got.verdict == rehearsal_grade.FAIL and "over the max: 90.0 s" in " ".join(got.evidence)


def _ger(tmp_path, monkeypatch, chat):
    w = World(tmp_path, monkeypatch, person="POL", llm=("GER",))
    r = w.responder("GER", chat)
    g, s = make_game(tmp_path / "game")
    r.live_sight = sight_for(g, s)
    r._log = lambda *_a: None
    return w, r


def _timeline(r) -> list[dict]:
    path = r.run_dir / "timeline.jsonl"
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def test_816_a_chat_turn_records_where_its_time_went(tmp_path, monkeypatch):
    def chat(text, session, **_):
        return {"messages": [{"to": "person", "text": "the soviets hold minsk."}],
                "wants_plan_change": False}

    w, r = _ger(tmp_path, monkeypatch, chat)
    w.log.post("person", "GER", "who holds minsk?")
    assert r.tick()["chat"].sent
    row = [x for x in _timeline(r) if x.get("kind") == "chat_reply"][-1]
    stages = row["stages"]
    for name in ("pickup_s", "looks_s", "prompt_s", "model_s", "checks_s", "first_line_s"):
        assert isinstance(stages.get(name), (int, float)) and stages[name] >= 0, name
    assert stages["first_line_s"] <= row["waited_s"] + 0.5


# --- the cuts --------------------------------------------------------------------------------------


def test_816_a_live_answer_is_given_again_while_the_game_stands_at_its_hour(tmp_path):
    g, s = make_game(tmp_path)
    sight = sight_for(g, s)
    first = prelook.TurnLooks(sight, "GER", index=Index())
    hour = {"now": None}
    memo = prelook.LookMemo(lambda: hour["now"])
    first.memo = memo
    first.before(["who holds minsk?"])
    asked = sight.asked
    assert asked >= 1 and 206 in first.states
    hour["now"] = prelook.game_hour(first.looks[0].as_of)          # the game has not moved since
    again = prelook.TurnLooks(sight, "GER", index=Index(), memo=memo)
    again.before(["and minsk now?"])
    assert sight.asked == asked, "the game was asked again"
    assert again.states[206]["controller"] == "SOV"
    look = again.looks[0]
    assert look.live and look.seconds == 0.0
    assert "game.log shows no later hour" in look.as_of and "s ago" in look.as_of
    assert "Minsk (state 206): controlled by SOV" in again.prompt()
    # the game moved on: asked again
    hour["now"] = "1999.01.01.01"
    moved = prelook.TurnLooks(sight, "GER", index=Index(), memo=memo)
    moved.before(["minsk?"])
    assert sight.asked > asked


def test_816_a_memo_row_past_its_age_is_not_given_again():
    clock = {"t": 0.0}
    memo = prelook.LookMemo(lambda: "1940.6.28.12", clock=lambda: clock["t"], max_s=60.0)
    memo.take({"as_of": "game hour 1940.06.28.12 (live: asked the game 0.0 s ago)",
               "states": [{"state": 206, "controller": "SOV"}]})
    assert memo.get(("state", 206))[0]["controller"] == "SOV"
    clock["t"] = 61.0
    assert memo.get(("state", 206)) is None
    memo.take({"live": False, "states": [{"state": 207, "controller": "GER"}],
               "as_of": "game hour 1940.06.28.12"})
    assert memo.get(("state", 207)) is None                     # a not-live answer is never kept


class _NotReady:
    """A LiveSight whose channel is not ready (a paused game) over a save read that takes long:
    the fallback screens block until released. Waits are fake; ``firsts`` records how many save
    screens were under way when a look first waited for one."""

    def __init__(self):
        self.release = threading.Event()
        self.sight = world_sight.LiveSight("GER", self._never, lambda seq: None,
                                           why_not=lambda: "the live channel is not ready: game paused")
        self.sight.wait = self.wait
        self.firsts: list[int] = []

    @staticmethod
    def _never(*_a):
        raise AssertionError("posted on a channel that is not ready")

    def wait(self, event, seconds):
        renders = [ev for ev, _box in self.sight._rendering.values()]
        if any(event is ev for ev in renders) and not self.firsts:
            self.firsts.append(len(renders))
        return event.is_set()

    def screen(self, view, ident):
        self.release.wait(5.0)
        return {"view": view, "state": 206, "held_by": "SOV", "save_date": "1940-05-01"}

    def finish(self):
        self.release.set()
        for thread in threading.enumerate():
            if thread.name in ("look-save-screen", "turn-looks"):
                thread.join(5)


def test_816_with_the_channel_not_ready_the_save_screens_of_a_turn_start_together(tmp_path):
    slow = _NotReady()
    try:
        looks = prelook.TurnLooks(slow.sight, "GER", index=Index(), fallback=slow.screen)
        looks._peeked([206, 300], ["SOV", "ENG"])
        # every screen the turn's looks fall back to was under way before the first one was waited
        # for: four looks wait about one bound, not one each
        assert slow.firsts == [4]
    finally:
        slow.finish()


def test_816_the_save_screens_are_not_started_early_while_the_channel_is_ready():
    sight = world_sight.LiveSight("GER", lambda *a: None, lambda seq: None)
    started = []
    looks = prelook.TurnLooks(sight, "GER", index=Index(), fallback=lambda v, i: started.append(i))
    assert looks._prefetch([206], ["SOV"]) == 0 and not started


class _Slow:
    """A sight whose every look takes ``seconds`` of real time (or until ``release``)."""

    peek = None

    def __init__(self, seconds):
        self.seconds, self.looks = seconds, 0
        self.release = threading.Event()

    def look(self, ident, fallback=None, peek=False):
        self.looks += 1
        self.release.wait(self.seconds)
        return {"live": True, "as_of": "game hour 1940.06.28.12",
                "states": [{"state": int(i), "controller": "GER"} for i in str(ident).split(", ")]}


def test_816_the_looks_a_drafted_line_needs_share_one_cap_per_turn(monkeypatch):
    monkeypatch.setattr(prelook, "CHECK_LOOKS_CAP_S", 0.4, raising=False)
    sight = _Slow(3.0)
    looks = prelook.TurnLooks(sight, "GER", index=Index())
    began = time.monotonic()
    try:
        looks.check("we lost minsk.")
        looks.check("we still hold moscow.")
        took = time.monotonic() - began
    finally:
        sight.release.set()
        for thread in threading.enumerate():
            if thread.name == "turn-looks":
                thread.join(5)
    assert took < 1.5, f"the line checks waited {took:.1f} s for looks"
    assert any("capped" in m for m in looks.misses)


def test_816_an_llm_only_turn_gives_way_to_the_person_before_its_model_call(tmp_path, monkeypatch):
    prompts = []

    def chat(text, session, **_):
        prompts.append(text)
        return {"messages": [{"to": "SOV", "text": "noted, comrades."},
                             {"to": "person", "text": "minsk is soviet."}], "wants_plan_change": False}

    w, r = _ger(tmp_path, monkeypatch, chat)
    real = r._look_first

    def look_first(role, texts):
        out = real(role, texts)
        if not prompts and len(w.log.messages()) == 1:
            w.log.post("person", "GER", "who holds minsk?")      # came in during the looks
        return out

    r._look_first = look_first
    w.log.post("SOV", "GER", "We take the east of Poland as agreed.")
    assert r.chat_turn() is None and not prompts                   # no model call for SOV alone
    assert any(x.get("kind") == "chat_yield" for x in _timeline(r))
    result = r.chat_turn()                                         # the next poll: both together
    assert len(prompts) == 1
    assert "who holds minsk?" in prompts[0] and "We take the east of Poland" in prompts[0]
    assert {s.message.to for s in result.sent} == {"SOV", "person"}
