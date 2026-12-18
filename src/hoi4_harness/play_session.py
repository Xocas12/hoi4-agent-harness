"""``hoi4-harness play-ai``: play single player against LLM countries, set up in one go.

For someone who does not want to know how it works. Asked for what is missing (your country, the
AI countries), it:

1. checks HOI4 is installed and closed, and that Claude Code is there to run the models;
2. backs up the game's settings and switches the playset to vanilla plus the harness mod
   (``scripts/live_setup.py prepare``: the backup it makes is what step 7 restores);
3. has each AI country write its plan, or reuses the one it wrote last time (``baked.py``), and
   compiles it into the mod;
4. starts one chat responder per AI country (it answers you and may write first) and the chat
   panel on the game window (``chat_overlay.py``);
5. launches HOI4 and says what to click;
6. waits for the game to close;
7. stops what it started and puts the settings back as they were.

Nothing is typed into the game. Everything of a session is in ``runs/play-<you>-vs-<ais>/``;
running the same matchup again reuses the plans, so a saved game can be continued (``--new``
asks the models for fresh plans, given how the game stands).
"""

from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
GAME_EXE = "hoi4.exe"


def _live_setup():
    """``scripts/live_setup.py`` as a module (the tested prepare/restore with backups)."""
    path = REPO / "scripts" / "live_setup.py"
    spec = importlib.util.spec_from_file_location("hoi4_live_setup", path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"{path} is missing: play-ai runs from a clone of the repository")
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


