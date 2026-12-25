"""What counts as synthetic input (#568), for the scan in test_568_no_synthetic_input.py and the
import block in conftest.py. Not an allowlist: there is no list of files or lines that may.

The owner's rule (2026-12-25): an agent does not click. The harness sends no mouse or keyboard
input to the game or to any window; see src/hoi4_harness/no_input.py.
"""

from __future__ import annotations

import ast
import re
from dataclasses import dataclass
from pathlib import Path

#: Libraries whose purpose is sending input (or that bundle it). Matched on an absolute import's
#: first name, and on any dotted part for the two that live inside other packages.
INPUT_MODULES = frozenset({
    "pyautogui", "pynput", "pydirectinput", "pydirectinput_rgx", "keyboard", "mouse", "pywinauto",
    "autoit", "pyautoit", "ahk", "autopy", "uiautomation", "pymouse", "pykeyboard", "pyuserinput",
    "uinput", "evdev", "interception", "win32api", "win32gui", "win32con",
})
#: The same without the three that are also everyday words (``interception`` is an air mission):
#: these count wherever a string names them, the three only as an import.
NAMED_MODULES = INPUT_MODULES - {"keyboard", "mouse", "interception"}
INPUT_SUBMODULES = frozenset({"xtest", "XTEST"})

#: Operating-system calls, structures and constants that send or forge input, as whole words.
#: Found as a name, an attribute, or inside any string that is not a docstring (so
#: ``getattr(user32, "SendInput")`` and code handed to ``python -c`` or PowerShell count too).
INPUT_TOKENS = re.compile(r"""(?<![A-Za-z0-9_])(?:
      SendInput | keybd_event | mouse_event | BlockInput
    | Set(?:Physical)?CursorPos | ClipCursor
    | (?:Post|Send|SendNotify|PostThread)Message(?:Timeout|Callback)?[AW]? | SendDlgItemMessage[AW]?
    | WM_(?:SYS)?(?:KEYDOWN|KEYUP|CHAR|DEADCHAR) | WM_[LRMX]BUTTON(?:DOWN|UP|DBLCLK)
    | WM_MOUSE(?:MOVE|WHEEL|HWHEEL) | WM_INPUTLANGCHANGEREQUEST | WM_COMMAND | WM_SYSCOMMAND
    | KEYEVENTF_[A-Z]+ | MOUSEEVENTF_[A-Z]+ | KEYBDINPUT | MOUSEINPUT | HARDWAREINPUT
    | INPUT_(?:KEYBOARD|MOUSE|HARDWARE)
    | XTest[A-Za-z]* | XWarpPointer | XSendKeyEvent
    | CGEventPost[A-Za-z]* | CGEventCreate(?:Keyboard|Mouse|ScrollWheel)Event[0-9A-Za-z]*
    | CGWarpMouseCursorPosition | CGDisplayMoveCursorToPoint | IOHIDPostEvent
    | AXUIElementPerformAction | SendKeys | SendWait | AppActivate
    | Inject(?:Keyboard|Mouse|Touch|SyntheticPointer)Input | NtUserSendInput | WriteConsoleInput[AW]?
    | accDoDefaultAction | event_generate
    | ydotool | wtype | cliclick | xte | AutoHotkey | nircmd
)(?![A-Za-z0-9_])""", re.VERBOSE)

#: xdotool reads (the focused window's name) and sends. Only its sending verbs are input; a
#: string naming one counts when ``xdotool`` is named in the same file.
XDOTOOL_VERBS = frozenset({"key", "keydown", "keyup", "type", "click", "mousemove", "mousedown",
                           "mouseup", "mousemove_relative", "windowactivate", "windowfocus",
                           "windowraise", "windowmap", "windowminimize", "windowkill"})
#: AppleScript that drives the keyboard or mouse through System Events.
APPLESCRIPT = re.compile(r"\b(?:keystroke|key code|click at|key down|key up)\b")

