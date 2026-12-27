"""The chat drawn on the game: a HOI4-styled panel over the game window (docs/chat.md).

HOI4 gives a mod no text box and loads no new text while it runs, so a chat cannot live inside
the game's own interface. This one lives on it: a borderless, always-on-top panel placed over
the game window's lower left, moved with it, and hidden whenever the game is not the window in
front (so it never floats over other programs). It needs the game in borderless or windowed
mode; exclusive fullscreen hides every other window.

* The column on the left lists the channels (chat_gui.ChatModel): Everyone, each country (its map
  colour, its game name, ``AI · <model>``, its status and unread count), the person's faction,
  and Overheard (spectating only, italic and dimmed). Click one to read it; what you type goes to
  the selected channel.
* Click the line at the bottom (or press Ctrl+Enter in the game) to type; Enter sends and gives
  the keyboard back to the game; Esc gives it back without sending and keeps the draft. A click
  elsewhere on the panel gives the game its keyboard back too. The hand-off is a plain
  SetForegroundWindow while this process holds the foreground, never a join of input queues
  (#1010, #1013, #1014).
* Drag the title bar to move the panel, the grip at its lower right to resize it, or the size
  button to cycle three presets; the spot is remembered per monitor relative to the game window
  (overlay_place.py, ``overlay_place.json``; #1011). ``--stand-in`` runs it on a stand-in game
  window, with no game (overlay_standin.py).
* The strip above the conversation is the alerts feed (chat.AlertFeed): the newest alert, coloured
  by severity, with a count of unread ones; click it to open the list.
* A long message folds under "more"; "SOV is typing..." comes from the responder itself
  (typing.json). The minus button folds the panel to a tab that counts unread lines and alerts.
* Until the game's clock first moves in this session (StartFold), the panel stays folded and its
  tab sits at the bottom centre, clear of the main menu and the Load screen's save list, bottom
  buttons and START (#366). The first time the game date advances it opens, once, unless the
  person folded or opened it by hand before then.

Messages go through chat.py, the same files ``hoi4-harness chat`` and the baked plan's
``--chat`` read and write. Unread markers persist in ``overlay_seen.json``. Nothing is typed into
the game, ever.

An overlay ends with its session (#374): play-ai passes ``--parent-pid`` (the overlay exits once
that process is gone) and its ``pids.json`` (the overlay follows only that session's game). The
overlay follows one game, the first window it attaches to, never another HOI4 window that shows
up later; in a session it exits when that game exits. Started by hand, it may move to a game
started again, but once no game window has been there for ``LINGER_S`` it exits.
"""

from __future__ import annotations

import json
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from .chat import Message, _day
from .chat_gui import GLOBAL, OVERHEARD, ChatModel, fold

POLL_MS = 250
#: The file reads (chat, typing, alerts) run every this many ticks: 1 s.
READ_EVERY = 4
WIDTH, HEIGHT = 600, 300
COLUMN = 150
#: Where the panel sits in the game window: from the left edge, and above the bottom edge
#: (clear of the game's bottom-left army and event bars at 1080p and below).
MARGIN_X, MARGIN_BOTTOM = 14, 190
GAME_TITLE = "Hearts of Iron IV"
#: A hand-started overlay waits this long for a game after its game window has gone (#374).
LINGER_S = 600.0
#: In a session, how long the overlay waits for its pids.json to name a relaunch after its game
#: exits (the list is refreshed every 2 s, play-ai looks for a game every 5 s; #374).
RELAUNCH_GRACE_S = 20.0

# HOI4's own palette: dark olive panels, brass borders, parchment text.
BG, PANEL, BORDER, TEXT, DIM, THEIRS, MINE = ("#14150f", "#1f2118", "#a88d4f", "#e6dcc3",
                                               "#8f8a76", "#e3c77d", "#a9c1d9")
#: Faction ink, and the alert strip's colour per severity.
FACTION_INK, URGENT, WARN = "#b9c98a", "#d9694f", "#e3a94f"
SEVERITY_INK = {"urgent": URGENT, "warn": WARN, "info": DIM}
FONT = ("Georgia", 10)
TITLE_FONT = ("Georgia", 11, "bold")


@dataclass
class Rect:
    left: int
    top: int
    right: int
    bottom: int


def place(game: Rect, width: int = WIDTH, height: int = HEIGHT) -> tuple[int, int]:
    """The panel's top-left corner for a game window at ``game``."""
    x = game.left + MARGIN_X
    y = max(game.top + 40, game.bottom - MARGIN_BOTTOM - height)
    return x, y


#: The screen size the menu rectangles below were measured at; they scale with the window.
REFERENCE = (1920, 1080)
#: What the folded tab must not cover before the game starts, at 1920x1080 (#366, 12-18
#: rehearsal): ``(left, top, right, bottom)``.
MENU_KEEP_CLEAR = {
    "save list": (20, 360, 430, 950),               # the Load screen's left column
    "bottom buttons": (20, 1010, 610, 1045),        # Back to Menu, Load, Options
    "START": (1600, 1010, 1880, 1045),
    "lobby rules": (1560, 740, 1900, 950),          # Custom Game Rules (1640, 764), Historical (1862, 929)
    "top bar": (0, 0, 1920, 80),                    # the in-game date bar and the menu's top row
}
#: Where the pre-game tab's bottom edge sits at 1920x1080: just above the bottom bar's buttons,
#: centred left to right, over the lobby's map.
PRE_GAME_BOTTOM = 995


def keep_clear(game: Rect) -> dict[str, Rect]:
    """MENU_KEEP_CLEAR scaled to the game window ``game``, in the same pixels as ``game``."""
    sx, sy = (game.right - game.left) / REFERENCE[0], (game.bottom - game.top) / REFERENCE[1]
    return {name: Rect(game.left + round(x0 * sx), game.top + round(y0 * sy),
                       game.left + round(x1 * sx), game.top + round(y1 * sy))
            for name, (x0, y0, x1, y1) in MENU_KEEP_CLEAR.items()}


def overlaps(a: Rect, b: Rect) -> bool:
    return a.left < b.right and b.left < a.right and a.top < b.bottom and b.top < a.bottom


def place_folded(game: Rect, width: int, height: int, started: bool,
                 anchor: tuple[int, int] | None = None) -> tuple[int, int]:
    """The folded tab's top-left corner (``width`` x ``height``). Once the game has started it
    sits where the open panel's bottom-left corner is (``anchor``, the panel's left and bottom,
    wherever the person moved it, #1011); before that, at the bottom centre, where it covers none
    of MENU_KEEP_CLEAR (on 12-18 the lower-left spot hid the save list, #366)."""
    if started:
        if anchor is not None:
            return anchor[0], anchor[1] - height
        x, y = place(game)
        return x, y + HEIGHT - height
    gw, gh = game.right - game.left, game.bottom - game.top
    x = game.left + (gw - width) // 2
    y = game.top + round(PRE_GAME_BOTTOM * gh / REFERENCE[1]) - height
    return x, max(game.top, y)


#: The most a running clock moves between two reads of the game date, in _day units (about four
#: months): the date file can lag the clock by weeks at speed 5, a lobby switching to a later
#: bookmark or save jumps by more (#366).
START_STEP = 4 * 32


