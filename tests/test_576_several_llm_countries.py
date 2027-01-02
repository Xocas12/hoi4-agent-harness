"""#576: several LLM countries in one single-player game, with the person playing alongside."""

from __future__ import annotations

import os
import struct
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from hoi4_harness import baked, cmdchannel, multi_llm, play_session
from hoi4_harness.chat import ChatLog

INSTALL = Path("C:/Program Files (x86)/Steam/steamapps/common/Hearts of Iron IV")


# --- the countries ----------------------------------------------------------------------------------

def test_576_play_ai_refuses_a_bad_country_list_and_says_why():
    assert multi_llm.check_countries("HAI", ["GER", "SOV", "ENG"]) == []
    assert any("named twice: GER" in p for p in multi_llm.check_countries(None, ["GER", "SOV", "GER"]))
    assert any("your country" in p for p in multi_llm.check_countries("SOV", ["GER", "SOV"]))
    assert any("not a country tag" in p for p in multi_llm.check_countries(None, ["GERMANY"]))
    many = ["GER", "SOV", "ENG", "FRA", "ITA", "JAP", "USA"]
    assert any("at most" in p for p in multi_llm.check_countries(None, many))
    assert multi_llm.check_countries(None, [])


def test_576_session_check_carries_the_country_problems(tmp_path):
    s = play_session.Session("SOV", ["GER", "SOV"], game_dir=tmp_path, user_dir=tmp_path,
                             run_root=tmp_path / "runs", running=lambda: False,
                             free_bytes=lambda p: 10**12)
    assert any("your country" in p for p in s.check())


# --- model slots -------------------------------------------------------------------------------------

def test_576_default_slots_grow_with_countries_and_stay_under_the_cpus():
    assert multi_llm.default_slots(1, cpus=16) == 2
    assert multi_llm.default_slots(3, cpus=16) == 3
    assert multi_llm.default_slots(6, cpus=16) == 4
    assert multi_llm.default_slots(6, cpus=4) == 2
    assert multi_llm.slots_from_env(3, {multi_llm.SLOTS_ENV: "5"}) == 5


def test_576_background_turns_share_the_slots_and_chat_never_waits(tmp_path):
    slots = multi_llm.ModelSlots(tmp_path / "slots", 1, wait_s=5.0)
    order, gate = [], threading.Event()

    def plan():
        with slots.hold("plan"):
            order.append("plan in")
            gate.wait(2.0)
            order.append("plan out")

    t = threading.Thread(target=plan)
    t.start()
    while "plan in" not in order:
        time.sleep(0.01)
    with slots.hold("chat"):                      # a reply to the person: no slot taken
        order.append("chat")
    assert slots.busy() == 1

    def speak():
        with slots.hold("speak"):
            order.append("speak")

    s = threading.Thread(target=speak)
    s.start()
    time.sleep(0.3)
    assert "speak" not in order                   # the one slot is the plan job's
    gate.set()
    t.join(3)
    s.join(3)
    assert order == ["plan in", "chat", "plan out", "speak"]
    assert slots.busy() == 0


def test_576_a_slot_left_by_a_dead_process_is_taken_over(tmp_path):
    folder = tmp_path / "slots"
    folder.mkdir()
    (folder / "slot-0.lock").write_text("999999 deadbeef")
    old = time.time() - 60
    os.utime(folder / "slot-0.lock", (old, old))
    slots = multi_llm.ModelSlots(folder, 1, wait_s=0.5, alive=lambda pid: False)
    with slots.hold("plan") as path:
        assert path is not None and path.read_text().split()[0] == str(os.getpid())


def test_576_a_slot_still_being_written_is_not_taken_over(tmp_path):
    folder = tmp_path / "slots"
    folder.mkdir()
    (folder / "slot-0.lock").write_text("")       # another process between open and write
    slots = multi_llm.ModelSlots(folder, 1, wait_s=0.3, alive=lambda pid: False)
    with slots.hold("plan") as path:
        assert path is None                       # it waited and ran without a slot
    assert (folder / "slot-0.lock").read_text() == ""


