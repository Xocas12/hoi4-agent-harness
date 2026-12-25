"""--isolation hook (12-17): the game's SHGetFolderPathW(CSIDL_PERSONAL) answered by a Frida hook in
a helper process the rig books as role "hook". No test imports the real frida, launches HOI4 or
touches the person's folder: frida is a fake module, the machine is test_overnight's FakeOps."""

from __future__ import annotations

import importlib.util
import json
import sys
import time
from pathlib import Path

import pytest

import test_overnight
from hoi4_harness import docs_hook
from test_overnight import FakeGame, FakeOps, ov, ready_rig

real_user = test_overnight.real_user


# --- the injected script and the paths -------------------------------------------------------------

def test_hook_js_rewrites_only_csidl_personal_and_logs_every_call():
    js = docs_hook.hook_js("C:\\dev\\rig\\docs")
    assert 'const docs = "C:\\\\dev\\\\rig\\\\docs";' in js
    assert "const CSIDL_PERSONAL = 5;" in js
    assert "(this.csidl & 0xff) === CSIDL_PERSONAL && hr === 0" in js       # flags masked, success only
    assert js.count("writeUtf16String") == 1                                # one rewrite site
    assert "SHGetKnownFolderPath" in js and "SHGetFolderPathA" in js          # logged, not rewritten
    assert "rewrote: false" in js


def test_docs_path_is_absolute_short_and_never_the_persons_documents(tmp_path):
    real = tmp_path / "OneDrive" / "Documents"
    want = str(tmp_path / "rig" / "docs").replace("/", "\\")                  # Windows separators
    assert docs_hook.check_docs_path(tmp_path / "rig" / "docs", [real]) == want
    for bad in (real, real / "x", tmp_path / "OneDrive"):
        with pytest.raises(docs_hook.HookError, match="overlaps"):
            docs_hook.check_docs_path(bad, [real])
    with pytest.raises(docs_hook.HookError, match="absolute"):
        docs_hook.check_docs_path(Path("rig/docs"), [real])
    with pytest.raises(docs_hook.HookError, match="too long"):
        docs_hook.check_docs_path(tmp_path / ("x" * 220), [real])


def test_ensure_docs_makes_the_junction_once_and_refuses_a_real_folder(tmp_path):
    user = tmp_path / "rig" / "hoi4user"
    user.mkdir(parents=True)
    made = []
    link = docs_hook.ensure_docs(tmp_path / "rig" / "docs", user,
                                 make_junction=lambda link, target: made.append((link, target)))
    assert link == tmp_path / "rig" / "docs" / "Paradox Interactive" / "Hearts of Iron IV"
    assert made == [(link, user)]
    other = tmp_path / "rig2" / "docs"
    (other / docs_hook.GAME_SUBDIR).mkdir(parents=True)                     # a real folder there
    with pytest.raises(docs_hook.HookError, match="not a junction"):
        docs_hook.ensure_docs(other, user, make_junction=lambda *_: made.append("again"))
    assert made == [(link, user)]


@pytest.mark.skipif(sys.platform != "win32", reason="junctions are Windows")
def test_ensure_docs_real_junction_is_idempotent(tmp_path):
    user = tmp_path / "hoi4user"
    user.mkdir()
    link = docs_hook.ensure_docs(tmp_path / "docs", user)
    (user / "probe.txt").write_text("x", encoding="utf-8")
    assert (link / "probe.txt").read_text(encoding="utf-8") == "x"
    assert docs_hook.ensure_docs(tmp_path / "docs", user) == link
    with pytest.raises(docs_hook.HookError, match="points at"):
        docs_hook.ensure_docs(tmp_path / "docs", tmp_path)


def test_helper_argv_and_its_parser_round_trip(tmp_path):
    argv = docs_hook.helper_argv("pythonw.exe", docs=tmp_path / "docs", status=tmp_path / "s.jsonl",
                                 game_dir=tmp_path / "game", args=["-gdpr-compliant", "-continuelastsave"])
    assert argv[:4] == ["pythonw.exe", "-m", "hoi4_harness.docs_hook", "run"]
    assert argv[-3:] == ["--", "-gdpr-compliant", "-continuelastsave"]
    seen = {}
    real = docs_hook.run_helper
    try:
        docs_hook.run_helper = lambda **kw: seen.update(kw) or 0
        assert docs_hook.main(argv[3:]) == 0
    finally:
        docs_hook.run_helper = real
    assert seen["args"] == ["-gdpr-compliant", "-continuelastsave"] and seen["rewrite_timeout_s"] == 30