class StartFold:
    """The panel is folded until the game's clock first moves in this session (#366).

    ``step(date)`` takes the game date as the responders last wrote it (chat.ChatLog.game_date,
    from ``game_date.json``, which play_session deletes at session start) and returns True once:
    the first time that date is later than the one read before it, when the panel should open.
    A date that goes back (a stale file, another save loaded), or jumps ahead by more than a running
    clock moves between two reads (START_STEP: a later bookmark or save built in the lobby), is
    only the new baseline. After
    the person folds or opens the panel by hand (``by_hand``), nothing opens it automatically."""

    def __init__(self):
        self.last: int | None = None
        self.started = False
        self.hand = False

    def by_hand(self) -> None:
        self.hand = True

    def step(self, date: str | None) -> bool:
        if self.started:
            return False
        day = _day(date)
        if day is None:
            return False
        if self.last is not None and 0 < day - self.last <= START_STEP:
            self.started = True
            return not self.hand
        self.last = day
        return False


def tab_text(channels, unread_alerts: int = 0) -> str:
    """The folded tab: unread lines in every channel (the selected one too: folded, nothing is
    marked read, and on 12-18 a line in Everyone was not counted), and unread alerts."""
    total = sum(c.unread for c in channels)
    return ("✉ Chat" + (f"  ({total} new)" if total else "")
            + (f"  ⚑ {unread_alerts}" if unread_alerts else ""))


def is_game_title(title: str) -> bool:
    """The game window's title: "Hearts of Iron IV", with the renderer after it on 1.20."""
    return title == GAME_TITLE or title.startswith(GAME_TITLE + " (")


def should_show(foreground: int | None, game: int | None, own: set[int]) -> bool:
    """Shown while the game or the panel itself is the window in front."""
    return bool(foreground) and (foreground == game or foreground in own)


def conversation(messages: list[Message], tag: str) -> list[Message]:
    """The lines between the person and ``tag``, and global lines, oldest first. (The panel now
    reads ChatModel.conversation per channel; this stays for callers of the one-thread view.)"""
    tag = tag.upper()
    return [m for m in messages
            if (m.frm == "person" and m.to in (tag, "global"))
            or (m.frm == tag and m.to in ("person", "global"))]


def awaiting_reply(lines: list[Message]) -> bool:
    return bool(lines) and lines[-1].frm == "person"


def ai_tags(players_path: Path | None = None) -> list[str]:
    from .players import PlayersRegistry

    try:
        players = PlayersRegistry(players_path).players()
    except (OSError, ValueError):
        return []
    # ``alive`` is a property (live 12-16 ``p.alive()`` raised TypeError on every header click).
    live = [p.tag for p in players if p.alive]
    return live or [p.tag for p in players]


@dataclass(frozen=True)
class Block:
    """One message as the panel draws it."""
    id: int
    who: str
    when: str
    shown: str
    more: str
    style: str        # "mine", "theirs", "faction" or "overheard"
    less: bool = False  # opened past the fold: a "less" link folds it again (#1015)


def blocks(model: ChatModel, channel_id: str, expanded=frozenset(), last: int = 40) -> list[Block]:
    """The channel's newest ``last`` messages, each folded past FOLD_LINES unless its id is in
    ``expanded``."""
    out = []
    channel_style = "overheard" if channel_id == OVERHEARD else (
        "faction" if channel_id.startswith("faction:") else "")
    for m in model.conversation(channel_id)[-last:]:
        if channel_id == OVERHEARD:
            to = model.factions.name(m.to) if m.is_faction else model.name(m.to)
            who = f"{model.name(m.frm)} to {to}"
        elif m.frm == "person":
            who = "You" if channel_id != GLOBAL else "You (to everyone)"
        else:
            who = model.name(m.frm)
        shown, more = fold(m.text)
        less = bool(more) and m.id in expanded
        if less:
            shown, more = m.text, ""
        style = channel_style or ("mine" if m.frm == "person" else "theirs")
        out.append(Block(m.id, who, m.date or "", shown, more, style, less))
    return out


def alert_strip(model: ChatModel) -> tuple[str, str, int]:
    """``(text, severity, unread)`` for the strip: the newest alert the person may see."""
    shown = model.alerts(1)
    if not shown:
        return "", "info", 0
    a = shown[-1]
    who = f"{model.name(a.tag)}: " if a.tag else ""
    when = f"{a.date}  " if a.date else ""
    return f"{when}{who}{a.text}", a.severity, model.unread_alerts()


def _connection(pid_file: Path | None):
    """The session's connection.Watch (#1071): pids.json sits in the play-ai session folder."""
    if not pid_file:
        return None
    from .connection import Watch

    try:
        return Watch.for_session(Path(pid_file).parent)
    except Exception:  # noqa: BLE001 - the panel opens without the line
        return None


def start_channel(arg: str | None) -> str:
    """The channel the panel opens on: Everyone unless a country is named (play_session names
    the AI country when there is exactly one, else Everyone)."""
    if not arg or arg.strip().lower() in ("global", "everyone", "all"):
        return GLOBAL
    return arg.strip().upper() if len(arg.strip()) == 3 else arg.strip()


class Lifetime:
    """Which game window the overlay follows, and when it should end (#374). Pure: the probes
    come in from outside.

    ``parent_alive``: None when started by hand, else whether the session's process (play-ai)
    still runs. ``session_games``: the live game PIDs of the session's pids.json (#354), or None.
    ``alive(pid)``: whether a process still runs. ``step`` takes the HOI4 windows on screen as
    (hwnd, pid) pairs, returns the window to follow (or None), and sets ``reason`` once the
    overlay should exit."""

    def __init__(self, *, parent_alive: Callable[[], bool] | None = None,
                 session_games: Callable[[], list[int]] | None = None,
                 alive: Callable[[int], bool] = lambda pid: True,
                 clock: Callable[[], float] = time.monotonic, linger_s: float = LINGER_S):
        self.parent_alive, self.session_games, self.alive = parent_alive, session_games, alive
        self.clock, self.linger_s = clock, float(linger_s)
        self.pid: int | None = None              # the game process followed, once bound
        self.gone_since: float | None = None
        self.reason: str | None = None

    @property
    def session(self) -> bool:
        return self.parent_alive is not None

    def pick(self, windows: list[tuple[int, int]]) -> tuple[int, int] | None:
        """A game window this overlay may follow: with a session pid file, only a game it lists
        as live (none listed yet: none, not whichever HOI4 window is there); otherwise the first."""
        if self.session_games is not None:
            allowed = set(self.session_games() or [])
            windows = [w for w in windows if w[1] in allowed]
        return windows[0] if windows else None

    def _bind(self, found: tuple[int, int]) -> int:
        self.pid, self.gone_since = found[1], None
        self.alive(self.pid)            # the process handle is taken now, while its window is up
        return found[0]

    def step(self, windows: list[tuple[int, int]]) -> int | None:
        if self.reason:
            return None
        if self.parent_alive is not None and not self.parent_alive():
            self.reason = "the session that started this overlay has ended"
            return None
        if self.pid is None:                     # not attached yet: wait for a game
            found = self.pick(windows)
            return self._bind(found) if found else None
        for hwnd, pid in windows:
            if pid == self.pid:
                self.gone_since = None
                return hwnd
        if self.alive(self.pid):                 # still running, no window this moment
            return None
        gone = self.pid
        if self.gone_since is None:
            self.gone_since = self.clock()
        if self.session:                         # a relaunch the session lists, else the end
            if self.session_games is not None:
                found = self.pick(windows)
                if found and found[1] != gone:
                    return self._bind(found)
                # A relaunch the list already names, its window not up yet: wait for it. Not
                # named yet: the list is refreshed every few seconds, so wait a little.
                if any(p != gone and self.alive(p) for p in self.session_games() or []):
                    return None
                if self.clock() - self.gone_since < RELAUNCH_GRACE_S:
                    return None
            self.reason = f"its game (pid {gone}) has exited"
            return None
        if self.clock() - self.gone_since >= self.linger_s:
            self.reason = f"no game window for {self.linger_s / 60:.0f} min after its game closed"
            return None
        found = self.pick(windows)
        return self._bind(found) if found else None


