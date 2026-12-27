"""#568 An agent does not click: no synthetic input anywhere in what ships.

The owner's rule (2026-12-25): the harness may share a single player game with the person
playing it, so it sends no mouse or keyboard input to the game or to any window, and walks no
menu. This file is the guard. It scans every source file that can run (all of ``src``,
``scripts``, ``mod``: a superset of what play-ai, the rehearsal tooling and the probes reach)
and has no allowlist: no file, line or name is exempt. ``tests/input_ban.py`` says what counts.

The negative controls are below the scan: each way of sending input is shown to be caught, and
so is the key sender this repository had until #568.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

import input_ban  # noqa: E402

REPO = Path(__file__).resolve().parents[1]


# --- the scan --------------------------------------------------------------------------------------


def test_568_no_shipped_source_imports_an_input_library_or_names_an_input_api():
    files = input_ban.shipped_sources(REPO)
    # the scan really covers the tree: play-ai, the clock, the overlay, the rehearsal and probe scripts
    names = {p.relative_to(REPO).as_posix() for p in files}
    for must in ("src/hoi4_harness/play_session.py", "src/hoi4_harness/cli.py",
                 "src/hoi4_harness/chat_overlay.py", "src/hoi4_harness/clock.py",
                 "src/hoi4_harness/cmdchannel.py", "src/hoi4_harness/adapters/input_driver.py",
                 "src/hoi4_harness/adapters/keys.py", "src/hoi4_harness/plat/x11.py",
                 "scripts/overnight.py", "scripts/live_check.py", "scripts/cmdprobe.py",
                 "scripts/mbprobe.py", "scripts/probe_gui_reload.py", "mod/command_dll/llmb_cmd.c"):
        assert must in names, f"{must} is not scanned"
    assert len(files) > 300
    hits = [hit for path in files for hit in input_ban.scan_file(path, REPO)]
    assert not hits, ("synthetic input is not allowed anywhere (an agent does not click, #568):\n"
                      + "\n".join(str(h) for h in hits))


def test_568_no_input_library_is_a_dependency():
    text = (REPO / "pyproject.toml").read_text(encoding="utf-8").lower()
    for module in sorted(input_ban.NAMED_MODULES):
        assert module.lower() not in text, f"pyproject.toml names the input library {module}"


def test_568_only_the_chat_overlay_brings_a_window_to_the_front():
    """Not input, but the other half of every click path: the game window pulled over what the
    person is doing. What is left is the overlay's ``activate``, which runs on the person's own
    Ctrl+Enter, their click on the panel, or their Enter or Escape in it."""
    where = set()
    for path in input_ban.shipped_sources(REPO):
        if path.suffix != ".py":
            assert not input_ban.FOCUS_TOKENS.search(path.read_text(encoding="utf-8", errors="replace")), path
            continue
        shown = path.relative_to(REPO).as_posix()
        for _hit, function in input_ban.focus_calls(path.read_text(encoding="utf-8"), shown):
            where.add((shown, function))
    overlay = {"src/hoi4_harness/chat_overlay.py", "src/hoi4_harness/plat/x11.py",
               "src/hoi4_harness/plat/quartz.py"}
    assert where, "the overlay's activate was not found: the scan reads nothing"
    for shown, function in sorted(where):
        # x11.declare lists the Xlib prototypes the backend may call; activate is the caller
        assert shown in overlay and function in ("activate", "declare"), \
            f"{shown}: {function}() brings a window to the front"
    # and the overlay only calls it from the person's own actions
    text = (REPO / "src/hoi4_harness/chat_overlay.py").read_text(encoding="utf-8")
    assert text.count(".activate(") == 2          # open_for_typing (the panel), give_back (the game)
    callers = _callers(text)
    # open_for_typing: the person's click on the entry, and the Ctrl+Enter edge in poll_key.
    # give_back: the person's Enter (send), Escape, a click on the panel, the end of a drag.
    # Nothing else may call either: a call on a message's arrival would take the keyboard.
    assert callers["open_for_typing"] == ["<lambda in __init__>", "poll_key"], callers
    assert callers["give_back"] == ["clicked", "escape", "release", "send"], callers
    assert 'bind("<Button-1>", lambda e: self.open_for_typing())' in text
    assert 'bind("<Escape>", lambda e: self.escape())' in text
    poll = text[text.index("    def poll_key"):text.index("    def set_hotkey")]
    assert "chat_key" in poll, "the poll opens the panel on something other than the chat key"


def _callers(text: str) -> dict[str, list[str]]:
    """For each of open_for_typing and give_back, the functions whose body calls it (a call in a
    lambda inside ``f`` is "<lambda in f>")."""
    import ast

    out: dict[str, list[str]] = {"open_for_typing": [], "give_back": []}

    def visit(node, where):
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                visit(child, child.name)
                continue
            if isinstance(child, ast.Lambda):
                visit(child, f"<lambda in {where}>")
                continue
            if (isinstance(child, ast.Call) and isinstance(child.func, ast.Attribute)
                    and child.func.attr in out and isinstance(child.func.value, ast.Name)
                    and child.func.value.id == "self"):
                out[child.func.attr].append(where)
            visit(child, where)

    visit(ast.parse(text), "<module>")
    return {k: sorted(v) for k, v in out.items()}


def test_1010_the_overlay_never_joins_the_games_input_queue():
    """#1010: the keyboard hand-off used AttachThreadInput (shared cursor and input state with the
    game: the second mouse cursor), BringWindowToTop and SetFocus. Only SetForegroundWindow is
    left, which Windows grants or refuses by its own rule."""
    import ast

    text = (REPO / "src/hoi4_harness/chat_overlay.py").read_text(encoding="utf-8")
    used = {n.attr for n in ast.walk(ast.parse(text)) if isinstance(n, ast.Attribute)}
    used |= {n.id for n in ast.walk(ast.parse(text)) if isinstance(n, ast.Name)}
    for banned in ("AttachThreadInput", "BringWindowToTop", "SetFocus", "focus_force"):
        assert banned not in used, f"chat_overlay.py uses {banned}"
    activate = text[text.index("    def activate(self, hwnd: int) -> bool:"):]
    activate = activate[:activate.index("\n    def ", 10)]
    calls = [line.strip() for line in activate.splitlines() if "self.user32." in line]
    assert calls == ["return bool(self.user32.SetForegroundWindow(hwnd))"], calls


def test_568_no_test_sends_input_either():
    """The suite runs on the person's PC, perhaps with the game open. Tests hold the banned
    words as strings (the controls below), so here: imports, and APIs used as code."""
    hits = [hit for path in sorted((REPO / "tests").rglob("*.py"))
            for hit in input_ban.scan_test_code(path.read_text(encoding="utf-8"),
                                                path.relative_to(REPO).as_posix())]
    assert not hits, "\n".join(str(h) for h in hits)
    assert input_ban.scan_test_code("import ctypes\nctypes.windll.user32.SendInput(1, 0, 28)\n")
    assert input_ban.scan_test_code("import pyautogui\n")


def test_568_no_shipped_profile_asks_for_the_focus_or_the_click_restart():
    for path in sorted(list((REPO / "profiles").glob("*.json")) + list((REPO / "bench").glob("*.json"))):
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            assert "campaign_take_focus" not in data, path.name            # a retired key (#586)
            assert data.get("campaign_on_memory") != "restart", path.name


# --- the negative controls: each way in is caught ---------------------------------------------------

SENDERS = {
    "an import": "import pyautogui\npyautogui.click(3, 4)\n",
    "a from-import": "from pynput.keyboard import Controller\n",
    "a late import": "def f():\n    import pydirectinput as p\n    p.press('space')\n",
    "an import by name": "import importlib\nm = importlib.import_module('pyautogui')\n",
    "xlib's xtest": "from Xlib.ext import xtest\n",
    "SendInput": "import ctypes\nctypes.windll.user32.SendInput(1, None, 28)\n",
    "SendInput by getattr": "import ctypes\ngetattr(ctypes.windll.user32, 'SendInput')(1, None, 28)\n",
    "keybd_event": "import ctypes\nctypes.windll.user32.keybd_event(0x20, 0, 0, 0)\n",
    "mouse_event": "import ctypes\nctypes.windll.user32.mouse_event(2, 0, 0, 0, 0)\n",
    "the pointer moved": "import ctypes\nctypes.windll.user32.SetCursorPos(10, 10)\n",
    "a posted key": "import ctypes\nu = ctypes.windll.user32\nu.PostMessageW(h, 0x0100, 0x20, 0)\n",
    "a sent click": "u.SendMessageW(h, WM_LBUTTONDOWN, 1, 0)\n",
    "the layout request": "user32.PostMessageW(user32.GetForegroundWindow(), 0x0050, 0, layout)\n",
    "XTest": "t.XTestFakeKeyEvent(d, 65, 1, 0)\n",
    "CGEvent": "cg.CGEventPost(0, cg.CGEventCreateKeyboardEvent(None, 49, True))\n",
    "xdotool key": "import subprocess\nsubprocess.run(['xdotool', 'key', 'space'])\n",
    "xdotool in a shell line": "import os\nos.system('xdotool click 1')\n",
    "SendKeys from PowerShell": "run(['powershell', '-c', \"[Windows.Forms.SendKeys]::SendWait(' ')\"])\n",
    "AppleScript keys": "run(['osascript', '-e', 'tell application \"System Events\" to keystroke \" \"'])\n",
    "code for python -c": "CODE = 'import ctypes; ctypes.windll.user32.SendInput(1, 0, 28)'\n",
    "a renamed structure": "class KEYBDINPUT:\n    pass\n",
    "the keyboard library by name": "kb = __import__('keyboard')\n",
    "the mouse library by name": "import importlib\nm = importlib.import_module('mouse')\n",
    "an injected touch": "user32.InjectTouchInput(1, None)\n",
    "a tk event aimed at a window": "root.event_generate('<Key-space>', warp=True)\n",
}


@pytest.mark.parametrize("name", sorted(SENDERS))
def test_568_negative_control_each_way_of_sending_input_is_caught(name):
    assert input_ban.scan_python(SENDERS[name], name), f"{name} was not caught"


def test_568_negative_control_the_key_sender_this_repository_had_is_caught():
    """adapters/keys.py as it was on main before #568 (9889c76), the part that sent."""
    before = '''
import sys

KEYEVENTF_SCANCODE = 0x0008


def _sendinput(scan, up):
    if sys.platform != "win32":
        from ..plat import keysend

        return keysend.send(scan, up)
    import ctypes

    event = INPUT(type=1, u=_Union(ki=KEYBDINPUT(0, scan, KEYEVENTF_SCANCODE, 0, 0)))
    if ctypes.windll.user32.SendInput(1, ctypes.byref(event), ctypes.sizeof(INPUT)) != 1:
        raise OSError("the key event was not accepted")
'''
    what = {hit.what for hit in input_ban.scan_python(before, "keys.py")}
    assert {"input API SendInput", "input API KEYBDINPUT", "input API KEYEVENTF_SCANCODE"} <= what


