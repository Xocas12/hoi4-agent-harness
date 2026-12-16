"""The chat drawn on the game: a HOI4-styled panel over the game window (docs/chat.md).

HOI4 gives a mod no text box and loads no new text while it runs, so a chat cannot live inside
the game's own interface. This one lives on it: a borderless, always-on-top panel placed over
the game window's lower left, moved with it, and hidden whenever the game is not the window in
front (so it never floats over other programs). It needs the game in borderless or windowed
mode; exclusive fullscreen hides every other window.

* Click the line at the bottom (or press Ctrl+Enter in the game) to type; Enter sends and gives
  the keyboard back to the game; Esc gives it back without sending.
* The header names the country you are talking to; click it to switch between the AI countries
  (``players.json``). The minus button folds the panel to a tab that counts unread replies.

Messages go through ``chat.ChatLog``, the same file ``hoi4-harness chat`` and the baked plan's
``--chat`` read and write. Nothing is typed into the game, ever.
"""

from __future__ import annotations

import sys
from dataclasses import dataclass
from pathlib import Path

from .chat import ChatLog, Message

POLL_MS = 250
WIDTH, HEIGHT = 470, 270
#: Where the panel sits in the game window: from the left edge, and above the bottom edge
#: (clear of the game's bottom-left army and event bars at 1080p and below).
MARGIN_X, MARGIN_BOTTOM = 14, 190
GAME_TITLE = "Hearts of Iron IV"

# HOI4's own palette: dark olive panels, brass borders, parchment text.
BG, PANEL, BORDER, TEXT, DIM, THEIRS, MINE = ("#14150f", "#1f2118", "#a88d4f", "#e6dcc3",
                                               "#8f8a76", "#e3c77d", "#a9c1d9")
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


def is_game_title(title: str) -> bool:
    """The game window's title: "Hearts of Iron IV", with the renderer after it on 1.20."""
    return title == GAME_TITLE or title.startswith(GAME_TITLE + " (")


def should_show(foreground: int | None, game: int | None, own: set[int]) -> bool:
    """Shown while the game or the panel itself is the window in front."""
    return bool(foreground) and (foreground == game or foreground in own)


def conversation(messages: list[Message], tag: str) -> list[Message]:
    """The lines between the person and ``tag``, and global lines, oldest first."""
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
    live = [p.tag for p in players if p.alive() or p.status == "planned"]
    return live or [p.tag for p in players]


# --- Windows -------------------------------------------------------------------------------


class Win:  # pragma: no cover - needs Windows
    def __init__(self):
        import ctypes
        from ctypes import wintypes

        self.ct, self.wt = ctypes, wintypes
        self.user32 = ctypes.windll.user32

    def find_game(self) -> int | None:
        """The game's top-level window. Its title carries the renderer ("Hearts of Iron IV
        (DirectX 11)"), so it is matched by prefix, not exactly (live 12-16)."""
        found: list[int] = []
        ct, user32 = self.ct, self.user32
        proc = ct.WINFUNCTYPE(ct.c_bool, self.wt.HWND, self.wt.LPARAM)

        def visit(hwnd, _):
            if user32.IsWindowVisible(hwnd):
                buf = ct.create_unicode_buffer(256)
                user32.GetWindowTextW(hwnd, buf, 256)
                if is_game_title(buf.value):
                    found.append(int(hwnd))
                    return False
            return True

        user32.EnumWindows(proc(visit), 0)
        return found[0] if found else None

    def rect(self, hwnd: int) -> Rect | None:
        r = self.wt.RECT()
        if not self.user32.GetWindowRect(hwnd, self.ct.byref(r)):
            return None
        return Rect(r.left, r.top, r.right, r.bottom)

    def foreground(self) -> int | None:
        return int(self.user32.GetForegroundWindow()) or None

    def iconic(self, hwnd: int) -> bool:
        return bool(self.user32.IsIconic(hwnd))

    def activate(self, hwnd: int) -> None:
        """Bring ``hwnd`` in front. Windows refuses that to a process that is not in front
        itself (the Ctrl+Enter case: the game is), unless the two input queues are joined
        for the switch, so they are."""
        user32, kernel32 = self.user32, self.ct.windll.kernel32
        front = user32.GetForegroundWindow()
        theirs = user32.GetWindowThreadProcessId(front, None) if front else 0
        ours = kernel32.GetCurrentThreadId()
        joined = bool(theirs) and theirs != ours and user32.AttachThreadInput(ours, theirs, True)
        try:
            user32.BringWindowToTop(hwnd)
            user32.SetForegroundWindow(hwnd)
            user32.SetFocus(hwnd)
        finally:
            if joined:
                user32.AttachThreadInput(ours, theirs, False)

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
        """Ctrl+Enter held right now."""
        state = self.user32.GetAsyncKeyState
        return bool(state(0x11) & 0x8000) and bool(state(0x0D) & 0x8001)

    def own(self, widget) -> set[int]:
        inner = int(widget.winfo_id())
        outer = int(self.user32.GetParent(inner)) or inner
        return {inner, outer}


