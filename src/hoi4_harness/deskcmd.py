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
"""

from __future__ import annotations

import re
import time
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path

from . import cmdchannel
from . import industry_save as save
from .prodcmd import NotNow, whole

EVENT, ACTION, SAVE = "CSelectEventOptionCommand", "CDiplomaticActionCommand", "CAutosave"
EVENT_ORDER, STEER_ORDER = "answer_events", "diplomacy_steer"
#: Seconds to wait for the save the route asked for.
SAVE_WAIT_S = 90.0
#: Seconds a failed try is not repeated (a production answer's rule, prodcmd.FRESH_S).
WAIT_S = 30.0
_PLAYER = re.compile(r'(?m)^player="([A-Z][A-Z0-9]{2})"')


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

    def _ready(self):
        for name in self.needed:
            if not self._usable(name):
                raise NotNow(f"{name}'s layout is not confirmed for this game build")
        if self._clock() < self._wait_until:
            raise NotNow(self._wait_why, later=True)
        channel = self.channel()
        if channel is None:
            raise NotNow("the command DLL is not in the game", later=True)
        return channel

    def _post(self, channel, name: str, **values):
        recipe = cmdchannel.recipe_for(name, layouts=self.layouts, allow_static=self.unproven, **values)
        try:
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
        growing, whole)."""
        before = self._stamp()
        ack = self._post(channel, SAVE, flag=1)
        if ack.refused or not ack.posted:
            raise self._later(f"the game did not take the save request ({ack.refused or 'refused'})")
        end, last = self._clock() + self.save_wait_s, None
        while self._clock() < end:
            self._sleep(0.5)
            stamp = self._stamp()
            if stamp is not None and stamp != before and stamp == last:
                break
            last = stamp
        else:
            raise self._later("the game did not write the save that was asked for")
        try:
            text = self.autosave.read_text(encoding="utf-8", errors="replace")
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
                self.unsettled.append(("given up", f"event answers: {exc}"))
            return []
        except Exception as exc:  # noqa: BLE001 - the mod's answers stand
            self.unsettled.append(("failed", f"event answers: {type(exc).__name__}: {exc}"))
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

    @property
    def sendable(self) -> tuple[str, ...]:
        return cmdchannel.actions(ACTION, layouts=self.layouts) if self._usable(ACTION) else ()

    def __call__(self, order: dict):
        got = self.mod(order)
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
            self._once(f"{ACTION}'s layout is not confirmed for this game build")
            return got

        def unsent(why: str):
            # not ok: the desk does not count it as sent, and may offer it again
            return replace(got, ok=False, text=f"{got.text}; not sent by command ({why})")
        try:
            channel = self._ready()
            if action not in cmdchannel.actions(ACTION, layouts=self.layouts):
                raise NotNow(f"no command layout for {action}")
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
                           text=f"{got.text}; sending it now was refused by the game's own check")
        self._log(f"diplomacy {self.tag}: {action} sent to {target} by command")
        return replace(got, text=f"{got.text}; sent to {target} now")