#: Calls that put a window in front. Not input, but pulling the game over what the person is
#: doing was the other half of every click path. They may exist only where the person asked for
#: it with their own key or click: the chat overlay's ``activate``.
FOCUS_TOKENS = re.compile(r"""(?<![A-Za-z0-9_])(?:
      SetForegroundWindow | BringWindowToTop | SwitchToThisWindow | AttachThreadInput | SetFocus
    | SetActiveWindow | AllowSetForegroundWindow | LockSetForegroundWindow
    | ShowWindow(?:Async)? | SetWindowPos | SetWindowPlacement | wmctrl
    | XSetInputFocus | XRaiseWindow | XSendEvent | XMapRaised
    | activateWithOptions[:_]? | activateIgnoringOtherApps[:_]? | makeKeyAndOrderFront[:_]?
)(?![A-Za-z0-9_])""", re.VERBOSE)
#: AppleScript that puts an application in front.
APPLESCRIPT_FRONT = re.compile(r"tell application\b.*\b(?:to activate|activate\b)|\bset frontmost\b", re.S)

#: Source that is not Python is scanned as text, comments and all.
TEXT_SUFFIXES = frozenset({".c", ".h", ".cpp", ".hpp", ".cc", ".js", ".ts", ".ps1", ".psm1", ".sh",
                           ".bat", ".cmd", ".ahk", ".au3", ".vbs", ".lua", ".rs", ".go", ".cs"})


@dataclass(frozen=True)
class Hit:
    path: str
    line: int
    what: str

    def __str__(self) -> str:
        return f"{self.path}:{self.line}: {self.what}"


def _docstrings(tree: ast.AST) -> set[int]:
    """ids of the string constants that are bare expression statements (docstrings and the
    ``#:``-style notes written as strings): prose, not code."""
    return {id(node.value) for node in ast.walk(tree)
            if isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant)
            and isinstance(node.value.value, str)}


def _strings(tree: ast.AST):
    prose = _docstrings(tree)
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and id(node) not in prose:
            if isinstance(node.value, str):
                yield node, node.value
            elif isinstance(node.value, bytes):
                yield node, node.value.decode("latin-1")


def _words(tree: ast.AST):
    """Every identifier the code uses or defines, and every non-docstring string, with its line."""
    for node in ast.walk(tree):
        if isinstance(node, ast.Name):
            yield node.lineno, node.id
        elif isinstance(node, ast.Attribute):
            yield node.lineno, node.attr
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            yield node.lineno, node.name
        elif isinstance(node, ast.arg):
            yield node.lineno, node.arg
        elif isinstance(node, ast.keyword) and node.arg:
            yield node.value.lineno, node.arg
    for node, text in _strings(tree):
        yield node.lineno, text


def _imports(tree: ast.AST):
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                yield node.lineno, alias.name
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            yield node.lineno, node.module
            for alias in node.names:
                yield node.lineno, f"{node.module}.{alias.name}"


def _module_hit(name: str) -> str | None:
    parts = name.split(".")
    if parts[0] in INPUT_MODULES:
        return parts[0]
    found = INPUT_SUBMODULES.intersection(parts)
    return next(iter(found), None)


def scan_python(text: str, path: str = "<text>") -> list[Hit]:
    """Every way ``text`` (Python source) imports an input library or names an input API."""
    tree = ast.parse(text, filename=path)
    hits = []
    for line, name in _imports(tree):
        module = _module_hit(name)
        if module:
            hits.append(Hit(path, line, f"imports the input library {module}"))
    strings = list(_strings(tree))
    for node, value in strings:
        # importlib.import_module("pyautogui"), __import__("pynput"), sys.modules["keyboard"]
        if value.split(".")[0] in NAMED_MODULES and value.replace(".", "").isidentifier():
            hits.append(Hit(path, node.lineno, f"names the input library {value}"))
    for line, word in _words(tree):
        for match in INPUT_TOKENS.finditer(word):
            hits.append(Hit(path, line, f"input API {match.group(0)}"))
        if APPLESCRIPT.search(word) and "System Events" in text:
            hits.append(Hit(path, line, "AppleScript input through System Events"))
    for node, value in strings:                 # one string: os.system("xdotool click 1")
        words = value.split()
        if "xdotool" in words and XDOTOOL_VERBS.intersection(words):
            hits.append(Hit(path, node.lineno, f"xdotool {sorted(XDOTOOL_VERBS.intersection(words))[0]}"))
    for node in ast.walk(tree):                 # one command: ["xdotool", "key", "space"]
        if isinstance(node, (ast.List, ast.Tuple)):
            items = [e.value for e in node.elts if isinstance(e, ast.Constant) and isinstance(e.value, str)]
            if "xdotool" in items and XDOTOOL_VERBS.intersection(items):
                hits.append(Hit(path, node.lineno, f"xdotool {sorted(XDOTOOL_VERBS.intersection(items))[0]}"))
    for node in ast.walk(tree):                 # __import__("keyboard"), import_module("mouse")
        if isinstance(node, ast.Call):
            called = node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, "id", "")
            if called in ("__import__", "import_module", "find_spec"):
                for arg in node.args[:1]:
                    named = arg.value if isinstance(arg, ast.Constant) else None
                    if isinstance(named, str) and _module_hit(named):
                        hits.append(Hit(path, node.lineno, f"imports the input library {arg.value}"))
        elif isinstance(node, ast.Subscript) and isinstance(node.slice, ast.Constant) \
                and isinstance(node.slice.value, str) and _module_hit(node.slice.value) \
                and getattr(node.value, "attr", "") == "modules":
            hits.append(Hit(path, node.lineno, f"imports the input library {node.slice.value}"))
    return sorted(set(hits), key=lambda h: (h.line, h.what))


