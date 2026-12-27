"""Offices held by ideas: a conversion mod's ministers, chiefs of staff and manufacturers (#1099
audit, KaiserreduX).

Vanilla 1.20 fills its politics screen's advisor slots with characters (common/characters,
picks.py kind ``a``). A mod may fill slots with ideas instead: ``common/idea_tags`` gives a
category ``slot = <name>`` entries (not ``character_slot``), and ``common/ideas`` lists the ideas
of each slot under the slot's name. KaiserreduX has three such categories:

* ``minister`` (head_of_government, person_of_influence x3): every idea's ``available`` is
  ``always = no``. The screen shows them but no player can pick one; the mod's own scripts set
  them (an election, a focus, an event, a change of government). So they are shown, never ordered.
* ``military_staff`` (chief_of_staff, chief_of_army, chief_of_navy, chief_of_air_force) and
  ``research_production`` (the manufacturers, ``designer = yes``): picked on the screen for the
  category's cost in political power, dismissed at its ``removal_cost``.

Everything here is found by those properties (a non-law, non-hidden category with ``slot``
entries; an idea group named after one of its slots), never by the mod's names, so another
conversion with idea-held offices works the same way. Vanilla has none: nothing changes there.

The price is the screen's: base cost (the idea's ``cost``, else its category's) times one plus
the slot's ``<slot>_cost_factor`` (modifiers_documentation.md ``<IdeaGroup>_cost_factor``, whose
modified types are the idea groups; KaiserreduX's own files use chief_of_staff_cost_factor and
tank_manufacturer_cost_factor), read and charged by policy_effects.advisor_price as for an
advisor (#487). A replace checks every condition and the price first, then removes the holder,
adds the new idea and charges once, in one effect: a refused guard changes nothing, so the slot
is never left empty.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from . import hooks
from . import savescan as SC

_WORD = re.compile(r"^[A-Za-z0-9_]+$")
_FIXED = re.compile(r"^(?:custom_trigger_tooltip = \{ tooltip = \w+ )?always = no(?: \})?$")
_ADD_IDEAS = re.compile(r"\badd_ideas\s*=\s*(\{[^{}]*\}|[A-Za-z0-9_]+)")
#: Where a mod's own scripts set an office (a player influences these the way a human does).
SET_BY_FOLDERS = (("common/national_focus", "a national focus"), ("events", "an event"),
                  ("common/decisions", "a decision"), ("common/scripted_effects", "a scripted effect"),
                  ("history/countries", "the start's history"))


def _from_is_root(nodes):
    """An idea's conditions with FROM read as the country (ROOT). An idea is only ever added to
    the country whose screen offers it, and the games' own files use FROM that way: KaiserreduX's
    generic chiefs of staff are ``visible = { FROM = { NOT = { has_country_flag = is_wonderland } } }``
    (common/ideas/Staff_ministers.txt) and vanilla's BRA_bernadini_manufacturer pairs
    ``allowed = { tag = BRA }`` with ``FROM = { NOT = { original_tag = BRA } }`` (brazil.txt),
    which only a country that took the tag over meets. PREV stays unreadable (refused)."""
    out = []
    for key, op, value in nodes:
        key = "ROOT" if key == "FROM" else key
        if isinstance(value, list):
            value = _from_is_root(value)
        elif value == "FROM":
            value = "ROOT"
        out.append((key, op, value))
    return out


@dataclass
class Slot:
    name: str               # the slot (the idea group in common/ideas)
    category: str           # its category in common/idea_tags
    count: int              # how many of it the category has
    cost: float | None      # the category's cost
    removal_cost: float | None


@dataclass
class Office:
    id: str
    slot: str
    category: str
    cost: float | None
    conditions: dict = field(default_factory=dict)
    #: Why no player can pick it ("" when the screen lets one, its conditions permitting).
    fixed: str = ""
    traits: list = field(default_factory=list)


def slots(index) -> dict[str, Slot]:
    """The slots ideas fill: ``slot = <name>`` of a category that is not hidden, holds no laws
    and is no spirit or national-spirit type (common/idea_tags), in a file a mod defines. The
    install's own file is left out: its idea slots are 1.20's design companies, which vanilla's
    output keeps as it was (whether the 1.20 screen still draws them beside the military-
    industrial organisations is not settled here), so a vanilla playset has no offices."""
    def build(index) -> dict[str, Slot]:
        from .modcontext import script as S

        out: dict[str, Slot] = {}
        game_dir = getattr(index.playset, "game_dir", None)
        game = Path(game_dir).resolve() if game_dir else None
        for path in index.playset.layered("common/idea_tags"):
            if game is not None and Path(path).resolve().is_relative_to(game):
                continue
            for key, _op, body in S.parse(path.read_text(encoding="utf-8-sig", errors="replace")):
                if key != "idea_categories" or not isinstance(body, list):
                    continue
                for cat, _o, spec in body:
                    if not cat or not isinstance(spec, list):
                        continue
                    if (S.text(spec, "hidden") == "yes" or S.text(spec, "type")
                            or S.text(spec, "law") == "yes"):
                        continue
                    names = [v for k, _o2, v in spec if k == "slot" and isinstance(v, str)]
                    for name in names:
                        out[name] = Slot(name, cat, names.count(name), S.number(S.text(spec, "cost")),
                                         S.number(S.text(spec, "removal_cost")))
        return out

    return SC.cached(index, "idea_slots", build)


def offices(index) -> dict[str, Office]:
    """Every idea of a slot :func:`slots` lists, by id (a law group is never one)."""
    def build(index) -> dict[str, Office]:
        from .modcontext import script as S

        known = slots(index)
        out: dict[str, Office] = {}
        if not known:
            return out
        for path in index.playset.layered("common/ideas"):
            for key, _op, body in S.parse(path.read_text(encoding="utf-8-sig", errors="replace")):
                if key != "ideas" or not isinstance(body, list):
                    continue
                for group, _o, spec in body:
                    if group not in known or not isinstance(spec, list) or S.text(spec, "law") == "yes":
                        continue
                    for ident, _o2, idea in spec:
                        if not ident or not isinstance(idea, list) or not _WORD.match(ident):
                            continue
                        cost = S.number(S.text(idea, "cost"))
                        conditions = {k: _from_is_root(S.block(idea, k) or []) for k in
                                      ("allowed", "visible", "available", "allowed_to_remove")}
                        available = " ".join(S.inline(conditions["available"]).split())
                        fixed = ("its available block is always = no: no player picks it on the "
                                 "screen, the game's own scripts set it" if _FIXED.match(available)
                                 else "")
                        out[ident] = Office(ident, group, known[group].category,
                                            cost if cost is not None else known[group].cost,
                                            conditions, fixed, S.bare(S.block(idea, "traits") or []))
        return out

    return SC.cached(index, "idea_offices", build)


def set_by(index) -> dict[str, list[str]]:
    """``{office id: [what sets it]}``: the folders whose script names it in ``add_ideas``."""
    def build(index) -> dict[str, list[str]]:
        known = offices(index)
        out: dict[str, set[str]] = {}
        if not known:
            return {}
        for folder, label in SET_BY_FOLDERS:
            for path in index.playset.layered(folder):
                text = path.read_text(encoding="utf-8-sig", errors="replace")
                if "add_ideas" not in text:
                    continue
                for m in _ADD_IDEAS.finditer(text):
                    for word in re.findall(r"[A-Za-z0-9_]+", m.group(1)):
                        if word in known:
                            out.setdefault(word, set()).add(label)
        return {k: sorted(v) for k, v in out.items()}

    return SC.cached(index, "idea_offices_set_by", build)


def ideology(index, office: Office) -> str:
    """The playset ideology its traits name ("" when none): a minister tied to a party."""
    from .playset_vocab import ideologies

    own = SC.cached(index, "playset_ideologies", lambda i: set(ideologies(i.playset)))
    return next((t for t in office.traits if t in own), "")


# --- the orders -----------------------------------------------------------------------------------


class OfficeError(hooks.OrderError):
    pass


def _find(index, ident: str) -> Office:
    found = offices(index).get(str(ident or ""))
    if found is None:
        raise OfficeError(f"there is no office idea {ident!r} in this playset (view=picks "
                          "id=offices lists them)")
    return found


def _checked(office: Office, tag: str, dlcs) -> None:
    from .modcontext import script as S

    if office.fixed:
        raise OfficeError(f"{office.id}: {office.fixed}")
    if S.tag_truth(office.conditions["allowed"], tag, dlcs) is False:
        raise OfficeError(f"{office.id}: its allowed block rules {tag} out")
    if any(S.mentions(office.conditions[k], {"PREV"}) for k in office.conditions):
        raise OfficeError(f"{office.id}: its conditions read PREV, which a country-scope "
                          "guard cannot copy: pick it on the screen")


def _held_by_others(index, office: Office, tag: str, dlcs) -> list[Office]:
    """The other ideas of the office's slot that ``tag`` could hold (allowed not ruled out)."""
    from .modcontext import script as S

    return sorted((o for o in offices(index).values()
                   if o.slot == office.slot and o.id != office.id
                   and S.tag_truth(o.conditions["allowed"], tag, dlcs) is not False),
                  key=lambda o: o.id)


