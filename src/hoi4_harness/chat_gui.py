"""The chat window: talk to the LLM countries, and read what they say to you.

``ChatModel`` is everything the window and the overlay know, with no widget in it (so tests run
headless): which channels exist (Everyone, one per country with its map colour, game name and an
``AI · <model>`` badge, the person's faction, and Overheard when spectating), what each
conversation holds, what is unread (kept in ``overlay_seen.json`` when a path is given, so it
survives a restart), who is typing (``typing.json``), the alerts feed, and how a line is sent. It
reads and writes only through chat.py, the same files ``hoi4-harness chat`` and the countries use,
and takes the countries from the players registry (players.py) plus anyone seen in the chat. A
session's overlay (play-ai passes ``--me``/``--ai``) lists exactly that session's countries
instead: the registry and game.log are global, and on 12-18 they still held other games'
countries (SPR, D01, SOV) and the person's country of the game before.
``ChatWindow`` is the plain Tk shell; chat_overlay.py is the HOI4-styled one on the game window.
"""

from __future__ import annotations

import colorsys
import json
import re
from dataclasses import dataclass
from pathlib import Path

from .chat import (
    FACTION,
    STAFF,
    AlertFeed,
    ChatLog,
    Factions,
    Message,
    Typing,
    _atomic_write,
    _read_json,
    can_read,
)
from .players import PlayersRegistry

GLOBAL = "global"
OVERHEARD = "overheard"
POLL_MS = 1000
#: A message longer than this many wrapped lines folds under "more".
FOLD_LINES = 6
FOLD_WIDTH = 64


@dataclass(frozen=True)
class Channel:
    id: str                 # "global", a country tag, "faction:<id>", "staff:<TAG>:<member>"
                            # (a model that runs part of the person's country) or "overheard"
    label: str
    kind: str               # "global", "llm", "staff", "human", "faction" or "overheard"
    status: str = ""        # an LLM country's run status (running, waiting, stopped, ...)
    unread: int = 0
    badge: str = ""         # "AI · haiku" for an LLM country
    colour: str = ""        # the country's map colour, "#rrggbb"
    typing: bool = False    # someone in this channel is drafting a line to the person

    @property
    def can_send(self) -> bool:
        return self.kind not in ("human", "overheard")

    @property
    def style(self) -> str:
        """How the overlay draws the channel's lines: overheard lines are italic and dimmed,
        faction lines in their own ink, so the person always knows the kind of channel."""
        return {"overheard": "overheard", "faction": "faction"}.get(self.kind, "normal")

    def title(self) -> str:
        text = self.label
        if self.badge:
            text += f"  {self.badge}"
        if self.kind in ("llm", "staff") and self.status:
            text += f"  ({self.status})"
        elif self.kind == "human":
            text += "  (you)"
        if self.unread:
            text += f"  [{self.unread} new]"
        return text


def fold(text: str, lines: int = FOLD_LINES, width: int = FOLD_WIDTH) -> tuple[str, str]:
    """``(shown, more)``: the first ``lines`` wrapped lines of ``text`` and the rest ("" when it
    fits). The overlay shows ``more`` behind a click instead of cutting the message."""
    import textwrap

    wrapped = textwrap.wrap(text, width) or [""]
    if len(wrapped) <= lines:
        return text, ""
    head = " ".join(wrapped[:lines])
    return head, text[len(head):].lstrip()


_COLOUR = re.compile(r"^\s*([A-Z0-9]{3})\s*=\s*\{[^}]*?\bcolor\s*=\s*(rgb|hsv)\s*\{\s*"
                     r"([\d.]+)\s+([\d.]+)\s+([\d.]+)", re.I | re.M | re.S)


