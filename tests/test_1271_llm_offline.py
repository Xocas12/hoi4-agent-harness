"""#1271: the LLM going offline (a usage limit, a failed login, an outage) is noticed, told to the
person once, holds the game when the harness may pause it, is graded as "LLM online" lost, and
ends an unattended soak cleanly with a save it resumes from.

V1-B (12-28): the weekly limit at 04:35; every turn of the four LLM countries failed from 1943-12
to 1945-06 at speed 5, nobody was told, and the report said "LLM online: yes"."""

from __future__ import annotations

import json
import shutil
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from hoi4_harness import clock as game_clock
from hoi4_harness import llm_status as LS
from hoi4_harness import soak as SK
from hoi4_harness.agent.llm.claude_session import Reply
from test_654_soak import FAST, PLAN, START, Game, write_save
from test_baked_chat import World

LIMIT = "You've hit your weekly limit · resets 12am (Europe/Paris) · out of usage credits"
FIXTURE = Path(__file__).parent / "fixtures" / "v1_van_b_outage"
#: Paris in winter. A fixed zone, so the tests need no tz database (a Windows Python has none
#: without the tzdata package, which the harness does not depend on).
PARIS = timezone(timedelta(hours=1))


@pytest.fixture(autouse=True)
def _paris(monkeypatch):
    monkeypatch.setattr(LS, "_zone", lambda name: PARIS if name == "Europe/Paris" else None)


class Clock:
    def __init__(self, t=None):
        self.t = t if t is not None else datetime(2026, 12, 28, 4, 35, tzinfo=PARIS).timestamp()

    def __call__(self):
        return self.t


def health(tmp_path, tag="GER", tags=("GER", "SOV", "ENG", "FRA"), pausing=True, clock=None):
    said: list[tuple[str, str]] = []
    marks: list[tuple[str, dict]] = []
    h = LS.Health(tag, tmp_path, tags=tags, push=lambda text, state: said.append((state, text)),
                  mark=lambda kind, **f: marks.append((kind, f)), clock=clock or Clock(),
                  pausing=pausing)
    return h, said, marks


# --- (a) what is offline, and when it comes back ----------------------------------------------


def test_1271_a_a_usage_limit_and_a_login_are_offline_at_once_with_the_reset_read():
    assert LS.classify(LIMIT) == LS.LIMIT
    assert LS.classify("Invalid API key · Please run /login") == LS.LOGIN
    assert LS.classify("API Error: 529 overloaded") is None
    now = datetime(2026, 12, 28, 4, 35, tzinfo=PARIS).timestamp()
    at, words = LS.reset_at(LIMIT, now)
    assert words == "12am (Europe/Paris)"
    assert datetime.fromtimestamp(at, PARIS) == datetime(2026, 12, 29, 0, 0, tzinfo=PARIS)
    at, _w = LS.reset_at("Claude usage limit reached. Your limit resets Jan 2, 5pm (Europe/Paris)", now)
    assert datetime.fromtimestamp(at, PARIS) == datetime(2027, 1, 2, 17, 0, tzinfo=PARIS)
    assert LS.reset_at("Invalid API key", now) == (None, "")


def test_1271_a_one_failed_turn_is_not_offline_several_over_minutes_are(tmp_path):
    clock = Clock()
    h, said, _m = health(tmp_path, clock=clock)
    h.result(Reply(is_error=True, error="API Error: 529 overloaded"))
    assert not h.is_offline and h.gate() is None
    clock.t += 200
    h.result(Reply(is_error=True, error="API Error: 529 overloaded"))
    clock.t += 200
    h.result(Reply(is_error=True, error="API Error: 529 overloaded"))
    assert not h.is_offline                  # three failures, but over less than OUTAGE_S
    clock.t += 300
    h.result(Reply(is_error=True, error="API Error: 529 overloaded"))
    assert h.is_offline and h.kind == LS.OUTAGE
    # an answered turn between failures starts the count again
    h2, _s, _m2 = health(tmp_path / "b", clock=clock)
    for _ in range(5):
        h2.result(Reply(is_error=True, error="boom"))
        clock.t += 300
        h2.result(Reply(structured={"ok": 1}))
    assert not h2.is_offline


