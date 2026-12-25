"""scripts/overnight.py against a fake machine: a fake hoi4.exe that writes a rig game.log, a fake
process table, a fake idle clock. No test launches HOI4 or reads the real user folder."""

import datetime as dt
import importlib.util
import json
import sys
import time
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "overnight.py"
REPO_MOD = Path(__file__).resolve().parents[1] / "mod"
spec = importlib.util.spec_from_file_location("overnight_under_test", SCRIPT)
ov = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = ov
spec.loader.exec_module(ov)

SAVE_TEXT = 'HOI4txt\nplayer="GER"\nideology=fascism\ndate="1941.5.1.12"\nversion="1.20"\n'


def stamp(hours: int) -> str:
    """The [y.mm.dd.hh] stamp for game hours since 0.1.1 (365-day years)."""
    days, hour = divmod(hours, 24)
    year, doy = divmod(days, 365)
    month = max(m for m in range(1, 13) if ov._DAYS_BEFORE[m - 1] <= doy)
    return f"{year}.{month:02d}.{doy - ov._DAYS_BEFORE[month - 1] + 1:02d}.{hour:02d}"


def test_stamp_helper_round_trips():
    for date in ((1941, 5, 1, 12), (1936, 1, 1, 0), (1936, 12, 31, 23)):
        assert ov.parse_line(f"[01:00:00][{stamp(ov.game_hours(*date))}]: x").game == date


class FakeGame:
    """What a launched hoi4.exe does to its user folder's game.log, tick by tick."""

    def __init__(self, *, start=(1941, 5, 1, 12), tags=("GER",), ai="0", hours_per_tick=0,
                 boot=True, write_real_log: Path | None = None, change_real: Path | None = None):
        self.hours = ov.game_hours(*start)
        self.tags, self.ai, self.step, self.boot = tags, ai, hours_per_tick, boot
        self.write_real_log, self.change_real = write_real_log, change_real
        self.ticks = 0

    def tick(self, log: Path, wall: int) -> None:
        log.parent.mkdir(parents=True, exist_ok=True)
        rows = []
        clock = time.strftime("%H:%M:%S", time.gmtime(wall))
        if self.ticks == 0 and self.boot:
            for tag in self.tags:
                rows.append(f"[{clock}][{stamp(self.hours)}]: LLMB|v5|boot|tag={tag}|start= x")
                rows.append(f"[{clock}][{stamp(self.hours)}]: LLMB|v5|state|date=x|tag={tag}|ai={self.ai}")
        elif self.step:
            self.hours += self.step
            for tag in self.tags:
                rows.append(f"[{clock}][{stamp(self.hours)}]: LLMB|v5|state|date=x|tag={tag}|ai={self.ai}")
        self.ticks += 1
        with log.open("a", encoding="utf-8") as handle:
            handle.write("".join(r + "\n" for r in rows))
        if self.write_real_log is not None:
            self.write_real_log.write_text(f"touched {self.ticks}", encoding="utf-8")
        if self.change_real is not None:
            self.change_real.write_bytes(b"master_volume=1.000000\n")


class FakeOps:
    def __init__(self, real_user: Path, game: FakeGame | None = None, *, idle=10_000.0, audio=None,
                 start_wall=3600, raise_after: float | None = None):
        self.real_user, self.game, self.idle, self.audio = real_user, game, idle, audio
        self.t, self.wall_base = 0.0, start_wall
        self.procs: dict[int, str] = {}
        self.cmd: dict[int, str] = {}
        self.killed: list[int] = []
        self.launches: list[list[str]] = []
        self.next_pid = 5000
        self.log_path: Path | None = None
        self.raise_after = raise_after
        self.unreadable: set[int] = set()       # PIDs whose process list cannot be read (tasklist fails)

    # time
    def clock(self):
        return self.t

    def wall(self):
        return time.time()

    def now(self):
        return dt.datetime(2026, 12, 17, 1, 0) + dt.timedelta(seconds=self.t)

    def sleep(self, seconds):
        self.t += seconds
        if self.raise_after is not None and self.t > self.raise_after and self.procs:
            raise RuntimeError("the fake game fell over midway")
        if self.game and self.log_path and any(img == "hoi4.exe" for img in self.procs.values()):
            self.game.tick(self.log_path, int(self.wall_base + self.t))

    # processes
    def _spawn(self, image, cmd=""):
        self.next_pid += 1
        self.procs[self.next_pid] = image
        self.cmd[self.next_pid] = cmd
        return self.next_pid

    def launch(self, user_dir, extra):
        from hoi4_harness import native

        args = native.isolated_args(user_dir, extra, real_user_dirs=[self.real_user])
        self.launches.append(args)
        self.log_path = Path(user_dir) / "logs" / "game.log"
        return self._spawn("hoi4.exe", '"hoi4.exe" ' + " ".join(args))

    def launch_real(self, extra):
        self.launches.append(["REAL", *extra])
        self.log_path = self.real_user / "logs" / "game.log"
        return self._spawn("hoi4.exe", '"hoi4.exe" ' + " ".join(extra))

    def image_of(self, pid):
        return None if pid in self.unreadable else self.procs.get(pid)

    def exited(self, pid):
        return None if pid in self.unreadable else pid not in self.procs

    def kill(self, pid, tree=False):
        self.killed.append(pid)
        self.procs.pop(pid, None)
        return True

    def game_processes(self):
        return [(pid, self.cmd[pid]) for pid, img in self.procs.items() if img == "hoi4.exe"]

    def running_images(self, names):
        return {n for n in names if any(img.lower() == n.lower() for img in self.procs.values())}

    def idle_seconds(self):
        return self.idle

    def private_gb(self, pid):
        return 6.0 + self.t / 3600

    def audio_sessions(self):
        return self.audio

    def disk_free_gb(self, path):
        return 100.0

    def claude_check(self, **kw):
        self.claude_kw = kw
        return True, "fake"

    def start_child(self, argv, env, cwd, log):
        return self._spawn("python.exe")

    def windows_of(self, pid):
        return []

    def capture(self, hwnd, pids):
        raise AssertionError("no capture in tests")


