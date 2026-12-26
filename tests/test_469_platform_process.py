"""#469: the process list, the launch, the helpers, the shortcut and the test mode off Windows.

The OS is faked (``sys.platform``, a /proc folder under tmp_path, a ``ps`` that is a function).
The tests at the end marked ``real_linux`` run against the real kernel and are skipped anywhere
else: they are what the Linux CI job adds over the fakes.
"""

import importlib.util
import os
import signal
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from hoi4_harness import play_session, session_pids
from hoi4_harness.plat import launch_shim, process

REPO = Path(__file__).resolve().parents[1]
posix = pytest.mark.skipif(os.name == "nt", reason="reads POSIX paths and makes symlinks")
real_linux = pytest.mark.skipif(not sys.platform.startswith("linux"), reason="needs a Linux kernel")


def fake_proc(root: Path, rows: dict[int, dict]) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    (root / "stat").write_text("cpu  1 2 3\nbtime 1000000\nprocesses 5\n", encoding="ascii")
    (root / "self").mkdir(exist_ok=True)                  # not a number: skipped
    for pid, row in rows.items():
        folder = root / str(pid)
        folder.mkdir()
        (folder / "comm").write_text(row.get("comm", "x") + "\n", encoding="utf-8")
        (folder / "cmdline").write_bytes(row.get("argv0", "/bin/x").encode() + b"\0-gdpr-compliant\0")
        state = row.get("state", "S")
        # field 22 (start time, in ticks) is the 20th after the bracketed name
        (folder / "stat").write_text(
            f"{pid} ({row.get('comm', 'x')}) {state} " + " ".join(["0"] * 18)
            + f" {row.get('ticks', 0)} 0 0\n", encoding="ascii")
    return root


def test_469_linux_finds_the_game_with_pid_and_creation_time(tmp_path):
    proc = fake_proc(tmp_path / "proc", {
        812: {"comm": "hoi4", "argv0": "/games/Hearts of Iron IV/hoi4", "ticks": 5000},
        813: {"comm": "MainThread", "argv0": "/games/Hearts of Iron IV/hoi4", "ticks": 7000},
        900: {"comm": "bash", "argv0": "/bin/bash", "ticks": 100},
        901: {"comm": "hoi4", "argv0": "./hoi4", "ticks": 9000, "state": "Z"},      # a zombie
        902: {"comm": "my (hoi4) x", "argv0": "/usr/bin/other", "ticks": 1},        # brackets in a name
    })
    assert sorted(process.linux_games("hoi4", proc, ticks=100.0)) == [(812, 1000050.0), (813, 1000070.0)]


def test_469_linux_unreadable_proc_is_an_error_and_counts_as_running(tmp_path, monkeypatch):
    with pytest.raises(process.ProcessListError):
        process.linux_games("hoi4", tmp_path / "no-proc")
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(process, "linux_games",
                        lambda image: (_ for _ in ()).throw(process.ProcessListError("no /proc")))
    assert process.game_running() is True                    # nothing is changed under a game
    assert play_session.game_running() is True
    assert session_pids.list_processes() == []


PS = """    1 Ss   Thu Dec 24 09:00:00 2026 /sbin/launchd
  812 S    Sat Dec  5 10:11:12 2026 /Users/x/Library/Steam/Hearts of Iron IV/hoi4.app/Contents/MacOS/hoi4
  813 Z    Sat Dec  5 10:11:13 2026 /Users/x/Library/Steam/Hearts of Iron IV/hoi4.app/Contents/MacOS/hoi4
  900 S    Sat Dec  5 10:12:00 2026 /Applications/hoi4 helper.app/Contents/MacOS/helper
garbage line
"""