def read_session_games(path: Path) -> list[int]:
    """The live game PIDs of a session's pids.json (session_pids.GamePids rows)."""
    try:
        rows = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    if not isinstance(rows, list):
        return []
    return [int(r["pid"]) for r in rows if isinstance(r, dict) and r.get("role", "game") == "game"
            and r.get("status") == "live" and isinstance(r.get("pid"), int)]


# --- the keyboard --------------------------------------------------------------------------


class Keyboard:
    """Who holds the keyboard, and what the person has typed so far (#1010, #1013). Pure.

    Typing starts only from the person's own gesture: a click on the entry, or Ctrl+Enter in the
    game. A focus change alone never starts it (Tk hands a re-activated window's focus back to the
    entry, so on 12-27 any click on the panel used to start typing and keep the game's keyboard).
    Enter sends; Esc, or another window taking the focus, ends typing and keeps the draft."""

    def __init__(self):
        self.typing = False
        self.draft = ""

    def start(self) -> bool:
        """The person asked to type. True when typing has just started."""
        if self.typing:
            return False
        self.typing = True
        return True

    def enter(self, text: str) -> str | None:
        """Enter: the line to send (None for an empty one). Typing ends; the draft is spent."""
        self.typing = False
        self.draft = ""
        return text.strip() or None

    def refused(self, text: str) -> None:
        """The line was not sent: it stays as the draft."""
        self.draft = text

    def escape(self, text: str) -> None:
        self.typing = False
        self.draft = text

    def focus_lost(self, text: str) -> None:
        if self.typing:
            self.typing = False
            self.draft = text

    def gives_back_on_click(self) -> bool:
        """A click on the panel outside the entry hands the keyboard back unless typing."""
        return not self.typing


#: How often the chat key is read while the game is in front (#1014): a tap is about 100 ms.
KEY_POLL_MS = 30
#: How long a refusal stays on the typing line (#1016).
NOTICE_S = 6.0


# --- the cursor (#1010) --------------------------------------------------------------------


def panel_alpha(environ=None) -> float:
    """The panel's opacity: 1.0 (an ordinary window) unless ``HOI4_OVERLAY_ALPHA`` asks for less.
    Until the 12-27 live check the panel was always a layered window at 0.93, one of the
    candidates for the cursor glitch over it; translucency is now the person's choice."""
    import os

    raw = (environ if environ is not None else os.environ).get("HOI4_OVERLAY_ALPHA", "").strip()
    try:
        value = float(raw) if raw else 1.0
    except ValueError:
        return 1.0
    return min(1.0, max(0.3, value))


def cursor_file(install: Path | None, user_dir: Path | None = None) -> Path | None:
    """The game's own pointer, ``gfx/cursors/normal.cur``: from the last enabled mod that
    replaces it (later mods win, as the game loads them; The New Order, Red Flood and others
    ship their own), else from the game install. None when neither has one.

    HOI4 1.20 draws no cursor of its own: hoi4.exe imports SetCursor, LoadCursorFromFileA and
    CreateIconIndirect, never ShowCursor, and its pointers are the .cur and .ani files in
    gfx/cursors, so Windows draws the game's pointer. Over the panel Windows draws the panel's
    pointer instead; with this file both are the same picture."""
    import re

    from .baseai import enabled_mods

    found = None
    for entry in enabled_mods(user_dir) or []:
        try:
            text = (Path(user_dir) / entry).read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        path = re.search(r'^\s*path\s*=\s*"([^"]+)"', text, re.M)
        if not path:
            continue
        folder = Path(path.group(1))
        if not folder.is_absolute():
            folder = Path(user_dir) / folder
        if (folder / "gfx" / "cursors" / "normal.cur").is_file():
            found = folder / "gfx" / "cursors" / "normal.cur"
    if found is None and install is not None:
        vanilla = Path(install) / "gfx" / "cursors" / "normal.cur"
        found = vanilla if vanilla.is_file() else None
    return found


def tk_cursor(path: Path | None):
    """The Tk cursor spec for ``path`` (a one-item list, so a folder with spaces stays one
    name), or the arrow."""
    return ("@" + Path(path).as_posix(),) if path else "arrow"


# --- Windows -------------------------------------------------------------------------------


def dpi_aware() -> str:  # pragma: no cover - needs Windows
    """Declare the process DPI aware before Tk starts (#1017): per-monitor v2, else per-monitor,
    else system. Unaware, Windows stretches the panel's bitmap on a scaled display (blurry text)
    and measures it in other units than the game window."""
    import ctypes

    user32 = ctypes.windll.user32
    try:
        if user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4)):
            return "per-monitor v2"
    except AttributeError:
        pass
    try:
        if ctypes.windll.shcore.SetProcessDpiAwareness(2) == 0:
            return "per-monitor"
    except (AttributeError, OSError):
        pass
    try:
        if user32.SetProcessDPIAware():
            return "system"
    except AttributeError:
        pass
    return "unaware"


