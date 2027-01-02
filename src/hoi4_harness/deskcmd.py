"""The event and diplomacy command routes (#502): an event answer and a diplomatic send carried
out by the command the game's own screen posts for the same choice, through the command DLL.

Both are read from the 1.20.2.1 executable and have not been posted into a game: their layouts
are ``static`` (``cmd_layouts.json``), and a route posts only when it was made with
``unproven=True`` (``--command-route events-unproven``, ``diplomacy-unproven``). Otherwise, and
whenever the command cannot be posted, the mod route's delivery stands alone and the reason is
logged. The mod's order is delivered first in every case.

**Events** (:class:`EventRoute`, ``CSelectEventOptionCommand``). The command answers an event
that is *pending* in the game: the record the event window stands for. What that means for who
can be answered:

* A country the game's AI runs has no pending event to answer. The engine picks its option and
  posts the command itself in the call that fires the event (0xa5e130), so the record lives for
  that tick only. For such a country the route posts nothing, says so once, and the mod's
  answer-ahead (``answer_events``) is what the AI takes. One save tells (its ``player``).
* A country in the human's slot keeps its events pending until they are answered or time out
  (13 days). Those are answered here: the route asks the game for a save (``CAutosave``), reads
  ``pending_events``, and for each one that is this country's and that the model has answered,
  posts the answer by the record's ``pending_id``. The DLL builds the command from the game's
  own record (event, scope) and refuses a record whose scope is another country's.

Never an empty id, and never another country's event: the id comes from the save, the country is
compared in Python and again in the DLL.

**Diplomacy** (:class:`DiplomacyRoute`, ``CDiplomaticActionCommand``). The command *sends* an
action. A ``diplomacy_steer`` with ``answer: "send"`` is posted now, for the actions the layout
can build (``cmdchannel.actions()``: the two-country ones). ``accept`` and ``refuse`` are
answers to a request that has not arrived: there is nothing to post ahead, so they stay with the
mod's standing answer. The engine's own check (cost, conditions) decides, as for a click.
A person's request is :class:`RequestRoute`'s (``answer_request``, person_requests.py, #1028).
"""

from __future__ import annotations

import json
import math
import re
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path

from . import cmdchannel, person_requests
from . import industry_save as save
from .prodcmd import NotNow, whole

EVENT, ACTION, SAVE = "CSelectEventOptionCommand", "CDiplomaticActionCommand", "CAutosave"
EVENT_ORDER, STEER_ORDER = "answer_events", "diplomacy_steer"
#: Seconds to wait for the save the route asked for.
SAVE_WAIT_S = 90.0
#: #1634: the wing and fleet route says how many readings of a save were made and how many
#: were taken from one made before, in the log, this often at the most.
READINGS_SAID_S = 60.0
#: Seconds a failed try is not repeated (a production answer's rule, prodcmd.FRESH_S).
WAIT_S = 30.0
_PLAYER = re.compile(r'(?m)^player="([A-Z][A-Z0-9]{2})"')


def parsing(tag: str, *, first: bool = True):
    """``with parsing(tag):`` around what a route makes of a save's text (its own parse of the
    75 MB, up to a second): a heavy job with its turn (heavy.py, #1553). ``first``: for an
    order, at the front of the line and for two seconds at the most; False for a standing
    pass. Asked for right after ``_save`` gave its turn back, a first one has the turn again
    before any job that waited behind, so an order's read and its parse run back to back."""
    from . import heavy

    return heavy.turn(f"{tag}'s parse of a save for " + ("an order" if first else "a standing pass"),
                      first=first)


@dataclass(frozen=True)
class Pending:
    """One ``event`` of the save's ``pending_events``."""
    pending_id: int
    event: str
    #: The country the event is for: the scope's own ``country``.
    country: str


def pending_events(text: str) -> list[Pending]:
    """The events pending in a text save, in the save's order. A record without an id, a
    ``pending_id`` above zero or a country scope is left out: it cannot be answered by id."""
    span = save.find(text, "pending_events", 0)
    if span is None:
        return []
    out = []
    for body in save.every(save.parse(text, span[0] + 1, span[1]), "event"):
        if not isinstance(body, list):
            continue
        scope = save.get(body, "scope")
        country = str(save.get(scope, "country", "") or "").strip('"') if isinstance(scope, list) else ""
        try:
            ident = int(save.get(body, "pending_id"))
        except (TypeError, ValueError):
            continue
        name = str(save.get(body, "id", "") or "")
        if ident > 0 and name and country:
            out.append(Pending(ident, name, country))
    return out


def player(text: str) -> str | None:
    """The country in the human's slot, as the save's head names it."""
    m = _PLAYER.search(text, 0, 4000)
    return m.group(1) if m else None


def _unit_handle(kind: str, ident: int) -> int:
    """#1620: the filter list's handle of a unit (a fleet's has the task force's type)."""
    from .airnavy_cmd import TF_TYPE, WING_TYPE

    return (WING_TYPE if kind in ("wing", "transfer") else TF_TYPE) | int(ident) << 32


#: #1620: the fields of a task force's save block that say who set its mission and when
TF_SAVE_FIELDS = ("mission", "is_in_regions", "hours_in_mission", "num_convoys_in_regions",
                  "navy_engagement_rule", "move_priority", "location", "is_reserve")


def unit_save_fields(text: str, kind: str, ident: int) -> str:
    """#1620: ``key=value`` of TF_SAVE_FIELDS from a task force's block in the save ``text``;
    '' for a wing (its parsed fields say it all) or a block not found."""
    import re

    if kind != "task_force" or not text:
        return ""
    m = re.search(r"task_force=\{\s*id=\{\s*id=" + str(int(ident)) + r"\s+type=61\s*\}", text)
    if m is None:
        return ""
    depth, end = 0, len(text)
    for k in range(text.index("{", m.start()), min(len(text), m.start() + 200000)):
        if text[k] == "{":
            depth += 1
        elif text[k] == "}":
            depth -= 1
            if depth == 0:
                end = k
                break
    block = text[m.start():end]
    found = []
    for key in TF_SAVE_FIELDS:
        v = re.search(r"[\s{]" + key + r"=([^\s{}]+)", block)
        if v:
            found.append(f"{key}={v.group(1)}")
    return ", ".join(found)


class _Route:
    """What both routes share: the gate, the post, and the wait after a failure."""

    kind = ""
    needed: tuple[str, ...] = ()

    def __init__(self, tag: str, mod: Callable, channel: Callable, indexes: Callable[[], dict[str, int]],
                 *, layouts: dict | None = None, unproven: bool = False, log=None,
                 clock=time.monotonic, sleep=time.sleep, ack_s: float = 10.0, wait_s: float = WAIT_S):
        self.tag = tag.upper()
        self.mod, self.channel, self.indexes = mod, channel, indexes
        self.layouts, self.unproven = layouts, unproven
        self._log = log or (lambda message: None)
        self._clock, self._sleep, self.ack_s, self.wait_s = clock, sleep, ack_s, wait_s
        self._wait_until, self._wait_why = float("-inf"), ""
        self._said: set[str] = set()
        #: what the last :meth:`retry` could not carry: ``(what, text)`` (the desk records them)
        self.unsettled: list[tuple[str, str]] = []

    def _once(self, why: str) -> None:
        """Log a standing reason once, not at every order."""
        if why not in self._said:
            self._said.add(why)
            self._log(f"{self.kind} {self.tag}: command route not used: {why}")

    def _usable(self, name: str) -> bool:
        lay = self.layouts if self.layouts is not None else cmdchannel.load_layouts()
        status = (lay["commands"].get(name) or {}).get("status")
        return status == "confirmed" or (self.unproven and status == "static")

    def usable(self) -> bool:
        """Every layout the gate checks may be posted in this game."""
        return all(self._usable(name) for name in self.needed)

    def offers(self, kind: str) -> bool:
        """Whether ``kind`` can be posted at all, so the LLM is offered it (#1248)."""
        return self.usable()

    def withheld(self, kind: str) -> dict[str, dict[str, str]]:
        """``{arg: {value: reason}}``: values of ``kind`` that cannot be posted in this game."""
        return {}

    def _ready(self):
        for name in self.needed:
            if not self._usable(name):
                raise NotNow(cmdchannel.not_posted(name, self.kind, layouts=self.layouts))
        if self._clock() < self._wait_until:
            raise NotNow(self._wait_why, later=True)
        channel = self.channel()
        if channel is None:
            raise NotNow("the command DLL is not in the game", later=True)
        return channel

    def _post(self, channel, name: str, **values):
        from . import save_guard

        recipe = cmdchannel.recipe_for(name, layouts=self.layouts, allow_static=self.unproven, **values)
        try:
            # #1572: the post is this route's kind: a read of another kind that it cannot
            # change goes on taking the save it would have taken (save_guard.recent)
            with save_guard.posting(self.kind):
                ack = channel.post_wait(recipe, self.ack_s)
        except (cmdchannel.NotReady, OSError) as exc:
            raise self._later(f"{name}: {type(exc).__name__}: {exc}") from exc
        if not ack:
            # cmdchannel.Pending (#681): sent and still queued in the DLL. Offered again, the
            # channel asks for its late ack rather than posting a second copy.
            raise self._later(f"{name}: {ack.text}" if isinstance(ack, cmdchannel.Pending)
                              else f"{name}: no answer from the command DLL")
        return ack

    def _later(self, why: str) -> NotNow:
        self._wait_until, self._wait_why = self._clock() + self.wait_s, why
        return NotNow(why, later=True)

    def _index(self, tag: str) -> int:
        n = self.indexes().get(tag)
        if not n:
            raise NotNow(f"{tag} is not in the install's country tags")
        return n

    def retry(self) -> list[str]:
        return []

    def reset(self) -> None:
        """Another timeline (an earlier save was loaded): nothing of the last one stands."""


class _Filter:
    """The keeper of one country's AI filter list in the DLL (#1275, #1294). The DLL has one list
    and one lease per country, so one keeper sends everything in it: its own units
    (:meth:`filter_handles`) and, where a person's requests are held, :data:`REQUEST_HOLDS`'s
    senders. ``AI_FILTERS`` names the keeper the responder renews."""

    #: The DLL gives everything back to the game's AI by itself this long after the last list, so
    #: a responder that is gone, or a person who stopped it, leaves nothing without the AI for
    #: longer. The responder renews every FILTER_RENEW_S from a thread of its own (#1458:
    #: a tick that applies a batch of orders takes minutes), and from the tick's end as before.
    FILTER_LEASE_S, FILTER_RENEW_S = 180, 60

    _filter_installed = _requests_installed = _direct_installed = False
    _log_asked = False                          # #1625: the AI command log asked of this DLL
    #: #1490: "the command DLL is not in the game" was said for this wait (once, not per renewal)
    _filter_waiting = False
    _filter_sent: list[int] | None = None
    _filter_at = float("-inf")
    _filter_gen = 0
    #: the DLL's last answer to a list: {"held", "blocked", ...} (the rig's count, #1275)
    last_filter: dict | None = None
    #: whether this keeper has units of its own to hold
    _units_held = False

    def filter_handles(self) -> list[int]:
        return []

    def held_units(self) -> list[tuple[str, int]]:
        return []

    def expected_text(self) -> str:
        return ""

    def _filter_post(self, channel, recipe):
        ack = channel.post_wait(recipe, self.ack_s)
        if ack is None or isinstance(ack, cmdchannel.Pending):
            raise NotNow("no answer from the command DLL yet", later=True)
        if ack.refused:
            if "no command class" in ack.refused:   # a DLL loaded since: install again
                self._filter_installed = self._requests_installed = self._direct_installed = False
                self._log_asked = False
            # a save that is still loading is asked again soon, not as a DLL without the filter
            raise NotNow(ack.refused, later="no game yet" in ack.refused)
        return ack

    def _filter_requests(self, channel, route) -> tuple[list[int], str]:
        """The request senders and kinds for the list, the request class first. A DLL that refuses the class
        leaves the units' part as it is: ``(nothing, why)``."""
        handles = route.request_handles()
        if handles and not self._requests_installed:
            try:
                self._filter_post(channel, cmdchannel.ai_filter_requests(layouts=self.layouts,
                                                                         allow_static=True))
            except (NotNow, cmdchannel.NotReady, OSError, ValueError) as exc:
                route.unheld(getattr(exc, "later", False))
                return [], f"requests are left to the game's AI: {exc}"
            self._requests_installed = True
        return handles, ""

    def _filter_log(self, channel) -> str:
        """#1625: have the DLL log the naval AI commands the filter sees (llmb_cmd.log only). A DLL
        from before it refuses the op: said once, and the filter works as before. '' when on."""
        try:
            for recipe in cmdchannel.ai_filter_log(layouts=self.layouts, allow_static=True):
                self._filter_post(channel, recipe)
        except (NotNow, cmdchannel.NotReady, OSError, ValueError) as exc:
            return f"the DLL does not log the AI's naval commands: {exc}"
        return ""

    def _filter_direct(self, channel) -> str:
        """#1490: the checks the engine calls by address (the daily theatre update's wing orders),
        once per DLL, after the classes. A DLL that refuses them leaves the classes and the list
        as they are: '' or, once, why. A cause that passes is asked again with the next list."""
        try:
            for recipe in cmdchannel.ai_filter_direct(layouts=self.layouts, allow_static=True):
                self._filter_post(channel, recipe)
        except (NotNow, cmdchannel.NotReady, OSError) as exc:
            # no answer, no game yet, or a DLL loaded since (its classes go first): asked again
            if (getattr(exc, "later", False) or not isinstance(exc, NotNow)
                    or "no command class" in str(exc)):
                return ""
            self._direct_installed = True
            return f"the daily theatre update can still order the held wings: {exc}"
        except ValueError as exc:
            self._direct_installed = True
            return f"the daily theatre update can still order the held wings: {exc}"
        self._direct_installed = True
        return ""

    def keep_filter(self) -> str:
        """Send the held list to the DLL when it changed, or every FILTER_RENEW_S to renew the
        lease; the classes first, once per DLL. What happened, '' when nothing was due. One
        call at a time: the responder's side thread and an order's own (#1519) share the
        list's generation number."""
        with self.__dict__.setdefault("_filter_lock", threading.Lock()):
            return self._keep_filter()

    def _keep_filter(self) -> str:
        requests = REQUEST_HOLDS.get(self.tag)
        if not self._units_held and requests is None:
            return ""
        units = self.filter_handles() if self._units_held else []
        wanted = requests.request_handles() if requests is not None else []
        # #1459: one list may have AF_MAX handles, and the DLL's table has AF_MAX places for
        # all countries together (#1481). A longer list was refused whole, and
        # then nothing was held: the units over the limit stay with the game's AI, the rest hold
        over = max(0, len(units) + len(wanted) - cmdchannel.AF_MAX)
        units = units[:len(units) - over]
        want = units + wanted
        now = self._clock()
        if want == self._filter_sent and now < self._filter_at + self.FILTER_RENEW_S:
            return ""
        if not want and not self._filter_sent:
            return ""                               # nothing held, nothing to renew
        self._filter_at = now
        try:
            channel = self.channel()
            if channel is None:
                # #1490: said once per wait. U1459 logged it 761 times before the game was up
                waiting, self._filter_waiting = self._filter_waiting, True
                return "" if waiting else ("AI filter not sent: the command DLL is not in the game "
                                           "(asked again until it is; said once)")
            self._filter_waiting = False
            logged = ""
            if units and not self._filter_installed:
                for recipe in cmdchannel.ai_filter_install(layouts=self.layouts, allow_static=True):
                    self._filter_post(channel, recipe)
                self._filter_installed = True
                if not self._log_asked and "navy" in getattr(self, "filtered", ()):
                    self._log_asked = True          # #1625: once a DLL, after its install
                    logged = self._filter_log(channel)
            direct = (self._filter_direct(channel) if units and not self._direct_installed else "")
            asked, why = (self._filter_requests(channel, requests) if requests is not None
                          else ([], ""))
            why = "; ".join(x for x in (logged, direct, why) if x)
            handles = units + asked
            if not handles and not self._filter_sent:
                return why                          # only requests were wanted, and refused
            self._filter_gen = self._filter_gen % 0xFFFFFFFF + 1
            ack = None
            for recipe in cmdchannel.ai_filter_list(self._index(self.tag), handles,
                                                    self.FILTER_LEASE_S, self._filter_gen,
                                                    layouts=self.layouts, allow_static=True):
                ack = self._filter_post(channel, recipe)
        except NotNow as exc:
            self._filter_sent = None
            return f"AI filter not sent: {exc}"
        except (cmdchannel.NotReady, OSError, ValueError) as exc:
            self._filter_sent = None
            return f"AI filter not sent: {type(exc).__name__}: {exc}"
        changed = handles != self._filter_sent
        self._filter_sent = handles
        self.last_filter = cmdchannel.ai_filter_ack(ack.line) if ack is not None else None
        # #1620: since when each unit is on the list the DLL holds, for the held-change line
        listed = self.__dict__.setdefault("_listed_at", {})
        for h in handles:
            listed.setdefault(h, now)
        for h in [h for h in listed if h not in set(handles)]:
            del listed[h]
        self._filter_acked_at = now
        if asked:
            requests.held(now + self.FILTER_LEASE_S)
        if not changed:
            return why
        held = ", ".join("its planes and missiles in stock (it deploys none; wing_order deploy does)"
                         if k == "deploy" else f"{k.replace('_', ' ')} {i}"
                         for k, i in self.held_units()) or "none"
        away = getattr(self, "away", "")
        return "; ".join(x for x in (
            f"the game's AI may not order: {held}" if units or not asked else "",
            self.expected_text(),
            f"the LLM is offline ({away}): its fleets and wings are the game's AI's until it is "
            "back" if away and self._units_held else "",
            f"{over} more than the DLL's {cmdchannel.AF_MAX} are not held: the last of that list "
            "stay with the game's AI" if over else "",
            f"the game's AI does not answer {requests.holds_text()}" if asked else "",
            why) if x)

    def release_filter(self) -> str:
        """Give everything of this country back to the game's AI now (the responder closing)."""
        if not self._filter_sent:
            return ""
        self._filter_sent = None
        try:
            channel = self.channel()
            if channel is None:
                return ""
            self._filter_post(channel, cmdchannel.ai_filter_release(
                self._index(self.tag), layouts=self.layouts, allow_static=True))
        except (NotNow, cmdchannel.NotReady, OSError, ValueError) as exc:
            return f"AI filter not released ({exc}); it lapses within {self.FILTER_LEASE_S} s"
        return "the game's AI has the fleets and wings back" if self._units_held else (
            "the game's AI answers requests again")