def test_1271_a_the_limit_is_offline_at_once_and_calls_wait_for_a_probe(tmp_path):
    clock = Clock()
    h, _said, marks = health(tmp_path, clock=clock)
    h.result(Reply(is_error=True, error=LIMIT))
    assert h.is_offline and h.kind == LS.LIMIT and h.reset_words == "12am (Europe/Paris)"
    assert marks[-1][0] == "llm_offline" and marks[-1][1]["outage"] == LS.LIMIT
    # (c) no call until the reset: every turn in between is refused without a model call
    assert all(h.gate() is not None for _ in range(50))
    clock.t = h.reset + LS.AFTER_RESET_S
    assert h.probe_due() and h.gate() is None            # the probe
    assert h.gate() is not None                          # one probe, not one per turn
    h.result(Reply(is_error=True, error="API Error: 529 overloaded"))   # not back: a later one
    clock.t += LS.PROBE_S[0] - 1
    assert not h.probe_due()
    clock.t += 2
    assert h.gate() is None
    h.result(Reply(structured={"ok": 1}))
    assert not h.is_offline and marks[-1][0] == "llm_online"


# --- (b) the person is told once ---------------------------------------------------------------


def test_1271_b_the_person_is_told_once_who_why_and_when_and_once_when_back(tmp_path):
    clock = Clock()
    pushed: list[tuple[str, str]] = []
    hs = {}
    for tag in ("GER", "SOV", "ENG", "FRA"):
        hs[tag] = LS.Health(tag, tmp_path, tags=("GER", "SOV", "ENG", "FRA"), clock=clock,
                            push=lambda text, state: pushed.append((state, text)), pausing=True)
    for h in hs.values():
        for _ in range(3):              # turn after turn: still one notice
            h.result(Reply(is_error=True, error=LIMIT))
            clock.t += 30
    assert [s for s, _t in pushed] == ["offline"]
    text = pushed[0][1]
    assert "GER, SOV, ENG, FRA" in text and "usage limit" in text and "12am (Europe/Paris)" in text
    assert "paused" in text and "unpause" in text
    assert set(LS.offline(tmp_path)) == {"GER", "SOV", "ENG", "FRA"}
    # one country's probe answers: the others try at once, and one "back" notice in all
    clock.t = hs["GER"].reset + LS.AFTER_RESET_S
    assert hs["GER"].gate() is None
    hs["GER"].result(Reply(structured={}))
    assert [s for s, _t in pushed] == ["offline"]       # three still offline: not yet
    for tag in ("SOV", "ENG", "FRA"):
        assert hs[tag].probe_due()                      # GER is back: no waiting for the backoff
        assert hs[tag].gate() is None
        hs[tag].result(Reply(structured={}))
    assert [s for s, _t in pushed] == ["offline", "online"] and LS.offline(tmp_path) == {}
    assert "back online" in pushed[1][1]


def test_1271_b_with_pausing_off_the_notice_says_the_game_goes_on(tmp_path):
    h, said, _m = health(tmp_path, pausing=False)
    h.result(Reply(is_error=True, error="Invalid API key · Please run /login"))
    (state, text), = said
    assert state == "offline" and "login failed" in text and "game goes on" in text
    assert "paused" not in text


# --- (c) the responder: no loop of calls, the notice in the chat box, the game held -----------


class Hold:
    """A stand-in clock.ClockHold that records what it is asked."""

    made: list[Hold] = []

    def __init__(self, clock, name, folder, *, max_s=game_clock.MAX_HOLD_S, **_kw):
        self.clock, self.name, self.folder, self.max_s = clock, name, folder, max_s
        self.calls: list[str] = []
        Hold.made.append(self)

    def begin(self, why="", *, early=False):
        self.calls.append(f"begin {why}")
        return True

    def end(self):
        self.calls.append("end")

    def sweep(self):
        return False


def limited(text, session, **_):
    return Reply(is_error=True, error=LIMIT)