class Win:  # pragma: no cover - needs Windows
    def __init__(self):
        import ctypes
        import os
        from ctypes import wintypes

        self.ct, self.wt = ctypes, wintypes
        self.user32 = ctypes.windll.user32
        self.pid = os.getpid()

    def find_games(self) -> list[tuple[int, int]]:
        """Every visible game window, as (hwnd, the pid of the process that owns it). Its title
        carries the renderer ("Hearts of Iron IV (DirectX 11)"), so it is matched by prefix, not
        exactly (live 12-16)."""
        found: list[tuple[int, int]] = []
        ct, user32 = self.ct, self.user32
        proc = ct.WINFUNCTYPE(ct.c_bool, self.wt.HWND, self.wt.LPARAM)

        def visit(hwnd, _):
            if user32.IsWindowVisible(hwnd):
                buf = ct.create_unicode_buffer(256)
                user32.GetWindowTextW(hwnd, buf, 256)
                if is_game_title(buf.value):
                    pid = self.wt.DWORD()
                    user32.GetWindowThreadProcessId(hwnd, ct.byref(pid))
                    found.append((int(hwnd), int(pid.value)))
            return True

        user32.EnumWindows(proc(visit), 0)
        return found

    def process_alive(self, pid: int) -> bool:
        """Whether ``pid`` still runs. The handle is kept, so a PID Windows hands to a new process
        after this one exits is not mistaken for it."""
        handles = self.__dict__.setdefault("_handles", {})
        kernel32 = self.ct.windll.kernel32
        kernel32.OpenProcess.restype = self.wt.HANDLE
        kernel32.WaitForSingleObject.argtypes = [self.wt.HANDLE, self.wt.DWORD]
        if pid not in handles:
            SYNCHRONIZE, QUERY_LIMITED = 0x00100000, 0x1000
            handles[pid] = kernel32.OpenProcess(SYNCHRONIZE | QUERY_LIMITED, False, int(pid))
        handle = handles[pid]
        if not handle:
            return False
        WAIT_TIMEOUT = 0x102
        return kernel32.WaitForSingleObject(handle, 0) == WAIT_TIMEOUT

    def rect(self, hwnd: int) -> Rect | None:
        r = self.wt.RECT()
        if not self.user32.GetWindowRect(hwnd, self.ct.byref(r)):
            return None
        return Rect(r.left, r.top, r.right, r.bottom)

    def foreground(self) -> int | None:
        return int(self.user32.GetForegroundWindow()) or None

    def holds_foreground(self) -> bool:
        """Whether the window in front belongs to this process: the only time this process may
        hand the foreground on (Windows' own rule for SetForegroundWindow)."""
        front = self.user32.GetForegroundWindow()
        if not front:
            return False
        pid = self.wt.DWORD()
        self.user32.GetWindowThreadProcessId(front, self.ct.byref(pid))
        return int(pid.value) == self.pid

    def iconic(self, hwnd: int) -> bool:
        return bool(self.user32.IsIconic(hwnd))

    def activate(self, hwnd: int) -> bool:
        """Put ``hwnd`` in front, the way any program may (#1010): one SetForegroundWindow, which
        Windows grants only to the process the person is using (their click or key went to it,
        or its registered hotkey was pressed) and refuses otherwise. No AttachThreadInput: until
        #1010 the panel joined its input queue to the game's for the switch, which shares the
        cursor between the two (the second mouse cursor) and is a way around that rule."""
        return bool(self.user32.SetForegroundWindow(hwnd))

    def hotkey(self, panel: int, on: bool) -> bool:
        """Register (or drop) Ctrl+Enter as the panel's hotkey while the game is in front (#1010).
        Pressing a registered hotkey is the person's own key to this process, which is what lets
        the panel take the keyboard on Ctrl+Enter without joining the game's input queue. The game
        does not see Ctrl+Enter while it is registered. ``HOI4_OVERLAY_HOTKEY=0`` turns it off."""
        import os

        MOD_CONTROL, MOD_NOREPEAT, VK_RETURN, ID = 0x0002, 0x4000, 0x0D, 0x4C4C
        if on and os.environ.get("HOI4_OVERLAY_HOTKEY", "1").strip() == "0":
            return False                  # the person's opt-out: Ctrl+Enter stays the game's too
        if on:
            return bool(self.user32.RegisterHotKey(panel, ID, MOD_CONTROL | MOD_NOREPEAT, VK_RETURN))
        return bool(self.user32.UnregisterHotKey(panel, ID))

    def attach(self, panel: int, game: int) -> None:
        """Make the game window the panel's owner: an owned window stays above its owner and
        only it, minimises with it, and has no taskbar or Alt+Tab entry of its own. It is
        also marked a tool window, which keeps it out of Alt+Tab for good."""
        ct, user32 = self.ct, self.user32
        set_long = getattr(user32, "SetWindowLongPtrW", None) or user32.SetWindowLongW
        get_long = getattr(user32, "GetWindowLongPtrW", None) or user32.GetWindowLongW
        set_long.restype = get_long.restype = ct.c_ssize_t
        set_long.argtypes = [self.wt.HWND, ct.c_int, ct.c_ssize_t]
        get_long.argtypes = [self.wt.HWND, ct.c_int]
        GWL_EXSTYLE, GWLP_HWNDPARENT = -20, -8
        WS_EX_TOOLWINDOW, WS_EX_APPWINDOW = 0x80, 0x40000
        style = get_long(panel, GWL_EXSTYLE)
        set_long(panel, GWL_EXSTYLE, (style | WS_EX_TOOLWINDOW) & ~WS_EX_APPWINDOW)
        set_long(panel, GWLP_HWNDPARENT, game)

    def chat_key(self) -> bool:
        """Ctrl and Enter both held down right now (#1014: not "Enter pressed at some time since
        the last read", which an Enter long gone plus a Ctrl+click matched)."""
        state = self.user32.GetAsyncKeyState
        return bool(state(0x11) & 0x8000) and bool(state(0x0D) & 0x8000)

    def image_dir(self, pid: int) -> Path | None:
        """The folder of ``pid``'s executable (the game install), read with
        QueryFullProcessImageNameW; None when Windows will not say."""
        kernel32 = self.ct.windll.kernel32
        kernel32.OpenProcess.restype = self.wt.HANDLE
        handle = kernel32.OpenProcess(0x1000, False, int(pid))      # QUERY_LIMITED_INFORMATION
        if not handle:
            return None
        try:
            size = self.wt.DWORD(1024)
            buf = self.ct.create_unicode_buffer(size.value)
            if not kernel32.QueryFullProcessImageNameW(handle, 0, buf, self.ct.byref(size)):
                return None
            return Path(buf.value).parent
        finally:
            kernel32.CloseHandle(handle)

    def dpi(self, hwnd: int) -> int:
        """The DPI of the monitor ``hwnd`` is on (96 when Windows cannot say)."""
        try:
            return int(self.user32.GetDpiForWindow(hwnd)) or 96
        except AttributeError:
            return 96

    def monitor(self, hwnd: int):
        """``(key, work area)`` of the monitor ``hwnd`` is mostly on: the key is the monitor's
        device name and size, the work area an overlay_place.Box (the screen less the taskbar)."""
        from .overlay_place import Box

        ct, wt = self.ct, self.wt

        class MONITORINFOEXW(ct.Structure):
            _fields_ = [("cbSize", wt.DWORD), ("rcMonitor", wt.RECT), ("rcWork", wt.RECT),
                        ("dwFlags", wt.DWORD), ("szDevice", wt.WCHAR * 32)]

        self.user32.MonitorFromWindow.restype = wt.HANDLE
        handle = self.user32.MonitorFromWindow(hwnd, 2)          # MONITOR_DEFAULTTONEAREST
        info = MONITORINFOEXW()
        info.cbSize = ct.sizeof(MONITORINFOEXW)
        if not handle or not self.user32.GetMonitorInfoW(handle, ct.byref(info)):
            return "default", None
        m, w = info.rcMonitor, info.rcWork
        key = f"{info.szDevice}:{m.right - m.left}x{m.bottom - m.top}"
        return key, Box(w.left, w.top, w.right - w.left, w.bottom - w.top)

    def outer(self, widget) -> int:
        """The top-level window that carries ``widget`` on screen (Tk wraps its own in one)."""
        inner = int(widget.winfo_id())
        return int(self.user32.GetParent(inner)) or inner

    def own(self, widget) -> set[int]:
        return {int(widget.winfo_id()), self.outer(widget)}


# --- the panel -----------------------------------------------------------------------------


