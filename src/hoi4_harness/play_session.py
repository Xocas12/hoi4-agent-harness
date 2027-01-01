"""``hoi4-harness play-ai``: play single player against LLM countries, set up in one go.

For someone who does not want to know how it works. Asked for what is missing (your country, the
AI countries), it:

1. checks HOI4 is installed and closed, and that Claude Code is there to run the models;
2. backs up the game's settings and adds the harness mod to the person's playset, last, after
   their own mods (``scripts/live_setup.py prepare``: the backup it makes is what step 7
   restores); every table the harness builds is built from that merged playset and stamped
   with its hash, and a start whose installed tables carry another hash is refused (wave 3d).
   ``--vanilla`` switches the playset to vanilla plus the harness mod instead (#332);
3. has each AI country write its plan, or reuses the one it wrote last time (``baked.py``), and
   compiles it into the mod;
4. starts one chat responder per AI country (it answers you and may write first) and the chat
   panel on the game window (``chat_overlay.py``);
5. launches HOI4 and says what to click. It clicks nothing itself, ever (no_input.py: an agent
   does not click): the person loads the save, or ``--continue-save`` has the game load it from
   its command line (``-continuelastsave``), with no menu at all;
6. waits for the game to close;
7. stops what it started and puts the settings back as they were;
8. asks each AI country for a short debrief in its own voice ("gg - here is what I was really
   doing", ``debrief.py``), written to ``debrief.md`` and printed; ``--no-debrief`` skips it.

Nothing is typed into the game. Everything of a session is in ``<runs>/play-<you>-vs-<ais>/``
(``~/.hoi4-harness/play/runs`` unless --runs or --user-dir says otherwise, not the working folder);
running the same matchup again reuses the plans, so a saved game can be continued. ``--new``
starts a new game: the last game's chat, plans and history move to ``<folder>.old-<time>`` and
the models plan from the bookmark alone (#384), as they do when ``--start`` names another bookmark.

The test mode (#339): ``--user-dir PATH`` makes PATH the user folder for everything (cli.py also
moves the session folder and the harness's own files under it), and ``--hook-docs`` launches
the game under the Frida Documents hook (``docs_hook.py``), its Documents a folder whose
``Paradox Interactive/Hearts of Iron IV`` is PATH, so the game never sees the real folder.
"""

from __future__ import annotations

import functools
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import wait as wait_futures
from pathlib import Path

from . import bundle, mod_coverage
from .responder_watch import MAX_RESTARTS

REPO = bundle.root()
#: What play-ai needs beside the package's code (bundle.py): in a wheel they are package data
#: (#1054, which replaces #713's clone-only rule), in a checkout they are the repository's.
INSTALL_PARTS = ("scripts/live_setup.py", "mod/llm_bridge")
INCOMPLETE = ("this installation of the harness is broken: {missing} is missing from {repo}. Run "
              "Install.cmd again (in a copy of the repository: pip install -e . in its folder).")


def install_problem(repo: Path | None = None) -> str | None:
    """The sentence that refuses a broken install, or None when its parts are there."""
    repo = REPO if repo is None else Path(repo)
    missing = [part for part in INSTALL_PARTS if not (repo / part).exists()]
    return INCOMPLETE.format(missing=", ".join(missing), repo=repo) if missing else None
GAME_EXE = "hoi4.exe"
#: How long the game waits for the responders to install their plans and open the chat (#328).
READY_CAP_S = 300.0
#: The responders install into the one mod in turn (baked.install_lock, #576): each country after
#: the first adds its install time (104 to 118 s offline) to the wait.
READY_PER_EXTRA_COUNTRY_S = 150.0


#: Seconds finish() gives the responders to stop by themselves (close(): the clock hold
#: released, the claude sessions closed) before it terminates them (#679).
RESPONDER_STOP_S = 10.0


def _size(path: Path) -> int:
    """A file's size in bytes; 0 when it is not there yet."""
    try:
        return path.stat().st_size
    except OSError:
        return 0


def ready_cap(countries: int) -> float:
    return READY_CAP_S + READY_PER_EXTRA_COUNTRY_S * max(0, countries - 1)
#: What ``baked --chat`` prints once its plan is installed and its chat is open (cli._baked_chat).
READY_LINE = "chat open:"
#: Seconds between two progress lines while the countries plan and while their helpers start
#: (#1093): a start that takes minutes says what it is doing, so it does not look hung.
PROGRESS_S = 10.0
#: The game's command line, hooked or not.
GAME_ARGS = ("-gdpr-compliant",)
#: The rig's switch for the edited-save checks (E0-E5 ruling): -debug_mode on the game's command
#: line only when play-ai gets --rig-debug-mode AND this is set to 1 (rig_debug_mode()).
RIG_DEBUG_ENV = "HOI4_RIG_DEBUG_MODE"
DEBUG_ARG = "-debug_mode"
#: Set by soak for its play-ai legs: a soak never runs with -debug_mode.
SOAK_LEG_ENV = "HOI4_SOAK_LEG"


def rig_debug_mode(asked: bool, *, hook_docs: bool, no_launch: bool,
                   environ=None) -> tuple[bool, str | None, bool]:
    """``(on, line, refuse)`` for play-ai's --rig-debug-mode: on only with the option, the rig's
    environment variable, a hooked test folder (never the real Documents folder) and outside a
    soak. ``line``: what to say; ``refuse``: stop instead of starting."""
    env = os.environ if environ is None else environ
    armed = env.get(RIG_DEBUG_ENV, "").strip() == "1"
    if not asked:
        if armed:
            return False, (f"{RIG_DEBUG_ENV}=1 is set but --rig-debug-mode was not given: the game "
                           "starts without -debug_mode"), False
        return False, None, False
    if not armed:
        return False, (f"--rig-debug-mode is for the test rig only and needs {RIG_DEBUG_ENV}=1 as "
                       "well"), True
    if env.get(SOAK_LEG_ENV, "").strip():
        return False, "--rig-debug-mode is refused in a soak run", True
    if not hook_docs or no_launch:
        return False, ("--rig-debug-mode starts the game with -debug_mode only under --hook-docs "
                       "(a test folder, never the real Documents folder)"), True
    return True, ("debug_mode is ON for this game: it starts with -debug_mode (rig only: "
                  f"--rig-debug-mode with {RIG_DEBUG_ENV}=1)"), False

def read_rig_inbox(path: Path) -> list[str]:
    """#1420: the console lines of a --rig-inbox file (blank lines and # comments skipped). Each
    must be an effect the inbox can carry in a country's scope (``eval_effect TAG = { ... }``); a
    state-scoped line (``eval_effect 358 = { ... }``) is refused: write it inside the country,
    ``eval_effect USA = { 358 = { ... } }``."""
    from .inbox import InboxError, to_script

    lines = [raw.strip() for raw in Path(path).read_text(encoding="utf-8").splitlines()
             if raw.strip() and not raw.strip().startswith("#")]
    if not lines:
        raise InboxError(f"{path} has no lines")
    for line in lines:
        tag, _script = to_script(line)
        if not tag[0].isalpha():
            raise InboxError(f"{line!r}: the inbox runs a batch in a country's scope, and {tag} is "
                             f"not a country; write it as eval_effect TAG = {{ {tag} = {{ ... }} }}")
    return lines


#: The game's own argument for "load the save continue_game.json names, skip the menus". Measured
#: in the overnight rig on 12-17 (docs/overnight.md): the save was running about 80 s after the
#: launch, with no input.
CONTINUE_ARG = "-continuelastsave"
#: The file in the user folder that names the save the game's Continue button loads.
CONTINUE_FILE = "continue_game.json"
#: The bookmark a matchup with no saved plan is planned for, unless --start says otherwise.
DEFAULT_START = "1936"
#: Free space on the drive of the user folder or the session folder: below WARN_GB play-ai says
#: so, below REFUSE_GB it does not start (autosaves are 70-90 MB each, and the game's memory needs
#: pagefile room; the overnight rig asks for 12 GB).
WARN_GB, REFUSE_GB = 10.0, 3.0


def default_runs_root() -> Path:
    """Where play-ai keeps its sessions without --runs or --user-dir: one fixed folder under the
    person's home (``<harness home>/play/runs``), not the folder play-ai happens to start in. A
    Continue from another folder, or from the desktop shortcut, then finds the same plans, chat and
    world tree, and nothing is written into a OneDrive-synced checkout."""
    from .home import home_dir

    return home_dir() / "play" / "runs"


#: play-ai --arm (#572): who plays the AI countries in a benchmark run.
ARMS = ("llm", "plain", "reflex")


def matchup_name(me: str | None, ais: list[str]) -> str:
    """The session folder's name for this matchup: ``play-<you>-vs-<ais>``."""
    mine = me.lower() if me else "none"
    return f"play-{mine}-vs-{'-'.join(t.lower() for t in ais)}"


def earlier_runs_roots(cwd: Path | None = None) -> list[Path]:
    """The folders play-ai kept its sessions in before default_runs_root: ``runs`` under the
    folder it was started in, and ``runs`` in the checkout (the old desktop shortcut started there)."""
    found: list[Path] = []
    for folder in (Path.cwd() if cwd is None else Path(cwd), REPO):
        candidate = Path(folder) / "runs"
        if all(candidate.resolve() != seen.resolve() for seen in found):
            found.append(candidate)
    return found


def _last_touched(folder: Path) -> float:
    times = [folder.stat().st_mtime]
    for child in folder.iterdir():
        try:
            times.append(child.stat().st_mtime)
        except OSError:
            pass
    return max(times)


def choose_runs_root(root: Path, name: str, *, new: bool = False, earlier: list[Path] | None = None,
                     out: Callable[[str], None] = print) -> Path:
    """The session root for matchup ``name`` when no --runs was given. ``root`` (the default) when it
    has this matchup's session, or with --new; otherwise the earlier folder that has one (the newest,
    when several do), so a Continue after the move keeps its plans, chat and world tree instead of
    starting a 1936 game over a 1939 save. Every earlier session not used is named, with the way
    back to it."""
    root = Path(root)
    earlier = earlier_runs_roots() if earlier is None else earlier
    found = [Path(c) for c in earlier
             if (Path(c) / name).is_dir() and Path(c).resolve() != root.resolve()]
    chosen = root
    if found and not new and not (root / name).is_dir():
        chosen = max(found, key=lambda c: _last_touched(c / name))
        out(f"Continuing the session in {chosen / name}, kept there by an earlier play-ai. "
            f"Add --new to start a new game in {root} instead.")
    for other in found:
        if other is not chosen:
            out(f"A session for this matchup is also in {other / name}. This run does not use it. "
                f'To continue that one, add --runs "{other}" (it is not moved).')
    return chosen


def use_runs_root(runs: Path, environ=None) -> None:
    """The world tree and the run folder under ``runs`` for this process and what it starts, as
    the test mode does (use_user_dir). They are set, not defaulted: a HOI4_TREE_ROOT or
    HOI4_RUN_DIR left in the shell by another rig must not point this session at another
    campaign's world tree while its files go to ``runs``."""
    environ = os.environ if environ is None else environ
    environ["HOI4_TREE_ROOT"] = str(Path(runs) / "world")
    environ["HOI4_RUN_DIR"] = str(runs)