def country_colours(game_dir: Path | None) -> dict[str, str]:
    """``{tag: "#rrggbb"}``: each country's map colour from ``common/countries/colors.txt``."""
    if game_dir is None:
        return {}
    try:
        text = (Path(game_dir) / "common" / "countries" / "colors.txt").read_text(
            encoding="utf-8-sig", errors="replace")
    except OSError:
        return {}
    text = re.sub(r"#[^\n]*", "", text)
    out: dict[str, str] = {}
    for tag, kind, a, b, c in _COLOUR.findall(text):
        x, y, z = float(a), float(b), float(c)
        if kind.lower() == "hsv":
            r, g, bl = colorsys.hsv_to_rgb(min(x, 1.0), min(y, 1.0), min(z, 1.0))
            x, y, z = r * 255, g * 255, bl * 255
        r, g, bl = (max(0, min(255, round(v))) for v in (x, y, z))
        out.setdefault(tag.upper(), f"#{r:02x}{g:02x}{bl:02x}")
    return out


class ChatModel:
    def __init__(self, log: ChatLog | None = None, registry: PlayersRegistry | None = None,
                 human_tags=(), names: dict[str, str] | None = None, spectate: bool = False,
                 seen_path: Path | None = None, typing: Typing | None = None,
                 factions: Factions | None = None, alerts: AlertFeed | None = None,
                 colours: dict[str, str] | None = None, session_llms=None):
        self.log = log or ChatLog()
        self.registry = registry or PlayersRegistry()
        self.human_tags = [t.strip().upper() for t in human_tags if t and t.strip()]
        self.names = dict(names or {})
        self.spectate = spectate
        self.seen_path = Path(seen_path) if seen_path else None
        base = self.log.path.parent
        self.typing_file = typing or Typing(base / "typing.json")
        self.factions = factions or Factions(base / "factions.json")
        self.alert_feed = alerts or AlertFeed(base / "alerts.jsonl")
        self.colours = dict(colours or {})
        #: connection.Watch for a play-ai session (#1071): which LLM countries have not connected
        self.connection = None
        #: The names the game shows now, from the responders' reading of the save (playset_names.
        #: CountryNames, beside the chat file): a country under another ideology or a cosmetic tag.
        from .playset_names import LIVE_NAME, CountryNames

        self.live_names = CountryNames(self.log.path.parent / LIVE_NAME)
        #: The session's LLM countries (None: not a session, read the registry and the chat).
        self.session_llms = None if session_llms is None else \
            [t.strip().upper() for t in session_llms if t and t.strip()]
        self._read: dict[str, int] = self._load_seen()

    # --- the read markers ----------------------------------------------------------------

    def _load_seen(self) -> dict[str, int]:
        if not self.seen_path:
            return {}
        data = _read_json(self.seen_path, {})
        if not isinstance(data, dict):
            return {}
        return {str(k): int(v) for k, v in data.items() if isinstance(v, (int, float))}

    def _save_seen(self) -> None:
        if self.seen_path:
            try:
                _atomic_write(self.seen_path, json.dumps(self._read))
            except OSError:
                pass                      # a marker is a convenience, never a reason to fail

    # --- channels -----------------------------------------------------------

    def _label(self, tag: str) -> str:
        if tag.startswith(STAFF):
            return next((label for ident, label, _s in self.staff() if ident == tag),
                        tag.rsplit(":", 1)[-1].capitalize())
        name = self.name(tag)
        name = None if name == tag else name
        return f"{tag} {name}" if name and name != tag else tag

    def name(self, tag: str) -> str:
        """The country's game name ("Soviet Union"), or its tag."""
        return self.live_names.all().get(tag) or self.names.get(tag, tag)

    def llm_tags(self) -> list[str]:
        """Every LLM country: the registry's, and anyone who wrote or was written to in the chat
        (a run that has since cleared its registry row still has a thread). In a session: exactly
        the session's, in its order."""
        if self.session_llms is not None:
            return [t for t in dict.fromkeys(self.session_llms) if t not in self.human_tags]
        tags = {p.tag for p in self.registry.players()}
        for m in self.log.messages():
            if m.frm.startswith(STAFF) or m.to.startswith(STAFF):
                continue                         # the person's own models are no country
            if m.frm == "person" and m.to not in ("global", "person") and not m.is_faction:
                tags.add(m.to)
            elif m.frm != "person":
                tags.add(m.frm)
        return sorted(tags - set(self.human_tags))

    def person_factions(self) -> list[str]:
        out: set[str] = set()
        for tag in self.human_tags:
            out.update(self.factions.of(tag))
        for m in self.log.messages():        # a faction the person was in when a line was sent
            if m.is_faction and any(t in m.members for t in self.human_tags):
                out.add(m.to)
        return sorted(out)

    def channels(self) -> list[Channel]:
        players = {p.tag: p for p in self.registry.players()}
        typing_to_person = {r.get("tag") for r in self.typing_file.typing("person")}
        out = [Channel(GLOBAL, "Everyone (global)", "global", unread=self.unread(GLOBAL),
                       typing=bool({r.get("tag") for r in self.typing_file.typing("global")}))]
        for tag in self.llm_tags():
            p = players.get(tag)
            out.append(Channel(tag, self._label(tag), "llm", p.status if p else "", self.unread(tag),
                               p.badge() if p else "AI", self.colours.get(tag, ""),
                               tag in typing_to_person))
        for ident, label, status in self.staff():
            out.append(Channel(ident, label, "staff", status, self.unread(ident),
                               typing=ident in typing_to_person))
        for tag in self.human_tags:
            out.append(Channel(tag, self._label(tag), "human", colour=self.colours.get(tag, "")))
        for fid in self.person_factions():
            out.append(Channel(fid, f"Faction: {self.factions.name(fid)}", "faction",
                               unread=self.unread(fid)))
        if self.spectate:
            out.append(Channel(OVERHEARD, "Overheard (spectating)", "overheard",
                               unread=self.unread(OVERHEARD)))
        return out

    def staff(self) -> list[tuple[str, str, str]]:
        """``(channel, label, status)`` of the models that run areas of the person's own country
        (the responder writes them beside the chat, team/staff.py)."""
        from .team.staff import listed

        return [row for tag in self.human_tags for row in listed(self.log.path.parent, tag)]

    def channel(self, channel_id: str) -> Channel:
        for c in self.channels():
            if c.id == channel_id:
                return c
        raise KeyError(channel_id)

    # --- conversations ------------------------------------------------------

    def conversation(self, channel_id: str) -> list[Message]:
        """Global: everything said to everyone, and a country's answer to a line the person said
        to everyone (that line wakes each LLM country, chat_policy.wakes). A country: the
        person's lines to it and its lines to the person (what two countries say to each other
        stays between them). A faction: its lines, if the person's country was a member when each
        was sent. Overheard (spectate only): the private lines between countries and the factions
        the person is not in."""
        msgs = self.log.messages()
        if channel_id == GLOBAL:
            asked = {m.id for m in msgs if m.frm == "person" and m.to == GLOBAL}
            return [m for m in msgs if m.to == GLOBAL or (
                m.to == "person" and m.frm != "person" and m.reply_to in asked)]
        if channel_id == OVERHEARD:
            if not self.spectate:
                return []
            return [m for m in msgs if m.is_direct or (
                m.is_faction and not can_read(m, "person", False, self.human_tags))]
        if channel_id.startswith(FACTION):
            return [m for m in msgs if m.to == channel_id
                    and can_read(m, "person", False, self.human_tags)]
        tag = channel_id if channel_id.startswith(STAFF) else channel_id.upper()
        return [m for m in msgs
                if (m.frm == "person" and m.to == tag) or (m.frm == tag and m.to == "person")]

    def render(self, message: Message, channel_id: str) -> str:
        who = "You" if message.frm == "person" else self._label(message.frm)
        if channel_id == GLOBAL and message.frm == "person":
            who = "You (to everyone)"
        elif channel_id == GLOBAL and message.to == "person":
            who = f"{self._label(message.frm)} (to you)"
        elif channel_id == OVERHEARD:
            who = f"{self._label(message.frm)} to {self._label(message.to)}" if not message.is_faction \
                else f"{self._label(message.frm)} to {self.factions.name(message.to)}"
        when = f"{message.date}  " if message.date else ""
        return f"{when}{who}: {message.text}"

    def lines(self, channel_id: str) -> list[str]:
        return [self.render(m, channel_id) for m in self.conversation(channel_id)]

    def connection_line(self) -> str | None:
        """The LLM countries that have not connected yet, in plain words, or None (#1071)."""
        if self.connection is None:
            return None
        try:
            return self.connection.line(self.name)
        except Exception:  # noqa: BLE001 - the panel goes on without the line
            return None

    def typing_line(self, channel_id: str) -> str:
        """"SOV is typing..." when a responder is drafting a line this channel will show:
        to the person in a country channel, to everyone in Everyone, between two countries in
        Overheard (spectating only). Read from typing.json, written by the responders."""
        rows = self.typing_file.now()
        if channel_id == GLOBAL:
            who = [r["tag"] for r in rows if r.get("to") == "global"]
        elif channel_id == OVERHEARD:
            who = [r["tag"] for r in rows if self.spectate and r.get("to") not in ("person", "global")]
        elif channel_id.startswith(FACTION):
            who = [r["tag"] for r in rows if r.get("to") == channel_id]
        else:
            who = [r["tag"] for r in rows if r.get("tag", "").upper() == channel_id.upper()
                   and r.get("to") == "person"]
        if not who:
            return ""
        names = ", ".join(self._label(t) if t.startswith(STAFF) else self.name(t)
                          for t in sorted(set(who)))
        return f"{names} {'is' if len(set(who)) == 1 else 'are'} typing..."

    # --- unread -------------------------------------------------------------

    def _unread_ids(self, channel_id: str, msgs=None) -> set[int]:
        """The ids of the lines in ``channel_id`` the person has not read. A country's answer to a
        line the person said to everyone shows on Everyone and on that country's channel; read in
        either, it is read in both."""
        msgs = self.log.messages() if msgs is None else msgs
        asked = {m.id for m in msgs if m.frm == "person" and m.to == GLOBAL}
        seen = self._read.get(channel_id, 0)
        out = set()
        for m in self.conversation(channel_id):
            if m.id <= seen or m.frm == "person":
                continue
            if m.to == "person" and m.reply_to in asked and m.id <= max(
                    self._read.get(GLOBAL, 0), self._read.get(m.frm, 0)):
                continue
            out.add(m.id)
        return out

    def unread(self, channel_id: str) -> int:
        return len(self._unread_ids(channel_id))

    def mark_read(self, channel_id: str) -> None:
        convo = self.conversation(channel_id)
        if convo and convo[-1].id > self._read.get(channel_id, 0):
            self._read[channel_id] = convo[-1].id
            self._save_seen()

    def total_unread(self) -> int:
        """Lines, not channel badges: a line shown on two channels counts once."""
        msgs = self.log.messages()
        ids: set[int] = set()
        for c in self.channels():
            if c.unread:
                ids |= self._unread_ids(c.id, msgs)
        return len(ids)

    # --- alerts -------------------------------------------------------------

    def alerts(self, limit: int = 20):
        """The newest alerts the person may see (spectate adds the debug ones), newest last."""
        return self.alert_feed.visible(self.spectate)[-limit:]

    def unread_alerts(self) -> int:
        seen = self._read.get("alerts", 0)
        return sum(1 for a in self.alert_feed.visible(self.spectate) if a.id > seen)

    def mark_alerts_read(self) -> None:
        shown = self.alert_feed.visible(self.spectate)
        if shown and shown[-1].id > self._read.get("alerts", 0):
            self._read["alerts"] = shown[-1].id
            self._save_seen()

    # --- sending ------------------------------------------------------------

    def send(self, channel_id: str, text: str) -> Message:
        """Post the person's line to the channel: Everyone, one country, or a faction. Raises
        ValueError for an empty message, the human's own country, or Overheard."""
        if channel_id == OVERHEARD:
            raise ValueError("Overheard is read-only: those lines are between other countries")
        if channel_id != GLOBAL and channel_id.upper() in self.human_tags:
            raise ValueError(f"{channel_id} is the country you play; there is no one to message")
        members = None
        if channel_id.startswith(FACTION):
            members = self.factions.members(channel_id) or None
            if members and not any(t in members for t in self.human_tags):
                raise ValueError(f"your country is no longer in {self.factions.name(channel_id)}")
        message = self.log.post("person", GLOBAL if channel_id == GLOBAL else channel_id, text,
                                members=members)
        self.mark_read(channel_id)
        return message


