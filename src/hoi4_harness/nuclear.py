"""Nuclear bombs as every player sees them (#818): a drop as it happens, who has dropped one,
and the country's own bombs.

**What the game gives** (1.20, read from the install):

* ``on_nuke_drop`` fires once a bomb lands. Its ``_documentation.md`` entry lists no scopes;
  vanilla's own uses fix them: ROOT is the dropping country (``global.nukecountry = ROOT``) and
  FROM the state hit (``goto_state = FROM``, ``FROM = { state = 378 }``, 00_on_actions.txt). No
  province is passed on, so the line names a state, never a province.
* Every bomb goes through a raid (common/raids/nuclear_raids.txt: ``nuclear_strike`` by air,
  ``nuclear_missile_strike`` from a rocket site, ``nuclear_missile_strike_submarine``); each
  outcome ends in ``launch_nuke`` and puts ``fallout_atomic`` on the state for 180, 365 or 730
  days. A nuclear missile therefore reports as a drop; nothing reports a missile as such.
* The damage (defines NUCLEAR_BOMB_*): units in the province lose 10-90% of strength and
  organisation (thermonuclear 60-90%); the country hit loses up to 20% war support, scaled by the
  province's infrastructure and victory points.

**The mod's line** (mod/llm_bridge/common/on_actions/llm_bridge_on_actions.txt)::

    LLMB|v5|evt|tag=<dropper>|other=<controller>|owner=<owner>|kind=36|state=<id>|detail=<name>|left=<n>

#1449 appends ``|nk=<1|2>``: 2 for a thermonuclear bomb (the state has fallout_thermonuclear
and no fallout_atomic, which a thermonuclear raid removes), 1 otherwise; a line without it is
read as before. ``left`` is num_of_nukes, which counts fission bombs only, after either kind; no trigger
counts thermonuclear bombs, so their stock is the newest save's (note_stock), dated in the line.

It extends the older ``evt|tag=<dropper>|kind=36|detail=nuke`` line (still read: a drop with
no target). ``left`` is the dropper's bombs after this one: shown to the dropper only (no screen
shows another country's stock). The telemetry state line carries the country's own ``nukes``.

Fog: who dropped a bomb on which state is public (the game announces it to everyone); a state's
owner and controller are on the map. Another country's bomb count is never shown.
"""

from __future__ import annotations

import re
import threading
from dataclasses import dataclass

#: The evt kind the mod logs for a drop (adapters/logtail.EVENT_CODES).
KIND = "36"

#: What a drop does, from the game's own files, for the model's line.
EFFECT = ("units in the province lose 10-90% of strength and organisation (thermonuclear 60-90%), "
          "the country hit loses up to 20% war support (more for a province with high "
          "infrastructure and victory points), and the state takes fallout for 180-730 days "
          "(army defence -25%, speed -30%, dig-in -50%, repairs, resources and building -40%)")
#: The same, short, for a line every country gets.
EFFECT_SHORT = "units there lose 10-90% strength and organisation; the country hit loses war support"
#: The thermonuclear bomb's (defines NUCLEAR_BOMB_*: 60-90%, #1449), with 730 days of fallout.
EFFECT_THERMO = ("units in the province lose 60-90% of strength and organisation, the country hit "
                 "loses up to 20% war support (more for a province with high infrastructure and "
                 "victory points), and the state takes thermonuclear fallout for 730 days (army "
                 "defence -50%, speed -65%, dig-in -90%, repairs, resources and building -75%)")
EFFECT_THERMO_SHORT = ("units there lose 60-90% strength and organisation; the country hit loses "
                       "war support")

_TAG = re.compile(r"^[A-Z][A-Z0-9]{2}$")