@pytest.fixture
def real_user(tmp_path):
    real = tmp_path / "Documents" / "Hearts of Iron IV"
    (real / "logs").mkdir(parents=True)
    (real / "save games").mkdir()
    (real / "logs" / "game.log").write_text("the person's own log\n", encoding="utf-8")
    (real / "dlc_load.json").write_text('{"enabled_mods": ["mod/ugc_1.mod"]}', encoding="utf-8")
    (real / "settings.txt").write_bytes(
        b'graphics={\r\n\tsize={ x=1536 y=864 }\r\n\tfullScreen=yes\r\n}\r\nmaster_volume=0.500000\r\n'
        b'autosave="MONTHLY"\r\nsave_as_binary=yes\r\n')
    (real / "pdx_settings.txt").write_text(
        '"Graphics"={\n\t"display_mode"={\n\t\tvalue="borderless_fullscreen"\n\t}\n'
        '\t"renderer"={\n\t\tvalue="opengl"\n\t}\n}\n', encoding="utf-8")
    (real / "launcher-v2.sqlite").write_bytes(b"SQLite format 3\x00" + bytes(64))
    (real / "save games" / "autosave.hoi4").write_text(SAVE_TEXT, encoding="utf-8")
    return real


def snapshot(root: Path) -> dict:
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()}


def ready_rig(tmp_path, real_user, *, p1: str | None = "PASS") -> "ov.Rig":
    """A built rig. ``p1`` is the recorded P1 verdict: every probe after P1 refuses to launch
    without a P1 PASS, so the default records one; None records nothing."""
    rig = ov.Rig(tmp_path / "rig")
    ov.RealFilesGuard(real_user, rig).snapshot()
    ov.build_rig(rig, real_user=real_user, repo_mod=REPO_MOD,
                 saves=[real_user / "save games" / "autosave.hoi4"])
    if p1 is not None:
        ov.record_probe(rig, ov.ProbeResult("P1", p1, "recorded by the test"))
    return rig


# --- building the rig -------------------------------------------------------------------------------

def test_build_rig_writes_only_inside_the_rig_and_mutes(tmp_path, real_user):
    before = snapshot(real_user)
    rig = ready_rig(tmp_path, real_user)
    assert snapshot(real_user) == before
    settings = (rig.user / "settings.txt").read_bytes().decode()
    assert "master_volume=0.000000" in settings and 'autosave="DAILY"' in settings
    assert "save_as_binary=no" in settings and "\tfullScreen=no" in settings
    assert "size={ x=1536 y=864 }" in settings                              # the person's graphics kept
    assert ov.volume_is_zero(settings)
    pdx = (rig.user / "pdx_settings.txt").read_text()
    assert 'value="dx11"' in pdx and 'value="windowed"' in pdx
    assert json.loads((rig.user / "dlc_load.json").read_text())["enabled_mods"] == ["mod/llm_bridge.mod"]
    assert json.loads((rig.user / "continue_game.json").read_text())["filename"] == "autosave.hoi4"
    assert ov.mod_matches(REPO_MOD, rig.user / "mod" / "llm_bridge") == []
    manifest = json.loads((rig.root / "rig.json").read_text())
    assert manifest["start_date"] == [1941, 5, 1, 12] and "GER" not in json.dumps(manifest)


def test_build_rig_refuses_ironman_binary_and_the_persons_folder(tmp_path, real_user):
    iron = tmp_path / "iron.hoi4"
    iron.write_text(SAVE_TEXT + "ironman=yes\n", encoding="utf-8")
    binary = tmp_path / "bin.hoi4"
    binary.write_bytes(b"HOI4bin\x00\x01")
    rig = ov.Rig(tmp_path / "rig")
    for save, why in ((iron, "ironman"), (binary, "not a text save")):
        with pytest.raises(ValueError, match=why):
            ov.build_rig(rig, real_user=real_user, repo_mod=REPO_MOD, saves=[save])
    with pytest.raises(ValueError, match="never writes"):
        ov.build_rig(ov.Rig(tmp_path / "rig", user_override=real_user), real_user=real_user,
                     repo_mod=REPO_MOD, saves=[real_user / "save games" / "autosave.hoi4"])


def test_settings_edits_keep_everything_else():
    text = "a=1\r\nmaster_volume=0.700000\r\n\tmaster_volume=9\r\n"
    out = ov.set_key(text, "master_volume", "0.000000")
    assert out == "a=1\r\nmaster_volume=0.000000\r\n\tmaster_volume=9\r\n"
    assert ov.set_key("a=1", "nosound", "yes") == "a=1\nnosound=yes\n"
    assert ov.get_key('autosave="DAILY"\n', "autosave") == "DAILY"
    assert not ov.volume_is_zero("master_volume=0.1") and not ov.volume_is_zero(None)


# --- preflight ---------------------------------------------------------------------------------------

def test_preflight_passes_on_an_idle_clean_machine_and_snapshots(tmp_path, real_user):
    rig = ov.Rig(tmp_path / "rig")
    checks = ov.preflight(rig, FakeOps(real_user), real_user=real_user, spend_cap_usd=5.0, log=lambda _: None)
    assert all(c.ok for c in checks), [c for c in checks if not c.ok]
    assert (rig.phase0 / "real-copies" / "launcher-v2.sqlite").is_file()


def test_preflight_fails_with_a_running_game_a_busy_person_or_a_modded_playset(tmp_path, real_user):
    ops = FakeOps(real_user, idle=5.0)
    ops._spawn("hoi4.exe")
    (real_user / "dlc_load.json").write_text('{"enabled_mods": ["mod/llm_bridge.mod"]}', encoding="utf-8")
    until = ops.now() + dt.timedelta(minutes=3)
    checks = {c.name: c for c in ov.preflight(ov.Rig(tmp_path / "rig"), ops, real_user=real_user,
                                              idle_until=until, log=lambda _: None)}
    assert not checks["no_game_or_launcher"].ok
    assert not checks["person_idle"].ok and ops.t >= 180          # it waited, then gave up
    assert not checks["real_playset_not_modded"].ok
    assert not checks["spend_cap_given"].ok
    assert ops.killed == []                                       # a running game is never killed


# --- probes ------------------------------------------------------------------------------------------

def run(rig, ops, name, real_user, **kw):
    return ov.run_probe(name, rig, ops, real_user=real_user, cap_s=kw.pop("cap_s", 120), poll_s=5,
                        log=lambda _: None, **kw)


