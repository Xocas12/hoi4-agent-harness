"""#482: rehearsal 8 (8b, GER vs HAI, 12-25): a short quiet that did nothing, honest lines
marked as replies to the wrong question, slow turns answered with "not sure", world-tree pages
served stale with nothing to say so, and a locate GIL-starved inside the responder.
Evidence: C:/dev/hoi4-rehearse/rehearsal8-copy/8b."""

from __future__ import annotations

import inspect
import io
import json
import time
from contextlib import redirect_stdout
from pathlib import Path
from types import SimpleNamespace

from hoi4_harness import initiative as ini
from hoi4_harness import memchannel, memlocate, tools
from hoi4_harness import responder as R
from hoi4_harness import world_file as WF
from hoi4_harness.agent.llm.claude_session import Reply
from hoi4_harness.fakememgame import FakeGame
from hoi4_harness.types import CampaignStats, War
from test_380_speak_at_key_moments import _ger

#: Chat ids 21 and 22 of the rehearsal: the ask, and the model's yes with quiet_days 0.
HOLD_OFF = "can you hold off messaging me for 5 minutes? busy with my own stuff"
SURE = "sure, all yours. i'll stay quiet till you come back"
#: Chat ids 5 and 6: two questions answered honestly, both marked reply_to 6.
SOVIETS_Q = "did the soviets go into poland too?"
ITALY_Q = "and is italy in the war with you yet?"


def _answers(text_for_person, quiet_days=None):
    def chat(prompt, session, **_):
        if session.role in ("chat", "quick") and "wrote to you" in prompt:
            out = {"messages": [{"to": "person", "text": text_for_person}], "wants_plan_change": False}
            if quiet_days is not None:
                out["quiet_days"] = quiet_days
            return out
        return {"messages": [], "wants_plan_change": False}
    return chat


def _timeouts(text, session, **_):
    if session.role in ("chat", "quick"):
        return Reply(timed_out=True, elapsed_s=20.0)
    return {"messages": [], "wants_plan_change": False}


def _real_time(monkeypatch, clock):
    """The responder's wall clock (``_waited``) on the test's clock."""
    monkeypatch.setattr(R.time, "time", lambda: clock.t)


# --- 1: a quiet asked for in real minutes ------------------------------------------------------------


def test_482_real_minutes_are_read_from_the_persons_words():
    assert ini.asked_wall_s(HOLD_OFF) == 300.0
    assert ini.asked_wall_s("don't message me for the next 15 minutes please") == 900.0
    assert ini.asked_wall_s("quiet for a couple of hours") == 7200.0
    assert ini.asked_wall_s("half an hour pls") == 1800.0
    assert ini.asked_wall_s("i am busy") is None                # "am" is not "a m(inute)"
    assert ini.asked_wall_s("what's the plan?") is None
    assert ini.asked_quiet(HOLD_OFF)                            # "hold off messaging" asks


def test_482_a_quiet_in_real_minutes_holds_although_the_model_said_0_days(tmp_path, monkeypatch):
    w, clock, news, ger = _ger(tmp_path, monkeypatch, _answers(SURE, quiet_days=0),
                               start=1_798_167_564.0)
    news.set("1941-04-18")
    ger.tick()
    w.log.post("person", "GER", HOLD_OFF, "1941-04-18")
    ger.chat_turn()
    assert ger.initiative.quiet_until is None                   # no game days: real minutes only
    assert 290 <= ger.initiative.quiet_wall_left() <= 300
    assert ger.initiative.hushed("1941-05-01")
    clock.t += 301
    assert not ger.initiative.hushed("1941-05-01")              # over after the 5 minutes


def test_482_a_0_to_a_line_that_asks_for_quiet_never_lifts_it(tmp_path, monkeypatch):
    w, clock, news, ger = _ger(tmp_path, monkeypatch, _answers("ok, going quiet", quiet_days=0),
                               start=1_798_167_564.0)
    news.set("1941-04-18")
    ger.tick()
    w.log.post("person", "GER", "keep it quiet for a bit, dont ping me", "1941-04-18")
    ger.chat_turn()
    assert ger.initiative.quiet_left("1941-04-18") == ini.QUIET_DEFAULT_DAYS


# --- 2: each honest line answers its own question ---------------------------------------------------


