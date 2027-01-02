"""Orders waiting for the live channel (#349): queued while it is not ready, posted once it is.

On 12-18 38 of the model's 65 orders came in the 143 s the channel spent locating its cells, and
every one fell back to the plan for good (a plan is read at launch, and in a person-vs-LLM game
there is no relaunch). Here a *transient* reason (locating, ending discovery, echo pending,
paused, backing off, breaker, waiting for the beacon, another op pending) queues the order
instead; a *permanent* one (no live route, an argument outside the installed tables, the game's
ack ok=0 or ok=2) leaves it a plan order, with the reason.

* One FIFO per country, persisted to ``<run_dir>/live_queue.jsonl`` (rewritten whole on each
  change: it holds a handful of rows), so it survives a harness restart. A fresh launch clears it
  (:func:`clear`): the plan the game read at launch carries those orders.
* A newer order with the same supersede key (:func:`supersede_key`: the order name plus its
  target, for the kinds where a later order replaces an earlier one) replaces the one waiting;
  an order that adds up (construction, a province building, an operative, a diplomatic act, a
  second directive on the same target) never replaces anything.
  When the newer order is the same order (same name, same arguments), the drop says so and names
  the item that carries it on (``same_as``): whoever waited for the old item waits for that one
  (#660, front_intent.FrontDesk).
* One op is in flight at a time: the drainer posts, waits for the ack (memchannel.Session.post,
  at most ``timeout_s``), then the next. The mod takes one op a game hour at any speed.
* The order of the queue (#764): urgent items first (front orders, and the orders of an urgent
  turn, ``urgent=True``), then condition probes (live_rules), then the other orders, first in
  first out within each. After a load 64 to 100 diplomacy answers waited in the queue, and a
  probe or an urgent turn's order behind them waited as many game hours: in a speed-5 soak the
  first probe was acked after Poland had capitulated. A probe asked again while the same probe
  still waits keeps its place (it asks the same thing) rather than go to the back.
* Front orders (``PRIORITY_ORDERS``: ``set_front_order``) go ahead of the other orders, first in
  first out among themselves (#660). After a load the queue held about 47 items, mostly
  diplomacy answers, and a front intent's steering waited 304 s (3.5 game days) behind them,
  while its unit orders waited for that steering.
* The decision desk's standing answers (``diplomacy_steer`` accept or refuse, :func:`standing`) go
  last (#1441): each says what the game answers if that request ever comes, and at a country's first
  start there are 60 to 136 of them. In the PSEND launch 123 went out in front of POR's focus path,
  directives and production targets, none of which was posted before the launch closed. While
  other posts keep coming, one post in :data:`STANDING_EVERY` is still a standing answer. A newer
  answer to the same country about the same request replaces the one that waits, and any other
  ``diplomacy_steer`` on the two (a send, a stop, one of the plan's rules) drops it: that one goes
  out first, and an older answer after it would undo it.
* What happened to each item goes to the ``settle`` callback (baked.Delivery): it logs the row,
  updates the plan and tells the model.
* On the channel (#1624, chanturn.py) an order is posted as an order: a look somebody waits
  for that began after the order asked for the channel waits for it. A probe and a standing
  answer are posted as background: such a look goes ahead of them. What a look needs to know
  about the orders that still wait here is :meth:`LiveQueue.given_ago`.
"""

from __future__ import annotations

import json
import logging
import os
import re
import threading
import time
import uuid
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path

from . import chanturn

_log = logging.getLogger(__name__)

QUEUE_FILE = "live_queue.jsonl"
#: Orders that go ahead of the other queued orders (#660): the steering a front intent's unit
#: orders wait for. A diplomacy or production answer a few game days late costs little; a front
#: order that late leaves divisions where the model said they should not stand.
PRIORITY_ORDERS = ("set_front_order",)
#: The drop reason of an item replaced by the very same order: ``... (same_as <item id>)``.
SAME_AS = "same_as"
#: Seconds the drainer sleeps between looks while the channel is not ready or the queue is empty.
IDLE_S = 0.2
#: Seconds before a transient failure is retried.
RETRY_S = 1.0
#: Orders that go after the urgent ones and the probes but ahead of the rest (#929): an event's
#: answer is spent when the event fires, and in livechecks B2 the answers given at the start waited
#: behind about 80 diplomacy answers per country and missed 10 of 16 events.
EARLY_ORDERS = ("answer_events",)
#: While other posts keep coming, one post in this many is a standing answer (#1441). Measured: a
#: first start queues up to 136 answers, and a slow channel posts 0.24 a second (livechecks B2, one
#: about every 4 s), so the last answer is out after 136 x 5 x 4.2 s = 48 minutes at the very worst
#: (about 10 at the busiest rate of the V1-B game, 1.2 a second), while a burst of other orders
#: takes at most a quarter longer. Nothing else waiting, the answers go out at the full rate.
STANDING_EVERY = 5
#: Where the drainer's time goes (#929): ``<run>/live_queue_stats.json``, rewritten at most every
#: STATS_EVERY_S seconds.
STATS_FILE = "live_queue_stats.json"
STATS_EVERY_S = 10.0


