"""The intelligence command route (#1075): the agency, its upgrades, the operatives, their
missions and the ciphers, by the commands the intelligence screens post (#1073), and the hold that
keeps the game's AI off that one country's spies meanwhile (#1074).

No effect does any of it at a player's cost (espionage.py), so there is no mod route behind these
orders: each is posted as the screen's own command or refused with the reason. Each order reads a
save written for it, is refused there when the screen would not offer it (spy_plan), and answers
with what the next save shows. That save is the next order's fresh one while it is under
:data:`REUSE_S` old, so a round of orders costs one save each, not two.

**The hold.** An LLM country is an AI country to the engine, whose AI recruits, reassigns
operatives every day and drops operations it scores low. :class:`Holder` asks the DLL to skip the
four AI modules that do so, for this country only, for :data:`HOLD_S` seconds, and asks again
every :data:`BEAT_S`. The rest of the country's AI and every other country are left alone. When the
harness stops, the hold ends by itself and the AI has the spies back. While the hold stands the
older steering orders (``steer_intelligence`` and the rest) are taken off the list, since the AI
they steer is not running; when it is lost they come back.

The layouts are ``static``: nothing is posted, and nothing is held, unless the route was made with
``unproven=True`` (``--command-route intelligence-unproven``) or a rig run has confirmed them.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from pathlib import Path

from . import cmdchannel, spy_ops, spy_plan
from .deskcmd import SAVE, SAVE_WAIT_S, EventRoute, _Route, save_for
from .prodcmd import NotNow

ORDERS = ("run_agency", "hire_operative", "dismiss_operative", "set_operative_mission",
          "run_decryption", "prepare_operation", "crew_operation", "launch_operation",
          "cancel_operation", "change_operation")
OPERATIONS = ORDERS[5:]
COMMANDS = ("CIntelligenceAgencyCreationCommand", "CIntelligenceAgencyCancelCreationCommand",
            "CIntelligenceAgencyQueueUpgradeCommand", "CIntelligenceAgencyCancelUpgradeCommand",
            "CBecomeSpyMasterCommand", "CRecruitOperativeCommand", "CDismissOperativeCommand",
            "CSetOperativeMissionCommand", "CStartStopDecryptionCommand",
            "CActivateActiveDecryptionBonuses", "CCreateOperationCommand",
            "CReserveOperativeForOperationCommand", "CLaunchOperationCommand",
            "CDeleteOperationCommand", "CSetOperationTargetCommand",
            "CSetOperationAutoCommenceCommand", "CSetOperationAutoRepeatCommand",
            "CSetCountryOperationsPriorityCommand",
            "NFactions::CUpdateIntelligenceAdvisorSlotCommand")
#: The orders that steer the AI the hold stops.
STEERS = ("steer_intelligence", "spy_mission", "spy_operation", "agency_upgrade",
          "decrypt_cipher", "recruit_operative")
STEERS_OFF = ("the game's AI does not run your spies in this game, so there is nothing to steer: "
              "you order them yourself (run_agency, hire_operative, set_operative_mission, "
              "run_decryption, prepare_operation)")
REUSE_S = 20.0
HOLD_S, BEAT_S, RETRY_S = 300, 60.0, 15.0
WHAT = "intelligence"
ASKS = "CDiplomaticActionCommand"            # carries the requests to an ally (#1246, #1287)


class Holder:
    """Keeps the AI's hold standing for one country. ``beat()`` is one renewal; ``start()`` runs
    it on a daemon thread."""

    def __init__(self, tag: str, channel: Callable, country: Callable[[], int], *,
                 layouts: dict | None = None, unproven: bool = False, log=None,
                 clock=time.monotonic, ack_s: float = 10.0,
                 on_change: Callable[[bool], None] = lambda held: None):
        self.tag, self.channel, self.country = tag, channel, country
        self.layouts, self.unproven, self.ack_s = layouts, unproven, ack_s
        self._log = log or (lambda message: None)
        self._clock, self._on_change = clock, on_change
        self._until = float("-inf")
        self._told: bool | None = None
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        #: why the last renewal failed ('' when it stood), and the calls held back so far
        self.error, self.skipped = "", 0

    @property
    def held(self) -> bool:
        return self._clock() < self._until

    def _ask(self, seconds: int) -> str:
        channel = self.channel()
        if channel is None:
            return "the command DLL is not in the game"
        recipe = cmdchannel.hold(WHAT, self.country(), seconds, layouts=self.layouts,
                                 allow_static=self.unproven)
        ack = channel.post_wait(recipe, self.ack_s)
        if not ack:
            return "no answer from the command DLL"
        if ack.refused or ack.held is None:
            return ack.refused or "the DLL in the game knows no hold"
        self.skipped = ack.skipped or 0
        return ""

    def beat(self) -> bool:
        """Renew the hold. Whether it stands now (a failed renewal leaves the last one's time)."""
        try:
            self.error = self._ask(HOLD_S)
        except Exception as exc:  # noqa: BLE001 - the AI keeps the spies; said, tried again
            self.error = f"{type(exc).__name__}: {exc}"
        if not self.error:
            self._until = self._clock() + HOLD_S
        if self.held != self._told:
            self._told = self.held
            self._on_change(self.held)
            self._log(f"intelligence {self.tag}: " + (
                "the game's AI is held off this country's spies" if self.held
                else f"the game's AI runs this country's spies ({self.error})"))
        return self.held

    def release(self) -> None:
        """Give the spies back to the AI now."""
        self._stop.set()
        try:
            self._ask(0)
        except Exception as exc:  # noqa: BLE001 - the hold ends by itself
            self._log(f"intelligence {self.tag}: not released ({exc}); the hold ends by itself")
        self._until = float("-inf")
        if self._told:
            self._told = False
            self._on_change(False)

    def start(self) -> None:
        if self._thread is None:
            self._thread = threading.Thread(target=self._run, name=f"spy-hold-{self.tag}",
                                            daemon=True)
            self._thread.start()

    def _run(self) -> None:
        while not self._stop.is_set():
            self.beat()
            self._stop.wait(RETRY_S if self.error else BEAT_S)


class _Stop(Exception):
    """A command that did not go in: the words, and how Delivered marks it."""

    def __init__(self, why: str, **how):
        super().__init__(why)
        self.how = how


class SpyRoute(_Route):
    """``route(order, rule) -> Delivered`` for :data:`ORDERS` (baked.Delivery.command_routes)."""

    kind = "intelligence"
    needed = (SAVE,)

    def __init__(self, tag: str, mod: Callable, channel: Callable, autosave: Path,
                 indexes: Callable[[], dict[str, int]], index, *,
                 save_wait_s: float = SAVE_WAIT_S, on_hold: Callable[[bool], None] | None = None,
                 **kw):
        super().__init__(tag, mod, channel, indexes, **kw)
        self.autosave, self.index, self.save_wait_s = Path(autosave), index, save_wait_s
        self._last: tuple[float, spy_plan.World, spy_ops.Board] | None = None
        self.holder = Holder(self.tag, channel, lambda: self._index(self.tag),
                             layouts=self.layouts, unproven=self.unproven, log=self._log,
                             clock=self._clock, ack_s=self.ack_s,
                             on_change=on_hold or (lambda held: None))

    _stamp = EventRoute._stamp
    _save = EventRoute._save

    def usable(self) -> bool:
        """The hold, a save and a mission may be posted in this game. An order whose own command
        is not confirmed says so when it is given (:meth:`_recipe`)."""
        lay = self.layouts if self.layouts is not None else cmdchannel.load_layouts()
        status = ((lay.get("ai_modules") or {}).get(WHAT) or {}).get("status")
        return (all(self._usable(name) for name in ("CSetOperativeMissionCommand", SAVE))
                and (status == "confirmed" or (self.unproven and status == "static")))

    def _asks(self, request: str) -> bool:
        """Whether this request to an ally may be posted here, by its own status. One that is
        confirmed was carried by the diplomacy command, whose own status is about the others."""
        lay = self.layouts if self.layouts is not None else cmdchannel.load_layouts()
        if (lay["commands"].get(ASKS) or {}).get("status") not in ("confirmed", "static"):
            return False
        own = cmdchannel.action_status(request, layouts=self.layouts)
        return own == "confirmed" or (self.unproven and own == "static")

    def master_orders(self) -> tuple[str, ...]:
        """The actions of ``run_agency`` that wait for their own layout and may be posted here."""
        return tuple(action for action, may in (
            ("become_spy_master", self._usable("CBecomeSpyMasterCommand")),
            ("ask_for_spy_master", self._asks(spy_plan.HANDOVER)),
            ("take_faction_post", self._usable("NFactions::CUpdateIntelligenceAdvisorSlotCommand")),
            ("ask_for_faction_post", any(map(self._asks, spy_plan.POST_REQUESTS.values()))),
            ("operations_priority", self._usable("CSetCountryOperationsPriorityCommand")),
            ("appoint_post_advisor", self._names_advisor()),
            ("leave_faction_post", self._usable(
                "NFactions::CRemoveIntelligenceAdvisorFromSlotCommand"))) if may)

    def _names_advisor(self) -> bool:
        """Whether an advisor may go with the post command: the layout of that field has its own
        status (#1300), since a post seen taken without one says nothing about it."""
        name = "NFactions::CUpdateIntelligenceAdvisorSlotCommand"
        own = cmdchannel.object_status(name, "advisor", layouts=self.layouts)
        return self._usable(name) and (own == "confirmed" or (self.unproven and own == "static"))

    def change_orders(self) -> tuple[str, ...]:
        """The changes ``change_operation`` may post here, each by its own layout (#1288)."""
        return tuple(change for change, command in (
            ("move", "CSetOperationTargetCommand"),
            ("auto_launch", "CSetOperationAutoCommenceCommand"),
            ("repeat", "CSetOperationAutoRepeatCommand")) if self._usable(command))

    def offers(self, kind: str) -> bool:
        return self.usable() and (kind != "change_operation" or bool(self.change_orders()))

    def reset(self) -> None:
        self._last = None
        self._said.clear()

    def _world(self, channel, fresh: bool = False) -> tuple[spy_plan.World, spy_ops.Board]:
        if not fresh and self._last is not None and self._clock() - self._last[0] < REUSE_S:
            return self._last[1:]
        self._last = None
        text = save_for(self, channel, fresh=fresh)     # #1572: a read-back is a save of now
        now = self._clock()
        self._last = (now, spy_plan.world(text, self.tag), spy_ops.board(text, self.tag))
        return self._last[1:]

    def _plan(self, name: str, args: dict, world: spy_plan.World) -> tuple[str, dict, str]:
        """``(command, values, what it is in words)``."""
        if name == "run_agency":
            command, values = spy_plan.agency(args, world, self.index)
            if "to" in values:                  # #1246: a request to an ally, not a command of ours
                to = values.pop("to")
                words = " ".join(x for x in (args["action"], args.get("post")
                                             if "post" in args["action"] else "") if x)
                return command, {**values, "actor": self._index(self.tag),
                                 "target": self._index(to)}, f"{words} to {to}"
            detail = {"take_faction_post": "post", "operations_priority": "priority",
                      "appoint_post_advisor": "post", "leave_faction_post": "post"}.get(
                str(args.get("action")))
            return command, values, " ".join(x for x in (
                str(args.get("action")), values.get("upgrade", ""),
                str(args.get(detail)) if detail else "", values.get("advisor", "")) if x)
        if name == "hire_operative":
            command, values, one = spy_plan.hire(args, world)
            return command, values, f"{one.id} {one.name}"
        if name == "dismiss_operative":
            command, values, one = spy_plan.dismiss(args, world)
            return command, values, f"{one.id} {one.name}"
        if name == "set_operative_mission":
            command, values, who = spy_plan.mission(args, world, self.index, self._index)
            return command, values, f"{args.get('mission')}: {', '.join(o.name for o in who)}"
        command, values = spy_plan.cipher(args, world, self._index, self.index)
        return command, values, f"{args.get('action') or 'start'} {args.get('target')}"

    def _recipe(self, command: str, values: dict):
        if command == ASKS:
            if not self._asks(values["action"]):
                raise NotNow(f"the request {values['action']} is not confirmed for this game build")
        elif not self._usable(command):
            raise NotNow(cmdchannel.not_posted(command, self.kind, layouts=self.layouts))
        if values.get("advisor") and not self._names_advisor():
            raise NotNow("naming an advisor for a post is not confirmed for this game build")
        return cmdchannel.recipe_for(command, layouts=self.layouts, allow_static=self.unproven,
                                     class_tests=True, country=self._index(self.tag), **values)

    def _give(self, channel, command: str, values: dict, what: str) -> None:
        """Post one command, or :class:`_Stop` with why it did not go in."""
        recipe = self._recipe(command, values)
        self._last = None                       # whatever happens now, that save is old
        from . import save_guard

        try:
            with save_guard.posting(self.kind):     # #1572: an intelligence post, for the reads
                ack = channel.post_wait(recipe, self.ack_s)
        except (cmdchannel.NotReady, OSError) as exc:
            raise _Stop(f"{what}: not sent: {exc}", guard=True) from exc
        if not ack:
            raise _Stop(f"{what}: sent, not answered yet", pending=True)
        if ack.refused:
            raise _Stop(f"{what} not posted: {ack.refused}")
        if not ack.posted:
            raise _Stop(f"{what} refused by the game's own check" + cmdchannel.said(ack)
                        + _HINT.get(command, ""),
                        guard=True)

    def __call__(self, order: dict, rule: str | None = None):
        from .baked import Delivered

        name = str(order.get("name") or "")
        if name not in ORDERS:
            return self.mod(order, rule)
        args = dict(order.get("arguments") or {})

        def no(why: str, **kw):
            self._log(f"intelligence {self.tag}: {name}: {why}")
            return Delivered("live", False, text=f"{name} {why}", **kw)
        try:
            channel = self._ready()
            if not channel.class_tests_on():
                raise NotNow("the command DLL cannot check the operative it names on this thread "
                             "(#542)", later=True)
            before, board = self._world(channel)
            carry = self._operation if name in OPERATIONS else self._single
            what, ok, says = carry(channel, name, args, before, board)
        except spy_plan.Refused as exc:
            return no(f"refused: {exc}")
        except _Stop as exc:
            return no(str(exc), **exc.how)
        except NotNow as exc:
            return no(f"not posted: {exc}", guard=exc.later)
        except Exception as exc:  # noqa: BLE001 - nothing was sent
            return no(f"not posted: {type(exc).__name__}: {exc}")
        if ok and not self.holder.held:
            says += ("; the game's AI still runs your spies as well in this game and may change "
                     "this")
        text = f"{name} {what}: "
        if ok:
            text += f"posted as the intelligence screen's own command; the next save: {says}"
        else:       # #1237: the game took it, so it is not a failure and not to be sent twice blindly
            text += (f"{UNCONFIRMED}: the game took the command, but the save after it does not show "
                     f"it: {says}. Look at intelligence_agency before you send it again")
        self._log(f"intelligence {self.tag}: {text}")
        return Delivered("live", ok, pending=not ok, text=text)

    def _single(self, channel, name: str, args: dict, before: spy_plan.World,
                board: spy_ops.Board) -> tuple[str, bool, str]:
        """One command and the save after it: ``(what, whether it shows, what shows)``."""
        command, values, what = self._plan(name, args, before)
        self._give(channel, command, values, what)
        try:
            return what, *spy_plan.shown(name, args, before, self._world(channel, fresh=True)[0])
        except Exception as exc:  # noqa: BLE001 - posted all the same
            return what, False, f"the save after it could not be read ({exc})"

    def _operation(self, channel, name: str, args: dict, before: spy_plan.World,
                   board: spy_ops.Board) -> tuple[str, bool, str]:
        """The operation orders. Preparing one is several commands: the operation is created, the
        save names it, then each operative is put in its slot."""
        if name == "change_operation":
            op, command, values = spy_ops.change(args, before, board, self.index)
            what = f"{op.id} {op.kind} against {op.target}: {args.get('change')}"
            self._give(channel, command, {**values, "operation_type": op.type,
                                          "operation_id": op.id}, what)
            try:
                now = self._world(channel, fresh=True)[1].ops.get(op.id)
            except Exception as exc:  # noqa: BLE001 - posted all the same
                return what, False, f"the save after it could not be read ({exc})"
            return what, *spy_ops.changed(args, op, now, self.index)
        if name in ("launch_operation", "cancel_operation"):
            starts = name == "launch_operation"
            op = (spy_ops.launch(args, before, board, self.index) if starts
                  else spy_ops.cancel(args, board))
            what = f"{op.id} {op.kind} against {op.target}"
            self._give(channel, "CLaunchOperationCommand" if starts else "CDeleteOperationCommand",
                       {"operation_type": op.type, "operation_id": op.id}, what)
            try:
                now = self._world(channel, fresh=True)[1].ops.get(op.id)
            except Exception as exc:  # noqa: BLE001 - posted all the same
                return what, False, f"the save after it could not be read ({exc})"
            done = now is not None and now.started if starts else now is None
            return what, done, (f"{op.id} is no longer among your operations" if now is None
                                else f"{op.id} {now.text}")
        if name == "prepare_operation":
            values, who = spy_ops.prepare(args, before, board, self.index, self._index)
            what = f"{args.get('operation')} against {str(args.get('target')).upper()}"
            self._recipe("CReserveOperativeForOperationCommand",   # all of it may go, or none
                         {"slot": 0, "operation_type": 0, "operation_id": 0})
            self._give(channel, "CCreateOperationCommand", values, what)
            try:
                after = self._world(channel, fresh=True)[1]
            except Exception as exc:  # noqa: BLE001 - created all the same
                return what, False, (f"the save after it could not be read ({exc}): see "
                                    "intelligence_agency, then crew_operation for its operatives")
            op = next((o for i, o in after.ops.items() if i not in board.ops
                       and o.kind == args.get("operation")
                       and o.target == str(args.get("target")).upper()), None)
            if op is None:
                return what, False, "no such operation is in preparation"
            seats = list(enumerate(who[:len(op.slots)]))
        else:
            op, seats = spy_ops.crew(args, before, board)
            what = f"{op.id} {op.kind} against {op.target}"
        trouble = ""
        for slot, one in seats:
            try:
                self._give(channel, "CReserveOperativeForOperationCommand",
                           {"operative_type": one.type, "operative_id": one.id, "slot": slot,
                            "resume_mission": 1, "operation_type": op.type,
                            "operation_id": op.id}, f"{one.name} to slot {slot + 1}")
            except (_Stop, NotNow) as exc:
                trouble = f"; {exc}"
                break
        try:
            world, after = (self._world(channel, fresh=bool(seats)))
        except Exception as exc:  # noqa: BLE001 - posted all the same
            return what, False, f"the save after it could not be read ({exc}){trouble}"
        now = after.ops.get(op.id)
        if now is None:
            return what, False, f"operation {op.id} is no longer in preparation{trouble}"
        left = [one.name for _slot, one in seats if one.id not in now.slots]
        says = f"operation {now.id}, {now.text}"
        if left:
            says += f"; not assigned: {', '.join(left)} (crew_operation tries again)"
        lacks = "" if now.started else spy_ops.lacks(now, world, self.index)
        if lacks:
            says += f"; before it can be launched: {lacks}"
        # an operation that was created stands, whoever of its crew is missing
        return what, name == "prepare_operation" or not left, says + trouble


#: An order the game took and no save has shown.
UNCONFIRMED = "sent, not confirmed"

#: What the engine's own check asks that the harness leaves to it.
_HINT = {
    "CIntelligenceAgencyCreationCommand": ": founding takes free civilian factories "
                                          "(AGENCY_CREATION_FACTORIES, 5)",
    "CIntelligenceAgencyQueueUpgradeCommand": ": the upgrade's own condition does not hold",
    "CBecomeSpyMasterCommand": ": it costs political power or faction initiative, or your faction "
                               "has a spy master",
    "CDiplomaticActionCommand": ": the ally may not be asked for that post now",
    "NFactions::CUpdateIntelligenceAdvisorSlotCommand": ": somebody holds the post, or it costs "
                                                        "more faction initiative than you have",
    "CCreateOperationCommand": ": the operation's own conditions do not hold for that target "
                               "(intelligence_agency, id=<operation>)",
    "CLaunchOperationCommand": ": its conditions do not hold now, or its equipment is not all "
                               "there yet",
    "CStartStopDecryptionCommand": ": that cipher cannot be worked on now",
}