def test_469_macos_finds_the_game_from_ps(monkeypatch):
    seen = {}

    def run(argv, **kw):
        seen["argv"], seen["env"] = argv, kw["env"]
        return SimpleNamespace(stdout=PS)

    games = process.macos_games("hoi4", run)
    assert [pid for pid, _ in games] == [812]
    assert time.localtime(games[0][1])[:6] == (2026, 12, 5, 10, 11, 12)    # a one-digit day; no zombie
    assert seen["argv"][0] == "ps" and seen["env"]["LC_ALL"] == "C"     # dates in English

    def broken(argv, **kw):
        raise OSError("no ps")

    with pytest.raises(process.ProcessListError):
        process.macos_games("hoi4", broken)


@pytest.mark.parametrize("platform, osname", [("linux", "linux"), ("darwin", "macos")])
def test_469_session_and_pid_file_use_the_platform_list(monkeypatch, tmp_path, platform, osname):
    monkeypatch.setattr(sys, "platform", platform)
    now = time.time()
    games = [(812, now)]
    monkeypatch.setattr(process, "linux_games", lambda image: list(games))
    monkeypatch.setattr(process, "macos_games", lambda image: list(games))
    assert play_session.game_running() is True
    assert session_pids.list_processes() == games
    pids = session_pids.GamePids(tmp_path / "pids.json", since=now - 1, owns=lambda pid: True)
    assert pids.refresh() == [812]
    assert pids.rows()[0]["image"] == "hoi4" and pids.rows()[0]["role"] == "game"
    games.clear()
    assert play_session.game_running() is False
    assert pids.refresh() == [] and pids.rows()[0]["status"] == "dead"


def test_469_pid_rows_keep_hoi4_exe_on_windows(monkeypatch, tmp_path):
    monkeypatch.setattr(sys, "platform", "win32")
    pids = session_pids.GamePids(tmp_path / "pids.json", since=0.0, find=lambda: [(5, 1.0)])
    pids.record(5)
    assert pids.rows()[0]["image"] == "hoi4.exe"


def install(tmp_path: Path, exe: str) -> Path:
    game = tmp_path / "game"
    target = game / exe
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(b"x")
    return game


def test_469_launch_command_per_platform(tmp_path):
    args = ("-gdpr-compliant",)
    win = install(tmp_path / "w", "hoi4.exe")
    assert process.launch_command(win, args, osname="windows") == [str(win / "hoi4.exe"), *args]
    linux = install(tmp_path / "l", "hoi4")
    command = process.launch_command(linux, args, tracer_pid=4321, osname="linux", environ={}, python="py")
    assert command == ["py", str(process.SHIM), "4321", str(linux / "hoi4"), "-gdpr-compliant"]
    assert process.SHIM.is_file()
    # no live channel: the shim asks for nothing (tracer 0)
    quiet = process.launch_command(linux, args, tracer_pid=0, osname="linux", environ={}, python="py")
    assert quiet[2] == "0"
    mac = install(tmp_path / "m", "hoi4.app/Contents/MacOS/hoi4")
    command = process.launch_command(mac, args, tracer_pid=7, osname="macos", environ={}, python="py")
    assert command[3] == str(mac / "hoi4.app" / "Contents" / "MacOS" / "hoi4")
    # a Steam runtime in front, when the person asks for one
    env = {"HOI4_LAUNCH_PREFIX": "'/steam root/run.sh' --"}
    command = process.launch_command(linux, args, tracer_pid=7, osname="linux", environ=env, python="py")
    assert command[3:6] == ["/steam root/run.sh", "--", str(linux / "hoi4")]
    # the Windows build under Proton (and the tests' fake installs): started directly, no shim
    assert process.launch_command(win, args, osname="linux", environ={}) == [str(win / "hoi4.exe"), *args]