@dataclass(frozen=True)
class Drop:
    dropper: str
    state: int | None = None
    name: str = ""
    owner: str = ""
    controller: str = ""
    #: The dropper's fission bombs after this one, as the mod read them; None when not read.
    left: int | None = None
    #: True for a thermonuclear bomb (the line's nk=2, #1449).
    thermo: bool = False

    def hits(self, tag: str) -> bool:
        """The bomb fell on a state ``tag`` owns or holds."""
        return bool(tag) and tag in (self.owner, self.controller)

    def targeted(self) -> bool:
        return self.state is not None or bool(self.name)

    def where(self) -> str:
        """``Paris (state 16)``, or what is known of it."""
        if self.name and self.state is not None:
            return f"{self.name} (state {self.state})"
        if self.name:
            return self.name
        return f"state {self.state}" if self.state is not None else "an unnamed state"


def _tag(value: str | None) -> str:
    value = (value or "").strip().upper()
    return value if _TAG.match(value) else ""


def _int(value: str | None) -> int | None:
    try:
        return int(float((value or "").strip()))
    except ValueError:
        return None


def from_fields(f: dict[str, str]) -> Drop | None:
    """The drop an evt line's fields tell, or None when it is not a drop or names no dropper.
    The old mod line (``detail=nuke``, no state) still gives a drop with no target."""
    if f.get("kind", "").strip() != KIND:
        return None
    dropper = _tag(f.get("tag"))
    if not dropper:
        return None
    name = (f.get("detail") or "").strip()
    if name in ("nuke", "0") or name.startswith("["):
        name = ""
    return Drop(dropper, _int(f.get("state")), name, _tag(f.get("owner")), _tag(f.get("other")),
                _int(f.get("left")), _int(f.get("nk")) == 2)


def _whose(d: Drop, me: str) -> str:
    owner, ctl = d.owner, d.controller
    if not owner and not ctl:
        return ""
    if owner and ctl and owner != ctl:
        return (f"owned by {'you' if owner == me else owner}, "
                f"held by {'you' if ctl == me else ctl}")
    tag = owner or ctl
    return "yours" if tag == me else f"{tag}'s"


@dataclass(frozen=True)
class Stock:
    """The thermonuclear bombs one save holds for a country (#1449)."""

    day: str
    #: Free bombs (raid_plan.bomb_counts: those on planned raids already taken off).
    thermo: int
    #: True when the save shows a thermonuclear raid of the country's that has not ended.
    raid_pending: bool = False


#: tag -> the newest save's thermonuclear stock (projects_raids.note_bombs, once per save).
_STOCK: dict[str, Stock] = {}


def note_stock(tag: str, stock: Stock | None) -> None:
    """File what the newest save holds; None (no confirmed count) forgets the older one."""
    with _LOCK:
        if stock is None:
            _STOCK.pop((tag or "").upper(), None)
        else:
            _STOCK[(tag or "").upper()] = stock


def _thermo_words(me: str) -> str:
    stock = _STOCK.get(me)
    if stock is None:
        return (", and your thermonuclear bombs are counted in view=nukes (from the save: the "
                "game gives no count of them at the drop)")
    n = stock.thermo
    out = (f" and {n} thermonuclear bomb{'s' if n != 1 else ''} (as your save of "
           f"{stock.day or 'an unread date'} counts them")
    if n and not stock.raid_pending:
        out += ("; it shows no thermonuclear raid of yours still to fly, so it may still count "
                "the one that just fell")
    return out + ")"


def text(d: Drop, me: str, *, short: bool = False, stock: bool = True) -> str:
    """The line a country reads about a drop: who, on which state, whose it is, what it does."""
    me = (me or "").upper()
    who = "you" if d.dropper == me else d.dropper
    bomb = "a thermonuclear bomb" if d.thermo else "a nuclear bomb"
    if not d.targeted():
        out = f"{who} dropped {bomb} (the line names no target: an older mod)"
    else:
        whose = _whose(d, me)
        out = f"{who} dropped {bomb} on {d.where()}" + (f", {whose}" if whose else "")
    if d.dropper == me and d.left is not None:
        if d.thermo:
            out += f"; you have {d.left} atomic (fission) bomb{'s' if d.left != 1 else ''} left"
            # the drop list of a page is history: today's stock does not belong on its lines
            out += _thermo_words(me) if stock else ""
        else:
            out += f"; you have {d.left} bomb{'s' if d.left != 1 else ''} left"
    if d.targeted():
        if d.thermo:
            out += f" ({EFFECT_THERMO_SHORT if short else EFFECT_THERMO})"
        else:
            out += f" ({EFFECT_SHORT if short else EFFECT})"
    return out


