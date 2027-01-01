"""Regression tests for the 12-17 review of the baked responder and the overnight rig: each
test is titled by the finding it pins (live front polled on log lines, per-state ctl wakes,
one world tree per responder, one save read, delivery fallbacks logged, follow-ups exempt,
log changes dated by their line, the mailbox session lock)."""

from __future__ import annotations

import pathlib
import threading
from pathlib import Path
from types import SimpleNamespace

from hoi4_harness import alerts as alerts_mod
from hoi4_harness import baked, memchannel

# --- the save is read from disk once ------------------------------------------------------------


def _grid(tmp_path):
    from orders_helpers import load_layer, write_grid_game
    from test_world_file import full_save, log_lines, with_ledger

    root = tmp_path / "game"
    layer = load_layer(write_grid_game(root))
    saves = tmp_path / "save games"
    saves.mkdir()
    (saves / "autosave.hoi4").write_text(with_ledger(full_save()), encoding="utf-8")
    log = tmp_path / "game.log"
    log.write_text(log_lines(), encoding="utf-8")
    return root, layer, saves, log


def test_one_new_save_is_read_whole_from_disk_once_by_every_reader(tmp_path, monkeypatch):
    from hoi4_harness import fog, mapmodes
    from hoi4_harness import world as W
    from hoi4_harness import world_public as WP
    from hoi4_harness.types import GameState

    root, layer, saves, log = _grid(tmp_path)
    save = saves / "autosave.hoi4"
    reads: list[str] = []
    real_bytes, real_text = pathlib.Path.read_bytes, pathlib.Path.read_text

    def read_bytes(self):
        if self.name == save.name:
            reads.append("read_bytes")
        return real_bytes(self)

    def read_text(self, *a, **k):
        if self.name == save.name:
            reads.append("read_text")
        return real_text(self, *a, **k)

    monkeypatch.setattr(pathlib.Path, "read_bytes", read_bytes)
    monkeypatch.setattr(pathlib.Path, "read_text", read_text)
    # the whole-save read goes through a shared handle since #1467: counted as the one read
    from hoi4_harness.adapters import savegame as sg
    real_shared = sg.read_shared

    def read_shared(path, limit=None):
        if limit is None and pathlib.Path(path).name == save.name:
            reads.append("read_bytes")
        return real_shared(path, limit)

    monkeypatch.setattr(sg, "read_shared", read_shared)
    observer = W.WorldObserver("SWE", saves, layer=layer, others=("GER",))
    state = GameState(country="SWE", date="1936-03-05")
    watch = WP.WorldWatch(saves, root, "GER", me="SWE",
                          own=lambda path: (observer.refresh(state), "")[1],
                          observer=lambda: observer)
    sight = baked.GameSight(watch, own=SimpleNamespace(observer=observer))
    sight.wire_tree(tmp_path / "tree", game_dir=root, log_path=log, save_dir=saves, run_dir=tmp_path)
    assert watch.check(settle_seconds=0)
    # The readers the review found reading it again, each its own way.
    fog.ledger(save, "SWE")
    observer.intent_lines(state)
    observer.event_lines(state)
    try:
        mapmodes.read_save(save)
    except mapmodes.MapUnavailable:
        pass
    assert reads == ["read_bytes"], reads


def test_a_rewritten_save_is_read_again(tmp_path):
    from hoi4_harness.adapters import savegame as sg

    path = tmp_path / "autosave.hoi4"
    path.write_text("HOI4txt\ndate=\"1936.1.1.12\"\n" + "x" * 9000 + "\n", encoding="utf-8")
    first = sg.read_text(path)
    path.write_text("HOI4txt\ndate=\"1936.1.2.12\"\n" + "x" * 9000 + "\n", encoding="utf-8")
    assert sg.read_text(path) != first and "1936.1.2.12" in sg.read_text(path)


# --- one world tree per responder ---------------------------------------------------------------


def test_the_world_view_builds_no_second_tree_before_the_first_save(tmp_path, monkeypatch):
    from hoi4_harness import world_file_view as V

    monkeypatch.setattr(V, "_BUILDERS", {})
    saves = tmp_path / "save games"
    saves.mkdir()
    watch = SimpleNamespace(me="SOV", other="GER", listeners=[])
    sight = baked.GameSight(watch)
    sight.wire_tree(tmp_path / "tree", save_dir=saves)
    key = ("SOV", "GER", str(saves))
    assert key in V._BUILDERS
    held = V._BUILDERS[key]
    assert not held.ready
    # What world_line does on the first save: the slot is taken, nothing new is made or started.
    ctx = SimpleNamespace(save_path=saves / "autosave.hoi4", tag="SOV", player="GER",
                          index=SimpleNamespace(playset=object()), world=None, observer=None)
    found = V.builder(ctx)
    assert found is held and found._thread is None
    assert not any(t.name == "world-file" and t.is_alive() and getattr(t, "_target", None)
                   and getattr(t._target, "__self__", None) is held for t in threading.enumerate())