def test_p1_passes_when_the_rig_log_appears_and_kills_only_its_own_pid(tmp_path, real_user):
    rig = ready_rig(tmp_path, real_user)
    ops = FakeOps(real_user, FakeGame())
    other = ops._spawn("hoi4.exe", '"hoi4.exe" -debug_mode')          # someone else's: never touched
    ops.idle = 10_000
    ops.procs.pop(other)                                             # (a running hoi4 blocks the probe)
    result = run(rig, ops, "p1", real_user)
    assert result.result == "PASS", result.reason
    assert ops.launches[0][2] == f"-userdir={rig.user.as_posix()}"
    assert ops.killed == [5002] and not ops.procs
    assert result.evidence["real_files"]["unchanged"]
    options = json.loads(rig.options.read_text())
    assert options["P1"]["result"] == "PASS"


def test_p1_fails_when_the_real_log_is_written(tmp_path, real_user):
    rig = ready_rig(tmp_path, real_user)
    ops = FakeOps(real_user, FakeGame(write_real_log=real_user / "logs" / "game.log"))
    assert run(rig, ops, "p1", real_user).result == "FAIL"


def test_a_probe_that_changes_the_real_playset_fails_and_the_file_is_put_back(tmp_path, real_user):
    rig = ready_rig(tmp_path, real_user)
    original = (real_user / "settings.txt").read_bytes()
    ops = FakeOps(real_user, FakeGame(change_real=real_user / "settings.txt"))
    result = run(rig, ops, "p1", real_user)
    assert result.result == "FAIL" and "real playset changed" in result.reason
    assert (real_user / "settings.txt").read_bytes() == original


def test_probes_refuse_when_the_person_is_active_or_a_game_runs(tmp_path, real_user):
    rig = ready_rig(tmp_path, real_user)
    ops = FakeOps(real_user, FakeGame(), idle=30.0)
    assert "not idle" in run(rig, ops, "p1", real_user).reason and not ops.launches
    ops.idle = 10_000
    ops._spawn("hoi4.exe")
    assert "already running" in run(rig, ops, "p1", real_user).reason and not ops.launches


def test_p2_passes_on_a_boot_line_at_the_saves_date_and_fails_on_another(tmp_path, real_user):
    rig = ready_rig(tmp_path, real_user)
    ops = FakeOps(real_user, FakeGame(start=(1941, 5, 1, 13)))
    result = run(rig, ops, "p2", real_user)
    assert result.result == "PASS" and result.evidence["save_date"] == "1941.5.1"
    assert "-continuelastsave" in ops.launches[0]
    rig.game_log.unlink()
    ops = FakeOps(real_user, FakeGame(start=(1936, 1, 1, 0)))
    assert run(rig, ops, "p2", real_user).result == "FAIL"


def test_p3_reads_ai_for_the_saves_player_without_printing_it(tmp_path, real_user):
    rig = ready_rig(tmp_path, real_user)
    result = run(rig, FakeOps(real_user, FakeGame(ai="1")), "p3", real_user)
    assert result.result == "PASS" and "GER" not in json.dumps(result.to_json())
    rig.game_log.unlink()
    human_ai = run(rig, FakeOps(real_user, FakeGame(ai="0")), "p3", real_user, variant="human_ai")
    assert human_ai.result == "FAIL"
    rig.game_log.unlink()
    silent = run(rig, FakeOps(real_user, FakeGame(boot=False)), "p3", real_user, cap_s=60)
    assert silent.result == "INCONCLUSIVE"
    assert {"P3-hands_off", "P3-human_ai"} <= set(
        json.loads(rig.options.read_text()))


def test_p4_measures_game_hours_per_second(tmp_path, real_user):
    rig = ready_rig(tmp_path, real_user)
    result = run(rig, FakeOps(real_user, FakeGame(hours_per_tick=10)), "p4", real_user, cap_s=600)
    assert result.result == "PASS"
    assert result.evidence["game_hours_per_second"] == pytest.approx(2.0)      # 10 h per 5 s tick
    rig.game_log.unlink()
    assert run(rig, FakeOps(real_user, FakeGame()), "p4", real_user, cap_s=60).result == "FAIL"


def test_p5_wants_sov_on_1936_1_1(tmp_path, real_user):
    rig = ready_rig(tmp_path, real_user)
    ops = FakeOps(real_user, FakeGame(start=(1936, 1, 1, 0), tags=("SOV",)))
    assert run(rig, ops, "p5", real_user).result == "PASS"
    assert "-start_tag=SOV" in ops.launches[0] and "-continuelastsave" not in ops.launches[0]


def test_p6_passes_only_when_the_game_holds_no_audio_session(tmp_path, real_user):
    rig = ready_rig(tmp_path, real_user)
    ok = run(rig, FakeOps(real_user, FakeGame(), audio=[{"pid": 1, "state": 1}]), "p6", real_user)
    assert ok.result == "PASS"
    assert "nosound" not in (rig.user / "settings.txt").read_text()            # the probe's own edit undone
    rig.game_log.unlink()
    ops = FakeOps(real_user, FakeGame())
    ops.audio = [{"pid": 5001, "state": 1, "volume": 1.0, "muted": False}]
    assert run(rig, ops, "p6", real_user).result == "FAIL"
    rig.game_log.unlink()
    assert run(rig, FakeOps(real_user, FakeGame(), audio=None), "p6", real_user).result == "INCONCLUSIVE"


def test_p7_is_skipped_without_track_4s_script(tmp_path, real_user):
    rig = ready_rig(tmp_path, real_user)
    ops = FakeOps(real_user, FakeGame())
    result = run(rig, ops, "p7", real_user, p7_script=tmp_path / "missing.py")
    assert result.result == "SKIP" and not ops.launches


def test_a_probe_without_a_phase0_snapshot_refuses(tmp_path, real_user):
    rig = ov.Rig(tmp_path / "rig")
    assert "preflight" in run(rig, FakeOps(real_user, FakeGame()), "p1", real_user).reason


def test_best_launch_args_stop_without_p2_or_p4():
    p = {"result": "PASS"}
    assert ov.best_launch_args({"P1": p})[0] is None
    assert ov.best_launch_args({"P2": {**p, "args": ["-continuelastsave"]}})[0] is None
    args, why = ov.best_launch_args({
        "P2": {**p, "args": ["-continuelastsave"]},
        "P4-continuelastsave-start_speed=5": {**p, "args": ["-continuelastsave", "-start_speed=5"]},
        "P3-continuelastsave-hands_off": {**p, "args": ["-continuelastsave", "-hands_off"]},
        "P6-continuelastsave-nosound": {**p, "args": ["-continuelastsave", "-nosound"]}})
    assert args == ["-continuelastsave", "-start_speed=5", "-hands_off", "-nosound"] and why == "ok"