class Session:
    """``me``: the person's country, or None when only LLM countries play (``ais`` all of them).
    One responder process per AI country (``baked --chat``), each told every LLM tag; the
    overlay opens on Everyone (global). ``spectate``: the person also sees the LLM countries'
    private lines (the overlay's Overheard, HOI4_CHAT_SPECTATE)."""

    def __init__(self, me: str | None, ais: list[str], *, game_dir: Path, user_dir: Path,
                 run_root: Path, model: str = "sonnet", instructions: dict[str, str] | None = None,
                 new: bool = False, out: Callable[[str], None] = print,
                 running: Callable[[], bool] | None = None, spawn=subprocess.Popen,
                 launch_game: bool = True, spectate: bool = False, chat_model: str = "haiku",
                 live_channel: bool = False):
        self.me, self.ais = (me.upper() if me else None), [t.upper() for t in ais]
        self.spectate, self.chat_model, self.live_channel = spectate, chat_model, live_channel
        self.game_dir, self.user_dir = Path(game_dir), Path(user_dir)
        self.model, self.instructions, self.new = model, instructions or {}, new
        self.out, self.spawn, self.launch_game = out, spawn, launch_game
        self.running = running or game_running
        mine = self.me.lower() if self.me else "none"
        self.dir = Path(run_root) / f"play-{mine}-vs-{'-'.join(t.lower() for t in self.ais)}"
        self.mod_dir = self.user_dir / "mod" / "llm_bridge"
        self.children: list[subprocess.Popen] = []
        self.backup: str | None = None

    # --- steps -----------------------------------------------------------------------------

    def check(self) -> list[str]:
        problems = []
        if not (self.game_dir / GAME_EXE).exists():
            problems.append(f"Hearts of Iron IV was not found in {self.game_dir}")
        if self.running():
            problems.append("Hearts of Iron IV is running: close it first")
        try:
            from .agent.llm.claude_cli import find_cli

            find_cli(None)
        except Exception:  # noqa: BLE001
            problems.append("Claude Code was not found: install it and sign in once "
                            "(https://claude.com/claude-code), then try again")
        return problems

    def prepare_playset(self) -> None:
        live = _live_setup()
        before = {p.name for p in live.list_backups(self.user_dir)}
        live.prepare(self.user_dir, apply=True, expert_ai=False, repo_mod=REPO / "mod" / "llm_bridge",
                     lister=live.list_processes, out=lambda line: None, game_dir=self.game_dir)
        after = [p.name for p in live.list_backups(self.user_dir) if p.name not in before]
        self.backup = after[-1] if after else None
        dlc = self.user_dir / "dlc_load.json"
        dlc.write_text(vanilla_dlc_load(dlc.read_text(encoding="utf-8") if dlc.exists() else ""),
                       encoding="utf-8")
        self.dir.mkdir(parents=True, exist_ok=True)
        (self.dir / "session.json").write_text(json.dumps(
            {"me": self.me, "ais": self.ais, "backup": self.backup, "spectate": self.spectate,
             "started": time.time()}, indent=2),
            encoding="utf-8")
        self.out(f"Your game settings are backed up ({self.backup}); the playset is now vanilla "
                 "plus the AI mod.")

    def plans(self) -> None:
        from . import baked

        watch = (self.me,) if self.me else ()

        def one(tag: str) -> str:
            other = self.me or next((t for t in self.ais if t != tag), "NONE")
            run_dir = self.dir / tag.lower()
            channel = baked.offline_channel(self.game_dir, tag)
            told = self.instructions.get(tag)
            if told:
                run_dir.mkdir(parents=True, exist_ok=True)
                (run_dir / "instructions.txt").write_text(told, encoding="utf-8")
            elif (run_dir / "instructions.txt").exists():
                told = (run_dir / "instructions.txt").read_text(encoding="utf-8")
            plan = None if self.new else baked.load(run_dir)
            if plan is None:
                from .agent.llm.claude_cli import ClaudeCliClient

                client = ClaudeCliClient(model=self.model, timeout_seconds=900)
                request = baked.plan_request(self.user_dir / "logs" / "game.log", tag, run_dir)
                world = lookup = None
                if request:                       # a game in progress: look at it first
                    world, lookup = baked.game_context(self.user_dir, self.game_dir, channel.index,
                                                       tag, other,
                                                       self.user_dir / "logs" / "game.log",
                                                       person=self.me is not None)
                plan, compiled = baked.make_plan(client, channel, tag, other, request=request,
                                                 instructions=told, world=world, lookup=lookup,
                                                 person=self.me is not None)
                verb = "wrote its plan"
            else:
                compiled = baked.compile_plan(plan, tag, channel, watch)
                verb = "kept its plan from last time"
            baked.install(compiled, self.mod_dir, tag)
            baked.save(run_dir, plan, compiled)
            return f"{tag} {verb}: {len(compiled.rules)} rules. {plan.get('summary', '')}"

        self.out("The AI countries are planning (a few minutes the first time)...")
        with ThreadPoolExecutor(max_workers=len(self.ais)) as pool:
            for line in pool.map(one, self.ais):
                self.out(line)

    def start_helpers(self) -> None:
        python = sys.executable
        windowless = Path(python).with_name("pythonw.exe")
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        env = dict(os.environ, PYTHONPATH=os.pathsep.join(
            [str(REPO / "src"), os.environ.get("PYTHONPATH", "")]).strip(os.pathsep))
        if self.spectate:
            env["HOI4_CHAT_SPECTATE"] = "1"
        for tag in self.ais:                       # one responder per AI country
            run_dir = self.dir / tag.lower()
            run_dir.mkdir(parents=True, exist_ok=True)
            log = (run_dir / "chat.out").open("a", encoding="utf-8")
            self.children.append(self.spawn(
                [python, "-m", "hoi4_harness.cli", "baked", "--tag", tag]
                + (["--player", self.me] if self.me else ["--no-person"])
                + ["--llm-tags", ",".join(self.ais),
                   "--game-dir", str(self.game_dir), "--model", self.model,
                   "--chat-model", self.chat_model, "--run-dir", str(run_dir), "--chat"]
                + (["--live-channel"] if self.live_channel else []),
                stdout=log, stderr=subprocess.STDOUT, env=env, creationflags=flags))
        overlay = windowless if windowless.exists() else Path(python)
        err = (self.dir / "overlay.err").open("a", encoding="utf-8")
        self.children.append(self.spawn(
            [str(overlay), "-m", "hoi4_harness.cli", "chat-overlay", "--to", "global"]
            + (["--spectate"] if self.spectate else []),
            stdout=err, stderr=subprocess.STDOUT, env=env, creationflags=flags))

    def launch(self) -> None:
        if self.launch_game:
            self.spawn([str(self.game_dir / GAME_EXE), "-gdpr-compliant"], cwd=str(self.game_dir))
        names = ", ".join(self.ais)
        self.out(
            "\nHearts of Iron IV is starting.\n"
            + (f"  New game: Single Player -> 1936 -> {self.me}.   A saved game: Continue (or Load).\n"
               if self.me else "  Only LLM countries play: start or load a game as an observer.\n")
            + f"  Chat with {names}: the panel at the lower left of the game, or press Ctrl+Enter.\n"
            "  Click the panel's title to switch country. They may write to you first.\n"
            "  When you are done, save and quit the game: this window then tidies up.\n")

    def wait(self, poll: float = 5.0, sleep: Callable[[float], None] = time.sleep) -> None:
        started = time.time()
        while not self.running() and time.time() - started < 120:
            sleep(1.0)                             # the game takes a moment to appear
        while self.running():
            sleep(poll)

    def finish(self) -> None:
        for child in self.children:
            try:
                child.terminate()
            except OSError:
                pass
        self.children.clear()
        if self.backup:
            live = _live_setup()
            live.restore(self.user_dir, apply=True, backup_name=self.backup,
                         lister=live.list_processes, out=lambda line: None)
            self.out("Your game settings and mods are back as they were.")
        self.out(f"Plans and chats are kept in {self.dir}: play the same countries again to "
                 "continue.")

    def run(self) -> int:
        problems = self.check()
        if problems:
            for problem in problems:
                self.out(f"Cannot start: {problem}")
            return 1
        self.prepare_playset()
        try:
            self.plans()
            self.start_helpers()
            self.launch()
            self.wait()
        except KeyboardInterrupt:
            self.out("Stopped.")
        finally:
            self.finish()
        return 0


def game_running() -> bool:
    if sys.platform != "win32":
        return False
    try:
        out = subprocess.run(["tasklist", "/FI", f"IMAGENAME eq {GAME_EXE}", "/NH"],
                             capture_output=True, text=True, timeout=20,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
    except (OSError, subprocess.SubprocessError):
        return True            # cannot tell: treat as running, so nothing is changed under it
    return GAME_EXE in out.lower()


def make_shortcut(target_dir: Path | None = None) -> Path:  # pragma: no cover - Windows shell
    """A desktop shortcut that opens play-ai in a console window (it asks the two questions)."""
    desktop = target_dir or Path(os.environ.get("USERPROFILE", "~")).expanduser() / "Desktop"
    link = desktop / "Play HOI4 vs AI.lnk"
    script = (f"$s=(New-Object -ComObject WScript.Shell).CreateShortcut('{link}');"
              f"$s.TargetPath='{sys.executable}';"
              f"$s.Arguments='-m hoi4_harness.cli play-ai --pause-at-end';"
              f"$s.WorkingDirectory='{REPO}';$s.Save()")
    subprocess.run(["powershell", "-NoProfile", "-Command", script], check=True,
                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    return link