def free_effect(tag: str, slot: str) -> str:
    return f"llmb_{tag.upper()}_office_free_{slot}"


def can_free_trigger(tag: str, slot: str) -> str:
    return f"llmb_{tag.upper()}_office_can_free_{slot}"


def check_effect(tag: str, slot: str) -> str:
    return f"llmb_{tag.upper()}_office_check_{slot}"


def checkable_slots(index) -> set[str]:
    """Slots with an office a player can pick: their other rows are read on demand."""
    return {o.slot for o in offices(index).values() if not o.fixed}


def effects_file(tag: str) -> str:
    return f"common/scripted_effects/llmb_{tag.upper()}_offices.txt"


def triggers_file(tag: str) -> str:
    return f"common/scripted_triggers/llmb_{tag.upper()}_offices.txt"


def set_lines(index, tag: str, ident: str, replace: str | None = None) -> list[str]:
    """Hire ``ident`` into its slot, replacing the holder (a slot of one) or ``replace`` (one of
    several), at the screen's price behind the idea's own allowed, visible and available. A slot
    of one is emptied by the country's shared effect (:func:`mod_texts`), only after the guard
    (which includes every holder's allowed_to_remove) has held."""
    from .baked_effects import _marker
    from .modcontext import script as S
    from .policy_effects import advisor_price

    tag = tag.upper()
    office = _find(index, ident)
    dlcs = getattr(getattr(index, "playset", None), "dlcs", None)
    _checked(office, tag, dlcs)
    slot = slots(index)[office.slot]
    if office.cost is None or office.cost < 0:
        raise OfficeError(f"{office.id}: its category names no cost, so the screen's price is unknown")
    others = _held_by_others(index, office, tag, dlcs)
    parts = [S.inline(office.conditions["allowed"]), S.inline(office.conditions["visible"]),
             S.inline(office.conditions["available"]), f"NOT = {{ has_idea = {office.id} }}"]
    body: list[str] = []
    swap = (slot.removal_cost or 0) <= 0
    if slot.count == 1:
        if not swap:
            # what the screen charges to swap out a holder with a removal cost is not in the
            # files: the slot must be empty (dismiss first, at its removal cost)
            parts += [f"NOT = {{ has_idea = {o.id} }}" for o in others]
        elif others:
            parts.append(f"{can_free_trigger(tag, office.slot)} = yes")
            body.append(f"{free_effect(tag, office.slot)} = yes")
    elif replace:
        held = next((o for o in others if o.id == replace), None)
        if held is None:
            raise OfficeError(f"{replace!r} is not another {office.slot} idea of {tag}")
        if not swap:
            raise OfficeError(f"{office.slot}: a holder with a removal cost is dismissed first "
                              "(clear_idea_slot), then the free slot is filled")
        parts.append(f"has_idea = {replace}")
        leave = S.inline(held.conditions.get("allowed_to_remove") or [])
        if leave:
            parts.append(leave)
        body.append(f"remove_ideas = {replace}")
    else:
        held = " ".join(f"has_idea = {o.id}" for o in others)
        if held:
            parts.append(f"NOT = {{ count_triggers = {{ amount = {slot.count} {held} }} }}")
    before, can_pay, charge = advisor_price(office.slot, office.cost, inline=True)
    if can_pay:
        parts.append(can_pay)
    guard = " ".join(p for p in parts if p)
    body += [f"add_ideas = {office.id}", charge]
    marker = _marker("set_idea_slot", {"idea": office.id, "replace": replace or ""})
    line = f"if = {{ limit = {{ {guard} }} {' '.join(b for b in body if b)} {marker} }}"
    return [f"{before} {line}".strip()]