# --- measurements ---------------------------------------------------------------------------------

def lines_of(*rows):
    return [ov.parse_line(r) for r in rows]


def test_baseline_metrics_gap_speed_and_errors():
    h = ov.game_hours(1941, 5, 1, 0)
    rows = lines_of(f"[01:00:00][{stamp(h)}]: LLMB|v5|boot|tag=SOV|start=x",
                    f"[01:00:00][{stamp(h)}]: LLMB|v5|state|tag=SOV",
                    f"[01:00:10][{stamp(h + 24)}]: LLMB|v5|state|tag=SOV",
                    f"[01:00:30][{stamp(h + 72)}]: LLMB|v5|state|tag=SOV")
    metrics = ov.baseline_metrics(rows, "x llmb_bad\nother\nllm_bridge oops\n")
    assert metrics["boot_tags"] == ["SOV"] and metrics["state_gap_days"]["SOV"] == 2
    assert metrics["seconds_per_game_day"] == 10.0 and metrics["llmb_errors"] == 2
    ok, why = ov.baseline_verdict(metrics, ["SOV", "GER"])
    assert not ok and any("GER" in w for w in why) and any("gap 2" in w for w in why)
    assert ov.hourly_cost_ok({"seconds_per_game_day": 10.0, "memory_gb_per_hour": 0.2},
                             {"seconds_per_game_day": 11.4, "memory_gb_per_hour": 0.6})[0]
    assert not ov.hourly_cost_ok({"seconds_per_game_day": 10.0}, {"seconds_per_game_day": 11.6})[0]


def test_chat_latency_pairs_and_global_wakes():
    rows = [{"id": 1, "ts": 100, "from": "person", "to": "SOV", "text": "[rig] status?"},
            {"id": 2, "ts": 112, "from": "SOV", "to": "person", "text": "Holding the line."},
            {"id": 3, "ts": 200, "from": "person", "to": "SOV", "text": "[rig] status?"},
            {"id": 4, "ts": 230, "from": "SOV", "to": "person", "text": "Fine."},
            {"id": 5, "ts": 300, "from": "SOV", "to": "global", "text": "[rig] quiet night"},
            {"id": 6, "ts": 310, "from": "GER", "to": "global", "text": "Agreed."},
            {"id": 7, "ts": 400, "from": "SOV", "to": "GER", "text": "[rig] border?", "date": "1941.5.2"},
            {"id": 8, "ts": 420, "from": "GER", "to": "SOV", "text": "Quiet.", "date": "1941.5.2"},
            {"id": 9, "ts": 430, "from": "SOV", "to": "GER", "text": "Good.", "date": "1941.5.2"},
            {"id": 10, "ts": 440, "from": "GER", "to": "SOV", "text": "Yes.", "date": "1941.5.2"},
            {"id": 11, "ts": 450, "from": "SOV", "to": "GER", "text": "Ok.", "date": "1941.5.3"}]
    s5 = ov.reply_latencies(rows, asker="person", to="SOV")
    assert s5["asks"] == 2 and s5["median_s"] == 21 and s5["misses"] == 0
    dm = ov.reply_latencies(rows, asker="SOV", to="GER", window_s=60)
    assert dm["replies"] == 1 and dm["median_s"] == 20
    assert ov.pair_exchange_max(rows, ["SOV", "GER"]) == 4
    assert ov.global_wakes(rows, ["SOV", "GER"]) == 1
    assert ov.percentile([1, 2, 3, 4], 0.5) == 2.5 and ov.percentile([], 0.5) is None


def test_reflex_lags_count_game_hours_from_the_trigger_to_the_plan_line():
    h = ov.game_hours(1941, 6, 1, 0)
    rows = lines_of(f"[01:00:00][{stamp(h)}]: LLMB|v5|ctl|state=64|by=GER",
                    f"[01:00:01][{stamp(h + 1)}]: LLMB|v5|plan|tag=SOV|rule=retake",
                    f"[01:00:02][{stamp(h + 5)}]: LLMB|v5|ctl|state=64|by=GER",
                    f"[01:00:03][{stamp(h + 5)}]: LLMB|v5|plan|tag=SOV|rule=retake")
    lags = ov.reflex_lags(rows, rule="retake", tag="SOV",
                          trigger=lambda line: line.body.startswith("LLMB|v5|ctl|")
                          and line.field("state") == "64")
    assert lags == [1, 0]


def test_log_tail_reads_only_new_whole_lines_and_survives_a_restart(tmp_path):
    log = tmp_path / "game.log"
    log.write_text("[01:00:00][1941.05.01.12]: a\n[01:00:01][1941.05.01.13]: b", encoding="utf-8")
    tail = ov.LogTail(log)
    assert [line.body for line in tail.read()] == ["a"]
    with log.open("a", encoding="utf-8") as handle:
        handle.write("\n")
    assert [line.body for line in tail.read()] == ["b"]
    log.write_text("[02:00:00][1941.05.02.00]: c\n", encoding="utf-8")     # the game restarted
    assert [line.body for line in tail.read()] == ["c"]


# --- the whole night: teardown always runs -------------------------------------------------------------

@pytest.fixture
def no_keep_awake(monkeypatch):
    from hoi4_harness import keepawake

    monkeypatch.setattr(keepawake, "_windows_setter", lambda flags: 1)


def night_args(*extra):
    """A ``run`` under -userdir isolation: the fake machine has no game install to swap (the
    install-json swap has its own tests, against a fake install, in test_overnight_install_swap.py)."""
    return ov.build_parser().parse_args(["run", "--skip-probes", "--no-claude-check", "--spend-cap-usd", "5",
                                         "--baseline-minutes", "1", "--isolation", "userdir", *extra])


def passing_options(rig):
    p = {"result": "PASS", "reason": "", "seconds": 1}
    ov._write_json(rig.options, {
        "P1": {**p, "args": []}, "P2": {**p, "args": ["-continuelastsave"]},
        "P4-continuelastsave-start_speed=5": {**p, "args": ["-continuelastsave", "-start_speed=5"]}})