class Overlay:  # pragma: no cover - needs a display
    def __init__(self, model: ChatModel, win: Win, channel: str = GLOBAL,
                 lifetime: Lifetime | None = None, clock: Callable[[], float] = time.monotonic):
        import tkinter as tk

        from .overlay_place import FILE_NAME, Places

        self.tk, self.model, self.win, self.clock = tk, model, win, clock
        self.lifetime = lifetime or Lifetime(alive=win.process_alive)
        self.game: int | None = None             # the window followed (Lifetime binds it)
        self.current = channel
        self.expanded: set[int] = set()
        self.folded = False
        self.keys = Keyboard()
        self.visible = True
        self.last_key = False
        self.show_alerts = False
        self.ticks = 0
        self.placed = False
        self.box = None                           # the geometry last set (#1012)
        self.panel = None                         # the open panel's spot on the game (#1011)
        self.drag = None                          # (what, start box, pointer at the press)
        self.hotkey_on = False
        self.notice: tuple[str, float] | None = None
        self.follow = True                        # the conversation follows new lines (#1015)
        self.keep_view = False
        self._stamp = None
        self._column_stamp = None
        #: One cursor over the whole panel (#1010): the game's own once it is found, else the arrow.
        self.cursor = "arrow"
        self._shown: dict[int, dict] = {}         # what each label shows, so a refresh that
        self._tab_measured = None                 # changes nothing redraws nothing
        seen = getattr(model, "seen_path", None)
        self.places = Places(seen.parent / FILE_NAME if seen else None)

        root = self.root = tk.Tk()
        root.title("HOI4 chat")
        root.overrideredirect(True)
        root.attributes("-topmost", True)
        alpha = panel_alpha()
        if alpha < 1.0:                           # a layered window only when asked for (#1010)
            root.attributes("-alpha", alpha)
        root.configure(bg=BORDER, cursor=self.cursor)

        frame = self.frame = tk.Frame(root, bg=BG, padx=6, pady=6)
        frame.pack(fill="both", expand=True, padx=2, pady=2)

        self.column = tk.Frame(frame, bg=BG, width=COLUMN)
        self.column.pack(side="left", fill="y")
        self.column.pack_propagate(False)
        tk.Frame(frame, bg=BORDER, width=1).pack(side="left", fill="y", padx=(4, 6))

        right = tk.Frame(frame, bg=BG)
        right.pack(side="left", fill="both", expand=True)
        # The title bar is the handle the panel is dragged by (#1011).
        head = self.head = tk.Frame(right, bg=BG, cursor=self.cursor)
        head.pack(fill="x")
        self.title = tk.Label(head, bg=BG, fg=THEIRS, font=TITLE_FONT, anchor="w", cursor=self.cursor)
        self.title.pack(side="left", fill="x", expand=True)
        for handle in (head, self.title):
            handle.bind("<ButtonPress-1>", lambda e: self.press(e, "move"))
            handle.bind("<B1-Motion>", self.motion)
            handle.bind("<ButtonRelease-1>", self.release)
        fold_btn = tk.Label(head, text=" – ", bg=BG, fg=DIM, font=TITLE_FONT, cursor=self.cursor)
        fold_btn.pack(side="right")
        fold_btn.bind("<Button-1>", lambda e: self.clicked(lambda: self.set_folded(True)))
        size_btn = tk.Label(head, text=" ▭ ", bg=BG, fg=DIM, font=TITLE_FONT, cursor=self.cursor)
        size_btn.pack(side="right")
        size_btn.bind("<Button-1>", lambda e: self.clicked(self.next_size))
        self.strip = tk.Label(right, bg=PANEL, fg=DIM, font=(FONT[0], FONT[1] - 1), anchor="w",
                              cursor=self.cursor, padx=4)
        self.strip.pack(fill="x", pady=(3, 3))
        # #1071: an LLM country that has not connected, said in plain words above the alerts
        self.conn = tk.Label(right, bg=PANEL, fg=WARN, font=(FONT[0], FONT[1] - 1), anchor="w",
                             justify="left", padx=4, cursor=self.cursor)
        self._conn_text = None
        self.strip.bind("<Button-1>", lambda e: self.clicked(self.toggle_alerts))

        self.text = tk.Text(right, bg=PANEL, fg=TEXT, font=FONT, wrap="word", height=9,
                            relief="flat", borderwidth=0, padx=6, pady=4, cursor=self.cursor,
                            highlightthickness=0)
        self.text.pack(fill="both", expand=True)
        bold = (FONT[0], FONT[1], "bold")
        self.text.tag_configure("theirs", foreground=THEIRS, font=bold)
        self.text.tag_configure("mine", foreground=MINE, font=bold)
        self.text.tag_configure("faction", foreground=FACTION_INK, font=bold)
        self.text.tag_configure("overheard", foreground=DIM, font=(FONT[0], FONT[1], "italic"))
        self.text.tag_configure("overheard_body", foreground=DIM, font=(FONT[0], FONT[1], "italic"))
        self.text.tag_configure("dim", foreground=DIM, font=(FONT[0], FONT[1] - 1, "italic"))
        self.text.tag_configure("more", foreground=BORDER, underline=True)
        for severity, ink in SEVERITY_INK.items():
            self.text.tag_configure(f"alert_{severity}", foreground=ink)
        self.text.configure(state="disabled")
        # The wheel anywhere on the panel scrolls the conversation (#1015).
        root.bind_all("<MouseWheel>", self.wheel)
        root.bind_all("<Button-4>", lambda e: self.scroll(-3))
        root.bind_all("<Button-5>", lambda e: self.scroll(3))

        self.typing_label = tk.Label(right, bg=BG, fg=DIM, font=(FONT[0], FONT[1] - 1, "italic"),
                                     anchor="w")
        self.typing_label.pack(fill="x")
        self.entry = tk.Entry(right, bg=PANEL, fg=TEXT, insertbackground=TEXT, font=FONT,
                              cursor=self.cursor, relief="flat", highlightthickness=1,
                              highlightbackground=BORDER, highlightcolor=THEIRS)
        self.entry.pack(fill="x", pady=(4, 0), ipady=3)
        self.hint = "Click here or press Ctrl+Enter to write..."
        self.show_entry()
        # Typing starts on the person's click, never on a focus change (#1013).
        self.entry.bind("<Button-1>", lambda e: self.open_for_typing())
        self.entry.bind("<Return>", lambda e: self.send())
        self.entry.bind("<Escape>", lambda e: self.escape())
        self.entry.bind("<FocusOut>", lambda e: self.focus_lost())

        # The grip at the lower right resizes the panel (#1011).
        grip = tk.Label(frame, text="◢", bg=BG, fg=BORDER, font=(FONT[0], FONT[1] - 2),
                        cursor=self.cursor)
        grip.place(relx=1.0, rely=1.0, anchor="se")
        grip.bind("<ButtonPress-1>", lambda e: self.press(e, "size"))
        grip.bind("<B1-Motion>", self.motion)
        grip.bind("<ButtonRelease-1>", self.release)

        self.tab = tk.Label(root, bg=BG, fg=THEIRS, font=TITLE_FONT, cursor=self.cursor, padx=10,
                            pady=4)
        self.tab.bind("<Button-1>", lambda e: self.clicked(lambda: self.set_folded(False)))

        # Folded until the game's clock moves: the open panel covers the Load screen (#366).
        self.start = StartFold()
        self.game = self.lifetime.step(self.win.find_games())   # tick() ends it if it must
        self.set_folded(True, by_hand=False)     # placed on the game window when there is one
        if not self.placed:
            root.update_idletasks()
            root.geometry(f"{self.tab.winfo_reqwidth() + 4}x{self.tab.winfo_reqheight() + 4}+40+40")
        root.after(POLL_MS, self.tick)
        root.after(KEY_POLL_MS, self.poll_key)

    # --- state -------------------------------------------------------------------------

    def select(self, channel_id: str) -> None:
        self.current = channel_id
        self.show_alerts = False
        self.follow = True
        self._stamp = None
        self.refresh()

    def toggle_alerts(self) -> None:
        self.show_alerts = not self.show_alerts
        self.follow = True
        self._stamp = None
        self.refresh()

    def set_folded(self, folded: bool, by_hand: bool = True) -> None:
        if by_hand:
            self.start.by_hand()
        self.folded = folded
        if folded:
            self.frame.pack_forget()
            self.tab.pack(fill="both", expand=True, padx=2, pady=2)
        else:
            self.tab.pack_forget()
            self.frame.pack(fill="both", expand=True, padx=2, pady=2)
        self.refresh()
        self.place()

    def draw_column(self, channels) -> None:
        stamp = [(c.id, c.title(), c.colour, c.id == self.current, c.typing) for c in channels]
        if stamp == self._column_stamp:
            return
        self._column_stamp = stamp
        tk = self.tk
        for child in self.column.winfo_children():
            child.destroy()
        for c in channels:
            selected = c.id == self.current
            row = tk.Frame(self.column, bg=PANEL if selected else BG, cursor=self.cursor)
            row.pack(fill="x", pady=1)
            tk.Frame(row, bg=c.colour or BORDER, width=6, height=14,
                     cursor=self.cursor).pack(side="left", padx=(2, 4))
            name = c.label if c.kind != "llm" else self.model.name(c.id)
            font = (FONT[0], FONT[1] - 1, "italic") if c.kind == "overheard" else (
                FONT[0], FONT[1] - 1, "bold" if selected else "normal")
            ink = DIM if c.kind in ("overheard", "human") else (
                FACTION_INK if c.kind == "faction" else TEXT)
            label = tk.Label(row, text=name[:18] + ("..." if c.typing else ""), bg=row["bg"],
                             fg=ink, font=font, anchor="w", cursor=self.cursor)
            label.pack(side="left", fill="x", expand=True)
            if c.unread:
                tk.Label(row, text=str(c.unread), bg=row["bg"], fg=THEIRS, cursor=self.cursor,
                         font=(FONT[0], FONT[1] - 2, "bold")).pack(side="right", padx=2)
            if c.badge:
                tk.Label(self.column, text=f"    {c.badge}" + (f" · {c.status}" if c.status else ""),
                         bg=BG, fg=DIM, font=(FONT[0], FONT[1] - 3), anchor="w",
                         cursor=self.cursor).pack(fill="x")
            for widget in (row, label):
                widget.bind("<Button-1>", lambda e, cid=c.id: self.clicked(lambda: self.select(cid)))

    # --- the keyboard ------------------------------------------------------------------

    def entry_text(self) -> str:
        text = self.entry.get()
        return "" if text == self.hint else text

    def show_entry(self) -> None:
        """The entry as the keyboard state says: the draft (typing, or kept from before), else
        the hint, dimmed."""
        self.entry.delete(0, "end")
        if self.keys.typing or self.keys.draft:
            self.entry.insert(0, self.keys.draft)
            self.entry.configure(fg=TEXT)
        else:
            self.entry.insert(0, self.hint)
            self.entry.configure(fg=DIM)

    def _outer(self) -> int:
        """The top-level window that carries the panel: the backend's answer, or user32's for
        a window object that has none (the Windows one always had ``user32``)."""
        outer = getattr(self.win, "outer", None)
        if outer is not None:
            return outer(self.root)
        inner = int(self.root.winfo_id())
        return int(self.win.user32.GetParent(inner)) or inner

    def _holds_foreground(self) -> bool | None:
        """Whether the window in front is this process's; None where the backend cannot say
        (X11, macOS: their ``activate`` asks the window manager, which decides)."""
        holds = getattr(self.win, "holds_foreground", None)
        return None if holds is None else bool(holds())

    def open_for_typing(self) -> None:
        """The person's click on the entry, or their Ctrl+Enter in the game: the panel takes
        the keyboard (Windows decides whether it may, #1010)."""
        if self.folded:
            self.set_folded(False)
        self.root.deiconify()
        if not self.keys.start():
            return
        self.show_entry()
        if self._holds_foreground() is not True:
            self.win.activate(self._outer())
        self.entry.focus_set()
        self.entry.icursor("end")
        if self._holds_foreground() is False:
            # Windows kept the keyboard with the game: nothing is forced (#1010).
            self.keys.focus_lost(self.keys.draft)
            self.show_entry()
            self.notice = ("Click the line to type: Windows kept the keyboard with the game.",
                           self.clock() + NOTICE_S)
        self.refresh()

    def give_back(self) -> None:
        """Hand the keyboard back to the game: only while it is this process's to hand, after the
        person's own click or key in the panel. Never a join of input queues (#1010)."""
        if self.game and self._holds_foreground() is not False:
            self.win.activate(self.game)

    def clicked(self, action) -> None:
        """A click on the panel outside the entry: do it, then give the game its keyboard back
        unless the person is typing (#1013)."""
        action()
        if self.keys.gives_back_on_click():
            self.give_back()

    def send(self) -> None:
        text = self.entry_text()
        line = self.keys.enter(text)
        if line:
            try:
                self.model.send(self.current, line)
            except ValueError as exc:
                self.keys.refused(text)
                self.notice = (str(exc), self.clock() + NOTICE_S)       # #1016
            else:
                self.follow = True
        self.show_entry()
        self.give_back()
        self._stamp = None
        self.refresh()

    def escape(self) -> None:
        self.keys.escape(self.entry_text())
        self.show_entry()
        self.give_back()
        self.refresh()

    def focus_lost(self) -> None:
        if self.keys.typing and self._holds_foreground() is False:
            self.keys.focus_lost(self.entry_text())
            self.show_entry()

    def poll_key(self) -> None:
        """Ctrl+Enter, read every KEY_POLL_MS while the game is in front (#1014)."""
        try:
            game = self.game
            key = bool(game) and self.visible and self.win.foreground() == game \
                and self.win.chat_key()
            if key and not self.last_key:
                self.open_for_typing()
            self.last_key = key
        except Exception as exc:          # the panel must not die on one bad read
            print(f"chat overlay: {type(exc).__name__}: {exc}", file=sys.stderr)
        self.root.after(KEY_POLL_MS, self.poll_key)

    def show(self, widget, **options) -> None:
        """Configure ``widget`` only with what changed: on 12-27 every label was configured
        again each second, a redraw under the pointer for nothing (#1010)."""
        last = self._shown.setdefault(id(widget), {})
        changed = {k: v for k, v in options.items() if last.get(k) != v}
        if changed:
            widget.configure(**changed)
            last.update(changed)

    def use_game_cursor(self) -> None:
        """The game's own pointer over the whole panel (#1010), on Windows; the arrow
        elsewhere or when the file is not found or Tk cannot read it."""
        if sys.platform != "win32":
            return
        try:
            from . import paths, setup_model

            pid = self.lifetime.pid
            image_dir = getattr(self.win, "image_dir", None)
            user_dir = paths.user_dir_override() or next(
                (d for d in paths.game_dirs() if (d / "dlc_load.json").is_file()), None)
            # the followed game's own folder first (a stand-in's is Python's), then the install
            found = None
            for install in (image_dir(pid) if image_dir and pid else None,
                            setup_model.find_install()):
                found = found or (cursor_file(install, user_dir) if install else None)
            spec = tk_cursor(found)
        except Exception:                 # a pointer is cosmetic: never a reason to fail
            spec = "arrow"
        self.apply_cursor(spec)

    def apply_cursor(self, spec) -> None:
        """Set ``spec`` on every widget of the panel (and on rows drawn later)."""
        tcl_error = getattr(self.tk, "TclError", Exception)
        try:
            self.root.configure(cursor=spec)
        except tcl_error:
            spec = "arrow"
            self.root.configure(cursor=spec)
        self.cursor = spec
        stack = list(self.root.winfo_children())
        while stack:
            widget = stack.pop()
            try:
                widget.configure(cursor=spec)
            except tcl_error:
                pass
            stack.extend(widget.winfo_children())

    def set_hotkey(self, on: bool) -> None:
        hotkey = getattr(self.win, "hotkey", None)
        if hotkey is None or on == self.hotkey_on:
            return
        ok = hotkey(self._outer(), on)
        self.hotkey_on = bool(ok) if on else False

    # --- moving and sizing (#1011) -----------------------------------------------------

    def _game_box(self):
        from .overlay_place import Box

        rect = self.win.rect(self.game) if self.game else None
        if rect is None:
            return None
        return Box(rect.left, rect.top, rect.right - rect.left, rect.bottom - rect.top)

    def _dpi(self) -> int:
        dpi = getattr(self.win, "dpi", None)
        try:
            return int(dpi(self.game)) if dpi and self.game else 96
        except (TypeError, ValueError):
            return 96

    def _monitor(self):
        monitor = getattr(self.win, "monitor", None)
        return monitor(self.game) if monitor and self.game else ("default", None)

    def panel_box(self):
        """The open panel's spot on the game window now: the remembered one for this monitor,
        else the lower left; inside the game window and on its monitor either way."""
        from .overlay_place import bounds, clamp, default_box

        game = self._game_box()
        if game is None:
            return None
        key, monitor = self._monitor()
        area, dpi = bounds(game, monitor), self._dpi()
        spot = self.places.get(key)
        return spot.box(game, area, dpi) if spot else clamp(default_box(game, dpi), area)

    def set_box(self, box) -> None:
        """Move the window to ``box``, only when that is a change (#1012): a new spot, or a
        window that is not where it was put (Tk reports it, without asking Windows; before the
        first map it reports 1x1+0+0, so the spot is set again until it holds)."""
        want = f"{box.w}x{box.h}+{box.x}+{box.y}"
        try:
            actual = str(self.root.winfo_geometry() or "")
        except Exception:                  # a root that cannot say: trust the last spot set
            actual = ""
        if box != self.box or (actual and actual != want):
            self.root.geometry(want)
            self.box = box
        self.placed = True

    def press(self, event, what: str) -> None:
        if self.folded or self.box is None:
            return
        self.drag = (what, self.box, (event.x_root, event.y_root))

    def motion(self, event) -> None:
        from .overlay_place import bounds, dragged, resized

        if not self.drag:
            return
        game = self._game_box()
        if game is None:
            return
        what, start, at = self.drag
        area = bounds(game, self._monitor()[1])
        now = (event.x_root, event.y_root)
        box = dragged(start, at, now, area) if what == "move" else \
            resized(start, at, now, area, self._dpi())
        self.set_box(box)

    def release(self, event) -> None:
        if not self.drag:
            return
        self.motion(event)
        self.drag = None
        self.remember()
        if self.keys.gives_back_on_click():
            self.give_back()

    def remember(self) -> None:
        """Store the open panel's spot for this monitor, relative to the game window."""
        from .overlay_place import Spot

        game = self._game_box()
        if game is None or self.box is None or self.folded:
            return
        self.panel = self.box
        self.places.put(self._monitor()[0], Spot.of(self.box, game, self._dpi()))

    def next_size(self) -> None:
        """The title bar's size button: small, medium, large, small..."""
        from .overlay_place import PRESETS, Box, bounds, clamp, next_preset, scale

        game, box = self._game_box(), self.box
        if game is None or box is None or self.folded:
            return
        dpi = self._dpi()
        w, h = PRESETS[next_preset(box, dpi)]
        grown = Box(box.x, box.bottom - scale(h, dpi), scale(w, dpi), scale(h, dpi))
        self.set_box(clamp(grown, bounds(game, self._monitor()[1])))
        self.remember()

    # --- the loop ----------------------------------------------------------------------

    def expand(self, message_id: int) -> None:
        self.expanded.add(message_id)
        self.keep_view = True
        self._stamp = None
        self.refresh()

    def collapse(self, message_id: int) -> None:
        self.expanded.discard(message_id)
        self.keep_view = True
        self._stamp = None
        self.refresh()

    def _view(self) -> tuple[float, float]:
        try:
            top, bottom = self.text.yview()
            return float(top), float(bottom)
        except (TypeError, ValueError):
            return 0.0, 1.0

    def wheel(self, event) -> None:
        delta = getattr(event, "delta", 0) or 0
        if delta:
            self.scroll(-3 if delta > 0 else 3)

    def scroll(self, units: int) -> None:
        if self.folded:
            return
        self.text.yview_scroll(units, "units")
        self.follow = self._view()[1] >= 0.999

    def refresh(self) -> None:
        model = self.model
        channels = model.channels()
        if self.current not in [c.id for c in channels]:
            self.current = GLOBAL
        channel = next(c for c in channels if c.id == self.current)
        conn = model.connection_line() if hasattr(model, "connection_line") else None
        offline = bool(conn and "not connected after" in conn)
        self.show(self.tab, text=tab_text(channels, model.unread_alerts())
                  + ("  ·  AI not connected" if offline else ""))
        if self.folded:
            return
        self.draw_column(channels)
        where = {"global": "Everyone", "overheard": "Overheard (spectating)"}.get(
            channel.kind, channel.label if channel.kind != "llm" else model.name(channel.id))
        self.show(self.title, text=f"✉  {where}" + (f"  ·  {channel.badge}" if channel.badge else ""))
        if conn != self._conn_text:
            self._conn_text = conn
            if conn:
                self.conn.configure(text=conn, wraplength=max(200, self.text.winfo_width() - 8))
                self.conn.pack(fill="x", pady=(3, 0), before=self.strip)
            else:
                self.conn.pack_forget()
        strip, severity, unread = alert_strip(model)
        self.show(self.strip, text=(f"⚑ {unread} new  " if unread else "⚑ ") + (strip or "No alerts"),
                             fg=SEVERITY_INK.get(severity, DIM) if strip else DIM)
        convo = model.conversation(self.current)
        stamp = (self.current, convo[-1].id if convo else 0, len(convo), tuple(sorted(self.expanded)),
                 self.show_alerts, unread if self.show_alerts else 0)
        if stamp != self._stamp:
            self._stamp = stamp
            top, bottom = self._view()
            # #1015: follow new lines only when the reader was at the bottom (or just sent one).
            follow = (self.follow or bottom >= 0.999) and not self.keep_view
            self.text.configure(state="normal")
            self.text.delete("1.0", "end")
            if self.show_alerts:
                for a in model.alerts(30):
                    who = f"{model.name(a.tag)}: " if a.tag else ""
                    self.text.insert("end", f"{a.date or ''}  {who}{a.text}\n",
                                     f"alert_{a.severity}")
                model.mark_alerts_read()
            else:
                for b in blocks(model, self.current, frozenset(self.expanded)):
                    self.text.insert("end", b.who, b.style)
                    self.text.insert("end", f"  {b.when}\n" if b.when else "\n", "dim")
                    body = "overheard_body" if b.style == "overheard" else ()
                    self.text.insert("end", b.shown, body)
                    if b.more or b.less:
                        tag = f"more_{b.id}"
                        self.text.insert("end", "  more" if b.more else "  less", ("more", tag))
                        action = self.expand if b.more else self.collapse
                        self.text.tag_bind(tag, "<Button-1>",
                                           lambda e, i=b.id, act=action: self.clicked(lambda: act(i)))
                    self.text.insert("end", "\n\n")
                if not convo:
                    self.text.insert("end", "No messages yet.", "dim")
            self.text.configure(state="disabled")
            if follow:
                self.text.see("end")
            else:
                self.text.yview_moveto(top)
            self.follow, self.keep_view = follow, False
        notice = self.notice
        if notice and self.clock() < notice[1]:
            self.show(self.typing_label, text=notice[0], fg=WARN)      # #1016
        elif not self.keys.typing:
            self.notice = None
            self.show(self.typing_label, text=model.typing_line(self.current), fg=DIM)
        if self.visible and not self.show_alerts:
            model.mark_read(self.current)

    def place(self) -> None:
        if self.drag:
            return                                 # the person is moving it: do not snap back
        panel = self.panel_box()
        if panel is None:
            return
        self.panel = panel
        if self.folded:
            from .overlay_place import Box

            text = self.tab["text"]
            if self._tab_measured is None or self._tab_measured[0] != text:
                self.root.update_idletasks()      # only when the tab's text changed (#1010)
                self._tab_measured = (text, self.tab.winfo_reqwidth() + 4,
                                      self.tab.winfo_reqheight() + 4)
            _, w, h = self._tab_measured
            rect = self.win.rect(self.game)
            x, y = place_folded(rect, w, h, self.start.started, anchor=(panel.x, panel.bottom))
            self.set_box(Box(x, y, w, h))
        else:
            self.set_box(panel)

    def tick(self) -> None:
        try:
            game = self.game = self.lifetime.step(self.win.find_games())
            if self.lifetime.reason:             # the overlay ends with its session (#374)
                print(f"chat overlay: exiting: {self.lifetime.reason}", file=sys.stderr)
                self.root.destroy()
                return
            if game and game != getattr(self, "owner", None):
                self.win.attach(self._outer(), game)
                self.use_game_cursor()
                if not getattr(self.win, "keeps_topmost", False):
                    self.root.attributes("-topmost", False)   # owned: above the game, not above all
                self.owner = game
            front = self.win.foreground()
            if (self.keys.typing and getattr(self.win, "keeps_topmost", False) and front != game
                    and front not in self.win.own(self.root)):
                # X11, macOS: the panel is above everything, not owned by the game. Typing
                # ends when another program comes in front, or the panel would stay over it.
                self.keys.focus_lost(self.entry_text())
                self.show_entry()
            show = game is not None and not self.win.iconic(game) and (
                should_show(front, game, self.win.own(self.root)) or self.keys.typing)
            if show and not self.visible:
                self.root.deiconify()
                self.visible = True
            elif not show and self.visible:
                self.root.withdraw()
                self.visible = False
            self.set_hotkey(show and front == game)
            if show:
                self.place()
                if getattr(self.win, "keeps_topmost", False):
                    self.root.lift()             # X11, macOS: nothing keeps the panel above the game
            self.ticks += 1
            if self.ticks % READ_EVERY == 0:
                if self.start.step(self.model.log.game_date()) and self.folded:
                    self.set_folded(False, by_hand=False)
                self.refresh()
        except Exception as exc:          # the panel must not die on one bad read
            print(f"chat overlay: {type(exc).__name__}: {exc}", file=sys.stderr)
        self.root.after(POLL_MS, self.tick)