def test_1271_c_a_limit_holds_the_game_tells_the_person_and_makes_no_more_calls(tmp_path, monkeypatch):
    Hold.made = []
    monkeypatch.setattr(game_clock, "ClockHold", Hold)
    w = World(tmp_path, monkeypatch, person=None, llm=("SOV",))
    base = Hold("clock", "ger-plan", tmp_path / "holds")
    r = w.responder("GER", plan=limited)
    # the harness may pause (an unattended run): the urgent lane's hold, which plan jobs leave alone
    r.urgent_hold, r.llm_health.pausing = base, True
    clock = Clock()
    r.llm_health.clock = clock
    from hoi4_harness.responder import Job

    r.plan_job(Job(reasons=["news"]))
    assert r.llm_health.is_offline and len(r.plan_session.prompts) == 1
    for _ in range(5):                                   # turns while offline: no model call
        r.plan_job(Job(reasons=["news"]))
        r.speak_session.ask("hello")
    assert len(r.plan_session.prompts) == 1 and r.speak_session.prompts == []
    # (b) the chat box's alert strip, the person's audience, once
    notices = [a for a in w.feed.alerts() if a.text.startswith("LLM offline")]
    assert len(notices) == 1 and notices[0].audience == "person"
    assert "GER, SOV" in notices[0].text and "12am (Europe/Paris)" in notices[0].text
    # (c) its own hold, kept past the reset, not the plan hold's 15 minutes
    hold = next(h for h in Hold.made if h.name == "ger-llm-offline")
    assert hold.calls == ["begin the LLM is offline: limit"]
    assert hold.max_s >= r.llm_health.reset - clock.t > game_clock.MAX_HOLD_S
    # a hold file that long still counts after the plan hold's 15 minutes, so another country's
    # hold ending does not resume the game
    folder = tmp_path / "holds"
    folder.mkdir()
    (folder / "ger-llm-offline.hold").write_text(json.dumps(
        {"t": 1000.0, "pid": 1, "max_s": hold.max_s, "phase": "think"}), encoding="utf-8")
    (folder / "sov-plan.hold").write_text(json.dumps({"t": 1000.0, "pid": 1}), encoding="utf-8")
    later = 1000.0 + game_clock.MAX_HOLD_S + 600
    rows = game_clock.live_holds(folder, now=lambda: later, alive=lambda pid: True)
    assert [row["max_s"] for row in rows] == [hold.max_s]
    # the probe after the reset answers: the hold ends, the person is told
    r.quick_session.script = lambda text, session, **_: Reply(text="OK")
    clock.t = r.llm_health.reset + LS.AFTER_RESET_S
    probe = r._llm_probe_tick()
    probe.join(5)
    assert not r.llm_health.is_offline and hold.calls[-1] == "end"
    assert r.quick_session.prompts == ["Reply with the word OK."]
    assert any(a.text.startswith("LLM back online") for a in w.feed.alerts())
    r.close()


def test_1271_c_without_a_hold_the_game_goes_on_and_the_notice_says_so(tmp_path, monkeypatch):
    w = World(tmp_path, monkeypatch, person="ENG", llm=("SOV",))
    r = w.responder("GER", plan=limited)
    from hoi4_harness.responder import Job

    r.plan_job(Job(reasons=["news"]))
    (notice,) = [a for a in w.feed.alerts() if a.text.startswith("LLM offline")]
    assert "game goes on" in notice.text and r._llm_hold is None
    r.close()


# --- (d) the grader -----------------------------------------------------------------------------


def test_1271_d_v1_bs_own_files_grade_llm_online_lost_from_1943_12(tmp_path):
    run = tmp_path / "v1-van-b"
    shutil.copytree(FIXTURE, run)
    verdict = SK.regrade(run)
    check = verdict["checks"]["LLM online"]
    assert not check["ok"] and not verdict["pass"]
    outages = SK.llm_outages(run / "session")
    assert {o["tag"] for o in outages} == {"GER", "SOV", "ENG", "FRA"}
    ger = next(o for o in outages if o["tag"] == "GER")
    assert ger["from_date"] == "1943-12-14" and ger["to_date"] == "1945-06-05"
    assert ger["kind"] == LS.LIMIT and "weekly limit" in ger["why"] and ger["ongoing"]
    assert ger["failed_turns"] == 270
    assert "LLM offline (limit) from game 1943-12-1" in check["detail"]
    assert "weekly limit" in check["detail"] and "still offline at the end" in check["detail"]
    assert (ger["to_ts"] - ger["from_ts"]) / 60 > 60