def test_teardown_runs_when_the_game_raises_midway_and_restores_the_playset(tmp_path, real_user,
                                                                            no_keep_awake):
    rig = ov.Rig(tmp_path / "rig")
    passing_options(rig)
    original = (real_user / "settings.txt").read_bytes()
    ops = FakeOps(real_user, FakeGame(hours_per_tick=24, change_real=real_user / "settings.txt"),
                  raise_after=30)
    logs: list[str] = []
    code = ov.run_night(rig, ops, night_args(), real_user=real_user, log=logs.append)
    assert code == 1
    assert ops.killed and not any(img == "hoi4.exe" for img in ops.procs.values())
    assert (real_user / "settings.txt").read_bytes() == original           # put back from Phase 0
    report = (rig.root / "report.md").read_text(encoding="utf-8")
    assert "the fake game fell over midway" in report
    assert "playset CHANGED ['settings.txt']" in report and "HOI4 closed" in report
    assert "GER" not in report


def test_ctrl_c_still_tears_down(tmp_path, real_user, no_keep_awake):
    rig = ov.Rig(tmp_path / "rig")
    passing_options(rig)
    ops = FakeOps(real_user, FakeGame(hours_per_tick=24))

    def interrupt(seconds):
        ops.t += seconds
        if ops.procs:
            raise KeyboardInterrupt

    ops.sleep = interrupt
    assert ov.run_night(rig, ops, night_args(), real_user=real_user, log=lambda _: None) == 130
    assert ops.killed and "Ctrl+C" in (rig.root / "report.md").read_text()
    assert "playset untouched" in (rig.root / "report.md").read_text()


def test_a_night_that_cannot_be_unattended_stops_before_launching(tmp_path, real_user, no_keep_awake):
    rig = ov.Rig(tmp_path / "rig")
    ov._write_json(rig.options, {"P1": {"result": "PASS", "reason": "", "args": []}})
    ops = FakeOps(real_user, FakeGame())
    assert ov.run_night(rig, ops, night_args(), real_user=real_user, log=lambda _: None) == 2
    assert not ops.launches and "P2" in (rig.root / "report.md").read_text()


def test_a_baseline_night_measures_and_scores_with_no_responders(tmp_path, real_user, no_keep_awake):
    rig = ov.Rig(tmp_path / "rig")
    passing_options(rig)
    ops = FakeOps(real_user, FakeGame(hours_per_tick=24, tags=("SOV", "GER"), ai="1"))
    until = (ops.now() + dt.timedelta(minutes=3)).strftime("%H:%M")
    code = ov.run_night(rig, ops, night_args("--until", until, "--relaunch-at", "23:59"),
                        real_user=real_user, log=lambda _: None)
    assert code == 0
    report = (rig.root / "report.md").read_text()
    assert '"boot_tags": [' in report and "volume 0 verified" in report and "playset untouched" in report
    assert "| S5 | SKIP |" in report and "| S2 | SKIP |" in report


# --- the command line ----------------------------------------------------------------------------------

def test_cli_probe_prints_json_and_hashes_is_read_only(tmp_path, real_user, capsys):
    rig = ready_rig(tmp_path, real_user)
    before = snapshot(real_user)
    lines: list[str] = []
    base = ["--rig", str(rig.root), "--real-user-dir", str(real_user)]
    assert ov.main([*base, "hashes"], out=lines.append) == 0
    assert set(json.loads(lines[-1])) == set(ov.REAL_TRACKED)
    lines.clear()
    code = ov.main(["--rig", str(rig.root), "--real-user-dir", str(real_user), "probe", "p1", "--cap", "60",
                    "--isolation", "userdir"],
                   ops=FakeOps(real_user, FakeGame()), out=lines.append)
    assert code == 0 and json.loads(lines[-1])["result"] == "PASS"
    assert snapshot(real_user) == before


def test_cli_teardown_alone_kills_the_recorded_pids_and_writes_a_report(tmp_path, real_user):
    rig = ready_rig(tmp_path, real_user)
    ops = FakeOps(real_user)
    pid = ops._spawn("hoi4.exe")
    stranger = ops._spawn("hoi4.exe")
    ov.PidBook(rig.pids).add(pid, "game", "hoi4.exe")
    assert ov.main(["--rig", str(rig.root), "--real-user-dir", str(real_user), "teardown"],
                   ops=ops, out=lambda _: None) == 0
    assert ops.killed == [pid] and stranger in ops.procs
    assert "HOI4 closed" in (rig.root / "report.md").read_text()


def test_teardown_restores_the_fallback_with_the_recorded_backup_only(tmp_path, real_user):
    rig = ready_rig(tmp_path, real_user)
    rig.write_state(fallback_backup="20261217-010203")
    calls = []
    down = ov.teardown(rig, FakeOps(real_user), real_user=real_user, log=lambda _: None,
                       live_setup_restore=lambda name: calls.append(name) or 0)
    assert calls == ["20261217-010203"] and down["fallback_restore"]["exit"] == 0


def test_each_preflight_takes_a_fresh_snapshot_unless_a_launch_was_never_verified(tmp_path, real_user):
    rig = ov.Rig(tmp_path / "rig")
    quiet = dict(real_user=real_user, check_claude=False, spend_cap_usd=1.0, log=lambda _: None)
    ov.preflight(rig, FakeOps(real_user), **quiet)
    (real_user / "settings.txt").write_bytes(b"the person changed it between nights\n")
    checks = ov.preflight(rig, FakeOps(real_user), **quiet)            # nothing launched: retaken
    assert all(c.ok for c in checks)
    assert ov.RealFilesGuard(real_user, rig).hashes()["settings.txt"] == ov.sha256(real_user / "settings.txt")
    rig.write_state(launched_since_snapshot=True)                        # a launch, then no teardown
    (real_user / "settings.txt").write_bytes(b"changed by an unclean night\n")
    bad = {c.name: c for c in ov.preflight(rig, FakeOps(real_user), **quiet)}["real_files_snapshot"]
    assert not bad.ok and "teardown" in bad.detail                       # refused, old snapshot kept
    ov.teardown(rig, FakeOps(real_user), real_user=real_user, log=lambda _: None)
    assert (real_user / "settings.txt").read_bytes() == b"the person changed it between nights\n"
    assert rig.read_state()["clean_teardown"] is True and not rig.read_state()["launched_since_snapshot"]
    assert all(c.ok for c in ov.preflight(rig, FakeOps(real_user), **quiet))