def save_for(route, channel, *, fresh: bool = False, after=None) -> str:
    """``route._save(channel)`` with what this one read needs of its save (#1572, see
    ``EventRoute._save``): ``fresh``, a save asked for now; ``after``, one asked for after that
    moment (save_guard.now). Said beside the call, not as its argument, so ``_save`` stays the
    one-argument seam it has always been; each thread's wish is its own."""
    wishes = route.__dict__.setdefault("_wishes", {})
    ident = threading.get_ident()
    wishes[ident] = (fresh, after)
    try:
        return route._save(channel)
    finally:
        wishes.pop(ident, None)


def shared_save(route) -> bool:
    """Whether the route's last ``_save`` was given a save another request had asked for."""
    from . import save_guard

    return isinstance(getattr(getattr(route, "_saved", None), "ack", None), save_guard.Shared)


class EventRoute(_Route):
    """``route(order) -> Delivered`` for the decision desk's events kind (decisions.routes_for).
    ``autosave`` is the file the game's autosave command writes. ``standing`` holds the answers
    the model gave that no pending event has taken yet: event id -> option, 1-based."""

    kind = "events"
    needed = (EVENT, SAVE)

    def __init__(self, tag: str, mod: Callable, channel: Callable, autosave: Path,
                 indexes: Callable[[], dict[str, int]], *, save_wait_s: float = SAVE_WAIT_S, **kw):
        super().__init__(tag, mod, channel, indexes, **kw)
        self.autosave, self.save_wait_s = Path(autosave), save_wait_s
        self.standing: dict[str, int] = {}
        #: the country in the human's slot, once a save has said (None: not read yet)
        self.player: str | None = None

    def _stamp(self):
        try:
            st = self.autosave.stat()
        except OSError:
            return None
        return st.st_mtime_ns, st.st_size

    def _save(self, channel) -> str:
        """The text of a save written now (prodcmd's rule: asked for, waited for until it stops
        growing, whole).

        #1572, with nobody playing: a route of production, requests, diplomacy or
        intelligence takes the newest save when that one is new enough for it
        (save_guard.recent: asked for after this country's last post that could change what
        the route reads, and a few game days old at the most). What one read needs beyond
        that is said through :func:`save_for`: a save of now whatever is there, as every read
        was before (the read-back of a post, the second try of an order the shared save did
        not allow), or one asked for after a moment (a request heard of since).

        The read is a heavy job and takes a turn (heavy.py, #1553), after the wait for the game
        to write the save: nothing is computed here meanwhile. It is a read for an order, so it
        goes to the front of the line and waits two seconds at the most (``parsing`` is the
        same for what the caller makes of the text: asked for right after this turn is given
        back, it is at the front again, before any job that waited behind). The text is the one
        every reader of this save in the process shares (savegame.opened_text), read through a
        shared handle (#1554)."""
        from . import heavy, save_guard
        from .adapters import savegame as sg

        # #1455: what a wing or fleet read asks for (AirNavyRoute._read); nothing for the others
        slot = getattr(self, "_ask", None)
        ask = dict(getattr(slot, "now", None) or {})
        # #1557: the log says what every save was for
        if not ask.get("why"):
            ask["why"] = (f"{getattr(self, 'tag', '?')}'s read of a save for "
                          f"{getattr(self, 'kind', 'an order')}")
        if "need" not in ask:
            kind = getattr(self, "kind", "")
            fresh, after = (getattr(self, "_wishes", None) or {}).get(threading.get_ident(), (False, None))
            if fresh:
                ask["need"] = save_guard.now()
            elif kind in save_guard.SHARING:
                ask["need"] = save_guard.recent(kind, after)
        # one path for every harness save: a person's own autosave is put back (#1090)
        saved = save_guard.guarded(lambda: self._post(channel, SAVE, flag=1), autosave=self.autosave,
                                   wait_s=self.save_wait_s, clock=self._clock, sleep=self._sleep,
                                   **ask)
        self._saved = saved
        if slot is not None:
            slot.saved = saved
        ack = saved.ack
        if ack is None:
            if saved.waiting:
                # #1557: a read that can wait, and no save was due within its wait. Not a
                # failure of the route: its orders are taken as before (no _later)
                raise NotNow(saved.why, later=True)
            raise self._later(saved.why)
        if ack.refused or not ack.posted:
            raise self._later(f"the game did not take the save request ({ack.refused or 'refused'})")
        if saved.path is None:
            raise self._later("the game did not write the save that was asked for")
        first = getattr(getattr(self, "_ask", None), "first", True)
        what = f"{getattr(self, 'tag', '?')}'s read of a save for "
        with heavy.turn(what + ("an order" if first else "a standing pass"), first=first):
            try:
                text = sg.opened_text(saved.path)
            except OSError as exc:
                raise self._later(f"the save could not be read ({exc})") from exc
            if not text.startswith("HOI4txt"):
                raise NotNow("the save is not text: its pending events cannot be read")
            if not whole(text):
                raise self._later("the save was not whole when it was read")
            return text

    def _answer(self) -> tuple[list[str], bool]:
        """Post the standing answers that have a pending event of this country. ``(what was
        done, refused)``; NotNow when nothing can be posted, with the reason."""
        if not self.standing:
            return [], False
        if self.player is not None and self.player != self.tag:
            raise NotNow(self._ai_run())
        channel = self._ready()
        text = self._save(channel)
        self.player = player(text) or ""        # a save that names no player: not ours to answer
        if self.player != self.tag:
            raise NotNow(self._ai_run())
        with parsing(self.tag):
            mine = [p for p in pending_events(text) if p.country == self.tag]
        todo = [p for p in mine if p.event in self.standing]
        if not todo:
            raise NotNow(f"none of {self.tag}'s {len(mine)} pending event(s) is one that was answered",
                         later=True)
        country = self._index(self.tag)
        # One answer is for every pending record of that event (it can be pending twice), and
        # each post is its own: one that fails does not hide the ones made before it.
        done, refused, settled = [], False, set()
        for p in todo:
            option = self.standing[p.event]
            try:
                ack = self._post(channel, EVENT, pending_id=p.pending_id, country=country,
                                 option=option - 1)
            except Exception as exc:  # noqa: BLE001 - said, and the next one is still tried
                done.append(f"{p.event} (pending {p.pending_id}): not posted "
                            f"({type(exc).__name__}: {exc})")
                refused = True
                continue
            if ack.refused:
                done.append(f"{p.event} (pending {p.pending_id}): not posted ({ack.refused})")
                refused = True
            elif not ack.posted:
                done.append(f"{p.event} (pending {p.pending_id}): the game refused option {option}")
                refused = True
                settled.add(p.event)                    # its own check said no: not asked again
            else:
                done.append(f"{p.event} (pending {p.pending_id}): option {option} posted")
                settled.add(p.event)
        for event in settled:
            self.standing.pop(event, None)
        return done, refused

    def reset(self) -> None:
        self.standing.clear()
        self.player = None
        self._said.clear()

    def _ai_run(self) -> str:
        return (f"{self.tag} is run by the game's AI (the save's player is {self.player or 'not named'}): "
                "its events are answered as they fire, by the mod's answer")

    def retry(self) -> list[str]:
        """The standing answers against the events pending now (the desk calls this at each new
        save). What was posted; what could not be is in ``unsettled`` when it is worth a row."""
        self.unsettled = []
        self._wait_until = float("-inf")
        try:
            done, _refused = self._answer()
        except NotNow as exc:
            if self.player is not None and self.player != self.tag:
                self._once(str(exc))
            elif not exc.later:
                # only this route gives up: __call__ sent the answers through the mod first (#827)
                self.unsettled.append(("given up", f"event answers by command: {exc}; the "
                                       "answers stand through the mod's route"))
            return []
        except Exception as exc:  # noqa: BLE001 - the mod's answers stand
            self.unsettled.append(("failed", f"event answers by command: {type(exc).__name__}: "
                                   f"{exc}; the answers stand through the mod's route"))
            return []
        for what in done:
            self._log(f"events {self.tag}: {what}")
        return done

    def __call__(self, order: dict):
        got = self.mod(order)
        events = (order.get("arguments") or {}).get("events")
        if order.get("name") != EVENT_ORDER or not isinstance(events, dict):
            return got
        if not getattr(got, "ok", False) or getattr(got, "channel", None) not in ("live", "queued"):
            return got                      # refused, or only in the plan: nothing stands to answer
        for ident, option in events.items():
            try:
                n = int(option)
            except (TypeError, ValueError):
                continue                    # an option by name: only the mod route knows it
            if n >= 1:
                self.standing[str(ident)] = n
        try:
            done, refused = self._answer()
        except NotNow as exc:
            if exc.later:
                self._log(f"events {self.tag}: command route not used: {exc}")
            else:
                self._once(str(exc))
            return got
        except Exception as exc:  # noqa: BLE001 - the mod route's delivery stands
            self._log(f"events {self.tag}: command route failed: {type(exc).__name__}: {exc}")
            return got
        for what in done:
            self._log(f"events {self.tag}: {what}")
        return replace(got, ok=not refused, guard=refused,
                       text=f"{got.text}; pending now: {'; '.join(done)}") if done else got


class DiplomacyRoute(_Route):
    """``route(order) -> Delivered`` for the decision desk's diplomacy kind. ``sendable`` is what
    the desk may offer the model to send (the layout's actions), empty while the layout cannot
    be posted."""

    kind = "diplomacy"
    needed = (ACTION,)

    def __init__(self, *args, **kw):
        super().__init__(*args, **kw)
        #: (country, action) -> the answer last given in this game: accept, refuse, send or stop
        self.answered: dict[tuple[str, str], str] = {}

    #: the :class:`RequestRoute` beside it (#1028): the desk ticks and resets it through this one
    requests = None
    #: ``(target, action) -> why``: a request of that kind still waits for their answer, or one went
    #: to them within the day (send_request.SendRoute.waits); '' or None when it may go
    waits = None
    #: the :class:`sent_requests.SentRequests` that follows what this route sends (#1475)
    ledger = None
    #: ``(target, action) -> answer``: the standing answers the loaded save holds (decisions.Desk.diplo)
    seeded = None

    def answer_to(self, country: str, action: str) -> str | None:
        """The LLM's standing answer to ``country``'s request, as last given in this game (#1477)."""
        key = (country.upper(), action)
        if key in self.answered:
            return self.answered[key]
        return self.seeded(key) if self.seeded is not None else None

    def _note(self, order: dict, got) -> None:
        args = order.get("arguments") or {}
        if order.get("name") == STEER_ORDER and getattr(got, "ok", False):
            self.answered[(str(args.get("target") or "").upper(), str(args.get("action") or ""))] = (
                str(args.get("answer") or ""))

    def carry(self, order: dict, rule: str | None = None):
        """A plan rule's or a chat turn's order (baked.Delivery.command_routes, #1474): a send is
        posted as the desk's is, after the look at what still waits, because a rule repeats. One
        that cannot be posted only leans the country's AI, and the reply says so."""
        from .baked import Delivered

        args = order.get("arguments") or {}
        target, action = str(args.get("target") or "").upper(), str(args.get("action") or "")
        if args.get("answer") != "send":
            got = self.mod(order, rule)
            self._note(order, got)
            return got
        if action not in self.sendable:
            got = self.mod(order, rule)
            self._note(order, got)
            if not getattr(got, "ok", False) or getattr(got, "channel", None) not in ("live", "queued"):
                return got
            return replace(got, text=f"{got.text}; nothing was sent to {target}: your country's AI "
                                     "is leaned towards it and decides whether and when")
        try:
            why = self.waits(target, action) if self.waits is not None else None
        except NotNow:
            why = None                      # no save to look at: the game's own check still stands
        if why:
            self._log(f"diplomacy {self.tag}: {action} to {target} not sent: {why}")
            return Delivered("live", False, guard=True,
                             text=f"{STEER_ORDER} {action} to {target}: not sent: {why}")
        return self(order, rule)

    def retry(self) -> list[str]:
        return self.requests.retry() if self.requests is not None else []

    def reset(self) -> None:
        self.answered.clear()
        if self.requests is not None:
            self.requests.reset()

    @property
    def sendable(self) -> tuple[str, ...]:
        if not self._usable(ACTION):
            return ()
        # an action with its own status waits for its own live evidence (#1028)
        return tuple(a for a in cmdchannel.actions(ACTION, layouts=self.layouts)
                     if self.unproven or cmdchannel.action_status(
                         a, ACTION, layouts=self.layouts) == "confirmed")

    @property
    def unsendable(self) -> dict[str, str]:
        """``{action: why}`` for the actions this route could post and does not offer (#1028)."""
        if not self._usable(ACTION):
            return {}
        return {a: cmdchannel.action_off(a, ACTION, layouts=self.layouts)
                for a in cmdchannel.actions(ACTION, layouts=self.layouts) if a not in self.sendable}

    def __call__(self, order: dict, rule: str | None = None):
        got = self.mod(order) if rule is None else self.mod(order, rule)
        self._note(order, got)
        args = order.get("arguments") or {}
        if order.get("name") != STEER_ORDER:
            return got
        answer, action = str(args.get("answer") or ""), str(args.get("action") or "")
        target = str(args.get("target") or "").upper()
        if answer != "send":
            self._once(f"{answer or 'an answer'} is given when the request arrives, by the mod's "
                       "standing answer: there is no command to post ahead")
            return got
        if not getattr(got, "ok", False) or getattr(got, "channel", None) not in ("live", "queued"):
            return got                      # refused, or only in the plan: nothing is sent now
        if not self._usable(ACTION):        # the mod route is the route: its delivery as it is
            self._once(cmdchannel.not_posted(ACTION, self.kind, layouts=self.layouts))
            return got

        def unsent(why: str):
            # not ok: the desk does not count it as sent, and may offer it again
            return replace(got, ok=False, text=f"{got.text}; not sent by command ({why})")
        try:
            channel = self._ready()
            if action not in cmdchannel.actions(ACTION, layouts=self.layouts):
                raise NotNow(f"no command layout for {action}")
            if action not in self.sendable:
                raise NotNow(f"{action} has not been seen live, and this game was not started with "
                             "--command-route diplomacy-unproven")
            ack = self._post(channel, ACTION, action=action, actor=self._index(self.tag),
                             target=self._index(target))
        except NotNow as exc:
            if exc.later:
                self._log(f"diplomacy {self.tag}: command route not used: {exc}")
            else:
                self._once(str(exc))
            return unsent(str(exc))
        except Exception as exc:  # noqa: BLE001 - the mod route's delivery stands
            self._log(f"diplomacy {self.tag}: command route failed: {type(exc).__name__}: {exc}")
            return unsent(f"{type(exc).__name__}: {exc}")
        if ack.refused:
            self._log(f"diplomacy {self.tag}: {action} to {target} not posted ({ack.refused})")
            return unsent(ack.refused)
        if not ack.posted:
            self._log(f"diplomacy {self.tag}: the game refused {action} to {target}")
            return replace(got, ok=False, guard=True,
                           text=f"{got.text}; sending it now was refused by the game's own check"
                                f"{cmdchannel.said(ack)}")
        self._log(f"diplomacy {self.tag}: {action} sent to {target} by command")
        if self.ledger is not None:
            self.ledger.note(target, action)
        return replace(got, text=f"{got.text}; sent to {target} now")


# --- a person's requests (#1028, #1042) --------------------------------------------------------

RESPONSE = "CSetAutoDiplomaticResponseCommand"
REQUESTS_FILE = "request_answers.json"