def lane(d: Drop, me: str, interest=(), on_our_side=None, at_war=None) -> str:
    """``urgent`` for a bomb on us or an ally (owner or controller), or one we dropped; ``wake``
    for one an ally dropped or one in a war of ours (dropper, owner or controller at war with us);
    ``note`` for a bomb between others (#937). A player hears of a bomb far from its wars as the
    world hears it, once; it is not a reason to stop the game (perception coverage F4). ``interest``
    is kept for callers and no longer read: another harness country's bomb is not ours."""
    me = (me or "").upper()
    if d.hits(me) or d.dropper == me:
        return "urgent"
    side = on_our_side or (lambda t: t == me)
    for tag in (d.owner, d.controller):
        if tag and tag != d.dropper and side(tag):
            return "urgent"
    war = at_war or (lambda t: False)
    if side(d.dropper) or any(tag and war(tag) for tag in (d.dropper, d.owner, d.controller)):
        return "wake"
    return "note"


# --- the page ---------------------------------------------------------------------------------

_LINE = re.compile(r"LLMB\|v5\|evt\|(?P<rest>[^\r\n]*)")
_STATE = re.compile(r"LLMB\|v5\|state\|(?P<rest>[^\r\n]*)")
_DAY = re.compile(r"\[(\d{3,4})\.(\d{1,2})\.(\d{1,2})(?:\.\d{1,2})?\]")

#: Drops seen in this process, (day, dropper, state, name) -> Drop: the tree keeps only its newest
#: LLMB lines, so a drop from early in a long game would otherwise leave the page.
_SEEN: dict[tuple, Drop] = {}
_LOCK = threading.Lock()


def _fields(rest: str) -> dict[str, str]:
    out = {}
    for part in rest.split("|"):
        key, sep, value = part.partition("=")
        if sep and not value.startswith("["):
            out[key] = value.strip()
    return out


def _day(line: str) -> str:
    m = _DAY.search(line)
    return f"{int(m.group(1)):04d}-{int(m.group(2)):02d}-{int(m.group(3)):02d}" if m else ""


def drops_in(lines) -> list[tuple[str, Drop]]:
    """``(day, Drop)`` for every drop line among ``lines``, oldest first."""
    out = []
    for line in lines or []:
        m = _LINE.search(line or "")
        if not m:
            continue
        d = from_fields(_fields(m.group("rest")))
        if d is not None:
            out.append((_day(line), d))
    return out


def own_bombs(lines, me: str) -> int | None:
    """The newest ``nukes`` of ``me``'s telemetry state line; None when no line carries one."""
    me = (me or "").upper()
    for line in reversed(list(lines or [])):
        m = _STATE.search(line or "")
        if not m:
            continue
        f = _fields(m.group("rest"))
        if _tag(f.get("tag")) != me:
            continue
        n = _int(f.get("nukes"))
        if n is not None:
            return n
    return None


def remember(lines) -> list[tuple[str, Drop]]:
    """File the drops among ``lines`` and return every drop seen, oldest first."""
    with _LOCK:
        for day, d in drops_in(lines):
            _SEEN.setdefault((day, d.dropper, d.state, d.name), d)
        return sorted(((k[0], d) for k, d in _SEEN.items()), key=lambda e: e[0])


