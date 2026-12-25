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
import time
import warnings
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

import input_ban  # noqa: E402


class RealInputInTest(AssertionError):
    pass


#: How long, in all, a test's leftover threads get to finish after it ends before they count.
THREAD_GRACE_S = 1.0


class ThreadLeftRunning(UserWarning):
    """A test ended with a harness thread of its own still running (#604)."""


def _harness_thread(thread: threading.Thread) -> bool:
    """A thread running harness code: its target (or the object a bound target belongs to, or the
    Thread subclass itself) comes from hoi4_harness."""
    target = getattr(thread, "_target", None)
    owners = [type(thread), target, getattr(target, "__self__", None)]
    owners.append(type(owners[-1]))
    return any((getattr(o, "__module__", None) or "").startswith("hoi4_harness") for o in owners)


def threads_left(before: set, grace_s: float = THREAD_GRACE_S) -> list:
    """The threads started since ``before`` that are still running once ``grace_s`` has passed."""
    left = [t for t in threading.enumerate() if t not in before and t.is_alive()
            and not isinstance(t, threading._DummyThread)]       # a foreign thread; cannot be joined
    deadline = time.monotonic() + grace_s
    for thread in left:
        thread.join(max(0.0, deadline - time.monotonic()))
    return [t for t in left if t.is_alive()]


@pytest.fixture(autouse=True)
def _a_no_thread_left_running(request):
    """A thread a test starts ends with the test (#604). One that outlives it runs on into the
    next tests: test_512 patches Path.read_text process-wide and counted a play session's
    game-pids poll reading pids.json, left running by test_327/test_329 (and test_481 the same
    way with builtins.open, #588). pytest orders autouse fixtures by name, so the ``_a_`` sorts it
    first and it is torn down after every other fixture.
    A non-daemon thread fails the test (it would also hold the process open at exit); a daemon
    thread running harness code is a ThreadLeftRunning warning naming the test and the thread."""
    before = set(threading.enumerate())
    yield
    left = threads_left(before)
    if not left:
        return

    def names(threads):
        return ", ".join(f"{t.name} ({getattr(t, '_target', None)!r})" for t in threads)

    blocking = [t for t in left if not t.daemon]
    if blocking:
        pytest.fail(f"{request.node.nodeid} left non-daemon threads running: {names(blocking)}; "
                    "stop or join them in the test's teardown", pytrace=False)
    harness = [t for t in left if _harness_thread(t)]
    if harness:
        warnings.warn(ThreadLeftRunning(f"{request.node.nodeid} left harness threads running: "
                                        f"{names(harness)}; stop them in the test's teardown"),
                      stacklevel=1)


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