def test_1271_d_its_own_marks_count_and_a_few_failed_turns_do_not(tmp_path):
    folder = tmp_path / "session" / "m" / "ger"
    folder.mkdir(parents=True)
    rows = [{"ts": 0, "kind": "decided", "date": "1936-01-02", "error": True},
            {"ts": 60, "kind": "decided", "date": "1936-01-03", "error": True},
            {"ts": 120, "kind": "decided", "date": "1936-01-04"},
            {"ts": 5000, "kind": "llm_offline", "date": "1937-01-01", "outage": "login", "why": "401"},
            {"ts": 5600, "kind": "llm_online", "date": "1937-01-01"}]
    (folder / "timeline.jsonl").write_text("\n".join(json.dumps(r) for r in rows), encoding="utf-8")
    (out,) = SK.llm_outages(tmp_path / "session")
    assert out["kind"] == "login" and out["from_date"] == "1937-01-01" and not out["ongoing"]


# --- (e) an unattended soak stops cleanly and resumes ------------------------------------------


class OfflineGame(Game):
    def __init__(self, user, *, offline_at=None, reset=None, **kw):
        super().__init__(user, **kw)
        self.offline_at, self.reset = offline_at, reset

    def sleep(self, seconds):
        super().sleep(seconds)
        if (self.offline_at is not None and self.session is not None and not self.dead
                and self.day >= self.offline_at):
            self.offline_at = None
            (self.session / LS.STATUS_FILE).write_text(json.dumps({"countries": {"GER": {
                "state": "offline", "kind": "limit", "why": LIMIT, "since": time.time(),
                "reset": self.reset, "reset_words": "12am (Europe/Paris)"}}}), encoding="utf-8")


def _soak(tmp_path, **kw):
    user = tmp_path / "rig" / "user"
    if not (user / "save games" / "START.hoi4").is_file():
        write_save(user / "save games" / "START.hoi4", START)
        (user / "logs").mkdir(parents=True)
        (user / "logs" / "game.log").write_text("log\n", encoding="utf-8")
        (tmp_path / "llmb_cmd.dll").write_bytes(b"MZ")
    from hoi4_harness import bench_live as BL

    game = OfflineGame(user, **kw)
    soak = SK.Soak(PLAN, BL.RigPaths(user_dir=user, dll=tmp_path / "llmb_cmd.dll"), tmp_path / "out",
                   driver=game, timing=FAST, log=lambda m: None)
    return soak, game, user


def test_1271_e_a_soak_stops_with_a_save_when_the_llm_goes_offline_and_resumes_from_it(tmp_path):
    soon = time.time() + 3600
    soak, game, user = _soak(tmp_path, offline_at=100, reset=soon)
    state = soak.run()
    assert state["status"] == SK.STOPPED and len(state["legs"]) == 1
    leg = state["legs"][0]
    assert "the LLM went offline for GER" in leg["why"] and "--resume" in leg["why"]
    assert leg["offline"]["save"] == "SOAK_t_leg2.hoi4" and leg["offline"]["kind"] == "limit"
    assert (user / "save games" / "SOAK_t_leg2.hoi4").is_file()
    assert game.posts[-2:] == [["pause"], ["save"]] and game.killed == [leg["game_pid"]]
    assert len(game.spawned) == 1                       # no restart loop while offline
    # --resume before the reset: not started
    soak2, game2, _u = _soak(tmp_path)
    assert soak2.load()
    state = soak2.run(resume=True)
    assert state["status"] == SK.STOPPED and "resume after that" in state["why"]
    assert game2.spawned == []
    # after it: the next leg starts from the save the stop made, with the stale status gone
    data = json.loads((tmp_path / "out" / SK.STATE_FILE).read_text(encoding="utf-8"))
    data["legs"][0]["offline"]["reset"] = time.time() - 60
    (tmp_path / "out" / SK.STATE_FILE).write_text(json.dumps(data), encoding="utf-8")
    soak3, game3, _u = _soak(tmp_path)
    assert soak3.load()
    state = soak3.run(resume=True)
    assert state["legs"][1]["save"] == "SOAK_t_leg2.hoi4" and state["legs"][1]["why"] == "end date"
    assert not (soak3.session / LS.STATUS_FILE).exists()


# --- (c) a person who unpauses during the outage owns the clock from then on ------------------


