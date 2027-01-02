"""The team of one country, wired to its responder (docs/team-play.md).

:class:`Crew` owns the shared parts (notes, ledger, budget, gate, requests) and a :class:`lane.Lane`
per member. The head of a model's country is the responder's own planner; in a person's country the
head (their chief of staff) is a lane like the others. The responder calls in at a few places:
``route`` for its alerts, ``begin_head`` and ``head_done`` around a planning turn, ``apply`` for what
any turn staged, ``tick``.
"""

from __future__ import annotations

import contextlib
import threading
import time
from collections.abc import Callable
from types import SimpleNamespace

from . import lane as lane_mod
from . import ledger as L
from . import prices, prompts, routing, tool
from .budget import RESOURCES, Budget, Stock, stocks_from_save
from .desk import Desk
from .gate import Gate, Through, Turn, kind_areas
from .roster import HARNESS, HEAD, HEAD_ONLY, PERSON, Roster, deputy
from .state import StateError, TeamState, date_text, hours
from .talk import Talk

#: Ordinary turns of the members a game month, all together (``--team-turns``).
TURNS_PER_MONTH = 6
TICK_S = 1.0
INBOX_KEPT = 20
#: The head's own planning call is given up this long after its deadline.
HEAD_HANG_S = 60.0
#: Codes of the gate that refuse a whole rule when it is staged (the others are judged when an
#: order goes out).
RULE_CODES = ("owner", "ended", "timeline", "moved", "overruled", "seat")


class Screened:
    """What a turn staged, after the team's checks: what ``Responder.apply`` puts in force."""

    def __init__(self, host, changes: dict, refused: list[str]):
        self.host, self._changes, self.refused = host, changes, refused

    def changes(self) -> dict:
        return self._changes


