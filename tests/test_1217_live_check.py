"""scripts/live_check.py (12-17) against the fake machine: (a) a named rig save becomes the start
save, (b) plans and live op tables are installed before any launch, (c) the launch goes through
the hook with -continuelastsave at the chosen speed and P1 under the hook is the gate, (d) the
see test's checks and quiz and the speed test's legs. No test launches HOI4, imports frida or
asks a model: the responders, the helper and the quiz are fakes."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

import test_overnight
from hoi4_harness import baked, modgen
from test_1217_hook_isolation import HookOps
from test_overnight import FakeGame, ov, ready_rig

real_user = test_overnight.real_user

SAVE_1939 = 'HOI4txt\nplayer="POL"\nideology=neutrality\ndate="1939.1.1.12"\nversion="1.20"\n'


@pytest.fixture(scope="module")
def lc():
    spec = importlib.util.spec_from_file_location(
        "live_check_1217", Path(__file__).resolve().parents[1] / "scripts" / "live_check.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


class LiveOps(HookOps):
    """HookOps whose responders (start_child) install their plan file and live op table into the
    rig's mod, switch the mailbox on and print "chat open:", as ``baked --chat --live-channel``
    does; every start and launch is recorded in ``events`` in order."""

    def __init__(self, real_user, game=None, *, install=True, **kw):
        super().__init__(real_user, game, **kw)
        self.install = install
        self.events: list[tuple] = []
        self.children: list[tuple[list[str], dict]] = []

    def start_child(self, argv, env, cwd, log):
        self.children.append((argv, env))
        tag = argv[argv.index("--tag") + 1]
        self.events.append(("responder", tag))
        mod = Path(argv[argv.index("--mod-dir") + 1])
        if self.install:
            for rel in (baked.effects_file(tag), f"common/scripted_effects/llm_bridge_mb_ops_{tag}.txt"):
                (mod / rel).parent.mkdir(parents=True, exist_ok=True)
                (mod / rel).write_text("# installed\n", encoding="utf-8")
            config = mod / modgen.MAILBOX_CONFIG_PATH
            config.parent.mkdir(parents=True, exist_ok=True)
            config.write_text("set_variable = { llmb_mb_on = 1 }\n", encoding="utf-8")
        Path(log).parent.mkdir(parents=True, exist_ok=True)
        Path(log).write_text("chat open: hoi4-harness chat-overlay\n", encoding="utf-8")
        return self._spawn(Path(sys.executable).name)                          # as the rig books it

    def launch_hook(self, argv):
        self.events.append(("launch", argv[argv.index("--") + 1:]))
        return super().launch_hook(argv)


def put_save(rig, name="ger_pol_1939.hoi4", text=SAVE_1939):
    path = rig.user / "save games" / name
    path.write_text(text, encoding="utf-8")
    return path


def hook_p1(rig, isolation="hook"):
    ov.record_probe(rig, ov.ProbeResult("P1", "PASS", "x", evidence={"isolation": isolation}))


def args_for(lc, *argv):
    return lc.build_parser().parse_args(list(argv))


@pytest.fixture
def no_frida_needed(monkeypatch):
    """Preflight checks that frida is importable; CI has no frida, the fakes need none."""
    real = ov.importlib.util.find_spec
    monkeypatch.setattr(ov.importlib.util, "find_spec",
                        lambda name, *a: object() if name == "frida" else real(name, *a))


# --- (a) the start save ---------------------------------------------------------------------------


def test_1217_use_save_makes_a_named_rig_save_the_start_save(lc, tmp_path, real_user):
    rig = ready_rig(tmp_path, real_user, p1=None)
    put_save(rig)
    lines: list[str] = []
    assert lc.use_save(rig, "ger_pol_1939", log=lines.append) == 0
    manifest = json.loads((rig.root / "rig.json").read_text())
    assert manifest["start_save"] == "ger_pol_1939.hoi4" and manifest["start_date"] == [1939, 1, 1, 12]
    assert manifest["saves"][0] == "ger_pol_1939.hoi4" and "autosave.hoi4" in manifest["saves"]
    assert json.loads((rig.user / "continue_game.json").read_text())["filename"] == "ger_pol_1939.hoi4"
    assert (rig.root / ov.START_SAVES / "ger_pol_1939.hoi4").read_text() == SAVE_1939
    assert lc.load_session(rig)["start_hours"] == ov.game_hours(1939, 1, 1, 12)
    # A later launch puts exactly this save back, whatever the game wrote over it.
    put_save(rig, text="HOI4txt\nscribbled\n")
    assert ov.restore_start_save(rig) == "ger_pol_1939.hoi4"
    assert (rig.user / "save games" / "ger_pol_1939.hoi4").read_text() == SAVE_1939
    assert "1939-01-01" in lines[-1]


def test_1217_use_save_refuses_paths_missing_binary_and_ironman_saves(lc, tmp_path, real_user):
    rig = ready_rig(tmp_path, real_user, p1=None)
    before = json.loads((rig.root / "rig.json").read_text())
    lines: list[str] = []
    for name in ("../ger", "C:/x/ger.hoi4", ""):
        assert lc.use_save(rig, name, log=lines.append) == 2
    assert lc.use_save(rig, "nope", log=lines.append) == 2 and "newest there: autosave" in lines[-1]
    put_save(rig, "bin.hoi4", "HOI4bin\x00\x01")
    assert lc.use_save(rig, "bin", log=lines.append) == 2 and "binary" in lines[-1]
    put_save(rig, "iron.hoi4", 'HOI4txt\nironman=yes\ndate="1939.1.1.12"\n')
    assert lc.use_save(rig, "iron", log=lines.append) == 2 and "ironman" in lines[-1]
    assert json.loads((rig.root / "rig.json").read_text()) == before


# --- (b) the install, before any launch -----------------------------------------------------------


def test_1217_install_puts_plans_and_live_tables_in_before_any_launch(lc, tmp_path, real_user):
    rig = ready_rig(tmp_path, real_user, p1=None)
    put_save(rig)
    lc.use_save(rig, "ger_pol_1939", log=lambda _: None)
    ops = LiveOps(real_user)
    args = args_for(lc, "--rig", str(rig.root), "--spend-cap-usd", "12", "install")
    assert lc.install(rig, ops, args, real_user=real_user, log=lambda _: None) == 0
    assert ops.events == [("responder", "GER"), ("responder", "POL")] and ops.hook_argv == []
    for argv, env in ops.children:
        assert "--live-channel" in argv and "--no-person" in argv
        assert argv[argv.index("--llm-tags") + 1] == "GER,POL"
        assert env[ov.SPEND_CAP_ENV] == "12"
    mod = rig.user / "mod" / "llm_bridge"
    assert all((mod / baked.effects_file(t)).is_file() for t in ("GER", "POL"))
    session = lc.load_session(rig)
    assert session["tags"] == ["GER", "POL"] and session["person"] is None
    assert session["start_save"] == "ger_pol_1939.hoi4"                    # the refresh kept the save
    assert json.loads((rig.user / "continue_game.json").read_text())["filename"] == "ger_pol_1939.hoi4"


def test_1217_install_refuses_while_a_game_runs_and_stops_unready_responders(lc, tmp_path, real_user):
    rig = ready_rig(tmp_path, real_user, p1=None)
    ops = LiveOps(real_user)
    ops._spawn("hoi4.exe")                                                    # the owner's own game
    args = args_for(lc, "--rig", str(rig.root), "install")
    lines: list[str] = []
    assert lc.install(rig, ops, args, real_user=real_user, log=lines.append) == 2
    assert ops.children == [] and "hoi4.exe is running" in lines[-1]
    assert list(ops.procs.values()) == ["hoi4.exe"]                           # nothing killed

    ops = LiveOps(real_user, install=False)                                   # no plan files appear
    args = args_for(lc, "--rig", str(rig.root), "install", "--ready-s", "30")
    assert lc.install(rig, ops, args, real_user=real_user, log=lines.append) == 2
    assert "no plan file" in lines[-1] and not ops.procs                    # responders stopped


# --- (c) the launch --------------------------------------------------------------------------------


def test_1217_launch_needs_p1_under_the_hook(lc, tmp_path, real_user):
    rig = ready_rig(tmp_path, real_user, p1=None)
    ops = LiveOps(real_user)
    args = args_for(lc, "--rig", str(rig.root), "launch", "--speed", "3")
    lines: list[str] = []
    assert lc.launch(rig, ops, args, real_user=real_user, log=lines.append) == 2
    hook_p1(rig, "install-json")
    assert lc.launch(rig, ops, args, real_user=real_user, log=lines.append) == 2
    assert "not under --isolation hook" in lines[-1]
    assert ops.events == []                                                   # nothing started


def test_1217_launch_installs_first_then_starts_the_game_under_the_hook(lc, tmp_path, real_user,
                                                                        no_frida_needed):
    rig = ready_rig(tmp_path, real_user, p1=None)
    hook_p1(rig)
    put_save(rig)
    lc.use_save(rig, "ger_pol_1939", log=lambda _: None)
    ops = LiveOps(real_user, FakeGame(start=(1939, 1, 1, 12)))
    args = args_for(lc, "--rig", str(rig.root), "--spend-cap-usd", "8", "launch", "--speed", "3")
    lines: list[str] = []
    assert lc.launch(rig, ops, args, real_user=real_user, log=lines.append) == 0, lines
    assert [e[0] for e in ops.events] == ["responder", "responder", "launch"]  # plans before the game
    game_args = ops.events[-1][1]
    assert "-continuelastsave" in game_args and "-start_speed=3" in game_args and "-nosound" in game_args
    assert f"-userdir={rig.user.as_posix()}" in game_args
    session = lc.load_session(rig)
    assert session["speed"] == 3 and session["hook"]["rewrites"] == 1
    assert session["start_hours"] == ov.game_hours(1939, 1, 1, 12) and session["real_marks"]
    roles = sorted(r["role"] for r in ov.PidBook(rig.pids).live())
    assert roles == ["game", "hook", "responder", "responder"]
    # stop: the game, then its hook, the responders; nothing of the person's moved.
    down = lc.stop(rig, ops, real_user=real_user, log=lambda _: None)
    assert down["hoi4_closed"] and all(down["real_log_mtimes_unchanged"].values())
    assert ops.kill_order.index("hoi4.exe") < ops.kill_order.index("pythonw.exe") and not ops.procs


def test_1217_launch_without_a_rewrite_is_refused_and_the_game_killed(lc, tmp_path, real_user,
                                                                      no_frida_needed):
    rig = ready_rig(tmp_path, real_user, p1=None)
    hook_p1(rig)
    ops = LiveOps(real_user, FakeGame(), rewrite=False)
    args = args_for(lc, "--rig", str(rig.root), "launch")
    lines: list[str] = []
    assert lc.launch(rig, ops, args, real_user=real_user, log=lines.append) == 2
    assert "did not report a Documents rewrite within 30 s" in lines[-1]
    assert ops.kill_order[:2] == ["hoi4.exe", "pythonw.exe"]
    assert "hoi4.exe" not in ops.procs.values() and "pythonw.exe" not in ops.procs.values()


def test_1217_launch_args_add_hands_off_only_with_no_person(lc, tmp_path, real_user):
    rig = ready_rig(tmp_path, real_user, p1=None)
    assert lc.launch_args_for(rig, 2, None) == ["-continuelastsave", "-start_speed=2"]
    ov.record_probe(rig, ov.ProbeResult("P3", "PASS", "x", args=["-continuelastsave", "-hands_off"]))
    assert lc.launch_args_for(rig, 4, None, ["-x"]) == ["-continuelastsave", "-start_speed=4", "-hands_off",
                                                         "-x"]
    assert "-hands_off" not in lc.launch_args_for(rig, 4, "GER")


def test_1217_tags_default_to_ger_pol_with_no_person(lc, tmp_path, real_user):
    rig = ready_rig(tmp_path, real_user, p1=None)
    assert lc.run_tags(args_for(lc, "see"), rig) == (["GER", "POL"], None)
    assert lc.run_tags(args_for(lc, "--tags", "sov,ger", "--no-person", "see"), rig) == (["SOV", "GER"], None)
    assert lc.run_tags(args_for(lc, "--tags", "GER", "--person", "pol", "see"), rig) == (["GER"], "POL")
    lc.update_session(rig, tags=["ITA", "FRA"], person=None)
    assert lc.run_tags(args_for(lc, "see"), rig) == (["ITA", "FRA"], None)
    with pytest.raises(SystemExit):
        lc.run_tags(args_for(lc, "--tags", "GER,POL", "--person", "POL", "see"), rig)


def test_1217_speed_relaunches_only_for_a_different_speed(lc, tmp_path, real_user, no_frida_needed,
                                                          monkeypatch):
    rig = ready_rig(tmp_path, real_user, p1=None)
    hook_p1(rig)
    ops = LiveOps(real_user, FakeGame())
    args = args_for(lc, "--rig", str(rig.root), "launch", "--speed", "2")
    assert lc.launch(rig, ops, args, real_user=real_user, log=lambda _: None) == 0
    first = lc.load_session(rig)["game_pid"]
    ran = []
    monkeypatch.setattr(lc, "run_speed", lambda rig, tags, **kw: ran.append(
        lc.load_session(rig)["speed"]) or {"test": "speed", "speed": ran[-1]})
    sargs = args_for(lc, "--rig", str(rig.root), "speed", "--speeds", "2,4", "--minutes", "1")
    results = lc.run_speeds(rig, ops, sargs, [2, 4], log=lambda _: None)
    assert ran == [2, 4] and [r["speed"] for r in results] == [2, 4]
    launches = [e[1] for e in ops.events if e[0] == "launch"]
    assert len(launches) == 2 and "-start_speed=4" in launches[1]
    assert first not in ops.procs and lc.load_session(rig)["game_pid"] in ops.procs
    assert [e[0] for e in ops.events].count("responder") == 2             # responders kept
    assert lc.load_session(rig)["speeds_run"] == [2, 4]
    with pytest.raises(SystemExit):
        lc.parse_speeds("0,9")


# --- (d) see and speed ------------------------------------------------------------------------------


def L(text):
    return ov.parse_line(text)


GAME_LOG = [
    "[01:00:00][1939.01.03.12]: LLMB|v5|state|date=x|tag=GER|civ=31|mil=41|mp=950",
    "[01:00:00][1939.01.03.12]: LLMB|v5|state|date=x|tag=POL|civ=12|mil=8|mp=300",
    "[01:00:00][1939.01.03.12]: LLMB|v5|army|tag=GER|divisions=98|delegated=0",
    "[01:00:00][1939.01.03.12]: LLMB|v5|army|tag=POL|divisions=40|delegated=0",
    "[01:00:00][1939.01.03.12]: LLMB|v5|research|tag=GER|id=infantry_weapons2",
    "[01:00:00][1939.01.03.12]: LLMB|v5|div|tag=GER|state=64|ctl=GER|own=4|own_weak=0|foe=0|foe_weak=0",
    "[01:00:00][1939.01.03.13]: LLMB|v5|evt|tag=GER|other=POL|kind=2|detail=x",
]


def test_1217_see_checks_freshness_pages_live_fronts_maps_and_scores_twelve_questions(lc, tmp_path,
                                                                                         real_user,
                                                                                         monkeypatch):
    rig = ready_rig(tmp_path, real_user, p1=None)
    tree = lc.tree_dir(rig, "GER", ["GER", "POL"])
    assert tree.name == "GER_vs_POL"
    (tree / "fronts").mkdir(parents=True)
    (tree / "maps").mkdir()
    (tree / "INDEX.md").write_text("# GER\nDate: 1939-01-03\n", encoding="utf-8")
    (tree / "fronts" / "POL.md").write_text("live 2 states\n", encoding="utf-8")
    (tree / "maps" / "front.png").write_bytes(b"\x89PNG")
    monkeypatch.setattr(lc, "registered_pages", lambda: ["INDEX.md", "fronts/INDEX.md", "navy.md"])
    asked = {}

    def ask(path, tag, qs):
        asked.update(path=path, tag=tag, ids=[q.id for q in qs])
        return {"answers": [{"id": "own_divisions", "value": "98"}, {"id": "own_civ", "value": "31"},
                            {"id": "own_mil", "value": "41"}, {"id": "own_manpower", "value": "950"},
                            {"id": "own_research", "value": "", "items": ["infantry_weapons2"]},
                            {"id": "own_fronts", "value": "none", "items": []},
                            {"id": "own_wars", "value": "none", "items": []},
                            {"id": "relation", "value": "neither"},
                            {"id": "events", "value": "", "items": ["POL"]},
                            {"id": "date", "value": "1939-01-03"}],
                "cost_usd": 0.01, "seconds": 3.0}

    lines = [L(x) for x in GAME_LOG]
    out = lc.see_tag(rig, "GER", ["GER", "POL"], lines, save=None, ask=ask, log=lambda _: None)
    checks = {c["name"]: c for c in out["checks"]}
    assert checks["tree_fresh"]["ok"] and checks["tree_fresh"]["numbers"]["lag_hours"] == 13
    assert checks["pages_present"]["ok"] is False and "navy.md" in checks["pages_present"]["detail"]
    assert checks["live_fronts"]["ok"] and checks["maps_rendered"]["ok"]
    assert checks["fog_leaks"]["ok"] is None                                  # no save: not a pass
    assert asked["path"] == tree and len(asked["ids"]) == 12
    rows = {r["id"]: r for r in out["quiz"]["rows"]}
    assert rows["own_civ"]["right"] and rows["date"]["right"] and rows["events"]["right"]
    assert rows["foreign_divisions"]["right"] is False                        # unanswered
    assert out["truth"]["other_divisions"] == 40 and out["truth"]["other_factories"] == 20


def test_1217_run_see_waits_two_game_days_and_writes_json_and_markdown(lc, tmp_path, real_user, monkeypatch):
    rig = ready_rig(tmp_path, real_user, p1=None)
    lc.update_session(rig, start_hours=ov.game_hours(1939, 1, 1, 12), speed=2)
    rig.game_log.parent.mkdir(parents=True, exist_ok=True)
    rig.game_log.write_text("\n".join(GAME_LOG[:1]) + "\n", encoding="utf-8")
    monkeypatch.setattr(lc, "wait_game_days", lambda *a, **k: (False, ov.game_hours(1939, 1, 1, 13)))
    result = lc.run_see(rig, ["GER", "POL"], spend_cap=1, quiz=False, log=lambda _: None)
    assert result["verdict"].startswith("INCONCLUSIVE")
    out = rig.root / lc.OUT_DIR
    assert json.loads((out / "see.json").read_text())["test"] == "see"
    assert "Verdict" in (out / "see.md").read_text()


def test_1217_speed_metrics_time_the_decision_ack_to_its_effect(lc):
    ctl = L("[01:00:00][1939.09.03.05]: LLMB|v5|ctl|state=10|to=GER|from=POL|owner=POL")
    state = L("[01:00:00][1939.09.03.08]: LLMB|v5|state|date=x|tag=GER|civ=1")
    arrivals = [lc.Arrival(100.0, ctl), lc.Arrival(120.0, state)]
    ident = "ctl|10|POL|GER"
    timeline = [{"ts": 101.0, "tag": "GER", "kind": "alerts", "idents": [ident]},
                {"ts": 102.0, "tag": "GER", "kind": "wake", "idents": [ident]},
                {"ts": 110.0, "tag": "GER", "kind": "decided"}]
    deliver = [{"ts": 114.0, "tag": "GER", "channel": "live", "ok": True, "pending": False}]
    probes = [{"ts": 116.0, "tag": "GER", "ok": True, "requested": 115.0}]
    legs = lc.speed_metrics(arrivals, {}, timeline, deliver, probes, ["GER"])["legs"]
    assert legs["5_ack_to_state_line"]["wall_s"]["p50"] == 6.0
    assert legs["5_probe_ack_to_state_line"]["wall_s"]["p50"] == 4.0
    assert legs["2_alert_to_wake"]["wall_s"]["p50"] == 1.0
    assert legs["3_wake_to_decision"]["wall_s"]["p50"] == 8.0
    assert legs["4_decision_to_ack"]["game_hours"]["p50"] == 0


def test_1217_chat_latency_with_and_without_a_person(lc):
    rows = [{"ts": 10.0, "from": "POL", "to": "GER", "text": "[rig] speed check 1"},
            {"ts": 14.0, "from": "GER", "to": "POL", "text": "Danzig"},
            {"ts": 10.0, "from": "GER", "to": "POL", "text": "[rig] speed check 1"},
            {"ts": 19.0, "from": "POL", "to": "GER", "text": "forts"}]
    got = lc.chat_metrics(rows, ["GER", "POL"])
    assert got["POL->GER"]["p50"] == 4.0 and got["rig(as GER)->POL"]["p50"] == 9.0
    rows = [{"ts": 1.0, "from": "ENG", "to": "GER", "text": "[rig] x"},
            {"ts": 3.5, "from": "GER", "to": "ENG", "text": "y"}]
    got = lc.chat_metrics(rows, ["GER", "POL"], person="ENG")
    assert got["rig(as ENG)->GER"]["p50"] == 2.5 and got["rig(as ENG)->POL"]["misses"] == 0


def test_launch_takes_a_disk_floor_for_the_preflight(lc):
    args = lc.build_parser().parse_args(["launch", "--speed", "2", "--min-disk-gb", "8"])
    assert args.min_disk_gb == 8.0
    default = lc.build_parser().parse_args(["launch", "--speed", "2"])
    assert default.min_disk_gb == lc.ov.DISK_NEEDED_GB