# --- the helper, with a fake frida ----------------------------------------------------------------------


class FakeScript:
    def __init__(self, device, js):
        self.device, self.js, self.handlers = device, js, {}

    def on(self, name, fn):
        self.handlers[name] = fn

    def load(self):
        if self.device.fail_load:
            raise RuntimeError("load failed")
        self.device.script = self


class FakeSession:
    def __init__(self, device):
        self.device, self.handlers = device, {}

    def on(self, name, fn):
        self.handlers[name] = fn

    def create_script(self, js):
        return FakeScript(self.device, js)


class FakeDevice:
    def __init__(self, *, rewrite=True, fail_load=False):
        self.rewrite, self.fail_load = rewrite, fail_load
        self.order: list = []
        self.script = None
        self.session = None

    def spawn(self, argv, cwd=None):
        self.order.append(("spawn", argv, cwd))
        return 4242

    def attach(self, pid):
        self.order.append(("attach", pid))
        self.session = FakeSession(self)
        return self.session

    def resume(self, pid):
        self.order.append(("resume", pid))
        send = self.script.handlers["message"]
        send({"type": "send", "payload": {"ev": "installed"}}, None)
        send({"type": "send", "payload": {"ev": "call", "fn": "SHGetFolderPathW", "csidl": 0x1C,
                                          "rewrote": False}}, None)
        if self.rewrite:
            send({"type": "send", "payload": {"ev": "call", "fn": "SHGetFolderPathW", "csidl": 0x8005,
                                              "rewrote": True}}, None)

    def kill(self, pid):
        self.order.append(("kill", pid))


class FakeFrida:
    def __init__(self, device):
        self.device = device

    def get_local_device(self):
        return self.device


class Clock:
    def __init__(self, device=None, exit_after=None):
        self.t, self.device, self.exit_after = 0.0, device, exit_after

    def __call__(self):
        return self.t

    def sleep(self, s):
        self.t += s
        if self.exit_after is not None and self.t >= self.exit_after and self.device.session:
            self.device.session.handlers["detached"]("process-terminated")


def test_helper_hooks_before_resume_and_stays_until_the_game_exits(tmp_path):
    device = FakeDevice()
    clock = Clock(device, exit_after=40)
    status = tmp_path / "status.jsonl"
    code = docs_hook.run_helper(docs=tmp_path / "docs", status=status, game_dir=tmp_path / "game",
                                args=["-nosound"], frida_mod=FakeFrida(device), clock=clock,
                                sleep=clock.sleep, real_roots=[tmp_path / "Documents"])
    assert code == 0
    kinds = [o[0] for o in device.order]
    assert kinds == ["spawn", "attach", "resume"]                            # script loaded before resume
    assert device.order[0][1] == [str(tmp_path / "game" / "hoi4.exe"), "-nosound"]
    got = docs_hook.summarize(docs_hook.read_events(status))
    assert got.game_pid == 4242 and got.rewrites == 1 and got.calls == 2 and got.exited
    assert clock.t >= 40                                                      # stayed attached past 30 s


def test_helper_kills_the_game_when_nothing_is_rewritten(tmp_path):
    device = FakeDevice(rewrite=False)
    clock = Clock()
    status = tmp_path / "status.jsonl"
    code = docs_hook.run_helper(docs=tmp_path / "docs", status=status, game_dir=tmp_path,
                                args=[], frida_mod=FakeFrida(device), clock=clock, sleep=clock.sleep,
                                real_roots=[])
    assert code == 3 and ("kill", 4242) in device.order
    assert docs_hook.summarize(docs_hook.read_events(status)).killed_no_rewrite


def test_helper_kills_the_game_when_the_script_fails_and_refuses_bad_docs(tmp_path):
    device = FakeDevice(fail_load=True)
    clock = Clock()
    status = tmp_path / "s.jsonl"
    assert docs_hook.run_helper(docs=tmp_path / "docs", status=status, game_dir=tmp_path, args=[],
                                frida_mod=FakeFrida(device), clock=clock, sleep=clock.sleep,
                                real_roots=[]) == 4
    assert ("kill", 4242) in device.order and ("resume", 4242) not in device.order
    device = FakeDevice()
    assert docs_hook.run_helper(docs=tmp_path / "Documents", status=tmp_path / "t.jsonl", game_dir=tmp_path,
                                args=[], frida_mod=FakeFrida(device), clock=clock, sleep=clock.sleep,
                                real_roots=[tmp_path / "Documents"]) == 2
    assert device.order == []                                                 # nothing spawned