def test_482_each_honest_line_is_the_reply_to_its_own_question(tmp_path, monkeypatch):
    w, clock, news, ger = _ger(tmp_path, monkeypatch, _timeouts, start=1_798_166_482.0)
    _real_time(monkeypatch, clock)
    news.set("1939-10-17")
    ger.tick()
    a = w.log.post("person", "GER", SOVIETS_Q, "1939-10-17")
    b = w.log.post("person", "GER", ITALY_Q, "1939-10-19")
    for _ in range(R.REPLY_TRIES):
        ger.chat_turn()
        clock.t += R.RETRY_S + 1
    honest = [m for m in w.log.messages() if m.frm == "GER" and m.reply_to is not None]
    assert [m.reply_to for m in honest] == [a.id, b.id], [(m.text, m.reply_to) for m in honest]


# --- 3: a slow turn is waited for, and the sessions stay warm ---------------------------------------


def test_482_no_honest_line_before_the_patience_cap_and_one_thinking_notice(tmp_path, monkeypatch):
    w, clock, news, ger = _ger(tmp_path, monkeypatch, _timeouts, start=1_798_167_000.0)
    _real_time(monkeypatch, clock)
    news.set("1940-08-04")
    ger.tick()
    q = w.log.post("person", "GER", "what is your plan for barbarossa?", "1940-08-04")
    ger.chat_turn()                                          # waited ~0 s: no answer, no notice
    assert [m.text for m in w.log.messages() if m.frm == "GER"] == []
    clock.t += R.REPLY_BOUND_S + 1
    ger.chat_turn()                                          # 61 s: second try, under the cap
    said = [m for m in w.log.messages() if m.frm == "GER"]
    assert [m.text for m in said] == [R.THINKING_LINE]       # told once, not answered "not sure"
    assert said[0].reply_to is None                          # the notice is not the answer
    assert q.id in [m.id for m in ger.chat.wakes(policy=ger.policy)]    # still owed
    clock.t += R.RETRY_S + 1
    ger.chat_turn()                                          # last try: the honest line now
    said = [m.text for m in w.log.messages() if m.frm == "GER"]
    assert said.count(R.THINKING_LINE) == 1 and len(said) == 2


def test_482_a_late_quick_turn_gets_its_whole_deadline_under_the_cap(tmp_path, monkeypatch):
    deadlines = []

    def script(text, session, **kw):
        if session.role in ("chat", "quick"):
            return Reply(timed_out=True, elapsed_s=1.0)
        return {"messages": [], "wants_plan_change": False}

    w, clock, news, ger = _ger(tmp_path, monkeypatch, script, start=1_798_167_000.0)
    _real_time(monkeypatch, clock)
    real_quick = ger._quick_turn
    ger._quick_turn = lambda head, owed, deadline_s, **kw: (deadlines.append(deadline_s)
                                                            or real_quick(head, owed, deadline_s, **kw))
    news.set("1940-08-04")
    ger.tick()
    w.log.post("person", "GER", "what is your plan for barbarossa?", "1940-08-04")
    clock.t += 62                                            # past the bound, under the cap
    ger.chat_turn()
    assert deadlines and deadlines[0] == ger.quick_deadline_s   # not QUICK_MIN_S (10 s)


def test_482_no_session_is_rebuilt_every_game_month(tmp_path, monkeypatch):
    from test_1218_chat_quality import Months

    w, clock, news, ger = _ger(tmp_path, monkeypatch, _answers("ok"), start=1_798_167_000.0)
    months = Months()
    ger.news = months
    for _ in range(12):                                      # a game year in 12 real minutes
        months.next()
        clock.t += 60
        ger.tick()
    for role in ("chat", "quick", "speak", "plan"):
        assert getattr(ger, f"{role}_session").months == [], role
    clock.t += R.REBUILD_MIN_S
    months.next()
    ger.tick()
    assert len(ger.plan_session.months) == 1                 # by real time, once


def test_482_chat_sessions_survive_a_slow_interrupt():
    made = R.default_session_factory("haiku", "sonnet", tag="GER")
    quick = made("quick", Path("s.md"), Path("."), {}, None)
    plan = made("plan", Path("s.md"), Path("."), {}, None)
    assert quick.interrupt_grace_s == R.CHAT_INTERRUPT_GRACE_S >= 10.0
    assert plan.interrupt_grace_s == 3.0


