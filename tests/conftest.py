"""Test-wide safety: no test may send real keyboard or mouse input.

Since #568 the harness has no code that sends any (an agent does not click; see
src/hoi4_harness/no_input.py), so there is no real sender left to patch out. What this file
still does is make sure one cannot come back through a test: every input library is
unimportable for the whole run (``tests/input_ban.py`` has the list, the same one the scan in
test_568_no_synthetic_input.py uses), and the chat overlay's window backend is refused the real
display. Keys and clicks in tests go to an injected fake (``keys=``, ``gui=``, the fake game).
"""

import functools
import json
import sys
import tempfile
import threading
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

import input_ban  # noqa: E402
from thread_guard import complaint, threads_left  # noqa: E402


class RealInputInTest(AssertionError):
    pass


class RealUserFolderInTest(AssertionError):
    pass


def _real_user_folders() -> tuple[str, ...]:
    """The person's own HOI4 user folders on this machine (Documents/Paradox Interactive/...),
    as the harness finds them with no override: read once, before any test changes the
    environment."""
    import os

    from hoi4_harness import paths

    out = []
    for folder in paths.default_game_dirs():
        try:
            out.append(os.path.normcase(os.path.abspath(str(folder))))
        except (OSError, ValueError):
            continue
    return tuple(dict.fromkeys(out))


REAL_USER_FOLDERS = _real_user_folders()
#: True while a test of tests/live runs: those are opt-in and exist to read a real game.
_LIVE_TEST = {"on": False}
_GUARDED_EVENTS = frozenset({"open", "os.listdir", "os.scandir"})


def _under_real_user_folder(path) -> bool:
    import os

    try:
        text = os.path.normcase(os.path.abspath(os.fsdecode(path)))
    except (TypeError, ValueError, OSError):       # a file descriptor, or not a path
        return False
    return any(text == real or text.startswith(real + os.sep) for real in REAL_USER_FOLDERS)


def _refuse_the_real_user_folder(event, args):
    """No test opens or lists the person's real HOI4 user folder (#683): the game may be running
    there, and a fake-game test's result must not depend on what it and the launcher write. An
    audit hook, since a read can start anywhere (a log tail, the DLC list, the playset)."""
    if (event in _GUARDED_EVENTS and not _LIVE_TEST["on"] and args and args[0] is not None
            and _under_real_user_folder(args[0])):
        raise RealUserFolderInTest(f"a test reached into the real HOI4 user folder: {args[0]} "
                                   "(point the code at a temp folder, or HOI4_USER_DIR)")


sys.addaudithook(_refuse_the_real_user_folder)


#: What the two variables were when the run started, for tests/live.
_AS_STARTED: dict[str, str | None] = {}


def _own_folders() -> tuple[str, str]:
    """A user folder that does not exist and a map cache, for the whole run. Set in the
    environment here, at import, so that module- and session-scoped fixtures, which run before
    any function-scoped one, find them too (test_435's and test_437's module fixtures read the
    real logs/system.log before this)."""
    import atexit
    import os
    import shutil

    for name in ("HOI4_USER_DIR", "HOI4_MAP_CACHE", "HOI4_GENCACHE_DIR"):
        _AS_STARTED[name] = os.environ.get(name)
    base = tempfile.mkdtemp(prefix="hoi4-harness-tests-")
    atexit.register(shutil.rmtree, base, ignore_errors=True)
    user, cache = os.path.join(base, "no-user-folder"), os.path.join(base, "map-cache")
    os.environ["HOI4_USER_DIR"], os.environ["HOI4_MAP_CACHE"] = user, cache
    # #823: the generated-files cache is the test run's own, not %LOCALAPPDATA%'s
    os.environ["HOI4_GENCACHE_DIR"] = os.path.join(base, "gencache")
    return user, cache


NO_USER_FOLDER, MAP_CACHE = _own_folders()
GENCACHE = __import__("os").environ["HOI4_GENCACHE_DIR"]


#: What ``cli._command_routes`` registers for the process: module, then its dicts and sets.
_COMMAND_REGISTRIES = {
    "deskcmd": ("RAID_HOLDS", "AI_FILTERS", "REQUEST_HOLDS", "RAID_WARNS", "RAID_SWEEPS"),
    "live_routes": ("_COMMAND", "_REPLACED"),
    "send_request": ("ROUTED",),
    "person_requests": ("ROUTED", "PERSON"),
    "projectcmd": ("ROUTES",),
    # HELD: a lease test's raid AI hold told test_1023's raids view the AI was held (#1502)
    "projects_raids": ("ROUTED", "ODDS", "REACH", "HELD", "SAVE_FED"),
    "linecmd": ("ROUTES",),
    "templatecmd": ("ROUTES",),
    "tradecmd": ("ROUTES",),
    "airnavy_cmd": ("ROUTED", "BOOKS"),
    "espionage": ("ROUTED",),
}