# --- the panel -----------------------------------------------------------------------------


class Overlay:  # pragma: no cover - needs a display
    def __init__(self, log: ChatLog, tag: str, win: Win):
        import tkinter as tk

        self.tk, self.log, self.tag, self.win = tk, log, tag.upper(), win
        self.shown_ids: set[int] = set()
        self.unread = 0
        self.folded = False
        self.typing = False
        self.visible = True
        self.last_key = False
        self.drafting_dots = 0

        root = self.root = tk.Tk()
        root.title("HOI4 chat")
        root.overrideredirect(True)
        root.attributes("-topmost", True)
        root.attributes("-alpha", 0.93)
        root.configure(bg=BORDER)

        frame = self.frame = tk.Frame(root, bg=BG, padx=8, pady=6)
        frame.pack(fill="both", expand=True, padx=2, pady=2)

        head = tk.Frame(frame, bg=BG)
        head.pack(fill="x")
        self.title = tk.Label(head, bg=BG, fg=THEIRS, font=TITLE_FONT, cursor="hand2", anchor="w")
        self.title.pack(side="left", fill="x", expand=True)
        self.title.bind("<Button-1>", lambda e: self.next_country())
        fold = tk.Label(head, text=" – ", bg=BG, fg=DIM, font=TITLE_FONT, cursor="hand2")
        fold.pack(side="right")
        fold.bind("<Button-1>", lambda e: self.set_folded(True))
        tk.Frame(frame, bg=BORDER, height=1).pack(fill="x", pady=(4, 4))

        self.body = tk.Frame(frame, bg=BG)
        self.body.pack(fill="both", expand=True)
        self.text = tk.Text(self.body, bg=PANEL, fg=TEXT, font=FONT, wrap="word", height=9,
                            relief="flat", borderwidth=0, padx=6, pady=4, cursor="arrow",
                            highlightthickness=0)
        self.text.pack(fill="both", expand=True)
        self.text.tag_configure("theirs", foreground=THEIRS, font=(FONT[0], FONT[1], "bold"))
        self.text.tag_configure("mine", foreground=MINE, font=(FONT[0], FONT[1], "bold"))
        self.text.tag_configure("dim", foreground=DIM, font=(FONT[0], FONT[1] - 1, "italic"))
        self.text.configure(state="disabled")

        self.entry = tk.Entry(self.body, bg=PANEL, fg=TEXT, insertbackground=TEXT, font=FONT,
                              relief="flat", highlightthickness=1, highlightbackground=BORDER,
                              highlightcolor=THEIRS)
        self.entry.pack(fill="x", pady=(6, 0), ipady=3)
        self.hint = "Click here or press Ctrl+Enter to write..."
        self._show_hint()
        self.entry.bind("<FocusIn>", lambda e: self.start_typing())
        self.entry.bind("<Return>", lambda e: self.send())
        self.entry.bind("<Escape>", lambda e: self.back_to_game())

        self.tab = tk.Label(root, bg=BG, fg=THEIRS, font=TITLE_FONT, cursor="hand2", padx=10,
                            pady=4)
        self.tab.bind("<Button-1>", lambda e: self.set_folded(False))

        self.set_title()
        self.refresh(initial=True)
        root.geometry(f"{WIDTH}x{HEIGHT}+40+40")
        root.after(POLL_MS, self.tick)

    # --- state -------------------------------------------------------------------------

    def set_title(self) -> None:
        names = {"SOV": "Moscow", "GER": "Berlin", "ENG": "London", "FRA": "Paris", "USA": "Washington",
                 "ITA": "Rome", "JAP": "Tokyo", "POL": "Warsaw"}
        where = names.get(self.tag, self.tag)
        self.title.configure(text=f"✉  Diplomatic channel: {where} ({self.tag})")
        self.tab.configure(text=f"✉ {where}" + (f"  ({self.unread} new)" if self.unread else ""))

    def next_country(self) -> None:
        tags = ai_tags() or [self.tag]
        if self.tag in tags:
            self.tag = tags[(tags.index(self.tag) + 1) % len(tags)]
        else:
            self.tag = tags[0]
        self.shown_ids.clear()
        self.text.configure(state="normal")
        self.text.delete("1.0", "end")
        self.text.configure(state="disabled")
        self.set_title()
        self.refresh(initial=True)

    def set_folded(self, folded: bool) -> None:
        self.folded = folded
        if folded:
            self.frame.pack_forget()
            self.tab.pack(fill="both", expand=True, padx=2, pady=2)
        else:
            self.tab.pack_forget()
            self.frame.pack(fill="both", expand=True, padx=2, pady=2)
            self.unread = 0
        self.set_title()
        self.place()

    # --- typing ------------------------------------------------------------------------

    def _show_hint(self) -> None:
        self.entry.delete(0, "end")
        self.entry.insert(0, self.hint)
        self.entry.configure(fg=DIM)

    def start_typing(self) -> None:
        self.typing = True
        if self.entry.get() == self.hint:
            self.entry.delete(0, "end")
        self.entry.configure(fg=TEXT)

    def open_for_typing(self) -> None:
        if self.folded:
            self.set_folded(False)
        self.root.deiconify()
        self.root.lift()
        inner = int(self.root.winfo_id())
        self.win.activate(int(self.win.user32.GetParent(inner)) or inner)
        self.root.focus_force()
        self.entry.focus_set()
        self.start_typing()

    def send(self) -> None:
        text = self.entry.get().strip()
        if text and text != self.hint:
            try:
                self.log.post("person", self.tag, text)
            except ValueError:
                pass
        self.back_to_game()
        self.refresh()

    def back_to_game(self) -> None:
        self.typing = False
        self._show_hint()
        game = self.win.find_game()
        if game:
            self.win.activate(game)

    # --- the loop ----------------------------------------------------------------------

    def refresh(self, initial: bool = False) -> None:
        lines = conversation(self.log.messages(), self.tag)
        if initial:
            lines = lines[-12:]
        new = [m for m in lines if m.id not in self.shown_ids]
        if new:
            self.text.configure(state="normal")
            if self.text.tag_ranges("drafting"):
                self.text.delete("drafting.first", "drafting.last")
            for m in new:
                self.shown_ids.add(m.id)
                who, style = ("You", "mine") if m.frm == "person" else (self.title_name(m.frm), "theirs")
                when = f"  {m.date}" if m.date else ""
                self.text.insert("end", f"{who}", style)
                self.text.insert("end", f"{when}\n", "dim")
                self.text.insert("end", f"{m.text}\n\n")
                if m.frm != "person" and not initial and self.folded:
                    self.unread += 1
            self.text.configure(state="disabled")
            self.text.see("end")
            self.set_title()
        self.text.configure(state="normal")
        if self.text.tag_ranges("drafting"):
            self.text.delete("drafting.first", "drafting.last")
        if awaiting_reply(lines):
            self.drafting_dots = (self.drafting_dots + 1) % 4
            self.text.insert("end", f"{self.title_name(self.tag)} is drafting a reply"
                             + "." * self.drafting_dots + "\n", ("dim", "drafting"))
            self.text.see("end")
        self.text.configure(state="disabled")

    @staticmethod
    def title_name(tag: str) -> str:
        return {"SOV": "Moscow", "GER": "Berlin", "ENG": "London", "FRA": "Paris"}.get(tag, tag)

    def place(self) -> None:
        game = self.win.find_game()
        rect = self.win.rect(game) if game else None
        if rect is None:
            return
        if self.folded:
            self.root.update_idletasks()
            w, h = self.tab.winfo_reqwidth() + 4, self.tab.winfo_reqheight() + 4
        else:
            w, h = WIDTH, HEIGHT
        x, y = place(rect, WIDTH, HEIGHT)
        if self.folded:
            y = y + HEIGHT - h
        self.root.geometry(f"{w}x{h}+{x}+{y}")

    def tick(self) -> None:
        try:
            game = self.win.find_game()
            if game and game != getattr(self, "owner", None):
                inner = int(self.root.winfo_id())
                self.win.attach(int(self.win.user32.GetParent(inner)) or inner, game)
                self.root.attributes("-topmost", False)   # owned: above the game, not above all
                self.owner = game
            front = self.win.foreground()
            show = game is not None and not self.win.iconic(game) and (
                should_show(front, game, self.win.own(self.root)) or self.typing)
            if show and not self.visible:
                self.root.deiconify()
                self.visible = True
            elif not show and self.visible:
                self.root.withdraw()
                self.visible = False
            if show:
                self.place()
                key = self.win.chat_key() and front == game
                if key and not self.last_key:
                    self.open_for_typing()
                self.last_key = key
            self.refresh()
        except Exception as exc:          # the panel must not die on one bad read
            print(f"chat overlay: {type(exc).__name__}: {exc}", file=sys.stderr)
        self.root.after(POLL_MS, self.tick)


def run(tag: str = "SOV", chat_path: Path | None = None) -> int:  # pragma: no cover - display
    if sys.platform != "win32":
        print("chat-overlay: the overlay follows the game window with Windows calls; use "
              "hoi4-harness chat-gui elsewhere", file=sys.stderr)
        return 1
    overlay = Overlay(ChatLog(chat_path), tag, Win())
    overlay.root.mainloop()
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(run(*(sys.argv[1:2] or ["SOV"])))