def test_576_a_turn_does_not_release_a_slot_taken_over_from_it(tmp_path):
    folder = tmp_path / "slots"
    slots = multi_llm.ModelSlots(folder, 1, wait_s=0.3)
    with slots.hold("plan") as path:
        path.unlink()                              # judged stale and taken by another turn
        path.write_text("4242 another")
    assert path.read_text() == "4242 another"


def test_576_a_plan_job_takes_its_slot_before_it_holds_the_clock(tmp_path, monkeypatch):
    from hoi4_harness import responder as R

    seen = []

    class Slots:
        def hold(self, role):
            import contextlib

            @contextlib.contextmanager
            def held():
                seen.append(f"slot {role}")
                yield None
                seen.append("slot out")
            return held()

    hold = SimpleNamespace(mark_fn=None, begin=lambda why: seen.append("clock held"),
                           end=lambda: seen.append("clock free"))
    r = R.Responder.__new__(R.Responder)
    r.slots, r.clock_hold, r.mark = Slots(), hold, lambda *a, **k: None
    monkeypatch.setattr(R.Responder, "_plan_job", lambda self, job: seen.append("turn"))
    r.plan_job(SimpleNamespace(reasons=["why"]))
    assert seen == ["slot plan", "clock held", "turn", "clock free", "slot out"]


def test_576_one_llm_country_has_no_slots_and_no_rate_gate(tmp_path, monkeypatch):
    from hoi4_harness import cli

    args = SimpleNamespace()
    assert cli._session_slots(args, tmp_path / "ger", [], "GER", print) is None
    assert args._slots is None
    assert cli._session_slots(args, tmp_path / "ger", ["SOV"], "GER", print) is not None
    dll = tmp_path / "cmd.dll"
    dll.write_bytes(b"x")
    made = []
    monkeypatch.setattr(cmdchannel, "Link", lambda *a, gate=None, **k: made.append(gate) or object())
    for tags in ("", "GER,SOV"):
        a = SimpleNamespace(command_dll=str(dll), pid_files=[str(tmp_path / "pids.json")], tag="GER",
                            llm_tags=tags, live_save=None)
        cli._command_link(a, tmp_path, None, print)
    assert made[0] is None and isinstance(made[1], multi_llm.CommandGate)


def test_1521_rate_files_that_cannot_be_read_or_written_hold_no_post_back(tmp_path):
    (tmp_path / "cmd-rate-SOV-1-aaaaaa.bin").write_bytes(b"")
    (tmp_path / "cmd-rate-ENG-2-bbbbbb.bin").mkdir()
    gate = multi_llm.CommandGate(tmp_path, "GER", wait_s=0.0)
    gate.take("CStartConstructionCommand")
    (tmp_path / "a file").write_text("")
    multi_llm.CommandGate(tmp_path / "a file", "GER", wait_s=0.0).take("no folder for its file")


def test_576_slots_are_the_play_ai_sessions_or_the_responders_own(tmp_path):
    session = tmp_path / "play-hai"
    (session / "ger").mkdir(parents=True)
    (session / "session.json").write_text("{}")
    assert multi_llm.session_slots(session / "ger", 2).folder == (session / multi_llm.SLOT_FOLDER).resolve()
    alone = tmp_path / "runs" / "baked-ger"
    alone.mkdir(parents=True)
    assert multi_llm.session_slots(alone, 2).folder == (alone / multi_llm.SLOT_FOLDER).resolve()


def test_576_the_responder_takes_a_slot_for_plan_jobs_not_for_chat(tmp_path, monkeypatch):
    from test_baked_chat import World

    class Slots:
        def __init__(self):
            self.roles = []

        def hold(self, role):
            import contextlib

            self.roles.append(role)
            return contextlib.nullcontext()

    w = World(tmp_path, monkeypatch, person="HAI", llm=("SOV", "ENG"))
    slots = Slots()
    r = w.responder("GER", slots=slots)
    r.queue_plan("a test reason")
    r.run_pending_job()
    w.log.post("person", "GER", "hello there")
    r.chat_turn()
    assert slots.roles == ["plan"]