def test_482_chat_sessions_are_warmed_from_the_chat_thread_text_guard():
    assert "self.warm()" in inspect.getsource(R.Responder._chat_loop)


# --- 3d: an honest line about our own war gives the game's facts -------------------------------------


def _with_war(ger):
    state = SimpleNamespace(
        wars=[War("SOV", since="1941-05-26", enemy_divisions=335, borders=True, surrender_progress=0.16),
              War("ENG", since="1939-08-29")],
        campaign=CampaignStats(controlled_states=71, divisions=212), manpower=1_091_599)
    ger.sight = SimpleNamespace(live=SimpleNamespace(adapter=SimpleNamespace(_state=state)), tree=None)
    return state


def test_482_an_honest_line_about_our_war_gives_the_facts(tmp_path, monkeypatch):
    w, clock, news, ger = _ger(tmp_path, monkeypatch, _timeouts, start=1_798_169_414.0)
    _with_war(ger)
    line = SimpleNamespace(text="how's russia going?", id=1)
    text = ger._honest(line)
    assert text.startswith(R.HARNESS_MARK)                       # the harness, not the country
    assert "russia" in text and "since 1941-05" in text and "surrender progress 16%" in text
    assert "335" in text and "71 states" in text and "1,091,599" in text
    assert "not sure" not in text and " my " not in text and "i've" not in text
    war = ger._honest(SimpleNamespace(text="how's the war going?", id=2))
    assert "at war with" in war and "16%" in war                 # no country named: the big front
    other = ger._honest(SimpleNamespace(text="what's italy doing?", id=3))
    # #488: plain, marked, the harness's own figures; no casual player's "not sure"
    assert other.startswith(R.HARNESS_MARK) and "italy" in other and "not sure" not in other
    assert "212 divisions" in other and "SOV" in other


# --- 4: stale world-tree pages ------------------------------------------------------------------------


def test_482_a_stale_page_says_so_and_a_fresh_one_does_not():
    page = "# Espionage and intelligence: GER\nsource: page | as of 1942-02-25 | file: espionage.md\n"
    assert WF.page_asof(page) == "1942-02-25"
    assert "STALE PAGE" in WF.stale_note(page, "1942-09-20")
    assert WF.stale_note(page, "1942-03-20") == ""
    both = "# Tension\nsource: log | as of log 1942-02-25 / save 1942-02-01 | file: world/tension.md\n"
    assert WF.page_asof(both) == "1942-02-25"


def _tree(tmp_path) -> WF.WorldFile:
    w = WF.WorldFile(tmp_path / "tree", "GER", "HAI")
    return w


def test_482_left_over_parts_go_and_look_marks_a_stale_page(tmp_path):
    w = _tree(tmp_path)
    w.refresh()
    out = tmp_path / "tree"
    old = out / "dlc" / "mio-2.md"
    old.parent.mkdir(parents=True, exist_ok=True)
    (out / "dlc" / "mio.md").write_text("x", encoding="utf-8")
    old.write_text("# MIO (part 2)\nsource: page | as of 1941-09-06 | file: dlc/mio-2.md\n", encoding="utf-8")
    texts = {"dlc/mio.md": "x", "you/now.md": "y"}
    assert WF._orphan_parts(out, texts) == ["dlc/mio-2.md"]
    assert WF._orphan_parts(out, {**texts, "dlc/mio-2.md": "z"}) == []
    assert WF._orphan_parts(out, {"you/now.md": "y"}) == []         # not a part of this build's page
    w._texts["espionage.md"] = ("# Espionage\nsource: page | as of 1942-02-25 | file: espionage.md\n\n"
                                "Save date 1942.3.1.\n")
    w.today = "1942-09-20"
    got = w.file("espionage.md")
    assert got["text"].startswith("STALE PAGE: as of 1942-02-25, 207 game days")
    w.today = "1942-03-01"
    w.log_date_any = ""
    assert "stale" not in w.file("espionage.md")


def test_482_the_build_removes_a_left_over_part(tmp_path):
    w = _tree(tmp_path)
    w.refresh()
    out = tmp_path / "tree"
    name = next(p for p in w._texts if p.endswith(".md") and "/" in p and p != WF.INDEX)
    stem = name[:-3]
    (out / f"{stem}-2.md").write_text("old part", encoding="utf-8")
    w.today = "1942-09-01"
    w._state["hashes"] = {}                                   # the next build writes every file
    w.refresh()
    assert not (out / f"{stem}-2.md").exists()