def test_568_negative_control_the_lobby_clicker_and_the_focus_take_are_caught():
    clicker = "def click(self, point):\n    import pyautogui\n    pyautogui.moveTo(*point)\n"
    assert input_ban.scan_python(clicker)
    take = ("def take_focus(hwnd):\n    user32.SetForegroundWindow(hwnd)\n"
            "    user32.SwitchToThisWindow(hwnd, True)\n")
    assert [fn for _, fn in input_ban.focus_calls(take)] == ["take_focus", "take_focus"]
    for front in ("user32.ShowWindow(h, 9)\n", "user32.SetWindowPos(h, 0, 0, 0, 0, 0, 3)\n",
                  "run(['wmctrl', '-a', title])\n", "app.activateWithOptions_(2)\n",
                  "run(['osascript', '-e', 'tell application \"X\" to activate'])\n"):
        assert input_ban.focus_calls(front), front


def test_568_negative_control_other_languages_are_read_as_text():
    assert input_ban.scan_text("    SendInput(1, &in, sizeof(INPUT)); // unpause\n", "x.c")
    assert input_ban.scan_text("PostMessageW(hwnd, WM_KEYDOWN, VK_SPACE, 0);\n", "x.c")
    assert input_ban.scan_text("Add-Type -AssemblyName Windows.Forms; [SendKeys]::SendWait(' ')", "x.ps1")
    assert not input_ban.scan_text("WriteFile(pipe, msg, n, &done, NULL);\n", "x.c")


