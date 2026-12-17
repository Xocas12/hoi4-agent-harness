"""scripts/overnight.py after the 12-17 review: the plans and the live switch are in the mod
before the first launch, S5/S6 wait for the responders, P7 runs the probe script as it is
written, teardown finds the night's rig, the watchdog spares an active person, the probes leave
the start save alone, teardown ends the responders' children, the audio is judged, S8 is scored,
and a loaded save (no boot line) still counts as booted."""

from __future__ import annotations

import datetime as dt
import json
import sys

import pytest

import test_overnight
from test_overnight import FakeGame, FakeOps, night_args, ov, passing_options, ready_rig

real_user = test_overnight.real_user        # the fixture: the person's folder, faked


def _ready_child(rig, ops, order, *, live=True):
    """A responder that does what ``baked --chat`` does before its chat opens."""
    from hoi4_harness import baked, modgen

    def start_child(argv, env, cwd, log):
        tag = argv[argv.index("--tag") + 1]
        mod = rig.user / "mod" / "llm_bridge"
        (mod / baked.effects_file(tag)).parent.mkdir(parents=True, exist_ok=True)
        (mod / baked.effects_file(tag)).write_text("x", encoding="utf-8")
        if live:
            (mod / "common" / "scripted_effects" / f"llm_bridge_mb_ops_{tag}.txt").write_text("x")
            modgen.write_live_config(mod, True)
        log.parent.mkdir(parents=True, exist_ok=True)
        log.write_text("wrote ...\nchat open: hoi4-harness chat-overlay\n", encoding="utf-8")
        order.append(("responder", tag))
        return ops._spawn("python.exe")

    return start_child


def test_the_responders_install_into_the_mod_before_the_first_launch(tmp_path, real_user):
    rig = ov.Rig(tmp_path / "rig")
    passing_options(rig)
    ops = FakeOps(real_user, FakeGame(hours_per_tick=24, tags=("SOV", "GER"), ai="1"))
    order: list = []
    ops.start_child = _ready_child(rig, ops, order)
    real_launch = ops.launch
    ops.launch = lambda user, extra: order.append(("launch",)) or real_launch(user, extra)
    until = (ops.now() + dt.timedelta(minutes=3)).strftime("%H:%M")
    code = ov.run_night(rig, ops, night_args("--until", until, "--relaunch-at", "23:59", "--live-channel",
                                             "--responder", "SOV:GER", "--responder", "GER:SOV"),
                        real_user=real_user, log=lambda _: None)
    assert code == 0
    assert order[:3] == [("responder", "SOV"), ("responder", "GER"), ("launch",)], order
    report = (rig.root / "report.md").read_text(encoding="utf-8")
    assert '"install_problems": []' in report and '"responders_not_ready": []' in report


def test_install_problems_names_a_missing_plan_and_an_off_switch(tmp_path, real_user):
    rig = ready_rig(tmp_path, real_user)
    night = ov.Night(rig, FakeOps(real_user), night_args("--responder", "SOV:GER", "--live-channel"),
                     ["-continuelastsave"], log=lambda _: None)
    why = night.install_problems()
    assert any("no plan file" in w for w in why) and any("switch is off" in w for w in why)


def test_s5_and_s6_wait_until_every_responder_opened_its_chat(tmp_path, real_user):
    rig = ready_rig(tmp_path, real_user)
    ops = FakeOps(real_user, FakeGame(hours_per_tick=24))
    night = ov.Night(rig, ops, night_args("--responder", "SOV:GER", "--responder", "GER:SOV"),
                     ["-continuelastsave"], log=lambda _: None)
    night.launch()
    night.relaunch_fallback = lambda: None
    posted: list = []
    night.post = lambda frm, to, text: posted.append((frm, to))
    night.screenshot = lambda: None
    night.loop(ops.now() + dt.timedelta(minutes=1))
    assert posted == []
    rig.evidence.mkdir(parents=True, exist_ok=True)
    for tag in ("SOV", "GER"):
        (rig.evidence / f"baked-{tag}.out").write_text("chat open: x\n", encoding="utf-8")
    night.loop(ops.now() + dt.timedelta(minutes=1))
    assert ("person", "SOV") in posted and ("SOV", "GER") in posted