class RequestRoute(_Route):
    """``route(order, rule) -> Delivered`` for ``answer_request`` (person_requests, which has the
    why). A yes that has a matching proposal sends it (CDiplomaticActionCommand); every other
    answer sets the country's automatic response to that kind of request, the diplomacy screen's
    own setting. No effect does either, so there is no mod route to fall back to.

    The setting lives in the game and its saves, so what this route set is kept in
    ``<run>/request_answers.json`` and taken back: an acceptance after
    person_requests.ACCEPT_MONTHS monthly saves (:meth:`retry`), everything when another timeline
    is loaded (:meth:`reset`). A run with no such file begins by clearing the country's settings,
    which a save of an earlier run may still hold; the game's AI never sets any."""

    kind = "requests"
    needed = (ACTION, RESPONSE)

    def __init__(self, tag: str, channel: Callable, indexes: Callable[[], dict[str, int]],
                 run_dir: Path, **kw):
        super().__init__(tag, lambda order, rule=None: None, channel, indexes, **kw)
        self.path = Path(run_dir) / REQUESTS_FILE
        #: request kind -> {"answer", "country", "months"}; months only for an acceptance
        self.standing: dict[str, dict] = {}
        #: everything is to be cleared before anything is set
        self.stale = True
        self._lock = threading.RLock()          # the chat's orders and the desk's monthly tick
        self._read()

    def _read(self) -> None:
        try:
            self._take_state(json.loads(self.path.read_text(encoding="utf-8")))
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            self.standing, self.stale = {}, True

    def _state(self) -> dict:
        return {"standing": self.standing, "stale": self.stale}

    def _take_state(self, raw: dict) -> None:
        self.standing = {k: dict(v) for k, v in raw["standing"].items()
                         if k in person_requests.RESPONSES}
        self.stale = bool(raw["stale"])

    def _write(self) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(json.dumps(self._state(), indent=1), encoding="utf-8")
        except OSError as exc:
            self._log(f"requests {self.tag}: {self.path.name} not written ({exc})")

    def _carry(self, channel, name: str, **values) -> None:
        """Post ``name``; Refused with the reason unless the game took it."""
        ack = self._post(channel, name, **values)
        if ack.refused:
            raise Refused(f"not posted ({ack.refused})")
        if not ack.posted:
            raise Refused("refused by the game's own check" + cmdchannel.said(ack))

    def _respond(self, channel, request: int, accept: bool | None) -> None:
        self._carry(channel, RESPONSE, country=self._index(self.tag), request=request,
                    accept=int(bool(accept)), set=int(accept is not None))

    def _fresh(self, channel) -> None:
        if self.stale:
            for request in (person_requests.ALL,
                            *(person_requests.RESPONSES[k] for k in person_requests.NOT_LISTED)):
                self._respond(channel, request, None)
            self.standing, self.stale = {}, False
            self._write()

    def _clear(self, channel, request: str) -> None:
        if request in self.standing:
            self._respond(channel, person_requests.RESPONSES[request], None)
            del self.standing[request]
            self._write()

    def __call__(self, order: dict, rule: str | None = None):
        from .baked import Delivered

        args = dict(order.get("arguments") or {})
        why = person_requests.problem(args, self.tag)
        if order.get("name") != person_requests.ORDER or why:
            return Delivered("live", False, text=f"{order.get('name')} refused: {why or 'not its route'}")
        country, request = str(args["country"]).strip().upper(), args.get("request")
        what = f"{person_requests.ORDER} {request or 'request ' + str(args.get('id'))} {args['answer']}"
        try:
            with self._lock:
                channel = self._ready()
                them = self._index(country)
                self._fresh(channel)
                text = self._answer_order(channel, args, country, them)
        except Refused as exc:
            self._log(f"requests {self.tag}: {what} ({country}): {exc}")
            return Delivered("live", False, guard=True, text=f"{what} for {country}: {exc}")
        except NotNow as exc:
            if exc.later:
                self._log(f"requests {self.tag}: {what} ({country}) not carried: {exc}")
            else:
                self._once(str(exc))
            return Delivered("live", False, guard=exc.later,
                             text=f"{what} for {country} not carried: {exc}. The game's AI still "
                                  "answers this request on its own reasons")
        except Exception as exc:  # noqa: BLE001 - said, and nothing else carries it
            self._log(f"requests {self.tag}: {what} failed: {type(exc).__name__}: {exc}")
            return Delivered("live", False, text=f"{what} for {country} not carried: "
                                                 f"{type(exc).__name__}: {exc}")
        self._log(f"requests {self.tag}: {what} ({country}): {text}")
        return Delivered("live", True, text=f"{what} for {country}: {text}")

    def _answer_order(self, channel, args: dict, country: str, them: int) -> str:
        if not args.get("request"):
            raise Refused("requests are not held for you in this game: answer a kind of request, "
                          "not one by its id")
        return self._answer(channel, args["answer"], args["request"], country, them)

    def _answer(self, channel, answer: str, request: str, country: str, them: int) -> str:
        if answer == "stop":
            self._clear(channel, request)
            return "your country's automatic answer is off; the game's AI answers"
        offer = person_requests.COUNTER.get(request) if answer == "accept" else None
        if offer and not self.unproven and cmdchannel.action_status(
                offer, ACTION, layouts=self.layouts) != "confirmed":
            offer = None                            # its layout may not be posted: the automatic yes
        if offer:
            self._clear(channel, request)           # a standing no would contradict the yes
            self._carry(channel, ACTION, action=offer, actor=self._index(self.tag), target=them)
            return f"your proposal ({offer}) was sent to {country} now; it holds once they accept it"
        accept, before = answer == "accept", self.standing.get(request)
        # noted before it is posted: a post whose answer is lost may stand all the same, and is
        # taken back like any other
        self.standing[request] = {"answer": answer, "country": country,
                                  **({"months": person_requests.ACCEPT_MONTHS} if accept else {})}
        self._write()
        try:
            self._respond(channel, person_requests.RESPONSES[request], accept)
        except Refused:
            self.standing.pop(request)
            if before is not None:
                self.standing[request] = before
            self._write()
            raise
        if accept:
            return (f"your country now says yes the moment {country}, or anyone, sends it; {country} "
                    "has to send the request")
        return f"your country now says no the moment {country}, or anyone, sends it"

    def retry(self) -> list[str]:
        with self._lock:
            return self._tick()

    def _tick(self) -> list[str]:
        """A monthly save: an acceptance that has stood its months is taken back, and a reset's
        clearing that had to wait is done."""
        done, self.unsettled = [], []
        for entry in self.standing.values():
            if "months" in entry:
                entry["months"] -= 1
        if self.standing:
            self._write()
        over = [k for k, v in self.standing.items() if v.get("months", 1) <= 0]
        if not over and not self.stale:
            return done
        try:
            channel = self._ready()
            self._fresh(channel)
            for request in [k for k in over if k in self.standing]:
                country = self.standing[request]["country"]
                self._clear(channel, request)
                done.append(f"the automatic yes to {request} (for {country}) has ended")
        except (Refused, NotNow) as exc:
            if over:                                # tried again at the next save
                self._log(f"requests {self.tag}: {', '.join(over)} not taken back yet: {exc}")
                self.unsettled = [("not taken back yet", f"{k}: {exc}") for k in over]
        return done

    def reset(self) -> None:
        with self._lock:
            if self.standing:
                self._log(f"requests {self.tag}: another timeline: the automatic answers set before "
                          f"({', '.join(self.standing)}) are dropped")
            self.standing, self.stale = {}, True
            self._write()


# --- focus and doctrines (#725) ---------------------------------------------------------------
#
# Both are carried by the command the game's own screen posts (CSetNationalFocusCommand, the
# focus window; CUnlockGrandDoctrineCommand / CUnlockSubDoctrineCommand, the officer corps
# screen). Their constructors take game objects, so the DLL finds them by name the way each
# command's Read slot does (cmdchannel ``"mode": "named"``). Read from the 1.20.2.1 executable
# and not yet posted: ``static``, posted only with ``unproven=True``.

FOCUS, GRAND, SUB = "CSetNationalFocusCommand", "CUnlockGrandDoctrineCommand", "CUnlockSubDoctrineCommand"
FOCUS_ORDER, DOCTRINE_ORDER = "pick_focus", "set_doctrine"
_FOCUS_TREE = re.compile(r'(?m)^\t\tfocus_tree="?([^"\r\n]+)"?')
_COUNTRIES = re.compile(r"(?m)^countries=\{")


class Refused(RuntimeError):
    """The order cannot be carried as the screen would carry it, and nothing was posted: the
    harness's own reading of the save says the screen would not offer it."""


def _country(text: str, tag: str) -> tuple[int, int] | None:
    head = _COUNTRIES.search(text)
    return save.find(text, tag.upper(), 1, head.end()) if head else None


@dataclass(frozen=True)
class FocusState:
    """One country's focuses as a save shows them: ``completed``, the running focus and the id
    of the focus tree it has now (``focus_tree``; None when the save does not name one)."""
    completed: tuple[str, ...]
    current: str | None
    tree: str | None


def focus_state(text: str, tag: str) -> FocusState | None:
    """``tag``'s :class:`FocusState` in a text save; None when the save has no such country."""
    own = _country(text, tag)
    if own is None:
        return None
    tree = _FOCUS_TREE.search(text, own[0], own[1])
    block = save.find(text, "focus", 2, own[0], own[1])
    if block is None:
        return FocusState((), None, tree.group(1) if tree else None)
    node = save.parse(text, block[0] + 1, block[1])
    completed = tuple(str(v) for v in save.every(node, "completed") if isinstance(v, str) and v)
    current = save.get(node, "current")
    return FocusState(completed, current if isinstance(current, str) and current else None,
                      tree.group(1) if tree else None)


def tree_focuses(index, tree: str | None) -> dict | None:
    """The focuses of the tree with id ``tree`` and every shared focus (a shared focus belongs to
    no tree: the engine's tree test passes it), from the playset index; None when the index does
    not know that tree."""
    if index is None or not tree:
        return None
    for t in getattr(index, "trees", ()) or ():
        if getattr(t, "id", None) == tree:
            return {**(getattr(index, "shared_focuses", None) or {}), **t.focuses}
    return None


def check_focus(fid: str, state: FocusState, focuses: dict | None) -> None:
    """What the focus window would refuse, read from the save, before anything is posted.
    Refused: completed, outside the country's tree, a prerequisite missing, closed by an
    exclusive. NotNow (later): a focus is running. The command's Execute drops a running focus,
    progress and all, before it starts the new one (0x75adb0), and the window offers no pick while
    one runs, so the route waits for the slot to free."""
    done = set(state.completed)
    if fid in done:
        raise Refused(f"{fid} is completed already")
    if state.current == fid:
        raise Refused(f"{fid} is running already")
    if state.current:
        raise NotNow(f"{state.current} is running: {fid} is started when the slot frees", later=True)
    if focuses is None:
        return                                  # the tree is not known: the engine's own test
    focus = focuses.get(fid)
    if focus is None:
        raise Refused(f"{fid} is not in the focus tree {state.tree} the country has now")
    for group in getattr(focus, "prerequisites", None) or []:
        if group and not set(group) & done:
            raise Refused(f"{fid} needs one of {', '.join(group)} completed first")
    closed = set(getattr(focus, "exclusive", None) or []) & done
    closed |= {f for f in done if fid in (getattr(focuses.get(f), "exclusive", None) or [])}
    if closed:
        raise Refused(f"{fid} is closed by {', '.join(sorted(closed))}")


class FocusRoute(_Route):
    """``route(order) -> Delivered`` for the decision desk's focus kind (decisions.routes_for). The
    mod's pick (the pick gate) is delivered first, as on the mod route; then, when the slot is
    free, the pick is posted as the focus window's own command, which starts it now at the
    engine's own checks. While a focus runs the pick is held (``standing``) and posted at the next
    :meth:`retry` that finds the slot free; the pick gate makes the AI start the same focus
    meanwhile, so whichever comes first starts it and the other finds it running."""

    kind = "focus"
    needed = (FOCUS, SAVE)

    def __init__(self, tag: str, mod: Callable, channel: Callable, autosave: Path,
                 indexes: Callable[[], dict[str, int]], *, index=None,
                 save_wait_s: float = SAVE_WAIT_S, **kw):
        super().__init__(tag, mod, channel, indexes, **kw)
        self.autosave, self.index, self.save_wait_s = Path(autosave), index, save_wait_s
        #: the focus picked and not yet started by command (None: nothing waits)
        self.standing: str | None = None

    _stamp = EventRoute._stamp
    _save = EventRoute._save

    def _start(self) -> str:
        """Post the standing pick. What happened, in words; NotNow when it cannot be posted now
        (with ``later`` when the cause passes), Refused when the window would not offer it."""
        fid = self.standing
        channel = self._ready()
        text = self._save(channel)
        with parsing(self.tag):
            state = focus_state(text, self.tag)
        if state is None:
            raise NotNow(f"the save has no country {self.tag}")
        if state.current == fid:
            self.standing = None
            return f"{fid} is running"
        try:
            check_focus(fid, state, tree_focuses(self.index, state.tree))
        except Refused:
            self.standing = None
            raise
        ack = self._post(channel, FOCUS, country=self._index(self.tag), focus=fid)
        if ack.refused:
            raise NotNow(f"not posted ({ack.refused})")
        self.standing = None
        if not ack.posted:
            raise Refused(f"the game's own check refused {fid}{cmdchannel.said(ack)}")
        return f"{fid} started by the focus window's command"

    def _attempt(self) -> tuple[str | None, bool]:
        """``(what happened, refused)``; (None, False) when nothing could be done now."""
        try:
            return self._start(), False
        except Refused as exc:
            return f"{exc}", True
        except NotNow as exc:
            if exc.later:
                self._log(f"focus {self.tag}: command route not used now: {exc}")
            else:
                self._once(str(exc))
            return None, False
        except Exception as exc:  # noqa: BLE001 - the pick gate's delivery stands
            self._log(f"focus {self.tag}: command route failed: {type(exc).__name__}: {exc}")
            return None, False

    def retry(self) -> list[str]:
        """The held pick, against the slot as it is now (the desk calls this monthly)."""
        self.unsettled = []
        if not self.standing:
            return []
        self._wait_until = float("-inf")
        what, refused = self._attempt()
        if what is None:
            return []
        self._log(f"focus {self.tag}: {what}")
        if refused:
            self.unsettled.append(("refused", f"focus by command: {what}"))
        return [what]

    def reset(self) -> None:
        self.standing = None
        self._said.clear()

    def __call__(self, order: dict):
        got = self.mod(order)
        if order.get("name") != FOCUS_ORDER:
            return got
        fid = str((order.get("arguments") or {}).get("focus") or "")
        if not fid:
            self.standing = None            # wait or release: nothing is to be started
            return got
        if not getattr(got, "ok", False) or getattr(got, "channel", None) not in ("live", "queued"):
            return got                      # the pick is not in the game: nothing to start
        self.standing = fid
        what, refused = self._attempt()
        if what is None:
            return got
        self._log(f"focus {self.tag}: {what}")
        if refused:
            return replace(got, ok=False, guard=True, text=f"{got.text}; not started by command: {what}")
        return replace(got, text=f"{got.text}; {what}")


@dataclass(frozen=True)
class DoctrineState:
    """One country's doctrines as a save shows them. ``folders``: folder -> (grand doctrine or
    None, the subdoctrine in each of its tracks or None); ``xp``: army, navy, air experience;
    ``reductions``: (folder, cost factor) of each cost reduction with uses left."""
    folders: dict
    xp: dict
    reductions: tuple


def doctrine_state(text: str, tag: str) -> DoctrineState | None:
    """``tag``'s :class:`DoctrineState` in a text save; None when the save has no doctrine record
    for it (the top-level ``doctrine={ countries={ { ... country="TAG" } } }``)."""
    top = save.find(text, "doctrine", 0)
    if top is None:
        return None
    countries = save.get(save.parse(text, top[0] + 1, top[1]), "countries")
    mine = None
    for _key, body in countries or []:
        if isinstance(body, list) and save.get(body, "country") == tag.upper():
            mine = body
            break
    if mine is None:
        return None
    folders = {}
    for _key, entry in save.get(mine, "folder") or []:
        if not isinstance(entry, list) or not save.get(entry, "folder"):
            continue
        grand = save.get(entry, "grand_doctrine")
        tracks = tuple((save.get(t, "sub_doctrine") or None) if isinstance(t, list) else None
                       for _k, t in (save.get(entry, "tracks") or []))
        folders[save.get(entry, "folder")] = (grand or None, tracks)
    reductions = []
    for _key, r in save.get(mine, "cost_reduction") or []:
        if isinstance(r, list) and save.num(save.get(r, "uses")) > 0:
            reductions.append((save.get(r, "folder") or "", save.num(save.get(r, "cost_factor"))))
    xp = {"army": 0.0, "navy": 0.0, "air": 0.0}
    own = _country(text, tag)
    status = save.find(text, "experience_status", 2, own[0], own[1]) if own else None
    if status is not None:
        node = save.parse(text, status[0] + 1, status[1])
        for kind in xp:
            xp[kind] = save.num(save.get(node, f"{kind}_experience"))
    return DoctrineState(folders, xp, tuple(reductions))


def doctrine_cost(base: float, folder: str, state: DoctrineState) -> int:
    """The experience the screen asks: the base cost times one plus the folder's cost reductions
    with uses left (their sum no lower than -1), rounded up (0x146fb60)."""
    total = sum(f for name, f in state.reductions if name == folder)
    return max(0, math.ceil(round(base * (1 + max(total, -1.0)), 6)))