def test_568_prose_and_reads_are_not_input():
    """What the scan must leave alone, or it would be switched off: a docstring that tells the
    history, reading the focused window, reading the pointer, reading the keyboard."""
    fine = '''
"""Until #568 this module called SendInput and pyautogui. It no longer does."""
import ctypes
import subprocess


def title():
    """xdotool reads the name; nothing is sent."""
    return subprocess.run(["xdotool", "getactivewindow", "getwindowname"], capture_output=True)


def pointer(point):
    return ctypes.windll.user32.GetCursorPos(ctypes.byref(point))


def chat_key(user32):
    return user32.GetAsyncKeyState(0x11) and user32.GetAsyncKeyState(0x0D)
'''
    assert input_ban.scan_python(fine) == []


# --- what replaced it -------------------------------------------------------------------------------


def test_568_the_keyboard_and_the_mouse_exist_only_as_the_fake_games():
    from hoi4_harness.adapters import keys
    from hoi4_harness.adapters.input_driver import InputConfig, InputDriverAdapter
    from hoi4_harness.no_input import SyntheticInputRemoved

    assert not hasattr(keys, "_sendinput")
    with pytest.raises(SyntheticInputRemoved, match="does not click"):
        keys.ScanCodeKeys()
    live = InputDriverAdapter(InputConfig(enforce_focus=False), dry_run=False)
    with pytest.raises(SyntheticInputRemoved, match="does not click"):
        live.press("space")
    live.config.coordinates["x"] = (5, 5)
    with pytest.raises(SyntheticInputRemoved, match="does not click"):
        live.click("x")
    sent = []
    board = keys.ScanCodeKeys(send=lambda code, up: sent.append((code, up)), sleep=lambda s: None)
    board.chord("space")
    assert sent == [(0x39, False), (0x39, True)]            # the fake game's sender still works
    dry = InputDriverAdapter(InputConfig(enforce_focus=False), dry_run=True)
    with pytest.raises(SyntheticInputRemoved):
        dry._keys()
    with pytest.raises(SyntheticInputRemoved):
        dry._gui()