def run(tag: str | None = None, chat_path: Path | None = None,
        spectate: bool | None = None, parent_pid: int | None = None,
        pid_file: Path | None = None, linger_s: float = LINGER_S, me: str | None = None,
        ais=None) -> int:  # pragma: no cover - display
    """``tag``: the channel to open on (None or "global": Everyone). ``spectate``: None reads
    HOI4_CHAT_SPECTATE (play_session sets it for ``--spectate``). ``parent_pid``: exit once that
    process is gone; ``pid_file``: follow only that session's game (#374). ``me``/``ais``: the
    session's countries, which the panel lists instead of the registry's (chat_gui.default_model)."""
    from .chat_gui import default_model

    if sys.platform == "win32":
        dpi_aware()                              # before Tk measures anything (#1017)
        win = Win()
    else:
        # Linux and macOS (#471): the backend the platform layer picks, or, where a panel on
        # the game window is impossible (Wayland) or the backend cannot start, the chat as a
        # separate window, said in words.
        from .plat import windowing

        mode, why = windowing.overlay_plan()
        win = None
        if mode == windowing.OVERLAY:
            try:
                win = windowing.backend()
            except (windowing.BackendError, OSError, AttributeError) as exc:
                # no display, a library that is not there, or one without a call this needs
                why = f"the panel's window backend could not start ({type(exc).__name__}: {exc})"
        if win is None:
            if windowing.session_kind() == windowing.NO_DISPLAY:
                print(f"chat-overlay: no chat window can open: {why}. Use `hoi4-harness chat` in "
                      "a terminal.", file=sys.stderr)
                return 1
            print(f"chat-overlay: the chat opens as a separate window, not on the game: {why}",
                  file=sys.stderr)
            return run_window(chat_path, spectate=spectate, parent_pid=parent_pid, me=me, ais=ais,
                              alive=windowing.Alive(), channel=start_channel(tag),
                              pid_file=pid_file)
    # names off the UI thread: the panel opens at once, tags until the playset is read
    model = default_model(chat_path, spectate=spectate, seen_name="overlay_seen.json", me=me, ais=ais,
                          session_dir=Path(pid_file).parent if pid_file else None, background=True)
    if pid_file:
        model.connection = _connection(pid_file)
    parent_alive = None
    if parent_pid:
        win.process_alive(parent_pid)            # the handle is taken now, while it surely runs
        parent_alive = lambda: win.process_alive(parent_pid)  # noqa: E731
    lifetime = Lifetime(parent_alive=parent_alive, alive=win.process_alive, linger_s=linger_s,
                        session_games=(lambda: read_session_games(pid_file)) if pid_file else None)
    overlay = Overlay(model, win, start_channel(tag), lifetime)
    overlay.root.mainloop()
    return 0