@pytest.fixture(autouse=True)
def _command_routes_end_with_the_test():
    """A test that builds a game's command routes leaves none registered for the next one: orders
    that are on by default (#1020, #1028, #1089) would be live, and held, in every later test."""
    import importlib

    held = [getattr(importlib.import_module(f"hoi4_harness.{module}"), name)
            for module, names in _COMMAND_REGISTRIES.items() for name in names]
    before = [held_one.copy() for held_one in held]
    yield
    for registry, was in zip(held, before, strict=True):
        registry.clear()
        registry.update(was)


@pytest.fixture(autouse=True)
def _holds_end_with_the_test(monkeypatch):
    """A hold that a test leaves open is not a hold of this process for the next one (#1640).
    save_guard asks for no save that can wait while a hold of the process holds the clock
    (clock.holding_here, #1557). A test's held game never ends its hold, and the tests' timer
    keeps every timer it made and with it the hold (test_481_clock_hold.Timer.made), so the
    standing pass of every later test was told ``a hold has the game paused for a decision``
    and asked for no save. Each test has a set of holds of its own."""
    import weakref

    from hoi4_harness import clock

    monkeypatch.setattr(clock, "_HOLDS", weakref.WeakSet())


@pytest.fixture(autouse=True)
def _no_real_user_folder(monkeypatch, request):
    """Every lookup of the user folder finds a folder that does not exist, as on a machine
    without the game, instead of the person's Documents (#683); the map cache is the test
    run's own, not %LOCALAPPDATA%/hoi4-harness/map, which tests had filled with 11,500 files
    (#684). Set again for each test in case the one before changed them. A test that wants a
    user folder names its own, as before; one that clears the environment and then looks the
    folder up is stopped by the guard above."""
    if _is_live_test(request.node.fspath):
        # tests/live is opt-in (a game or a key) and reads what the person points it at
        for name, value in _AS_STARTED.items():
            if value is None:
                monkeypatch.delenv(name, raising=False)
            else:
                monkeypatch.setenv(name, value)
        monkeypatch.setitem(_LIVE_TEST, "on", True)
        return
    monkeypatch.setenv("HOI4_USER_DIR", NO_USER_FOLDER)
    monkeypatch.setenv("HOI4_MAP_CACHE", MAP_CACHE)
    monkeypatch.setenv("HOI4_GENCACHE_DIR", GENCACHE)


def _is_live_test(path) -> bool:
    return Path(__file__).resolve().parent / "live" in Path(str(path)).resolve().parents


@pytest.fixture
def isolation():
    """The guard's own names, for its test. A fixture, not `import conftest`: tests/live has a
    conftest.py too, and whichever was imported last is the module that name finds."""
    from types import SimpleNamespace

    return SimpleNamespace(
        NO_USER_FOLDER=NO_USER_FOLDER, MAP_CACHE=MAP_CACHE, REAL_USER_FOLDERS=REAL_USER_FOLDERS,
        RealUserFolderInTest=RealUserFolderInTest, under_real_user_folder=_under_real_user_folder,
        is_live_test=_is_live_test, live_test=_LIVE_TEST,
        refuse=_refuse_the_real_user_folder)


@pytest.fixture(autouse=True)
def _a_no_thread_left_running(request):
    """A thread a test starts ends with the test (#604). One that outlives it runs on into the
    next tests: test_512 patches Path.read_text process-wide and counted a play session's
    game-pids poll reading pids.json, left running by test_327/test_329 (and test_481 the same
    way with builtins.open, #588). pytest orders autouse fixtures by name, so the ``_a_`` sorts it
    first and it is torn down after every other fixture.
    A non-daemon thread, or a daemon thread running harness code, still running THREAD_GRACE_S
    after the test fails it (thread_guard.complaint). Until #607 the harness case was a warning,
    and two leaks sat in CI's warnings unnoticed."""
    before = set(threading.enumerate())
    yield
    why = complaint(request.node.nodeid, threads_left(before))
    if why:
        pytest.fail(why, pytrace=False)


@pytest.fixture(autouse=True)
def _save_guard_late_watchers():
    """A late harness save is watched on a thread until it is settled (#1467), up to LATE_S: it
    ends with the test, as it ends with the process (the start after settles what is held)."""
    yield
    from hoi4_harness import save_guard

    save_guard.stop_late()


@pytest.fixture(autouse=True)
def _tree_pages_in_the_build(monkeypatch):
    """A play session renders the world pages on a thread of their own (#1492). Tests build a
    session's tree and read its pages at once: there they render inside the build, as before.
    tests/test_1492_pages_after.py runs the thread itself."""
    monkeypatch.setenv("HOI4_TREE_PAGES", "now")