@pytest.mark.parametrize("adapter", ["headless", "logtail+input", "savegame+input", "screen+input"])
def test_568_no_adapter_that_acted_by_input_is_built_for_a_real_game(adapter, tmp_path):
    from hoi4_harness.adapters import build_adapter
    from hoi4_harness.config import HarnessConfig
    from hoi4_harness.no_input import SyntheticInputRemoved

    config = HarnessConfig(adapter=adapter, dry_run=False, country="GER", run_dir=tmp_path,
                           save_dir=tmp_path, log_path=tmp_path / "game.log")
    with pytest.raises(SyntheticInputRemoved, match="does not click"):
        build_adapter(config)


def test_568_nothing_takes_the_focus_or_restarts_by_click():
    import importlib

    from hoi4_harness.adapters import window
    from hoi4_harness.campaign import launch, runner

    for gone in ("take_focus", "take_focus_fresh", "request_layout", "ensure_us_layout"):
        assert not hasattr(window, gone), gone
    # #586: the walks that clicked (and only ran on a fake game after #569) are deleted
    for module in ("lobby", "lobby_scan", "new_game", "load_walk", "restart"):
        with pytest.raises(ModuleNotFoundError):
            importlib.import_module(f"hoi4_harness.campaign.{module}")
    assert not hasattr(launch, "GameRestarter") and not hasattr(launch, "build_for_run")
    assert not hasattr(runner, "_lobby_clicker")


def test_568_a_campaign_that_asks_for_a_click_restart_fails_its_check():
    from hoi4_harness.campaign import preflight
    from hoi4_harness.config import HarnessConfig

    checks = preflight.check_focus_policy(HarnessConfig(campaign_on_memory="restart"))
    failed = {c.name for c in checks if c.status == preflight.FAIL}
    assert "restart" in failed
    quiet = preflight.check_focus_policy(HarnessConfig())
    assert not [c for c in quiet if c.status == preflight.FAIL]


# --- loading a save without the menu walk -----------------------------------------------------------


def _session(tmp_path, **kw):
    from hoi4_harness import play_session

    user = tmp_path / "user"
    (user / "save games").mkdir(parents=True)
    said = []
    session = play_session.Session("HAI", ["GER"], game_dir=tmp_path / "game", user_dir=user,
                                   run_root=tmp_path / "runs", out=said.append,
                                   running=lambda: False, launch_game=False, **kw)
    return session, user, said