def mod_texts(index, tag: str) -> dict[str, str]:
    """The country's shared office effects and triggers, one pair per slot of one: the effect
    removes whichever of the slot's ideas the country holds, the trigger holds when each one it
    holds may be removed (its allowed_to_remove). Nothing in a playset without offices."""
    from .modcontext import script as S

    tag = tag.upper()
    dlcs = getattr(getattr(index, "playset", None), "dlcs", None)
    effects: list[str] = []
    triggers: list[str] = []
    for name, slot in sorted(slots(index).items()):
        if slot.count != 1:
            continue
        ideas = [o for o in offices(index).values() if o.slot == name
                 and S.tag_truth(o.conditions["allowed"], tag, dlcs) is not False]
        if not ideas:
            continue
        ideas.sort(key=lambda o: o.id)
        effects.append(f"{free_effect(tag, name)} = {{")
        effects += [f"\tif = {{ limit = {{ has_idea = {o.id} }} remove_ideas = {o.id} }}" for o in ideas]
        effects.append("}")
        triggers.append(f"{can_free_trigger(tag, name)} = {{")
        leave = [(o.id, S.inline(o.conditions.get("allowed_to_remove") or [])) for o in ideas]
        triggers += [f"\tOR = {{ NOT = {{ has_idea = {i} }} AND = {{ {cond} }} }}"
                     for i, cond in leave if cond]
        triggers += ["\talways = yes", "}"]
    for name in sorted(checkable_slots(index)):
        ideas = sorted((o for o in offices(index).values() if o.slot == name
                        and S.tag_truth(o.conditions["allowed"], tag, dlcs) is not False),
                       key=lambda o: o.id)
        if not ideas:
            continue
        effects.append(f"{check_effect(tag, name)} = {{")
        effects.append("\tset_temp_variable = { llmb_of_n = 0 }")
        for o in ideas:
            line = f"LLMB|v5|office|tag=[ROOT.GetTag]|slot={name}|id={o.id}"
            drawn = " ".join(S.inline(o.conditions[k]) for k in ("allowed", "visible")).strip()
            available = S.inline(o.conditions["available"]).strip()
            effects += [f"\tif = {{ limit = {{ {drawn or 'always = yes'} }}",
                        f'\t\tif = {{ limit = {{ has_idea = {o.id} }} log = "{line}|s=2" }}',
                        f'\t\telse_if = {{ limit = {{ {available or "always = yes"} }} log = "{line}|s=1" }}',
                        f'\t\telse = {{ log = "{line}|s=0" }}',
                        "\t\tadd_to_temp_variable = { llmb_of_n = 1 }",
                        "\t}"]
        effects += [f'\tlog = "LLMB|v5|officeend|tag=[ROOT.GetTag]|slot={name}|n=[?llmb_of_n]"', "}"]
    if not effects:
        return {}
    head = (f"# GENERATED by hoi4-harness (hooks:idea_slots) tag={tag}, from the playset's "
            "common/idea_tags and common/ideas, at install. Do not edit by hand.\n")
    return {effects_file(tag): head + "\n".join(effects) + "\n",
            triggers_file(tag): head + "\n".join(triggers) + "\n"}


