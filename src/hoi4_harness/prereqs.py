"""What a PC needs before Play, each problem with its fix (#1054): the installer prints these
(``hoi4-harness check``) and the setup window shows them.

Everything here only reads. Nothing of the person's Claude account is kept or printed beyond
whether it is signed in.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

OK, WARN, PROBLEM = "ok", "warn", "problem"
GAME_LINE = "1.20"
BORDERLESS_FIX = ("In the game: Settings, Video, set the display mode to Borderless fullscreen or "
                  "Windowed.")


@dataclass(frozen=True)
class Check:
    key: str
    level: str          # OK, WARN (Play still works) or PROBLEM (Play would refuse or fail)
    text: str
    fix: str = ""


def check_game(game_dir: Path | None) -> list[Check]:
    from . import shipped_dll

    if game_dir is None:
        return [Check("game", PROBLEM, "Hearts of Iron IV was not found.",
                      "Install it from Steam. If it is installed somewhere unusual, choose its "
                      "folder (the one with hoi4.exe).")]
    out = [Check("game", OK, f"Hearts of Iron IV found in {game_dir}")]
    try:
        settings = json.loads((Path(game_dir) / "launcher-settings.json").read_text(encoding="utf-8-sig"))
        version = str(settings.get("rawVersion") or "")
    except (OSError, ValueError, AttributeError):
        version = ""
    if not version:
        out.append(Check("version", WARN, "The game's version could not be read."))
    elif version != GAME_LINE and not version.startswith(GAME_LINE + "."):
        out.append(Check("version", WARN, f"The game is version {version}; this was made for {GAME_LINE}.",
                         f"In Steam, pick the current {GAME_LINE} version of the game."))
    else:
        out.append(Check("version", OK, f"Game version {version}"))
    dll, why = shipped_dll.find(Path(game_dir) / "hoi4.exe")
    if dll is None:
        out.append(Check("commands", WARN, f"Some direct controls may be off: {why}.",
                         "Update this harness. Until then the AI plays through the mod."))
    return out


def check_user_dir(user_dir: Path | None) -> list[Check]:
    if user_dir is None:
        return [Check("settings", PROBLEM, "The game's settings folder was not found.",
                      "Start Hearts of Iron IV once from Steam, then close it.")]
    out = [Check("settings", OK, "The game's settings folder was found.")]
    mode = display_mode(user_dir)
    if mode == "fullscreen":
        out.append(Check("display", WARN, "The game is in exclusive fullscreen, so the chat panel "
                                          "cannot show over it.", BORDERLESS_FIX))
    elif mode:
        out.append(Check("display", OK, f"Display mode: {mode}"))
    else:
        out.append(Check("display", WARN, "The display mode could not be read.", BORDERLESS_FIX))
    return out


def display_mode(user_dir: Path) -> str | None:
    """``windowed``, ``borderless``, ``fullscreen``, or None when the settings say nothing."""
    from .uilayout import _pdx_value, _setting

    def read(name: str) -> str:
        try:
            return (Path(user_dir) / name).read_text(encoding="utf-8-sig", errors="replace")
        except OSError:
            return ""

    mode = (_pdx_value(read("pdx_settings.txt"), "display_mode") or "").lower()
    for known in ("windowed", "borderless", "fullscreen"):
        if mode.startswith(known):
            return known
    old = read("settings.txt")
    if (_setting(old, "fullScreen") or "").lower() == "yes":
        return "fullscreen"
    if (_setting(old, "borderless") or "").lower() == "yes":
        return "borderless"
    return "windowed" if _setting(old, "fullScreen") else None


def check_claude(run=subprocess.run, find=None) -> Check:
    from .agent.llm.claude_cli import find_cli, subscription_env

    install = ("Install Claude Code from https://claude.com/claude-code, open it once and sign in "
               "with your Claude account.")
    try:
        cli = (find or find_cli)(None)
    except Exception:  # noqa: BLE001 - not on PATH
        return Check("claude", PROBLEM, "Claude Code was not found.", install)
    try:
        done = run([cli, "auth", "status"], capture_output=True, text=True, timeout=30,
                   env=subscription_env(), creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        signed_in = bool(json.loads(done.stdout)["loggedIn"])
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError):
        return Check("claude", WARN, "Claude Code is installed; whether it is signed in could not be "
                                     "checked.", "If the AI does not answer, run: claude auth login")
    if not signed_in:
        return Check("claude", PROBLEM, "Claude Code is not signed in.",
                     "Open a terminal, run: claude auth login")
    return Check("claude", OK, "Claude Code is installed and signed in.")


def check_disk(folder: Path, usage=shutil.disk_usage) -> Check:
    from .play_session import REFUSE_GB, WARN_GB

    where = Path(folder)
    while not where.exists() and where.parent != where:
        where = where.parent
    try:
        free = usage(where).free / 1024 ** 3
    except OSError:
        return Check("disk", WARN, f"Free space on {where} could not be read.")
    drive = where.anchor or str(where)
    text = f"{free:.1f} GB free on {drive}"
    if free >= WARN_GB:
        return Check("disk", OK, text)
    return Check("disk", PROBLEM if free < REFUSE_GB else WARN, f"Only {text}.",
                 f"Free some space: about {WARN_GB:.0f} GB is comfortable (autosaves are large).")


def check_all(game_dir: Path | None = None, user_dir: Path | None = None) -> list[Check]:
    """Every check, for this PC. ``game_dir`` and ``user_dir`` are found when not given."""
    from . import paths, play_session
    from .setup_model import find_install

    game_dir = game_dir or find_install()
    user_dir = user_dir or paths.find_game_dir()
    out: list[Check] = []
    broken = play_session.install_problem()
    if broken:
        out.append(Check("install", PROBLEM, broken, "Run Install.cmd again."))
    out += check_game(game_dir)
    out += check_user_dir(user_dir)
    out.append(check_claude())
    out.append(check_disk(user_dir or play_session.default_runs_root()))
    if play_session.game_running():
        out.append(Check("running", WARN, "Hearts of Iron IV is running.", "Close it before Play."))
    return out


def report(checks: list[Check]) -> list[str]:
    words = {OK: "ok     ", WARN: "note   ", PROBLEM: "PROBLEM"}
    lines = []
    for c in checks:
        lines.append(f"{words[c.level]}  {c.text}")
        if c.fix and c.level != OK:
            lines.append(f"         Fix: {c.fix}")
    return lines