def plan_doctrine(ident: str, known: dict, state: DoctrineState) -> tuple[str, dict]:
    """``(command, values)`` that takes ``ident`` as the officer corps screen would, or Refused
    with what the screen would show: not a doctrine, held already, too little experience, a
    subdoctrine with no held grand doctrine opening one of its tracks, one of its ``xor`` set
    held. A subdoctrine goes in the first of the grand doctrine's matching tracks that is empty,
    else the first matching one (the screen lets a held subdoctrine be replaced)."""
    d = known.get(ident)
    if d is None:
        raise Refused(f"{ident} is not a doctrine of this playset")
    held = {s for _g, subs in state.folders.values() for s in subs if s}
    held |= {g for g, _subs in state.folders.values() if g}
    if ident in held:
        raise Refused(f"{ident} is held already")
    if d["kind"] == "grand":
        folder, values, name = d.get("folder") or "", {"doctrine": ident}, GRAND
        if not folder:
            raise Refused(f"{ident} names no folder")
    else:
        mine = set(d.get("tracks") or ())
        found = None
        for folder, (grand, subs) in state.folders.items():
            g = known.get(grand or "")
            if g and mine & set(g.get("tracks") or ()):
                found = folder, grand, g, subs
                break
        if found is None:
            raise Refused(f"{ident} needs a grand doctrine that opens one of its tracks "
                          f"({', '.join(sorted(mine)) or 'none named'}) and none is held")
        folder, grand, g, subs = found
        clash = sorted(set(d.get("xor") or ()) & held)
        if clash:
            raise Refused(f"{ident} cannot be taken with {', '.join(clash)}")
        slots = [i for i, t in enumerate(g.get("tracks") or ()) if t in mine]
        empty = [i for i in slots if i >= len(subs) or not subs[i]]
        track = (empty or slots)[0]
        values, name = {"doctrine": ident, "folder": folder, "track": track}, SUB
    cost = doctrine_cost(float(d["cost"]), folder, state)
    have = state.xp.get(d["xp"], 0.0)
    if have + 1e-6 < cost:
        raise Refused(f"{ident} costs {cost} {d['xp']} experience and {have:g} is held")
    return name, values


class DoctrineRoute(_Route):
    """``route(order, rule) -> Delivered`` for ``set_doctrine`` (baked.Delivery.command_routes).
    Unlike the other routes the mod's order is not delivered as well: it takes the doctrine and
    charges the experience itself, so both would take it twice. The command goes alone; the mod's
    order is the fallback when the command cannot be posted (the layout not confirmed, the DLL
    not in the game, the save not read), never after the command was sent."""

    kind = "doctrines"
    needed = (GRAND, SUB, SAVE)

    def __init__(self, tag: str, mod: Callable, channel: Callable, autosave: Path,
                 indexes: Callable[[], dict[str, int]], known: Callable[[], dict], *,
                 save_wait_s: float = SAVE_WAIT_S, **kw):
        super().__init__(tag, mod, channel, indexes, **kw)
        self.autosave, self.known, self.save_wait_s = Path(autosave), known, save_wait_s

    _stamp = EventRoute._stamp
    _save = EventRoute._save

    def __call__(self, order: dict, rule: str | None = None):
        from .baked import Delivered

        if order.get("name") != DOCTRINE_ORDER:
            return self.mod(order, rule)
        ident = str((order.get("arguments") or {}).get("doctrine") or "")
        try:
            channel = self._ready()
            text = self._save(channel)
            with parsing(self.tag):
                state = doctrine_state(text, self.tag)
            if state is None:
                raise NotNow(f"the save has no doctrine record for {self.tag}")
            name, values = plan_doctrine(ident, self.known() or {}, state)
            recipe = cmdchannel.recipe_for(name, layouts=self.layouts, allow_static=self.unproven,
                                           country=self._index(self.tag), **values)
        except Refused as exc:
            self._log(f"doctrines {self.tag}: {exc}; nothing posted")
            return Delivered("live", False, text=f"{DOCTRINE_ORDER} {ident} refused: {exc}")
        except NotNow as exc:
            if exc.later:
                self._log(f"doctrines {self.tag}: command route not used: {exc}")
            else:
                self._once(str(exc))
            return self.mod(order, rule)
        except Exception as exc:  # noqa: BLE001 - nothing was sent: the mod's order carries it
            self._log(f"doctrines {self.tag}: command route failed: {type(exc).__name__}: {exc}")
            return self.mod(order, rule)
        try:
            ack = channel.post_wait(recipe, self.ack_s)
        except (cmdchannel.NotReady, OSError) as exc:          # not sent: the mod's order
            self._log(f"doctrines {self.tag}: not sent ({type(exc).__name__}: {exc})")
            return self.mod(order, rule)
        if ack is None:
            # sent and not answered: it may still run, so the mod's order is not sent as well
            self._log(f"doctrines {self.tag}: {ident} sent, no answer from the command DLL")
            return Delivered("live", False, pending=True,
                             text=f"{DOCTRINE_ORDER} {ident}: sent by command, not answered yet")
        if ack.refused:
            # the DLL built nothing (a name it could not find, not the main thread): not taken
            self._log(f"doctrines {self.tag}: {ident} not posted ({ack.refused})")
            return self.mod(order, rule)
        if not ack.posted:
            self._log(f"doctrines {self.tag}: the game's own check refused {ident}")
            return Delivered("live", False, guard=True,
                             text=f"{DOCTRINE_ORDER} {ident} refused by the game's own check"
                                  f"{cmdchannel.said(ack)}")
        where = f" (track {values['track']} of {values['folder']})" if "track" in values else ""
        self._log(f"doctrines {self.tag}: {ident}{where} posted as the officer corps screen's command")
        return Delivered("live", True, text=f"{DOCTRINE_ORDER} {ident}{where}: taken by the officer "
                                             "corps screen's command, its experience charged")


# --- raids (#1023) ----------------------------------------------------------------------------

RAID_CREATE, RAID_LAUNCH, RAID_CANCEL = "CCreateRaidCommand", "CExecuteRaidCommand", "CCancelRaidCommand"
#: #1290: the risk dial and the auto-launch toggle of a planned raid
RAID_RISK, RAID_AUTO = "CSetRaidRiskLevelCommand", "CSetRaidAutoComplete"
#: #1469: the threshold an auto-launch waits for, posted before the toggle is turned on
RAID_AUTO_OPTION = "CSetRaidAutoLaunchOption"
RAID_ORDERS = ("plan_raid", "launch_raid", "cancel_raid", "set_raid_risk", "set_raid_auto_launch")
#: order -> the layout it posts, for the orders whose layout is not one of RaidRoute.needed
RAID_SETTERS = {"set_raid_risk": RAID_RISK, "set_raid_auto_launch": RAID_AUTO}


def odds_text(got) -> str:
    """#1247: the chances a launch was given at, in a line, or why they are not known."""
    if not isinstance(got, dict):
        return f"its chances were {got}" if got else ""
    c = {k: round(v * 100) for k, v in got["chances"].items()}
    return (f"launched at the game's own odds read just before: critical success {c['critical_success']}%"
            f", success {c['success']}%, limited success {c['limited_success']}%, failure "
            f"{c['failure']}%")


def _reach_note(args: dict, values: dict) -> str:
    """#1251: plan_raid's word on reach, with the source and target it planned for."""
    from . import projects_raids, raid_plan

    where = []
    if values.get("source_province"):
        where.append(f"source {values.get('source', 'base')} at province {values['source_province']}")
    target = raid_plan._target_text(args)                     # noqa: SLF001 - same module family
    if target and target != "?":
        where.append(f"target {target}")
    return projects_raids.REACH_NOTE + (f" ({', '.join(where)})" if where else "")


def reach_refusal(got: dict) -> str:
    """#1256: why a plan out of reach is refused, with the game's numbers."""
    limit = (f"max_distance {got['max_distance']}" if got["verdict"] == "max_distance"
             else f"the unit's range {got['unit_range']}" if got["verdict"] == "range" else "")
    nums = f" (path {got['length']} against {limit}, in the game's distance units)" if limit else ""
    return (f"out of reach: {got['why']}{nums}, read from the game; the raids screen would not "
            "offer this target to this unit from this source")


def reach_text(got, args: dict, values: dict) -> str:
    """#1256: plan_raid's word on reach: in reach with the numbers when the game said so, else the
    not-checked note (#1251) with why."""
    if isinstance(got, dict) and got.get("in_reach"):
        cap = got["unit_range"] if got["unit_range"] is not None else got["max_distance"]
        return (f"in reach, read from the game: path {got['length']}"
                + (f" within {cap}" if cap is not None else "") + " (the game's distance units)")
    why = got.get("why") if isinstance(got, dict) else got
    return _reach_note(args, values) + (f"; the reach query said: {why}" if why else "")


#: tag -> RaidRoute.keep_hold, for the countries whose raid AI the DLL holds (#1120); the
#: responder calls it on every tick (cli._command_routes registers it).
RAID_HOLDS: dict[str, Callable[[], str]] = {}
#: #1502: tag -> its raid route's read of the newest save for the raids on it (RaidRoute.read_saves);
#: the responder runs it on its one raidwarn side thread (a save decode takes seconds)
RAID_WARNS: dict[str, Callable] = {}
#: #1502 W1b: tag -> its raid route's daily read from the game (RaidRoute.sweep): a post, a wait and
#: a line to parse, run by the responder's raidsweep thread on its own clock, not by the tick,
#: which a plan job holds for minutes (W1b: SPR went days 7.10 to 7.12 without a read)
RAID_SWEEPS: dict[str, Callable] = {}
#: tag -> the keeper of that country's AI filter list (:class:`_Filter`): the AirNavyRoute whose
#: claimed fleets and wings it holds (#1275), else the RequestRoute alone (#1294). The responder
#: renews the list (keep_filter) and releases it at close.
AI_FILTERS: dict[str, _Filter] = {}
#: tag -> RequestRoute, for the countries that answer requests themselves (#1294, #1329).
REQUEST_HOLDS: dict[str, RequestRoute] = {}