# --- review fixes: the main menu's 1936 lines are not progress ----------------------------------------

class MenuThenGame(FakeGame):
    """Real HOI4: the main menu writes history lines stamped 1936.01.01.12, then the save loads at
    its own date. ``hours_per_tick`` 0 is a paused game."""

    def tick(self, log: Path, wall: int) -> None:
        if self.ticks == 0:
            log.parent.mkdir(parents=True, exist_ok=True)
            clock = time.strftime("%H:%M:%S", time.gmtime(wall))
            with log.open("a", encoding="utf-8") as handle:
                handle.write(f"[{clock}][no_game_date]: 4497 defines loaded\n"
                             f"[{clock}][1936.01.01.12]: Executing History from 2.1.1.1 to 1936.1.1.12\n")
            self.ticks = -1                       # the next tick is the boot, as FakeGame writes it
            return
        if self.ticks == -1:
            self.ticks = 0
        super().tick(log, wall)


def test_p4_fails_a_paused_game_whose_log_starts_with_the_main_menus_1936_lines(tmp_path, real_user):
    rig = ready_rig(tmp_path, real_user)
    result = run(rig, FakeOps(real_user, MenuThenGame()), "p4", real_user, cap_s=60)
    assert result.result == "FAIL", result.reason
    assert result.evidence["lines_before_load"] == 1


def test_p4_measures_from_the_boot_line_not_the_menu(tmp_path, real_user):
    rig = ready_rig(tmp_path, real_user)
    result = run(rig, FakeOps(real_user, MenuThenGame(hours_per_tick=10)), "p4", real_user, cap_s=600)
    assert result.result == "PASS"
    assert result.evidence["from"] == "1941.5.1.12"
    assert result.evidence["game_hours_per_second"] == pytest.approx(2.0)


def test_baseline_speed_ignores_the_main_menus_1936_lines():
    h = ov.game_hours(1941, 5, 1, 12)
    rows = ["[01:00:00][1936.01.01.12]: Executing History from 2.1.1.1 to 1936.1.1.12",
            f"[01:00:05][{stamp(h)}]: LLMB|v5|boot|tag=GER|start=x"]
    rows += [f"[{1 + (5 + 180 * i) // 3600:02d}:{(5 + 180 * i) // 60 % 60:02d}:{(5 + 180 * i) % 60:02d}]"
             f"[{stamp(h + 24 * i)}]: LLMB|v5|state|tag=GER" for i in range(10)]
    metrics = ov.baseline_metrics(lines_of(*rows))
    assert metrics["seconds_per_game_day"] == 180.0
    assert metrics["boot_tags"] == ["GER"]


# --- review fixes: the real-playset fallback only on a recorded P1 FAIL, and only when allowed ------------

def _no_prepare(monkeypatch):
    calls: list[str] = []
    monkeypatch.setattr(ov, "fallback_prepare", lambda *a, **k: calls.append("PREPARE") or "x")
    return calls


def test_a_refused_p1_stops_the_night_instead_of_using_the_persons_folder(tmp_path, real_user, no_keep_awake,
                                                                         monkeypatch):
    calls = _no_prepare(monkeypatch)
    rig = ov.Rig(tmp_path / "rig")
    ops = FakeOps(real_user, FakeGame())
    seq = iter([10_000.0] + [30.0] * 1000)              # idle at preflight, then the mouse moves
    ops.idle_seconds = lambda: next(seq)
    args = ov.build_parser().parse_args(["run", "--no-claude-check", "--spend-cap-usd", "5", "--isolation",
                                         "userdir", "--probes", "p1", "--baseline-minutes", "1",
                                         "--allow-fallback"])
    assert ov.run_night(rig, ops, args, real_user=real_user, log=lambda _: None) == 2
    assert calls == [] and not any(a[0] == "REAL" for a in ops.launches)
    assert "no PASS and no FAIL" in (rig.root / "report.md").read_text()


def test_skip_probes_with_no_recorded_p1_stops(tmp_path, real_user, no_keep_awake, monkeypatch):
    calls = _no_prepare(monkeypatch)
    rig = ov.Rig(tmp_path / "rig")
    ops = FakeOps(real_user, FakeGame())
    code = ov.run_night(rig, ops, night_args("--allow-fallback"), real_user=real_user, log=lambda _: None)
    assert code == 2
    assert calls == [] and not ops.launches


@pytest.mark.parametrize("p1", ["ERROR", "INCONCLUSIVE", "SKIP"])
def test_a_p1_that_did_not_fail_never_enters_the_fallback(tmp_path, real_user, no_keep_awake, monkeypatch,
                                                          p1):
    calls = _no_prepare(monkeypatch)
    rig = ov.Rig(tmp_path / "rig")
    ov._write_json(rig.options, {"P1": {"result": p1, "reason": "", "args": []}})
    assert ov.run_night(rig, FakeOps(real_user, FakeGame()), night_args("--allow-fallback"),
                        real_user=real_user, log=lambda _: None) == 2
    assert calls == []


def test_a_p1_fail_enters_the_fallback_only_with_allow_fallback(tmp_path, real_user, no_keep_awake,
                                                                monkeypatch):
    calls = _no_prepare(monkeypatch)
    rig = ov.Rig(tmp_path / "rig")
    ov._write_json(rig.options, {"P1": {"result": "FAIL", "reason": "", "args": []}})
    assert ov.run_night(rig, FakeOps(real_user, FakeGame()), night_args(),
                        real_user=real_user, log=lambda _: None) == 2
    assert calls == [] and "--allow-fallback" in (rig.root / "report.md").read_text()
    ov.run_night(rig, FakeOps(real_user, FakeGame()), night_args("--allow-fallback"),
                 real_user=real_user, log=lambda _: None)
    assert calls == ["PREPARE"]


def test_a_failed_screenshot_is_recorded_and_reported_not_dropped(tmp_path, real_user):
    rig = ready_rig(tmp_path, real_user)
    ops = FakeOps(real_user, FakeGame())
    ops.windows_of = lambda pid: [0x1234]
    night = ov.Night(rig, ops, night_args(), ["-continuelastsave"], log=lambda _: None)
    night.launch()
    assert night.screenshot() is None
    assert len(night.shot_failures) == 1 and "AssertionError" in night.shot_failures[0]
    report = ov.write_report(rig, night=night).read_text(encoding="utf-8")
    assert "Screenshots failed: 1" in report