@hooks.mod_files
def files(index, tag: str, plan, refused) -> dict[str, str]:
    """Written with every plan: the shared effects the set_idea_slot lines call."""
    if not re.match(r"^[A-Z][A-Z0-9]{2}$", str(tag).upper()) or not hasattr(index, "playset"):
        return {}
    return mod_texts(index, tag)


def clear_lines(index, tag: str, ident: str) -> list[str]:
    """Dismiss ``ident`` at its category's removal cost, behind its allowed_to_remove."""
    from .baked_effects import _marker
    from .modcontext import script as S

    office = _find(index, ident)
    slot = slots(index)[office.slot]
    if slot.removal_cost is None:
        raise OfficeError(f"{office.id}: its category ({slot.category}) names no removal_cost, so "
                          "what the screen charges to dismiss it is unknown")
    if slot.removal_cost < 0:
        raise OfficeError(f"{office.id}: its category ({slot.category}) cannot be emptied on the "
                          "screen (removal_cost -1): replace it instead")
    parts = [f"has_idea = {office.id}", S.inline(office.conditions.get("allowed_to_remove") or [])]
    charge = ""
    if slot.removal_cost:
        parts.append(f"has_political_power > {slot.removal_cost - 0.01:g}")
        charge = f"add_political_power = -{slot.removal_cost:g}"
    guard = " ".join(p for p in parts if p)
    marker = _marker("clear_idea_slot", {"idea": office.id})
    return [f"if = {{ limit = {{ {guard} }} remove_ideas = {office.id} {charge} {marker} }}"
            .replace("  ", " ")]