def page(tag: str, lines) -> str:
    me = (tag or "").upper()
    seen = remember(lines)
    out = ["# Nuclear weapons", ""]
    mine = own_bombs(lines, me)
    out.append("## Your bombs")
    if mine is None:
        out.append("- not read yet (the telemetry state line carries them with a current mod; "
                   "the `nukes` view reads them from the save)")
    else:
        out.append(f"- {mine} nuclear bomb{'s' if mine != 1 else ''} in stock (the top bar's count)")
    out += ["", "## Countries that have dropped a bomb this game"]
    count: dict[str, int] = {}
    for _when, d in seen:
        count[d.dropper] = count.get(d.dropper, 0) + 1
    if count:
        out += [f"- {'you' if t == me else t}: {n} bomb{'s' if n != 1 else ''} dropped"
                for t, n in sorted(count.items(), key=lambda e: (-e[1], e[0]))]
        out.append("A country that has dropped one has the bomb; no screen shows how many it holds.")
    else:
        out.append("- none seen in the log")
    out += ["", "## Drops, newest first"]
    if seen:
        out += [f"- {day or '?'}: {text(d, me, short=True, stock=False)}" for day, d in reversed(seen[-40:])]
    else:
        out.append("- none")
    out += ["", "## What a bomb does", f"- {EFFECT}.",
            "- The game names the state hit, not the province."]
    return "\n".join(out)


def nuclear_page(ctx) -> str:
    """``world/nuclear.md`` (world tree)."""
    return page(str(getattr(ctx, "tag", "") or ""), getattr(ctx, "log_lines", None) or [])


# --- the running game without a new mod line: the save's fallout -------------------------------
#
# A game started before the mod's new line logs only ``tag=<dropper>|kind=36|detail=nuke`` (seen
# live on 1.20, HAI 1940-07-07): on_actions load at game start. Every 1.20 bomb is a raid whose
# outcomes put ``fallout_atomic`` on the state hit (common/raids/nuclear_raids.txt), so the next
# save names the state. The token is searched for by name inside each state block of the save's
# ``states={`` section; its exact place inside the block is not relied on.

FALLOUT = "fallout_atomic"
_STATE_HEAD = re.compile(r"\n\t(\d+)=\{")
_OWNER = re.compile(r'\n\t\towner="([A-Z0-9]{3})"')
_CONTROLLER = re.compile(r'\n\t\tcontroller="([A-Z0-9]{3})"')


def fallout_states(save_text: str) -> dict[int, tuple[str, str]]:
    """State id -> (owner, controller) for every state the save shows with fallout_atomic."""
    text = save_text or ""
    if FALLOUT not in text:
        return {}
    start = text.find("\nstates={")
    if start < 0:
        return {}
    end = text.find("\n}", start + 9)
    end = end if end > 0 else len(text)
    out: dict[int, tuple[str, str]] = {}
    at = text.find(FALLOUT, start, end)
    while at >= 0:
        back = text.rfind("\n\t", start, at)
        while back >= 0 and not _STATE_HEAD.match(text, back):
            back = text.rfind("\n\t", start, back)
        head = _STATE_HEAD.match(text, back) if back >= 0 else None
        if head is None:
            break
        close = text.find("\n\t}", head.end(), end)
        close = close if close > 0 else end
        block = text[head.start():close]
        owner = _OWNER.search(block)
        ctl = _CONTROLLER.search(block)
        own = owner.group(1) if owner else ""
        out[int(head.group(1))] = (own, ctl.group(1) if ctl else own)
        at = text.find(FALLOUT, close, end)
    return out


def untargeted_text(dropper: str, me: str, at_war: bool) -> str:
    """The line for the old mod line (no target): the save names the state later."""
    me = (me or "").upper()
    who = "you" if dropper == me else dropper
    out = f"{who} dropped a nuclear bomb"
    if at_war and dropper != me:
        out += (" and is at war with you: it may have hit your land (the game's line in this "
                "session names no target; the next save names the state hit)")
    else:
        out += " (the game's line in this session names no target; the next save names the state hit)"
    return out