def test_wait_for_rewrite_stops_at_the_first_rewrite_or_the_timeout(tmp_path):
    status = tmp_path / "s.jsonl"
    clock = Clock()
    got = docs_hook.wait_for_rewrite(status, clock=clock, sleep=clock.sleep, timeout_s=30)
    assert got.rewrites == 0 and clock.t >= 30
    docs_hook.write_event(status, {"ev": "spawned", "game_pid": 7, "hook_pid": 8})
    docs_hook.write_event(status, {"ev": "call", "fn": "SHGetFolderPathW", "rewrote": True})
    clock = Clock()
    got = docs_hook.wait_for_rewrite(status, clock=clock, sleep=clock.sleep)
    assert got.rewrites == 1 and got.game_pid == 7 and clock.t == 0


# --- the rig: launch, refusal, teardown order ----------------------------------------------------------


class HookOps(FakeOps):
    """A fake machine whose ``launch_hook`` plays the helper: books pythonw, spawns hoi4.exe and
    writes the status rows a real helper would (or none of the rewrite, with ``rewrite=False``)."""

    def __init__(self, real_user, game=None, *, rewrite=True, **kw):
        super().__init__(real_user, game, **kw)
        self.rewrite = rewrite
        self.hook_argv: list[list[str]] = []
        self.kill_order: list[str] = []

    def launch_hook(self, argv):
        self.hook_argv.append(argv)
        status = Path(argv[argv.index("--status") + 1])
        args = argv[argv.index("--") + 1:]
        helper = self._spawn("pythonw.exe")
        user = Path(next(a for a in args if a.startswith("-userdir=")).split("=", 1)[1])
        self.log_path = user / "logs" / "game.log"
        game = self._spawn("hoi4.exe", '"hoi4.exe" ' + " ".join(args))
        docs_hook.write_event(status, {"ev": "spawned", "game_pid": game, "hook_pid": helper})
        docs_hook.write_event(status, {"ev": "installed"})
        if self.rewrite:
            docs_hook.write_event(status, {"ev": "call", "fn": "SHGetFolderPathW", "csidl": 5,
                                           "rewrote": True})
        return helper

    def kill(self, pid, tree=False):
        self.kill_order.append(self.procs.get(pid, "?"))
        return super().kill(pid, tree)


def hook_rig(tmp_path, real_user, **kw):
    rig = ready_rig(tmp_path, real_user, **kw)
    rig.isolation = "hook"
    return rig


def test_the_default_isolation_is_the_hook():
    args = ov.build_parser().parse_args(["probe", "p1"])
    assert args.isolation == "hook" and ov.DEFAULT_ISOLATION == "hook"
    assert set(ov.ISOLATIONS) == {"hook", "install-json", "userdir"}


def test_p1_under_the_hook_passes_books_the_helper_and_kills_the_game_first(tmp_path, real_user):
    rig = hook_rig(tmp_path, real_user, p1=None)
    ops = HookOps(real_user, FakeGame())
    result = ov.run_probe("p1", rig, ops, real_user=real_user, cap_s=60, poll_s=5, log=lambda _: None)
    assert result.result == "PASS", result.reason
    argv = ops.hook_argv[0]
    assert argv[1:5] == ["-c", docs_hook.HELPER_BOOT, str(ov.REPO / "src"), "run"]      # this checkout
    assert Path(argv[argv.index("--docs") + 1]) == rig.docs
    game_args = argv[argv.index("--") + 1:]
    assert f"-userdir={rig.user.as_posix()}" in game_args and "-nosound" in game_args
    assert result.evidence["isolation"] == "hook" and result.evidence["hook"]["rewrites"] == 1
    assert ops.kill_order == ["hoi4.exe", "pythonw.exe"]                    # the game, then the hook
    roles = {r["role"]: r["image"] for r in ov.PidBook(rig.pids).entries()}
    assert roles["game"] == "hoi4.exe" and roles["hook"] == "pythonw.exe"           # as Windows reports it
    assert result.evidence["real_system_log_mtime_unchanged"]
    assert result.evidence["real_game_log_mtime_unchanged"]
    assert json.loads(rig.options.read_text())["P1"]["evidence"]["isolation"] == "hook"