def test_482_views_carry_an_as_of_line(tmp_path):
    tools.write_views(tmp_path, lambda view, ident: {"ok": True}, [("focus", None)], asof="1942-09-01")
    head = (tmp_path / "views" / "focus.md").read_text(encoding="utf-8").splitlines()[:2]
    assert head == ["# focus", "source: save | as of 1942-09-01 | file: views/focus.md"]


def test_482_a_tree_built_long_ago_is_called_stale_in_the_prompt(tmp_path, monkeypatch):
    w, clock, news, ger = _ger(tmp_path, monkeypatch, _answers("ok"), start=1_798_168_900.0)
    news.set("1942-09-06")
    ger.tick()

    class Tree:
        def read_point(self):
            return {"date": "1942-03-25"}

    note = ger._tree_lag(Tree())
    assert "1942-03-25" in note and "stale" in note
    assert ger._tree_lag(SimpleNamespace(read_point=lambda: {"date": "1942-08-20"})) == ""


def test_482_a_tree_build_error_is_logged_once(tmp_path, monkeypatch):
    logged = []
    w, clock, news, ger = _ger(tmp_path, monkeypatch, _answers("ok"), start=1_798_168_900.0)
    ger._log = logged.append
    ger.sight = SimpleNamespace(tree_error="PermissionError: [WinError 5] espionage.md", tree=None)
    ger._tree_health()
    ger._tree_health()
    assert [m for m in logged if "world tree:" in m] == [
        "responder GER: world tree: PermissionError: [WinError 5] espionage.md"]


# --- 5: the locate in a process of its own -------------------------------------------------------------


def test_482_the_child_locate_finds_every_beacon_and_fills_the_cache(tmp_path):
    game = FakeGame(("SOV", "GER"), seed=7, rate=2.0)
    game.advance(3)
    out = io.StringIO()
    with redirect_stdout(out):
        code = memlocate.main(["--pid", str(game.mem.pid), "--cache-dir", str(tmp_path)],
                              opener=lambda pid: game.mem)
    answer = json.loads(out.getvalue().strip().splitlines()[-1])
    assert code == 0 and answer["ran"] is True and answer["error"] is None
    cache = memchannel.CellCache(tmp_path, game.mem.pid, game.mem.create_time).load()
    assert set(answer["found"]) == set(cache) and len(cache) == 2
    for tag in ("SOV", "GER"):
        slot = memchannel.modgen.mb_slot(tag)
        assert cache[slot].addrs == game.cells(tag)


def test_482_an_isolated_locator_takes_the_childs_result(tmp_path, monkeypatch):
    game = FakeGame(("SOV", "GER"), seed=7, rate=2.0)
    game.advance(3)
    loc = memchannel.Locator(game.mem, cache_dir=tmp_path, threaded=False, isolated=True)
    ran = []

    def fake_run(cmd, **kw):
        assert cmd[1:3] == ["-m", "hoi4_harness.memlocate"]
        ran.append(cmd)
        out = io.StringIO()
        with redirect_stdout(out):
            memlocate.main(cmd[3:], opener=lambda pid: game.mem)
        return SimpleNamespace(stdout=out.getvalue(), returncode=0)

    import subprocess
    monkeypatch.setattr(subprocess, "run", fake_run)
    slot = memchannel.modgen.mb_slot("GER")
    status, cells = loc.want(slot)
    assert ran and status == "ok" and cells.addrs == game.cells("GER")
    assert loc.locates == 1 and loc.reports


def test_482_an_isolated_locator_falls_back_to_its_thread_when_no_child_answers(tmp_path, monkeypatch):
    game = FakeGame(("SOV",), seed=11, rate=2.0)
    game.advance(2)
    loc = memchannel.Locator(game.mem, cache_dir=tmp_path, threaded=False, isolated=True)
    import subprocess
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: (_ for _ in ()).throw(OSError("no python")))
    status, cells = loc.want(memchannel.modgen.mb_slot("SOV"))
    assert status == "ok" and cells.addrs == game.cells("SOV")


def test_482_a_real_threaded_locator_is_isolated_by_default():
    fake = memchannel.WinProcess.__new__(memchannel.WinProcess)
    assert memchannel.Locator(fake, threaded=True).isolated is True
    assert memchannel.Locator(fake, threaded=False).isolated is False
    assert memchannel.Locator(object(), threaded=True).isolated is False