@pytest.fixture(autouse=True)
def _a_tick_waits_for_its_tree_pass(monkeypatch):
    """A responder's tick waits at most a second for the tree pass it starts (#1526); a slower
    pass goes on in its own thread. In the tests a pass is a stand-in's, and a tick is waited for
    until it has the pass's alerts, as before: a busy runner never turns a quick pass into a late
    one. tests/test_1526_tick_off_the_pass.py sets the real bound."""
    monkeypatch.setattr("hoi4_harness.responder.TREE_TICK_S", 30.0, raising=False)


@pytest.fixture(autouse=True)
def _no_real_input(monkeypatch):
    for module in input_ban.INPUT_MODULES:
        monkeypatch.setitem(sys.modules, module, None)        # `import pyautogui` -> ImportError
    # The chat overlay's window backend can reach the desktop off Windows (#471): built from the
    # process environment it is refused while that environment has a display. A test of the
    # real thing names its own X server (an Xvfb).
    from hoi4_harness.plat import windowing

    def guarded(real):
        def call(environ=None, *args, **kwargs):
            if environ is None and windowing.session_kind() != windowing.NO_DISPLAY:
                raise RealInputInTest("a test reached for the real display; pass an environ that "
                                      "names a test X server")
            return real(environ, *args, **kwargs)
        return call

    monkeypatch.setattr(windowing, "backend", guarded(windowing.backend))


@pytest.fixture(autouse=True)
def _no_network_no_shared_cache(monkeypatch, tmp_path):
    """The Workshop brief reads a disk cache and, when allowed, the network. A
    test gets an empty cache of its own, and a fetch that was not injected fails
    the test instead of reaching steamcommunity.com."""
    monkeypatch.setenv("HOI4_CACHE_DIR", str(tmp_path / "hoi4-cache"))

    def refuse(*_args, **_kwargs):
        raise AssertionError("a test tried to fetch a Workshop page; inject opener=")

    monkeypatch.setattr("hoi4_harness.modcontext.workshop._default_open", refuse)


@pytest.fixture(autouse=True)
def _quick_responder_stop(monkeypatch):
    """play-ai's finish() gives each responder RESPONDER_STOP_S to stop by itself (#679); the
    tests' stand-in responders never read the quit file, so they get a short wait."""
    monkeypatch.setattr("hoi4_harness.play_session.RESPONDER_STOP_S", 0.3)


@pytest.fixture(autouse=True)
def _no_save_worker_left_over():
    """A sight that starts turns the process's save worker on (save_worker.enable, #930), and a
    big save then starts a child process. Both end with the test: the next one reads where it
    is, and no child outlives the test that started it."""
    from hoi4_harness import save_worker

    yield
    save_worker.enable(False)
    save_worker.close()


@pytest.fixture(autouse=True)
def _collector_left_as_it_is(monkeypatch):
    """A started sight that has read a save sets what its process holds aside from the
    collector's full passes, once per process (longlived.settle, #957). The tests' own process
    is left as it is; the tests of the settling switch it on for themselves and undo it."""
    monkeypatch.setenv("HOI4_GC_SETTLE", "0")


@pytest.fixture(autouse=True)
def _no_campaign_left_over(monkeypatch):
    """A test that runs ``baked`` marks a play session (world.begin_campaign); it ends with the
    test, so the next one's saves are judged by date alone again."""
    monkeypatch.setattr("hoi4_harness.world.CAMPAIGN", None, raising=False)


@pytest.fixture(autouse=True)
def _no_real_display(monkeypatch):
    """The click geometry is read from the user's settings and the live window; a
    test pins it (or injects the readers) instead of depending on this machine."""
    monkeypatch.setattr("hoi4_harness.adapters.input_driver.default_display_settings", lambda: None)
    monkeypatch.setattr("hoi4_harness.adapters.input_driver.client_rect", lambda: None)


@pytest.fixture(autouse=True)
def _no_playset_text_left_over():
    """The playset the model's texts are fitted to is process-wide (playset_text.use, #1159)."""
    from hoi4_harness import playset_text

    playset_text.use(None)
    yield
    playset_text.use(None)


@pytest.fixture(autouse=True)
def _no_playset_lists_left_over():
    """An install sets the playset's country tags and the installed faction file process-wide
    (modgen.use_playset_tags, faction_detail.bind_mod_dir, #1099); a test that installs a small
    fixture playset must not leave them to the next test."""
    yield
    from hoi4_harness import diplo_live, faction_detail, modgen, politics_live

    if diplo_live.bound().check:
        diplo_live.bind(diplo_live.base_table())        # #1184
    modgen.use_playset_tags(None)
    faction_detail.bind_mod_dir(None)
    politics_live.bind_mod_dir(None)