def test_the_launch_is_refused_and_the_game_killed_without_a_rewrite(tmp_path, real_user):
    rig = hook_rig(tmp_path, real_user, p1=None)
    ops = HookOps(real_user, FakeGame(), rewrite=False)
    result = ov.run_probe("p1", rig, ops, real_user=real_user, cap_s=60, poll_s=5, log=lambda _: None)
    assert result.result == "ERROR" and "did not report a Documents rewrite within 30 s" in result.reason
    assert ops.kill_order == ["hoi4.exe", "pythonw.exe"] and not ops.procs
    assert ops.t >= 30


def test_p1_fails_when_the_real_system_log_moves(tmp_path, real_user):
    (real_user / "logs" / "system.log").write_text("old", encoding="utf-8")
    rig = hook_rig(tmp_path, real_user, p1=None)
    game = FakeGame()
    original = game.tick

    def tick(log, wall):
        original(log, wall)
        (real_user / "logs" / "system.log").write_text(f"new {time.time()}", encoding="utf-8")

    game.tick = tick
    result = ov.run_probe("p1", rig, HookOps(real_user, game), real_user=real_user, cap_s=60, poll_s=5,
                          log=lambda _: None)
    assert result.result == "FAIL" and "system.log" in result.reason


def test_teardown_kills_everything_else_before_the_hook_and_keeps_it_while_a_game_runs(tmp_path, real_user):
    rig = hook_rig(tmp_path, real_user)
    ops = HookOps(real_user)
    book = ov.PidBook(rig.pids)
    hook = ops._spawn("pythonw.exe")
    book.add(hook, "hook", "pythonw.exe")
    responder = ops._spawn("python.exe")
    book.add(responder, "responder", "python.exe")
    game = ops._spawn("hoi4.exe")
    book.add(game, "game", "hoi4.exe")
    down = ov.teardown(rig, ops, real_user=real_user, log=lambda _: None)
    assert ops.kill_order[-1] == "pythonw.exe" and set(ops.kill_order[:2]) == {"python.exe", "hoi4.exe"}
    assert down["kill"]["order"][1] == ["hook"] and not down["kill"]["hook_kept_for_running_game"]

    class Stubborn(HookOps):
        def kill(self, pid, tree=False):
            self.kill_order.append(self.procs.get(pid, "?"))
            if self.procs.get(pid) != "hoi4.exe":
                self.procs.pop(pid, None)
            return True

    ops = Stubborn(real_user)
    book = ov.PidBook(tmp_path / "pids2.json")
    hook = ops._spawn("pythonw.exe")
    book.add(hook, "hook", "pythonw.exe")
    book.add(ops._spawn("hoi4.exe"), "game", "hoi4.exe")
    out = ov.kill_in_order(book, ops, wait_s=5)
    assert out["hook_kept_for_running_game"] and "pythonw.exe" not in ops.kill_order
    assert hook in ops.procs


def test_preflight_checks_frida_and_the_docs_path(tmp_path, real_user, monkeypatch):
    rig = hook_rig(tmp_path, real_user)
    ops = HookOps(real_user)
    monkeypatch.setattr(ov.importlib.util, "find_spec", lambda name: None if name == "frida" else object())
    checks = {c.name: c for c in ov.preflight(rig, ops, real_user=real_user, check_claude=False,
                                               spend_cap_usd=5, isolation="hook", log=lambda _: None)}
    assert not checks["hook_frida"].ok and "pip install frida" in checks["hook_frida"].detail
    assert checks["hook_docs_path"].ok


def test_build_rig_makes_the_docs_junction_under_the_hook(tmp_path, real_user, monkeypatch):
    made = []
    monkeypatch.setattr(docs_hook, "_make_junction", lambda link, target: made.append((link, target)))
    rig = ov.Rig(tmp_path / "rig", isolation="hook")
    manifest = ov.build_rig(rig, real_user=real_user, repo_mod=test_overnight.REPO_MOD,
                            saves=[real_user / "save games" / "autosave.hoi4"])
    assert made == [(rig.docs / "Paradox Interactive" / "Hearts of Iron IV", rig.user)]
    assert manifest["docs_junction"].endswith("Hearts of Iron IV")


# --- the responder's probe ops and timeline ----------------------------------------------------------


class FakeAck:
    def __init__(self):
        self.ok, self.wall_s, self.game_hours, self.seq = 1, 0.8, 1, 3