def test_482_a_child_that_cannot_open_the_game_hands_the_locate_back(tmp_path, monkeypatch):
    game = FakeGame(("SOV",), seed=13, rate=2.0)
    game.advance(2)
    loc = memchannel.Locator(game.mem, cache_dir=tmp_path, threaded=False, isolated=True)
    import subprocess
    answer = {"opened": False, "ran": False, "found": [], "rejected": {}, "error": "no access",
              "reports": []}
    monkeypatch.setattr(subprocess, "run",
                        lambda *a, **k: SimpleNamespace(stdout=json.dumps(answer), returncode=2))
    status, cells = loc.want(memchannel.modgen.mb_slot("SOV"))
    assert status == "ok" and cells.addrs == game.cells("SOV")


def test_482_the_childs_cells_count_even_when_it_could_not_write_the_cache(tmp_path, monkeypatch):
    game = FakeGame(("SOV", "GER"), seed=7, rate=2.0)
    game.advance(3)
    loc = memchannel.Locator(game.mem, cache_dir=tmp_path, threaded=False, isolated=True)

    def fake_run(cmd, **kw):
        out = io.StringIO()
        with redirect_stdout(out):
            memlocate.main(cmd[3:], opener=lambda pid: game.mem)
        return SimpleNamespace(stdout=out.getvalue(), returncode=0)

    def no_save(self, *a, **k):
        raise PermissionError("[WinError 5] the cache is open elsewhere")

    import subprocess
    monkeypatch.setattr(subprocess, "run", fake_run)
    monkeypatch.setattr(memchannel.CellCache, "save", no_save)
    status, cells = loc.want(memchannel.modgen.mb_slot("GER"))
    assert status == "ok" and cells.addrs == game.cells("GER") and cells.source == "scan"


def test_482_quiet_days_and_real_minutes_together_hold_whichever_ends_later(tmp_path, monkeypatch):
    w, clock, news, ger = _ger(tmp_path, monkeypatch, _answers("ok, later", quiet_days=3),
                               start=1_798_167_564.0)
    news.set("1941-04-18")
    ger.tick()
    w.log.post("person", "GER", "leave me alone for 3 days, back in 10 minutes", "1941-04-18")
    ger.chat_turn()
    assert ger.initiative.quiet_left("1941-04-18") == 3
    assert 590 <= ger.initiative.quiet_wall_left() <= 600


def test_482_an_owed_line_is_answered_on_the_last_try_whoever_failed_before(tmp_path, monkeypatch):
    w, clock, news, ger = _ger(tmp_path, monkeypatch, _timeouts, start=1_798_166_482.0)
    _real_time(monkeypatch, clock)
    news.set("1939-10-17")
    ger.tick()
    ger._chat_fails = 1                                        # another sender's turn failed first
    q = w.log.post("person", "GER", SOVIETS_Q, "1939-10-17")
    for _ in range(R.REPLY_TRIES):
        ger.chat_turn()
        clock.t += 5                                           # fast failures: patience left
        ger._chat_retry_at = float("-inf")
    answered = [m for m in w.log.messages() if m.frm == "GER" and m.reply_to == q.id]
    assert len(answered) == 1


def test_482_a_war_facts_line_asked_twice_still_goes_out(tmp_path, monkeypatch):
    w, clock, news, ger = _ger(tmp_path, monkeypatch, _timeouts, start=1_798_169_414.0)
    _with_war(ger)
    a = w.log.post("person", "GER", "how's russia going?", "1943-01-06")
    b = w.log.post("person", "GER", "and russia now?", "1943-01-07")
    sent = ger._send_honest([a, b])
    assert [s.message.reply_to for s in sent] == [a.id, b.id]


# --- the fact-check (factcheck/, 12-25): the tree stopped at 1942-12-11 for seven game months ----------