def test_a_builder_made_before_the_sight_is_stopped_when_replaced(tmp_path, monkeypatch):
    from hoi4_harness import world_file_view as V

    monkeypatch.setattr(V, "_BUILDERS", {})
    saves = tmp_path / "save games"
    saves.mkdir()
    early = V.Builder(SimpleNamespace(last=None), saves, None)
    V._BUILDERS[("SOV", "GER", str(saves))] = early
    sight = baked.GameSight(SimpleNamespace(me="SOV", other="GER", listeners=[]))
    sight.wire_tree(tmp_path / "tree", save_dir=saves)
    assert early._stop.is_set()
    assert V._BUILDERS[("SOV", "GER", str(saves))] is not early


# --- the live front is polled on log lines ------------------------------------------------------


def test_on_log_lines_polls_the_live_front_before_the_tree_pass(tmp_path):
    from hoi4_harness.live_front import LiveFrontReader

    log = tmp_path / "game.log"
    log.write_text("", encoding="utf-8")
    front = LiveFrontReader(log, "SOV")
    order: list[str] = []

    class Tree:
        maps = False
        alerts: list = []

        def on_log_lines(self, lines):
            snap = front.snapshot()
            order.append(snap.control.get(214).controller if snap and 214 in snap.control else None)
            return None

    watch = SimpleNamespace(save_key=("autosave", 1), save_stamp=lambda: "1941.5.1.1",
                            save_date=lambda: "1941.5.1.1",
                            controllers=lambda: {214: "SOV"}, owners=lambda: {214: "SOV"})
    sight = baked.GameSight(watch, front=front)
    sight.tree = Tree()
    line = "[10:00:00][1941.05.15.06]: LLMB|v5|ctl|state=214|to=GER|from=SOV|owner=SOV\n"
    with log.open("a", encoding="utf-8") as handle:
        handle.write(line)
    sight.on_log_lines([line.strip()])
    assert order == ["GER"]


# --- ctl wakes per state, and nothing debounced is lost ------------------------------------------


def _responder_for_lines(tag="SOV"):
    from hoi4_harness.responder import Responder

    r = Responder.__new__(Responder)
    r.tag, r.llm_tags, r.person = tag, ["GER"], None
    r.factions = SimpleNamespace(of=lambda tag: [], members=lambda c: [])
    r.news = None
    r.feed = SimpleNamespace(push=lambda *a, **k: None)
    r._log = lambda message: None
    return r


def test_two_states_lost_to_the_same_enemy_wake_twice():
    r = _responder_for_lines()
    a = r.line_alerts(["[x][1941.05.15.06]: LLMB|v5|ctl|state=572|to=GER|from=SOV|owner=SOV"])
    b = r.line_alerts(["[x][1941.05.15.07]: LLMB|v5|ctl|state=214|to=GER|from=SOV|owner=SOV"])
    debounce = alerts_mod.Debounce(600.0, clock=lambda: 0.0)
    assert debounce.wake(a) and debounce.wake(b)
    assert a[0].ident != b[0].ident


def test_debounced_alerts_reach_the_next_plan_job():
    r = _responder_for_lines()
    r.held_back = []
    seen = alerts_mod.Alert("control", alerts_mod.WAKE, "SOV", "state 214 went from SOV to GER",
                            "", "ctl|214|SOV|GER")
    r._hold_back([seen, seen])
    assert r.held_back == ["state 214 went from SOV to GER"]


# --- delivery fallbacks are logged; follow-ups are owed --------------------------------------------


def test_an_always_rule_that_falls_back_is_logged_in_deliver_jsonl(tmp_path):
    from hoi4_harness.responder import Responder

    r = Responder.__new__(Responder)
    r.tag, r.run_dir, r.mod_dir, r.live = "SOV", tmp_path, None, False
    r.delivery = baked.Delivery("SOV", None, enabled=True, run_dir=tmp_path)
    r.plan = {"rules": [], "says": []}
    r._plan_lock = threading.Lock()
    r.channel = None
    r.person = None
    r.policy = SimpleNamespace(record_act=lambda *a, **k: None)
    r.news = None
    r.feed = SimpleNamespace(push=lambda *a, **k: None)
    rule = {"id": "r1", "when": {"always": True},
            "do": [{"name": "set_ai_directive", "arguments": {"directive": "protect", "target": "FIN"}}]}
    host = SimpleNamespace(changes=lambda: {"rules": [rule], "drop": [], "say": []}, refused=[])
    import hoi4_harness.responder as R

    calls = {}
    real_compile, real_save = baked.compile_plan, baked.save
    try:
        baked.compile_plan = lambda plan, *a, **k: SimpleNamespace(refused=[])
        baked.save = lambda *a, **k: calls.setdefault("saved", True)
        report = R.Responder.apply(r, host, "test")
    finally:
        baked.compile_plan, baked.save = real_compile, real_save
    assert any("goes into the plan" in line and "not attached" in line for line in report), report
    logged = (tmp_path / baked.DELIVER_LOG).read_text(encoding="utf-8")
    assert '"channel": "plan"' in logged and "not attached" in logged