class RaidRoute(_Route):
    """``route(order, rule) -> Delivered`` for ``plan_raid``, ``launch_raid`` and ``cancel_raid``
    (baked.Delivery.command_routes). No effect creates, launches or cancels a raid, so there is
    no mod route to fall back to: the order is posted as the raids screen's own command or not
    at all, with the reason. Each order reads a save asked for now (raid_plan.world) and is
    refused there when the screen would not offer it (raid_plan.plan, launch, cancel); the
    engine's own check decides the rest. After a post the route asks for another save and
    returns the raid's phase as that save shows it."""

    kind = "raids"
    needed = (RAID_CREATE, RAID_LAUNCH, RAID_CANCEL, SAVE)

    def __init__(self, tag: str, mod: Callable, channel: Callable, autosave: Path,
                 indexes: Callable[[], dict[str, int]], index, *,
                 save_wait_s: float = SAVE_WAIT_S, **kw):
        super().__init__(tag, mod, channel, indexes, **kw)
        self.autosave, self.index, self.save_wait_s = Path(autosave), index, save_wait_s

    _stamp = EventRoute._stamp
    _save = EventRoute._save

    def _types(self) -> dict:
        from . import projects_raids
        from . import savescan as S

        if self.index is None:
            return {}
        types, _cats = S.cached(self.index, "raids", projects_raids._raid_defs)
        return {k: {**d, "for_me": projects_raids._for_me(d, self.tag)} for k, d in types.items()}

    def _air(self) -> dict:
        from . import raid_plan
        from . import savescan as S

        return S.cached(self.index, "raid_air_units", raid_plan.air_units) if self.index is not None else {}

    def offers(self, kind: str) -> bool:
        """#1248, #1290: a setter is offered only when its own layout can post as well."""
        if kind in RAID_SETTERS:
            return (self.usable() and self._usable(RAID_SETTERS[kind])
                    and (kind != "set_raid_auto_launch" or self._usable(RAID_AUTO_OPTION)))
        return self.usable()

    def __call__(self, order: dict, rule: str | None = None):
        from . import raid_plan
        from .baked import Delivered

        name = str(order.get("name") or "")
        if name not in RAID_ORDERS:
            return self.mod(order, rule)
        args = dict(order.get("arguments") or {})
        try:
            channel = self._ready()
            text = self._save(channel)
            with parsing(self.tag):
                world = raid_plan.world(text, self.tag)
            known = {r.id for r in world.raids if r.tag == self.tag}
            note = ""
            if name == "plan_raid":
                types = self._types()
                values = raid_plan.plan(args, world, types, self.index, self._air(), self._index)
                victim = values.pop("victim", "")
                note = raid_plan.launch_note(types.get(str(args.get("type") or ""), {}), victim, world)
                reach = self.reach_plan(values)
                if isinstance(reach, dict) and reach.get("in_reach") is False:
                    raise raid_plan.Refused(reach_refusal(reach))
                note = "; ".join(x for x in (note, reach_text(reach, args, values)) if x)
                command, what = RAID_CREATE, (f"a {args.get('type')} raid on "
                                              f"{raid_plan._target_text(args)}"
                                              + (f" ({victim})" if victim else ""))
                recipe = cmdchannel.recipe_for(command, layouts=self.layouts, allow_static=self.unproven,
                                               country=self._index(self.tag), **values)
                raid = None
            elif name in RAID_SETTERS:
                if name == "set_raid_risk":
                    raid, value = raid_plan.set_risk(args, world)
                    field, said = "risk_level", f"risk {raid_plan.RISK_LEVELS[value]}"
                else:
                    raid, value, option = raid_plan.set_auto_launch(args, world)
                    field = "auto_complete"
                    said = (f"auto-launch on, when its success chance is above "
                            f"{option * raid_plan.AUTO_STEP}%" if value else "auto-launch off")
                    if value:
                        # #1469: the threshold first, as the screen's list sets it; the toggle
                        # below turns auto-launch on
                        first = cmdchannel.recipe_for(RAID_AUTO_OPTION, layouts=self.layouts,
                                                      allow_static=self.unproven,
                                                      raid_type=raid_plan.RAID_TYPE,
                                                      raid_id=raid.id, auto_launch=option)
                        pre = self._post_first(channel, first, name, raid)
                        if pre is not None:
                            return pre
                command = RAID_SETTERS[name]
                what = f"raid {raid.id} ({raid.type} on {raid.target}) to {said}"
                recipe = cmdchannel.recipe_for(command, layouts=self.layouts, allow_static=self.unproven,
                                               raid_type=raid_plan.RAID_TYPE, raid_id=raid.id,
                                               **{field: value})
            else:
                raid = (raid_plan.launch(args, world, self._types(), self.index) if name == "launch_raid"
                        else raid_plan.cancel(args, world))
                command = RAID_LAUNCH if name == "launch_raid" else RAID_CANCEL
                what = f"raid {raid.id} ({raid.type} on {raid.target})"
                if name == "launch_raid":
                    try:
                        note = odds_text(self.odds(raid.id))
                    except Exception as exc:  # noqa: BLE001 - the odds never stop a launch
                        note = f"its chances could not be read ({type(exc).__name__}: {exc})"
                recipe = cmdchannel.recipe_for(command, layouts=self.layouts, allow_static=self.unproven,
                                               raid_type=raid_plan.RAID_TYPE, raid_id=raid.id)
        except raid_plan.Refused as exc:
            self._log(f"raids {self.tag}: {name} refused: {exc}; nothing posted")
            reach = (f". Note: {_reach_note(args, {})}"
                     if name == "plan_raid" and not str(exc).startswith("out of reach") else "")
            return Delivered("live", False, text=f"{name} refused: {exc}{reach}")
        except NotNow as exc:
            if exc.later:
                self._log(f"raids {self.tag}: {name} not posted: {exc}")
            else:
                self._once(str(exc))
            return Delivered("live", False, guard=exc.later,
                             text=f"{name} not posted: {exc} (no effect carries a raid, so there is "
                                  "no other route)")
        except Exception as exc:  # noqa: BLE001 - nothing was sent
            self._log(f"raids {self.tag}: {name} failed: {type(exc).__name__}: {exc}")
            return Delivered("live", False, text=f"{name} not posted: {type(exc).__name__}: {exc}")
        try:
            ack = channel.post_wait(recipe, self.ack_s)
        except (cmdchannel.NotReady, OSError) as exc:
            self._log(f"raids {self.tag}: {name} not sent ({type(exc).__name__}: {exc})")
            return Delivered("live", False, guard=True, text=f"{name} not sent: {exc}")
        if ack is None or isinstance(ack, cmdchannel.Pending):
            self._log(f"raids {self.tag}: {name} {what} sent, no answer from the command DLL")
            return Delivered("live", False, pending=True,
                             text=f"{name} {what}: sent by command, not answered yet")
        if ack.refused:
            self._log(f"raids {self.tag}: {name} {what} not posted ({ack.refused})")
            return Delivered("live", False, text=f"{name} {what} not posted: {ack.refused}")
        if not ack.posted:
            self._log(f"raids {self.tag}: the game's own check refused {name} {what}")
            return Delivered("live", False, guard=True,
                             text=f"{name} {what} refused by the game's own check"
                                  f"{cmdchannel.said(ack)}")
        after = self._after(channel, name, raid, known) + (f". Note: {note}" if note else "")
        self._log(f"raids {self.tag}: {name} {what} posted as the raids screen's command; {after}")
        return Delivered("live", True, text=f"{name} {what}: posted as the raids screen's own "
                                            f"command; {after}")

    def _post_first(self, channel, recipe, name: str, raid):
        """#1469: post a command that must land before the order's own; a Delivered saying why
        not when it did not, else None."""
        from .baked import Delivered
        try:
            ack = channel.post_wait(recipe, self.ack_s)
        except (cmdchannel.NotReady, OSError) as exc:
            return Delivered("live", False, guard=True, text=f"{name} not sent: {exc}")
        if ack is None or isinstance(ack, cmdchannel.Pending):
            return Delivered("live", False, pending=True,
                             text=f"{name} raid {raid.id}: the threshold was sent, not answered yet; "
                                  "auto-launch was not turned on")
        if ack.refused or not ack.posted:
            why = ack.refused or f"the game's own check refused it{cmdchannel.said(ack)}"
            return Delivered("live", False, text=f"{name} raid {raid.id}: the threshold was not "
                                                 f"posted ({why}); auto-launch was not turned on")
        return None

    def _read(self, make, parse):
        """One read-only DLL query (#1247, #1256): ``make()`` the recipe, ``parse(line)`` the
        answer; a string saying why there is none."""
        try:
            recipe = make()
        except (ValueError, KeyError) as exc:
            return f"not available: {exc}"
        channel = self.channel()
        if channel is None:
            return "not available: the command DLL is not in the game"
        try:
            ack = channel.post_wait(recipe, self.ack_s)
        except (cmdchannel.NotReady, OSError) as exc:
            return f"not available: {exc}"
        if ack is None or isinstance(ack, cmdchannel.Pending):
            return "not available: no answer from the command DLL yet"
        if ack.refused:
            return f"not available: {ack.refused}"
        got = parse(ack.line)
        return got if got else f"not available: the DLL's answer could not be read ({ack.line})"

    def reach(self, raid_id: int):
        """#1256: whether one of this country's raids is in reach, read from the game through the
        command DLL (cmdchannel.raid_reach_ack), or a string saying why not."""
        return self._read(lambda: cmdchannel.raid_reach(int(raid_id), layouts=self.layouts,
                                                        allow_static=self.unproven),
                          cmdchannel.raid_reach_ack)

    def reach_plan(self, values: dict):
        """#1256: whether a plan is in reach before it is posted: the raid recipe's own values."""
        def make():
            return cmdchannel.raid_reach_plan(layouts=self.layouts, allow_static=self.unproven,
                                              country=self._index(self.tag), **values)
        try:
            return self._read(make, cmdchannel.raid_reach_ack)
        except Exception as exc:  # noqa: BLE001 - a failed read is "not checked", never a refusal
            return f"not available: {type(exc).__name__}: {exc}"

    def odds(self, raid_id: int):
        """#1247: the raids screen's chances for one of this country's raids, read from the game
        through the command DLL (cmdchannel.raid_odds_ack), or a string saying why not."""
        try:
            recipe = cmdchannel.raid_odds(int(raid_id), layouts=self.layouts,
                                          allow_static=self.unproven)
        except (ValueError, KeyError) as exc:
            return f"not available: {exc}"
        channel = self.channel()
        if channel is None:
            return "not available: the command DLL is not in the game"
        try:
            ack = channel.post_wait(recipe, self.ack_s)
        except (cmdchannel.NotReady, OSError) as exc:
            return f"not available: {exc}"
        if ack is None or isinstance(ack, cmdchannel.Pending):
            return "not available: no answer from the command DLL yet"
        if ack.refused:
            return f"not available: {ack.refused}"
        got = cmdchannel.raid_odds_ack(ack.line)
        return got if got else f"not available: the DLL's answer could not be read ({ack.line})"

    #: The raid AI hold's lease (#1120): the DLL lets the country go by itself this long after the
    #: last renewal, and the responder renews it every HOLD_RENEW_S.
    HOLD_LEASE_S, HOLD_RENEW_S = 180, 60

    #: #1502: the ids read below the highest a save has shown, and the window the DLL reads
    WARN_WINDOW = 256

    def _why_not(self, why: str, lane: str = "game") -> str:
        """#1502 W1: a reason for not reading, for the log once, and again when it changes
        ('' when it is the same as the last one). One memory per read (``lane``): the save read
        and the game's run on different threads."""
        said = self.__dict__.setdefault("_warn_whys", {})
        if why == said.get(lane):
            return ""
        said[lane] = why
        return why

    def _skipped(self, newest, date: str | None) -> str:
        """#1566: why the newest file of the folder is not read as this game's newest save, for
        the log once per file ('' after the first time)."""
        from . import world

        told = self.__dict__.setdefault("_skips_told", set())
        key = str(newest)
        if key in told:
            return ""
        told.add(key)
        day = world.save_day(newest)
        campaign = world.CAMPAIGN
        try:
            mtime = newest.stat().st_mtime
        except OSError:
            mtime = None
        if campaign is not None and (mtime is None or mtime < campaign.started):
            why = "it was written before this session and is not the save this game was loaded from"
        elif date and day:
            why = f"it is of {day} and the game is at {date}"
        else:
            why = "it does not fit this game"
        return f"incoming raids: the save {newest.name} is not read: {why}"

    def _saved(self, date: str | None = None) -> tuple[list, str]:
        """#1502 W1: the raids on us from the newest save on disk, once per save, compared with
        the last one read here (projects_raids.feed_save), not with the tree's builds. #1566:
        the newest save of this session and this game (world.newest_save: the game's date, the
        session, the save it was loaded from), never a leftover of another game."""
        from . import fresh_save, heavy, projects_raids, world
        from .adapters import savegame as sg

        folder = self.autosave.parent
        path = world.newest_save(folder, date)
        newest = fresh_save.newest_save(folder)
        skip = ""
        if newest is not None and newest != path and not newest.stem.endswith("_temp"):
            skip = self._skipped(newest, date)
        if path is None or path.stem.endswith("_temp"):
            return [], skip
        try:
            mark = (str(path), path.stat().st_mtime_ns)
        except OSError:
            return [], skip
        if mark == getattr(self, "_fed_mark", None):
            return [], skip
        from .prodcmd import whole

        # #1553: a heavy job like the others, and the text every reader of this save shares
        with heavy.turn(f"{self.tag}'s raid warning's read of a save"):
            try:
                # shared: never in the way of the game renaming or removing it (#1467)
                text = sg.loose_text(path)
            except OSError as exc:
                return [], self._why_not(f"incoming raids: the save {path.name} not read: {exc}",
                                        "save")
            if not text.startswith("HOI4txt") or not whole(text):
                return [], self._why_not(
                    f"incoming raids: the save {path.name} is not a whole text save", "save")
            self._fed_mark = mark
            out = projects_raids.feed_save(text, self.tag, self.index)
            read = (f"incoming raids from the save {path.name} "
                    f"({projects_raids.save_date(text)}): {len(out)} new")
            return out, "; ".join(n for n in (skip, read) if n)

    def read_saves(self, date: str | None = None) -> tuple[list, str]:
        """#1502: the save half of :meth:`warn`: the newest save of this game on disk, once
        (``date``, the game's date, picks it: #1566). Never raises."""
        try:
            return self._saved(date)
        except Exception as exc:  # noqa: BLE001 - a bad save must never stop the reads
            return [], self._why_not(f"incoming raids: the save read failed: "
                                     f"{type(exc).__name__}: {exc}", "save")

    def warn(self, date: str | None) -> tuple[list, str]:
        """#1502: both reads, the save's then the game's (:meth:`read_saves`, :meth:`sweep`)."""
        got, note = self.read_saves(date)
        more, more_note = self.sweep(date)
        return got + more, "; ".join(n for n in (note, more_note) if n)

    def sweep(self, date: str | None, now: Callable | None = None) -> tuple[list, str]:
        """#1502: the game's "Incoming Raids Detected" alert, and the hit that follows, read from
        the game itself once a game day (cmdchannel.raid_sweep: the raids aimed at this country
        that its intelligence has detected, and no other; the window comes from the game, so no
        save is needed). ``(alerts, note)``: each raid said once by whichever read first shows it
        (projects_raids.DETECT_SAID, ENDED_SAID); ``note`` for the log: what was read, and every
        reason for not reading, once and again when it changes (W1: a silent skip hid the whole
        failure). A post, a wait and one line to parse: the responder's raidsweep thread runs it."""
        from . import projects_raids

        out, notes = [], []
        day = (date or "")[:10]
        if not day:
            why = self._why_not("incoming raids not read from the game: no game date yet")
            return out, "; ".join(notes + ([why] if why else []))
        again = day == getattr(self, "_warned_day", None)
        if again and not getattr(self, "_launched_on_us", None):
            return out, "; ".join(notes)
        # #1569: while a raid on us is under way the game is read at every beat, not once a day:
        # a person sees the raid's end the moment it comes, and the daily read told SOV of 491
        # and 498 a day late in U1459T (each ended after that day's read)
        try:
            recipe = cmdchannel.raid_sweep(0, self.WARN_WINDOW, self._index(self.tag),
                                           layouts=self.layouts, allow_static=self.unproven)
        except (ValueError, KeyError) as exc:
            why = self._why_not(f"incoming raids not read from the game: {exc}")
            return out, "; ".join(notes + ([why] if why else []))
        channel = self.channel()
        if channel is None:
            why = self._why_not("incoming raids not read from the game: the command DLL is not in "
                                "the game")
            return out, "; ".join(notes + ([why] if why else []))
        posting = time.monotonic()
        try:
            ack = channel.post_wait(recipe, self.ack_s)
        except (cmdchannel.NotReady, OSError) as exc:
            why = self._why_not(f"incoming raids not read from the game: {exc}")
            return out, "; ".join(notes + ([why] if why else []))
        if ack is None or isinstance(ack, cmdchannel.Pending) or getattr(ack, "refused", None):
            why = self._why_not("incoming raids not read from the game: "
                                + (getattr(ack, "refused", None) or "no answer"))
            return out, "; ".join(notes + ([why] if why else []))
        self.post_s = time.monotonic() - posting     # #1610: the post and its answer
        found = cmdchannel.raid_sweep_ack(ack.line)
        if found is None:
            why = self._why_not("incoming raids not read from the game: an answer the harness "
                                "cannot read")
            return out, "; ".join(notes + ([why] if why else []))
        self.__dict__.setdefault("_warn_whys", {}).pop("game", None)
        turned = self._day_after_answer(day, now)
        if turned:
            # #1616: the game answers with what it holds when it answers, and the day can turn
            # while the post waits (seconds under load): the answer is the later day's, so it is
            # dated by the game's date after it, never before (a raid that ended on the new day
            # was told as ended the day before)
            notes.append(f"incoming raids: the game day turned from {day} to {turned} while the "
                         "read waited for its answer: dated " + turned)
            day, again = turned, False
        self._warned_day = day               # a failed read is tried again on the next beat
        tags = {v: k for k, v in (self.indexes() or {}).items()}
        saved = len(out)
        out += self._hits(found, tags, day)
        for r in found:
            key = (self.tag, str(r["raid"]))
            if key in projects_raids.DETECT_SAID:
                continue
            projects_raids.DETECT_SAID.add(key)
            where = (f"province {r['province']}" if r["province"]
                     else f"state {r['state']}" if r["state"] else "?")
            out.append(projects_raids.incoming_alert(
                self.tag, str(r["raid"]), tags.get(r["by"], "an enemy"), r["type"], where,
                r["phase"], day))
        if again and len(out) == saved:
            return out, "; ".join(notes)        # a read again within the day: logged when news
        cost = getattr(ack, "line", "").split("|us=")[-1].split("|")[0]
        answer = ",".join(f"{r['raid']}:{r['phase']}" for r in found) or "none"
        notes.append(f"incoming raids read for {day}: {len(found)} detected on us, "
                     f"{len(out) - saved} new, answer {answer} "
                     f"({cost} us)")
        return out, "; ".join(notes)

    @staticmethod
    def _day_after_answer(day: str, now: Callable | None) -> str | None:
        """#1616: the game's date once the answer is in, when it is later than ``day`` (the date
        read before the post); None when it is the same day, unknown or unreadable."""
        from .game_calendar import days_between

        if now is None:
            return None
        try:
            later = (now() or "")[:10]
            return later if later and days_between(day, later) > 0 else None
        except Exception:  # noqa: BLE001 - a bad date read keeps the date read before the post
            return None

    def _hits(self, found: list[dict], tags: dict, day: str) -> list:
        """#1502 W1b: a launched raid on us has ended, told on the day: one the last read showed
        under way (IN_PROGRESS) that this one no longer shows. The game drops a raid from the
        live ones when it ends; whether it hit, failed or was stopped is not in the answer, so
        the alert says only that it ended and that the result follows (the save's got_raided, or
        the bombing itself). Said once per raid (projects_raids.ENDED_SAID). W1b: from the saves
        alone the end came 6 and 7 days late."""
        from . import projects_raids

        out, was = [], getattr(self, "_launched_on_us", {})
        now = {r["raid"] for r in found}
        for rid, r in sorted(was.items()):
            key = (self.tag, str(rid))
            if rid in now or key in projects_raids.ENDED_SAID:
                continue
            projects_raids.ENDED_SAID.add(key)
            where = (f"province {r['province']}" if r["province"]
                     else f"state {r['state']}" if r["state"] else "?")
            out.append(projects_raids.Alert(
                "raid_ended", 2, self.tag,
                f"enemy raid ended: {tags.get(r['by'], 'an enemy')}'s {r['type']} raid {rid} on "
                f"{where} is no longer under way; whether it hit is not known yet, the result "
                "follows (raids view)", day, f"{self.tag}:raid_ended:{rid}"))
        self._launched_on_us = {r["raid"]: r for r in found if r["phase"] == "IN_PROGRESS"}
        return out

    def keep_hold(self) -> str:
        """Renew the raid AI hold for this country (cmdchannel.call_hold), at most every
        HOLD_RENEW_S. Only for a route whose raids go by command with static layouts allowed
        (raids-unproven) while the hold itself is static. What happened, '' when nothing was due."""
        from . import projects_raids

        now = self._clock()
        if now < getattr(self, "_held_at", float("-inf")) + self.HOLD_RENEW_S:
            return ""
        self._held_at = now
        try:
            recipe = cmdchannel.call_hold("raids", self._index(self.tag), self.HOLD_LEASE_S,
                                          layouts=self.layouts, allow_static=self.unproven)
        except (ValueError, KeyError) as exc:
            projects_raids.HELD.discard(self.tag)
            return f"raid AI hold not posted: {exc}"
        channel = self.channel()
        if channel is None:
            projects_raids.HELD.discard(self.tag)
            return "raid AI hold not posted: the command DLL is not in the game"
        try:
            ack = channel.post_wait(recipe, self.ack_s)
        except (cmdchannel.NotReady, OSError) as exc:
            projects_raids.HELD.discard(self.tag)
            return f"raid AI hold not sent: {exc}"
        if ack is None or isinstance(ack, cmdchannel.Pending):
            return "raid AI hold sent, no answer from the command DLL yet"
        got = cmdchannel.call_hold_ack(ack.line) if not ack.refused else None
        if not got or not got["held"]:
            projects_raids.HELD.discard(self.tag)
            return f"raid AI hold refused: {ack.refused or ack.line}"
        self.last_hold = got                    # the DLL's counters, for the rig probe (#1213)
        fresh = self.tag not in projects_raids.HELD
        projects_raids.HELD.add(self.tag)
        return (f"raid AI held ({got['skipped']} daily runs skipped so far)" if fresh else "")

    def _after(self, channel, name: str, raid, known: set[int]) -> str:
        """What the next save shows: the new raid (plan) or the raid's phase (launch, cancel)."""
        from . import raid_plan

        try:
            text = self._save(channel)
            with parsing(self.tag):
                world = raid_plan.world(text, self.tag)
        except Exception as exc:  # noqa: BLE001 - posted all the same
            return f"the save after it could not be read ({exc})"
        mine = [r for r in world.raids if r.tag == self.tag]
        if raid is None:
            new = [r for r in mine if r.id not in known]
            if not new:
                return "the next save shows no new raid of yours (the game may have dropped it)"
            r = new[-1]
            return f"the next save shows raid {r.id} ({r.type} on {r.target}) {r.phase.lower()}"
        now = next((r for r in mine if r.id == raid.id), None)
        if now is None:
            return f"raid {raid.id} is gone from the next save"
        return (f"the next save shows raid {raid.id} {now.phase.lower()}"
                + (f", {now.outcome.lower()}" if now.outcome else ""))


AIRNAVY_ORDERS = ("wing_order", "fleet_order")


def _taken_part(plan, parts: list[dict], ack) -> tuple:
    """#1585: the plan narrowed to the units of the posts the game took, and the words for the
    rest (the refused part's units, with the game's answer)."""

    key = next((k for k in ("wing_id", "tf_id") if isinstance(plan.values.get(k), list)), None)
    if key is None:
        return plan, ""
    taken = [i for part in parts for i in part.get(key) or ()]
    rest = [i for i in plan.values[key] if i not in taken]
    values = dict(plan.values)
    for k in ("wing_type", "wing_id", "tf_type", "tf_id"):
        if isinstance(values.get(k), list):
            values[k] = [v for i, v in zip(plan.values[key], plan.values[k], strict=False)
                         if i in taken]
    ids = tuple(i for i in plan.ids if i in taken) if plan.ids else ()
    kind = "wing" if key == "wing_id" else "task force"
    why = getattr(ack, "refused", "") or ("the game's own check refused it" + cmdchannel.said(ack))
    what = re.sub(r"\[[0-9, ]+\]", str(list(ids or taken)), plan.what, count=1)
    return (replace(plan, values=values, ids=ids, what=what),
            f"not posted for {kind}(s) {rest}: {why}; the part above went in, and stands")


#: #1585: per thread, the values of each post the game took since an LLM's order began: when it
#: went in parts and a later part was refused, the parts before it stand and are said.
_PARTS = threading.local()


def _halves(values: dict) -> list[dict] | None:
    """A unit order's values split in two (its unit lists halved, every other field kept), or
    None when it names fewer than two units (U1573A)."""
    lists = [k for k in ("wing_type", "wing_id", "tf_type", "tf_id")
             if isinstance(values.get(k), list)]
    n = len(values[lists[0]]) if lists else 0
    if n < 2 or any(len(values[k]) != n for k in lists):
        return None
    half = n // 2
    return [{**values, **{k: values[k][:half] for k in lists}},
            {**values, **{k: values[k][half:] for k in lists}}]