def stand_in_folder() -> Path:
    """Where ``--stand-in`` keeps its chat, read markers and remembered spot: a folder of its
    own, so the real chat files are never touched and a moved panel is remembered between runs."""
    import tempfile

    return Path(tempfile.gettempdir()) / "hoi4-overlay-stand-in"


def run_stand_in(folder: Path | None = None) -> int:  # pragma: no cover - display
    """``chat-overlay --stand-in`` (#1011): the overlay on a stand-in game window
    (overlay_standin.py, its own process), with a sample conversation in a folder of its own.
    No game is started and nothing is sent to any window. Closing the stand-in ends it."""
    import os
    import subprocess

    from .overlay_standin import seed

    folder = Path(folder or stand_in_folder())
    folder.mkdir(parents=True, exist_ok=True)
    os.environ["HOI4_HARNESS_HOME"] = str(folder)
    chat = seed(folder)
    (folder / "game_date.json").unlink(missing_ok=True)
    child = subprocess.Popen([sys.executable, "-m", "hoi4_harness.overlay_standin", str(folder)])
    pids = folder / "pids.json"
    pids.write_text(json.dumps([{"pid": child.pid, "role": "game", "status": "live"}]),
                    encoding="utf-8")
    print(f"chat-overlay: stand-in game window (pid {child.pid}); files in {folder}",
          file=sys.stderr)
    try:
        return run("global", chat, parent_pid=child.pid, pid_file=pids, me="ENG",
                   ais=["GER", "SOV"])
    finally:
        if child.poll() is None:
            child.terminate()