class FakeSessionLive:
    def __init__(self):
        self.posts = []

    def post(self, tag, op, args, timeout_s=30.0):
        self.posts.append((tag, op, args))
        return FakeAck()


def test_probe_ops_post_only_harmless_ops_and_mark_the_ack(tmp_path):
    from hoi4_harness import baked
    from hoi4_harness.responder import PROBE_OPS_FILE, TIMELINE_FILE, Responder

    live = FakeSessionLive()
    delivery = baked.Delivery("SOV", live, enabled=True, run_dir=tmp_path)
    delivery.why_not_live = lambda: None
    r = Responder.__new__(Responder)
    r.tag, r.run_dir, r.delivery, r.threaded, r.news = "SOV", tmp_path, delivery, False, None
    r._probe_offset = 0
    import threading
    r._probe_lock = threading.Lock()
    (tmp_path / PROBE_OPS_FILE).write_text(
        json.dumps({"id": "a", "tag": "SOV", "op": "echo"}) + "\n"
        + json.dumps({"id": "b", "tag": "SOV", "op": "front_order"}) + "\n"
        + json.dumps({"id": "c", "tag": "GER", "op": "echo"}) + "\n", encoding="utf-8")
    assert [row["id"] for row in r.probe_ops()] == ["a", "b"]
    assert live.posts == [("SOV", "echo", {})]
    assert r.probe_ops() == []                                                # read once
    rows = [json.loads(x) for x in (tmp_path / TIMELINE_FILE).read_text().splitlines()]
    acks = {row["id"]: row for row in rows if row["kind"] == "probe_ack"}
    assert acks["a"]["ok"] and acks["a"]["wall_s"] == 0.8 and acks["a"]["game_hours"] == 1
    assert not acks["b"]["ok"] and "not a probe op" in acks["b"]["why"]


# --- live_check's pure parts ------------------------------------------------------------------------