def test_469_shim_names_the_tracer_then_becomes_the_game(monkeypatch):
    calls = []
    libc = SimpleNamespace(prctl=lambda *a: calls.append(a) or 0)
    assert launch_shim.allow_tracer(4321, libc) is None
    assert calls == [(launch_shim.PR_SET_PTRACER, 4321, 0, 0, 0)]
    assert launch_shim.PR_SET_PTRACER == 0x59616D61
    refused = SimpleNamespace(prctl=lambda *a: -1)
    assert "failed" in launch_shim.allow_tracer(1, refused)

    done = []
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(launch_shim, "allow_tracer", lambda pid: done.append(("tracer", pid)))
    monkeypatch.setattr(os, "setsid", lambda: done.append(("setsid",)), raising=False)
    monkeypatch.setattr(os, "execvp", lambda path, argv: done.append(("exec", path, argv)))
    launch_shim.main(["4321", "/g/hoi4", "-gdpr-compliant"])
    assert done == [("tracer", 4321), ("setsid",), ("exec", "/g/hoi4", ["/g/hoi4", "-gdpr-compliant"])]
    done.clear()
    launch_shim.main(["0", "/g/hoi4"])                       # --no-live-channel: no permission asked
    assert [d[0] for d in done] == ["setsid", "exec"]
    done.clear()
    monkeypatch.setattr(sys, "platform", "darwin")
    launch_shim.main(["4321", "/g/hoi4"])                    # macOS has no Yama
    assert [d[0] for d in done] == ["setsid", "exec"]
    assert launch_shim.main([]) == 2

    def missing(path, argv):
        raise FileNotFoundError(path)

    monkeypatch.setattr(os, "execvp", missing)
    assert launch_shim.main(["0", "/g/gone"]) == 127         # said and exited, not a traceback


def test_469_shim_imports_nothing_from_the_harness():
    text = process.SHIM.read_text(encoding="utf-8")
    assert "hoi4_harness" not in text.split('"""', 2)[2]
    spec = importlib.util.spec_from_file_location("shim_alone", process.SHIM)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)                          # loads by path, with no package
    assert module.PR_SET_PTRACER == launch_shim.PR_SET_PTRACER


def test_469_helpers_end_with_play_ai_where_the_os_can(monkeypatch):
    assert process.helper_popen_kwargs("windows") == {}      # the job object does it there
    assert process.helper_popen_kwargs("macos") == {}        # no such call: finish() only
    monkeypatch.setattr(sys, "platform", "linux")
    calls = []
    monkeypatch.setattr(process, "_die_with_parent", lambda: (lambda: calls.append("in child")))
    process.helper_popen_kwargs("linux")["preexec_fn"]()
    assert calls == ["in child"]
    monkeypatch.setattr(process, "_die_with_parent", lambda: None)      # a libc without prctl
    assert process.helper_popen_kwargs("linux") == {}
    assert process.quiet_python("/usr/bin/python3", "linux") == Path("/usr/bin/python3")


def _session(tmp_path, monkeypatch, exe, spawned, **kw):
    monkeypatch.setattr("hoi4_harness.agent.llm.claude_cli.find_cli", lambda _path: "claude")
    game = install(tmp_path, exe)
    (game / "common" / "country_tags").mkdir(parents=True)
    user = tmp_path / "user"
    user.mkdir(exist_ok=True)

    def spawn(argv, **k):
        child = SimpleNamespace(argv=argv, kw=k, pid=4242, poll=lambda: None, terminate=lambda: None)
        spawned.append(child)
        return child

    kw.setdefault("running", lambda: False)
    return play_session.Session("GER", ["SOV"], game_dir=game, user_dir=user, run_root=tmp_path / "runs",
                                spawn=spawn, out=lambda line: None, free_bytes=lambda p: 100 << 30,
                                find_games=lambda: [], job=SimpleNamespace(add=lambda c: False), **kw)