def _index_of(index):
    if index is not None:
        return index
    from .politics_live import _index

    return _index()


@hooks.order("set_idea_slot",
             "Pick an office held by an idea (a mod's chief of staff, army, navy or air chief, or a "
             "manufacturer) on the politics screen: it replaces the holder of a slot of one, or "
             "`replace` (one of a slot the category has several of), at the screen's price in "
             "political power and behind the idea's own conditions. Ministers the game sets itself "
             "are not offered (view=picks id=offices says which and why).",
             {"type": "object", "required": ["idea"],
              "properties": {"idea": {"type": "string"}, "replace": {"type": "string"}}})
def set_idea_slot(args: dict, tag: str, index) -> list[str]:
    return set_lines(_index_of(index), tag, str(args.get("idea") or ""), args.get("replace") or None)


@hooks.order("clear_idea_slot",
             "Dismiss an office held by an idea, at its category's removal cost (where the screen "
             "lets the slot be emptied).",
             {"type": "object", "required": ["idea"], "properties": {"idea": {"type": "string"}}})
def clear_idea_slot(args: dict, tag: str, index) -> list[str]:
    return clear_lines(_index_of(index), tag, str(args.get("idea") or ""))


# --- the on-demand slot check ---------------------------------------------------------------------

_CHECKS: dict[str, dict[str, tuple[str | None, dict[str, int]]]] = {}
_PENDING: dict[tuple[str, str], list[dict]] = {}
_LINE = re.compile(r"LLMB\|v5\|(office|officeend)\|(.*)$")
_STAMP = re.compile(r"^\[[^\]]*\]\[(?P<y>\d{4})\.(?P<m>\d{1,2})\.(?P<d>\d{1,2})")


def checks_for(tag: str) -> dict[str, tuple[str | None, dict[str, int]]]:
    """``{slot: (game date, {idea: 2 held, 1 can take, 0 greyed out})}`` of the last complete
    check_office_slot run of each slot."""
    return dict(_CHECKS.get(str(tag).upper(), {}))