# --- the command DLL ---------------------------------------------------------------------------------

class Transport:
    def __init__(self):
        self.sent = []

    def inject(self, dll):
        pass

    def signatures_matched(self):
        return True

    def send(self, message):
        self.sent.append(struct.unpack_from("<I", message, 4)[0])

    def acks(self):
        return []


def _channel(folder, tag, **kw):
    ch = cmdchannel.CommandChannel(Transport(), Path("llmb_cmd.dll"))
    ch.open()
    ch.gate = multi_llm.CommandGate(folder, tag, wait_s=0.0, **kw)
    return ch


def _recipe(name="CStartConstructionCommand", flags=0):
    return cmdchannel.Recipe(0x1000, 0x40, (), b"", flags, name=name)


def test_576_every_post_is_tagged_with_its_country_in_the_session_journal(tmp_path):
    ger, sov = _channel(tmp_path, "GER"), _channel(tmp_path, "SOV")
    a = ger.post(_recipe("CSetFocusCommand"))
    b = sov.post(_recipe("CSendDiplomaticActionCommand"))
    rows = multi_llm.journal(tmp_path)
    assert [(r["tag"], r["seq"], r["cmd"]) for r in rows] == [
        ("GER", a, "CSetFocusCommand"), ("SOV", b, "CSendDiplomaticActionCommand")]


def test_576_a_country_over_its_rate_is_held_back_and_nothing_is_sent(tmp_path):
    ger = _channel(tmp_path, "GER", per_country=2, per_session=10)
    ger.post(_recipe())
    ger.post(_recipe())
    with pytest.raises(cmdchannel.NotReady, match="rate limit: GER posted 2"):
        ger.post(_recipe())
    assert len(ger.transport.sent) == 2
    sov = _channel(tmp_path, "SOV", per_country=2, per_session=10)
    sov.post(_recipe())                             # another country has its own count
    assert len(sov.transport.sent) == 1


def test_576_the_session_wide_rate_counts_every_country_across_processes(tmp_path):
    chans = [_channel(tmp_path, t, per_country=5, per_session=3) for t in ("GER", "SOV", "ENG", "FRA")]
    for ch in chans[:3]:
        ch.post(_recipe())
    with pytest.raises(cmdchannel.NotReady, match="the session posted 3"):
        chans[3].post(_recipe())


def test_576_the_clock_and_the_state_query_are_never_held_back(tmp_path):
    ger = _channel(tmp_path, "GER", per_country=1, per_session=1)
    ger.post(_recipe())
    ger.post(_recipe("CPauseGame"))
    ger.post(_recipe("CSetGameSpeedCommand"))
    ger.post(cmdchannel.STATE)
    assert len(ger.transport.sent) == 4


def test_576_a_held_post_waits_for_room_first(tmp_path):
    now = [100.0]
    gate = multi_llm.CommandGate(tmp_path, "GER", per_country=1, wait_s=2.0,
                                 clock=lambda: now[0], sleep=lambda s: now.__setitem__(0, now[0] + s))
    gate.take()
    assert gate.take() == pytest.approx(1.0, abs=0.06)        # the window moved on: let through


def test_576_link_puts_the_gate_on_the_channel_it_makes(tmp_path):
    made = cmdchannel.CommandChannel(Transport(), Path("x.dll"))
    gate = multi_llm.CommandGate(tmp_path, "GER")
    link = cmdchannel.Link([tmp_path / "pids.json"], None, tmp_path / "x.dll", gate=gate,
                           connect_fn=lambda pid, **k: made, pids_fn=lambda: [42])
    assert link.channel() is made and made.gate is gate