def scan_text(text: str, path: str = "<text>") -> list[Hit]:
    """The same for source that is not Python: every line, comments included."""
    hits = []
    for number, line in enumerate(text.splitlines(), 1):
        for match in INPUT_TOKENS.finditer(line):
            hits.append(Hit(path, number, f"input API {match.group(0)}"))
        for module in NAMED_MODULES:
            if re.search(rf"(?<![A-Za-z0-9_]){re.escape(module)}(?![A-Za-z0-9_])", line):
                hits.append(Hit(path, number, f"names the input library {module}"))
    return hits


def focus_calls(text: str, path: str = "<text>") -> list[tuple[Hit, str]]:
    """Every use of a bring-to-front call in Python source, with the function it is in."""
    tree = ast.parse(text, filename=path)
    owner: dict[int, str] = {}

    def walk(node: ast.AST, inside: str) -> None:
        for child in ast.iter_child_nodes(node):
            name = child.name if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)) else inside
            owner[id(child)] = name
            walk(child, name)

    walk(tree, "<module>")
    prose = _docstrings(tree)
    out = []
    for node in ast.walk(tree):
        word = None
        if isinstance(node, ast.Name):
            word = node.id
        elif isinstance(node, ast.Attribute):
            word = node.attr
        elif isinstance(node, ast.Constant) and id(node) not in prose:
            word = (node.value if isinstance(node.value, str)
                    else node.value.decode("latin-1") if isinstance(node.value, bytes) else None)
        if word is None:
            continue
        found = [m.group(0) for m in FOCUS_TOKENS.finditer(word)]
        if isinstance(node, ast.Constant) and APPLESCRIPT_FRONT.search(word):
            found.append("AppleScript activate")
        for name in found:
            out.append((Hit(path, node.lineno, f"focus call {name}"), owner.get(id(node), "?")))
    return out


def shipped_sources(repo: Path) -> list[Path]:
    """Every source file that can run: all of ``src``, ``scripts``, ``mod``, ``bench`` and
    ``examples``, and the top-level scripts. Tests are not shipped and hold this list."""
    found = []
    for folder in ("src", "scripts", "mod", "bench", "examples", ".github", ".claude"):
        root = repo / folder
        if root.is_dir():
            found += [p for p in root.rglob("*") if p.is_file()
                      and (p.suffix == ".py" or p.suffix in TEXT_SUFFIXES)]
    found += [p for p in repo.glob("*.py")]
    return sorted(found)


def scan_file(path: Path, repo: Path) -> list[Hit]:
    shown = path.relative_to(repo).as_posix()
    text = path.read_text(encoding="utf-8", errors="replace")
    return scan_python(text, shown) if path.suffix == ".py" else scan_text(text, shown)


def scan_test_code(text: str, path: str = "<text>") -> list[Hit]:
    """For the tests themselves, which hold the banned words as strings (the negative controls):
    imports, and input APIs used as a name or an attribute. A test can run on the person's own
    PC with the game open, so it may not send input either."""
    tree = ast.parse(text, filename=path)
    hits = []
    for line, name in _imports(tree):
        module = _module_hit(name)
        if module:
            hits.append(Hit(path, line, f"imports the input library {module}"))
    for node in ast.walk(tree):
        word = (node.id if isinstance(node, ast.Name)
                else node.attr if isinstance(node, ast.Attribute) else None)
        if word and INPUT_TOKENS.fullmatch(word):
            hits.append(Hit(path, node.lineno, f"input API {word}"))
    return hits