def reset() -> None:
    _CHECKS.clear()
    _PENDING.clear()


@hooks.news
def news(line: str, tag: str) -> str | None:
    """Gather the lines of an on-demand slot check (the daily pass never writes them)."""
    if "LLMB|v5|office" not in line:
        return None
    m = _LINE.search(line.rstrip("\r\n"))
    if not m:
        return None
    row = dict(part.partition("=")[::2] for part in m.group(2).split("|") if "=" in part)
    me = str(tag).upper()
    if row.get("tag", "").upper() != me or "[" in "".join(row.values()):
        return None
    key = (me, row.get("slot", ""))
    if m.group(1) == "office":
        _PENDING.setdefault(key, []).append(row)
        return None
    rows = _PENDING.pop(key, [])
    try:
        complete = int(float(row.get("n", ""))) == len(rows)
    except ValueError:
        complete = False
    if complete:
        stamp = _STAMP.match(line)
        date = (f"{int(stamp['y']):04d}-{int(stamp['m']):02d}-{int(stamp['d']):02d}"
                if stamp else None)
        states = {}
        for r in rows:
            try:
                states[r.get("id", "?")] = int(r.get("s", "0"))
            except ValueError:
                continue
        _CHECKS.setdefault(me, {})[key[1]] = (date, states)
    return None


def check_lines(index, tag: str, slot: str) -> list[str]:
    if slot not in checkable_slots(index):
        raise OfficeError(f"{slot!r} is no slot with offices a player picks (view=picks "
                          "id=offices lists them)")
    return [f"{check_effect(tag, slot)} = yes"]


@hooks.order("check_office_slot",
             "Read who the screen offers for one office slot (a mod's chief of staff, army, navy or "
             "air chief, or a manufacturer): the daily pass reads only the holder. The answer is "
             "in view=picks id=<slot> once the game has run the check.",
             {"type": "object", "required": ["slot"], "properties": {"slot": {"type": "string"}}})
def check_office_slot(args: dict, tag: str, index) -> list[str]:
    return check_lines(_index_of(index), tag.upper(), str(args.get("slot") or ""))


# --- the live channel (mb_ops collects LIVE_OPS) ---------------------------------------------------


class OfficeOp:
    """A LiveOp-shaped op whose idea table is the bound playset's pickable offices, read when
    mb_ops collects the ops (install time). Empty in vanilla: the op then stays plan-only."""

    repeat = None
    routes = None
    raw = False
    tables: tuple = ()
    cost = None

    def __init__(self, name: str):
        self.name = self.order = name

    @property
    def args_schema(self) -> dict:
        index = _index_of(None)
        if self.name == "check_office_slot":
            slots_ = sorted(checkable_slots(index)) if index is not None else []
            if not slots_:
                raise TypeError("no office slots in this playset")
            return {"slot": {"type": "string", "enum": slots_}}
        ids = sorted(o.id for o in offices(index).values() if not o.fixed) if index is not None else []
        if not ids:
            raise TypeError("no office ideas in this playset")
        return {"idea": {"type": "string", "enum": ids}}

    def effect_body(self, tag: str, args: dict) -> str:
        index = _index_of(None)
        try:
            if self.name == "check_office_slot":
                lines = check_lines(index, tag.upper(), args["slot"])
            elif self.name == "set_idea_slot":
                lines = set_lines(index, tag, args["idea"])
            else:
                lines = clear_lines(index, tag, args["idea"])
        except hooks.OrderError as exc:
            raise ValueError(str(exc)) from exc
        return "\n".join(lines)

    def __repr__(self) -> str:
        return f"OfficeOp({self.name!r})"


LIVE_OPS = [OfficeOp("set_idea_slot"), OfficeOp("clear_idea_slot"), OfficeOp("check_office_slot")]