class AirNavyRoute(_Filter, _Route):
    """``route(order, rule) -> Delivered`` for ``wing_order`` and ``fleet_order`` (#1084), the
    air and navy screens' own commands (#1058). The order is placed by the newest save when
    that one is new enough, and by one asked for at once otherwise, as a deploy and a split
    always are (#1557). It is refused there when the screen would not offer it
    (airnavy_cmd.plan_wing, plan_fleet), and the engine's own check, with its class tests on,
    decides the rest. An order refused by what an older save shows is placed once more, by a
    save asked for at once; one the game's own check refused is, when its command carries a
    value read from the save (#1582). A rebase the route posted is put over a save asked for
    before it, but for the two orders that read whether a transfer is under way, and a save
    places an order that posts nothing read from it for five game days (#1588). After a post
    the route sends the
    agreeing steering order through the mod and claims the unit in its standing book; the
    standing pass reads the order back from the next save (:meth:`keep`). ``domains``: the
    domains at command (``air``, ``navy``); ``unproven``: those whose static layouts may be
    posted as read."""

    kind = "airnavy"
    needed = (SAVE,)
    #: #1459: why the LLM is not there to give orders ('' when it is). While it is away its units
    #: are the game's AI's again: none is held, and the standing pass gives nothing again.
    away = ""
    _back = False
    #: #1557: the save the last review looked at: who asked for it with which count, and when
    _reviewed = None
    _looked = float("-inf")

    def __init__(self, tag: str, mod: Callable, channel: Callable, autosave: Path,
                 indexes: Callable[[], dict[str, int]], index, *, domains=("air", "navy"),
                 unproven=(), save_wait_s: float = SAVE_WAIT_S, keep_every_s: float = 120.0,
                 filtered=(), hold_deploys: bool | None = None, **kw):
        super().__init__(tag, mod, channel, indexes, unproven=bool(unproven), **kw)
        from .airnavy_cmd import Standing

        self.autosave, self.index, self.save_wait_s = Path(autosave), index, save_wait_s
        self.domains, self.unproven_domains = set(domains), set(unproven)
        self.book = Standing()
        self.keep_every_s, self._kept = keep_every_s, float("-inf")
        #: #1275: the domains whose claimed units the DLL's AI filter holds (aifilter=<domain>)
        self.filtered = set(filtered) & self.domains
        #: #1473: with air held, the game's AI deploys nothing from the country's stock
        self.hold_deploys = ("air" in self.filtered) if hold_deploys is None else bool(hold_deploys)
        self._fleet_of: dict[int, int] = {}
        #: #1459: what the standing pass has to tell the LLM (the responder takes it)
        self.news: list[str] = []
        #: U1459T: the undos with no explanation already logged, and the ends last logged
        self._unexplained_told = 0
        self._ends_said: dict | None = None
        #: #1455: per thread (an order and the standing pass run side by side), what the read
        #: under way asks the save guard for, and what it was given
        self._ask = threading.local()
        #: #1557: the orders posted that no save has been read back for yet (under book.lock)
        self._readbacks: list[dict] = []
        #: #1582: for each unit this route posted an order on that no claim carries, the moment
        #: after the last such post (airnavy_cmd.touches; under book.lock). A save asked for
        #: before it does not place an order that names the unit. (#1588: a unit is a wing, a
        #: task force, a fleet, or a wing's transfer, which a rebase changes.)
        self._marks: dict[tuple[str, int], object] = {}

    _stamp = EventRoute._stamp
    _save = EventRoute._save

    def _read(self, channel, need, *, first: bool = True, spaced: bool = False, why: str = "") -> str:
        """The text of a save asked for after ``need`` (save_guard.Need). With nobody playing, a
        save another request asked for since then serves (#1455: two saves an order, each
        stopping the game while it is written, were three quarters of a four-country game's
        wall time). ``spaced``: this read can wait, so it asks for a save only once the gap
        since the last one is over (#1557: the standing pass's reads; never the read before an
        order). With a person: a save of its own, as before. ``first`` False: the standing
        pass's read, which waits for its heavy turn like any other job (an order's read goes to
        the front of the line, #1553). ``why``: what the save is for, for the log."""
        # (setdefault: a route put together without __init__, as some tests do, has none yet)
        ask = self.__dict__.setdefault("_ask", threading.local())
        ask.now, ask.first, ask.saved = {"need": need, "spaced": spaced, "why": why}, first, None
        try:
            return self._save(channel)
        finally:
            ask.now, ask.first = None, True

    def _taken(self):
        """What the save guard gave this thread's last read (save_guard.Saved), None without one."""
        return getattr(self.__dict__.get("_ask"), "saved", None)

    def _world_of(self, text: str, *, first: bool = True):
        """This country's reading of a save's ``text`` (airnavy_cmd.world). The one another
        order or the standing pass made of the same text is taken as it is, with no heavy
        turn asked for (#1634). Else it is made here under the parse's turn
        (``first``: as :func:`parsing`), or waited for when another thread is making it now.
        The turn is asked for before the reading, so nothing waits for a turn while others
        wait for its reading."""
        from . import airnavy_cmd as anc

        held = getattr(anc.world, "held", None)     # (a stand-in for world, a test's, has none)
        world = held(text, self.tag) if held is not None else None
        if world is None:
            with parsing(self.tag, first=first):
                world = anc.world(text, self.tag)
        return world

    def _say_readings(self) -> None:
        """#1634, in the log once a minute at the most and only when it has changed: how many
        readings of a save this process handed out since its start, and how many of them it
        made. The others were taken from one made before (airnavy_cmd.world): that is the
        computing the sharing saves, and a run can say how much it was."""
        from . import airnavy_cmd as anc

        now, counts = self._clock(), tuple(anc.READINGS)
        last = self.__dict__.get("_readings_said")      # (none yet, or a route without __init__)
        if last is not None and (counts == last[1] or now - last[0] < READINGS_SAID_S):
            return
        self._readings_said = (now, counts)
        self._log(f"airnavy {self.tag}: readings of a save since the start: {counts[0]} asked "
                  f"for, {counts[1]} made, {counts[0] - counts[1]} taken from one made before")

    @staticmethod
    def _serves(taken, need) -> bool:
        """Whether the save just read was asked for after ``need``. A save that is the read's
        own (a person's game, sharing off) was asked for by the read itself: after anything
        that came before it."""
        from . import save_guard

        return taken is None or taken.mark is None or save_guard.serves(taken, need)

    def _backs(self) -> list[dict]:
        return self.__dict__.setdefault("_readbacks", [])

    def _released(self, plan) -> None:
        """A release: the units are the game's AI's again, so nothing is read back for the
        orders they were given before it (what the AI does with them next is its own)."""
        ids, kind = set(plan.ids or plan.values.get("wing_id") or ()), plan.kind or "wing"
        with self.book.lock:
            self._backs()[:] = [b for b in self._backs()
                                if not (b["plan"].kind == kind and set(b["plan"].ids) <= ids)]

    def _marked(self) -> dict:
        return self.__dict__.setdefault("_marks", {})

    def _touched(self, units) -> None:
        """What this route has just posted changed ``units`` (``(kind, id)``,
        airnavy_cmd.touches), and no claim carries it (#1557): from now on an order that names
        one of them is placed by a save asked for after this. #1582: only such an order. Every
        other one is placed by the save in hand."""
        from . import save_guard

        units = tuple(units)
        if not units:
            return
        with self.book.lock:                    # an order's thread and the pass's: in order
            mark = save_guard.now()
            for unit in units:
                self._marked()[unit] = mark

    def _last_mark(self, units):
        """The latest of the moments :meth:`_touched` set for ``units``; None without one."""
        with self.book.lock:
            marks = [m for unit in units if (m := self._marked().get(unit)) is not None]
        return max(marks, key=lambda m: m.tick, default=None)

    def _names(self, domain: str, args: dict) -> set[tuple[str, int]]:
        """The units an order names: its wings or task forces, for an area or a home base
        order the fleet each task force is in by the last save this route read (those orders
        are the whole fleet's), and for a region or a cancelled rebase the wings' transfers
        (#1588: the two orders that read whether one is under way, airnavy_cmd.READS_TRANSFER).
        Never refuses: what is no id names nothing."""
        from . import airnavy_cmd as anc

        ids = anc.named(args, domain)
        action = str(args.get("action") or "").lower()
        units = {("wing" if domain == "air" else "task_force", i) for i in ids}
        if domain == "air" and action in anc.READS_TRANSFER:
            units |= {("transfer", i) for i in ids}
        if domain == "navy" and action in anc.FLEET_WIDE:
            fleets = getattr(self, "_fleet_of", None) or {}
            units |= {("fleet", fleets[i]) for i in ids if fleets.get(i)}
        return units

    def _need(self, units, days: float | None = None):
        """What the save an order on ``units`` is placed by has to pass (#1582): asked for
        after this route's last post that changed one of them with no claim to carry it, no
        longer ago than one gap and FRESH_S (#1557: the oldest a save gets while the saves that
        can wait keep coming), and no more game days ago than ``days`` (#1588: :meth:`_days`;
        ``HOI4_SAVE_ORDER_DAYS`` when none is given)."""
        from . import save_guard

        return save_guard.after(self._last_mark(units), save_guard.every() + save_guard.FRESH_S,
                                save_guard.order_days() if days is None else days)

    @staticmethod
    def _days(domain: str, action: str) -> float:
        """#1588: the age in game days up to which a save places this order. An area or a home
        base names a fleet read from the save (airnavy_cmd.from_save):
        ``HOI4_SAVE_ORDER_DAYS``. Every other order posts the ids and the values the LLM gave,
        and the save only says whether its units are there and what the screen would refuse:
        ``HOI4_SAVE_PLAIN_DAYS``. (At the 273 game days an hour of the war run U1573B 2.5 game
        days are 33 s, less than the gap between two steady saves: the steady save alone
        placed no order there.)"""
        from . import airnavy_cmd as anc
        from . import save_guard

        if domain == "navy" and action in anc.FLEET_WIDE:
            return save_guard.order_days()
        return save_guard.plain_days()

    @staticmethod
    def _hour_posted(world) -> int | None:
        """#1588: the hour a claim's clocks start at (airnavy_cmd.Claim.since, posted_hour):
        the game's hour now, when the session knows it, and else the hour of the save the order
        was placed by. That save can be five game days old, and an order no save has shown in
        force is given up NOT_SEEN_HOURS after this hour. Never before the save's hour, and no
        more after it than the oldest save that places an order is old and a day: an hour read
        from a log that is not this game's does not keep a claim from ever ending."""
        from . import air_navy as an
        from . import save_guard

        posted, start = save_guard.game_hour(), an.date_hours("1936.1.1")
        if posted is None or world.hour is None or start is None:
            return world.hour
        most = 24.0 * (max(save_guard.plain_days(), save_guard.order_days()) + 1.0)
        return int(min(max(float(world.hour), posted + start), world.hour + most))

    def _after_posts(self, taken, plan) -> bool:
        """Whether the save just read was asked for after the last post of every standing order
        ``plan`` repeats, the standing pass's own included (#1459, #1557): only such a save can
        say that the order is in force."""
        from . import save_guard

        marks = self.book.posted_after(plan)
        if any(m is None for m in marks):
            # a claim that does not know its post: after everything this process posted
            return self._serves(taken, save_guard.since_post(float("inf")))
        return all(self._serves(taken, m) for m in marks)

    def wants_pass(self) -> bool:
        """Whether the standing pass has something to do: an order to read back, a claim to
        review, or a deploy to follow to its wing (the responder starts the pass's thread)."""
        return bool(self._backs() or self.book.claims or self.book.deploys)

    def _layout(self, name: str) -> dict:
        lay = self.layouts if self.layouts is not None else cmdchannel.load_layouts()
        return lay["commands"].get(name) or {}

    def _allowed(self, name: str) -> bool:
        """A layout is posted when its domain is opted in as unproven, or when the layout is
        confirmed and its domain has left control_profile.UNPROVEN (the prompt says the same;
        #1248: the tools offered read this too)."""
        from .control_profile import UNPROVEN
        lay = self._layout(name)
        domain = lay.get("domain")
        if domain in self.unproven_domains:
            return lay.get("status") in ("confirmed", "static")
        return lay.get("status") == "confirmed" and domain not in UNPROVEN

    def _actions(self, kind: str) -> dict[str, bool]:
        """``{action: can be posted}`` for ``wing_order`` or ``fleet_order`` in this game."""
        from .airnavy_cmd import ACTION_COMMANDS

        domain = "air" if kind == "wing_order" else "navy"
        on = domain in self.domains
        return {a: on and (not c or self._allowed(c))
                for (k, a), c in ACTION_COMMANDS.items() if k == kind}

    def offers(self, kind: str) -> bool:
        """A kind is offered when one of its actions other than release can be posted."""
        from .airnavy_cmd import ACTION_COMMANDS

        return self.usable() and any(ok for a, ok in self._actions(kind).items()
                                     if ACTION_COMMANDS[(kind, a)])

    def withheld(self, kind: str) -> dict[str, dict[str, str]]:
        from .airnavy_cmd import ACTION_COMMANDS, INSTEAD

        def why(a):
            c = ACTION_COMMANDS[(kind, a)]
            if not self._allowed(c):
                text = (f"not proven live in this game build yet (its command, {c}, is not "
                        "confirmed), so it is not posted")
            else:
                text = "the harness is not posting wing and fleet orders in this game"
            alt = INSTEAD.get((kind, a))
            return f"{text}; instead: {alt}" if alt else text

        out = {a: why(a) for a, ok in self._actions(kind).items() if not ok}
        return {"action": out} if out else {}

    def _send(self, channel, plan) -> object:
        """Post one plan's command; the ack (raises NotNow when it cannot be sent)."""
        if not self._allowed(plan.command):
            raise NotNow(cmdchannel.not_posted(plan.command, self.kind, layouts=self.layouts,
                                               domain=self._layout(plan.command).get("domain")))
        if not channel.class_tests_on():
            raise NotNow("the command DLL's class tests are not on, and these commands are "
                         "posted only with them (#537)")
        values = dict(plan.values)
        if any(f.get("name") == "country" for f in self._layout(plan.command).get("fields", ())) \
                and "country" not in values:
            # CDeleteAirWingCommand carries the owner's country index (#1235: it was never passed,
            # so every disband failed in recipe_for before reaching the game)
            values["country"] = self.indexes()[self.tag]
        try:
            recipe = cmdchannel.recipe_for(plan.command, layouts=self.layouts, allow_static=True,
                                           class_tests=True, **values)
        except ValueError as exc:
            halves = _halves(plan.values) if "holds at most" in str(exc) else None
            if halves is None:
                raise
            # U1573A: ENG's raf_west2 gave 12 wings one mission, more than one command's recipe
            # carries; the air screen takes any selection, and two commands for two halves of it
            # are the same order. Each half is posted; the first that fails answers for the rest, and
            # what went before it stands (#1585: _PARTS)
            ack = None
            for n, part in enumerate(halves):
                ack = self._send(channel, replace(plan, values=part))
                if ack is None or isinstance(ack, cmdchannel.Pending) or ack.refused \
                        or not ack.posted:
                    if n:
                        # #1582: the half before this one is in force (#1585: the answer
                        # claims and names it), and no save in hand shows its units
                        from . import airnavy_cmd as anc

                        self._touched(anc.touches(plan))
                    return ack
            return ack
        from . import save_guard

        try:
            # #1572: a wing or fleet order changes nothing a read of production, requests,
            # diplomacy or intelligence shows (save_guard.recent)
            with save_guard.posting(self.kind):
                ack = channel.post_wait(recipe, self.ack_s)
        except (cmdchannel.NotReady, OSError) as exc:
            raise self._later(f"{plan.command}: {type(exc).__name__}: {exc}") from exc
        posted = getattr(_PARTS, "posted", None)
        if posted is not None and ack is not None and getattr(ack, "posted", False) \
                and not getattr(ack, "refused", None):
            posted.append(dict(plan.values))    # #1585: what reached the game, part by part
        if ack is not None and getattr(ack, "posted", False) and not getattr(ack, "refused", None):
            self._note_post(plan, ack)
        return ack

    def _held_changes(self, had: set, ends_before: dict, told_before: int, world,
                      text: str) -> list[str]:
        """#1620: a held-change line for each unit a review ended as not taken or undone by the
        AI, or found undone by the AI and posted again."""
        with self.book.lock:
            gone = had - set(self.book.claims)
            moved = [k for k in ("not_taken", "undone_by_ai")
                     if self.book.ends.get(k, 0) != ends_before.get(k, 0)]
            undone = [(u["kind"], u["id"]) for u in self.book.unexplained[told_before:]]
        if not moved:
            return []
        units = {(k[0], k[1]) for k in gone} | set(undone)
        end = " or ".join(m.replace("_", " ") for m in moved)
        out = []
        for kind, ident in sorted(units):
            try:
                out.append(self._held_change(kind, ident, end, world, text))
            except Exception as exc:  # noqa: BLE001 - a record only: it must never stop the pass
                out.append(f"held-change evidence: {kind} {ident}: not read: "
                           f"{type(exc).__name__}: {exc}")
        return out

    def _note_post(self, plan, ack) -> None:
        """#1620: for each unit an order reached, the DLL's filter as it stood at the post:
        whether the unit was on the list, since when, and the last list's counts."""
        from . import airnavy_cmd as anc

        try:
            units = anc.touches(plan) or tuple((plan.kind, i) for i in plan.ids)
        except Exception:  # noqa: BLE001 - a record only: it must never stop an order
            return
        now, listed = self._clock(), getattr(self, "_listed_at", {})
        book = self.__dict__.setdefault("_posted_at", {})
        for kind, ident in units:
            h = _unit_handle(kind, ident)
            book[(kind, ident)] = {"at": now, "listed": listed.get(h),
                                   "filter": dict(getattr(self, "last_filter", None) or {}),
                                   "paused": getattr(ack, "paused", None)}

    def _held_change(self, kind: str, ident: int, end: str, world, text: str) -> str:
        """#1620 (U1599A line 1: SOV's hold on 185, 1896 and 2591 reached the units and was gone
        by the next save, with nothing in the records to say what undid it): one line with all
        that can be read about a held unit whose order ended as not taken or was undone by the
        AI. The unit as the save shows it, the DLL's filter at the post and now, and whether the
        unit was on the list at every moment since the post."""
        now, listed = self._clock(), getattr(self, "_listed_at", {})
        post = getattr(self, "_posted_at", {}).get((kind, ident)) or {}
        h = _unit_handle(kind, ident)
        since = listed.get(h)
        unit = (world.task_forces if kind == "task_force" else world.wings).get(ident) \
            if kind in ("task_force", "wing") else None
        parsed = ("not in the save" if unit is None else ", ".join(
            f"{k}={v}" for k, v in vars(unit).items() if k not in ("name", "fleet_name")))
        raw = unit_save_fields(text, kind, ident)

        def _f(d):
            return (", ".join(f"{k}={d[k]}" for k in ("armed", "held", "blocked", "mixed", "split",
                                                       "direct", "sites") if k in d) or "none")

        at = post.get("at")
        gap = ("not on the list now" if since is None else
               "on the list before the post" if at is not None and since <= at else
               f"listed {since - at:.1f} s after the post" if at is not None else
               f"on the list for {now - since:.0f} s")
        renewed = getattr(self, "_filter_acked_at", None)
        return (f"held-change evidence: {kind.replace('_', ' ')} {ident} ({end}): the save "
                f"(hour {world.hour}) shows {parsed}; its block: {raw or 'not found'}; "
                f"posted {'%.0f s ago' % (now - at) if at is not None else 'by no post this run'}"
                f"{' while paused' if post.get('paused') is True else ''}; filter at the post: "
                f"{_f(post.get('filter') or {})}; now: {_f(getattr(self, 'last_filter', None) or {})}"
                f"; {gap}; the last list acked "
                f"{'%.0f s ago' % (now - renewed) if renewed is not None else 'never'} "
                f"(lease {self.FILTER_LEASE_S} s)")

    #: P1b (#1058): CStratAirEnableMissionCommand applied the region and reset the wing's mission
    #: to 0. Until that is understood it is always followed by SetMission with the mission each
    #: wing had (or the LLM's own mission claim).
    ENABLE, SET_MISSION = "CStratAirEnableMissionCommand", "CStratAirSetMissionCommand"

    def _follow(self, channel, command: str, values: dict, world) -> str:
        """After an EnableMission: SetMission again for each mission its wings fly; what it says."""
        from . import airnavy_cmd as anc
        from . import save_guard

        if command != self.ENABLE:
            return ""
        by_mission: dict[int, list[int]] = {}
        for ident in values.get("wing_id") or []:
            claim = self.book.claims.get(("wing", ident, "mission"))
            mission = claim.values.get("mission") if claim else getattr(world.wings.get(ident),
                                                                         "mission", 0)
            if mission:
                by_mission.setdefault(int(mission), []).append(ident)
        if not by_mission:
            return ""
        done = 0
        for mission, ids in sorted(by_mission.items()):
            plan = anc.Plan(self.SET_MISSION, {"wing_type": [anc.WING_TYPE] * len(ids),
                                               "wing_id": ids, "mission": mission}, "")
            try:
                ack = self._send(channel, plan)
            except NotNow:
                continue
            done += bool(ack) and not getattr(ack, "refused", None) and getattr(ack, "posted", False)
        # #1557: the region reset each wing's mission and this set it again: a save asked for
        # before now says nothing of the mission claims
        self.book.posted("wing", list(values.get("wing_id") or []), "mission", save_guard.now())
        return ("; the mission was set again after the region (it resets it)" if done == len(by_mission)
                else "; the mission could not be set again after the region: check the wings")

    def __call__(self, order: dict, rule: str | None = None):
        from . import air_navy as an
        from . import airnavy_cmd as anc
        from . import save_guard
        from .baked import Delivered

        name = str(order.get("name") or "")
        if name not in AIRNAVY_ORDERS:
            return self.mod(order, rule)
        domain = "air" if name == "wing_order" else "navy"
        args = dict(order.get("arguments") or {})
        if domain not in self.domains:
            return Delivered("live", False, text=f"{name} refused: {domain} is not at command in "
                                                 "this game")
        #: what came of the save another request asked for, when the order is placed a second time
        again = ""
        try:
            channel = self._ready()
            # #1557: an order never waits for a save that is due later. The newest one places
            # it when it is new enough (_need; #1582: asked for after this route's last post
            # on a unit the order names, not after its last post on any unit, and no more game
            # days ago than the limit; #1588: the limit is by what the order posts, _days);
            # else one is asked for at once. A
            # deploy and a split always ask: the wing they make is told from the others by
            # what the save before the order shows (the book's list of the wings there were,
            # and the highest wing number, by which the new wing is held at once, #1519), and
            # a wing made since an older save would be taken for it.
            action = str(args.get("action") or "").lower()      # as the planners read it
            makes_a_wing = domain == "air" and action in ("deploy", "split")
            units = self._names(domain, args)
            days = self._days(domain, action)
            need = save_guard.now() if makes_a_wing else self._need(units, days)
            fleets_seen = 0
            partly = ""
            while True:
                text = self._read(channel, need, why=f"{self.tag}'s read before a {name.replace('_', ' ')}"
                                  + (" (again: as placed by an older save it was refused)" if again else ""))
                taken = self._taken()
                # the save the order is placed by, when it was not asked for by this order
                age = save_guard.shared_age(taken) if taken is not None else None
                of = (f"the save of {an.save_date(text) or 'an unknown date'} "
                      f"(asked for {age or 0:.0f} s ago)")
                world = self._world_of(text)
                self._fleets(world)
                # #1582: the fleet of a named task force as this save shows it. Where the last
                # save read had it in another fleet (the game's AI moves task forces between
                # fleets), an area or a home base this route set for this fleet after the save
                # was asked for is not in it: once more, by a save asked for after that
                more = self._names(domain, args) - units
                if more and age is not None and fleets_seen < 2:
                    fleets_seen += 1
                    units |= more
                    late = self._last_mark(more)
                    if late is not None and not self._serves(taken, late):
                        need = self._need(units, days)
                        continue
                # what this route posted since that save was asked for is put over it: the
                # orders of one answer are placed by one save (#1588: a rebase and a task
                # force's mission too, where the save was asked for before them)
                seen = anc.as_ordered(world, self.book,
                                      lambda mark, taken=taken: self._serves(taken, mark))
                try:
                    plan = (anc.plan_wing(args, seen, self.index, text, self.tag) if domain == "air"
                            else anc.plan_fleet(args, seen, self.index))
                except anc.Refused as exc:
                    if age is None or again or isinstance(exc, anc.Fixed):
                        raise                       # #1568: a newer save cannot change a Fixed
                    # refused by what a save another request asked for shows, which may be out
                    # of date: the order is not dropped for that. Once more, by a save of now
                    again, need = f"{of} did not allow it: {exc}", save_guard.now()
                    continue
                if plan.release:
                    self._unfirst(plan)             # #1622: handed back, not held a minute more
                    self.book.claim(plan, world.hour)
                    self._released(plan)
                    self._touched(anc.touches(plan))    # its claims are gone: the save alone again
                    return Delivered("live", True, text=f"{name}: {plan.what}")
                if self.book.repeats(plan) and self._after_posts(taken, plan) \
                        and all(anc.in_force(world, plan, i) for i in plan.ids):
                    # #1459: a third of the wing and fleet orders of the full game of 2027-01-01
                    # repeated one in force. Said only by a save asked for after the standing
                    # order's own last post, the standing pass's included (#1557: each claim
                    # knows its own): an order the pass gave again after an undo is judged by a
                    # save later than that, and an undo the pass could not answer still shows in
                    # it, so that order is sent. (By an older save the order is sent too: a
                    # repeat costs one command and no save.)
                    self._log(f"airnavy {self.tag}: {name} {plan.what}: in force, not sent again")
                    shows = "a save read just now shows it" if age is None else f"{of} shows it"
                    return Delivered("live", True, text=(
                        f"{name} {plan.what}: already in force (it is your standing order and "
                        f"{shows}), so nothing was sent"))
                self._hold_first(plan)          # #1622: on the list before the game runs it
                _PARTS.posted = []
                try:
                    ack = self._send(channel, plan)
                finally:
                    parts, _PARTS.posted = _PARTS.posted, None
                if parts and ack is not None and not isinstance(ack, cmdchannel.Pending) \
                        and (ack.refused or not ack.posted):
                    # #1585: U1573B's ENG region order for 9 wings went in two parts; the
                    # first was taken, the second refused (wing 540 was on its way), and the
                    # answer said "refused" while 4 wings had the region and had lost their
                    # mission to it. What was taken stands: claimed, followed and said
                    plan, partly = _taken_part(plan, parts, ack)
                    ack = cmdchannel.Ack(getattr(ack, "seq", 0), posted=True,
                                         line=getattr(ack, "line", ""))
                    break
                if age is None or again or ack is None or isinstance(ack, cmdchannel.Pending) \
                        or ack.refused or ack.posted or not anc.from_save(plan):
                    # (#1582: a command that carries nothing read from the save is the same
                    # by any save, so the game's refusal of it stands: airnavy_cmd.from_save)
                    break
                # the game's own check refused it as that older save placed it, and it names a
                # fleet read from that save: once more too
                again = f"placed by {of}, the game's own check refused it{cmdchannel.said(ack)}"
                need = save_guard.now()
        except anc.Refused as exc:
            twice = f" (by a save asked for just now; before that, {again})" if again else ""
            self._log(f"airnavy {self.tag}: {name} refused: {exc}{twice}; nothing posted")
            return Delivered("live", False, text=f"{name} refused: {exc}{twice}")
        except NotNow as exc:
            if exc.later:
                self._log(f"airnavy {self.tag}: {name} not posted: {exc}")
            else:
                self._once(str(exc))
            alt = anc.INSTEAD.get((name, str(args.get("action") or "")))
            if alt and not exc.later:
                return Delivered("live", False, text=f"{name} not posted: {exc}; instead: {alt}")
            return Delivered("live", False, guard=exc.later, text=f"{name} not posted: {exc}")
        except Exception as exc:  # noqa: BLE001 - nothing was sent
            self._log(f"airnavy {self.tag}: {name} failed: {type(exc).__name__}: {exc}")
            return Delivered("live", False, text=f"{name} not posted: {type(exc).__name__}: {exc}")
        if ack is None or isinstance(ack, cmdchannel.Pending):
            # #1582: it may be in force all the same, and nothing is claimed for it: the next
            # order on its units is placed by a save asked for after this (#1588: whatever
            # the command, since no claim and no move carries what it changed)
            self._touched(anc.touches(plan, answered=False))
            return Delivered("live", False, pending=True,
                             text=f"{name} {plan.what}: sent by command, not answered yet")
        if ack.refused:
            return Delivered("live", False, text=f"{name} {plan.what} not posted: {ack.refused}")
        if not ack.posted:
            twice = (f"; a save asked for just now did not change that (before that, {again})"
                     if again else
                     f"; it was placed by {of}, and a save of now would post the same order (it "
                     "names the units and the values you gave, nothing read from a save)"
                     if age is not None else "")
            return Delivered("live", False, guard=True,
                             text=f"{name} {plan.what} refused by the game's own check"
                                  f"{cmdchannel.said(ack)}{self._why_refused(plan, world)}{twice}")
        steered = self._follow(channel, plan.command, plan.values, world)
        if plan.steer is not None:
            try:
                got = self.mod(plan.steer, rule)
                steered += ("; the AI is steered the same way (" + plan.steer["name"] + ")"
                            if getattr(got, "ok", False) else
                            f"; the agreeing steering was not carried ({getattr(got, 'text', '')})")
            except Exception as exc:  # noqa: BLE001 - the order stands without it
                steered += f"; the agreeing steering failed ({type(exc).__name__})"
        # #1503: a deploy is followed to its new wing only where that wing can be held
        followed = "air" in self.filtered or not (plan.check and plan.check[0] == "deploy")
        cleared = ""
        if followed:
            # the claim and its moment: a save asked for before now does not show the order.
            # #1588: its clocks start at the game's hour of the post, and it is claimed by the
            # save as ordered, so a mission given after a rebase waits for the wing's arrival
            cleared = self.book.claim(plan, self._hour_posted(world), seen,
                                      mark=save_guard.now()) or ""
            self._unfirst(plan)                 # #1622: its claim holds them now
            self._hold_next(plan, world)
        # #1557, #1582: the next order on these units reads what this one changed, and no claim
        # carries it (nor a mission the region order reset and that could not be set again)
        self._touched(anc.touches(plan) + (tuple(("wing", i) for i in plan.ids)
                                           if "could not be set again" in steered else ()))
        after = (self._after(channel, plan, name) if followed
                 else "the next save is not read for this one")
        if plan.warn and "out of reach" not in after:
            after += f"; {plan.warn}"
        if cleared:
            after += f"; {cleared}"                 # U1459T: a human sees the move clear them
        placed = (f", placed by a save asked for just now (before that, {again})" if again
                  else f", placed by {of}" if age is not None else "")
        if partly:
            after += f"; {partly}"
        self._log(f"airnavy {self.tag}: {name} {plan.what} posted{placed}{steered}; {after}")
        return Delivered("live", True, text=f"{name} {plan.what}: posted as the {domain} screen's "
                                            f"own command{placed}{steered}; {after}")

    @staticmethod
    def _why_refused(plan, world) -> str:
        """What the game's refusal of a move can mean. Its check (the task force's own move
        test, a route search from where it is) gives one message for every cause, so the LLM is
        told the causes, not one guessed: #1460 P11 was a foreign port, P10R3 a province some
        8,000 km from the fleet's home base, which is not proven to be the cause. #1588: and of
        a region. A region order is placed by a save that can be five game days old and is not
        placed a second time (#1582), so a transfer begun since is said as a cause here; in
        the war run U1573B the game also refused regions days after a wing's move, for a cause
        the records do not show."""
        if plan.command == "CStratAirEnableMissionCommand":
            return ("; the game gives no reason. It refuses a region for a wing that is on its "
                    "way to another base (the air view shows a transfer under way), and that "
                    "is not its only cause")
        if plan.command != "CNavalMissionMoveCommand" or not plan.ids:
            return ""
        t = world.task_forces.get(plan.ids[0])
        home = f" (province {t.home})" if t is not None and t.home else ""
        return ("; the game found no route for it there: a fleet moves to a sea province or a "
                "port you may use (ports_you_may_use in the view), by sea from where it is, and "
                f"may be kept within its range of its fleet's home base{home}; the game does not "
                "say which. Try a nearer sea province")

    def _after(self, channel, plan, name: str = "") -> str:
        """What is read back of an order just posted, and when (#1557).

        A deploy or a split makes a wing whose number only a save has, and the AI filter can
        hold that wing only once it is known: the save after it is asked for at once, in this
        thread, as before. Any other order is read back by the standing pass from the next save
        asked for after it, by whoever asks (:meth:`keep`): the order's thread, the tick's, does
        not wait for that save, and the answer says that the order waits for it. The claim and
        the filter's list do not wait: the unit is claimed from the post."""
        from . import airnavy_cmd as anc
        from . import save_guard

        if plan.check is not None and plan.check[0] == "deploy":
            # #1503: the wing this made is held once a save shows it for certain
            try:
                text = self._read(channel, save_guard.now(),
                                  why=f"{self.tag}'s read after a deploy (the new wing's number)")
                world = self._world_of(text)
            except Exception as exc:  # noqa: BLE001 - posted all the same
                return (f"the save after it could not be read ({exc}); the new wing is held from "
                        "the game's AI once a save shows it")
            held = self.book.follow_deploys(world)
            late = self._hold_now(held)
            notes = "; ".join(self.book.take_notes())
            if held:
                busy = anc.not_ordered(world, held, self.book)
                return (f"the next save shows it as wing {', '.join(map(str, held))}, " + (
                    late or "held from the game's AI while its filter is on")
                        + (f"; {busy}" if busy else ": the AI gives it no mission, so give it its "
                           "mission and region yourself" if not late else "")
                        + (f"; {notes}" if notes else ""))
            return notes or ("the next save does not show the new wing yet (it is held once a "
                             "save shows it)")
        if plan.check is None or not plan.ids:
            return "the next save is not read for this one"
        if plan.check[0] == "split":
            try:
                text = self._read(channel, save_guard.now(),
                                  why=f"{self.tag}'s read after a split (the new wing's number)")
                world = self._world_of(text)
            except Exception as exc:  # noqa: BLE001 - posted all the same
                return f"the save after it could not be read ({exc})"
            held = self.book.follow_splits(world)
            late = self._hold_now(held)
            notes = self.book.take_notes()
            if held:
                busy = anc.not_ordered(world, held, self.book, plan.ids[0])
                return (f"the next save shows wing(s) {', '.join(map(str, held))} split off; " + (
                    late or "both wings are held from the game's AI while its filter is on")
                        + (f"; {busy}" if busy else ""))
            return "; ".join(notes) or ("the next save does not show the new wing yet (it is "
                                        "held once a save shows it)")
        with self.book.lock:
            # asked for after the order's ack (and what followed it): never a save from before
            self._backs().append({"need": save_guard.now(), "plan": plan, "name": name})
        return ("it is read back from the next save, and you are told if that save does not "
                "show it (waiting for the next save is not a failure: do not give it again)")

    def _shown(self, plan, world) -> tuple[bool, str]:
        """What a save asked for after ``plan`` was posted shows of it: whether all is as
        ordered, and the words for it."""
        from . import airnavy_cmd as anc

        if plan.check[0] == "held":
            x = world.wings.get(plan.ids[0])
            if x is None:
                return False, "does not show the wing"
            if x.transferring is None:
                return True, (f"shows wing {x.id} at base {x.base} with no transfer under way; it "
                              "is held from the game's AI while its filter is on")
            return False, (f"still shows wing {x.id} transferring to base {x.transferring}; it is "
                           "held from the game's AI while its filter is on")
        got = [anc.shows(world, plan.kind, i, plan.check) for i in plan.ids]
        far = ""
        if plan.check[0] == "has_region" and plan.ids and plan.ids[0] in world.task_forces:
            t = world.task_forces[plan.ids[0]]
            far = anc.out_of_reach_warning(world, t, (int(plan.check[1]),), keep=True)
        if all(got):
            return not far, "shows it" + (f"; {far}" if far else "")
        missing = sum(1 for g in got if not g)
        if plan.check[0] == "base":
            under_way = [i for i in plan.ids if getattr(world.wings.get(i), "transferring", None)
                         == plan.check[1]]
            if len(under_way) == len(plan.ids):
                return True, "shows the transfer under way, not arrived yet"
            return False, f"shows no transfer to air base {plan.check[1]} under way"
        if plan.check[0] == "moving_to":
            return False, f"shows no route to province {plan.check[1]} yet for {missing} of {len(got)}"
        return False, (f"does not show it yet for {missing} of {len(got)} (it may take effect "
                       "within the hour)")

    def _read_back(self, taken, world, date: str) -> list[str]:
        """Judge every order posted and not read back yet that the save just read serves (it
        was asked for after the order's post). What the log gets; what did not show goes to
        the LLM as well (its news)."""
        out: list[str] = []
        with self.book.lock:
            backs = list(self._backs())
        for back in backs:
            if not self._serves(taken, back["need"]):
                continue                        # posted after this save was asked for: the next
            plan = back["plan"]
            ok, what = self._shown(plan, world)
            line = f"{back['name']} {plan.what}: the save of {date or 'an unknown date'} {what}"
            out.append(line)
            if not ok:
                self.news.append(line[0].upper() + line[1:])
            with self.book.lock:
                if back in self._backs():
                    self._backs().remove(back)
        return out

    # --- the AI filter (#1275) ------------------------------------------------------------------

    def _fleets(self, world) -> None:
        self._fleet_of = {t.id: t.fleet for t in world.task_forces.values()}

    def held_units(self) -> list[tuple[str, int]]:
        """``(kind, id)`` of what the AI filter holds: the wings and task forces the LLM claimed
        in a filtered domain, and the fleet of each such task force (the home base order names the
        fleet). A unit gone from the country's own (sunk, captured, handed over) left the claims
        at the last pass, and so the list. None while the LLM is offline (#1459)."""
        if self.away:
            return []
        with self.book.lock:
            keys = sorted({(k[0], k[1]) for k in self.book.claims})
        now = self._clock()
        keys = sorted(set(keys) | {u for u, until in self._first.items() if now < until})
        out: list[tuple[str, int]] = []
        if self.deploys_held():
            # #1473: the game's AI deploys no wing from this country's stock; wing_order deploy does
            out.append(("deploy", 0))
        for kind, ident in keys:
            if kind == "wing" and "air" in self.filtered:
                out.append(("wing", ident))
            elif kind == "task_force" and "navy" in self.filtered:
                out.append(("task_force", ident))
                fleet = self._fleet_of.get(ident)
                if fleet and ("fleet", fleet) not in out:
                    out.append(("fleet", fleet))
        return out

    DEPLOY = "CDeployAirWingCommand"

    def deploys_held(self) -> bool:
        """#1473: whether the DLL holds the game's AI's deploys from this country's stock. The
        filter holds all of the country's deploys or none, so only when the LLM can deploy all
        of it itself: air held and the LLM online, the deploy order postable in this game, and
        the last save read (airnavy_cmd.read_stock) showing nothing in stock, and no carrier,
        that wing_order deploy cannot fill. Otherwise the game's AI deploys: never neither."""
        from .airnavy_cmd import DEPLOY_STATE

        if self.away or not (self.hold_deploys and "air" in self.filtered):
            return False
        if "air" not in self.domains or not self._allowed(self.DEPLOY):
            return False
        state = DEPLOY_STATE.get(self.tag.upper())
        return state is not None and not state["blockers"]

    @property
    def _units_held(self) -> bool:
        return bool(self.filtered)

    def filter_handles(self) -> list[int]:
        from .airnavy_cmd import TF_TYPE, WING_TYPE

        # a fleet's handle has the task force's type (the navy screen's commands, #1058)
        return [cmdchannel.af_own(self._index(self.tag)) if kind == "deploy"
                else (WING_TYPE if kind == "wing" else TF_TYPE) | ident << 32
                for kind, ident in self.held_units()] + [
                    WING_TYPE | ident << 32 for ident in self._expected_ids()]

    #: #1519: between a deploy or a split and the save that shows the new wing, the list also has
    #: the next EXPECT ids above the highest wing id of any country in the save the order was
    #: planned from: wing ids only grow, by one a wing (airnavy_cmd.World.top_wing), so the new
    #: wing is one of them. They are entries of the list, never claims: once a save shows the
    #: wing it alone is held, and after EXPECT_S without one they are dropped. The DLL reads a
    #: wing's id, not its country: another country's wing made in those seconds gets no orders
    #: of the game's AI until then.
    EXPECT, EXPECT_S = 8, 120.0
    #: (highest wing id before the order, when its ids are dropped), one per order that waits
    _expected: tuple[tuple[int, float], ...] = ()

    def _expected_ids(self) -> list[int]:
        if self.away or "air" not in self.filtered or not (self.book.deploys or self.book.splits):
            return []
        now = self._clock()
        return sorted({top + n for top, until in self._expected if now < until
                       for n in range(1, self.EXPECT + 1)})

    def expected_text(self) -> str:
        ids = self._expected_ids()
        return (f"nor the wing just deployed or split off, by its likely number ({ids[0]} to "
                f"{ids[-1]}) until a save shows it" if ids else "")

    #: #1622: the units of an order about to be posted, held until then + FIRST_S; by then
    #: its claim holds them, or the order was refused and they go back to the game's AI
    FIRST_S = 60.0
    _first: dict = {}

    def _hold_first(self, plan) -> None:
        """#1622 (U1599A line 1): the units of a wing or fleet order go on the AI filter's list
        before the order is posted, not at the responder's next beat. In U1599A SOV's hold on
        185, 1896 and 2591 was posted while paused and the first list naming them went out 3 s
        after the game ran again: the game's AI could order them in between."""
        domain = {"wing": "air", "task_force": "navy"}.get(plan.kind)
        if domain not in self.filtered or not plan.ids:
            return
        until = self._clock() + self.FIRST_S
        first = {u: t for u, t in self._first.items() if t > self._clock()}
        first.update({(plan.kind, int(i)): until for i in plan.ids})
        self._first = first
        try:
            said = self.keep_filter()
        except Exception as exc:  # noqa: BLE001 - the order goes on; the next pass sends the list
            said = f"AI filter not sent: {type(exc).__name__}: {exc}"
        if said:
            self._log(f"airnavy {self.tag}: {said}")

    def _unfirst(self, plan) -> None:
        """#1622: ``plan``'s units are held by its claim now, or handed back: off the early list."""
        if self._first:
            self._first = {u: t for u, t in self._first.items()
                           if u not in {(plan.kind, int(i)) for i in plan.ids}}

    def _hold_next(self, plan, world) -> None:
        """#1519: a deploy or a split was just posted: hold the wing it makes by its likely id,
        and a split's parent, before any save is asked for."""
        if "air" not in self.filtered or not plan.check or plan.check[0] not in ("deploy", "split"):
            return
        now = self._clock()
        top = max(world.top_wing, max(world.wings, default=0))
        self._expected = tuple(e for e in self._expected if now < e[1]) + (
            ((top, now + self.EXPECT_S),) if top else ())
        self._hold_now()

    def _hold_now(self, wings=()) -> str:
        """#1519: send the held list now, in the order's own call, not at the responder's next
        pass over its leases. '' when ``wings`` are in the list the DLL has, else what to say."""
        from .airnavy_cmd import WING_TYPE

        if not self._units_held:
            return ""
        if not (self.book.deploys or self.book.splits):
            self._expected = ()                 # every new wing is known
        try:
            said = self.keep_filter()
        except Exception as exc:  # noqa: BLE001 - the order is posted; the next pass sends the list
            said = f"AI filter not sent: {type(exc).__name__}: {exc}"
        if said:
            self._log(f"airnavy {self.tag}: {said}")
        if "air" not in self.filtered or all(WING_TYPE | i << 32 in (self._filter_sent or ())
                                             for i in wings):
            return ""
        return ("not held from the game's AI yet (the list did not reach the game; it is sent "
                "again within seconds)")

    def keep(self) -> list[str]:
        """The standing orders' pass, in a thread of its own (the responder's tick starts it).

        Two jobs by one save (#1557). The orders posted since the last pass are read back from
        the next save that was asked for after them. And every ``keep_every_s`` seconds the
        claims are reviewed: what the AI undid is posted again (once per AI cycle each,
        airnavy_cmd.Standing.review), and what was done is said. The pass's save can wait: it
        takes one another request asked for, and asks for its own only when the gap since the
        last save is over and no hold has the game paused (save_guard). The review takes any
        save the last review has not looked at, so four countries are reviewed by one save; a
        claim posted after that save was asked for is not judged by it (its own mark,
        airnavy_cmd.Claim.after)."""
        from . import air_navy as an
        from . import airnavy_cmd as anc
        from . import save_guard

        with self.book.lock:
            backs = list(self._backs())
        # (#1503: a deploy whose wing no save has shown yet is followed by this pass too)
        review = bool(self.book.claims or self.book.deploys) \
            and self._clock() - self._kept >= self.keep_every_s
        if self.away or not (backs or review):
            return []
        out: list[str] = []
        try:
            channel = self._ready()
            if backs:
                need = min((b["need"] for b in backs), key=lambda n: (n.mono, n.tick))
                why = (f"{self.tag}'s read-back of {len(backs)} wing or fleet order"
                       f"{'s' if len(backs) != 1 else ''}")
            else:
                need = save_guard.Need(0, float("-inf"), float("-inf"), self._looked + 0.001)
                why = f"{self.tag}'s standing orders' check"
            text = self._read(channel, need, first=False, spaced=True, why=why)
            taken = self._taken()
            world = self._world_of(text, first=False)
            self._say_readings()
            self._fleets(world)
            out += self._read_back(taken, world, an.save_date(text))
            mark = taken.mark if taken is not None else None
            if mark is not None and tuple(mark[:2]) == self._reviewed:
                # a read-back's save that the last review looked at already: nothing new in it
                return self._logged(out)
            self._kept = self._clock()
            if mark is not None:
                self._reviewed, self._looked = tuple(mark[:2]), mark[2]
            back, self._back = self._back, False
            with self.book.lock:
                noted = len(self.book.notes)
                had = set(self.book.claims)
                ends_before = dict(self.book.ends)
                told_before = len(self.book.unexplained)
            # a claim posted after this save was asked for is not judged by it
            due = self.book.review(world, forgive=back, served=lambda c: (
                c.after is None or self._serves(taken, c.after)))
            if "air" in self.filtered and self._expected:
                self._hold_now()                # #1519: a wing this save was the first to show
            for claim in due:
                plan = anc.Plan(claim.command, claim.values, claim.what)
                ack = self._send(channel, plan)
                claim.after = save_guard.now()  # whatever came of it: no save from before says
                # a fleet's area given again: the next order's read of that fleet
                self._touched(anc.touches(replace(plan, kind=claim.kind, ids=(claim.id,))))
                ok = bool(ack) and not getattr(ack, "refused", None) and getattr(ack, "posted", False)
                follow = self._follow(channel, claim.command, claim.values, world) if ok else ""
                by = claim.by or "the game"
                count = "" if back else f" (undo {claim.undone} of {anc.MAX_UNDONE})"
                # #1459: said plainly, to the LLM too: what happened, what was done about it
                if ack is None or isinstance(ack, cmdchannel.Pending):
                    why = "no answer from the game yet"
                else:
                    why = getattr(ack, "refused", None) or ("the game's own check refused it"
                                                            + cmdchannel.said(ack))
                shown = f" (the save shows {claim.now})" if claim.now else ""
                if claim.again_why:             # #1568: not an undo (a wing that has arrived)
                    line = (f"{claim.again_why}: {claim.what} " + (
                        "was posted again, as the move cleared it" if ok else
                        f"could not be posted again: {why}. Give the order again if you still "
                        "want it") + follow)
                    out.append(line)
                    self.news.append(line)
                    continue
                line = (f"{by[0].upper()}{by[1:]} changed it back: {claim.what}{shown}. " + (
                    f"It was posted again{count}; the next save shows whether it holds, and "
                    "giving it again yourself changes nothing" if ok else
                    f"It could not be posted again{count}: {why}. Give the order again if you "
                    "still want it") + follow)
                out.append(line)
                self.news.append(line)
            with self.book.lock:
                told = [n[0].upper() + n[1:] for n in self.book.notes[noted:]
                        if n.startswith(("your order does not hold", "your deploy", "base lost",
                                         "not taken", "undone by the AI"))]
                ends = dict(self.book.ends)
                fresh = self.book.unexplained[self._unexplained_told:]
                self._unexplained_told = len(self.book.unexplained)
            # U1459T: each end counted apart, and every undo the AI made with no explanation
            # kept whole (wing, what was ordered, what the save shows), so none is hidden
            for line in self._held_changes(had, ends_before, told_before, world, text):
                self._log(f"airnavy {self.tag}: {line}")
            for u in fresh:
                self._log(f"airnavy {self.tag}: undone by the AI with no explanation: "
                          f"{u['kind'].replace('_', ' ')} {u['id']} {u['field']}: ordered "
                          f"{u['ordered']}; the save (hour {u['hour']}) shows {u['save']}; "
                          f"last seen in force at hour {u.get('seen_hour')} (the journal's posts "
                          "and the DLL's filter drops between the two hours say what reached it)")
            if ends != self._ends_said:
                self._ends_said = ends
                self._log(f"airnavy {self.tag}: standing order ends: base lost "
                          f"{ends['base_lost']}, superseded {ends['superseded']}, not taken "
                          f"{ends['not_taken']}, undone by the AI with no explanation "
                          f"{ends['undone_by_ai']}")
            # an order dropped in this pass, or a deploy followed to its wing (#1503): the view's
            # news has it, the LLM is told as well
            self.news += told
            for note in told:
                self._log(f"airnavy {self.tag}: {note}")
        except NotNow as exc:
            if str(exc).startswith("no save was asked for yet"):
                # #1557: the pass can wait, and no save was due within its wait: it comes round
                # again, and nothing it holds is lost
                out.append(f"standing orders wait for the next save ({exc})")
            else:
                out.append(f"standing orders not checked: {exc}")
        except Exception as exc:  # noqa: BLE001 - a pass must never stop the tick
            out.append(f"standing orders: {type(exc).__name__}: {exc}")
        return self._logged(out)

    def _logged(self, out: list[str]) -> list[str]:
        for line in out:
            self._log(f"airnavy {self.tag}: {line}")
        return out

    def take_news(self) -> list[str]:
        """What the standing pass has for the LLM since the last call (#1459)."""
        out, self.news = self.news, []
        return out

    def llm(self, why: str) -> str:
        """The LLM went offline (``why``) or is back (''), from the responder (#1459). While it
        is away nobody gives its wings and fleets orders, so they are the game's AI's: the next
        filter list holds none, and the standing pass stands down. Back, the list holds them
        again and the pass gives again what the AI changed, without counting it an undo. What
        the log says ('' when nothing changes)."""
        if bool(why) == bool(self.away):
            self.away = why
            return ""
        self.away, self._back = why, not why
        self._kept = float("-inf")              # the pass after it is back does not wait
        if why:
            with self.book.lock:                # its units are the AI's now: nothing to read back
                self._backs().clear()
        if not self.book.claims:
            return ""
        if why:
            return (f"the LLM is offline ({why}): its wings and fleets are the game's AI's until "
                    "it is back, and no standing order is given again meanwhile")
        return ("the LLM is back: its wings and fleets are held from the game's AI again, and "
                "what the AI changed meanwhile is given again at the next pass")