def test_568_continue_save_adds_the_games_own_load_argument_and_points_it_at_the_save(tmp_path):
    from hoi4_harness import play_session

    session, user, said = _session(tmp_path, continue_save="rehearsal_1939")
    (user / "save games" / "rehearsal_1939.hoi4").write_text("HOI4txt", encoding="utf-8")
    (user / "continue_game.json").write_text('{"filename": "old.hoi4"}', encoding="utf-8")
    assert session.game_args() == ("-gdpr-compliant", "-continuelastsave")
    session.point_continue()
    now = json.loads((user / "continue_game.json").read_text(encoding="utf-8"))
    assert now["filename"] == "rehearsal_1939.hoi4" and now["title"] == "rehearsal_1939"
    kept = session.dir / "continue_game.json.before"
    assert json.loads(kept.read_text(encoding="utf-8")) == {"filename": "old.hoi4"}
    assert "nothing to click" in session.how_to_start()
    assert play_session.CONTINUE_ARG in " ".join(said)


def test_568_without_continue_save_the_person_is_told_what_to_click_and_nothing_is_added(tmp_path):
    session, user, _ = _session(tmp_path)
    assert session.game_args() == ("-gdpr-compliant",)
    session.point_continue()
    assert not (user / "continue_game.json").exists()
    assert "Single Player" in session.how_to_start() and "Continue" in session.how_to_start()


def test_568_continue_save_refuses_a_save_that_is_not_there_before_anything_starts(tmp_path):
    from hoi4_harness import play_session

    session, user, _ = _session(tmp_path, continue_save="missing")
    (user / "save games" / "other.hoi4").write_text("x", encoding="utf-8")
    with pytest.raises(play_session.LaunchRefused, match="no save 'missing'.*other"):
        session.point_continue()
    assert not (user / "continue_game.json").exists()
    with pytest.raises(play_session.LaunchRefused, match="not a path"):
        _session(tmp_path / "b", continue_save="../x")[0].point_continue()
    bare = _session(tmp_path / "c", continue_save="")[0]
    with pytest.raises(play_session.LaunchRefused, match="continue_game.json is missing"):
        bare.continue_target()
    assert any("no save 'missing'" in p for p in session.check())      # a dry run says so too


def test_568_a_refused_launch_puts_the_persons_continue_back(tmp_path):
    session, user, _ = _session(tmp_path, continue_save="rehearsal_1939")
    (user / "save games" / "rehearsal_1939.hoi4").write_text("x", encoding="utf-8")
    (user / "continue_game.json").write_text('{"filename": "mine.hoi4"}', encoding="utf-8")
    session.point_continue()
    assert "rehearsal_1939" in (user / "continue_game.json").read_text(encoding="utf-8")
    session.restore_continue()
    assert json.loads((user / "continue_game.json").read_text(encoding="utf-8")) == {"filename": "mine.hoi4"}
    # and with no file before, none is left behind
    other, user2, _ = _session(tmp_path / "b", continue_save="s")
    (user2 / "save games" / "s.hoi4").write_text("x", encoding="utf-8")
    other.point_continue()
    other.restore_continue()
    assert not (user2 / "continue_game.json").exists()
    # a session that wrote nothing touches nothing
    plain, user3, _ = _session(tmp_path / "c")
    (user3 / "continue_game.json").write_text("{}", encoding="utf-8")
    plain.restore_continue()
    assert (user3 / "continue_game.json").read_text(encoding="utf-8") == "{}"


def test_568_the_launch_goes_out_with_the_load_argument(tmp_path, monkeypatch):

    spawned = []

    class Game:
        pid = None

    def spawn(command, **kw):
        spawned.append(list(command))
        return Game()

    session, user, _ = _session(tmp_path, continue_save="autosave", spawn=spawn)
    (user / "save games" / "autosave.hoi4").write_text("x", encoding="utf-8")
    session.launch_game = True
    monkeypatch.setattr(session.game_pids, "start", lambda: None)
    session.launch()
    assert spawned and spawned[0][-2:] == ["-gdpr-compliant", "-continuelastsave"]


# --- the clock and the save from a terminal ----------------------------------------------------------