@dataclass
class Item:
    """One queued post. ``kind``: ``order`` (a baked order, through Session.deliver_order) or
    ``probe`` (a raw op, through Session.post: the cond op of live_rules)."""
    kind: str
    key: str
    order: dict | None = None
    op: str | None = None
    args: dict = field(default_factory=dict)
    rule: str | None = None
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:10])
    t: float = 0.0
    tries: int = 0
    #: Goes ahead of every probe and ordinary order (#764): an urgent turn's order.
    urgent: bool = False


def supersede_key(order: dict) -> str:
    """The order name plus what it targets: a later order with the same key replaces a queued one
    (a state for a front order, region and mission for an air mission, the family for a
    production target, the directive and its target tag, the group and kind for a steer)."""
    name = str((order or {}).get("name"))
    args = (order or {}).get("arguments") or {}

    def a(key: str) -> str:
        return str(args.get(key, "")).strip().lower()

    if name == "set_front_order":
        return f"{name}|{a('state')}"
    if name == "air_mission":
        return f"{name}|{a('region')}|{a('mission')}"
    if name == "production_target":
        return f"{name}|{a('equipment')}"
    if name == "construction_target":
        return f"{name}|{a('building')}"
    if name == "set_ai_directive":
        # directives add up per target (prepare_war and invade POL both stand): one replaces
        # only the same directive on the same target
        return f"{name}|{a('target')}|{a('directive')}"
    if name == "set_ai_posture":
        return f"{name}|{a('theater')}"
    if name.startswith("steer_") and name != "steer_research":
        return f"{name}|{a('kind')}|{a('id')}"
    if name == "steer_research":
        return f"{name}|{a('technology')}"
    if name == "set_region_order":
        return f"{name}|{a('region')}"
    if name in ("naval_mission_priority",):
        return f"{name}|{a('mission')}"
    if name in ("naval_invasion_priority", "coast_defense", "navy_reflex"):
        return f"{name}|{a('kind')}|{a('region')}"
    if name == "invasion_sea_control":
        return name
    # Anything else may add up (two identical queue_construction orders are two factories, two
    # recruit_operative orders two agents): it is never replaced, so its key is its own.
    return f"{name}|{uuid.uuid4().hex}"


def standing(item: Item) -> bool:
    """A standing answer of the decision desk (#1441): ``diplomacy_steer`` accept or refuse, for a
    request that may come one day. One in a rule of the plan, or from an urgent turn, was chosen
    for what happens now and keeps its place; so does a ``send``. ``answer_request``, the answer to
    a request that waits, is another order and never in this lane."""
    order = item.order or {}
    return (item.kind == "order" and not item.urgent and not item.rule
            and order.get("name") == "diplomacy_steer"
            and (order.get("arguments") or {}).get("answer") in ("accept", "refuse"))


def _steers(order: dict | None) -> tuple[str, str] | None:
    """The country and the request a ``diplomacy_steer`` is about: one value in the game."""
    if (order or {}).get("name") != "diplomacy_steer":
        return None
    args = order.get("arguments") or {}
    return str(args.get("target", "")).strip().upper(), str(args.get("action", "")).strip().lower()


def same_as(why: str) -> str | None:
    """The item id a drop reason says carries the same order on, or None (a different order
    replaced it). Read by whoever followed the dropped item, also from deliver.jsonl's ``why``."""
    text = str(why or "")
    mark = f"({SAME_AS} "
    at = text.rfind(mark)
    if at < 0:
        return None
    ident = text[at + len(mark):].split(")", 1)[0].strip()
    return ident if ident.isalnum() else None


def _urgent(item: Item) -> bool:
    return item.kind == "order" and (bool(item.urgent)
                                     or str((item.order or {}).get("name")) in PRIORITY_ORDERS)