def human_tags_from_log() -> list[str]:
    """Best effort: the countries game.log shows as human. Empty when the game is not found."""
    try:
        from .adapters.logtail import find_log
        from .rival.setup import human_tags_in_log

        return human_tags_in_log(find_log(None))
    except Exception:
        return []


def spectate_from_env(environ=None) -> bool:
    """``HOI4_CHAT_SPECTATE=1``: the debug view that shows LLM-to-LLM private lines (off by
    default: it breaks the fake human's fog). play_session passes ``--spectate`` through it."""
    import os

    value = (environ if environ is not None else os.environ).get("HOI4_CHAT_SPECTATE", "")
    return value.strip().lower() in ("1", "true", "yes", "on")


def default_model(chat_path: Path | None = None, spectate: bool | None = None,
                  seen_name: str | None = None, me: str | None = None,
                  ais=None, session_dir: Path | None = None, background: bool = False) -> ChatModel:
    """The model the real window uses: the shared chat file, the registry, the human country from
    the saved setup (or the game log), and country names and colours when a game folder is found.
    ``seen_name``: the read-marker file in the harness home (``overlay_seen.json`` for the
    overlay), so unread counts survive a restart; None keeps them in memory.

    ``me``/``ais`` (a session's overlay, play-ai passes both): the person's country and the
    session's LLM countries, used as they are. The saved setup's country and game.log are not
    read for the person (game.log is the game before this one until the game starts), and the
    registry is read only for the session's own countries' status.

    Names and colours are the playset's (playset_names): the session's mods when
    ``session_dir`` names a play-ai session, else the launcher's enabled mods, else the base
    game. ``background``: read them on a thread and fill the model when done (a total
    conversion's names take tens of seconds the first time), tags shown until then."""
    from . import setup_model

    session = me is not None or ais is not None
    human: list[str] = [me.strip().upper()] if me and me.strip() else []
    try:
        saved = setup_model.Setup.load()
        if saved.my_country and not session:
            human.append(saved.my_country)
        game_dir = setup_model.find_install(saved.game_dir or None)
    except (OSError, ValueError):
        game_dir = setup_model.find_install()
    for tag in [] if session else human_tags_from_log():
        if tag not in human:
            human.append(tag)
    log = ChatLog(chat_path)
    seen = log.path.parent / seen_name if seen_name else None
    model = ChatModel(log, PlayersRegistry(), human, {},
                      spectate=spectate_from_env() if spectate is None else spectate,
                      seen_path=seen, colours={},
                      session_llms=list(ais or []) if session else None)

    def fill() -> None:
        try:
            names, colours = playset_names_and_colours(game_dir, session_dir)
        except Exception:  # noqa: BLE001 - names are a courtesy: the tags stand
            return
        model.names.update(names)
        model.colours.update(colours)

    if background:
        import threading

        threading.Thread(target=fill, name="playset-names", daemon=True).start()
    else:
        fill()
    return model


