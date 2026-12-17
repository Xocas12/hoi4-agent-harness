"""Probe P7: does HOI4 1.20 in -debug_mode reload an interface file or a loc file while it runs?

Research (docs/chat.md, "Messages inside the game") left two runtime routes open:

* B: a static scripted GUI whose text box holds a literal (``interface/llmb_chat_probe.gui``). If
  debug mode's file watcher reloads interface files, rewriting the literal shows new text with no
  input at all.
* C: the same for a loc file (``localisation/english/llmb_chat_probe_l_english.yml``): a second
  text box shows a loc key, and the key's text is rewritten.

This script never launches the game, never types and never touches the console. The overnight
supervisor (Phase P) runs it in the rig, against the rig's own -userdir:

    python scripts/probe_gui_reload.py prepare --mod-dir <rig>/hoi4user/mod/llm_bridge
    (the supervisor launches the game with -debug_mode and waits for the boot line)
    python scripts/probe_gui_reload.py poke --mod-dir ... --log-dir <rig>/hoi4user/logs \\
        --pokes 5 --gap 30 --out <evidence>/p7.json [--shots <evidence>/p7]
    python scripts/probe_gui_reload.py clean --mod-dir ...

``poke`` rewrites both texts ``--pokes`` times, ``--gap`` seconds apart, and records every new line
of game.log and error.log that mentions a reload or the probe's files; with ``--shots`` it saves a
window-handle screenshot after each poke (only through the harness's capture function, if this
build has one). The verdict per route is ``reload seen`` (a log line names the file after a poke),
``no reload line`` (judge the screenshots), or ``error`` (the game logged an error on the file).

It refuses a mod folder inside the real game's user folder unless ``--allow-real-user-dir`` is
given, and a mod folder inside the game install always: the probe belongs in the rig, the real
playset is never touched and the install is never written. Generic "reload" lines that name
neither probe file are kept under ``unattributed`` and credit no route.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from pathlib import Path

NAME = "llmb_chat_probe"
GUI = f"interface/{NAME}.gui"
SCRIPTED = f"common/scripted_guis/{NAME}.txt"
LOC = f"localisation/english/{NAME}_l_english.yml"
LOC_KEY = f"{NAME}_text"
REAL_USER_DIR = Path(os.path.expanduser("~")) / "OneDrive/Documents/Paradox Interactive/Hearts of Iron IV"
_INTEREST = re.compile(rf"reload|{NAME}|\.gui\b|scripted_gui|localisation", re.I)
_ERROR = re.compile(r"error|failed|unexpected|malformed", re.I)


def gui_text(version: int) -> str:
    """The interface file: a window with a literal text (route B) and a loc-key text (route C)."""
    return (
        "guiTypes = {\n"
        "\tcontainerWindowType = {\n"
        f'\t\tname = "{NAME}_window"\n'
        "\t\tposition = { x = 420 y = 90 }\n"
        "\t\tsize = { width = 440 height = 64 }\n"
        "\t\tinstantTextBoxType = {\n"
        f'\t\t\tname = "{NAME}_literal"\n'
        "\t\t\tposition = { x = 8 y = 6 }\n"
        '\t\t\tfont = "hoi_18mbs"\n'
        f'\t\t\ttext = "LLMB PROBE B v{version}"\n'
        "\t\t\tmaxWidth = 420\n\t\t\tmaxHeight = 24\n"
        "\t\t}\n"
        "\t\tinstantTextBoxType = {\n"
        f'\t\t\tname = "{NAME}_loc"\n'
        "\t\t\tposition = { x = 8 y = 34 }\n"
        '\t\t\tfont = "hoi_18mbs"\n'
        f'\t\t\ttext = "{LOC_KEY}"\n'
        "\t\t\tmaxWidth = 420\n\t\t\tmaxHeight = 24\n"
        "\t\t}\n"
        "\t}\n"
        "}\n")


def scripted_text() -> str:
    return ("scripted_gui = {\n"
            f"\t{NAME} = {{\n"
            "\t\tcontext_type = player_context\n"
            f'\t\twindow_name = "{NAME}_window"\n'
            "\t\tvisible = { always = yes }\n"
            "\t}\n"
            "}\n")


def loc_text(version: int) -> str:
    return f'l_english:\n {LOC_KEY}:0 "LLMB PROBE C v{version}"\n'


def write(mod_dir: Path, version: int) -> list[Path]:
    out = []
    for rel, text, encoding in ((GUI, gui_text(version), "utf-8"),
                                (SCRIPTED, scripted_text(), "utf-8"),
                                (LOC, loc_text(version), "utf-8-sig")):
        path = mod_dir / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding=encoding, newline="\n")
        out.append(path)
    return out


def clean(mod_dir: Path) -> list[Path]:
    gone = []
    for rel in (GUI, SCRIPTED, LOC):
        path = mod_dir / rel
        if path.exists():
            path.unlink()
            gone.append(path)
    return gone


class Tail:
    """New lines of a log file since the last read (a log that shrank was restarted)."""

    def __init__(self, path: Path):
        self.path = path
        self.pos = path.stat().st_size if path.exists() else 0

    def read(self) -> list[str]:
        try:
            size = self.path.stat().st_size
        except OSError:
            return []
        if size < self.pos:
            self.pos = 0
        with self.path.open("rb") as handle:
            handle.seek(self.pos)
            data = handle.read()
        self.pos += len(data)
        return data.decode("utf-8", errors="replace").splitlines()


def interesting(lines: list[str]) -> list[str]:
    return [x for x in lines if _INTEREST.search(x)]


def _names(route_file: str, line: str) -> bool:
    return Path(route_file).name.lower() in line.replace("\\", "/").lower()


def verdict(route_file: str, hits: list[dict]) -> str:
    """``hits``: ``[{"poke", "log", "line"}]`` after a poke. Only a line that names this route's
    own file counts: an error line is ``error``, any other ``reload seen``; none: ``no reload
    line``. A generic "reload" line naming neither file credits no route (``unattributed``): it
    used to mark both routes seen, so the night could claim loc reload from an interface line."""
    named = [h for h in hits if h["poke"] > 0 and _names(route_file, h["line"])]
    if any(_ERROR.search(h["line"]) for h in named):
        return "error"
    return "reload seen" if named else "no reload line"


def unattributed(hits: list[dict]) -> list[dict]:
    """Reload lines after a poke that name neither route's file: evidence for neither."""
    return [h for h in hits if h["poke"] > 0 and "reload" in h["line"].lower()
            and not any(_names(f, h["line"]) for f in (GUI, LOC))]