class Crew:
    def __init__(self, responder, roster: Roster, *, turns_per_month: int = TURNS_PER_MONTH,
                 hand_days: int = 60, make: Callable[[str], tuple] | None = None,
                 areas_refused: dict[str, str] | None = None,
                 seat_refusal: Callable[[str, dict | None], str | None] | None = None,
                 wall: Callable[[], float] = time.time, mono: Callable[[], float] = time.monotonic,
                 deadline_s: float = lane_mod.DEADLINE_S, campaign: str | None = None,
                 threaded: bool | None = None, process: dict | None = None):
        from ..responder import _campaign_key

        self.r, self.roster, self.tag = responder, roster, responder.tag
        self.threaded = responder.threaded if threaded is None else threaded
        self.turns_per_month, self.wall, self.mono = turns_per_month, wall, mono
        self.state = TeamState(responder.run_dir, self.tag, roster, clock=wall,
                               campaign=campaign if campaign is not None
                               else (_campaign_key(responder.run_dir) or ""), **(process or {}))
        self.ledger = L.Ledger(responder.run_dir, clock=wall)
        self.stocks: dict[str, Stock] = {}
        self.budget = Budget(self.state, self.ledger, lambda: self.stocks)
        self.talk = Talk(self.state, clock=wall)
        self._seat_refusal = seat_refusal
        #: Areas that may not be handed out here -> why (a person's country, seat.py).
        self.areas_refused = dict(areas_refused or {})
        self.gate = Gate(self.state, self.ledger, self.budget, areas_of=self.areas_of_kind,
                         price=prices.reader(self.tag, responder._compile),
                         seat_refusal=seat_refusal, log=responder._log, hand_days=hand_days, clock=wall)
        self.gate.listeners.append(self._on_order)
        responder.delivery.use_gate(self.gate)
        self._make = make or self._make_member
        self._deadline_s = deadline_s
        self.lanes: dict[str, lane_mod.Lane] = {}
        self._fails = {HEAD: 0}
        self._head_retry: tuple[float, str] | None = None
        self._head_turn: Turn | None = None
        self._head_asked: float | None = None
        self._save_seen = None
        self._person_seen: int | None = None
        self._sweep = threading.Lock()
        #: Turns whose rules are noted and not yet in the plan.
        self._applying = 0
        self._adopted = False
        self._ticked = False
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        #: ``fn(text)``: tells the person. The default goes to their alert feed.
        self.tell = self._tell
        self.save_listeners: list[Callable[[str, int | None], None]] = []
        #: staff.Staff: the person's line to their own models (a person's country only).
        self.staff = None
        #: The decision desk, and who it asks for each kind while the area is a model's.
        self.desk, self._desk_kinds = None, {}
        self._attach(responder)
        for name in ([HEAD] if roster.seat == PERSON else []) + roster.names():
            if name == HEAD or self.state.base_areas(name):
                self._open(name)
        self._recover()

    # --- wiring ----------------------------------------------------------------------------------

    def _attach(self, r) -> None:
        """The responder's own hosts are the head's (the urgent one acts for whoever owns the
        alert)."""
        for host in (r.chat_host, r.plan_host, r.urgent_host):
            if host is not None:
                host.team = Desk(self, HEAD)

        controller = getattr(getattr(r, "fronts", None), "controller", None)
        if getattr(controller, "post", None) is not None:
            controller.post = self._unit_post(controller.post)

    def _unit_post(self, post: Callable) -> Callable:
        """The front desk's unit orders, with the gate before each."""
        from ..baked import Delivered
        from ..micro.tactical import Posted, as_order

        def go(unit):
            kept = []

            def out():
                kept.append(post(unit))
                p = kept[0]
                return Delivered("live" if not p.unavailable else "plan", p.ok, guard=p.guard or
                                 p.unavailable, pending=p.pending, text=p.text)

            said = self.gate.send(as_order(unit), None, out,
                                  lambda text, again: Delivered("refused", False, text=text))
            return kept[0] if kept else Posted(False, guard=True, text=said.text)

        return go

    def attach_desk(self, desk, kinds: dict[str, str] | None = None) -> None:
        """The decision desk posts by routes of its own: the gate goes before each, and it asks for
        no choice of an area the person runs. ``kinds``: who chooses each kind while its area is a
        model's (default: as the desk is set)."""
        if desk is None:
            return
        self.desk, self._desk_kinds = desk, dict(desk.settings if kinds is None else kinds)
        deliver = self.r.delivery.deliver
        for kind, route in list(desk.routes.items()):
            if route != deliver and not isinstance(route, Through):
                desk.routes[kind] = Through(self.gate, route, direct=self.roster.seat == PERSON)
        self._desk_areas()

    def _desk_areas(self) -> None:
        if self.desk is None:
            return
        from ..control_profile import DECIDE_KINDS
        from ..decisions import GAME_AI

        for kind, was in self._desk_kinds.items():
            now = was if self.runs(DECIDE_KINDS.get(kind, "strategy")) else GAME_AI
            if self.desk.settings.get(kind) == now:
                continue
            self.desk.settings[kind] = now
            reset = getattr(self.desk.routes.get(kind), "reset", None)
            if now == GAME_AI and callable(reset):
                with contextlib.suppress(Exception):
                    reset()                     # what still waited there is forgotten

    def _open(self, name: str) -> lane_mod.Lane:
        member = self.roster.members.get(name)
        lane = self.lanes[name] = lane_mod.Lane(
            self, name, lambda: self._make(name), clock=self.mono,
            deadline_s=(member.deadline_s if member else None) or self._deadline_s)
        return lane

    def _make_member(self, name: str):
        """A member's tool host, tool server and model session."""
        from .. import tools

        r = self.r
        host = r.member_host()
        host.team = Desk(self, name)
        server = config = None
        if r.mcp:
            server = tools.ToolServer(host, toolset="plan")
            config = tools.make_mcp_config(r.run_dir, self.tag, server, name=f"team_{name}")
        system = r.run_dir / f"system_{self.tag}_team_{name}.md"
        system.write_text(prompts.member_text(self, name), encoding="utf-8")
        schema = tool.answer_schema(tools.PLAN_SCHEMA, name, self.roster.seat)
        session = r.session_factory(f"team_{name}", system, r.tree_dir, schema, config)
        if hasattr(r, "llm_health"):
            r._gate_session(session)

        def close() -> None:
            for part in (session, server):
                with contextlib.suppress(Exception):
                    if part is not None:
                        part.close()

        return session, host, close

    def session(self, role: str):
        lane = self.lanes.get(role[5:]) if role.startswith("team_") else None
        return lane.session if lane is not None else None

    def sessions(self) -> list[tuple[str, object]]:
        return [(lane.role, lane.session) for lane in self.lanes.values() if not lane.closed]

    def _recover(self) -> None:
        """What the last process left, said once."""
        s = self.state
        notes = [s.start_note] if s.start_note else []
        for row in self.gate.recovered:
            words = (row.get("order") or {}).get("name")
            notes.append(f"Back after a restart. One order may or may not have gone out: {words} "
                         f"({row['id']}).")
            with s.change():
                self._note(row.get("member"), f"the harness stopped while {row['id']} ({words}) was "
                                              "being sent: look at the next save before you repeat it")
        for text in notes:
            self.tell(text)

    # --- the game --------------------------------------------------------------------------------

    def hour(self) -> int | None:
        """The hour the game stands at (game.log's newest stamp, else the date)."""
        try:
            now = hours(self.r._log_hour()) or hours(self.r._now_date())
        except Exception:  # noqa: BLE001 - an unread clock is an unknown one
            now = None
        return now if now is not None else self.state.hour

    def at_war(self) -> bool:
        return self.r.at_war()

    def offline(self) -> bool:
        return bool(getattr(getattr(self.r, "llm_health", None), "is_offline", False))

    def may_call(self) -> bool:
        health = getattr(self.r, "llm_health", None)
        return not self.offline() or health.probe_due()

    def slot(self):
        return self.r._slot("team")

    def mark(self, kind: str, lane: str, **fields) -> None:
        self.r.mark(kind, lane=f"team_{lane}", **fields)

    @staticmethod
    def areas_of_kind(kind: str, args=None) -> tuple[str, ...]:
        return kind_areas(kind, args)

    def seat_refusal(self, kind: str, args=None) -> str | None:
        return self._seat_refusal(kind, args) if self._seat_refusal is not None else None

    def offered_areas(self, name: str) -> set[str]:
        return {*self.state.areas_of(name), *self.state.base_areas(name)}

    def runs(self, area: str) -> bool:
        """Is the area a model's now? (False: the person's; the harness leaves it alone.)"""
        return self.state.owner(area) != PERSON

    # --- how often -------------------------------------------------------------------------------

    def _member(self, name: str) -> dict:
        return self.state.data["members"].setdefault(name, {})

    def last_turn(self, name: str) -> int | None:
        return (self.state.data["members"].get(name) or {}).get("last")

    def last_seen(self, name: str) -> int | None:
        """The last turn, or when the member was made: quiet time counts from there."""
        row = self.state.data["members"].get(name) or {}
        return row.get("last") or row.get("since")

    def month_open(self) -> bool:
        row = self.state.data["members"].get("*") or {}
        return row.get("month") != self._month() or row.get("turns", 0) < self.turns_per_month

    def _month(self) -> str:
        return date_text(self.hour())[:7]

    # --- alerts ----------------------------------------------------------------------------------

    def route(self, reason: str, alerts, *, whole: bool = False) -> tuple[str | None, list]:
        """Hand each alert to its area's owner. Returns what is left for the head: the reason (None:
        nothing) and its alerts. ``whole``: the reason is not a list of the alerts' texts (an urgent
        turn's follow-up) and goes to every owner as it is."""
        if not alerts:
            return reason, []
        from ..responder import GAME_NEWS

        owners = self.state.owners()
        parts = routing.split(alerts, owners)
        rest = parts.pop(HEAD, [])
        self._head_deputy(rest)
        for name, mine in parts.items():
            lane = self.lanes.get(name)
            if lane is None or lane.closed:
                if name != PERSON:
                    rest += mine
                continue
            why = reason if whole else GAME_NEWS + "; ".join(a.text for a in mine[:6])
            lane.offer(why, mine, urgent=any(a.severity >= 3 for a in mine) or whole)
        if HEAD in self.lanes:                      # a person's chief of staff
            if rest:
                self.lanes[HEAD].offer(GAME_NEWS + "; ".join(a.text for a in rest[:6]), rest,
                                       urgent=any(a.severity >= 3 for a in rest))
            return None, []
        if not rest:
            return None, []
        return reason if whole else GAME_NEWS + "; ".join(a.text for a in rest[:6]), rest

    def _head_deputy(self, alerts) -> None:
        """The head is not answering: its urgent news also goes to a member that is up."""
        if self._fails[HEAD] < lane_mod.DOWN_AFTER or not any(a.severity >= 3 for a in alerts):
            return
        name = deputy(self.roster, [n for n, lane in self.lanes.items() if not lane.down and n != HEAD])
        if name:
            hot = [a for a in alerts if a.severity >= 3]
            self.lanes[name].offer("the head is not answering, and this is urgent: do what your own "
                                   "areas can: " + "; ".join(a.text for a in hot[:4]), hot, urgent=True)

    def begin_urgent(self, alerts) -> Turn:
        """The urgent lane's short turn stands in for the owners of its alerts."""
        owners = list(routing.split(alerts, self.state.owners())) or [HEAD]
        turn = self.gate.begin(owners[0], also=owners[1:], job="")
        self.r.urgent_host.team.turn = turn
        return turn

    # --- the head's planning turn -----------------------------------------------------------------

    def begin_head(self, host=None) -> Turn:
        turn = self.gate.begin(HEAD)
        (host or self.r.plan_host).team.turn = turn
        if host is None:
            self._head_turn = turn
        return turn

    @contextlib.contextmanager
    def head_asked(self):
        """Around the head's model call: a call that never comes back is given up by the tick."""
        self._head_asked = self.mono()
        turn = self._head_turn
        try:
            yield
        finally:
            if self._head_turn is turn:
                self._head_asked = None

    def head_done(self, turn: Turn, job, reply) -> None:
        """After the head's answer (None: it raised)."""
        if turn.ended:
            return
        failed = reply is None or bool(getattr(reply, "is_error", False)
                                       or getattr(reply, "timed_out", False))
        if not failed:
            from ..responder import _parse_answer

            failed = _parse_answer(reply) is None
        if not failed:
            self.answered(HEAD, turn)
            with self.state.change():
                self._clear_inbox(HEAD, turn)
                self._member(HEAD)["last"] = self.hour()
            return
        if self.offline():
            self._head_retry = (self.mono() + lane_mod.RETRY_S, "; ".join(job.reasons)[:400])
            return
        why = getattr(reply, "error", "") or "it gave no usable answer"
        self._head_again(job, why)

    def _head_again(self, job, why: str) -> None:
        n = self._fails[HEAD] = self._fails[HEAD] + 1
        pause = min(lane_mod.RETRY_S * 2 ** (n - 1), lane_mod.RETRY_MAX_S)
        self._head_retry = (self.mono() + pause, "; ".join(job.reasons)[:400] if job else "")
        self.failed(HEAD, why, n)

    def _head_watch(self) -> None:
        since, r = self._head_asked, self.r
        if since is not None and self.mono() - since > r.plan_deadline_s + HEAD_HANG_S:
            turn, self._head_turn, self._head_asked = self._head_turn, None, None
            if turn is not None:
                turn.ended = True
            r.replace_plan_session()
            self._head_again(None, "it did not come back")
        if self._head_retry is not None and self.mono() >= self._head_retry[0] and self.may_call():
            why, self._head_retry = self._head_retry[1], None
            r.queue_plan("your last turn did not finish" + (f"; it was about: {why}" if why else ""))

    # --- putting a turn's work in force -----------------------------------------------------------

    def rule_author(self, rid: str) -> tuple[str | None, list[str]]:
        """``(member, areas)`` of a rule in the plan; ``(None, [])`` for one that does not exist."""
        rule = next((x for x in self.r.plan.get("rules") or [] if isinstance(x, dict)
                     and str(x.get("id")) == str(rid)), None)
        row = self.state.data["rules"].get(str(rid))
        if row is not None and rule is not None:
            return row["member"], list(row["areas"])
        if rule is None:
            return None, []
        areas = self._rule_areas(rule)
        return self.state.owner(areas[0]) if areas else HEAD, areas

    def _rule_areas(self, rule: dict) -> list[str]:
        return list(dict.fromkeys(
            a for o in [*(rule.get("do") or []), *(rule.get("done") or [])] if isinstance(o, dict)
            for a in self.areas_of_kind(str(o.get("name")), o.get("arguments"))[:1]))

    def rules_for(self, name: str) -> list:
        """The rules in force that are ``name``'s to know: by author or by area."""
        from .. import plan_readback

        mine, rules = self.offered_areas(name), []
        for rule in self.r.plan.get("rules") or []:
            if not isinstance(rule, dict):
                continue
            author, areas = self.rule_author(str(rule.get("id")))
            if author == name or (set(areas) & mine):
                rules.append(rule)
        return plan_readback.prompt_rules(rules)

    def screen(self, host, turn: Turn) -> Screened:
        """What of a turn's staged changes may stand. Rules are noted under their author before
        they are put in force, so a take-back meanwhile finds them."""
        changes, refused = host.changes(), list(host.refused)
        if changes.get("say") and self.roster.seat == PERSON:
            changes = {**changes, "say": []}
            refused.append("say: only the person speaks for this country")
        rules, drops = [], []
        names = {turn.member, *turn.also}
        with self.state.change() as s:
            for rule in changes["rules"]:
                rid, why = str(rule.get("id")), None
                for order in rule.get("do") or []:
                    v = self.gate.check(order, rid, turn, dry=True, priced=False)
                    if not v.ok and v.code in RULE_CODES:
                        why = f"{order.get('name')}: {v.why}"
                        s.journal("refused", member=turn.member, order=order, rule=rid, turn=turn.id,
                                  code=v.code, why=v.why)
                        break
                author, areas = self.rule_author(rid)
                if why is None and author not in (None, HEAD, *names) \
                        and turn.member != HEAD and not set(areas) & {
                            a for n in names for a in s.areas_of(n)}:
                    why = f"it is {author}'s rule"
                if why is not None:
                    refused.append(f"rule {rid}: {why}")
                    continue
                areas = self._rule_areas(rule)
                who = next((n for n in (turn.member, *turn.also) if areas and s.owner(areas[0]) == n),
                           turn.member)
                s.data["rules"][rid] = {"member": who, "areas": areas, "hour": s.hour,
                                        "goal": turn.goal, "turn": turn.id}
                rules.append(rule)
            for rid in changes["drop"]:
                author, areas = self.rule_author(str(rid))
                if turn.ended or turn.timeline != s.timeline or turn.stamp != s.stamp(turn.member):
                    refused.append(f"drop {rid}: this turn lost its right to order")
                elif author is None or author in names or turn.member == HEAD \
                        or set(areas) & {a for n in names for a in s.areas_of(n)}:
                    drops.append(rid)
                    s.journal("rule_dropped", member=turn.member, rule=str(rid), turn=turn.id)
                else:
                    refused.append(f"drop {rid}: it is {author}'s rule")
        return Screened(host, {**changes, "rules": rules, "drop": drops}, refused)

    def apply(self, host, why: str, turn: Turn | None = None) -> list[str]:
        """Put what ``host`` staged in force as ``turn`` (None: the head's own small change)."""
        turn = turn or self.gate.turn or self.gate.begin(HEAD)
        self._applying += 1
        try:
            with self.gate.acting(turn):
                report = self.r.apply(self.screen(host, turn), why)
        finally:
            self._applying -= 1
        self.sweep()
        return report

    # --- the members' actions --------------------------------------------------------------------

    def actions(self, name: str, items, turn: Turn | None = None) -> list[str]:
        """The answer's ``team`` list."""
        out = []
        for item in (items if isinstance(items, list) else [])[:12]:
            if isinstance(item, dict):
                ok, text = self.act(name, item, turn)
                out.append(text)
                if not ok:
                    with self.state.change():
                        self._note(name, f"team {item.get('do')}: {text}")
        return out

    def act(self, name: str, args: dict, turn: Turn | None = None) -> tuple[bool, str]:
        """One ``team`` call of ``name``."""
        do = str(args.get("do") or "")
        if do not in tool.words_for(name, self.roster.seat):
            return False, f"{do!r} is not something {name} can do here"
        if turn is not None and (turn.ended or turn.timeline != self.state.timeline):
            return False, "this turn is over"
        try:
            with self.state.change():
                ok, text, after = getattr(self, f"_do_{do}")(name, args, turn)
        except StateError as exc:
            return False, str(exc)
        except (KeyError, TypeError, ValueError) as exc:
            return False, f"{type(exc).__name__}: {exc}"
        self.state.journal("team", member=name, action=args, ok=ok, text=text,
                           turn=turn.id if turn else None)
        for fn in after:
            fn()
        return ok, text

    def _wake(self, name: str, why: str) -> Callable[[], None]:
        """Work that somebody asked for: run once the change is on disk."""
        def go() -> None:
            lane = self.lanes.get(name)
            if lane is not None:
                lane.offer(why, asked=True)
            elif name == HEAD:
                self.r.queue_plan(why)
        return go

    def wake_area(self, area: str, why: str) -> None:
        """News for whoever runs ``area`` (nobody, when that is the person)."""
        owner = self.state.owner(area)
        if owner != PERSON:
            lane = self.lanes.get(owner)
            if lane is not None and not lane.closed:
                lane.offer(why)
            else:
                self.r.queue_plan(why)

    def _do_status(self, name, args, turn):
        return True, self.status_text(), []

    def _do_ask(self, name, args, turn):
        to = str(args.get("to") or "").lower()
        row, text = self.talk.ask(name, to, args.get("what") or args.get("text"), args.get("why"),
                                  args.get("by"), turn.id if turn else None)
        return row is not None, text, [self._wake(to, f"{name} asks you for something")] if row else []

    def _do_answer(self, name, args, turn):
        row, text = self.talk.answer(name, args.get("id"), args.get("answer"), args.get("text", ""))
        if row is None:
            return False, text, []
        words = f"{row['id']} ({row['what'][:120]}): {name} says {row['answer']}" + (
            f", {row['words']}" if row["words"] else "")
        self._note(row["from"], words)
        if row["stage"] == "appealed":
            self._note(row["to"], words)
        return True, text, [self._wake(row["from"], f"{name} answered your request {row['id']}")]

    def _do_appeal(self, name, args, turn):
        row, text = self.talk.appeal(name, args.get("id"), args.get("text", ""))
        after = [self._wake(HEAD, f"{name} appeals to you ({row['id']})")] if row else []
        return row is not None, text, after

    def _do_object(self, name, args, turn):
        row, text = self.talk.object(name, args.get("text") or args.get("why") or "")
        return row is not None, text, [self._wake(HEAD, f"{name} objects to its goal")] if row else []

    def _do_reserve(self, name, args, turn):
        row, text = self.budget.reserve(name, str(args.get("resource")), float(args.get("amount") or 0),
                                        str(args.get("why") or ""), int(args.get("days") or 60))
        after = []
        if row is None and self._rivals(name, str(args.get("resource"))):
            # it does not fit because others hold some: the head may divide it otherwise
            self._note(HEAD, f"{name} could not reserve {args.get('amount')} "
                             f"{RESOURCES.get(args.get('resource'), '')} ({args.get('why') or 'no reason'}): "
                             f"{text}. The earlier reservations stand unless you change the shares")
        return row is not None, text, after

    def _rivals(self, name: str, resource: str) -> bool:
        return bool(self.budget.open_reservations(resource, but=name))

    def _do_release(self, name, args, turn):
        row = next((x for x in self.state.data["reservations"] if x["id"] == str(args.get("id"))
                    and x["state"] == "open" and name in (x["member"], HEAD)), None)
        if row is None:
            return False, f"there is no open reservation {args.get('id')} of yours", []
        row["state"] = "released"
        if row["member"] != name:
            self._note(row["member"], f"the head ended your reservation {row['id']}")
        return True, f"{row['id']} released", []

    def _target(self, args) -> str:
        to = str(args.get("to") or "").lower()
        if to not in self.lanes or to == HEAD:
            raise ValueError(f"to is one of {', '.join(n for n in self.lanes if n != HEAD)}")
        return to

    def _do_goal(self, name, args, turn):
        to, text = self._target(args), " ".join(str(args.get("text") or args.get("what") or "").split())
        if not text:
            return False, "say what the goal is", []
        goal = self.state.set_goal(to, text[:1200], args.get("by"), args.get("priority"), name)
        return True, f"{to} has its goal ({goal['id']})", [self._wake(to, "a new goal from the head")]

    def _do_overrule(self, name, args, turn):
        to, text = self._target(args), " ".join(str(args.get("text") or "").split())
        self.state.bump(to)
        if text:
            self.state.set_goal(to, text[:1200], args.get("by"), args.get("priority") or "high", name)

        def go() -> None:
            self.withdraw(lambda row: row.get("member") == to, "the head overruled it")
            self._wake(to, "the head overruled what you were doing" + (": a new goal" if text else ""))()

        return True, f"{to} is overruled: what it had not sent yet is taken back", [go]

    def _do_cancel(self, name, args, turn):
        ident = str(args.get("id") or "")
        row = self.ledger.get(ident)
        if row is not None:
            if row["state"] not in L.OPEN:
                return False, f"{ident} is {L_WORDS(row['state'])}: it cannot be taken back", []
            return True, f"{ident} is being taken back", [lambda: self.withdraw(
                lambda x: x["id"] == ident, "the head took it back")]
        author, _areas = self.rule_author(ident)
        if author is None:
            return False, f"there is no order or rule {ident}", []
        self._note(author, f"the head dropped your rule {ident}")
        return True, f"rule {ident} is dropped", [lambda: self._drop_rules({ident: None})]

    def _do_take(self, name, args, turn):
        area = str(args.get("area") or "").lower()
        owner = self.state.base_owner(area)
        if area not in self.state.data["areas"] or owner == HEAD:
            return False, f"{area!r} is not an area of a member", []
        until = hours(args.get("until")) if args.get("until") else None
        now = self.state.hour
        if until is None or (now is not None and until <= now):
            until = now + 60 * 24 if now is not None else None
        self.state.set_acting(area, HEAD, "taken", until)
        self._note(owner, f"the head runs {area} itself until {date_text(until)}"
                          + (f": {args.get('why')}" if args.get("why") else ""))
        return True, f"you run {area} until {date_text(until)}", []

    def _do_give(self, name, args, turn):
        area, to = str(args.get("area") or "").lower(), str(args.get("to") or "").lower()
        if area not in self.state.data["areas"] or area in HEAD_ONLY:
            return False, f"{area!r} cannot be given to a member", []
        if to not in self.lanes:
            return False, f"to is one of {', '.join(self.lanes)}", []
        self._give(area, to)
        return True, f"{area} is {to}'s", [self._wake(to, f"the head gave you {area}")]

    def _give(self, area: str, to: str) -> None:
        """Inside a change. A member that is down gets it once it answers."""
        s, before = self.state, self.state.base_owner(area)
        if before == to:
            s.set_acting(area, None)
        else:
            s.set_owner(area, to)
            for row in s.data["rules"].values():
                if area in row["areas"] and row["member"] == before:
                    row["member"] = to
            for name in (before, to):
                if name in self.lanes:
                    self.lanes[name].renew()
        if to in self.lanes and self.lanes[to].down:
            s.set_acting(area, HEAD, "down")

    def _do_share(self, name, args, turn):
        resource, to = str(args.get("resource")), str(args.get("to") or "").lower()
        if resource not in RESOURCES or to not in [*self.lanes, HEAD]:
            return False, f"share takes a resource ({', '.join(RESOURCES)}) and a member", []
        row = dict(self.state.setting("shares").get(resource) or {})
        percent = float(args.get("percent", 100))
        if percent >= 100:
            row.pop(to, None)
        else:
            row[to] = percent
        self.state.set_setting("shares", resource, row or None)
        return True, f"{to} may use at most {percent:g} percent of the {RESOURCES[resource]}", []

    def _do_floor(self, name, args, turn):
        resource = str(args.get("resource"))
        if resource not in RESOURCES:
            return False, f"floor takes a resource: {', '.join(RESOURCES)}", []
        amount = float(args.get("amount") or 0)
        free = [str(x).lower() for x in args.get("except") or []]
        self.state.set_setting("floors", resource, {"amount": amount, "except": free} if amount else None)
        return True, (f"nobody{' but ' + ', '.join(free) if free else ''} takes the {RESOURCES[resource]} "
                      f"below {amount:g}" if amount else f"no floor for {RESOURCES[resource]}"), []

    # --- taking back and giving ------------------------------------------------------------------

    def withdraw(self, pick, why: str) -> dict:
        queue = getattr(self.r.delivery, "queue", None)
        return self.gate.withdraw(pick, why, queue.cancel if queue is not None else None)

    def take_back(self, areas, why: str = "the person took it back") -> dict:
        """The person runs ``areas`` again, from this moment. ``{"areas", "cancelled", "gone"}``."""
        s, areas = self.state, set(areas)
        with s.change():
            mine = [a for a in areas if s.base_owner(a) != PERSON and a in s.data["areas"]]
            losers = {s.base_owner(a) for a in mine}
            for area in mine:
                s.set_owner(area, PERSON)
            for name in losers:
                if name in self.roster.members and not s.base_areas(name):
                    self.talk.close_for(name, f"{name}'s areas are the person's again")
        if not mine:
            return {"areas": [], "cancelled": [], "gone": []}
        out = self.withdraw(lambda row: set(row.get("areas") or ()) & set(mine), why)
        for name in losers:
            lane = self.lanes.get(name)
            if lane is None or name == HEAD:
                continue
            if s.base_areas(name):
                lane.renew()
            else:
                lane.stop()
        s.journal("take_back", areas=sorted(mine), why=why, cancelled=[r["id"] for r in out["cancelled"]],
                  gone=[r["id"] for r in out["gone"]])
        self.sweep()
        return {"areas": sorted(mine), **out}

    def give(self, name: str, areas) -> list[str]:
        """The person hands ``areas`` to member ``name`` (while playing)."""
        areas = [a for a in areas if a not in self.areas_refused]
        if not areas:
            return []
        with self.state.change() as s:
            for area in areas:
                s.set_owner(area, name)
        lane = self.lanes.get(name)
        if lane is None or lane.closed:
            self.roster.members.setdefault(name, _member(name, tuple(areas)))
            lane = self._open(name)
        else:
            lane.renew()
        self._desk_areas()
        self.state.journal("give", member=name, areas=list(areas))
        lane.offer("the person gave you this area just now: look at it and run it", asked=True)
        return list(areas)

    def sweep(self) -> bool:
        """What stands for an area the person runs, or for a rule that is no longer in the plan, is
        cleared. Run after every change and by every tick, so nothing depends on one moment. False
        when the plan was busy (the next tick does it; the gate refuses such orders meanwhile)."""
        if not self._sweep.acquire(blocking=False):
            return False
        try:
            s, r = self.state, self.r
            theirs = {a for a, who in s.owners().items() if who == PERSON}
            if theirs and self.roster.seat == PERSON:
                self._clear_standing(theirs)
                self._desk_areas()
            if not r._plan_lock.acquire(blocking=False):
                return False
            try:
                rules = [x for x in r.plan.get("rules") or [] if isinstance(x, dict)]
                known = {str(x.get("id")) for x in rules}
                cut = {}
                if theirs and self.roster.seat == PERSON:
                    for rule in rules:
                        gone = [o for o in rule.get("do") or [] if isinstance(o, dict)
                                and set(self.areas_of_kind(str(o.get("name")), o.get("arguments"))[:1])
                                & theirs]
                        if gone:
                            rest = [o for o in rule["do"] if o not in gone]
                            cut[str(rule["id"])] = rest or None
                if cut:
                    self._drop_rules(cut)
                stale = [rid for rid in s.data["rules"] if rid not in known] if not self._applying else []
                if stale:
                    with s.change():
                        for rid in stale:
                            s.data["rules"].pop(rid, None)
            finally:
                r._plan_lock.release()
            return True
        finally:
            self._sweep.release()

    def _drop_rules(self, cut: dict[str, list | None]) -> None:
        """Rules out of the plan and out of force (``None``), or cut down to the orders given."""
        r = self.r
        live = getattr(r, "live_rules", None)
        with r._plan_lock:
            rules = []
            for rule in r.plan.get("rules") or []:
                rid = str(rule.get("id")) if isinstance(rule, dict) else None
                if rid not in cut:
                    rules.append(rule)
                    continue
                if live is not None:
                    held = live.held(rid)
                    live.drop(rid)
                    if live.is_launched(rid):
                        live.drop(rid)          # the mod's copy too
                    if cut[rid] and held:
                        live.add({**rule, "do": cut[rid]})
                if cut[rid]:
                    rules.append({**rule, "do": cut[rid]})
            r._commit_plan({**r.plan, "rules": rules})
        self.state.journal("rules_dropped", rules=sorted(cut), member=HARNESS)

    def _clear_standing(self, areas: set[str]) -> None:
        """Front intents and claims that are posted again by themselves."""
        r = self.r
        if "fronts" in areas and getattr(r, "fronts", None) is not None:
            with r.fronts._lock:
                if r.fronts.book.intents:
                    r.fronts.book.intents.clear()
                    r.fronts.book.save()
        if "projects" in areas:
            from .. import projectcmd

            route = projectcmd.ROUTES.get(self.tag)
            if route is not None and (route.changes or route.waiting):
                route.reset()                       # a start that waits for its facility
        if {"air", "navy"} & areas:
            from .. import airnavy_cmd

            book = getattr(airnavy_cmd.BOOKS.get(self.tag), "book", None)
            if book is not None and book.claims:
                kinds = {k for k, a in (("wing", "air"), ("task_force", "navy")) if a in areas}
                with book.lock:
                    for key in [k for k in book.claims if k[0] in kinds]:
                        del book.claims[key]

    def adopt_rules(self) -> None:
        """After a launch the mod runs the plan's conditional rules by itself, past the gate: they
        are switched off there and judged here instead."""
        r = self.r
        live = getattr(r, "live_rules", None)
        if self._adopted or live is None or not r.delivery.live_ready():
            return
        self._adopted = True
        with r._plan_lock:
            for rule in list(r.plan.get("rules") or []):
                rid = str(rule.get("id")) if isinstance(rule, dict) else ""
                if not rid or not live.is_launched(rid) or _always(rule) or live.check(rule):
                    continue
                live.drop(rid)
                live.add(rule)

    # --- health ----------------------------------------------------------------------------------

    def title(self, name: str) -> str:
        words = {"army": "the army", "air": "the air force", "navy": "the navy", HEAD: "the head",
                 "intelligence": "intelligence", "politics": "politics", "economy": "the economy"}
        if name == HEAD and self.roster.seat == PERSON:
            return "your chief of staff"
        member = self.roster.members.get(name)
        return words.get(name) or (f"the {member.title}" if member and member.title else name)

    def _say(self, name: str, text: str) -> None:
        who = self.title(name)
        self.tell(f"{self.tag}: {who[0].upper()}{who[1:]} {text}")

    def failed(self, name: str, why: str, fails: int) -> None:
        self.state.journal("member_failed", member=name, why=why, fails=fails)
        self.r._log(f"team {self.tag}: {name}: {why} (failure {fails})")
        if fails == 1:
            self._say(name, "stopped answering and is being started again.")
        if fails != lane_mod.DOWN_AFTER:
            return
        if name == HEAD:
            self._say(name, "is still not answering. The others go on with the last goals.")
            return
        self.lanes[name].down = True
        if self._fails[HEAD] >= lane_mod.DOWN_AFTER or (HEAD in self.lanes and self.lanes[HEAD].down):
            self._say(name, "is still not answering, and neither is the head: its standing orders "
                            "keep running, nobody writes new ones.")
        else:
            self._say(name, "is still not answering. " + (
                "Your chief of staff" if self.roster.seat == PERSON else "The head") + " is covering for it.")
        with self.state.change() as s:
            for area in s.base_areas(name):
                if s.data["areas"][area]["acting"] is None:
                    s.set_acting(area, HEAD, "down")
            self._note(HEAD, f"{name} is not answering: you run {', '.join(s.base_areas(name))} until "
                             "it does")
        self._wake(HEAD, f"{name} stopped answering and you cover for it")()

    def answered(self, name: str, turn: Turn) -> None:
        """``name`` gave a usable answer: what the head covered is its own again, and the turn that
        proved it may order there."""
        lane = self.lanes.get(name)
        if name == HEAD and lane is None:
            was, self._fails[HEAD] = self._fails[HEAD], 0
        else:
            was, lane.fails, lane.down = lane.fails, 0, False
            lane.retry_at = float("-inf")
        if name == HEAD:
            self._head_retry = None
        if was >= 1:
            self._say(name, "is back.")
        # read from the notes, not from the count: a restart meanwhile forgot the count
        areas = self.state.data["areas"]
        back = [a for a, row in areas.items() if row["owner"] == name and row["why"] == "down"]
        if not back:
            return
        with self.state.change() as s:
            for area in back:
                s.set_acting(area, None)
                turn.epochs[area] = s.epoch(area)
            for row in s.data["rules"].values():     # what the head wrote there while covering
                if row["member"] == HEAD and row["areas"] and set(row["areas"]) <= set(back):
                    row["member"] = name

    # --- notes, reports, prompts -----------------------------------------------------------------

    def _note(self, name: str | None, text: str) -> None:
        """Inside a change: something for ``name``'s next prompt."""
        if name in (None, PERSON, HARNESS):
            return
        box = self._member(name).setdefault("inbox", [])
        box.append({"hour": self.state.hour, "text": text[:400]})
        del box[:-INBOX_KEPT]

    def inbox(self, name: str) -> list[str]:
        return [f"{x['text']} ({date_text(x['hour'])})" if x["hour"] else x["text"]
                for x in (self.state.data["members"].get(name) or {}).get("inbox") or []]

    def _clear_inbox(self, name: str, turn: Turn | None = None, shown: int | None = None) -> None:
        box = self._member(name).get("inbox") or []
        del box[:len(box) if shown is None else shown]

    def _on_order(self, row: dict, words: str) -> None:
        """An order of ``row['member']`` reached a new state (from the queue's thread)."""
        if row.get("state") in (L.NOT_SHOWN, L.UNKNOWN) and row.get("member"):
            with contextlib.suppress(StateError), self.state.change():
                self._note(row["member"], words)

    def outcomes(self, name: str, most: int = 10) -> list[str]:
        """What became of ``name``'s orders since its last turn, and what is still open."""
        from .gate import STATE_WORDS

        since = float((self.state.data["members"].get(name) or {}).get("told") or 0.0)
        out = []
        for row in self.ledger.rows(timeline=self.state.timeline):
            if row.get("member") != name or (row["ts"] <= since and row["state"] not in L.OPEN):
                continue
            args = (row.get("order") or {}).get("arguments") or {}
            what = " ".join([str((row.get("order") or {}).get("name")),
                             *(f"{k}={v}" for k, v in args.items() if not isinstance(v, (dict, list)))])
            out.append(f"{row['id']} {what[:140]}: {STATE_WORDS.get(row['state'], row['state'])}"
                       + (f" ({row['why'][:160]})" if row.get("why") else ""))
        return out[-most:]

    def summaries(self, but: str = "") -> list[str]:
        out = []
        for name in [*self.roster.names(), HEAD]:
            text = (self.state.data["members"].get(name) or {}).get("summary")
            if name != but and text:
                out.append(f"- {name}: {text}")
        if but != HEAD and HEAD not in self.lanes and self.r.plan.get("summary"):
            out.append(f"- head: {self.r.plan['summary']}")
        return out

    def member_prompt(self, name: str, job, rules_text: str, tree: str) -> tuple[str, dict]:
        with self.state.lock:
            shown = {"inbox": len(self.inbox(name)), "ts": self.wall()}
            return prompts.member_prompt(self, name, job, rules_text, tree), shown

    def turn_began(self, name: str, job) -> None:
        """On disk before the model is asked: a restart takes it up again."""
        with contextlib.suppress(StateError), self.state.change():
            self._member(name)["busy"] = [str(x)[:200] for x in [*job.reasons, *job.lines]][:4]
        self.writing(name, job, True)

    def writing(self, name: str, job, on: bool) -> None:
        """The chat shows that an answer to the person is being written, or no longer."""
        if self.staff is not None and job.lines:
            self.staff.drafting(name, on)

    def turn_done(self, name: str, job, answer: dict | None, applied, shown: dict) -> None:
        """A member's turn ended: noted, counted, its lines sent."""
        self.writing(name, job, False)
        hour = self.hour()
        with self.state.change():
            row = self._member(name)
            row["last"] = hour
            row.pop("busy", None)
            row["told"] = round(shown["ts"], 3)
            self._clear_inbox(name, shown=shown["inbox"])
            if answer and answer.get("summary"):
                row["summary"] = " ".join(str(answer["summary"]).split())[:400]
            if not (job.asked or job.urgent):
                month = self._member("*")
                if month.get("month") != self._month():
                    month.update(month=self._month(), turns=0)
                month["turns"] += 1
        self.mark("applied", name, applied=[str(a)[:160] for a in applied][:12])
        self.state.journal("turn", member=name, job=job.id, tries=job.tries, reasons=job.reasons[:4],
                           applied=[str(a)[:200] for a in applied][:20],
                           summary=(answer or {}).get("summary"))
        self.r._log(f"team {self.tag}: {name}: " + ("; ".join(dict.fromkeys(map(str, applied)))
                                                    or "no change"))
        for line in (answer or {}).get("messages") or []:
            if isinstance(line, dict) and str(line.get("to")).lower() == "person" and line.get("text"):
                self.say(name, str(line["text"]))

    def say(self, name: str, text: str) -> None:
        """A member's line to the person (only a person's own team has one)."""
        if self.staff is not None:
            self.staff.say(name, text)

    def _staff_step(self) -> None:
        if self.staff is not None:
            self.staff.poll()

    def status_text(self) -> str:
        """Who runs what, on which goal, and what is free: for a prompt and for the person."""
        s, out = self.state, []
        with s.lock:
            for name in [*self.roster.names(), HEAD]:
                lane, areas = self.lanes.get(name), s.areas_of(name)
                if name != HEAD and lane is None:
                    continue
                goal = s.goal(name)
                state = " NOT ANSWERING" if (lane.down if lane is not None else
                                             self._fails[HEAD] >= lane_mod.DOWN_AFTER) else ""
                out.append(f"- {name}{state}: {', '.join(areas) or 'nothing'}"
                           + (f"; goal {goal['id']}{' (high)' if goal['priority'] == 'high' else ''}: "
                              f"{goal['text'][:300]}" if goal else ""))
                text = (s.data["members"].get(name) or {}).get("summary")
                if text and name != HEAD:
                    out.append(f"  says: {text}")
            theirs = s.areas_of(PERSON)
            if theirs:
                out.append(f"- the person: {', '.join(theirs)}")
            for area, row in s.data["areas"].items():
                if row["acting"]:
                    out.append(f"- {area}: {row['acting']} stands in for {row['owner']} ({row['why']}"
                               + (f", until {date_text(row['until'])})" if row["until"] else ")"))
            out += ["Shared:", *self.budget.lines(HEAD)] if self.stocks else []
            open_ = [r for r in s.data["requests"] if r["state"] == "open"]
            if open_:
                out += ["Open requests:", *(f"- {self.talk.line(q)} (with {q['to']})" for q in open_)]
        return "\n".join(out)

    def _tell(self, text: str) -> None:
        self.r._push(text, "team", "warn", audience="person" if self.roster.seat == PERSON
                     else "spectate")
        self.r._log(f"team: {text}")

    # --- the tick --------------------------------------------------------------------------------

    def start(self) -> None:
        """Its own thread: a slow pass of the responder's tick must not hold up a watchdog."""
        if self.threaded and self._thread is None:
            self._thread = threading.Thread(target=self._loop, daemon=True, name=f"team-{self.tag}")
            self._thread.start()

    def _loop(self) -> None:
        while not self._stop.wait(TICK_S):
            self.tick()

    def tick(self) -> None:
        for step in (self._staff_step, self._clock_step, self.adopt_rules, self._save_step,
                     self._deadlines, self.sweep, self._head_watch, self._lanes_step):
            try:
                step()
            except Exception as exc:  # noqa: BLE001 - one step must never stop the others
                self.r._log(f"team {self.tag}: {step.__name__}: {type(exc).__name__}: {exc}")
        self.state.beat()

    def _clock_step(self) -> None:
        hour = self.hour()
        was = self.state.hour
        void = self.state.clock_at(hour)
        if void is not None:
            self._rewound(was, void)
        if not self._ticked and hour is not None:
            self._ticked = True
            with self.state.change():
                for name in self.lanes:
                    self._member(name).setdefault("since", hour)
            self._first_turns()

    def _first_turns(self) -> None:
        """A new team's first work: the head of a model's country sets goals; a person's delegates
        look at what they were given. After a restart: what was being worked on, and requests that
        wait for an answer."""
        members = self.state.data["members"]
        if self.roster.seat != PERSON and not any(self.state.data["goals"].values()):
            self.r.queue_plan("your team is ready and waits for its first goals")
        for name, lane in list(self.lanes.items()):
            busy = (members.get(name) or {}).get("busy")
            if self.roster.seat == PERSON and name != HEAD and self.last_turn(name) is None:
                lane.offer("the person gave you this area: look at it and run it", asked=True)
            elif busy:
                lane.offer("the harness stopped during your last turn, which was about: "
                           + "; ".join(busy)[:400], asked=True)
            elif self.talk.waiting_for(name):
                lane.offer("requests wait for your answer", asked=True)
        if HEAD not in self.lanes and self.talk.waiting_for(HEAD):
            self.r.queue_plan("your team waits for your ruling")

    def _rewound(self, was: int | None, void: dict) -> None:
        """An earlier save was loaded."""
        hour = void["to"]
        self.gate.void_after(hour)
        queue = getattr(self.r.delivery, "queue", None)
        if queue is not None:
            items = {i for r in self.ledger.rows(L.VOID) for i in r.get("items") or []}
            queue.cancel(items & {i.id for i in queue.pending()}, "an earlier save was loaded")
        self.stocks = {k: v for k, v in self.stocks.items() if v.hour is not None and v.hour <= hour}
        with self.state.change() as s:
            for row in s.data["members"].values():
                for key in ("last", "since"):
                    if (row.get(key) or 0) > hour:
                        row[key] = hour
                row["inbox"] = [x for x in row.get("inbox") or [] if (x["hour"] or 0) <= hour]
                row.pop("month", None)
                row.pop("turns", None)
            for name in [*self.lanes, HEAD]:
                self._note(name, f"an earlier save was loaded: it is {date_text(hour)} again, and what "
                                 "was done after that has not happened")
        self.tell(f"{self.tag}: An earlier save was loaded ({date_text(hour)}, it was {date_text(was)}). "
                  "The team goes on from its goals of that date.")
        self._wake(HEAD, f"an earlier save was loaded: it is {date_text(hour)} again")()

    def _save_step(self) -> None:
        """The newest save the watch has read: the stock, what it shows of our orders, and what
        changed without us."""
        from .. import hooks

        watch = getattr(self.r.sight, "watch", None) if self.r.sight is not None else None
        context = getattr(watch, "context", None)
        ctx = context() if callable(context) else None
        if ctx is None or not getattr(ctx, "save_path", None):
            return
        key = hooks.save_stamp(ctx)
        if key is None or key == self._save_seen:
            return
        self._save_seen = key
        self.read_save(ctx.text())

    def read_save(self, text: str) -> None:
        found = stocks_from_save(text, self.tag)
        hour = next((x.hour for x in found.values()), None)
        if hour is not None and self.state.hour is not None and hour > self.state.hour + 24 * 40:
            return                                  # a save of a later date than the game: not ours
        with self.state.lock:
            self.stocks = {**self.stocks, **found}
        for fn in list(self.save_listeners):
            fn(text, hour)

    def _deadlines(self) -> None:
        s = self.state
        now = s.hour
        late = any(r["state"] == "open" for r in s.data["requests"] + s.data["reservations"])
        taken = [a for a, row in s.data["areas"].items() if row["why"] == "taken" and row["until"]
                 is not None and now is not None and now >= row["until"]]
        if not late and not taken:
            return
        with s.change():
            for row in self.talk.expire():
                self._note(row["from"], f"{row['id']} ({row['what'][:120]}): no. {row['words']}")
                if row["stage"] == "asked":
                    self._note(row["to"], f"{row['from']}'s request {row['id']} ran out unanswered")
                s.journal("request_expired", id=row["id"], words=row["words"], member=HARNESS)
            for row in self.budget.expire():
                self._note(row["member"], f"your reservation {row['id']} of {row['amount']:g} "
                                          f"{RESOURCES[row['resource']]} ended")
            for area in taken:
                s.set_acting(area, None)
                self._note(s.base_owner(area), f"{area} is yours again")

    def _lanes_step(self) -> None:
        for lane in list(self.lanes.values()):
            if not lane.closed:
                lane.watch()
                lane.quiet_look()
                lane.poll()

    def wait(self, timeout: float = 30.0) -> bool:
        """Until no member works (tests, the rehearsal)."""
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if not any(lane.running for lane in self.lanes.values()):
                return True
            time.sleep(0.01)
        return False

    def close(self) -> None:
        self._stop.set()
        if self.staff is not None:
            self.staff.close()
        closing = [lane.stop() for lane in self.lanes.values() if not lane.closed]
        for thread in closing:
            if thread is not None:
                thread.join(8.0)            # no model process is left behind
        self.state.close()


def L_WORDS(state: str) -> str:
    from .gate import STATE_WORDS

    return STATE_WORDS.get(state, state)


def _member(name: str, areas: tuple[str, ...]):
    from .roster import STANDARD, Member

    return Member(name, areas, STANDARD[name][1] if name in STANDARD else "")


def _always(rule: dict) -> bool:
    from .. import baked

    return baked.live_eligible(rule)


__all__ = ["Crew", "Screened", "SimpleNamespace"]