def test_576_recipe_for_names_the_recipe():
    layouts = cmdchannel.load_layouts()
    name = next(n for n, c in layouts["commands"].items() if c["status"] == "confirmed"
                and c.get("mode") != "factory" and all(a["kind"] in ("user", "imm") for a in c["args"])
                and all("default" in a for a in c["args"] if a["kind"] == "imm"))
    assert cmdchannel.recipe_for(name, layouts=layouts).name == name


# --- play-ai with three LLM countries and the person --------------------------------------------------

def test_576_play_ai_starts_one_responder_per_country_with_one_clock_owner(tmp_path, monkeypatch):
    game, user = tmp_path / "game", tmp_path / "user"
    game.mkdir()
    (game / "hoi4.exe").write_text("")
    (user / "mod" / "llm_bridge").mkdir(parents=True)
    spawned = []

    class Child:
        def __init__(self, argv, **kw):
            spawned.append((argv, kw))

        def poll(self):
            return None

        def terminate(self):
            pass

    channel = SimpleNamespace(config=SimpleNamespace(effect_command="eval_effect"),
                              index=SimpleNamespace(tags={"GER", "SOV", "ENG", "FRA", "HAI"}),
                              plan=lambda call, state: SimpleNamespace(lines=[]))
    monkeypatch.setattr(baked, "offline_channel", lambda game_dir, tag, *a: channel)
    in_flight, most = [0], [0]
    lock = threading.Lock()

    def make_plan(*a, **k):
        with lock:
            in_flight[0] += 1
            most[0] = max(most[0], in_flight[0])
        time.sleep(0.05)
        with lock:
            in_flight[0] -= 1
        plan = {"rules": [], "summary": "s"}
        return plan, baked.compile_plan(plan, a[2], channel)

    monkeypatch.setattr(baked, "make_plan", make_plan)
    monkeypatch.setenv(multi_llm.SLOTS_ENV, "2")
    s = play_session.Session("HAI", ["GER", "SOV", "ENG"], game_dir=game, user_dir=user,
                             run_root=tmp_path / "runs", spawn=Child, running=lambda: False,
                             launch_game=False, clock_owner="player", new=True)
    assert s.slots == 2
    s.plans()
    assert most[0] <= 2                              # the first plans queue for the slots
    monkeypatch.setattr(s, "_spawn_responder", lambda tag, argv, env, flags: Child(argv, env=env))
    s.start_helpers()
    responders = [(argv, kw) for argv, kw in spawned if "baked" in argv]
    assert sorted(argv[argv.index("--tag") + 1] for argv, _ in responders) == ["ENG", "GER", "SOV"]
    for argv, kw in responders:
        assert argv[argv.index("--llm-tags") + 1] == "GER,SOV,ENG"
        assert argv[argv.index("--player") + 1] == "HAI"
        assert argv[argv.index("--clock") + 1] == "player"           # the person's clock, for all
        assert kw["env"][multi_llm.SLOTS_ENV] == "2"
        tag = argv[argv.index("--tag") + 1]
        assert Path(argv[argv.index("--run-dir") + 1]).name == tag.lower()   # its own folder


# --- fog: a country sees what its own player could see ------------------------------------------------

def test_576_a_private_line_between_two_llm_countries_is_not_shown_to_a_third(tmp_path):
    log = ChatLog(tmp_path / "chat.jsonl")
    log.post("GER", "SOV", "shall we split Poland?")
    log.post("ENG", "global", "evening all")
    log.post("person", "ENG", "hold the channel")
    texts = {p: [m.text for m in log.visible_to(p)] for p in ("GER", "SOV", "ENG")}
    assert "shall we split Poland?" in texts["GER"] and "shall we split Poland?" in texts["SOV"]
    assert "shall we split Poland?" not in texts["ENG"]
    assert "hold the channel" in texts["ENG"] and "hold the channel" not in texts["GER"]
    assert all("evening all" in t for t in texts.values())