def test_482_a_slow_save_read_does_not_hold_the_build(tmp_path, monkeypatch):
    import threading as th
    monkeypatch.setattr(WF, "SAVE_READ_TIMEOUT_S", 0.05)
    w = _tree(tmp_path)
    save = tmp_path / "autosave.hoi4"
    save.write_text("x", encoding="utf-8")
    release = th.Event()
    reads = []

    def slow(path):                                          # rehearsal 8: 72 s on 86 MB
        reads.append(path)
        release.wait(5)
        return "the 1943 world"

    t0 = time.monotonic()
    assert w._read_public(save, slow) is WF.STILL_READING
    assert w._read_public(save, slow) is WF.STILL_READING   # no second parse of the same save
    assert time.monotonic() - t0 < 1.0 and len(reads) == 1
    release.set()
    w._pending_public["thread"].join(2)
    assert w._read_public(save, slow) == "the 1943 world"


def test_482_the_live_state_replaces_a_stale_index_now(tmp_path, monkeypatch):
    w, clock, news, ger = _ger(tmp_path, monkeypatch, _answers("ok"), start=1_798_169_414.0)
    state = _with_war(ger)
    state.date = "1943-07-01"
    index = ("# World file\nbuild 26 | game date 1942-12-11\n\n## Now (log 1942-12-11)\nPP 6 | fuel <25%\n\n"
             "## Alerts\n- out of supply in Kaluga\n- rifles 0\n\n## Files\nyou/now.md | ...\n")
    monkeypatch.setattr("hoi4_harness.observation.render.render_full",
                        lambda st, max_events=0: "## GER -- 1943-07-01\nPP 180 | fuel 61%\nFactories: 200")
    got = ger._live_now(index)
    assert "PP 6" not in got and "Kaluga" not in got and "PP 180 | fuel 61%" in got
    assert "## Now (live, log 1943-07-01" in got and "## Files" in got
    state.date = "1942-12-11"
    assert ger._live_now(index) == index                     # not newer: the tree's stays


def test_482_the_stale_tree_banner_opens_the_tree_text_past_30_days(tmp_path, monkeypatch):
    w, clock, news, ger = _ger(tmp_path, monkeypatch, _answers("ok"), start=1_798_169_414.0)
    news.set("1943-01-20")
    ger.tick()
    tree = SimpleNamespace(read_point=lambda: {"date": "1942-12-11"})
    assert ger._tree_lag(tree).startswith("STALE WORLD TREE: its files were last built for 1942-12-11, 40")
    news.set("1943-01-05")
    ger.tick()
    assert ger._tree_lag(tree) == ""


def test_482_the_stale_tree_banner_is_the_first_thing_in_the_tree_text(tmp_path, monkeypatch):
    # #688: was a substring of _tree_text's source; now the text _tree_text builds
    w, clock, news, ger = _ger(tmp_path, monkeypatch, _answers("ok"), start=1_798_169_414.0)
    news.set("1943-01-20")
    ger.tick()
    tree = SimpleNamespace(read_point=lambda: {"date": "1942-12-11"},
                           index_text=lambda role: "# INDEX\nthe pages", changes_since=lambda role: "")
    ger.sight = SimpleNamespace(tree=tree, tree_error=None)
    # a situation block comes before the tree's: the banner still opens the text
    ger.perception = SimpleNamespace(situation_text=lambda role: "SITUATION", war_text=lambda: "",
                                     tier=SimpleNamespace(push=lambda role, text, sid: text))
    text = ger._tree_text("chat")
    assert text.startswith("STALE WORLD TREE: its files were last built for 1942-12-11, 40"), text[:200]
    assert "SITUATION" in text and "the pages" in text
    news.set("1943-01-05")
    ger.sight = ger.perception = None
    ger.tick()
    ger.sight = SimpleNamespace(tree=tree, tree_error=None)
    assert "STALE WORLD TREE" not in ger._tree_text("chat")


def test_482_each_build_is_logged_with_its_time(tmp_path, monkeypatch):
    logged = []
    w, clock, news, ger = _ger(tmp_path, monkeypatch, _answers("ok"), start=1_798_168_900.0)
    ger._log = logged.append
    last = WF.Report(26, "1942-12-11", 150, 140, 0, 0, 0, {"log": 0.5, "render": 2.0, "write": 23.0})
    ger.sight = SimpleNamespace(tree=SimpleNamespace(last=last, error=None), tree_error=None)
    ger._tree_health()
    ger._tree_health()
    assert [m for m in logged if "build 26" in m] == [
        "responder GER: world tree: build 26 for 1942-12-11 in 25.5 s (140 files written)"
        ": log 0.5 s, render 2.0 s, write 23.0 s"]         # its parts, since #1173