def test_469_session_launches_the_native_game_through_the_shim(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    spawned = []
    session = _session(tmp_path, monkeypatch, "hoi4", spawned, live_channel=True)
    said = []
    session.out = said.append
    session.launch()
    assert "read and write its memory" in said[0] and "AI responders and their tools" in said[0]
    session.game_pids.stop()
    argv = spawned[0].argv
    assert argv[1] == str(process.SHIM) and argv[2] == str(os.getpid())
    assert argv[3:] == [str(session.game_dir / "hoi4"), "-gdpr-compliant"]
    assert [r["pid"] for r in session.game_pids.rows()] == [4242]     # the shim's pid is the game's

    spawned.clear()
    quiet = _session(tmp_path / "b", monkeypatch, "hoi4", spawned, live_channel=False)
    quiet.out = said.append
    del said[:]
    quiet.launch()
    assert not any("its memory" in line for line in said)
    quiet.game_pids.stop()
    assert spawned[0].argv[2] == "0"


def test_469_session_starts_helpers_with_the_platform_arguments(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(process, "_die_with_parent", lambda: (lambda: None))
    spawned = []
    session = _session(tmp_path, monkeypatch, "hoi4", spawned)
    session.start_helpers()
    assert len(spawned) == 2 and all("preexec_fn" in c.kw for c in spawned)
    monkeypatch.setattr(sys, "platform", "win32")
    spawned.clear()
    session = _session(tmp_path / "w", monkeypatch, "hoi4.exe", spawned)
    session.start_helpers()
    assert all("preexec_fn" not in c.kw for c in spawned)    # Windows: the call it always made


def test_469_shortcut_files(tmp_path):
    work = tmp_path / "sessions"
    link = process.make_shortcut(work, tmp_path / "desk", "linux", python="/usr/bin/python3")
    text = link.read_text(encoding="utf-8")
    assert link.name.endswith(".desktop") and "Terminal=true" in text and f"Path={work}" in text
    assert 'Exec="/usr/bin/python3" -m hoi4_harness.cli play-ai --pause-at-end' in text
    link = process.make_shortcut(tmp_path / "my sessions", tmp_path / "desk", "macos", python="/usr/bin/py")
    text = link.read_text(encoding="utf-8")
    assert link.name == "Play HOI4 vs AI.command" and text.startswith("#!/bin/sh\n")
    assert "cd '" in text and "exec /usr/bin/py -m hoi4_harness.cli play-ai --pause-at-end" in text
    if os.name != "nt":
        assert os.access(link, os.X_OK)


def test_469_make_shortcut_dispatches_off_windows(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setenv("HOI4_HARNESS_HOME", str(tmp_path / "home"))
    link = play_session.make_shortcut(tmp_path / "desk")
    assert link.suffix == ".command" and link.is_file()


def test_469_game_running_also_sees_the_windows_build(monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(process, "linux_games", lambda image: [(9, 1.0)] if image == "hoi4.exe" else [])
    assert process.game_running() is True                    # Proton's hoi4.exe counts


@posix
def test_469_isolation_verdict_reads_the_open_files(tmp_path):
    test_dir, real = tmp_path / "rig" / "user", tmp_path / "home" / "Paradox Interactive" / "HOI4"
    for folder in (test_dir, real):
        (folder / "logs").mkdir(parents=True)
    other = ["/usr/lib/libc.so", "socket:[12]", "/games/hoi4/gfx/x.dds"]
    verdict = process.isolation_verdict
    assert verdict(other, test_dir, [real]) == "unknown"
    assert verdict([*other, str(test_dir / "logs" / "game.log")], test_dir, [real]) == "test"
    both = [str(test_dir / "logs" / "game.log"), str(real / "logs" / "game.log")]
    assert verdict(both, test_dir, [real]) == "real"         # one file in the real folder is enough
    assert verdict([str(real) + "-not-it/x"], test_dir, [real]) == "unknown"     # only starts alike


@posix
def test_469_wait_isolated_stops_on_an_answer_or_the_timeout(tmp_path):
    test_dir = tmp_path / "user"
    test_dir.mkdir()
    now = [0.0]
    step = lambda s: now.__setitem__(0, now[0] + s)  # noqa: E731
    real = tmp_path / "real"
    real.mkdir()
    got = process.wait_isolated(5, test_dir, [real], clock=lambda: now[0], sleep=step,
                                files=lambda pid: [str(test_dir / "x")] if now[0] >= 1.0 else [])
    assert got == "test" and now[0] == 6.0                   # seen at 1 s, then five quiet seconds
    now[0] = 0.0                                             # the real folder shows after the test one
    got = process.wait_isolated(5, test_dir, [real], clock=lambda: now[0], sleep=step,
                                files=lambda pid: [str(test_dir / "x"), *([str(real / "y")] * (now[0] >= 2))])
    assert got == "real" and now[0] == 2.0
    now[0] = 0.0
    got = process.wait_isolated(5, test_dir, [], clock=lambda: now[0], sleep=step, files=lambda pid: [],
                                timeout_s=3.0)
    assert got == "unknown" and now[0] >= 3.0


def _hooked(tmp_path, monkeypatch, files):
    """A Linux test-mode session whose game has ``files`` open."""
    monkeypatch.setattr(sys, "platform", "linux")
    spawned, killed = [], []
    now = [0.0]
    session = _session(tmp_path, monkeypatch, "hoi4", spawned, hook_docs=True, running=lambda: True,
                       kill=killed.append, clock=lambda: now[0],
                       sleep=lambda s: now.__setitem__(0, now[0] + s))
    real = tmp_path / "real"
    real.mkdir()
    monkeypatch.setattr(play_session, "real_user_roots", lambda: [real])
    monkeypatch.setattr(process, "open_files", lambda pid, proc=None: files(session, real))
    monkeypatch.setattr(process.wait_isolated, "__kwdefaults__",
                        {**process.wait_isolated.__kwdefaults__, "files": process.open_files})
    return session, spawned, killed


@posix
def test_469_linux_test_mode_sets_the_data_home_and_accepts_the_test_folder(tmp_path, monkeypatch):
    session, spawned, killed = _hooked(tmp_path, monkeypatch,
                                       lambda s, real: [str(s.user_dir / "logs" / "game.log")])
    session.running = lambda: False
    assert session.check() == []                             # no frida asked for off Windows
    session.running = lambda: True
    session.launch_hooked()
    env = spawned[0].kw["env"]
    data_home = Path(env["XDG_DATA_HOME"])
    assert (data_home / "Paradox Interactive" / "Hearts of Iron IV").resolve() == session.user_dir.resolve()
    assert spawned[0].argv[1] == str(process.SHIM)
    assert session.hook["verdict"] == "test" and not killed


@posix
def test_469_linux_test_mode_stops_a_game_in_the_real_folder(tmp_path, monkeypatch):
    session, spawned, killed = _hooked(tmp_path, monkeypatch, lambda s, real: [str(real / "settings.txt")])
    with pytest.raises(play_session.LaunchRefused, match="your own folder"):
        session.launch_hooked()
    assert killed == [4242]
    session, spawned, killed = _hooked(tmp_path / "b", monkeypatch, lambda s, real: [])
    with pytest.raises(play_session.LaunchRefused, match="never showed"):
        session.launch_hooked()
    assert killed == [4242]


def test_469_macos_refuses_the_test_mode_launch_in_words(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "platform", "darwin")
    session = _session(tmp_path, monkeypatch, "hoi4.app/Contents/MacOS/hoi4", [], hook_docs=True)
    problems = session.check()
    assert len(problems) == 1 and "not available on macOS" in problems[0]


def _live_setup():
    spec = importlib.util.spec_from_file_location("live_setup_469", REPO / "scripts" / "live_setup.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


PDX = '"Graphics"={\r\n\t"renderer"={\r\n\t\tvalue="opengl"\r\n\t}\r\n}\r\n'


@pytest.mark.parametrize("keep", [True, False])
def test_469_backup_and_restore_on_a_fake_user_folder_and_the_renderer(tmp_path, keep):
    live = _live_setup()
    user = tmp_path / "user"
    (user / "mod").mkdir(parents=True)
    (user / "dlc_load.json").write_text('{"enabled_mods": ["mod/ugc_1.mod"], "disabled_dlcs": []}')
    (user / "settings.txt").write_text("save_as_binary=yes\n")
    (user / "pdx_settings.txt").write_bytes(PDX.encode())
    before = {p.name: p.read_bytes() for p in user.iterdir() if p.is_file()}
    said = []
    code = live.prepare(user, apply=True, expert_ai=False, repo_mod=REPO / "mod", lister=lambda: [],
                        out=said.append, game_dir=None, keep_renderer=keep)
    assert code == 0 and "llm_bridge" in (user / "dlc_load.json").read_text()
    pdx = (user / "pdx_settings.txt").read_bytes().decode()
    assert ("opengl" in pdx) is keep and ("dx11" in pdx) is (not keep)
    assert any("left as it is" in line for line in said) is keep
    backup = live.list_backups(user)[-1].name
    assert live.restore(user, apply=True, backup_name=backup, lister=lambda: [], out=lambda line: None) == 0
    assert {p.name: p.read_bytes() for p in user.iterdir() if p.is_file()} == before


def test_469_play_ai_keeps_the_renderer_off_windows_only(tmp_path, monkeypatch):
    got = []
    live = SimpleNamespace(list_backups=lambda user: [], list_processes=lambda: [],
                           prepare=lambda user, **k: got.append(k.get("keep_renderer")),
                           SetupError=RuntimeError)
    monkeypatch.setattr(play_session, "_live_setup", lambda: live)
    monkeypatch.setattr("hoi4_harness.playset_files.enabled_mod_dirs", lambda user: ([], []))
    monkeypatch.setattr("hoi4_harness.playset_files.stale", lambda mod, user: None)
    monkeypatch.setattr("hoi4_harness.playset_files.playset_hash", lambda game, mods: "h")
    for platform in ("linux", "darwin", "win32"):
        monkeypatch.setattr(sys, "platform", platform)
        _session(tmp_path / platform, monkeypatch, "hoi4.exe", []).prepare_playset()
    assert got == [True, True, None]                         # Windows: the call it always made


def test_469_disk_message_names_the_platform_places(tmp_path, monkeypatch):
    for platform, word in (("linux", "the Trash"), ("win32", "the Recycle Bin")):
        monkeypatch.setattr(sys, "platform", platform)
        session = _session(tmp_path / platform, monkeypatch, "hoi4.exe", [])
        session.free_bytes = lambda path: 1 << 30
        assert word in session.check_disk()[0]


# --- against the real kernel (the Linux CI job) --------------------------------------------------


@real_linux
def test_469_real_proc_lists_a_process_named_like_the_game(tmp_path):
    # Not named hoi4: another test asking "is the game running" must not see this one.
    fake = tmp_path / "hoi4-t469"
    fake.symlink_to(sys.executable)
    out = tmp_path / "stdout.txt"
    child = subprocess.Popen([str(fake), "-c", "import time; time.sleep(30)"], stdout=out.open("w"))
    try:
        time.sleep(0.3)
        games = dict(process.linux_games("hoi4-t469"))
        assert child.pid in games
        assert abs(games[child.pid] - time.time()) < 10      # the creation time is the real one
        files = process.open_files(child.pid)
        assert str(out) not in files                         # inherited stdout is not evidence
    finally:
        child.kill()
        child.wait()
    assert child.pid not in dict(process.linux_games("hoi4-t469"))


@real_linux
def test_469_real_shim_becomes_the_command_with_the_same_pid(tmp_path):
    code = "import os; print(os.getpid(), os.getsid(0))"
    argv = [sys.executable, str(process.SHIM), str(os.getpid()), sys.executable, "-c", code]
    child = subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    out, err = child.communicate(timeout=30)
    pid, sid = (int(x) for x in out.split())
    assert pid == child.pid and sid == pid, err             # exec, not a child; its own session


def _yama_scope() -> str:
    try:
        return Path("/proc/sys/kernel/yama/ptrace_scope").read_text().strip()
    except OSError:
        return "absent"


READER = """
import sys
try:
    open('/proc/%s/mem' % sys.argv[1], 'r+b').close()
    print('opened')
except OSError as exc:
    print('refused', exc.errno)
"""

SIBLINGS = """
import os, subprocess, sys, time
shim, reader, tracer = sys.argv[1], sys.argv[2], sys.argv[3]
tracer = str(os.getpid()) if tracer == 'self' else tracer
game = subprocess.Popen([sys.executable, shim, tracer, sys.executable, '-c', 'import time; time.sleep(30)'])
time.sleep(0.5)
got = subprocess.run([sys.executable, reader, str(game.pid)], capture_output=True, text=True)
game.kill()
game.wait()
print(got.stdout.strip() or got.stderr.strip())
"""


@real_linux
@pytest.mark.skipif(_yama_scope() != "1", reason="needs kernel.yama.ptrace_scope = 1")
def test_469_real_yama_a_sibling_reads_the_game_only_through_the_shim(tmp_path):
    """The privilege route itself, on a real kernel with ptrace_scope 1: a sibling of the game
    (what a responder is) opens its memory for writing when the shim named their parent, and is
    refused when it named nobody. Nothing on the system is changed."""
    (tmp_path / "reader.py").write_text(READER, encoding="utf-8")
    (tmp_path / "siblings.py").write_text(SIBLINGS, encoding="utf-8")

    def run(tracer: str) -> str:
        argv = [sys.executable, str(tmp_path / "siblings.py"), str(process.SHIM),
                str(tmp_path / "reader.py"), tracer]
        done = subprocess.run(argv, capture_output=True, text=True, timeout=60)
        return done.stdout.strip() or done.stderr.strip()

    assert run("0").startswith("refused")
    assert run("self") == "opened"


@posix
def test_469_kill_game_takes_the_whole_group_the_shim_made(tmp_path):
    code = ("import subprocess, sys, time; "
            "c = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)']); "
            "print(c.pid, flush=True); time.sleep(60)")
    game = subprocess.Popen([sys.executable, str(process.SHIM), "0", sys.executable, "-c", code],
                            stdout=subprocess.PIPE, text=True)
    child = int(game.stdout.readline())
    play_session.kill_pid(game.pid)
    game.wait(timeout=10)
    for _ in range(50):
        try:
            os.kill(child, 0)
        except OSError:
            break
        time.sleep(0.1)
    else:
        os.kill(child, signal.SIGKILL)
        pytest.fail("the game's child survived")


@real_linux
def test_469_real_helper_dies_when_its_parent_does(tmp_path):
    """The parent-death signal: a helper started with helper_popen_kwargs ends when the process
    that started it is killed outright (no finish(), no terminate)."""
    script = tmp_path / "parent.py"
    script.write_text(
        "import subprocess, sys, time\n"
        f"sys.path.insert(0, {str(REPO / 'src')!r})\n"
        "from hoi4_harness.plat import process\n"
        "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'],\n"
        "                         **process.helper_popen_kwargs())\n"
        "print(child.pid, flush=True)\n"
        "time.sleep(60)\n", encoding="utf-8")
    parent = subprocess.Popen([sys.executable, str(script)], stdout=subprocess.PIPE, text=True)
    helper = int(parent.stdout.readline())
    os.kill(parent.pid, signal.SIGKILL)
    parent.wait()
    for _ in range(50):
        try:
            state = Path(f"/proc/{helper}/stat").read_text().rsplit(")", 1)[1].split()[0]
        except OSError:
            state = "gone"
        if state in ("gone", "Z"):
            break
        time.sleep(0.1)
    assert state in ("gone", "Z")