def _span(seconds: float) -> str:
    """``45 s``, ``2 min 05 s``."""
    seconds = max(0, int(seconds))
    return f"{seconds} s" if seconds < 60 else f"{seconds // 60} min {seconds % 60:02d} s"


def _tell_calls(client, tell) -> None:
    """Have ``client`` say when a call to the model starts and ends (the progress line of the
    planning wait). A client that takes no attribute is left as it is."""
    inner = getattr(client, "complete", None)
    if inner is None:
        return

    def complete(*args, **kwargs):
        tell("waiting for its model")
        try:
            return inner(*args, **kwargs)
        finally:
            tell("reading its model's answer")

    try:
        client.complete = complete
    except (AttributeError, TypeError):
        pass


class LaunchRefused(RuntimeError):
    """The game was not started (or was killed at once): the session ends without playing."""


def find_save(user_dir: Path, name: str) -> Path | None:
    """The save ``name`` (as the game lists it, with or without ``.hoi4``) in the user folder's
    ``save games``, or None. A path is refused: the game loads from its own folder only."""
    if not name or Path(name).name != name:
        raise ValueError(f"{name!r}: give the save's name as the game lists it, not a path")
    folder = Path(user_dir) / "save games"
    for candidate in (folder / name, folder / f"{name}.hoi4"):
        if candidate.is_file():
            return candidate
    return None


def write_continue(user_dir: Path, save: Path, keep: Path | None = None) -> Path:
    """Point the game's Continue at ``save``: ``continue_game.json`` in the user folder, as the
    game writes it (the overnight rig's writer, scripts/overnight.py, measured with P2). The
    file that was there is copied to ``keep`` first. Returns the file written."""
    target = Path(user_dir) / CONTINUE_FILE
    if keep is not None and target.is_file():
        Path(keep).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(target, keep)
    target.write_text(json.dumps(
        {"title": save.stem, "desc": "", "date": time.strftime("%a %b %d %H:%M:%S %Y\n"),
         "filename": save.name, "is_remote": False}, indent=1), encoding="utf-8")
    return target


def real_user_roots() -> list[Path]:
    """The person's own folders a test-mode user folder must stay out of (#339): their Documents
    folders and every place the game's real user folder may be (paths.default_game_dirs, which
    ignores ``HOI4_USER_DIR``)."""
    from . import docs_hook, paths

    return [*docs_hook.real_documents_roots(), *paths.default_game_dirs()]


def check_user_dir(user_dir: Path, real_roots=None) -> None:
    """HookError when ``user_dir`` is, is inside, or contains one of the person's own folders:
    the test mode would then write into the real Documents (#339)."""
    from . import docs_hook

    real = docs_hook.overlapping(Path(user_dir).resolve(),
                                 real_user_roots() if real_roots is None else real_roots)
    if real is not None:
        raise docs_hook.HookError(f"{user_dir} overlaps your own folder {real}: use a folder "
                                  "outside Documents, with copies of the files")


def hook_docs_folder(user_dir: Path, *, real_roots=None, make_junction=None, create: bool = True) -> Path:
    """The Documents folder the hooked game is given (#339): its ``Paradox Interactive/Hearts of
    Iron IV`` is ``user_dir``. A user folder already at that place has its grandparent; any other
    gets ``<user_dir>-docs`` beside it, with a junction to ``user_dir`` (made only with
    ``create``: the pre-flight check makes nothing). HookError for a folder that overlaps the
    person's Documents (docs_hook.check_docs_path), or a junction that cannot be made."""
    from . import docs_hook

    user_dir = Path(user_dir).resolve()
    tail = [part.lower() for part in docs_hook.GAME_SUBDIR.parts]
    if [part.lower() for part in user_dir.parts[-2:]] == tail:
        docs = user_dir.parents[1]
        docs_hook.check_docs_path(docs, real_roots)
        return docs
    docs = user_dir.parent / f"{user_dir.name}-docs"
    docs_hook.check_docs_path(docs, real_roots)
    if create:
        try:
            docs_hook.ensure_docs(docs, user_dir, make_junction=make_junction)
        except OSError as exc:
            raise docs_hook.HookError(f"could not make {docs / docs_hook.GAME_SUBDIR}: {exc}") from exc
    return docs


#: Variables that point the harness at a log, save or console folder of their own: the test mode
#: drops them, so everything is read from its user folder (#339).
FOLDER_ENV = ("HOI4_SAVE_DIR", "HOI4_LOG_PATH", "HOI4_CONSOLE_DIR")


def use_user_dir(user_dir: Path, runs: Path, environ=None) -> None:
    """The test mode (#339): ``user_dir`` for this process and everything it starts (the
    responders and the overlay inherit the environment): the user folder outright
    (``HOI4_USER_DIR``), the harness's own small files (``HOI4_HARNESS_HOME``, unless set) under
    it, the LLM's world view (``HOI4_TREE_ROOT``) and the run folder under ``runs``."""
    from .paths import USER_DIR_ENV

    environ = os.environ if environ is None else environ
    environ[USER_DIR_ENV] = str(user_dir)
    environ.setdefault("HOI4_HARNESS_HOME", str(Path(user_dir) / "harness-home"))
    environ.setdefault("HOI4_TREE_ROOT", str(Path(runs) / "world"))
    environ.setdefault("HOI4_RUN_DIR", str(runs))
    for name in FOLDER_ENV:
        environ.pop(name, None)


def decisions_text(settings: dict) -> str:
    from . import decisions

    return decisions.text(settings)


def kill_pid(pid: int) -> None:
    """End ``pid`` and its children (the hooked game, before its helper)."""
    from . import plat

    if not plat.is_windows():
        from .plat import process

        process.kill_game(pid)             # the game's own process group (the shim's session)
        return
    subprocess.run(["taskkill", "/PID", str(int(pid)), "/T", "/F"], capture_output=True, timeout=30,
                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


class HelperJob:  # pragma: no cover - Windows kernel object
    """A Windows job object with KILL_ON_JOB_CLOSE (#374): the helpers put in it (responders, the
    overlay) end when this process does, however it ends: a closed console window or a crash
    skips ``finish``. The game is never put in it. Off Windows, or when the job cannot be made,
    ``add`` does nothing and returns False (``finish`` still terminates the helpers)."""

    def __init__(self):
        self.handle = None
        if sys.platform != "win32":
            return
        try:
            import ctypes
            from ctypes import wintypes

            k = ctypes.WinDLL("kernel32", use_last_error=True)
            k.CreateJobObjectW.restype = wintypes.HANDLE
            k.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
            k.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p,
                                                  wintypes.DWORD]
            k.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
            k.CloseHandle.argtypes = [wintypes.HANDLE]

            class Basic(ctypes.Structure):
                _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64),
                            ("PerJobUserTimeLimit", ctypes.c_int64), ("LimitFlags", wintypes.DWORD),
                            ("MinimumWorkingSetSize", ctypes.c_size_t),
                            ("MaximumWorkingSetSize", ctypes.c_size_t),
                            ("ActiveProcessLimit", wintypes.DWORD), ("Affinity", ctypes.c_size_t),
                            ("PriorityClass", wintypes.DWORD), ("SchedulingClass", wintypes.DWORD)]

            class Io(ctypes.Structure):
                _fields_ = [(n, ctypes.c_uint64) for n in ("r", "w", "o", "rb", "wb", "ob")]

            class Extended(ctypes.Structure):
                _fields_ = [("Basic", Basic), ("Io", Io), ("ProcessMemoryLimit", ctypes.c_size_t),
                            ("JobMemoryLimit", ctypes.c_size_t),
                            ("PeakProcessMemoryUsed", ctypes.c_size_t),
                            ("PeakJobMemoryUsed", ctypes.c_size_t)]

            job = k.CreateJobObjectW(None, None)
            if not job:
                return
            info = Extended()
            info.Basic.LimitFlags = 0x2000           # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
            if not k.SetInformationJobObject(job, 9, ctypes.byref(info), ctypes.sizeof(info)):
                k.CloseHandle(job)
                return
            self.k, self.handle = k, job             # never closed: it closes when we exit
        except (OSError, AttributeError):
            self.handle = None

    def add(self, child) -> bool:
        """Only a real ``subprocess.Popen`` this process started, by the process handle Popen holds,
        never by PID: a PID can name another process (a test's stand-in child, or a PID Windows
        gave out again), and the job kills whatever is in it when play-ai exits."""
        handle = getattr(child, "_handle", None) if isinstance(child, subprocess.Popen) else None
        if not self.handle or not handle or child.poll() is not None:
            return False
        return bool(self.k.AssignProcessToJobObject(self.handle, int(handle)))


@functools.cache
def _live_setup():
    """``scripts/live_setup.py`` as a module (the tested prepare/restore with backups), loaded once
    so its ``SetupError`` is one class for every caller."""
    path = REPO / "scripts" / "live_setup.py"
    spec = importlib.util.spec_from_file_location("hoi4_live_setup", path)
    if spec is None or spec.loader is None:
        raise RuntimeError(install_problem() or f"{path} could not be loaded")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def vanilla_dlc_load(text: str) -> str:
    """``dlc_load.json`` with the harness mod as the only mod (DLC choices kept)."""
    data = json.loads(text) if text and text.strip() else {}
    data["enabled_mods"] = ["mod/llm_bridge.mod"]
    data.setdefault("disabled_dlcs", [])
    return json.dumps(data, indent=4)


def ask_countries(countries: list[tuple[str, str]], ask: Callable[[str], str] = input,
                  say: Callable[[str], None] = print) -> tuple[str, list[str]]:
    """The two questions, in words: your country, and the AI countries."""
    names = dict(countries)
    majors = [t for t in ("GER", "SOV", "ENG", "FRA", "USA", "ITA", "JAP", "CHI", "POL") if t in names]
    say("Some countries: " + ", ".join(f"{t} ({names[t]})" for t in majors))

    def pick(question: str, many: bool) -> list[str]:
        while True:
            raw = ask(question).strip()
            tags = [t.strip().upper() for t in raw.replace(";", ",").split(",") if t.strip()]
            for i, tag in enumerate(tags):
                if tag not in names:                       # a name instead of a tag
                    found = [t for t, n in countries if n.lower() == tag.lower()]
                    if found:
                        tags[i] = found[0]
            bad = [t for t in tags if t not in names]
            if tags and not bad and (many or len(tags) == 1):
                return tags
            say(f"Not understood: {raw!r}. Use a country tag like GER or a full name."
                + ("" if many else " One country."))

    me = pick("Which country will you play? ", many=False)[0]
    while True:
        ais = pick("Which countries should the AI play? (comma separated, e.g. SOV) ", many=True)
        if me not in ais:
            return me, ais
        say("That one is yours: pick other countries for the AI.")


def role_text(overrides: dict) -> str:
    from .role_models import to_text

    return to_text(overrides)


