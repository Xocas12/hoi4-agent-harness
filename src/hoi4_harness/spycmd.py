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

from . import cmdchannel, spy_plan
from .deskcmd import SAVE, SAVE_WAIT_S, EventRoute, _Route
from .prodcmd import NotNow

ORDERS = ("run_agency", "hire_operative", "dismiss_operative", "set_operative_mission",
          "run_decryption")
COMMANDS = ("CIntelligenceAgencyCreationCommand", "CIntelligenceAgencyCancelCreationCommand",
            "CIntelligenceAgencyQueueUpgradeCommand", "CIntelligenceAgencyCancelUpgradeCommand",
            "CBecomeSpyMasterCommand", "CRecruitOperativeCommand", "CDismissOperativeCommand",
            "CSetOperativeMissionCommand", "CStartStopDecryptionCommand",
            "CActivateActiveDecryptionBonuses")
#: The orders that steer the AI the hold stops.
STEERS = ("steer_intelligence", "spy_mission", "spy_operation", "agency_upgrade",
          "decrypt_cipher", "recruit_operative")
STEERS_OFF = ("the game's AI does not run your spies in this game, so there is nothing to steer: "
              "you order them yourself (run_agency, hire_operative, set_operative_mission, "
              "run_decryption)")
REUSE_S = 20.0
HOLD_S, BEAT_S, RETRY_S = 300, 60.0, 15.0
WHAT = "intelligence"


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
        self._last: tuple[float, spy_plan.World] | None = None
        self.holder = Holder(self.tag, channel, lambda: self._index(self.tag),
                             layouts=self.layouts, unproven=self.unproven, log=self._log,
                             clock=self._clock, ack_s=self.ack_s,
                             on_change=on_hold or (lambda held: None))

    _stamp = EventRoute._stamp
    _save = EventRoute._save

    def usable(self) -> bool:
        """Every command of the route, and the hold, may be posted in this game."""
        lay = self.layouts if self.layouts is not None else cmdchannel.load_layouts()
        status = ((lay.get("ai_modules") or {}).get(WHAT) or {}).get("status")
        return (all(self._usable(name) for name in (*COMMANDS, SAVE))
                and (status == "confirmed" or (self.unproven and status == "static")))

    def reset(self) -> None:
        self._last = None
        self._said.clear()

    def _world(self, channel, fresh: bool = False) -> spy_plan.World:
        if not fresh and self._last is not None and self._clock() - self._last[0] < REUSE_S:
            return self._last[1]
        self._last = None
        text = self._save(channel)
        now = self._clock()
        world = spy_plan.world(text, self.tag)
        self._last = (now, world)
        return world

    def _plan(self, name: str, args: dict, world: spy_plan.World) -> tuple[str, dict, str]:
        """``(command, values, what it is in words)``."""
        if name == "run_agency":
            command, values = spy_plan.agency(args, world, self.index)
            return command, values, " ".join(x for x in (str(args.get("action")),
                                                         values.get("upgrade", "")) if x)
        if name == "hire_operative":
            command, values, one = spy_plan.hire(args, world)
            return command, values, f"{one.id} {one.name}"
        if name == "dismiss_operative":
            command, values, one = spy_plan.dismiss(args, world)
            return command, values, f"{one.id} {one.name}"
        if name == "set_operative_mission":
            command, values, who = spy_plan.mission(args, world, self.index, self._index)
            return command, values, f"{args.get('mission')}: {', '.join(o.name for o in who)}"
        command, values = spy_plan.cipher(args, world, self._index)
        return command, values, f"{args.get('action') or 'start'} {args.get('target')}"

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
            before = self._world(channel)
            command, values, what = self._plan(name, args, before)
            if not self._usable(command):
                raise NotNow(f"{command}'s layout is not confirmed for this game build")
            recipe = cmdchannel.recipe_for(command, layouts=self.layouts,
                                           allow_static=self.unproven, class_tests=True,
                                           country=self._index(self.tag), **values)
        except spy_plan.Refused as exc:
            return no(f"refused: {exc}")
        except NotNow as exc:
            return no(f"not posted: {exc}", guard=exc.later)
        except Exception as exc:  # noqa: BLE001 - nothing was sent
            return no(f"not posted: {type(exc).__name__}: {exc}")
        self._last = None                       # whatever happens now, that save is old
        try:
            ack = channel.post_wait(recipe, self.ack_s)
        except (cmdchannel.NotReady, OSError) as exc:
            return no(f"not sent: {exc}", guard=True)
        if not ack:
            return no(f"{what}: sent, not answered yet", pending=True)
        if ack.refused:
            return no(f"{what} not posted: {ack.refused}")
        if not ack.posted:
            return no(f"{what} refused by the game's own check" + _HINT.get(command, ""), guard=True)
        try:
            ok, says = spy_plan.shown(name, args, before, self._world(channel, fresh=True))
        except Exception as exc:  # noqa: BLE001 - posted all the same
            ok, says = True, f"the save after it could not be read ({exc})"
        if ok and not self.holder.held:
            says += ("; the game's AI still runs your spies as well in this game and may change "
                     "this")
        text = f"{name} {what}: posted as the intelligence screen's own command; the next save: {says}"
        self._log(f"intelligence {self.tag}: {text}")
        return Delivered("live", ok, text=text if ok else f"{text} (it did not take effect)")


#: What the engine's own check asks that the harness leaves to it.
_HINT = {
    "CIntelligenceAgencyCreationCommand": ": founding takes free civilian factories "
                                          "(AGENCY_CREATION_FACTORIES, 5)",
    "CIntelligenceAgencyQueueUpgradeCommand": ": the upgrade's own condition does not hold",
    "CBecomeSpyMasterCommand": ": it costs political power or faction initiative, or your faction "
                               "has a spy master",
    "CStartStopDecryptionCommand": ": that cipher cannot be worked on now",
}