def test_a_plan_job_report_spends_no_line_allowance_and_sends_nothing(tmp_path):
    from hoi4_harness.chat import ChatChannel, ChatLog
    from hoi4_harness.chat_policy import Policy
    from hoi4_harness.responder import Job, Responder

    log = ChatLog(tmp_path / "chat.jsonl")
    policy = Policy(tmp_path / "run", log, daily_credits=2)
    r = Responder.__new__(Responder)
    r.tag, r.policy, r.news, r.feedback = "GER", policy, None, []
    logged: list[str] = []
    r._log = logged.append
    r.chat = ChatChannel(log, "GER")
    r.factions = SimpleNamespace(all=lambda: {})
    log.post("SOV", "GER", "Will you hold the line?")
    sent, refused = r._send([{"to": "SOV", "text": "Yes, we hold."},
                             {"to": "SOV", "text": "And we push north next week."}])
    assert len(sent) == 2 and not refused
    sent, refused = r._send([{"to": "PER", "text": "a third line today"}])
    assert not sent and "daily limit" in refused[0].reason
    # The plan job's report (#338) goes to the log, never to the chat (it was "Update on my
    # orders: ..." to whoever asked).
    r._report(Job(reasons=["asked"], reply_to=["SOV"]), ["rule r1: delivered live"])
    texts = [m.text for m in log.messages() if m.frm == "GER"]
    assert texts == ["Yes, we hold.", "And we push north next week."]
    assert any("rule r1: delivered live" in line for line in logged)
    assert policy.day_count("GER", None) == 2


# --- log changes dated by their own line ------------------------------------------------------------


def test_an_event_line_is_dated_by_its_own_day(tmp_path):
    from hoi4_harness.adapters.logtail import LogTailAdapter

    log = tmp_path / "game.log"
    log.write_text(
        "[10:00:00][1941.05.02.12]: LLMB|v5|state|date=x|tag=SOV|pp=42|stab=63|ws=18|civ=12|mil=5"
        "|doc=2|mp=50000|ai=1|techs=10|rslots=2|surr=0\n"
        "[10:00:00][1941.05.15.06]: LLMB|v5|evt|tag=GER|other=SOV|kind=1|detail=x\n",
        encoding="utf-8")
    state = LogTailAdapter(log, country="SOV").read_state()
    days = {e.date for e in state.events if e.kind == "war_declared"}
    assert days == {"1941-05-15"}, [(e.kind, e.date) for e in state.events]


# --- the mailbox session takes one caller at a time ----------------------------------------------


def test_the_session_serialises_poll_and_post():
    session = memchannel.Session.__new__(memchannel.Session)
    session.lock = threading.RLock()
    inside: list[str] = []
    busy = threading.Event()

    class Channel:
        def poll(self):
            inside.append("poll")
            return "ready"

        def post(self, op, numbers, timeout_s=30.0):
            busy.set()
            inside.append("post-start")
            threading.Event().wait(0.2)
            inside.append("post-end")
            return memchannel.NotReady("x")

    session.channels = {"SOV": Channel()}
    session.tables = {}
    session.op_table = {}
    import hoi4_harness.mb_ops as mb

    real = mb.encode_installed
    mb.encode_installed = lambda *a, **k: (1, [0] * 8)
    try:
        t = threading.Thread(target=lambda: session.post("SOV", "x", {}))
        t.start()
        busy.wait(2)
        session.poll()
        t.join()
    finally:
        mb.encode_installed = real
    assert inside == ["post-start", "post-end", "poll"]


# --- the mod --------------------------------------------------------------------------------------

MOD = Path(__file__).resolve().parents[1] / "mod" / "llm_bridge"


def test_the_daily_watchdog_reads_the_mailbox_switch_every_day():
    from hoi4_harness import modgen

    for text in (modgen._hourly_effects(modgen.HOURLY_HOOKS),
                 (MOD / modgen.HOURLY_PATH).read_text(encoding="utf-8")):
        body = text.split("llm_bridge_hour_watchdog = {", 1)[1].split("\n}", 1)[0]
        assert "llm_bridge_mb_config = yes" in body


def test_a_plan_marks_its_country_daily_as_well_as_on_startup():
    from test_baked_plan import FakeChannel

    compiled = baked.compile_plan({"rules": []}, "SOV", FakeChannel(), ("GER",))
    text = compiled.files[baked.on_actions_file("SOV")]
    daily = text.split("on_daily = {", 1)[1].split("on_weekly", 1)[0]
    assert "tag = SOV NOT = { has_country_flag = llmb_harness }" in daily
    assert "llm_bridge_mark_harness = yes" in daily


def test_invasion_and_paradrop_lines_use_the_state_owner_promotion():
    text = (MOD / "common" / "on_actions" / "llm_bridge_on_actions.txt").read_text(encoding="utf-8")
    assert "[OWNER.GetTag]" not in text
    assert text.count("other=[THIS.Owner.GetTag]") == 4


def test_the_bridge_decisions_are_hidden_from_the_person():
    text = (MOD / "common" / "decisions" / "categories" / "llm_bridge_categories.txt").read_text(
        encoding="utf-8")
    assert "always = yes" not in text
    assert text.count("has_global_flag = llmb_decisions_ui") == 2