class Session:
    """``me``: the person's country, or None when only LLM countries play (``ais`` all of them).
    One responder process per AI country (``baked --chat``), each told every LLM tag; the
    overlay opens on Everyone (global). ``spectate``: the person also sees the LLM countries'
    private lines (the overlay's Overheard, HOI4_CHAT_SPECTATE)."""

    def __init__(self, me: str | None, ais: list[str], *, game_dir: Path, user_dir: Path,
                 run_root: Path, model: str = "sonnet", instructions: dict[str, str] | None = None,
                 briefs: dict[str, str] | None = None,
                 new: bool = False, out: Callable[[str], None] = print,
                 running: Callable[[], bool] | None = None, spawn=subprocess.Popen,
                 launch_game: bool = True, spectate: bool = False, chat_model: str = "haiku",
                 live_channel: bool = False, start: str | None = None, hook_docs: bool = False,
                 talk: str = "normal", kill: Callable[[int], None] = kill_pid,
                 clock: Callable[[], float] = time.monotonic,
                 sleep: Callable[[float], None] = time.sleep, find_games=None, job=None,
                 free_bytes: Callable[[Path], int] | None = None,
                 debrief: bool = True, debrief_factory=None, debrief_cap_s: float | None = None,
                 vanilla: bool = False, decide: dict | None = None,
                 clock_owner: str | None = None, command_dll: Path | None = None,
                 clock_hold: str = "pause", command_route: str | None = None,
                 continue_save: str | None = None, role_models: dict | None = None,
                 arm: str = "llm", control: str | None = None, pause: str | None = None,
                 fresh_save: str | None = None, answer_ticks: str = "uncertain",
                 warmup: bool = False, debug_mode: bool = False,
                 rig_inbox: list[str] | None = None):
        self.me, self.ais = (me.upper() if me else None), [t.upper() for t in ais]
        #: rig only (rig_debug_mode): -debug_mode on the game's command line
        self.debug_mode = bool(debug_mode)
        #: #1420, rig only: console lines written into the inbox after modgen, before the game
        #: starts, for its first day; only with debug_mode (cli checks the same guards)
        self.rig_inbox = list(rig_inbox or []) if debug_mode else []
        self.rig_inbox_written = False
        #: #1093: read each country's start ahead in its own process while its model plans
        #: (start_warmup.py). play-ai turns it on; ``HOI4_START_WARMUP=0`` turns it off.
        from . import start_warmup

        self.warmup = bool(warmup) and os.environ.get(start_warmup.ENV, "1") != "0"
        #: tag (or start_warmup.SHARED) -> the warm-up's handle, while this session has one.
        self.warm: dict = {}
        #: tag -> (what its planning thread is doing, or a function that says it; since when).
        self._doing: dict[str, tuple] = {}
        self.progress_s = PROGRESS_S
        #: play-ai --role-model / --models-config (role_models.py): passed to every responder.
        self.role_models = dict(role_models or {})
        #: play-ai --continue-save: the game loads a save from its command line, so nobody walks
        #: the menus. None: off (the person loads or starts the game). "": the save the game's
        #: own Continue names. A name: that save, written into continue_game.json before launch.
        self.continue_save = continue_save
        if arm not in ARMS:
            raise ValueError(f"arm {arm!r}: one of {', '.join(ARMS)}")
        #: play-ai --arm (#572, the benchmark): llm, the model plays (the default); plain, no model
        #: and no plan, the game's own AI runs the countries; reflex, an empty plan installed (the
        #: mod marks the country and runs its reflexes) and no model. plain and reflex start no
        #: responder, no chat panel and no debrief.
        self.arm = arm
        from .multi_llm import slots_from_env

        #: The session's model slots (multi_llm.ModelSlots, #576): HOI4_MODEL_SLOTS or one per
        #: LLM country, at least two, at most a quarter of the CPUs.
        self.slots = slots_from_env(len(set(self.ais)))
        #: play-ai --vanilla: the game runs vanilla plus llm_bridge (#332), not the person's mods.
        self.vanilla = vanilla
        #: play-ai --decide (decisions.py, #477): who makes each of the five choices.
        from . import decisions

        self.decide = dict(decide) if decide is not None else decisions.default()
        #: Who owns the game clock (clock.owner_for, #481): the person when one plays, unless
        #: play-ai was started with --clock harness. Only the harness's clock is ever held.
        from . import clock as game_clock

        self.clock_owner = game_clock.owner_for(me or None, clock_owner)
        #: A built llmb_cmd.dll (play-ai --command-dll), or None: no command route, no clock hold.
        #: play-ai may pass a build still running (cli._DllBuild, with ``result()``): it is
        #: resolved after the plans (:meth:`settle_dll`), so the build adds no start-up time.
        self._dll_build = command_dll if hasattr(command_dll, "result") else None
        self._command_dll = (None if self._dll_build is not None
                             else Path(command_dll) if command_dll else None)
        self.clock_hold = clock_hold
        #: The pause setting as play-ai resolved it (pausing.py, #854): what each responder is
        #: given; None (an older caller): ``clock_hold`` is passed as it is.
        self.pause = pause
        #: Kinds carried through the command DLL (``baked --command-route``): production (#502),
        #: fronts (#530).
        self.command_route = command_route
        #: play-ai --fresh-save (#1082): passed to every responder; None: theirs (off in every game, #1199).
        self.fresh_save = fresh_save
        #: play-ai --answer-ticks (#1232): the diplomacy window's yes and no marks (answer_ticks.py).
        self.answer_ticks = answer_ticks
        #: The control profile's canonical text (control_profile.Profile.text, #641), passed to
        #: every responder as ``baked --control``. None: the responders resolve their own.
        self.control = control
        #: The mod folders the game will load, in order (llm_bridge not among them), and the hash
        #: of that playset (playset_files.playset_hash); set by prepare_playset.
        self.mod_folders: list[Path] = []
        self.playset_hash: str | None = None
        self.spectate, self.chat_model, self.live_channel = spectate, chat_model, live_channel
        #: play-ai --talk, passed to every responder (initiative.TALK).
        self.talk = talk or "normal"
        self.game_dir, self.user_dir = Path(game_dir), Path(user_dir)
        self.model, self.instructions, self.new = model, instructions or {}, new
        #: play-ai --brief (#467): tag -> brief file, "*" for every AI country.
        self.briefs = briefs or {}
        self.out, self.spawn, self.launch_game = out, spawn, launch_game
        #: The post-game debrief (debrief.py): on unless --no-debrief; only after a game launched.
        self.debrief, self.debrief_factory, self.debrief_cap_s = debrief, debrief_factory, debrief_cap_s
        self.played = False
        self.running = running or game_running
        self.free_bytes = free_bytes or (lambda path: shutil.disk_usage(path).free)
        self.dir = Path(run_root).resolve() / matchup_name(self.me, self.ais)
        from .baked import start_text

        #: start None (no --start): the bookmark the saved plans were written for, so a Continue
        #: keeps them; 1936 for a matchup without one, or with --new (a new game).
        self.start_given = start is not None
        self.start = str(start) if start is not None else self.saved_start() or DEFAULT_START
        start_text(self.start)                     # refuse an unknown bookmark before anything runs
        self.mod_dir = self.user_dir / "mod" / "llm_bridge"
        #: This matchup's own chat (#329): a new game does not open on another game's talk.
        self.chat = self.dir / "chat.jsonl"
        self.children: list[subprocess.Popen] = []
        #: tag -> (responder process, its chat.out, the size of chat.out before it started).
        self.responders: dict[str, tuple[subprocess.Popen, Path, int]] = {}
        #: The responders' watchdog (responder_watch.ResponderWatch), made by start_helpers.
        self.watch = None
        self.backup: str | None = None
        #: Test mode (#339): the game starts under the Documents hook; its report and the game's pid.
        self.hook_docs, self.kill, self.clock, self.sleep = hook_docs, kill, clock, sleep
        #: The kill-on-close job the helpers go in (#374); made when they start.
        self.job = job
        self.hook: dict | None = None
        self.hook_game_pid: int | None = None
        #: The helper's status file: its ``spawned`` row names the game before any rewrite does.
        self.hook_status: Path | None = None
        #: The session's pids.json (#354): the game rows the responders' live channel attaches to.
        from .session_pids import GamePids, list_processes

        self.game_pids = GamePids(self.dir / "pids.json", since=time.time(),
                                  find=find_games or list_processes, user_dir=self.user_dir)

    def saved_start(self) -> str | None:
        """The bookmark this matchup's saved plans were written for (the first AI's that has one),
        None without a saved plan or with --new."""
        if self.new:
            return None
        from . import baked

        for tag in self.ais:
            was = baked.saved_start(self.dir / tag.lower())
            if was is not None:
                return was
        return None

    # --- steps -----------------------------------------------------------------------------

    def check_disk(self) -> list[str]:
        """The free-space check: a line for the person below WARN_GB, a problem below REFUSE_GB."""
        lowest = None
        for folder in (self.user_dir, self.dir):
            where = Path(folder)
            while not where.exists() and where.parent != where:
                where = where.parent              # the session folder may not exist yet
            try:
                free = self.free_bytes(where)
            except OSError:
                continue
            if lowest is None or free < lowest[0]:
                lowest = (free, where)
        if lowest is None:
            return []
        free_gb, where = lowest[0] / 1024 ** 3, lowest[1]
        drive = where.anchor or str(where)
        from . import plat

        bin_, temp = (("the Recycle Bin", "%TEMP%") if plat.is_windows() else ("the Trash", "/tmp"))
        clear = (f"Free some space on {drive}: empty {bin_}, delete old saves in "
                 f"{self.user_dir / 'save games'} and old sessions under {self.dir.parent}, and "
                 f"clear {temp}.")
        if free_gb < REFUSE_GB:
            return [f"only {free_gb:.1f} GB free on {drive} (play-ai needs {REFUSE_GB:.0f} GB, "
                    f"{WARN_GB:.0f} GB for a long game): a save would fail or the game crash. {clear}"]
        if free_gb < WARN_GB:
            self.out(f"Warning: only {free_gb:.1f} GB free on {drive}. A long game's autosaves and "
                     f"memory can fill it, and then a save fails or the game crashes. {clear}")
        return []

    def country_tags(self) -> set[str] | None:
        """#887: the country tags of the playset this game loads (vanilla with --vanilla, else
        the install plus the person's enabled mods), or None when it cannot be read."""
        from .identifiers import Playset
        from .playset_files import enabled_mod_dirs

        try:
            mods = [] if self.vanilla else [m for m in enabled_mod_dirs(self.user_dir)[1]
                                            if Path(m).is_dir()]
            playset = Playset.from_paths(self.game_dir, mods)
            tags: set[str] = set()
            for path in playset.layered("common/country_tags"):
                text = re.sub(r"#[^\n]*", "", path.read_text(encoding="utf-8-sig", errors="replace"))
                tags |= set(re.findall(r"(?m)^\s*([A-Z0-9]{3})\s*=", text))
        except (OSError, ValueError):
            return None
        return tags or None

    def check(self) -> list[str]:
        from .multi_llm import check_countries, unknown_countries

        problems = check_countries(self.me, self.ais)
        if not problems:
            problems += unknown_countries(self.me, self.ais, self.country_tags())
        problems += self.check_disk()
        broken = install_problem()
        if broken:
            problems.append(broken)
        from .plat import gamepaths

        if not gamepaths.game_executable(self.game_dir).exists():
            problems.append(f"Hearts of Iron IV was not found in {self.game_dir}: pass the install "
                            "folder with --game-dir (`hoi4-harness platform` shows what was found)")
        if self.running():
            problems.append("Hearts of Iron IV is running: close it first")
        try:
            self.continue_target()                 # before the models plan, not after
        except LaunchRefused as exc:
            problems.append(str(exc))
        try:
            from .agent.llm.claude_cli import find_cli

            find_cli(None)
        except Exception:  # noqa: BLE001
            problems.append("Claude Code was not found: install it and sign in once "
                            "(https://claude.com/claude-code), then try again")
        from . import plat

        native = gamepaths.native_executable(self.game_dir) is not None
        if self.hook_docs and native and plat.current() == plat.MACOS:
            # No route was found that makes the macOS game use another Documents folder and can
            # be checked before it writes (docs/platforms.md): refused, not tried.
            problems.append("--hook-docs is not available on macOS: the game cannot be pointed at "
                            "a test folder there. Use --no-launch for a dry run")
        elif self.hook_docs:
            if not native and importlib.util.find_spec("frida") is None:
                problems.append("--hook-docs needs the frida package (pip install frida)")
            from .docs_hook import HookError

            try:
                hook_docs_folder(self.user_dir, create=False)
            except HookError as exc:
                problems.append(f"--hook-docs: {exc}")
        return problems

    def prepare_playset(self) -> None:
        live = _live_setup()
        before = {p.name for p in live.list_backups(self.user_dir)}
        from . import plat

        # DirectX 11 exists on Windows only: elsewhere the renderer line is left as it is (#469).
        keep = {} if plat.is_windows() else {"keep_renderer": True}
        try:
            live.prepare(self.user_dir, apply=True, expert_ai=False, repo_mod=REPO / "mod",
                         lister=live.list_processes, out=lambda line: None, game_dir=self.game_dir,
                         **keep)
        finally:
            # #677: the backup prepare made is known even when prepare failed after making it (a
            # locked settings.txt, Ctrl+C), so run() rolls the folder back from that one.
            try:
                after = [p.name for p in live.list_backups(self.user_dir) if p.name not in before]
            except OSError:
                after = []
            self.backup = after[-1] if after else None
        from .playset_files import enabled_mod_dirs, playset_hash, stale

        dlc = self.user_dir / "dlc_load.json"
        if self.vanilla:
            dlc.write_text(vanilla_dlc_load(dlc.read_text(encoding="utf-8") if dlc.exists() else ""),
                           encoding="utf-8")
            # and the bridge no longer names the person's mods as dependencies (#1071): a game
            # that loads none of them must not be told the bridge needs them
            live.declare_load_order(self.user_dir)
            # prepare built the playset files for the person's own mods; this game runs vanilla
            # (#332), so they are built again for it.
            line = live.regenerate_playset(self.user_dir, self.mod_dir, self.game_dir)
        else:
            # The person's playset (wave 3d): prepare kept their mods, in their order, and put
            # llm_bridge last, and it built the playset files for exactly those mods.
            line = "built by prepare"
        # #699: the AI mod's static strategies are allowed for this session's LLM countries only
        from . import ai_allowed

        ai_allowed.restrict(self.mod_dir, self.ais, replace=True)
        from . import answer_ticks

        self.out(answer_ticks.install(self.mod_dir, self.answer_ticks))     # #1232
        entries, folders = enabled_mod_dirs(self.user_dir)
        self.mod_folders = [f for f in folders if f.is_dir()]
        if stale(self.mod_dir, self.user_dir):
            # The installed probe, reserve and region ids are another playset's: front, reserve
            # and region orders would point at wrong ids.
            raise live.SetupError(f"the AI mod's playset files were not rebuilt for "
                                  f"{'vanilla' if self.vanilla else 'your playset'} ({line})")
        self.playset_hash = playset_hash(self.game_dir, self.mod_folders)
        self.dir.mkdir(parents=True, exist_ok=True)
        (self.dir / "session.json").write_text(json.dumps(
            {"me": self.me, "ais": self.ais, "backup": self.backup, "spectate": self.spectate,
             "vanilla": self.vanilla, "mods": entries, "playset_hash": self.playset_hash,
             "decide": self.decide, "control": self.control, "arm": self.arm, "model_slots": self.slots,
             # the panel's connection line (connection.py): a country with the live channel is
             # connected only once its channel is ready
             "live_channel": bool(self.live_channel),
             # what `hoi4-harness clock` needs to reach this session's game (no key, no click)
             "clock_owner": self.clock_owner, "clock_hold": self.clock_hold, "pause": self.pause,
             "user_dir": str(self.user_dir),
             "command_dll": str(self._dll_known()) if self._dll_known() else None,
             "continue_save": self.continue_save,
             # where this launch's lines start in each chat.out (appended across launches): the
             # grader reads a leg's own span (rehearsal_grade.Run.chat_out)
             "chat_out_at": {tag.upper(): _size(self.dir / tag.lower() / "chat.out")
                             for tag in self.ais},
             "started": time.time()}, indent=2),
            encoding="utf-8")
        if self.vanilla:
            self.out(f"Your game settings are backed up ({self.backup}); the playset is now vanilla "
                     "plus the AI mod.")
        else:
            missing = len(entries) - len(self.mod_folders)
            mods = ", ".join(f.name for f in self.mod_folders) or "none"
            self.out(f"Your game settings are backed up ({self.backup}); the playset is yours "
                     f"({len(self.mod_folders)} mod(s): {mods}) with the AI mod loaded last."
                     + (f" {missing} enabled mod(s) were not found on disk and will not load."
                        if missing else ""))

    def check_tables(self, late=()) -> None:
        """Wave 3d: refuse to launch when the installed tables were built for another playset
        than the one the game will load (LaunchRefused, which restores the settings). ``late``:
        the countries whose responder never got ready (wait_ready): they post nothing, and the
        person was told their chat is off, so their leftover tables do not stop the game."""
        from .playset_files import check_installed, running_hash

        if self.playset_hash is None:
            return
        now = running_hash(self.user_dir, self.game_dir)
        if now != self.playset_hash:
            raise LaunchRefused("the mods in dlc_load.json changed while play-ai was setting up "
                                f"(playset {self.playset_hash}, now {now}): close the launcher "
                                "and start play-ai again")
        ready = [t for t in self.ais if t not in set(late or ())]
        why = check_installed(self.mod_dir, ready, now, live=self.live_channel)
        if why:
            raise LaunchRefused(why)

    def plans(self) -> None:
        from . import baked

        if self.arm != "llm":
            return self.arm_plans()

        watch = (self.me,) if self.me else ()

        # A country whose saved plan is for another bookmark starts a new game as surely as --new
        # does (#384): either way the last game's chat, plans and history leave the matchup first,
        # so no chat, speak or plan turn of the new game reads them.
        was_by = {tag: baked.saved_start(self.dir / tag.lower()) for tag in self.ais}
        moved = {tag: was for tag, was in was_by.items() if was is not None and was != self.start}
        was = self.saved_start()
        if not self.start_given and was is not None:
            self.out(f"Continuing the plans written for the {self.start} start (pass --start to plan "
                     "for another bookmark).")
        if not self.new:
            for tag, old in moved.items():
                self.out(f"{tag}'s saved plan was written for the {old} start, not {self.start}: "
                         "it writes a new one.")
        aside = None
        if self.new or moved:
            from .matchup_aside import set_aside_matchup

            why = ("a new game (play-ai --new)" if self.new else
                   f"a new game: the {self.start} start, not the {next(iter(moved.values()))} one")
            aside = set_aside_matchup(self.dir, why)
            if aside is not None:
                self.out(f"The last game's files in this matchup are set aside in {aside.folder}.")
                if aside.failed:
                    self.out("These could not be moved (in use, likely by a helper of an earlier "
                             "session that is still running) and the new game will see them: "
                             + ", ".join(aside.failed))

        from . import start_warmup

        def one(tag: str) -> str:
            other = self.me or next((t for t in self.ais if t != tag), "NONE")
            run_dir = self.dir / tag.lower()
            self._tell(tag, "reading the playset")
            # The merged playset's index (wave 3d): the person's mods in load order. Passed only
            # when there are mods, so a vanilla session builds exactly what it always did.
            channel = (baked.offline_channel(self.game_dir, tag, self.mod_folders) if self.mod_folders
                       else baked.offline_channel(self.game_dir, tag))
            told = self.instructions.get(tag)
            if told:
                run_dir.mkdir(parents=True, exist_ok=True)
                (run_dir / "instructions.txt").write_text(told, encoding="utf-8")
            elif (run_dir / "instructions.txt").exists():
                told = (run_dir / "instructions.txt").read_text(encoding="utf-8")
            from .situation import keep_brief, read_brief

            source = self.briefs.get(tag) or self.briefs.get("*")
            if source:
                keep_brief(run_dir, source)
            brief = read_brief(run_dir)
            try:
                plan = None if self.new else baked.load(run_dir, self.start)
            except baked.PlanUnreadable as exc:
                # An unreadable plan is not a missing one (#710): writing a fresh plan from the
                # bookmark would replace a mid-game plan. The session stops instead.
                raise LaunchRefused(f"{tag}'s saved plan is there but could not be read, so no new "
                                    f"plan is written over it: {exc}. Close whatever holds it "
                                    "(OneDrive, an antivirus) and start again, or pass --new to "
                                    "plan afresh on purpose.") from exc
            if self.new:
                # A new game starts a new world tree: the last one is moved aside, not read (#376).
                from .world_file import TREE_ROOT, set_aside

                set_aside(TREE_ROOT(tag, other), "a new game (play-ai --new)")
            if plan is None:
                from .agent.llm.claude_cli import ClaudeCliClient

                # Every plan written here is a new game's (#384): a saved plan for this bookmark
                # is kept above, and any other was set aside with its game. It sees the world of
                # the bookmark's start day when a save of that day exists (X2, #406), never the
                # newest save, which may be another game's.
                world, lookup, start_save = baked.start_context(
                    self.user_dir, self.game_dir, channel.index, tag, other, self.start,
                    keep_dir=run_dir, person=self.me is not None)
                if start_save is not None:
                    self.out(f"{tag} plans from the {self.start} start's world ({start_save.name}).")
                else:
                    self.out(f"{tag} plans from the bookmark alone: no text save of the {self.start} "
                             "start day was found to show it the start screen.")
                writer = self.role_models.get("planner", self.model)
                client = ClaudeCliClient(model=writer, timeout_seconds=900)
                from .usage_ledger import Recorder, client_hook

                client.on_usage = client_hook(Recorder(run_dir, tag), "planner", writer)
                _tell_calls(client, functools.partial(self._tell, tag))
                # what the model is shown is read by the country's warm-up, in its own process
                self._warm_wait(tag, tag, start_warmup.TEXTS)
                self._tell(tag, "reading its focus tree and situation")

                def before_compile() -> None:
                    self._warm_wait(tag, tag, start_warmup.COMPILE)
                    self._tell(tag, "compiling its plan")

                plan, compiled = baked.make_plan(client, channel, tag, other, request="",
                                                 instructions=told, world=world, lookup=lookup,
                                                 person=self.me is not None, start=self.start,
                                                 brief=brief, before_compile=before_compile)
                verb = "wrote its plan"
            else:
                self._warm_wait(tag, tag, start_warmup.COMPILE)
                self._tell(tag, "compiling its plan")
                compiled = baked.compile_plan(plan, tag, channel, watch)
                verb = "kept its plan from last time"
            # the event files no plan answers are composed once for every country, ahead
            self._warm_wait(tag, start_warmup.SHARED, start_warmup.EVENTS)
            self._tell(tag, "installing its plan")
            baked.install(compiled, self.mod_dir, tag)
            saved = run_dir / baked.PLAN_FILE
            replaced = aside.folder / tag.lower() / baked.PLAN_FILE if aside is not None else saved
            if verb == "wrote its plan" and replaced.exists():
                # The plan it replaces is kept (#327): a replan for the wrong bookmark is undone
                # by copying it back (with the rest of its game, from the set-aside folder).
                bak = saved.with_name(saved.name + ".bak")
                bak.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(replaced, bak)
                self.out(f"{tag}'s previous plan (for the {was_by[tag]} start) is kept in {bak}.")
            baked.save(run_dir, plan, compiled, self.start)
            self._tell(tag, None)
            return f"{tag} {verb}: {len(compiled.rules)} rules. {plan.get('summary', '')}"

        self.out("The AI countries are planning (a few minutes the first time)...")
        began = self.clock()
        self._doing = {tag: ("waiting for a model slot", began) for tag in self.ais}
        # a country that keeps its plan asks no model, so nothing is read ahead for one
        self.start_warmups(texts={tag for tag in self.ais
                                  if self.new or tag in moved or was_by.get(tag) is None})
        # the session's model slots (#576): with several countries the first plans queue for them
        with ThreadPoolExecutor(max_workers=max(1, min(len(self.ais), self.slots))) as pool:
            futures = [pool.submit(one, tag) for tag in self.ais]
            for future in futures:              # in the countries' order, as before
                while not future.done():
                    wait_futures([future], timeout=self.progress_s)
                    if not future.done():
                        self.out(self.planning_line(began))
                self.out(future.result())

    # --- #1093: the read-ahead and the progress lines ---------------------------------------

    def _tell(self, tag: str, doing) -> None:
        """What ``tag``'s planning thread does from now (None: it is done)."""
        self._doing[tag] = (doing, self.clock())

    def planning_line(self, began: float | None = None) -> str:
        """One line for the wait: what each country still planning is doing, and for how long."""
        now = self.clock()
        parts = []
        for tag in self.ais:
            doing, since = self._doing.get(tag, (None, now))
            if doing is None:
                continue
            if callable(doing):
                parts.append(f"{tag} is {doing()}")
            else:
                parts.append(f"{tag} is {doing} ({_span(now - since)})")
        took = f" ({_span(now - began)})" if began is not None else ""
        return f"Still planning{took}: " + ("; ".join(parts) or "finishing") + "."

    def start_warmups(self, texts=()) -> None:
        """Start the read-ahead (start_warmup.py): one process per AI country and one for what
        the countries share, unless an earlier start of this playset and code already read it
        all, and no more of them than this PC has memory and cores for
        (start_warmup.process_limit): what they share first, then the countries in their
        order. ``texts``: the countries that will ask their model (the others keep their plan
        and need no focus tree or situation text). Never raises: without it the start reads
        everything itself, as it did."""
        if not self.warmup or self.arm != "llm":
            return
        from . import gencache, start_warmup
        from .plat import process

        try:
            if not gencache.enabled():
                return
            ps = getattr(self, "playset_hash", None)
            env = dict(os.environ, PYTHONPATH=os.pathsep.join(
                [str(bundle.SRC), os.environ.get("PYTHONPATH", "")]).strip(os.pathsep))
            # the session's user folder, as for the responders (#335): the playset's DLC set is
            # read from it, and every cache key holds that set
            env["HOI4_USER_DIR"] = str(self.user_dir)
            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            self.dir.mkdir(parents=True, exist_ok=True)
            wanted = []
            for tag in [start_warmup.SHARED, *self.ais]:
                stages = start_warmup.stages_for(tag, texts=tag in set(texts),
                                                 live=bool(self.live_channel))
                if not start_warmup.done_before(ps, tag, self.start, stages):
                    wanted.append((tag, stages))
            limit = start_warmup.process_limit(len(wanted))
            left = [tag for tag, _stages in wanted[limit:] if tag != start_warmup.SHARED]
            if limit < len(wanted):
                self.out("(This PC has memory and cores free to read the game files ahead for "
                         f"{limit} of {len(wanted)}"
                         + (f": {', '.join(left)} read theirs as they start.)" if limit
                            else ": every country reads its own as it starts.)"))
            for tag, stages in wanted[:limit]:
                folder = self.dir if tag == start_warmup.SHARED else self.dir / tag.lower()
                folder.mkdir(parents=True, exist_ok=True)
                stage_file = folder / start_warmup.STAGE_FILE
                stage_file.unlink(missing_ok=True)
                argv = start_warmup.command(
                    sys.executable, tag, game_dir=self.game_dir,
                    mod_folders=getattr(self, "mod_folders", ()), start=self.start,
                    stage_file=stage_file, stages=stages, player=self.me, llm_tags=self.ais,
                    control=self.control, decide=decisions_text(self.decide),
                    command_route=self.command_route, playset_hash=ps)
                with (folder / "warmup.out").open("a", encoding="utf-8") as log:
                    child = self.spawn(argv, stdout=log, stderr=subprocess.STDOUT, env=env,
                                       creationflags=flags, **process.helper_popen_kwargs())
                self.children.append(child)
                if self.job is None:
                    self.job = HelperJob()
                self.job.add(child)
                self.warm[tag] = start_warmup.Handle(tag, child, stage_file, stages)
        except Exception as exc:  # noqa: BLE001 - a start without the read-ahead is only slower
            self.out(f"(The game files are not read ahead this time: {type(exc).__name__}: {exc})")

    def _warm_wait(self, tag: str, name: str, stage: str) -> bool:
        """Wait for ``stage`` of the warm-up ``name`` (a country's, or the shared one), on behalf
        of ``tag``'s planning thread: what the thread would read next is being read there, and
        two readers of the same files in turn are slower than one. True when the stage is done.
        Returns at once when there is no such warm-up or it has ended."""
        handle = self.warm.get(name)
        if handle is None:
            return False
        self._doing[tag] = (lambda: handle.doing() or "reading the playset", self.clock())
        try:
            return handle.wait(stage, sleep=self.sleep)
        except Exception:  # noqa: BLE001 - the thread reads for itself
            return False

    def arm_plans(self) -> None:
        """--arm plain or reflex: no model is asked. plain takes every plan file of these countries
        out of the mod, so the game's AI runs them unmarked; reflex installs an empty plan, so the
        mod marks them and its reflexes run with no rule of the model's."""
        from . import baked

        for tag in self.ais:
            if self.arm == "plain":
                gone = baked.uninstall(self.mod_dir, tag)
                self.out(f"{tag}: plain arm, no model and no plan ({len(gone)} plan file(s) removed).")
                continue
            channel = (baked.offline_channel(self.game_dir, tag, self.mod_folders) if self.mod_folders
                       else baked.offline_channel(self.game_dir, tag))
            plan = {"rules": [], "summary": "reflex arm: no model, an empty plan"}
            compiled = baked.compile_plan(plan, tag, channel, (self.me,) if self.me else ())
            baked.install(compiled, self.mod_dir, tag)
            self.out(f"{tag}: reflex arm, an empty plan installed and no model.")

    def start_helpers(self) -> None:
        from .plat import process

        if self.arm != "llm":
            # No responder and no panel: only the game's pids are followed (launch starts that).
            self.dir.mkdir(parents=True, exist_ok=True)
            self.game_pids.since = time.time()
            self.game_pids.reset()
            return

        from . import start_answers

        # no earlier session's start answers are read as this one's (#915)
        start_answers.clear(self.dir / tag.lower() for tag in self.ais)
        python = sys.executable
        windowless = Path(python).with_name("pythonw.exe")
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        # Off Windows: what ends a helper with play-ai where the OS has it (Linux), else nothing.
        more = process.helper_popen_kwargs()
        env = dict(os.environ, PYTHONPATH=os.pathsep.join(
            [str(bundle.SRC), os.environ.get("PYTHONPATH", "")]).strip(os.pathsep))
        if self.spectate:
            env["HOI4_CHAT_SPECTATE"] = "1"
        self.dir.mkdir(parents=True, exist_ok=True)
        if self.job is None:
            self.job = HelperJob()
        # The last session's game date is not this game's: the responders write it again once
        # they read the log, and until then a line is stamped with no date rather than an old one.
        from .chat import GAME_DATE_FILE

        (self.dir / GAME_DATE_FILE).unlink(missing_ok=True)
        # and the last game's country names (a cosmetic tag, an ideology) are not this game's
        from .playset_names import LIVE_NAME

        (self.dir / LIVE_NAME).unlink(missing_ok=True)
        env["HOI4_CHAT"] = str(self.chat)
        # The responders install into, and read, this session's user folder, not one they look up
        # again (#335): a lookup that disagreed wrote a dry run's plan into the real folder.
        env["HOI4_USER_DIR"] = str(self.user_dir)
        # every responder counts the same model slots (multi_llm.ModelSlots, #576)
        from .multi_llm import SLOTS_ENV

        env[SLOTS_ENV] = str(self.slots)
        # No game yet: the responders' live channel waits for the row launch() and its watcher
        # write (#354). Only a hoi4.exe created from now on can be this session's game.
        self.game_pids.since = time.time()
        self.game_pids.reset()
        from .chat import AlertFeed
        from .responder_watch import STOP_FILE, ResponderWatch

        # The watchdog (rehearsal 8): a responder that exits is reported here and started again;
        # the panel's alert strip is told only when it cannot be.
        self.watch = ResponderWatch(self.out, self.clock, alerts=AlertFeed(self.chat.parent / "alerts.jsonl"))
        for tag in self.ais:                       # one responder per AI country
            run_dir = self.dir / tag.lower()
            run_dir.mkdir(parents=True, exist_ok=True)
            # A stop marked deliberate in an earlier session does not hold for this one.
            (run_dir / STOP_FILE).unlink(missing_ok=True)
            argv = ([python, "-m", "hoi4_harness.cli", "baked", "--tag", tag]
                    + (["--player", self.me] if self.me else ["--no-person"])
                    + ["--llm-tags", ",".join(self.ais),
                       "--game-dir", str(self.game_dir), "--model", self.model, "--start", self.start,
                       "--chat-model", self.chat_model, "--run-dir", str(run_dir), "--chat",
                       "--chat-file", str(self.chat), "--mod-dir", str(self.mod_dir),
                       "--pid-file", str(self.game_pids.path)]
                    + (["--live-channel"] if self.live_channel else [])
                    + (["--talk", self.talk] if self.talk != "normal" else [])
                    + ["--decide", decisions_text(self.decide)]
                    + ["--clock", self.clock_owner, "--clock-hold", self.pause or self.clock_hold]
                    + (["--command-dll", str(self.command_dll)] if self.command_dll else [])
                    + (["--command-route", self.command_route] if self.command_route else [])
                    + (["--fresh-save", self.fresh_save] if self.fresh_save else [])
                    + (["--control", self.control] if self.control else [])
                    + (["--role-model", role_text(self.role_models)] if self.role_models else []))
            # #1093: the responder writes the start stage it has reached here (startup_clock), for
            # the progress line of wait_ready
            from .startup_clock import STAGE_ENV, STAGE_FILE

            (run_dir / STAGE_FILE).unlink(missing_ok=True)
            own = dict(env, **{STAGE_ENV: str(run_dir / STAGE_FILE)})
            child = self._spawn_responder(tag, argv, own, flags)
            # A restart runs while the game does: the responder keeps its queued live orders and
            # live-held rules rather than clearing them as at a launch (#676).
            self.watch.add(tag, child, functools.partial(self._spawn_responder, tag,
                                                         argv + ["--restarted"], own, flags),
                           run_dir / STOP_FILE, tail=functools.partial(self._tail, tag),
                           where=str(run_dir / "chat.out"))
        overlay = windowless if windowless.exists() else Path(python)
        err = (self.dir / "overlay.err").open("a", encoding="utf-8")
        from . import plat
        from .plat import gamepaths

        if not plat.is_windows() and gamepaths.native_executable(self.game_dir) is not None:
            # The native Linux and macOS game (#471): where no panel can follow its window
            # (Wayland, macOS by default, no display), the same command opens the chat as a
            # separate window, and the person is told.
            from .plat import windowing

            mode, why = windowing.overlay_plan()
            if windowing.session_kind() == windowing.NO_DISPLAY:
                self.out(f"No chat window can open: {why}. Use `hoi4-harness chat` in a terminal.")
            elif mode != windowing.OVERLAY:
                self.out(f"The chat opens as a separate window, not as a panel on the game: {why}.")
        # The overlay ends with this session (#374): it exits once play-ai is gone, follows only
        # this session's game (pids.json), and sits in the kill-on-close job with the responders.
        # It lists this session's countries, not the global registry's or the last game.log's,
        # and with one AI country it opens on that country's channel.
        panel = self.spawn(
            [str(overlay), "-m", "hoi4_harness.cli", "chat-overlay", "--to", self.overlay_channel(),
             "--chat", str(self.chat), "--parent-pid", str(os.getpid()),
             "--pid-file", str(self.game_pids.path)]
            + (["--me", self.me] if self.me else [])
            + ["--ai", ",".join(self.ais)]
            + (["--spectate"] if self.spectate else []),
            stdout=err, stderr=subprocess.STDOUT, env=env, creationflags=flags, **more)
        self.children.append(panel)
        self.job.add(panel)

    def _spawn_responder(self, tag: str, argv: list[str], env: dict, flags: int):
        """Start ``tag``'s responder (again, for the watchdog: the same command line and env); its
        output is appended to chat.out, and readiness and the exit report read from here on."""
        out = self.dir / tag.lower() / "chat.out"
        # chat.out is appended across sessions: readiness reads only what this one writes.
        offset = out.stat().st_size if out.exists() else 0
        # The child has its own handle once spawned: the parent's is closed, not kept per restart.
        with out.open("a", encoding="utf-8") as log:
            from .plat import process

            child = self.spawn(argv, stdout=log, stderr=subprocess.STDOUT, env=env, creationflags=flags,
                               **process.helper_popen_kwargs())
        self.children.append(child)
        self.job.add(child)
        self.responders[tag] = (child, out, offset)
        return child

    def _tail(self, tag: str) -> str:
        return "\n".join(self._written(tag).strip().splitlines()[-8:])

    def overlay_channel(self) -> str:
        """The channel the panel opens on: the AI country's in a 1v1 (what the person types goes
        to it), Everyone otherwise."""
        return self.ais[0] if len(self.ais) == 1 else "global"

    def _written(self, tag: str) -> str:
        """What ``tag``'s responder wrote to its chat.out in this session."""
        _, out, offset = self.responders[tag]
        try:
            with out.open("rb") as handle:
                handle.seek(offset)
                return handle.read().decode("utf-8", errors="replace")
        except OSError:
            return ""

    def wait_ready(self, cap: float | None = None, sleep: Callable[[float], None] = time.sleep,
                   clock: Callable[[], float] = time.monotonic) -> list[str]:
        """Wait until every responder has installed its plan and opened its chat (#328), so the
        game never reads a plan file being rewritten. A responder that exited first will never be
        ready: the wait ends without it, and the person is told its chat is off. The tags not
        ready, in order."""
        if cap is None:
            cap = ready_cap(len(self.responders))
        started = told = clock()
        while True:
            ready = {t for t in self.responders if READY_LINE in self._written(t)}
            gone = {t for t, (child, _, _) in self.responders.items()
                    if t not in ready and child.poll() is not None}
            if len(ready) + len(gone) == len(self.responders) or clock() - started >= cap:
                break
            if clock() - told >= self.progress_s:
                told = clock()
                self.out(self.helpers_line(ready, gone, told - started))
            sleep(2.0)
        late = [t for t in self.responders if t not in ready]
        for tag in late:
            tail = "\n".join(self._written(tag).strip().splitlines()[-8:]) or "(no output)"
            why = ("stopped before its chat opened" if tag in gone
                   else f"was not ready after {cap:.0f} s")
            after = (f"play-ai starts it again once the game runs (up to {MAX_RESTARTS} times); until "
                     f"then {tag} will not answer the chat" if tag in gone and self.launch_game
                     else f"you can play, but {tag} will not answer the chat")
            self.out(f"{tag}'s chat {why}: {after}. "
                     f"Its last lines ({self.responders[tag][1]}):\n{tail}")
        return late

    def record_mod(self) -> None:
        """#1283: what the installed mod allows each LLM country, kept in the session folder for
        ``soak grade`` and said before the game starts."""
        if not self.launch_game:
            return
        try:
            for line in mod_coverage.record(self.mod_dir, list(self.ais), self.dir):
                self.out("WARNING: " + line)
        except Exception as exc:  # noqa: BLE001 - a record; the launch goes on
            self.out(f"mod record not written ({type(exc).__name__}: {exc})")

    def compile_start_answers(self) -> None:
        """#915: the start answers the desks have by now into the files the game reads at launch,
        waiting at most start_answers.WAIT_S for countries still answering. Only countries whose
        desk asks them (it wrote start_answers.json before its chat opened). Any other arm only
        removes an earlier session's files, so they never steer a game-AI run."""
        if not self.launch_game:
            return
        from . import start_answers

        dirs = {tag: self.dir / tag.lower() for tag in self.responders
                if self.arm == "llm" and (self.dir / tag.lower() / start_answers.FILE).exists()}
        try:
            line = start_answers.compile_for_launch(self.mod_dir, dirs, clock=self.clock,
                                                    sleep=self.sleep, say=self.out)
            if dirs:
                self.out(line)
        except Exception as exc:  # noqa: BLE001 - the launch goes ahead with the plan as it was
            self.out(f"start answers: not written ({type(exc).__name__}: {exc}); they go live")

    def helpers_line(self, ready, gone, waited: float) -> str:
        """One line for the wait: which helpers are ready and what the others are at (#1093)."""
        from . import startup_clock

        parts = []
        for tag, (child, out, _offset) in self.responders.items():
            if tag in ready:
                parts.append(f"{tag} is ready")
            elif tag in gone:
                parts.append(f"{tag} has stopped")
            else:
                at = startup_clock.stage_now(out.parent / startup_clock.STAGE_FILE,
                                             getattr(child, "pid", None))
                parts.append(f"{tag} is {at or 'starting'}")
        return f"Waiting for the countries' helpers ({_span(waited)}): " + "; ".join(parts) + "."

    def game_args(self) -> tuple[str, ...]:
        """The game's command line: with --continue-save, the game's own "load the last save"."""
        return (GAME_ARGS + ((DEBUG_ARG,) if self.debug_mode else ())
                + ((CONTINUE_ARG,) if self.continue_save is not None else ()))

    def continue_target(self) -> Path | None:
        """The save --continue-save NAME names, or None for the game's own last save (no name)
        and when the flag is off. LaunchRefused when it cannot work: no such save, or no name
        and no ``continue_game.json`` for the game to read."""
        if self.continue_save is None:
            return None
        if not self.continue_save:
            if not (self.user_dir / CONTINUE_FILE).is_file():
                raise LaunchRefused(
                    f"--continue-save: {self.user_dir / CONTINUE_FILE} is missing, so the game has "
                    "no last save to continue: name the save (--continue-save NAME)")
            return None
        try:
            save = find_save(self.user_dir, self.continue_save)
        except ValueError as exc:
            raise LaunchRefused(f"--continue-save: {exc}") from exc
        if save is None:
            found = sorted((self.user_dir / "save games").glob("*.hoi4"),
                           key=lambda p: p.stat().st_mtime, reverse=True)
            raise LaunchRefused(
                f"--continue-save: no save {self.continue_save!r} in {self.user_dir / 'save games'}"
                f" (newest there: {', '.join(p.stem for p in found[:8]) or 'none'})")
        return save

    def point_continue(self) -> None:
        """--continue-save NAME: the game's Continue is pointed at that save before the launch.
        LaunchRefused when there is no such save (nothing was written, nothing was started)."""
        save = self.continue_target()
        if save is None:
            return
        self.dir.mkdir(parents=True, exist_ok=True)
        kept = self.dir / f"{CONTINUE_FILE}.before"
        kept.unlink(missing_ok=True)               # an earlier session's copy is not this one's
        write_continue(self.user_dir, save, keep=kept)
        self._continue_written = True
        self.out(f"The game will load {save.name} by itself ({CONTINUE_ARG}); the Continue it had "
                 f"is kept in {self.dir / (CONTINUE_FILE + '.before')}.")

    def restore_continue(self) -> None:
        """A launch that was refused after --continue-save NAME repointed the game's Continue:
        the file that was there is put back, so the person's Continue button loads their save."""
        kept, was = self.dir / f"{CONTINUE_FILE}.before", getattr(self, "_continue_written", False)
        if not was:
            return
        target = self.user_dir / CONTINUE_FILE
        try:
            if kept.is_file():
                shutil.copyfile(kept, target)
            else:
                target.unlink(missing_ok=True)     # there was none before
        except OSError as exc:
            self.out(f"Could not put {target} back ({exc}); the copy is {kept}.")
        self._continue_written = False

    def how_to_start(self) -> str:
        """What the person reads about getting into the game. play-ai clicks nothing."""
        if self.continue_save is not None:
            what = self.continue_save or "your last save"
            resume = ("  It opens paused. Unpause it yourself (space)"
                      + (f', or from a terminal: hoi4-harness clock resume --run "{self.dir}"'
                         if self.command_dll is not None and self.clock_owner == "harness" else "")
                      + ".\n")
            return (f"  The game loads {what} by itself: there is nothing to click. If it stops at "
                    "the main menu instead, load the save yourself.\n" + resume)
        if self.me:
            return (f"  New game: Single Player -> {self.start} -> {self.me}.   A saved game: Continue "
                    "(or Load).\n")
        return "  Only LLM countries play: start or load a game as an observer.\n"

    def launch(self) -> None:
        if self.launch_game and self.debug_mode:
            self.out("debug_mode is ON: the game starts with -debug_mode (rig only)")
        if self.launch_game:
            self.point_continue()
        if self.launch_game and self.hook_docs:
            self.launch_hooked()
            if self.hook_game_pid:
                self.game_pids.record(self.hook_game_pid)
        elif self.launch_game:
            from .plat import process

            # Windows: hoi4.exe and its arguments, as always. The native Linux and macOS build
            # goes through the launch shim, which on Linux lets this session (and nothing else)
            # read the game for the live channel; without the channel nothing is asked for.
            command = process.launch_command(self.game_dir, self.game_args(),
                                             tracer_pid=None if self.live_channel else 0)
            game = self.spawn(command, cwd=str(self.game_dir))
            if self.live_channel and command[1:2] == [str(process.SHIM)] and sys.platform == "darwin" \
                    and getattr(os, "geteuid", lambda: 1)() != 0:
                self.out("macOS: the live channel needs the game's task port, which macOS gives to "
                         "root or a debugger-entitled program only. play-ai asks for neither, so "
                         "expect it to be refused: the AI then plays from its plan, and a plan "
                         "revised in chat applies from the next launch (docs/platforms.md).")
            if command[1:3] == [str(process.SHIM), "any"]:
                self.out(f"Linux: {process.PTRACE_ANY_ENV}=1 is set, so for this run ANY program of "
                         "yours may read and write this game process (for hoi4-harness mem-probe "
                         "from another terminal). Unset it for ordinary play.")
            elif (self.live_channel and command[1:2] == [str(process.SHIM)]
                  and sys.platform.startswith("linux")):
                self.out("Linux: the game is started so that play-ai and the processes it starts (the "
                         "AI responders and their tools) may read and write its memory, which the "
                         "live channel needs; normally only a program's parent may. Nothing else on "
                         "the system is changed (docs/platforms.md); --no-live-channel skips it.")
            if isinstance(getattr(game, "pid", None), int):
                self.game_pids.record(game.pid)
        # Kept current while the session runs: a game started another way (--no-launch, the
        # launcher), one that exits (dead) and a relaunch (a new live row) (#354).
        self.game_pids.start()
        names = ", ".join(self.ais)
        self.out(
            ("\nHearts of Iron IV is starting.\n" if self.launch_game
             else "\n--no-launch: the game was not started; this is what the person would read.\n")
            + self.how_to_start()
            + "  The harness never clicks or types into the game or any window: what is not done "
              "through the game's own commands is yours to do.\n"
            + f"  Chat with {names}: the panel at the lower left of the game, or press Ctrl+Enter.\n"
            + f"  From a terminal: hoi4-harness chat --chat \"{self.chat}\" --to {self.ais[0]} \"...\"\n"
            "  Click the panel's title to switch country. They may write to you first.\n"
            "  When you are done, save and quit the game: this window then tidies up.\n")

    def launch_hooked(self) -> None:
        """Start the game through the Documents hook's helper (docs_hook.py), as the overnight rig
        and live_check do. LaunchRefused, the game killed, unless the helper reports a rewrite of
        the Documents folder within its timeout: an unhooked game would use the real folder."""
        from . import docs_hook, plat

        try:
            docs = hook_docs_folder(self.user_dir)
        except docs_hook.HookError as exc:
            raise LaunchRefused(f"--hook-docs: {exc}") from exc
        self.dir.mkdir(parents=True, exist_ok=True)
        from .plat import gamepaths

        if plat.current() == plat.LINUX and gamepaths.native_executable(self.game_dir):
            return self.launch_in_data_home(docs)
        status = self.dir / f"hook-{time.strftime('%Y%m%d-%H%M%S')}.jsonl"
        self.hook_status = status
        argv = docs_hook.helper_argv(docs_hook.helper_python(sys.executable), docs=docs, status=status,
                                     game_dir=self.game_dir, args=list(self.game_args()), src=bundle.SRC)
        helper = self.spawn(argv, cwd=str(bundle.SRC),
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        self.children.append(helper)
        got = docs_hook.wait_for_rewrite(status, clock=self.clock, sleep=self.sleep)
        self.hook = got.to_json() | {"status_file": str(status), "docs": str(docs)}
        self.hook_game_pid = int(got.game_pid) if got.game_pid else None
        if not got.rewrites:
            why = "; ".join(got.errors) or ("the helper killed the game" if got.killed_no_rewrite
                                            else "no rewrite reported")
            self.stop_hooked_game()
            raise LaunchRefused(f"the Documents hook did not report a rewrite ({why}): the game was "
                                f"stopped. The hook's record: {status}")
        self.out(f"Hearts of Iron IV runs under the Documents hook: its Documents folder is {docs}.")

    def launch_in_data_home(self, docs: Path) -> None:
        """The test mode on Linux (#469): the game finds its user folder under ``$XDG_DATA_HOME``,
        so it is started with that set to ``docs`` (whose ``Paradox Interactive/Hearts of Iron
        IV`` is the test folder). Whether it obeyed is then read from its open files: one under
        the test folder and, for five seconds more, none under the person's own, or the game is
        stopped and the launch refused. Unlike the Windows hook this is checked after the game
        has started and sees only files open when it looks: a game that ignored the variable
        runs for up to 30 seconds before it is stopped, and may have written by then."""
        from .plat import process

        env = dict(os.environ, XDG_DATA_HOME=str(docs))
        command = process.launch_command(self.game_dir, self.game_args(),
                                         tracer_pid=None if self.live_channel else 0)
        game = self.spawn(command, cwd=str(self.game_dir), env=env)
        self.hook_game_pid = game.pid if isinstance(getattr(game, "pid", None), int) else None
        verdict = "unknown"
        if self.hook_game_pid:
            verdict = process.wait_isolated(self.hook_game_pid, self.user_dir, real_user_roots(),
                                            clock=self.clock, sleep=self.sleep)
        self.hook = {"route": "XDG_DATA_HOME", "docs": str(docs), "verdict": verdict,
                     "game_pid": self.hook_game_pid}
        if verdict != "test":
            why = ("it opened a file in your own folder" if verdict == "real"
                   else "its open files never showed the test folder")
            self.stop_hooked_game()
            raise LaunchRefused(f"the game did not take the test folder ({why}): it was stopped")
        self.out(f"Hearts of Iron IV runs with its data home at {docs}: its user folder is "
                 f"{self.user_dir}.")

    def stop_hooked_game(self) -> None:
        """The hooked game first, its helper after: a helper that detaches first would leave the
        game asking Windows for the real Documents folder. Only while a game runs: a pid that
        exited may have been given to another process. Before the wait for a rewrite has returned
        (Ctrl+C, a timeout), the pid is the one the helper's ``spawned`` row names."""
        if self.hook_game_pid is None and self.hook_status is not None:
            from . import docs_hook

            pid = docs_hook.summarize(docs_hook.read_events(self.hook_status)).game_pid
            self.hook_game_pid = int(pid) if pid else None
        if self.hook_game_pid and self.running():
            try:
                self.kill(self.hook_game_pid)
            except (OSError, subprocess.SubprocessError):
                pass
        self.hook_game_pid, self.hook_status = None, None    # once: a later call kills nothing

    def wait(self, poll: float = 5.0, sleep: Callable[[float], None] = time.sleep) -> None:
        started = time.time()
        while not self.running() and time.time() - started < 120:
            self.check_responders()
            sleep(1.0)                             # the game takes a moment to appear
        watch = self.quit_watch()
        seen = False
        while self.running():
            seen = True
            self.check_responders()
            watch.poll()
            self.check_connection()
            sleep(poll)
        if seen:
            watch.ended()

    def quit_watch(self):
        """What the game does after the person may have quit (quit_watch): through the command
        DLL when this session has one, else only the time it closed."""
        from . import quit_watch

        probe = None
        if self.command_dll is not None:
            probe = quit_watch.dll_probe(self.game_pids.live, self.command_dll)
        return quit_watch.QuitWatch(self.out, probe, self.dir / "quit_watch.jsonl")

    def check_connection(self) -> None:
        """Say in this window when an LLM country has not connected (#1071: a KaiserreduX game
        ran 22 game days with neither connected, and nothing said so), and say it once more when
        they all have. Only a change is printed."""
        watch = getattr(self, "_connection", None)
        if watch is None:
            from .connection import Watch

            try:
                watch = Watch.for_session(self.dir, every=0.0) or False
            except Exception:  # noqa: BLE001 - the game goes on without the line
                watch = False
            self._connection, self._connection_said = watch, None
        if not watch:
            return
        try:
            line = watch.line()
        except Exception:  # noqa: BLE001
            return
        key = re.sub(r"\d+", "#", line) if line else None     # not again for each game day
        if key == self._connection_said:
            return
        if line:
            self.out(line)
        elif self._connection_said:
            self.out("The AI countries are connected: their orders reach the game.")
        self._connection_said = key

    def check_responders(self) -> None:
        """The watchdog's poll (responder_watch); never stops the wait."""
        watch = getattr(self, "watch", None)
        if watch is None:
            return
        try:
            watch.check()
        except Exception as exc:  # noqa: BLE001 - the game goes on without the watchdog
            self.out(f"The responder watchdog failed: {type(exc).__name__}: {exc}")

    def ask_responders_to_stop(self, wait_s: float | None = None,
                               sleep: Callable[[float], None] = time.sleep) -> None:
        """#679: each responder is asked to stop (its run folder's QUIT_FILE, and STOP_FILE so the
        watchdog does not start it again) and given ``wait_s`` to run its close(), which releases
        a clock hold it has on the game. Those still running after that are terminated."""
        from .responder_watch import QUIT_FILE, STOP_FILE

        running = []
        for tag, (child, _out, _offset) in list(getattr(self, "responders", {}).items()):
            if child.poll() is not None:
                continue
            run_dir = self.dir / tag.lower()
            try:
                run_dir.mkdir(parents=True, exist_ok=True)
                (run_dir / STOP_FILE).write_text("play-ai finish", encoding="utf-8")
                (run_dir / QUIT_FILE).write_text("play-ai finish", encoding="utf-8")
            except OSError:
                continue
            running.append(child)
        deadline = time.monotonic() + (RESPONDER_STOP_S if wait_s is None else wait_s)
        while running and time.monotonic() < deadline:
            running = [c for c in running if c.poll() is None]
            if running:
                sleep(0.2)

    def write_rig_inbox(self) -> None:
        """#1420: the rig's one-launch batch. Written after modgen (which leaves the inbox empty
        and off) and before the game reads the mod, so it runs once, on the first game day
        (docs/inbox.md, #952). Never without debug_mode, never without a game to start."""
        if not (self.rig_inbox and self.debug_mode and self.launch_game and self.hook_docs):
            return
        from .inbox import Inbox

        batches = Inbox(self.mod_dir).post(self.rig_inbox)
        self.rig_inbox_written = True
        for batch in batches:
            self.out(f"rig inbox is ON for this launch: batch {batch.id} for {batch.tag}, "
                     f"{len(batch.script)} line(s), in {self.mod_dir}; game.log acknowledges it "
                     f"with LLMB|v5|inbox|tag={batch.tag}|id={batch.id}")

    def clear_rig_inbox(self) -> None:
        """#1420: put the inbox files and the switch back to the shipped empty, off copies, so no
        later launch on this folder runs the batch again."""
        if not self.rig_inbox_written:
            return
        from .inbox import SWITCH_FILE, render, switch_text

        try:
            for rel, text in render([]).items():
                (self.mod_dir / rel).write_text(text, encoding="utf-8", newline="\n")
            (self.mod_dir / SWITCH_FILE).write_text(switch_text(False), encoding="utf-8",
                                                    newline="\n")
            self.rig_inbox_written = False
            self.out("rig inbox: put back empty and switched off")
        except OSError as exc:
            self.out(f"rig inbox: could NOT be put back ({exc}); it is still on in {self.mod_dir}")

    def finish(self) -> None:
        self.game_pids.stop()
        try:
            self.ask_responders_to_stop()
        except Exception as exc:  # noqa: BLE001 - terminate below still ends them
            self.out(f"Could not ask the responders to stop ({type(exc).__name__}: {exc})")
        self.stop_hooked_game()
        self.clear_rig_inbox()
        for child in self.children:
            try:
                child.terminate()
            except OSError:
                pass
        self.children.clear()
        if self.backup:
            live = _live_setup()
            try:
                live.restore(self.user_dir, apply=True, backup_name=self.backup,
                             lister=live.list_processes, out=lambda line: None)
            except live.SetupError as exc:     # in words, with the command that finishes it (#331)
                self.out(f"Your game settings were NOT put back: {exc}\nWhen the game is closed, run:\n"
                         f"  {restore_command(self.backup, self.user_dir)}")
            except Exception as exc:  # noqa: BLE001 - #677: a locked file or a bad manifest
                where = self.user_dir / live.BACKUP_DIR / self.backup
                self.out(f"Your game settings were NOT put back ({type(exc).__name__}: {exc}); the "
                         f"backup is {where}.\nWhen the game is closed, run:\n"
                         f"  {restore_command(self.backup, self.user_dir)}")
            else:
                self.out("Your game settings and mods are back as they were.")
        self.out(f"Plans and chats are kept in {self.dir}: play the same countries again to "
                 "continue.")
        if self.debrief and self.played and self.arm == "llm":
            self.run_debrief()

    def run_debrief(self) -> None:
        """The debrief, last: the settings are back and the helpers stopped before it starts, and
        nothing it does (a failed call, a timeout, Ctrl+C) gets out of here."""
        from . import debrief

        self.out("Asking the AI for its debrief (up to a minute and a half; Ctrl+C skips it)...")
        try:
            debrief.run(self.dir, factory=self.debrief_factory,
                        model=self.role_models.get("debrief", self.model), out=self.out,
                        cap_s=self.debrief_cap_s or debrief.CAP_S)
        except KeyboardInterrupt:
            self.out("Debrief skipped.")
        except Exception as exc:  # noqa: BLE001 - the session has ended; say it and go
            self.out(f"No debrief: {exc}")

    @property
    def command_dll(self) -> Path | None:
        if self._dll_build is not None:
            self.settle_dll()
        return self._command_dll

    @command_dll.setter
    def command_dll(self, value) -> None:
        self._dll_build = None
        self._command_dll = Path(value) if value else None

    def settle_dll(self) -> None:
        """Wait for a command DLL build play-ai started (cli._DllBuild) and record its path in
        session.json (``hoi4-harness clock`` reads it there). Once; a no-op otherwise."""
        build, self._dll_build = self._dll_build, None
        if build is None:
            return
        path = build.result()
        self._command_dll = Path(path) if path else None
        record = self.dir / "session.json"
        try:
            data = json.loads(record.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        if isinstance(data, dict):
            data["command_dll"] = str(self._command_dll) if self._command_dll else None
            record.write_text(json.dumps(data, indent=2), encoding="utf-8")

    def _dll_known(self) -> Path | None:
        """The DLL when it is known now, without waiting for a build (session.json's first write)."""
        return None if self._dll_build is not None else self._command_dll

    def run(self) -> int:
        problems = self.check()
        if problems:
            for problem in problems:
                self.out(f"Cannot start: {problem}")
            return 1
        try:
            self.prepare_playset()
        except (Exception, KeyboardInterrupt) as exc:   # e.g. the last session was not tidied (#331)
            if isinstance(exc, _live_setup().SetupError):
                self.out(f"Cannot start: {exc}")
            else:
                # #677: a failed write or Ctrl+C midway through prepare
                self.out(f"Cannot start: preparing your playset failed ({type(exc).__name__}: {exc})")
            if self.backup:                        # this session changed the settings: put them back
                self.out(f"Putting your settings back from the backup this start made ({self.backup}).")
                self.finish()
                return 1
            last = self.last_backup()
            if last:
                self.out("Your last session's backup is " + last + ". To put your playset back:\n  "
                         + restore_command(last, self.user_dir) + "\nthen start again.")
            else:
                clean = self.clean_backup()
                if clean:
                    self.out("No session here recorded a backup. The newest backup of your settings "
                             f"without the AI mod is {clean}. To put your playset back:\n  "
                             + restore_command(clean, self.user_dir) + "\nthen start again.")
            return 1
        code = 0
        try:
            self.plans()
            self.settle_dll()                  # the DLL built while the countries planned
            self.start_helpers()
            late = self.wait_ready()
            self.check_tables(late or ())
            self.record_mod()
            self.write_rig_inbox()
            self.compile_start_answers()
            self.launch()
            self.played = self.launch_game
            if self.launch_game:
                self.wait()
        except LaunchRefused as exc:
            self.restore_continue()
            self.out(f"Cannot start the game: {exc}")
            code = 1
        except KeyboardInterrupt:
            self.out("Stopped.")
        finally:
            self.finish()
        return code


    def last_backup(self) -> str | None:
        """The backup an earlier session of any matchup recorded in its session.json, newest."""
        found = []
        for path in self.dir.parent.glob("play-*/session.json"):
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if isinstance(data, dict) and data.get("backup"):
                found.append((float(data.get("started") or 0), str(data["backup"])))
        return max(found)[1] if found else None

    def clean_backup(self) -> str | None:
        """When the playset enables the AI mod: the newest backup (live_setup's listing) whose
        dlc_load.json does not, the one to restore. None otherwise, or without one."""
        live = _live_setup()
        dlc = self.user_dir / "dlc_load.json"
        try:
            text = dlc.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return None
        if live.MOD_ENTRY not in live.enabled_mods(text):
            return None
        clean = [row["name"] for row in live.describe_backups(self.user_dir)
                 if not row["has_llm_bridge"]]
        return clean[-1] if clean else None


def restore_command(backup: str, user_dir: Path | None = None) -> str:
    """The command that puts the person's playset back from ``backup`` (scripts/live_setup.py),
    in ``user_dir`` when given: the folder the session prepared, not one found again (#339)."""
    where = f' --user-dir "{user_dir}"' if user_dir is not None else ""
    # a wheel install's live_setup needs the install's own Python, which has the package
    python = "python" if REPO == bundle.SRC.parent else f'& "{sys.executable}"'
    return f'{python} "{REPO / "scripts" / "live_setup.py"}" restore --apply --backup {backup}{where}'


def game_running() -> bool:
    from . import plat

    if not plat.is_windows():
        from .plat import process

        return process.game_running()      # /proc on Linux, ps on macOS; unreadable: running
    try:
        out = subprocess.run(["tasklist", "/FI", f"IMAGENAME eq {GAME_EXE}", "/NH"],
                             capture_output=True, text=True, timeout=20,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
    except (OSError, subprocess.SubprocessError):
        return True            # cannot tell: treat as running, so nothing is changed under it
    return GAME_EXE in out.lower()


def shortcut_script(link: Path, workdir: Path, python: str | None = None,
                    launcher: Path | None = None) -> str:
    """The PowerShell that writes the shortcut: play-ai in ``workdir`` (the sessions' folder, not
    the checkout, which may be in OneDrive). With ``launcher`` the shortcut runs that file
    (:func:`launcher_script`); without, the Python itself."""
    def quoted(value) -> str:
        return str(value).replace("'", "''")          # O'Brien's desktop

    # 7: minimised, so the launcher's console does not flash over the screen
    target = (f"$s.TargetPath='{quoted(launcher)}';$s.WindowStyle=7;" if launcher else
              f"$s.TargetPath='{quoted(python or sys.executable)}';"
              f"$s.Arguments='-m hoi4_harness.cli {SHORTCUT_COMMAND}';")
    return (f"$s=(New-Object -ComObject WScript.Shell).CreateShortcut('{quoted(link)}');" + target
            + f"$s.WorkingDirectory='{quoted(workdir)}';$s.Save()")


#: What the desktop shortcut runs.
SHORTCUT_COMMAND = "play-ai --pause-at-end"
BROKEN = "HOI4 vs AI cannot start: its installation is broken or was deleted."


def launcher_script(python: str) -> str:
    """The small batch file the Windows shortcut runs: it opens the Play window with the install's
    own Python, and says in plain words when that install is gone instead of closing on a
    traceback."""
    windowless = Path(python).with_name("pythonw.exe")
    window = str(windowless if windowless.is_file() else python).replace("%", "%%")
    python = str(python).replace("%", "%%")
    return "\r\n".join([
        "@echo off",
        "chcp 65001 >nul",                                  # a user name with accents
        f'if not exist "{python}" goto broken',
        f'"{python}" -c "import hoi4_harness.cli, tkinter" >nul 2>&1 || goto broken',
        f'start "" "{window}" -m hoi4_harness.cli setup',
        "exit /b",
        ":broken",
        f"echo {BROKEN}",
        f'echo It was installed with "{python}".',
        "echo Run Install.cmd again from the folder you downloaded.",
        "pause",
        ""])


def make_shortcut(target_dir: Path | None = None) -> Path:  # pragma: no cover - Windows shell
    """A desktop shortcut that opens the Play window (off Windows: play-ai in a terminal)."""
    from . import plat

    workdir = default_runs_root().parent
    workdir.mkdir(parents=True, exist_ok=True)
    if not plat.is_windows():
        from .plat import process

        return process.make_shortcut(workdir, target_dir)   # a .desktop or a .command file
    desktop = target_dir or Path(os.environ.get("USERPROFILE", "~")).expanduser() / "Desktop"
    link = desktop / "Play HOI4 vs AI.lnk"
    launcher = workdir / "start.cmd"
    launcher.write_bytes(launcher_script(sys.executable).encode("utf-8"))
    script = shortcut_script(link, workdir, launcher=launcher)
    subprocess.run(["powershell", "-NoProfile", "-Command", script], check=True,
                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    return link
