"""Direct research (#1089): a technology put in one of the country's research slots, by the
command a click in the research screen posts (``CSetResearchCommand``), through the command DLL.

``steer_research`` only makes the game's AI prefer a technology when a slot next frees. The
command names the technology and the slot and takes effect now, at what the screen charges: the
research slot, and the research bonuses that apply (used up as a click uses them).

**The game's AI and the pick.** The AI still runs the country's research beside the order. Read
from the executable, it never replaces what runs in a slot: its research minister (0x13a59a0)
skips every slot with a technology in it and only fills empty ones. So a pick stands until it is
researched. What the AI does take is a slot that has emptied, at once; the next technology is then
either named ahead (``steer_research``), or put in that slot over the AI's choice.

**Changing a slot.** The command takes a busy slot as well (the screen's "Are you sure you want to
research ... instead of ..." is only its window), and the days the slot had saved move to the new
technology. The route does it only when the order names the slot.

**What is refused here, before anything is posted**, from a save asked for now: a technology the
playset does not have, one that is researched, under way, locked or excluded, and a slot the country
does not have. The engine's own check (vtable +0x48) decides the rest, the technology's own
conditions among them. No effect puts a technology in a slot, so there is no mod route behind this
one. The experience a mod's technology may cost to unlock is never paid by this order. Evidence and the
rig run: docs/research-commands.md.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from . import cmdchannel, hooks, tech_view
from . import savescan as S
from .deskcmd import SAVE, SAVE_WAIT_S, EventRoute, Refused, _country, _Route
from .prodcmd import NotNow

RESEARCH = "CSetResearchCommand"
ORDER = "set_research"


def _running(row: dict) -> str:
    return "empty" if row.get("empty") else f"{row['technology']} ({row['points']:g} points so far)"


def plan(args: dict, text: str, tag: str, techs: dict, index=None) -> tuple[dict, str]:
    """``(the command's technology and slot, what the order does in words)`` for an order against
    a save's ``text``; :class:`Refused` when the research screen would not offer it."""
    tech = str(args.get("technology") or "")
    spec = techs.get(tech)
    if spec is None:
        raise Refused(f"there is no technology {tech!r} in this playset")
    block = S.SaveScan(text).country(tag, "technology") or {}
    rows = tech_view.slots(block, text, _country(text, tag))
    if not rows:
        raise Refused(f"the save shows no research slots for {tag}")
    listed = "; ".join(f"slot {r['slot']}: {_running(r)}" for r in rows)
    here = next((r["slot"] for r in rows if r.get("technology") == tech), None)
    if here:
        raise Refused(f"it is under way already in slot {here}")
    state = tech_view._state(tech, spec, *tech_view._states(block))      # noqa: SLF001
    if state != "open":
        raise Refused(f"it is {state}")
    slot = args.get("slot")
    if slot is None:
        row = next((r for r in rows if r.get("empty")), None)
        if row is None:
            raise Refused(f"every slot is busy ({listed}): name the slot to change, or steer_research "
                          "it for the next one that frees")
    elif isinstance(slot, bool) or not isinstance(slot, int) or not 1 <= slot <= len(rows):
        raise Refused(f"slot is 1 to {len(rows)}, got {slot!r} ({listed})")
    else:
        row = rows[slot - 1]
    bonus = args.get("use_bonus") is not False
    own = tech_view.applying(tech_view.bonuses(block, index), tech, spec) if bonus else []
    price = tech_view.price(spec, tech_view.save_date(text), own)
    words = f"in slot {row['slot']}"
    if not row.get("empty"):
        words += f", instead of {_running(row)}"
    if "points_needed_today" in price:
        words += f"; it needs {price['points_needed_today']} points"
        if price.get("ahead_penalty"):
            words += (f" today ({price['years_ahead']} years ahead of its time: {price['ahead_penalty']}, "
                      "less every day)")
    if own:
        words += "; bonuses that apply: " + ", ".join(
            f"{b['from']} " + (f"+{b['percent']}%" if "percent" in b
                               else f"-{abs(b['cost_reduction_percent'])}% cost") for b in own)
    return {"technology": tech, "slot": row["slot"] - 1, "use_bonus": int(bonus)}, words


class ResearchRoute(_Route):
    """``route(order, rule) -> Delivered`` for ``set_research`` (Delivery.command_routes). The
    command goes alone: with no mod route behind it, an order that cannot be posted is refused
    with the reason."""

    kind = "research"
    needed = (RESEARCH, SAVE)

    def __init__(self, tag: str, channel: Callable, autosave: Path,
                 indexes: Callable[[], dict[str, int]], techs: Callable[[], dict], index=None, *,
                 save_wait_s: float = SAVE_WAIT_S, **kw):
        super().__init__(tag, lambda order, rule=None: None, channel, indexes, **kw)
        self.autosave, self.techs, self.index = Path(autosave), techs, index
        self.save_wait_s = save_wait_s

    _stamp = EventRoute._stamp
    _save = EventRoute._save

    def usable(self) -> bool:
        return all(self._usable(name) for name in self.needed)

    def __call__(self, order: dict, rule: str | None = None):
        from .baked import Delivered

        args = dict((order or {}).get("arguments") or {})
        what = f"{ORDER} {args.get('technology')}"
        try:
            channel = self._ready()
            values, words = plan(args, self._save(channel), self.tag, self.techs() or {}, self.index)
            # quiet: the interface only (the research view does not open by itself)
            ack = self._post(channel, RESEARCH, country=self._index(self.tag), use_experience=0,
                             quiet=1, **values)
        except Refused as exc:
            self._log(f"research {self.tag}: {what}: {exc}; nothing posted")
            return Delivered("live", False, text=f"{what} refused: {exc}")
        except NotNow as exc:
            if exc.later:
                self._log(f"research {self.tag}: {what}: {exc}")
            else:
                self._once(str(exc))
            return Delivered("live", False, guard=exc.later,
                             text=f"{what} not carried: {exc}. steer_research asks the game's AI for "
                                  "it when a slot frees")
        except Exception as exc:  # noqa: BLE001 - said, and nothing else carries it
            self._log(f"research {self.tag}: {what} failed: {type(exc).__name__}: {exc}")
            return Delivered("live", False, text=f"{what} not carried: {type(exc).__name__}: {exc}")
        if ack.refused or not ack.posted:
            why = ack.refused or "refused by the game's own check" + cmdchannel.said(ack)
            self._log(f"research {self.tag}: {what} not posted: {why}")
            return Delivered("live", False, guard=not ack.refused, text=f"{what}: {why}")
        self._log(f"research {self.tag}: {what} posted, {words}")
        return Delivered("live", True, text=f"{what}: {words}. Posted as the research screen's own "
                                             "command; the next save shows it")


@hooks.order(
    ORDER,
    "Research a technology now, as a click in the research screen does (DLL): in the slot you name, or "
    "in the first empty one. slot: 1 is the first (view research_slots lists them in order). Naming "
    "a busy slot changes it: what ran there stops, and the days the slot had saved move to the new "
    "technology. Research bonuses that apply are used up, as by a click, unless use_bonus is false. "
    "Look at view tech id=<technology> first: the points it needs today, the penalty when it is ahead "
    "of its time and the bonuses. The game's AI never replaces a technology under way, so your pick "
    "stands until it is researched; but the AI fills a slot the moment it empties, so name what "
    "comes next with steer_research, or change the slot after. Refused with the reason when the "
    "screen would not offer it.",
    {"type": "object", "properties": {
        "technology": {"type": "string", "description": "Technology id."},
        "slot": {"type": "integer", "minimum": 1, "description": "The research slot, from 1."},
        "use_bonus": {"type": "boolean", "description": "Use the research bonuses that apply "
                                                        "(default true)."}},
     "required": ["technology"]})
def set_research(args: dict, tag: str, index) -> list[str]:
    # ResearchRoute carries the order; this body is reached only without it.
    raise hooks.OrderError(
        "set_research goes only through the research screen's own command (the command DLL, "
        "research=command; its layout is not confirmed, so also unproven=research), and this game has "
        "no such route. steer_research asks the game's AI for the technology when a slot frees")