def test_p7_runs_the_script_with_its_own_arguments_and_reads_its_report(tmp_path, real_user):
    rig = ready_rig(tmp_path, real_user)
    calls = tmp_path / "calls.jsonl"
    script = tmp_path / "fake_probe.py"
    script.write_text(
        "import json, sys\n"
        f"open({str(calls)!r}, 'a').write(json.dumps(sys.argv[1:]) + '\\n')\n"
        "if sys.argv[1] == 'poke':\n"
        "    out = sys.argv[sys.argv.index('--out') + 1]\n"
        "    open(out, 'w').write(json.dumps({'B_gui': 'reload seen', 'C_loc': 'no reload line'}))\n",
        encoding="utf-8")
    ops = FakeOps(real_user, FakeGame(hours_per_tick=24))
    result = ov.run_probe("p7", rig, ops, real_user=real_user, cap_s=120, p7_script=script,
                          log=lambda _: None)
    steps = [json.loads(line)[0] for line in calls.read_text(encoding="utf-8").splitlines()]
    assert steps == ["prepare", "poke", "clean"]
    poke = json.loads(calls.read_text(encoding="utf-8").splitlines()[1])
    assert poke[poke.index("--mod-dir") + 1] == str(rig.user / "mod" / "llm_bridge")
    assert poke[poke.index("--log-dir") + 1] == str(rig.user / "logs")
    assert result.result == "PASS", result.reason
    assert ov.p7_verdict({}, {})[0] == "ERROR"
    assert ov.p7_verdict({"B_gui": "no reload line", "C_loc": "no reload line"}, {})[0] == "INCONCLUSIVE"


def test_teardown_finds_the_nights_rig_after_midnight_and_refuses_an_empty_one(tmp_path, real_user):
    night_rig = ov.Rig(tmp_path / "base" / "20261217")
    night_rig.root.mkdir(parents=True)
    pointer = tmp_path / "base" / "current"
    ov.remember_rig(night_rig)
    assert pointer.read_text(encoding="utf-8").strip() == str(night_rig.root)
    after = dt.datetime(2026, 12, 18, 7, 0)
    assert ov.default_rig(after, pointer=pointer).root == night_rig.root
    empty = tmp_path / "base" / "20261218"
    out: list[str] = []
    code = ov.main(["--rig", str(empty), "--real-user-dir", str(real_user), "teardown"],
                   ops=FakeOps(real_user), out=out.append)
    assert code == 2 and "not the night's rig" in out[0]


def test_the_watchdog_spares_a_paused_game_while_the_person_is_active(tmp_path, real_user):
    rig = ready_rig(tmp_path, real_user)
    ops = FakeOps(real_user, FakeGame(hours_per_tick=0, boot=False))
    night = ov.Night(rig, ops, night_args(), ["-continuelastsave"], log=lambda _: None)
    night.launch()
    ops.t += ov.LOG_STALL_S + 60
    assert night.watchdog(stall=False) is None
    ops.t += ov.LOG_STALL_S + 60
    assert "has not grown" in (night.watchdog() or "")
    lost: list = []
    night.on_lost = lambda why: lost.append(why) or True
    ops.idle = 5.0                                    # the person is at the PC
    ops.t += ov.LOG_STALL_S + 60
    night.loop(ops.now() + dt.timedelta(minutes=1))
    assert lost == []


def test_the_probes_never_autosave_and_the_night_loads_the_start_save_as_built(tmp_path, real_user):
    rig = ready_rig(tmp_path, real_user)
    built = (rig.user / "save games" / "autosave.hoi4").read_bytes()
    seen: list = []
    ops = FakeOps(real_user, FakeGame(hours_per_tick=24))
    real_launch = ops.launch

    def launch(user, extra):
        seen.append(ov.get_key(ov._read_text(rig.user / "settings.txt"), "autosave"))
        (rig.user / "save games" / "autosave.hoi4").write_bytes(b"HOI4txt\ntruncated")
        return real_launch(user, extra)

    ops.launch = launch
    ov.run_probe("p4", rig, ops, real_user=real_user, cap_s=120, log=lambda _: None)
    assert seen == ["NEVER"]
    assert ov.get_key(ov._read_text(rig.user / "settings.txt"), "autosave") == "DAILY"
    assert ov.restore_start_save(rig) == "autosave.hoi4"
    assert (rig.user / "save games" / "autosave.hoi4").read_bytes() == built
    assert ov.build_parser().parse_args(["run"]).autosave == "MONTHLY"