def _capture(shots: Path | None, n: int) -> str | None:
    if shots is None:
        return None
    try:
        from hoi4_harness import capture  # type: ignore  # Track 7's window-handle capture
    except ImportError:
        return "no capture function in this build"
    try:
        shots.mkdir(parents=True, exist_ok=True)
        path = shots / f"poke{n}.png"
        capture.capture_window(path)
        return str(path)
    except Exception as exc:  # noqa: BLE001 - a probe reports, never crashes the night
        return f"capture failed: {type(exc).__name__}: {exc}"


def poke(mod_dir: Path, log_dir: Path, pokes: int, gap: float, shots: Path | None,
         sleep=time.sleep) -> dict:
    tails = {name: Tail(log_dir / name) for name in ("game.log", "error.log")}
    hits: list[dict] = []
    record = {"started": time.time(), "pokes": [], "hits": hits}
    for n in range(1, pokes + 1):
        write(mod_dir, n)
        record["pokes"].append({"n": n, "ts": time.time()})
        sleep(gap)
        for name, tail in tails.items():
            hits += [{"poke": n, "log": name, "line": line[:400]} for line in interesting(tail.read())]
        record["pokes"][-1]["shot"] = _capture(shots, n)
    record["B_gui"] = verdict(GUI, hits)
    record["C_loc"] = verdict(LOC, hits)
    record["unattributed"] = unattributed(hits)
    record["ended"] = time.time()
    return record


def _install_dirs() -> list[Path]:
    """The game installs to keep the probe out of: the one setup_model finds (HOI4_GAME_DIR or
    Steam's) and Steam's default folder."""
    dirs = [Path("C:/Program Files (x86)/Steam/steamapps/common/Hearts of Iron IV")]
    try:
        from hoi4_harness.setup_model import find_install
        found = find_install()
        if found is not None:
            dirs.append(Path(found))
    except Exception:  # noqa: BLE001 - the guard below still holds without the package
        pass
    return dirs


def _inside(path: Path, root: Path) -> bool:
    try:
        return path.resolve().is_relative_to(root.resolve())
    except OSError:
        return False


def _guard(mod_dir: Path, allow_real: bool) -> None:
    """Refuse the real user folder (unless ``allow_real``) and, always, the game install: the
    probe writes interface/, common/ and localisation/ files, and the install is never written."""
    parts = [x.lower() for x in mod_dir.resolve().parts]
    in_steam = any(parts[i:i + 2] == ["steamapps", "common"] for i in range(len(parts)))
    if in_steam or any(_inside(mod_dir, d) for d in _install_dirs()):
        raise SystemExit(f"probe: {mod_dir} is inside the game install; the probe never writes "
                         "there. Run it in the rig's -userdir mod folder")
    if _inside(mod_dir, REAL_USER_DIR) and not allow_real:
        raise SystemExit(f"probe: {mod_dir} is inside the real game user folder; run it in the rig "
                         "(or pass --allow-real-user-dir)")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("step", choices=("prepare", "poke", "clean"))
    parser.add_argument("--mod-dir", required=True, type=Path)
    parser.add_argument("--log-dir", type=Path)
    parser.add_argument("--pokes", type=int, default=5)
    parser.add_argument("--gap", type=float, default=30.0)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--shots", type=Path)
    parser.add_argument("--allow-real-user-dir", action="store_true")
    args = parser.parse_args(argv)
    _guard(args.mod_dir, args.allow_real_user_dir)
    if args.step == "prepare":
        for path in write(args.mod_dir, 0):
            print(f"wrote {path}")
        return 0
    if args.step == "clean":
        for path in clean(args.mod_dir):
            print(f"removed {path}")
        return 0
    if args.log_dir is None:
        parser.error("poke needs --log-dir")
    result = poke(args.mod_dir, args.log_dir, args.pokes, args.gap, args.shots)
    text = json.dumps(result, indent=1)
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(text, encoding="utf-8")
    print(json.dumps({"B_gui": result["B_gui"], "C_loc": result["C_loc"], "hits": len(result["hits"]),
                      "unattributed": len(result["unattributed"])}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