# --- review fixes: a snapshot is never restored over the person's later changes --------------------------

def test_a_probe_refuses_when_the_files_changed_outside_the_rig_and_leaves_them(tmp_path, real_user):
    rig = ov.Rig(tmp_path / "rig")
    quiet = dict(real_user=real_user, check_claude=False, spend_cap_usd=1.0, log=lambda _: None)
    ov.preflight(rig, FakeOps(real_user), **quiet)                       # standalone preflight
    ov.build_rig(rig, real_user=real_user, repo_mod=REPO_MOD,
                 saves=[real_user / "save games" / "autosave.hoi4"])
    newer = b"SQLite format 3\x00 the person's newer launcher state"
    (real_user / "launcher-v2.sqlite").write_bytes(newer)                # the person opens the launcher
    ops = FakeOps(real_user, FakeGame())
    result = run(rig, ops, "p1", real_user)
    assert result.result == "ERROR" and "person's changes" in result.reason and not ops.launches
    assert (real_user / "launcher-v2.sqlite").read_bytes() == newer
    down = ov.teardown(rig, FakeOps(real_user), real_user=real_user, log=lambda _: None)
    assert (real_user / "launcher-v2.sqlite").read_bytes() == newer      # teardown leaves it too
    assert down["real_files"]["changed"] == ["launcher-v2.sqlite"] and not down["real_files"]["restored"]
    assert all(c.ok for c in ov.preflight(rig, FakeOps(real_user), **quiet))   # a fresh snapshot
    assert run(rig, FakeOps(real_user, FakeGame()), "p1", real_user).result == "PASS"
    assert (real_user / "launcher-v2.sqlite").read_bytes() == newer


def test_the_launcher_journal_is_guarded_with_its_database(tmp_path, real_user):
    (real_user / "launcher-v2.sqlite-journal").write_bytes(b"journal at snapshot time")
    rig = ready_rig(tmp_path, real_user)
    game = FakeGame()
    ops = FakeOps(real_user, game)
    original = ops.sleep

    def launcher_writes(seconds):
        original(seconds)
        (real_user / "launcher-v2.sqlite").write_bytes(b"rewritten")
        (real_user / "launcher-v2.sqlite-journal").write_bytes(b"a newer journal")
        (real_user / "launcher-v2.sqlite-wal").write_bytes(b"a wal")

    ops.sleep = launcher_writes
    result = run(rig, ops, "p1", real_user)
    assert result.result == "FAIL"
    assert set(result.evidence["real_files"]["restored"]) == set(ov.LAUNCHER_DB)
    assert (real_user / "launcher-v2.sqlite-journal").read_bytes() == b"journal at snapshot time"
    assert not (real_user / "launcher-v2.sqlite-wal").exists()


# --- review fixes: no launch while the person is active; S9 waits for the save; volume enforced ----------

def test_a_relaunch_waits_for_600_s_of_idle_and_none_comes_while_the_person_stays_active(tmp_path, real_user):
    rig = ready_rig(tmp_path, real_user)
    ops = FakeOps(real_user, FakeGame())
    night = ov.Night(rig, ops, night_args(), ["-continuelastsave"], log=lambda _: None)
    night.launch()
    ops.idle = 3.0                                                    # the person is at the keyboard
    n = len(ops.launches)
    with pytest.raises(RuntimeError, match="not idle"):
        night.on_lost("the game process is gone")
    assert len(ops.launches) == n and ops.now() >= night.until        # waited out the night instead

    ops2 = FakeOps(real_user, FakeGame())
    night2 = ov.Night(rig, ops2, night_args(), ["-continuelastsave"], log=lambda _: None)
    night2.launch()
    calls = iter([30.0] * 5 + [700.0] * 100)                          # active, then away for good
    ops2.idle_seconds = lambda: next(calls)
    t0 = ops2.clock()
    assert night2.on_lost("the game process is gone") is True
    assert len(ops2.launches) == 2 and ops2.clock() > t0


def test_s9_needs_600_s_of_idle_not_60(tmp_path, real_user):
    rig = ready_rig(tmp_path, real_user)
    ops = FakeOps(real_user, FakeGame(hours_per_tick=24))
    night = ov.Night(rig, ops, night_args("--relaunch-at", "00:00"), ["-continuelastsave"],
                     log=lambda _: None)
    night.launch()
    ran: list[bool] = []
    night.relaunch_fallback = lambda: ran.append(True)
    ops.idle = 120.0                                                  # person_gate's 60 s passes
    night.loop(ops.now() + dt.timedelta(minutes=2))
    assert ran == []
    ops.idle = 700.0
    night.loop(ops.now() + dt.timedelta(minutes=2))
    assert ran


def test_s9_kills_only_after_the_autosave_has_stopped_changing(tmp_path, real_user):
    rig = ready_rig(tmp_path, real_user)
    ops = FakeOps(real_user, FakeGame(hours_per_tick=24))
    night = ov.Night(rig, ops, night_args(), ["-continuelastsave"], log=lambda _: None)
    night.launch()
    save = rig.user / "save games" / "autosave.hoi4"
    writes = {"n": 0}
    sizes_at_kill: list[int] = []
    original_sleep, original_kill = ops.sleep, ops.kill

    def sleep(seconds):
        original_sleep(seconds)
        if ops.t > 60 and writes["n"] < 8:                            # an 8-step write, 15 s apart
            writes["n"] += 1
            with save.open("ab") as handle:
                handle.write(b"x" * 1000)

    def kill(pid):
        sizes_at_kill.append(save.stat().st_size)
        return original_kill(pid)

    ops.sleep, ops.kill = sleep, kill
    night.relaunch_fallback()
    assert writes["n"] == 8 and sizes_at_kill and sizes_at_kill[0] == save.stat().st_size
    assert ov.settled(ops, save, quiet_s=30)


def test_a_launch_that_would_not_be_muted_is_refused(tmp_path, real_user):
    rig = ready_rig(tmp_path, real_user)
    ov._set_rig_setting(rig, "master_volume", "0.500000")
    ops = FakeOps(real_user, FakeGame())
    night = ov.Night(rig, ops, night_args(), ["-continuelastsave"], log=lambda _: None)
    with pytest.raises(RuntimeError, match="master_volume"):
        night.launch()
    assert not ops.launches and night.volume_ok is False
    night = ov.Night(rig, ops, night_args(), ["-continuelastsave", "-nosound"], log=lambda _: None)
    night.launch()                                                    # -nosound from a P6 PASS
    assert ops.launches