@pytest.fixture(scope="module")
def lc():
    spec = importlib.util.spec_from_file_location(
        "live_check_under_test", Path(__file__).resolve().parents[1] / "scripts" / "live_check.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def L(text):
    return ov.parse_line(text)


def test_log_truth_reads_the_newest_lines_of_each_kind(lc):
    lines = [L(x) for x in (
        "[01:00:00][1941.05.01.12]: LLMB|v5|state|date=x|tag=SOV|civ=30|mil=40|mp=900",
        "[01:00:10][1941.05.02.12]: LLMB|v5|state|date=x|tag=SOV|civ=31|mil=41|mp=950",
        "[01:00:10][1941.05.02.12]: LLMB|v5|state|date=x|tag=GER|civ=50|mil=60|mp=500",
        "[01:00:10][1941.05.02.12]: LLMB|v5|army|tag=SOV|divisions=210|delegated=0",
        "[01:00:10][1941.05.02.12]: LLMB|v5|army|tag=GER|divisions=190|delegated=0",
        "[01:00:10][1941.05.02.12]: LLMB|v5|research|tag=SOV|id=infantry_weapons2",
        "[01:00:10][1941.05.02.12]: LLMB|v5|war|tag=SOV|enemy=FIN|divs=3|border=1|surr=0",
        "[01:00:10][1941.05.02.12]: LLMB|v5|div|tag=SOV|state=214|ctl=SOV|own=4|own_weak=0|foe=2|foe_weak=0",
        "[01:00:10][1941.05.02.12]: LLMB|v5|div|tag=SOV|state=215|ctl=SOV|own=4|own_weak=0|foe=0|foe_weak=0",
        "[01:00:10][1941.05.02.13]: LLMB|v5|evt|tag=GER|other=SOV|kind=1|detail=x")]
    t = lc.log_truth(lines, "SOV", "GER")
    assert (t["civ"], t["mil"], t["manpower"], t["divisions"]) == (31, 41, 950, 210)
    assert t["research"] == ["infantry_weapons2"] and t["wars"] == ["FIN"] and t["fronts"] == [214]
    assert t["other_divisions"] == 190 and t["other_factories"] == 110
    assert t["events"][0]["tag"] == "GER" and t["date"] == "1941-05-02"


def test_quiz_scoring_own_sets_bands_and_dates(lc):
    q = lc.Question("own_civ", "", "number", 31)
    assert lc.score(q, {"id": "own_civ", "value": "31"})[0]
    assert not lc.score(q, {"id": "own_civ", "value": "40"})[0]
    q = lc.Question("own_wars", "", "set", ["FIN"])
    assert lc.score(q, {"id": "own_wars", "value": "", "items": ["FIN"]})[0]
    assert not lc.score(q, {"id": "own_wars", "value": "", "items": ["ENG", "USA"]})[0]
    q = lc.Question("foreign_divisions", "", "band", 190, "170-220")
    assert lc.score(q, {"id": "x", "value": "170-220", "low": 170, "high": 220})[0]
    assert not lc.score(q, {"id": "x", "value": "40"})[0]
    assert not lc.score(q, {"id": "x", "value": "190", "low": 190, "high": 190})[0]   # the hidden truth
    q = lc.Question("foreign_factories", "", "band", 110, "???")
    assert lc.score(q, {"id": "x", "value": "hidden"})[0] and not lc.score(q, {"id": "x", "value": "100"})[0]
    q = lc.Question("date", "", "date", "1941-05-03")
    assert lc.score(q, {"id": "date", "value": "1941-05-03"})[0]
    assert lc.score(lc.Question("x", "", "number", None), {"value": "3"})[0] is None


def test_speed_metrics_chain_the_five_legs(lc):
    ctl = L("[01:00:00][1941.05.03.05]: LLMB|v5|ctl|state=214|to=GER|from=SOV|owner=SOV")
    state = L("[01:00:00][1941.05.03.08]: LLMB|v5|state|date=x|tag=SOV|civ=1")
    later = L("[01:00:00][1941.05.03.09]: LLMB|v5|state|date=x|tag=SOV|civ=1")
    arrivals = [lc.Arrival(100.0, ctl), lc.Arrival(130.0, state), lc.Arrival(140.0, later)]
    ident = "ctl|214|SOV|GER"
    timeline = [{"ts": 101.0, "tag": "SOV", "kind": "alerts", "idents": [ident]},
                {"ts": 101.0, "tag": "SOV", "kind": "wake", "idents": [ident]},
                {"ts": 111.0, "tag": "SOV", "kind": "decided"}]
    deliver = [{"ts": 115.0, "tag": "SOV", "channel": "live", "ok": True, "pending": False}]
    probes = [{"ts": 125.0, "tag": "SOV", "ok": True, "requested": 120.0}]
    m = lc.speed_metrics(arrivals, {"SOV": [100.5]}, timeline, deliver, probes, ["SOV"])
    legs = m["legs"]
    assert legs["1_line_to_tree"]["wall_s"]["p50"] == 0.5
    assert legs["1_line_to_alert"]["wall_s"]["p50"] == 1.0
    assert legs["2_alert_to_wake"]["wall_s"]["p50"] == 0.0
    assert legs["3_wake_to_decision"]["wall_s"]["p50"] == 10.0
    assert legs["4_decision_to_ack"]["wall_s"]["p50"] == 4.0
    assert legs["4_probe_request_to_ack"]["wall_s"]["p50"] == 5.0
    assert legs["5_probe_ack_to_state_line"]["wall_s"]["p50"] == 5.0
    assert legs["5_ack_to_state_line"]["wall_s"]["p50"] == 15.0
    assert legs["loop_line_to_ack"]["game_hours"]["p50"] == 0 and m["loop_within_1_game_hour"] is True


def test_pages_and_live_none_and_p1_gate(lc, tmp_path, real_user):
    tree = tmp_path / "tree"
    (tree / "fronts").mkdir(parents=True)
    (tree / "fronts" / "GER.md").write_text("# front\nlive 3 states\n", encoding="utf-8")
    (tree / "navy.md").write_text("", encoding="utf-8")
    assert lc.page_present(tree, "fronts/INDEX.md")[0]
    assert not lc.page_present(tree, "navy.md")[0] and not lc.page_present(tree, "air.md")[0]
    assert lc.live_none({"a.md": "fronts: live none", "b.md": "live 3"}) == ["a.md"]
    rig = hook_rig(tmp_path, real_user, p1=None)
    assert "no P1 PASS" in lc.p1_hook_pass(rig)
    ov.record_probe(rig, ov.ProbeResult("P1", "PASS", "x", evidence={"isolation": "install-json"}))
    assert "not under --isolation hook" in lc.p1_hook_pass(rig)
    ov.record_probe(rig, ov.ProbeResult("P1", "PASS", "x", evidence={"isolation": "hook"}))
    assert lc.p1_hook_pass(rig) is None