def _held_world(tmp_path, monkeypatch, tags=("GER", "SOV")):
    """LLM countries whose sessions may pause (pause=urgent and the like) on one fake game."""
    from test_481_clock_hold import FakeGame
    from test_481_clock_hold import hold as make_hold

    game = FakeGame(paused=False, speed=3)
    w = World(tmp_path, monkeypatch, person=None, llm=tuple(t for t in tags))
    clock = Clock()
    rs = {}
    for tag in tags:
        r = w.responder(tag, plan=limited)
        base = make_hold(game, tmp_path, name=f"{tag.lower()}-urgent")
        r.urgent_hold, r.llm_health.pausing, r.llm_health.clock = base, True, clock
        rs[tag] = r
    return game, rs, clock


def _offline(r):
    from hoi4_harness.responder import Job

    r.plan_job(Job(reasons=["news"]))


def _back(r, clock):
    r.quick_session.script = lambda text, session, **_: Reply(text="OK")
    clock.t = max(clock.t, r.llm_health.reset + LS.AFTER_RESET_S)
    probe = r._llm_probe_tick()
    probe.join(5)
    assert not r.llm_health.is_offline


def _tick(r):
    r._llm_hold_looked = float("-inf")       # the look's 15 s spacing is not what is tested
    r.tick()


def test_1271_c_a_person_pauses_after_unpausing_and_the_llm_coming_back_leaves_it_paused(
        tmp_path, monkeypatch):
    game, rs, clock = _held_world(tmp_path, monkeypatch)
    for r in rs.values():
        _offline(r)
    assert game.paused and all(r._llm_hold is not None for r in rs.values())
    game.paused = False                      # the person unpauses, in the game's own UI
    _tick(rs["GER"])
    game.paused = True                       # ... plays a while, and pauses again
    sent = len(game.posts())
    for r in rs.values():
        _back(r, clock)
        _tick(r)
    assert game.paused, "the LLM coming back resumed a game the person had paused"
    assert len(game.posts()) == sent         # no resume, no speed put back
    for r in rs.values():
        r.close()


def test_1271_c_a_person_unpauses_and_no_offline_hold_keeps_the_game_paused_after(
        tmp_path, monkeypatch):
    game, rs, clock = _held_world(tmp_path, monkeypatch, tags=("GER", "SOV", "ENG"))
    _offline(rs["GER"])
    _offline(rs["SOV"])
    assert game.paused
    game.paused = False                      # the person unpauses
    _tick(rs["GER"])
    # GER is back and decides under a hold of its own; when it ends the game runs again
    _back(rs["GER"], clock)
    base = rs["GER"].urgent_hold
    assert base.begin("a decision") and game.paused
    base.end()
    assert not game.paused, "SOV's offline hold kept the game paused that the person runs"
    assert not list(Path(base.folder).glob("*-llm-offline.hold"))
    # SOV lets its hold go without a word to the game, and a country offline later in the same
    # outage does not pause it again
    sent = len(game.posts())
    rs["SOV"].quick_session.script = limited         # SOV's probe: still the limit
    _tick(rs["SOV"])
    if rs["SOV"]._llm_probe is not None:
        rs["SOV"]._llm_probe.join(5)
    assert rs["SOV"].llm_health.is_offline
    assert rs["SOV"]._llm_hold is None and len(game.posts()) == sent
    _offline(rs["ENG"])
    assert rs["ENG"].llm_health.is_offline and rs["ENG"]._llm_hold is None and not game.paused
    for r in rs.values():
        r.close()


def test_1271_c_the_game_running_for_another_countrys_orders_is_not_an_unpause(tmp_path, monkeypatch):
    import os

    game, rs, _clock = _held_world(tmp_path, monkeypatch, tags=("GER",))
    r = rs["GER"]
    _offline(r)
    assert game.paused
    folder = Path(r.urgent_hold.folder)
    for phase in ("apply", "peek"):
        (folder / "sov-plan.hold").write_text(json.dumps(
            {"pid": os.getpid(), "t": time.time(), "phase": phase, "name": "sov-plan"}),
            encoding="utf-8")
        game.paused = False                  # the orders run the game for a while
        _tick(r)
        assert r._llm_hold is not None and (folder / "ger-llm-offline.hold").is_file()
    (folder / "sov-plan.hold").unlink()
    _tick(r)                                 # nobody delivers now: that is a person
    assert r._llm_hold is None
    r.close()