class _Channel:
    def __init__(self, paused=True):
        self.paused, self.posted = paused, []

    def ready(self):
        return True

    def state(self, timeout=5.0):
        from hoi4_harness import cmdchannel

        return cmdchannel.Ack(seq=0, posted=False, paused=self.paused, speed=2)

    def post_wait(self, recipe, timeout=5.0, **kw):
        from hoi4_harness import cmdchannel

        self.posted.append(recipe)
        if recipe.flags & cmdchannel.FLAG_IF_PAUSED:
            self.paused = False
        elif recipe.flags & cmdchannel.FLAG_IF_RUNNING:
            self.paused = True
        return cmdchannel.Ack(seq=len(self.posted), posted=True, paused=self.paused, speed=2)


def _run_folder(tmp_path, owner):
    run = tmp_path / "play-none-vs-ger"
    run.mkdir(parents=True)
    dll = tmp_path / "llmb_cmd.dll"
    dll.write_bytes(b"MZ")
    (run / "session.json").write_text(json.dumps(
        {"me": None if owner == "harness" else "HAI", "ais": ["GER"], "clock_owner": owner,
         "command_dll": str(dll), "user_dir": str(tmp_path / "user")}), encoding="utf-8")
    return run


def _link(channel):
    class Link:
        pid = 4242

        def __init__(self, pid_files, save, dll, log=None):
            self.pid_files = pid_files

        def channel(self):
            return channel

    Link.channel = lambda self: channel
    return Link


def test_568_the_clock_command_resumes_pauses_and_saves_through_the_command_dll(tmp_path):
    from hoi4_harness import clock as game_clock

    channel = _Channel(paused=True)
    clock = game_clock.for_session(_run_folder(tmp_path, "harness"), link_fn=_link(channel))
    assert clock.state().paused is True
    assert clock.resume() is True and channel.paused is False
    assert clock.pause() is True and channel.paused is True
    clock.save()
    clock.set_speed(4)
    assert len(channel.posted) == 4                  # resume, pause, save, speed: four commands


def test_568_the_clock_command_refuses_a_clock_a_person_owns(tmp_path):
    from hoi4_harness import clock as game_clock

    channel = _Channel(paused=True)
    clock = game_clock.for_session(_run_folder(tmp_path, "player"), link_fn=_link(channel))
    for act in (clock.resume, clock.pause, clock.save, lambda: clock.set_speed(3)):
        with pytest.raises(game_clock.ClockRefused, match="a person owns the game clock"):
            act()
    assert channel.posted == []
    with pytest.raises(game_clock.ClockRefused, match="not a play-ai session"):
        game_clock.for_session(tmp_path / "nowhere")
    run = _run_folder(tmp_path / "b", "harness")
    (tmp_path / "b" / "llmb_cmd.dll").unlink()
    with pytest.raises(game_clock.ClockRefused, match="no command DLL"):
        game_clock.for_session(run)


def test_568_the_cli_has_the_clock_and_the_continue_save_flag(tmp_path, capsys):
    from hoi4_harness import cli

    parser = cli.build_parser() if hasattr(cli, "build_parser") else None
    if parser is None:
        pytest.skip("the cli has no build_parser")
    args = parser.parse_args(["play-ai", "--me", "HAI", "--ai", "GER", "--continue-save"])
    assert args.continue_save == ""
    args = parser.parse_args(["play-ai", "--me", "HAI", "--ai", "GER", "--continue-save", "r9"])
    assert args.continue_save == "r9"
    assert parser.parse_args(["play-ai", "--me", "HAI", "--ai", "GER"]).continue_save is None
    args = parser.parse_args(["clock", "resume", "--run", str(tmp_path / "nowhere")])
    assert isinstance(args, argparse.Namespace) and args.func(args) == 1
    assert "not a play-ai session" in capsys.readouterr().err
    for flag in ("--new-game", "--lobby-rule", "--lobby-scan"):
        with pytest.raises(SystemExit):                          # #586: refused as it is parsed
            parser.parse_args(["play", flag])
        assert "continue-save" in capsys.readouterr().err


# --- the tests' own guard ----------------------------------------------------------------------------


@pytest.mark.parametrize("module", sorted(input_ban.INPUT_MODULES))
def test_568_no_input_library_can_be_imported_in_a_test(module):
    with pytest.raises(ImportError):
        __import__(module)