def _tier(item: Item) -> int:
    """The queue's order, lowest first: urgent orders, probes, event answers, the rest, standing
    answers."""
    if _urgent(item):
        return 0
    if item.kind == "probe":
        return 1
    if str((item.order or {}).get("name")) in EARLY_ORDERS:
        return 2
    return 4 if standing(item) else 3


def clear(run_dir: Path | None) -> None:
    """A fresh launch: the plan the game just read carries every queued order."""
    if run_dir is not None:
        (Path(run_dir) / QUEUE_FILE).unlink(missing_ok=True)


class LiveQueue:
    """The queue and its drainer thread for one country.

    ``session_fn()`` returns the memchannel Session (None while not attached). ``settle(item,
    result) -> bool`` is told every post's result and returns True when the item is done (False:
    a transient failure, retried later). ``on_drop(item, why)`` is told about an item a newer one
    replaced."""

    def __init__(self, tag: str, session_fn: Callable[[], object], *, run_dir: Path | None = None,
                 settle: Callable[[Item, object], bool] | None = None,
                 on_drop: Callable[[Item, str], None] | None = None,
                 timeout_s: float = 30.0, clock: Callable[[], float] = time.time,
                 idle_s: float = IDLE_S, retry_s: float = RETRY_S):
        self.tag = tag.upper()
        self.session_fn = session_fn
        self.run_dir = Path(run_dir) if run_dir else None
        self.settle = settle or (lambda item, result: True)
        self.on_drop = on_drop or (lambda item, why: None)
        self.timeout_s = timeout_s
        self.clock = clock
        self.idle_s, self.retry_s = idle_s, retry_s
        self._lock = threading.RLock()
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.items: list[Item] = []
        #: The item being posted (not in ``items``).
        self.current: Item | None = None
        #: Whether the game has answered ``current``'s post (an ack): it is being settled.
        self._answered = False
        #: When each item of this run was given, by id, on the channel's own clock (#1624:
        #: ``clock`` is the wall's, which steps 15.6 ms at a time on Windows, too coarse to
        #: say whether an order came before a look). None for an item read from the file.
        self._given: dict[str, float] = {}
        self.fine = chanturn.clock
        self._retry_at = 0.0
        #: Posts since the last standing answer, counted while one waits (STANDING_EVERY).
        self._passed_over = 0
        self.done: dict[str, threading.Event] = {}
        self.results: dict[str, object] = {}
        #: Where the drainer's seconds went (#929): ``idle`` by reason while items waited
        #: ("not ready: <status>", "retry backoff"), ``empty``, and the time spent posting and in
        #: the settle callback, with the slowest of each.
        self.stats: dict = {"posts": 0, "post_s": 0.0, "settle_s": 0.0, "empty_s": 0.0,
                            "idle_s": {}, "slowest_post": None, "slowest_settle": None}
        self._idle_why = "empty"
        self._stats_at = 0.0
        self._load()

    # --- storage -----------------------------------------------------------------------------

    def _path(self) -> Path | None:
        return self.run_dir / QUEUE_FILE if self.run_dir else None

    def _load(self) -> None:
        path = self._path()
        if path is None or not path.exists():
            return
        for line in path.read_text(encoding="utf-8").splitlines():
            try:
                raw = json.loads(line)
                self.items.append(Item(**{k: raw[k] for k in Item.__dataclass_fields__ if k in raw}))
            except (ValueError, TypeError, KeyError):
                continue
        self.items.sort(key=standing)       # a file of an older build; the rest keep their order

    def _save(self) -> None:
        path = self._path()
        if path is None:
            return
        rows = ([self.current] if self.current is not None else []) + self.items
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_name(path.name + ".tmp")
            tmp.write_text("".join(json.dumps(asdict(i), default=str) + "\n" for i in rows),
                           encoding="utf-8")
            os.replace(tmp, path)
        except OSError:
            pass

    # --- adding --------------------------------------------------------------------------------

    def put(self, item: Item) -> Item:
        """Queue ``item`` (urgent orders first, then probes, then the other orders, standing answers
        last; a waiting item with the same key is replaced, except a probe or an unchanged standing
        answer, which keep the one already waiting)."""
        item.t = item.t or self.clock()
        with self._lock:
            if item.kind == "probe":
                waiting = next((i for i in self.items if i.kind == "probe" and i.key == item.key
                                and i.op == item.op and i.args == item.args), None)
                if waiting is not None:
                    return waiting          # the same question, already in line: keep its place
            about = _steers(item.order)
            stale = [i for i in self.items if about and standing(i) and _steers(i.order) == about]
            if standing(item):
                waiting = next((i for i in stale if i.order == item.order), None)
                if waiting is not None:
                    return waiting          # the same answer, already in line
            replaced = stale + [i for i in self.items
                              if i.key == item.key and i.kind == item.kind and i not in stale]
            self.items = [i for i in self.items if i not in replaced]
            given = self.fine()
            for old in replaced:
                was = self._given.pop(old.id, None)
                if old.kind == "order" and old.order == item.order:
                    # the same order given again: as old as the first time it was given
                    given = None if was is None or given is None else min(given, was)
            if given is not None:
                self._given[item.id] = given
            tier = _tier(item)
            at = next((n for n, i in enumerate(self.items) if _tier(i) > tier), len(self.items))
            self.items.insert(at, item)
            self.done[item.id] = threading.Event()
            self._save()
        for old in replaced:
            name = item.key.split("|")[0]
            why = f"replaced by a later {name} order"
            if old.kind == "order" and old.order == item.order:
                why = f"replaced by the same {name} order, still queued ({SAME_AS} {item.id})"
            self.on_drop(old, why)
            event = self.done.get(old.id)
            if event is not None:
                event.set()
        self._wake.set()
        return item

    def put_order(self, order: dict, rule: str | None = None, urgent: bool = False) -> Item:
        return self.put(Item("order", supersede_key(order), order=order, rule=rule, urgent=urgent))

    def put_probe(self, op: str, args: dict, key: str, rule: str | None = None) -> Item:
        return self.put(Item("probe", key, op=op, args=dict(args), rule=rule))

    def __len__(self) -> int:
        with self._lock:
            return len(self.items) + (1 if self.current is not None else 0)

    def pending(self, kind: str | None = None) -> list[Item]:
        with self._lock:
            rows = ([self.current] if self.current is not None else []) + list(self.items)
        return [i for i in rows if kind is None or i.kind == kind]

    def given_ago(self, ago: float, first: bool = False) -> list[Item]:
        """The orders given ``ago`` seconds ago or longer that the game has not answered: the
        one being posted and the ones that wait, in the order they will be posted; not the
        decision desk's standing answers. A look that began ``ago`` seconds ago does not
        show what they do, and says so (#1624, world_sight.LiveSight.look). ``first``: only
        the front orders and the urgent ones, which are posted before anything else: such
        a look waits a moment for those."""
        limit = self.fine() - max(0.0, ago)
        with self._lock:
            current = None if self._answered else self.current
            rows = ([current] if current is not None else []) + list(self.items)
            rows = [item for item in rows if self._given.get(item.id, limit) <= limit]
        return [item for item in rows if item.kind == "order" and not standing(item)
                and (not first or _urgent(item))]

    def wait(self, item: Item, timeout: float) -> object | None:
        """The result of ``item`` if it settles within ``timeout`` seconds, else None."""
        event = self.done.get(item.id)
        if event is None or not event.wait(timeout):
            return None
        return self.results.get(item.id)

    # --- draining ------------------------------------------------------------------------------

    def _ready(self) -> bool:
        try:
            session = self.session_fn()
            return bool(session is not None and session.ready(self.tag))
        except Exception:  # noqa: BLE001 - a broken channel is "not ready", never a crash
            return False

    def _status(self) -> str:
        try:
            session = self.session_fn()
            if session is None:
                return "no channel"
            status = getattr(session, "status", None)
            return str(status(self.tag)) if status is not None else "not ready"
        except Exception:  # noqa: BLE001
            return "not ready"

    def step(self) -> bool:
        """Post the head item if the channel is ready. True when something was posted."""
        with self._lock:
            waiting = bool(self.items)
        if self.clock() < self._retry_at:
            self._idle_why = "retry backoff" if waiting else "empty"
            return False
        if not self._ready():
            # the status counts its seconds ("locating (3 s)"): one reason, one key (#929)
            why = re.sub(r"\s*\(\d+ s\)", "", self._status())
            self._idle_why = (f"not ready: {why}"[:80]) if waiting else "empty"
            return False
        with self._lock:
            if not self.items or self.current is not None:
                self._idle_why = "empty"
                return False
            item = self.current = self.items.pop(self._next())
            self._answered = False
        item.tries += 1
        session = self.session_fn()
        began = self.clock()
        try:
            if item.kind == "order" and not standing(item):
                result = session.deliver_order(self.tag, item.order, timeout_s=self.timeout_s)
            else:
                # nobody waits for these on the channel: a look goes ahead of them (#1624)
                with chanturn.background():
                    if item.kind == "order":
                        result = session.deliver_order(self.tag, item.order,
                                                       timeout_s=self.timeout_s)
                    else:
                        result = session.post(self.tag, item.op, item.args,
                                              timeout_s=self.timeout_s)
        except Exception as exc:  # noqa: BLE001
            from .memchannel import NotReady

            result = NotReady(f"{type(exc).__name__}: {exc}")
        # the game has run it: no look waits for it or names it any more (given_ago)
        self._answered = type(result).__name__ == "Ack"
        posted = self.clock()
        try:
            finished = self.settle(item, result)
        except Exception:  # noqa: BLE001 - a callback must never stop the drainer
            # The item is finished all the same, so its order is dropped: say which (#710).
            what = item.order if item.kind == "order" else {"op": item.op, "args": item.args}
            _log.exception("live_queue %s: settling %s %s (%s) raised; the item is dropped: %s",
                           self.tag, item.kind, item.id, item.key,
                           json.dumps(what, default=str, sort_keys=True))
            finished = True
        self._count(item, posted - began, self.clock() - posted)
        with self._lock:
            self.current, self._answered = None, False
            if finished:
                self._given.pop(item.id, None)
                self.results[item.id] = result
                event = self.done.get(item.id)
                if event is not None:
                    event.set()
            else:
                # again at the head; a standing answer at the head of its own lane
                self.items.insert(next((n for n, i in enumerate(self.items) if standing(i)),
                                       len(self.items)) if standing(item) else 0, item)
                self._retry_at = self.clock() + self.retry_s
            self._save()
        return True

    def _next(self) -> int:
        """The place of the item to post now: the head, or the first standing answer when
        STANDING_EVERY - 1 posts have gone ahead of one (#1441)."""
        at = next((n for n, i in enumerate(self.items) if standing(i)), None)
        if at is None or at == 0 or self._passed_over >= STANDING_EVERY - 1:
            self._passed_over = 0
            return at or 0
        self._passed_over += 1
        return 0

    def _count(self, item: Item, post_s: float, settle_s: float) -> None:
        name = str((item.order or {}).get("name") or item.op or "?")
        with self._lock:
            st = self.stats
            st["posts"] += 1
            st["post_s"] += post_s
            st["settle_s"] += settle_s
            for key, took in (("slowest_post", post_s), ("slowest_settle", settle_s)):
                if st[key] is None or took > st[key][0]:
                    st[key] = [round(took, 3), name]

    def _idle(self, seconds: float) -> None:
        with self._lock:
            why = self._idle_why
            if why == "empty":
                self.stats["empty_s"] += seconds
            else:
                idle = self.stats["idle_s"]
                idle[why] = idle.get(why, 0.0) + seconds

    def write_stats(self, force: bool = False) -> None:
        """``<run>/live_queue_stats.json``: the stats, every STATS_EVERY_S at most."""
        now = self.clock()
        if self.run_dir is None or (not force and now - self._stats_at < STATS_EVERY_S):
            return
        self._stats_at = now
        with self._lock:
            st = dict(self.stats, idle_s=dict(self.stats["idle_s"]), waiting=len(self.items))
        for key in ("post_s", "settle_s", "empty_s"):
            st[key] = round(st[key], 1)
        st["idle_s"] = {k: round(v, 1) for k, v in sorted(st["idle_s"].items(), key=lambda kv: -kv[1])}
        try:
            path = self.run_dir / STATS_FILE
            tmp = path.with_name(path.name + ".tmp")
            tmp.write_text(json.dumps(st, indent=1), encoding="utf-8")
            os.replace(tmp, path)
        except OSError:
            pass

    def run(self) -> None:
        while not self._stop.is_set():
            posted = False
            try:
                posted = self.step()
            except Exception:  # noqa: BLE001
                posted = False
            if not posted:
                began = self.clock()
                self._wake.wait(self.idle_s)
                self._wake.clear()
                self._idle(self.clock() - began)
            self.write_stats()

    def start(self) -> LiveQueue:
        if self._thread is None or not self._thread.is_alive():
            self._stop.clear()
            self._thread = threading.Thread(target=self.run, daemon=True, name=f"live-queue-{self.tag}")
            self._thread.start()
        return self

    def stop(self, wait: float = 1.0) -> None:
        """Stop the drainer; wait up to ``wait`` seconds for it to end (an item in flight to the
        game is not cut short: the thread ends once that send returns)."""
        self._stop.set()
        self._wake.set()
        self.write_stats(force=True)
        thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(wait)