def test_576_a_live_look_at_another_llm_country_is_fogged(tmp_path):
    from hoi4_harness import fog, world_sight
    from test_496_live_sight import Index, make_game

    g, s = make_game(tmp_path)

    def post(name, args, timeout_s):
        return s.post("GER", name, args, timeout_s=timeout_s)

    # SOV is the other LLM country here; GER's look at it goes through GER's intel only
    sight = world_sight.LiveSight("GER", post, s.channels["GER"].sight, index=Index(),
                                  intel=lambda: {"SOV": {"civilian": 0.0, "army": 0.0, "navy": 0, "air": 0}},
                                  clock=lambda: g.t + 1000.0)
    row = sight.look("SOV")["country"]
    assert row["divisions"] == fog.HIDDEN and row["manpower_k"] == fog.HIDDEN
    assert "fog" in row
    assert sight.look("me")["country"]["divisions"] == 180


# --- the mod: every country's op files within the budget ----------------------------------------------

def test_576_op_budget_reports_a_country_over_it(tmp_path):
    from hoi4_harness.mb_ops import SIZES_FILE

    (tmp_path / SIZES_FILE).write_text('{"GER": 11500000, "SOV": 12500000}')
    assert multi_llm.op_budget(tmp_path) == ["SOV's live op files are 12.5 MB, over the 12 MB budget"]


@pytest.mark.skipif(not INSTALL.is_dir(), reason="needs the game files (offline, read only)")
def test_576_three_countries_in_one_mod_keep_each_others_tables_within_budget(tmp_path):
    from hoi4_harness import mb_ops

    mod = tmp_path / "llm_bridge"
    (mod / "common").mkdir(parents=True)
    tags = ("GER", "SOV", "ENG")
    for tag in tags:
        channel = baked.offline_channel(INSTALL, tag)
        baked.install_live_for(mod, tag, channel, plan={"rules": []},
                               first=[t for t in tags if t != tag])
    sizes = multi_llm.op_sizes(mod)
    assert set(sizes) >= set(tags)
    assert all(0 < sizes[t] <= multi_llm.OP_FILE_BUDGET for t in tags), sizes
    assert multi_llm.op_budget(mod) == []
    dispatch = (mod / mb_ops.DISPATCH_TAGS_FILE).read_text(encoding="utf-8")
    for tag in tags:
        assert f"llm_bridge_mb_ops_{tag} = yes" in dispatch
        assert (mod / mb_ops.ops_file(tag)).stat().st_size > 0
        assert (mod / mb_ops.tables_file(tag)).exists()


# --- the install lock: a second country waits for the first one's install ----------------------------

def test_576_a_live_install_held_past_ten_seconds_is_not_taken_over(tmp_path, monkeypatch):
    mod = tmp_path / "mod"
    mod.mkdir()
    held = mod / ".llmb_install.lock"
    from hoi4_harness import cmdchannel, lockfile

    with cmdchannel.FileLock(held, wait_s=1):          # another install, its holder alive
        old = time.time() - 60
        os.utime(held, (old, old))                     # a minute into a ~100 s install
        monkeypatch.setattr(baked, "INSTALL_WAIT_S", 0.3)
        with pytest.raises(TimeoutError):
            with baked.install_lock(mod):
                pass
        assert lockfile.held(held)


def test_576_an_install_left_by_a_dead_process_is_taken_over(tmp_path, monkeypatch):
    mod = tmp_path / "mod"
    mod.mkdir()
    held = mod / ".llmb_install.lock"
    held.write_text("999999 gone")
    old = time.time() - 60
    os.utime(held, (old, old))
    monkeypatch.setattr(baked, "INSTALL_WAIT_S", 2.0)
    from hoi4_harness import lockfile

    with baked.install_lock(mod):                      # the file is left; nothing holds it (#1189)
        assert lockfile.held(held)
    assert not lockfile.held(held)


def test_576_play_ai_waits_longer_for_more_countries():
    assert play_session.ready_cap(1) == play_session.READY_CAP_S
    assert play_session.ready_cap(3) == play_session.READY_CAP_S + 2 * play_session.READY_PER_EXTRA_COUNTRY_S