def run_window(chat_path: Path | None = None, *, spectate: bool | None = None,
               parent_pid: int | None = None, me: str | None = None, ais=None,
               alive: Callable[[int], bool] | None = None, window=None,
               poll_ms: int = 1000, channel: str = GLOBAL,
               pid_file: Path | None = None) -> int:  # pragma: no cover - display
    """The fallback where no panel can follow the game: the ordinary chat window (chat_gui), for
    this session's countries, opened on ``channel``, closing once the session (``parent_pid``)
    is gone."""
    if window is None:
        try:
            import tkinter
        except ImportError as exc:
            print(f"chat-overlay: this Python has no tkinter ({exc}); install it (Debian and "
                  "Ubuntu: python3-tk) or use `hoi4-harness chat` in a terminal.", file=sys.stderr)
            return 1
        from .chat_gui import ChatWindow, default_model

        try:
            model = default_model(chat_path, spectate=spectate, seen_name="overlay_seen.json",
                                  me=me, ais=ais,
                                  session_dir=Path(pid_file).parent if pid_file else None,
                                  background=True)
            if pid_file:
                model.connection = _connection(pid_file)
            window = ChatWindow(model)
        except tkinter.TclError as exc:
            print(f"chat-overlay: no display to open a window on ({exc}). Use `hoi4-harness chat` "
                  "in a terminal.", file=sys.stderr)
            return 1
    if channel != GLOBAL:
        window.current = channel                  # refresh keeps it only if it is a channel
        window.refresh()
    if parent_pid and alive is not None:
        alive(parent_pid)                         # remembered now, while it surely runs

        def watch() -> None:
            if not alive(parent_pid):
                print("chat overlay: exiting: the session that started this window has ended",
                      file=sys.stderr)
                window.root.destroy()
                return
            window.root.after(poll_ms, watch)

        window.root.after(poll_ms, watch)
    window.root.mainloop()
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(run(*(sys.argv[1:2] or [None])))
