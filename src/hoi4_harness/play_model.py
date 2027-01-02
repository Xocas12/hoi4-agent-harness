"""What the Play window chooses and does, with no window in it (#1055; setup_gui.py is the widgets).

A :class:`Choices` is everything the window can say about a game. :func:`argv` turns it into a
``play-ai`` command line, and :class:`Run` runs exactly that in a process of its own, so the window
and the command line go through the same session code. Only what differs from ``play-ai``'s own
defaults is put on the line, and the defaults the window shows are read from the command line's
parser and the control profile (:func:`defaults`), never written down here again.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

from .home import home_dir

CHOICES_FILE = "play_window.json"
RUNNING_FILE = "play_running.json"
MODELS = ("haiku", "sonnet", "opus")
STARTS = ("1936", "1939")
TALK = (("quiet", "Quiet"), ("normal", "Normal"), ("chatty", "Chatty"))
PAUSE = (("auto", "Never while you play"), ("off", "Never"),
         ("urgent", "Only for emergencies"), ("own", "Only emergencies of its own country"),
         ("all", "Whenever it is thinking"))
#: control_profile's level names in a player's words
LEVELS = {"ai": "Left to the game", "steer": "The AI player guides it",
          "decide": "The AI player decides", "command": "The AI player does it directly"}
#: the jobs a model can be chosen for besides planning (--model) and chat (--chat-model)
ROLE_JOBS = (("decide", "Answering events and requests"), ("urgent", "Emergencies"),
             ("debrief", "The after-game summary"))
#: --team: one model for a country, or the standard setup (docs/team-play.md)
TEAM = ((False, "One model"), (True, "Standard team"))
#: who runs the person's own country; the last is what the ticks say when they are neither
OWN_ALONE, OWN_HELPERS, OWN_CHOICE = OWN = ("I do everything", "Standard helpers", "The parts ticked below")
_TAG = re.compile(r"^[A-Z0-9]{3}$")


def defaults() -> dict:
    """``play-ai``'s own defaults: its parser's, the control profile it would use with no
    --control (so $HOI4_CONTROL counts here as it does there) and the pause setting."""
    from . import cli, control_profile
    from .team.crew import TURNS_PER_MONTH

    args = cli.build_parser().parse_args(["play-ai"])
    profile = control_profile.resolve(None, None, None, None)
    return {"model": args.model, "chat_model": args.chat_model, "talk": args.talk,
            "debrief": args.debrief, "spectate": args.spectate, "vanilla": args.vanilla,
            "start": args.start or _session_start(), "levels": dict(profile.levels),
            "pause": profile.pause, "team_turns": TURNS_PER_MONTH}


def _session_start() -> str:
    from .play_session import DEFAULT_START

    return DEFAULT_START


def areas() -> list[tuple[str, str, list[str]]]:
    """``(domain, title, levels it can have)`` for every area of the control profile."""
    from .control_profile import DOMAINS

    return [(d.name, d.title[:1].upper() + d.title[1:], list(d.levels)) for d in DOMAINS.values()]


def delegable(direct: bool = True) -> list:
    """Every part of the person's own country (team.seat.Area): whether a model can run it for them
    in this game, and why not when it cannot. The window shows them all."""
    from . import control_profile
    from .team import seat

    return seat.areas(seat.profile_for(control_profile.resolve(None, None, None, None)), direct)


def standard_helpers(rows) -> list[str]:
    """Of ``rows`` (:func:`delegable`), the areas of the standard helpers that can be handed over
    now (``--delegate standard`` starts with exactly these)."""
    from .team.roster import PERSON, standard

    own = standard(PERSON).owners()
    return [a.name for a in rows if a.ok and own[a.name] != PERSON]


def own_words(ticked, rows) -> str:
    """Which of :data:`OWN` the ticked areas are."""
    ticked = set(ticked)
    if not ticked:
        return OWN_ALONE
    return OWN_HELPERS if ticked == set(standard_helpers(rows)) else OWN_CHOICE


@dataclass
class Choices:
    me: str = ""
    ais: list[str] = field(default_factory=list)
    start: str = ""                 # "": play-ai's own (a continued game keeps its bookmark)
    vanilla: bool = False
    new: bool = False               # a new game although one with these countries is saved
    model: str = ""                 # "" everywhere below: play-ai's own default
    chat_model: str = ""
    role_models: dict = field(default_factory=dict)
    levels: dict = field(default_factory=dict)      # only the areas changed from the default
    talk: str = ""
    pause: str = ""
    tell: dict = field(default_factory=dict)        # tag -> instruction
    direct: bool = True             # the command DLL
    debrief: bool = True
    spectate: bool = False
    uncertain_ticks: bool = True    # the diplomacy window's yes and no marks (answer_ticks.py)
    load_last_save: bool = False
    team: bool = False              # each AI country is run by a team (--team standard)
    delegate: list[str] = field(default_factory=list)   # areas of the person's country a model runs
    team_turns: int = 0             # the specialists' ordinary turns a game month; 0: play-ai's own
    game_dir: str = ""

    def problems(self) -> list[str]:
        out = []
        if not _TAG.match(self.me):
            out.append("Choose your country.")
        if not self.ais:
            out.append("Choose at least one country for the AI to play.")
        if self.me and self.me in self.ais:
            out.append("The AI cannot play your own country.")
        return out

    def save(self, path: Path | None = None) -> None:
        """Remembered for the next time. ``new`` is for one press of Play only."""
        path = Path(path) if path else home_dir() / CHOICES_FILE
        data = asdict(self) | {"new": False}
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")

    @classmethod
    def load(cls, path: Path | None = None) -> Choices:
        """The remembered choices; anything unreadable or of the wrong shape is left out."""
        path = Path(path) if path else home_dir() / CHOICES_FILE
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return cls()
        empty = cls()
        if not isinstance(data, dict):
            return empty
        known = {k: v for k, v in data.items()
                 if k in cls.__dataclass_fields__ and isinstance(v, type(getattr(empty, k)))}
        return cls(**known)


def argv(choices: Choices, base: dict | None = None) -> list[str]:
    """The ``play-ai`` command line for ``choices`` (after ``hoi4-harness``)."""
    base = base or defaults()
    out = ["play-ai", "--me", choices.me, "--ai", ",".join(choices.ais)]
    if choices.start:
        out += ["--start", choices.start]
    if choices.new:
        out.append("--new")
    if choices.vanilla:
        out.append("--vanilla")
    for flag, value, key in (("--model", choices.model, "model"),
                             ("--chat-model", choices.chat_model, "chat_model"),
                             ("--talk", choices.talk, "talk"), ("--pause", choices.pause, "pause")):
        if value and value != base[key]:
            out += [flag, value]
    for role, model in sorted(choices.role_models.items()):
        if model:
            out += ["--role-model", f"{role}={model}"]
    changed = {d: lv for d, lv in choices.levels.items() if lv and lv != base["levels"].get(d)}
    if changed:
        # every area is named, so the line means what the window shows whatever is in $HOI4_CONTROL
        spec = {**base["levels"], **changed}
        pairs = ",".join(f"{d}={lv}" for d, lv in spec.items())
        pause = f",pause={base['pause']}" if base["pause"] != "auto" else ""
        out += ["--control", "commander," + pairs + pause]
    for tag in choices.ais:
        text = " ".join((choices.tell.get(tag) or "").split())
        if text:
            out += ["--tell", f"{tag}:{text}"]
    if not choices.direct:
        out.append("--no-command-dll")
    if not choices.debrief:
        out.append("--no-debrief")
    if choices.spectate:
        out.append("--spectate")
    if not choices.uncertain_ticks:
        out += ["--answer-ticks", "game"]
    if choices.load_last_save and not choices.new:
        out.append("--continue-save")
    handed = ""
    if choices.delegate:
        from .team.roster import PRESET
        from .team.seat import spec_for

        rows = delegable(choices.direct)
        ticked = [a.name for a in rows if a.ok and a.name in choices.delegate]
        handed = PRESET if own_words(ticked, rows) == OWN_HELPERS else spec_for(ticked)
    if choices.team:
        out += ["--team", "standard"]
    if handed:
        out += ["--delegate", handed]
    if (choices.team or handed) and choices.team_turns:
        out += ["--team-turns", str(choices.team_turns)]
    if choices.game_dir:
        out += ["--game-dir", choices.game_dir]
    return out


# --- earlier games ----------------------------------------------------------------------------


@dataclass(frozen=True)
class Earlier:
    me: str
    ais: tuple[str, ...]
    when: float


_SESSION = re.compile(r"^play-([a-z0-9]{3})-vs-([a-z0-9]{3}(?:-[a-z0-9]{3})*)$")


def earlier_games(roots: list[Path] | None = None) -> list[Earlier]:
    """The sessions play-ai kept, newest first (one per matchup)."""
    from . import play_session

    roots = [play_session.default_runs_root()] if roots is None else roots
    found: dict[tuple, float] = {}
    for root in roots:
        for folder in Path(root).glob("play-*"):
            match = _SESSION.match(folder.name)
            record = folder / "session.json"
            if not match or not record.is_file():
                continue
            key = (match[1].upper(), tuple(t.upper() for t in match[2].split("-")))
            found[key] = max(found.get(key, 0.0), record.stat().st_mtime)
    return [Earlier(me, ais, when) for (me, ais), when in sorted(found.items(), key=lambda i: -i[1])]


def same_matchup(games: list[Earlier], me: str, ais: list[str]) -> Earlier | None:
    return next((g for g in games if g.me == me and list(g.ais) == list(ais)), None)


# --- countries --------------------------------------------------------------------------------


def countries(game_dir: Path | None, vanilla: bool, cached_only: bool = False) -> list[tuple[str, str]]:
    """The countries to choose from, named as the game will name them: the launcher's playset's
    own names unless ``vanilla`` (#1048)."""
    from . import paths, playset_names
    from .setup_model import load_countries

    playset = None
    if not vanilla and game_dir is not None:
        user = next((d for d in paths.game_dirs() if (d / "dlc_load.json").is_file()), None)
        playset = playset_names.user_playset(game_dir, user)
    return load_countries(game_dir, playset, cached_only=cached_only)


def mod_names(game_dir: Path | None) -> str:
    """The launcher's enabled mods, for the "my mods" choice; "" when there are none."""
    from . import paths, playset_names

    try:
        user = next((d for d in paths.game_dirs() if (d / "dlc_load.json").is_file()), None)
        return playset_names.mod_name(playset_names.user_playset(game_dir, user)) or ""
    except Exception:  # noqa: BLE001 - a line of text only
        return ""


# --- running a session ------------------------------------------------------------------------

#: line of play-ai's output -> (stage, what the window says). The last one seen wins.
STAGES = (
    ("Sessions are kept in", "reading", "Reading the game and your mods. This can take minutes."),
    ("Your game settings are backed up", "planning", "Setting up. Then the AI writes its plan."),
    ("The AI countries are planning", "planning",
     "The AI is writing its plan. A few minutes the first time."),
    ("Hearts of Iron IV is starting.", "playing",
     "Hearts of Iron IV is starting. Quit the game when you are done."),
    ("Stopped.", "stopping", "Stopping."),
    ("Your game settings and mods are back", "done", "Finished. Your settings and mods are back."),
    ("Your game settings were NOT put back", "failed",
     "Your game settings were not put back. See the details."),
    ("Cannot start", "failed", "It could not start."),
)
_BACKUP = re.compile(r"Your game settings are backed up \(([^)]+)\)")
_MATCHUP = re.compile(r"Plans and chats are kept in (.+?): play")


@dataclass(frozen=True)
class Progress:
    stage: str = "starting"     # starting, reading, planning, playing, stopping, done, failed
    text: str = "Starting."
    backup: str = ""


def progress(log: str) -> Progress:
    """Where a session is, from what it has printed."""
    out = Progress()
    backup = _BACKUP.search(log)
    for line in log.splitlines():
        for marker, stage, words in STAGES:
            if marker in line:
                if out.stage == "failed" and stage == "done":
                    continue                        # it failed; that the settings are back is detail
                if stage == "failed":
                    words = line.strip()
                out = Progress(stage, words)
                break
    return Progress(out.stage, out.text, backup.group(1) if backup else "")


def console_python(executable: str | None = None) -> str:
    """The Python that prints: the window runs under pythonw, its session under python."""
    path = Path(executable or sys.executable)
    if path.name.lower() == "pythonw.exe" and path.with_name("python.exe").is_file():
        return str(path.with_name("python.exe"))
    return str(path)


class Run:
    """A play-ai session in a process of its own, its output in a log file. It goes on if the
    window is closed (it puts the settings back when the game is quit), and the next window finds
    it again (:meth:`find`)."""

    def __init__(self, pid: int, log: Path, child=None, started: float | None = None):
        self.pid, self.log, self.child, self.started = pid, Path(log), child, started

    @classmethod
    def start(cls, line: list[str], home: Path | None = None, spawn=subprocess.Popen,
              env: dict | None = None) -> Run:
        home = Path(home) if home else home_dir()
        log = home / "logs" / f"play-{time.strftime('%Y%m%d-%H%M%S')}.log"
        log.parent.mkdir(parents=True, exist_ok=True)
        environ = dict(os.environ if env is None else env)
        from . import bundle

        environ.update(PYTHONUNBUFFERED="1", PYTHONIOENCODING="utf-8",
                       PYTHONPATH=os.pathsep.join(
                           p for p in (str(bundle.SRC), environ.get("PYTHONPATH", "")) if p))
        options: dict = {"stdin": subprocess.DEVNULL, "stderr": subprocess.STDOUT, "env": environ,
                         "cwd": str(home)}
        if sys.platform == "win32":
            options["creationflags"] = 0x08000000 | 0x00000200         # no window, own group
        else:
            options["start_new_session"] = True
        with log.open("ab") as handle:
            child = spawn([console_python(), "-m", "hoi4_harness.cli", *line], stdout=handle, **options)
        run = cls(child.pid, log, child, _process_started(child.pid))
        (home / RUNNING_FILE).write_text(
            json.dumps({"pid": run.pid, "log": str(log), "started": run.started}), encoding="utf-8")
        return run

    @classmethod
    def find(cls, home: Path | None = None) -> Run | None:
        """The session an earlier window started, when it is still running."""
        home = Path(home) if home else home_dir()
        try:
            data = json.loads((home / RUNNING_FILE).read_text(encoding="utf-8"))
            run = cls(int(data["pid"]), Path(data["log"]), started=data.get("started"))
        except (OSError, ValueError, KeyError, TypeError):
            return None
        return run if run.alive() else None

    def alive(self) -> bool:
        if self.child is not None:
            return self.child.poll() is None
        if sys.platform != "win32":
            try:
                os.kill(self.pid, 0)
            except OSError:
                return False
            return True
        # the same process, not another that was given its number since
        return self.started is not None and _process_started(self.pid) == self.started

    def text(self, limit: int = 200_000) -> str:
        try:
            with self.log.open("rb") as handle:
                handle.seek(max(0, self.log.stat().st_size - limit))
                return handle.read().decode("utf-8", errors="replace")
        except OSError:
            return ""

    def progress(self) -> Progress:
        got = progress(self.text())
        if got.stage not in ("done", "failed") and not self.alive():
            return Progress("failed", "The AI session ended unexpectedly. See the details.", got.backup)
        return got

    def cancel(self, user_dir: Path | None = None, kill=None, live=None) -> str:
        """Stop a session before the game is up, and put the settings back from the backup it
        made (live_setup's own restore). Returns what to tell the player."""
        from . import play_session

        backup = progress(self.text()).backup
        (kill or play_session.kill_pid)(self.pid)
        if self.child is not None:
            try:
                self.child.wait(timeout=30)
            except (OSError, subprocess.SubprocessError):
                pass
        if not backup:
            return "Stopped. Nothing of yours had been changed."
        live = live or play_session._live_setup()
        try:
            user_dir = Path(user_dir) if user_dir else live.find_user_dir(None)
            live.restore(user_dir, apply=True, backup_name=backup, lister=live.list_processes,
                         out=lambda line: None)
        except Exception as exc:  # noqa: BLE001 - said, with the way to finish it
            return (f"Stopped, but your settings were not put back ({exc}). Close the game, then run: "
                    + play_session.restore_command(backup, user_dir))
        return "Stopped. Your settings and mods are back as they were."


def _process_started(pid: int) -> float | None:
    if sys.platform != "win32":
        return None
    from . import cmdchannel

    return cmdchannel.process_started(pid)


class Backend:
    """What the window asks of this PC (tests and the screenshot script pass a fake)."""

    def __init__(self, choices_path: Path | None = None):
        self.choices_path = choices_path

    def load(self) -> Choices:
        return Choices.load(self.choices_path)

    def save(self, choices: Choices) -> None:
        choices.save(self.choices_path)

    def defaults(self) -> dict:
        return defaults()

    def delegable(self, direct: bool) -> list:
        return delegable(direct)

    def game_dir(self, chosen: str = "") -> Path | None:
        from .setup_model import find_install

        return find_install(chosen or None)

    def checks(self, game_dir: Path | None) -> list:
        from . import prereqs

        return prereqs.check_all(game_dir)

    def countries(self, game_dir: Path | None, vanilla: bool, cached_only: bool = False):
        return countries(game_dir, vanilla, cached_only)

    def mods(self, game_dir: Path | None) -> str:
        return mod_names(game_dir)

    def earlier(self) -> list[Earlier]:
        return earlier_games()

    def start(self, line: list[str]) -> Run:
        return Run.start(line)

    def running(self) -> Run | None:
        return Run.find()

    def game_running(self) -> bool:
        from . import play_session

        return play_session.game_running()