@pytest.fixture(autouse=True)
def _own_harness_home(monkeypatch, tmp_path_factory):
    """Nothing in a test may touch the real ~/.hoi4-harness (setup.json, players.json, chat)."""
    home = tmp_path_factory.mktemp("harness-home")
    monkeypatch.setenv("HOI4_HARNESS_HOME", str(home))
    monkeypatch.delenv("HOI4_CHAT", raising=False)


@pytest.fixture(autouse=True)
def _no_machine_dlc_state(monkeypatch):
    """The active DLC list is this machine's (the game's logs/system.log, written by every launch)
    and the console channel keeps the last playset's list in a module global. A test sees
    neither unless it builds them: a live launch on 2026-11-22 turned a fixture test's 7 takeable
    decisions into 6, and a channel built by one test folded another's quoted DLC names."""
    from hoi4_harness import dlc
    from hoi4_harness.adapters import console

    monkeypatch.setattr(console, "ACTIVE_DLCS", None)
    real = dlc.read_game_log
    tests_dir = Path(__file__).resolve().parent
    temp_dir = Path(tempfile.gettempdir()).resolve()

    def only_test_dirs(user_dir):
        if user_dir is None:
            return None
        where = Path(user_dir).resolve()
        if tests_dir in where.parents or temp_dir in where.parents or where == tests_dir:
            return real(user_dir)
        return None

    monkeypatch.setattr(dlc, "read_game_log", only_test_dirs)


@pytest.fixture(autouse=True)
def _no_real_game_memory(monkeypatch):
    """The campaign's memory guard reads the real hoi4.exe; a test injects a reader instead
    (a live game left running on this machine must not stop a fake campaign)."""
    monkeypatch.setattr("hoi4_harness.campaign.watch.process_private_gb", lambda _name: None)


@pytest.fixture(autouse=True)
def _no_real_idle_clock(monkeypatch):
    """The input guard and take-focus gate read the OS idle clock. A test never reads this
    machine's (a person typing during the run would fail it, and Linux CI has none, which reads
    as "someone is there"): it sees a keyboard idle for a long time, unless it injects a watch."""
    from hoi4_harness.rival import safety

    monkeypatch.setattr(safety, "system_input_watch",
                        lambda: safety.InputWatch(lambda: 0, lambda: 10 ** 9))


#: The game's NIntel block (1.20.2.1), copied from common/defines/00_defines.lua with each
#: define's line. test_fog_vendored_defines.py checks it against the installed game when there is one.
VENDORED_NINTEL = Path(__file__).parent / "fixtures" / "defines" / "nintel_1_20.json"


@functools.lru_cache(maxsize=1)
def _vendored_nintel() -> dict:
    return json.loads(VENDORED_NINTEL.read_text(encoding="utf-8"))


@pytest.fixture(autouse=True)
def _game_intel_table():
    """Every test reads fog through the game's own 1.20 intel table, the vendored copy, not
    whatever this machine has installed: without the game (CI) fog.load finds no defines and
    hides every foreign number, so the fog tests passed only where HOI4 is installed. A test
    that wants another table installs it with fog.use (or fog.load with a path) as before."""
    from hoi4_harness import fog

    fog.use(fog.from_values(_vendored_nintel()["values"]))
    yield
    fog.use(None)


@pytest.fixture(autouse=True)
def _fresh_fog_ledger():
    """fog.publish keeps the newest save's intel ledger per country for the whole process (one
    game per process in play); between tests it must not carry over."""
    from hoi4_harness import fog

    fog.forget()
    yield
    fog.forget()


@pytest.fixture(autouse=True)
def _no_fog_reading_carried_over():
    """The fog-of-war reading (micro/foe_sight.py, #840) is process-wide, published by any units
    source that reads a save. One test's reading must not gate the next test's front picture."""
    from hoi4_harness.micro import foe_sight

    foe_sight.clear()
    yield
    foe_sight.clear()


@pytest.fixture(autouse=True)
def _no_sight_reading_left_over():
    """#1150: a fog-of-war reading or war list published by one test (the fake game publishes
    one on every front tick) must not cut another test's enemy counts."""
    from hoi4_harness.micro import foe_sight

    foe_sight.clear()
    yield
    foe_sight.clear()


@pytest.fixture(autouse=True)
def _heavy_turns_of_its_own():
    """#1553: a process's heavy jobs take turns (heavy.py), and the turn is process-wide. Each
    test has its own: a turn that a thread of an earlier test still holds, or a line it left,
    never makes this test's jobs wait for it."""
    from hoi4_harness import heavy

    before, heavy.TURNS = heavy.TURNS, heavy.Turns()
    yield
    heavy.TURNS = before


@pytest.fixture(autouse=True)
def _model_turns_allowed_again():
    """#1607: a test that stops a seat refuses model turns for the whole process; the next test
    starts with them allowed."""
    yield
    from hoi4_harness.agent.llm import claude_session

    claude_session._STOPPED.clear()
