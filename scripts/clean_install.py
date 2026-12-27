"""Check an installed copy of the harness the way a player has it (#1054): from a wheel, not the
source tree.

    python scripts/clean_install.py --python "<the install>/venv/Scripts/python.exe"

Asks that Python, run isolated from the source tree: is every file of the repository's package, mod
and live_setup.py there; does ``check`` run; does a ``play-ai --no-launch`` session set up a
throw-away user folder and put it back. No game and no model are needed: the game folder is a
stand-in and the countries are run by the game's AI (``--arm plain``).
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

#: Run by the installed Python: the no-launch session, with no look at this PC's processes (a game
#: running beside the check is none of its business: it writes only into the throw-away folder).
DRIVER = """
import sys
from hoi4_harness import cli, play_session
play_session.game_running = lambda: False
play_session._live_setup().list_processes = lambda: []
sys.exit(cli.main(sys.argv[1:]))
"""


def expected_files() -> dict[str, Path]:
    """Installed path (under the package folder) -> the repository file it must equal."""
    def walk(folder: Path):
        return (p for p in folder.rglob("*") if p.is_file() and "__pycache__" not in p.parts)

    package = ROOT / "src" / "hoi4_harness"
    want = {p.relative_to(package).as_posix(): p for p in walk(package)}
    want.update({"_bundle/" + p.relative_to(ROOT).as_posix(): p for p in walk(ROOT / "mod")})
    want["_bundle/scripts/live_setup.py"] = ROOT / "scripts" / "live_setup.py"
    return want


def fake_game(game: Path) -> None:
    (game / "common" / "country_tags").mkdir(parents=True)
    (game / "common" / "country_tags" / "00_countries.txt").write_text(
        'GER = "countries/Germany.txt"\nPOL = "countries/Poland.txt"\n', encoding="utf-8")
    (game / "hoi4.exe").write_bytes(b"MZ stand-in")
    (game / "launcher-settings.json").write_text(json.dumps({"rawVersion": "1.20.2.1"}), encoding="utf-8")


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--python", required=True, help="the installed environment's Python")
    a = ap.parse_args(argv)
    failures: list[str] = []
    with tempfile.TemporaryDirectory(prefix="clean install ") as tmp:
        work = Path(tmp)
        user, game, claude = work / "user folder", work / "game folder", work / "bin"
        user.mkdir()
        fake_game(game)
        claude.mkdir()
        # a stand-in for Claude Code: present on PATH and "signed in"; no model is ever asked
        (claude / "claude.cmd").write_text('@echo {"loggedIn": true}\r\n', encoding="utf-8")
        (claude / "claude").write_text('#!/bin/sh\necho \'{"loggedIn": true}\'\n', encoding="utf-8")
        (claude / "claude").chmod(0o755)
        (user / "settings.txt").write_text("save_as_binary=yes\n", encoding="utf-8")
        (user / "pdx_settings.txt").write_text('"Graphics"={\n"display_mode"={\nvalue="windowed"\n}\n}\n',
                                               encoding="utf-8")
        before = json.dumps({"enabled_mods": [], "disabled_dlcs": []})
        (user / "dlc_load.json").write_text(before, encoding="utf-8")
        env = {k: v for k, v in os.environ.items() if not k.startswith(("HOI4_", "PYTHON"))}
        env.update(HOI4_USER_DIR=str(user), HOI4_HARNESS_HOME=str(work / "harness home"),
                   PATH=str(claude) + os.pathsep + env.get("PATH", ""), PYTHONIOENCODING="utf-8")

        def run(*args):
            done = subprocess.run([a.python, "-I", *args], cwd=work, env=env, capture_output=True,
                                  text=True, encoding="utf-8", errors="replace", timeout=600)
            print(done.stdout + done.stderr)
            return done

        # -I ignores PYTHONIOENCODING, not the variables the harness reads
        where = run("-c", "import hoi4_harness, sys; print(hoi4_harness.__path__[0])")
        installed = Path(where.stdout.strip().splitlines()[-1]) if where.returncode == 0 else None
        if installed is None or ROOT in installed.resolve().parents:
            print(f"FAILED: not an installed copy: {installed}")
            return 1
        for name, source in expected_files().items():
            target = installed / name
            if not target.is_file():
                failures.append(f"missing from the install: {name}")
            elif target.read_bytes() != source.read_bytes():
                failures.append(f"differs from the repository: {name}")
        checked = run("-m", "hoi4_harness.cli", "check", "--game-dir", str(game))
        if checked.returncode != 0 or "PROBLEM" in checked.stdout:
            failures.append("check reported a problem on a set-up PC")
        session = run("-c", DRIVER, "play-ai", "--me", "POL", "--ai", "GER", "--arm", "plain",
                      "--no-launch", "--vanilla", "--user-dir", str(user), "--game-dir", str(game),
                      "--no-debrief")
        if session.returncode != 0:
            failures.append(f"play-ai --no-launch ended with {session.returncode}")
        if "Your game settings and mods are back as they were." not in session.stdout:
            failures.append("play-ai --no-launch did not put the settings back")
        if not (user / "mod" / "llm_bridge" / "descriptor.mod").is_file():
            failures.append("the mod was not copied into the user folder")
        if (user / "dlc_load.json").read_text(encoding="utf-8") != before:
            failures.append("dlc_load.json was not restored")
    for line in failures:
        print("FAILED:", line)
    print("clean install: " + ("FAILED" if failures else "ok"))
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