def test_the_fallback_night_needs_a_p6_pass(tmp_path, real_user, no_keep_awake, monkeypatch):
    calls = _no_prepare(monkeypatch)
    rig = ov.Rig(tmp_path / "rig")
    ov._write_json(rig.options, {"P1": {"result": "FAIL", "reason": "", "args": []}})
    args = {"p2": ["-continuelastsave"], "p4": ["-continuelastsave", "-start_speed=5"],
            "p3": ["-continuelastsave", "-hands_off"], "p6": ["-continuelastsave", "-nosound"]}

    def fake_probe(name, r, *_a, **_k):
        result = ov.ProbeResult(name.upper(), "FAIL" if name == "p6" else "PASS", "", args[name])
        ov.record_probe(r, result)
        return result

    monkeypatch.setattr(ov, "run_probe", fake_probe)
    ops = FakeOps(real_user, FakeGame())
    code = ov.run_night(rig, ops, night_args("--allow-fallback"), real_user=real_user, log=lambda _: None)
    assert code == 2, (rig.root / "report.md").read_text()
    assert calls == ["PREPARE"] and not ops.launches
    assert "P6" in (rig.root / "report.md").read_text()



# --- review fixes: the spend cap is passed on and the check says what it proves; the disk gate is a flag --

def test_the_spend_cap_reaches_the_claude_check_and_the_responders_and_is_enforced(tmp_path, real_user):
    rig = ov.Rig(tmp_path / "rig")
    ops = FakeOps(real_user)
    checks = {c.name: c for c in ov.preflight(rig, ops, real_user=real_user, spend_cap_usd=7.5,
                                              log=lambda _: None)}
    assert ops.claude_kw == {"spend_cap_usd": 7.5}
    assert "spend_cap_set" not in checks
    assert checks["spend_cap_given"].ok and "enforced by the harness" in checks["spend_cap_given"].detail
    rig = ready_rig(tmp_path, real_user)
    envs: list[dict] = []
    ops.start_child = lambda argv, env, cwd, log: envs.append(env) or ops._spawn("python.exe")
    night = ov.Night(rig, ops, night_args("--responder", "SOV:GER"), ["-continuelastsave"],
                     log=lambda _: None)
    night.start_responders()
    assert envs and envs[0][ov.SPEND_CAP_ENV] == "5"
    assert "enforced by the harness's claude clients" in ov.write_report(rig, night=night).read_text(
        encoding="utf-8")


def test_the_disk_gate_is_a_flag_with_a_12_gb_default(tmp_path, real_user):
    rig = ov.Rig(tmp_path / "rig")
    ops = FakeOps(real_user)
    ops.disk_free_gb = lambda path: 11.2
    quiet = dict(real_user=real_user, check_claude=False, spend_cap_usd=1.0, log=lambda _: None)
    assert not {c.name: c for c in ov.preflight(rig, ops, **quiet)}["disk_free"].ok
    assert {c.name: c for c in ov.preflight(rig, ops, min_disk_gb=5, **quiet)}["disk_free"].ok
    assert ov.build_parser().parse_args(["run"]).min_disk_gb == ov.DISK_NEEDED_GB == 12.0
    assert ov.MEMORY_CAP_GB == 20.0                     # the game's private-memory cap stays
    assert ov.build_parser().parse_args(["preflight", "--min-disk-gb", "5"]).min_disk_gb == 5


# --- Track 3: one country's stack in one command ------------------------------------------------


def _stack(rig, ops, real_user, *extra):
    out: list[str] = []
    started: list[tuple[list, dict]] = []
    ops.start_child = lambda argv, env, cwd, log: started.append((argv, env)) or ops._spawn("python.exe")
    args = ov.build_parser().parse_args(["--rig", str(rig.root), "stack", *extra])
    code = ov.run_stack(rig, ops, args, real_user=real_user, log=out.append)
    return code, started, out


@pytest.mark.parametrize("tag,vs", [("SOV", "GER"), ("GER", "SOV")])
def test_stack_starts_one_countrys_whole_responder_in_the_rig(tmp_path, real_user, tag, vs):
    rig = ready_rig(tmp_path, real_user)
    ops = FakeOps(real_user)
    code, started, out = _stack(rig, ops, real_user, "--tag", tag, "--vs", vs, "--llm-tags", "SOV,GER",
                                "--live-channel", "--spend-cap-usd", "10", "--overlay", "--spectate")
    assert code == 0
    (argv, env), (overlay, overlay_env) = started
    line = " ".join(argv)
    assert f"baked --tag {tag} --player {vs} --llm-tags SOV,GER --chat" in line
    assert "--live-channel" in argv and argv[argv.index("--pid-file") + 1] == str(rig.pids)
    assert argv[argv.index("--mod-dir") + 1] == str(rig.user / "mod" / "llm_bridge")
    assert env["HOI4_TREE_ROOT"] == str(rig.world) and env[ov.SPEND_CAP_ENV] == "10"
    assert env["HOI4_USER_DIR"] == str(rig.user) and env["HOI4_CHAT"] == str(rig.chat)
    assert "ANTHROPIC_API_KEY" not in env
    assert "chat-overlay --to global" in " ".join(overlay) and overlay_env["HOI4_CHAT_SPECTATE"] == "1"
    assert {r["role"] for r in ov.PidBook(rig.pids).live()} >= {"responder", "overlay"}


def test_stack_refuses_without_a_rig_or_disk(tmp_path, real_user):
    ops = FakeOps(real_user)
    code, started, out = _stack(ov.Rig(tmp_path / "none"), ops, real_user, "--tag", "SOV", "--vs", "GER")
    assert code == 2 and not started and "no rig" in out[0]
    rig = ready_rig(tmp_path, real_user)
    ops.disk_free_gb = lambda path: 11.0
    code, started, out = _stack(rig, ops, real_user, "--tag", "SOV", "--no-person")
    assert code == 2 and not started and "need 12" in out[0]
    ops.disk_free_gb = lambda path: 13.0
    code, started, _ = _stack(rig, ops, real_user, "--tag", "SOV", "--no-person")
    assert code == 0 and "--no-person" in started[0][0]