def test_teardown_ends_a_responders_process_tree_and_spares_a_reused_pid(tmp_path, real_user):
    rig = ready_rig(tmp_path, real_user)
    ops = FakeOps(real_user)
    trees: list = []
    ops.kill = lambda pid, tree=False: trees.append((pid, tree)) or ops.procs.pop(pid, None) or True
    book = ov.PidBook(rig.pids)
    responder = ops._spawn("python.exe")
    reused = ops._spawn("python.exe")
    book.add(responder, "responder", "python.exe")
    book.add(reused, "responder", "python.exe")
    booked = {r["pid"]: dt.datetime.fromisoformat(r["started"]) for r in book.entries()}
    ops.created_at = lambda pid: booked[pid] + (dt.timedelta(hours=2) if pid == reused else dt.timedelta())
    out = book.kill_all(ops, wait_s=0)
    assert trees == [(responder, True)] and out["reused_not_killed"] == [reused]


def test_a_loud_game_audio_session_stops_the_night(tmp_path, real_user):
    rig = ready_rig(tmp_path, real_user)
    ops = FakeOps(real_user, FakeGame(hours_per_tick=24), audio=[])
    night = ov.Night(rig, ops, night_args(), ["-continuelastsave"], log=lambda _: None)
    night.launch()
    pid = night.game.pids()[0]
    ops.audio = [{"pid": pid, "volume": 0.4, "muted": False}]
    try:
        night.phase1(0.5)
        raise AssertionError("phase 1 accepted an unmuted game")
    except RuntimeError as exc:
        assert "audio session" in str(exc)
    assert night.volume_ok is False and pid in ops.killed
    assert ov.loud_sessions([{"pid": 1, "volume": 0.0, "muted": False},
                             {"pid": 2, "volume": 1.0, "muted": True}]) == []
    settings = ov.rig_settings("master_volume=0.5\ndev_master_volume=50.000000\n")
    assert ov.get_key(settings, "dev_master_volume") == "0.000000" and ov.volume_is_zero(settings)
    assert not ov.volume_is_zero("master_volume=0.000000\ndev_master_volume=50.000000\n")


def test_s8_is_scored_from_the_responders_delivery_log(tmp_path, real_user):
    rig = ready_rig(tmp_path, real_user)
    night = ov.Night(rig, FakeOps(real_user), night_args("--responder", "SOV:GER", "--live-channel"),
                     ["-continuelastsave"], log=lambda _: None)
    run = rig.root / "runs" / "sov"
    run.mkdir(parents=True)
    rows = [{"channel": "plan", "ok": True, "pending": False, "why": "not attached"},
            {"channel": "live", "ok": True, "pending": False, "why": ""}]
    (run / "deliver.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    night.score_live()
    assert night.scenarios["S8"].result == "PASS" and night.scenarios["S8"].numbers["live_acked"] == 1
    assert "S8" not in ov.SCENARIO_NEEDS and "not scored tonight" in night.scenarios["S1"].note


def test_a_loaded_save_with_no_boot_line_counts_as_booted():
    lines = [ov.parse_line("[01:00:00][1941.05.01.13]: LLMB|v5|state|date=x|tag=SOV|ai=1"),
             ov.parse_line("[01:00:05][1941.05.02.13]: LLMB|v5|state|date=x|tag=SOV|ai=1")]
    marks = ov.boot_marks(lines)
    assert [m.field("tag") for m in marks] == ["SOV"]
    metrics = ov.baseline_metrics(lines)
    assert metrics["boot_tags"] == ["SOV"]
    assert ov.baseline_verdict(metrics, ["SOV"])[0]


def test_every_harness_process_writes_its_world_file_inside_the_rig(tmp_path):
    env = ov.Rig(tmp_path / "rig").env({})
    assert env["HOI4_WORLD_FILE_DIR"].startswith(str(tmp_path / "rig"))
    assert sys.executable


@pytest.mark.parametrize("p1", [None, "FAIL", "INCONCLUSIVE"])
def test_no_probe_launches_in_the_rig_without_a_p1_pass(tmp_path, real_user, p1):
    # 12-17: HOI4 1.20 ignored -userdir, P1 FAILED, and P2-P4 still launched the game three
    # times in the person's own folder. Without a P1 PASS nothing after P1 may launch.
    rig = ready_rig(tmp_path, real_user, p1=p1)
    ops = FakeOps(real_user, FakeGame(start=(1941, 5, 1, 13)))
    for name in ("p2", "p3", "p4", "p5", "p6", "p7"):
        result = ov.run_probe(name, rig, ops, real_user=real_user, cap_s=60, log=lambda _: None)
        assert result.result == "SKIP" and "P1" in result.reason
    assert ops.launches == []