def playset_names_and_colours(game_dir: Path | None, session_dir: Path | None = None):
    """``({tag: name}, {tag: colour})`` for the playset the chat is about (see default_model)."""
    from . import paths, playset_names
    from .home import home_dir

    playset = playset_names.session_playset(session_dir, game_dir) if session_dir else None
    if playset is None:
        user = paths.user_dir_override() or next(
            (d for d in paths.game_dirs() if (d / "dlc_load.json").is_file()), None)
        playset = playset_names.user_playset(game_dir, user)
    return playset_names.names(playset, home_dir()), playset_names.colours(playset)


class ChatWindow:                                               # pragma: no cover - needs a display
    """The Tk shell around ChatModel. ``master`` given: a window on top of it (the setup window)."""

    def __init__(self, model: ChatModel, master=None):
        import tkinter as tk
        from tkinter import ttk

        self.model = model
        self.tk = tk
        self.root = tk.Toplevel(master) if master is not None else tk.Tk()
        self.root.title("Chat with the AI countries")
        self.root.geometry("820x520")
        self.current = GLOBAL
        self._ids: list[str] = []
        self._shown = (None, 0)

        left = ttk.Frame(self.root, padding=8)
        left.pack(side="left", fill="y")
        ttk.Label(left, text="Who").pack(anchor="w")
        self.listbox = tk.Listbox(left, width=30, exportselection=False, activestyle="none")
        self.listbox.pack(fill="y", expand=True)
        self.listbox.bind("<<ListboxSelect>>", self._picked)
        right = ttk.Frame(self.root, padding=8)
        right.pack(side="left", fill="both", expand=True)
        self.header = ttk.Label(right, font=("TkDefaultFont", 11, "bold"))
        self.header.pack(anchor="w")
        box = ttk.Frame(right)
        box.pack(fill="both", expand=True, pady=6)
        self.text = tk.Text(box, wrap="word", state="disabled", height=20)
        bar = ttk.Scrollbar(box, command=self.text.yview)
        self.text.configure(yscrollcommand=bar.set)
        bar.pack(side="right", fill="y")
        self.text.pack(side="left", fill="both", expand=True)
        row = ttk.Frame(right)
        row.pack(fill="x")
        self.entry = ttk.Entry(row)
        self.entry.pack(side="left", fill="x", expand=True)
        self.entry.bind("<Return>", lambda _e: self.send())
        self.send_button = ttk.Button(row, text="Send", command=self.send)
        self.send_button.pack(side="left", padx=(6, 0))
        self.note = ttk.Label(right, foreground="#a00")
        self.note.pack(anchor="w")
        self.refresh()
        self.root.after(POLL_MS, self._tick)

    def _picked(self, _event=None) -> None:
        picked = self.listbox.curselection()
        if picked and picked[0] < len(self._ids):
            self.current = self._ids[picked[0]]
            self.refresh()

    def refresh(self) -> None:
        channels = self.model.channels()
        self._ids = [c.id for c in channels]
        if self.current not in self._ids:
            self.current = GLOBAL
        titles = [c.title() for c in channels]
        if titles != getattr(self, "_titles", None):
            self._titles = titles
            self.listbox.delete(0, "end")
            for title in titles:
                self.listbox.insert("end", title)
        self.listbox.selection_clear(0, "end")
        index = self._ids.index(self.current)
        self.listbox.selection_set(index)
        channel = channels[index]
        self.header.configure(text="Everyone" if channel.kind == "global" else channel.label)
        self.send_button.configure(state="normal" if channel.can_send else "disabled")
        self.entry.configure(state="normal" if channel.can_send else "disabled")
        convo = self.model.conversation(self.current)
        stamp = (self.current, convo[-1].id if convo else 0, len(convo))
        if stamp != self._shown:
            self._shown = stamp
            self.text.configure(state="normal")
            self.text.delete("1.0", "end")
            for line in self.model.lines(self.current):
                self.text.insert("end", line + "\n")
            if not convo:
                self.text.insert("end", "No messages yet." if channel.kind != "human"
                                 else "This is the country you play.")
            self.text.configure(state="disabled")
            self.text.see("end")
        self.note.configure(text=self.model.typing_line(self.current) or getattr(self, "_error", "")
                            or self.model.connection_line() or "")
        self.model.mark_read(self.current)

    def send(self) -> None:
        try:
            self.model.send(self.current, self.entry.get())
        except ValueError as exc:
            self._error = str(exc)
            self.note.configure(text=self._error)
            return
        self._error = ""
        self.entry.delete(0, "end")
        self.refresh()

    def _tick(self) -> None:
        try:
            self.refresh()
        finally:
            self.root.after(POLL_MS, self._tick)


def run(chat_path: Path | None = None) -> int:                  # pragma: no cover - needs a display
    import tkinter

    try:
        window = ChatWindow(default_model(chat_path, background=True))
    except tkinter.TclError as exc:
        print(f"chat-gui: no display to open a window on ({exc}). "
              "Use `hoi4-harness chat` in a terminal.")
        return 1
    window.root.mainloop()
    return 0
