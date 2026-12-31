"""Division templates in a running game (#1233): ``set_template`` makes, copies, changes and renames a
template by the command the division designer's own save button posts, through the command DLL.

``edit_template`` and ``design_division_template`` reach only the plan written before launch. This
order goes into the game: a save is asked for, the template is found in it by its id, the design is
worked out here, and the DLL (llmb_cmd.c, "division templates") builds the game's command from a copy
of the template with the game's own functions. Off unless asked for: the layouts are ``static``, so
only ``--command-route templates-unproven`` (``templates=command`` with ``unproven=templates``) posts.

**What the designer screen refuses and the command would not.** The command's own check (0x1c37390,
0x1c37540) looks at the experience, a regiment and companies that exclude one another. The rest is the
screen's, so it is asked here, from the save and the playset's files (:func:`plan`): a locked or capped
template (the DLL asks the game as well), the grid's size, one battalion group a column, units that are
not unlocked, whose DLC is off or that go only in an Army HQ, ``divisional = no`` and ``regimental =
no``, a regimental company's groups and the battalions its regiment needs, one company of a type.

**The price.** The game charges a country its AI runs ``NAI.DIVISION_TEMPLATE_XP_COST_FACTOR`` of the
designer's price, and an LLM's country is one. The LLM pays what a person pays: the DLL refuses a
change the full price of which the country does not have, watches the army experience fall when the
game runs the command, and the rest is collected through the mailbox (:func:`charge_body`).
:func:`taken` says which reading is used. The debt is kept in ``<run>/<TAG>_template_orders.json``
before the command is sent, so a restart finds it, and the country variable ``llmb_tpl_paid`` holds the
number of the last order paid in full: it lives and dies with the save, as the template and the
experience do, so a charge sent twice is taken once, and after an earlier save is loaded the same rule
finds whether an order is in that save and unpaid. No template order is taken while one is unpaid.

**The game's AI.** It never changes a template in place: it copies its best match and changes the copy
(common/ai_templates/_documentation.md). :meth:`TemplateRoute.kept` compares every newer save with
what was ordered and logs a template that is no longer as ordered.
"""

from __future__ import annotations

import difflib
import json
import os
import re
import threading
from collections.abc import Callable
from pathlib import Path

from . import cmdchannel, hooks
from . import savescan as S
from . import template_designer as T
from .deskcmd import SAVE, SAVE_WAIT_S, EventRoute, Refused, _Route
from .prodcmd import NotNow

CREATE, UPDATE = "CCreateDivisionTemplateCommand", "CUpdateDivisionTemplateCommand"
ORDER, CHARGE = "set_template", "template_charge"
PAID = "llmb_tpl_paid"
FILE = "template_orders.json"
#: The DLL's price unit: hundred-thousandths of a point of army experience.
UNIT = 100_000
#: How near the experience must have moved to a price for the reading to be that price.
NEAR = UNIT // 2
#: Seconds an order waits for the game to run its command; the tick goes on after that.
APPLY_S = 8.0
#: Seconds after which a command nothing was heard of is looked for in a save (the DLL itself
#: stops watching after 60, llmb_cmd.c TPL_WAIT_MS), and between two saves asked for that.
QUIET_S, SAVES_S = 90.0, 60.0
#: The largest charge the op carries, in hundredths of a point.
CHARGE_MAX = 1_000_000
#: tag -> route, for the responder's tick and the desk's new timeline.
ROUTES: dict[str, TemplateRoute] = {}


# --- the design ---------------------------------------------------------------------------------


def _items(args: dict, key: str, extra: tuple = ()) -> list[dict]:
    """``[{type, count, ...}]`` of an order's list; a bare id counts once."""
    got = args.get(key) or []
    if isinstance(got, (str, dict)):
        got = [got]
    if not isinstance(got, list):
        raise Refused(f"{key} is a list")
    out = []
    for item in got:
        item = {"type": item} if isinstance(item, str) else item
        if not isinstance(item, dict) or not item.get("type"):
            raise Refused(f"each of {key} is {{type, count}}")
        row = {"type": str(item["type"])}
        for name in ("count", *extra):
            value = item.get(name, 1 if name == "count" else None)
            if value is None:
                continue
            if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= 64:
                raise Refused(f"{key}: {name} is a whole number from 1, got {value!r}")
            row[name] = value
        out.append(row)
    return out


def _find(templates: list[T.Template], name: str, ident) -> T.Template:
    found = [t for t in templates if t.name == name] or \
        [t for t in templates if name and t.name.lower() == name.strip().lower()]
    if ident is not None:
        found = [t for t in (found if name else templates) if t.ident[1] == ident]
    if not found:
        near = difflib.get_close_matches(name, [t.name for t in templates], n=4)
        raise Refused(f"you have no template {name or ident!r}"
                      + (f" (nearest: {', '.join(near)})" if near else ""))
    if len(found) > 1:
        raise Refused(f"you have {len(found)} templates named {name!r}: name one by template_id ("
                      + "; ".join(f"{t.ident[1]}: {T._shape(t)}" for t in found) + ")")
    return found[0]


def _usable(index, units: T.UnitData, own, kind: str, what: str) -> T.SubUnit:
    from .identifiers import BATTALION_GROUPS, SUPPORT_GROUPS

    sub = units.subs.get(kind)
    if sub is None or sub.group not in (BATTALION_GROUPS if what == "battalion" else SUPPORT_GROUPS):
        raise Refused(f"{kind!r} is not a {what} of this playset")
    if what == "support company" and not sub.divisional:
        raise Refused(f"{kind} goes only in the regimental support row (add_regimental)")
    if what == "regimental support company" and not sub.regimental:
        raise Refused(f"{kind} is not a regimental support company (add_support takes it)")
    why = T.unusable(index, units, own, sub)
    if why:
        raise Refused(why)
    return sub


def _take(columns: dict[int, list[str]], item: dict, where: str) -> None:
    """Take ``count`` of a type off, from the last column that has it unless one is named."""
    for _ in range(item["count"]):
        at = [x for x, kinds in sorted(columns.items()) if item["type"] in kinds
              and item.get("column") in (None, x + 1)]
        if not at:
            raise Refused(f"there is no {item['type']} left to remove in {where}")
        kinds = columns[at[-1]]
        del kinds[len(kinds) - 1 - kinds[::-1].index(item["type"])]


def _cells(t: T.Template) -> dict[tuple[str, int, int], str]:
    out = {("regiments", x, y): k for k, x, y in t.regiments}
    out.update({("support", x, y): k for k, x, y in t.support_cells})
    out.update({("regimental_support", x, y): k for k, x, y in t.regimental})
    return out


def _base(args: dict, action: str, templates: list[T.Template], units: T.UnitData) -> T.Template | None:
    """The template an order starts from, when the designer would let it."""
    source, ident = str(args.get("template") or ""), args.get("template_id")
    if action not in ("create", "copy", "edit"):
        raise Refused("action is create, copy or edit")
    if action == "create":
        if source or ident is not None:
            raise Refused("create starts from nothing: use copy to start from a template")
        return None
    if not source and ident is None:
        raise Refused(f"{action} names a template")
    base = _find(templates, source, ident)
    if base.locked or base.cap:
        state = "locked" if base.locked else f"limited to {base.cap} divisions"
        raise Refused(f"{base.name} is {state}: the division designer does not let you change it")
    kinds = set(_cells(base).values())
    if any(k not in units.subs for k in kinds):
        raise Refused(f"{base.name} holds a unit this playset's files do not define")
    if any(units.subs[k].hq_only for k in kinds):
        raise Refused(f"{base.name} is an Army HQ template, which this order does not change")
    if any((g == "support" and x) or (g == "regimental_support" and y) for g, x, y in _cells(base)):
        raise Refused(f"{base.name} uses a second support row or column, which this order does not change")
    if not base.ident[1]:
        raise Refused(f"the save gives no id for {base.name}")
    return base


def plan(args: dict, own, tag: str, index) -> dict:
    """The command for an order against ``own`` (designs.OwnSave of a save written now): ``command``,
    its ``values``, ``words`` and an ``estimate`` of the price; :class:`Refused` with the reason when
    the division designer would not save it."""
    units = T.load_units(index)
    d = units.defines
    gone = [k for k in T.GRID_DEFINES if k not in d]
    if gone:
        raise Refused(f"the designer's size cannot be read from this playset's defines ({', '.join(gone)})")
    templates = T.read_templates(own.text, tag)
    action = str(args.get("action") or "")
    base = _base(args, action, templates, units)
    name = str(args.get("name") or (base.name if action == "edit" else "")).strip()
    if not name:
        raise Refused(f"{action} needs name, the new template's name")
    if (base is None or name != base.name) and not T._NAME.match(name):
        raise Refused("a template's name is at most 60 letters, digits, spaces and _-.'() characters")
    if len(name.encode("utf-8")) >= cmdchannel.TPL_NAME:
        raise Refused("that template's name is too long for this order")
    if any(t.name == name and t is not (base if action == "edit" else None) for t in templates):
        raise Refused(f"you already have a template named {name!r}")

    width, height = int(d["MAX_DIVISION_BRIGADE_WIDTH"]), int(d["MAX_DIVISION_BRIGADE_HEIGHT"])
    rows = int(d["MAX_DIVISION_SUPPORT_HEIGHT"])
    was = _cells(base) if base else {}
    columns: dict[int, list[str]] = {}
    for (grid, x, _y), kind in sorted(was.items()):
        if grid == "regiments":
            columns.setdefault(x, []).append(kind)
    before = {x: list(kinds) for x, kinds in columns.items()}
    support = [k for (grid, _x, _y), k in sorted(was.items()) if grid == "support"]
    regimental = {x: k for (grid, x, _y), k in was.items() if grid == "regimental_support"}

    for item in _items(args, "remove_battalions", ("column",)):
        _take(columns, item, base.name if base else name)
    for item in _items(args, "remove_support"):
        if item["type"] not in support or item["count"] > 1:
            raise Refused(f"there is no support company {item['type']} left to remove")
        support.remove(item["type"])
    for item in _items(args, "remove_regimental", ("column",)):
        for _ in range(item["count"]):
            at = [x for x, k in sorted(regimental.items()) if k == item["type"]
                  and item.get("column") in (None, x + 1)]
            if not at:
                raise Refused(f"there is no regimental {item['type']} left to remove")
            del regimental[at[-1]]

    for item in _items(args, "add_battalions", ("column",)):
        kind = item["type"]
        sub = _usable(index, units, own, kind, "battalion")
        for _ in range(item["count"]):
            fits = [x for x in range(width) if len(columns.get(x) or ()) < height
                    and all(units.subs[k].group == sub.group for k in columns.get(x) or ())
                    and item.get("column") in (None, x + 1)]
            if not fits:
                where = f"column {item['column']}" if "column" in item else "the template"
                raise Refused(f"no room for another {kind} in {where}: {width} columns of {height}, and "
                              "a column holds one kind of battalion group")
            same = [x for x in fits if kind in (columns.get(x) or ())]
            used = [x for x in fits if columns.get(x)]
            columns.setdefault((same or used or fits)[0], []).append(kind)
    for item in _items(args, "add_support"):
        _usable(index, units, own, item["type"], "support company")
        if item["type"] in support or item["count"] > 1:
            raise Refused(f"a division takes one {item['type']}")
        support.append(item["type"])
        if len(support) > rows:
            raise Refused(f"a division takes at most {rows} support companies")

    r_width = int(d.get("MAX_REGIMENTAL_SUPPORT_WIDTH", 0)) if d.get("MAX_REGIMENTAL_SUPPORT_HEIGHT") else 0
    needs = units.regiment_needs[0] if units.regiment_needs else 1

    def unfit(x: int, kind: str) -> str | None:
        kinds, groups = columns.get(x) or [], units.subs[kind].regiment_groups
        if x >= r_width:
            return "there is no regimental support row there"
        if len(kinds) < needs:
            return f"it needs {needs} battalions and has {len(kinds)}"
        if groups and any(units.subs[k].group not in groups for k in kinds):
            return f"{kind} goes only with {', '.join(groups)} battalions"
        return None

    for item in _items(args, "add_regimental", ("column",)):
        kind = item["type"]
        _usable(index, units, own, kind, "regimental support company")
        for _ in range(item["count"]):
            free = [x for x in range(width) if x not in regimental and item.get("column") in (None, x + 1)]
            good = [x for x in free if unfit(x, kind) is None]
            if not good:
                tell = "; ".join(f"column {x + 1}: {unfit(x, kind)}" for x in free
                                 if columns.get(x) or "column" in item)
                raise Refused(f"no regiment can take {kind} ({tell or 'every one has its company'})")
            regimental[good[0]] = kind
    for x, kind in regimental.items():
        why = unfit(x, kind) if columns.get(x) != before.get(x) else None
        if why:
            raise Refused(f"column {x + 1} still has its regimental {kind}, but {why}: remove it as well")

    if not any(columns.values()):
        raise Refused("a template needs a battalion")
    now = {("regiments", x, y): k for x, kinds in columns.items() for y, k in enumerate(kinds)}
    now.update({("support", 0, y): k for y, k in enumerate(support)})
    now.update({("regimental_support", x, 0): k for x, k in regimental.items()})
    if action == "edit" and now == was and name == base.name:
        raise Refused("nothing in the order changes the template")
    done = T.Template(name, [(k, x, y) for (g, x, y), k in sorted(now.items()) if g == "regiments"],
                      [(k, y) for (g, _x, y), k in sorted(now.items()) if g == "support"], False, False)
    words = f"{name}: {T._shape(done)}"
    if regimental:
        words += "; regimental support " + ", ".join(
            f"{k} (column {x + 1})" for x, k in sorted(regimental.items()))
    return {"command": UPDATE if action == "edit" else CREATE, "words": words,
            "estimate": estimate(units, was, now),
            "values": {"now_name": name, "was_name": base.name if base else "",
                       "base": base.ident if base else None,
                       "cells": [(*at, was.get(at), now.get(at)) for at in sorted({*was, *now})]}}


def estimate(units: T.UnitData, was: dict, now: dict) -> float:
    """The designer's price as its defines say it. Only for a debt whose price the DLL never told
    (the harness stopped between the command and its answer)."""
    d = units.defines
    group, change, slot = (d.get(k, 0.0) for k in T.COST_DEFINES)
    old = {x for g, x, _y in was if g == "regiments"}
    cost = group * len({x for g, x, _y in now if g == "regiments"} - old)
    for at in {*was, *now}:
        if was.get(at) == now.get(at):
            continue
        cost += change if at[0] == "regiments" else \
            slot * (1 if at[0] == "support" else d.get("REGIMENTAL_SUPPORT_SLOT_COST_MULTIPLIER", 1.0))
    return cost


# --- the price ----------------------------------------------------------------------------------


def taken(full: int, asked: int, moved: int | None) -> tuple[int, str]:
    """``(what the game took, how that is known)``. ``moved``: how far the experience fell between
    the DLL's readings around the change, None when it was not read. The reading decides which of
    the possible charges was made (what the game's own price function asked of this country, the
    full price, nothing); experience earned in the same moment is not part of any of them. A
    reading near none of them says nothing, and what the game asked stands."""
    if moved is None:
        return asked, "not read: the price the game asked, by the define in force"
    near = min((asked, full, 0), key=lambda price: abs(price - moved))
    if abs(near - moved) <= NEAR:
        return near, "read"
    return asked, (f"the experience moved by {moved / UNIT:g}, which is no price: the price the game "
                   "asked, by the define in force")


def paid_in(text: str, tag: str) -> int:
    """The last order paid in full, by the save's own country variable."""
    got = (S.SaveScan(text).country(tag, "variables") or {}).get(PAID)
    try:
        return int(round(float(got)))
    except (TypeError, ValueError):
        return 0


def charge_body(tag: str, args: dict) -> str:
    """The mailbox op: ``order`` paid once, ``centi`` hundredths of a point. ok=1 paid (now or
    before), ok=2 the country has too little, and nothing is taken."""
    from .mb_ops import OK_GUARD, OK_RAN

    return (f"set_variable = {{ llmb_mb_ok = {OK_RAN} }} "
            f"if = {{ limit = {{ check_variable = {{ llmb_mb_a0 > {PAID} }} }} "
            "set_temp_variable = { llmb_tpl_due = llmb_mb_a1 } "
            "divide_temp_variable = { llmb_tpl_due = 100 } "
            "if = { limit = { check_variable = { army_experience < llmb_tpl_due } } "
            f"set_variable = {{ llmb_mb_ok = {OK_GUARD} }} }} "
            "else = { multiply_temp_variable = { llmb_tpl_due = -1 } "
            f"army_experience = llmb_tpl_due set_variable = {{ {PAID} = llmb_mb_a0 }} }} }}")


def _live_ops():
    from .mb_ops import MAX_VALUE, VALUE_TABLE, Arg, LiveOp

    return [LiveOp(CHARGE, (Arg("order", VALUE_TABLE, MAX_VALUE), Arg("centi", VALUE_TABLE, CHARGE_MAX)),
                   charge_body, routes=(), raw=True)]


LIVE_OPS = _live_ops()


# --- the route ----------------------------------------------------------------------------------


def _in_save(rec: dict, text: str, tag: str) -> bool:
    """Whether the save's country has the template as the order left it."""
    want = {tuple(c[:3]): c[4] for c in rec["cells"] if c[4]}
    return any(t.name == rec["name"] and _cells(t) == want
               and (not rec["base"] or t.ident == tuple(rec["base"]))
               for t in T.read_templates(text, tag))


_USER = re.compile(r"^(\t+)(division|military_deployment_conveyor)=\{$", re.M)


def in_use(text: str, tag: str) -> dict[int, tuple[int, int]]:
    """``{template id: (divisions, training lines)}`` of a country, from a save: every
    ``units.division`` and ``deployment.military_deployment_conveyor`` names its template in
    ``division_template_id``."""
    from .deskcmd import _country

    text = S.SaveScan(text).text
    span = _country(text, tag)
    out: dict[int, list[int]] = {}
    found = list(_USER.finditer(text, *span)) if span else []
    for m, end in zip(found, [n.start() for n in found[1:]] + [span[1] if span else 0], strict=True):
        key = f"\n{m[1]}\tdivision_template_id={{ id="
        at = text.find(key, m.end(), end)
        if at >= 0:
            ident = int(text[at + len(key):text.index(" ", at + len(key))])
            out.setdefault(ident, [0, 0])[m[2] != "division"] += 1
    return {k: (v[0], v[1]) for k, v in out.items()}


class TemplateRoute(_Route):
    """``route(order, rule) -> Delivered`` for ``set_template`` (Delivery.command_routes)."""

    kind = "templates"
    needed = (CREATE, UPDATE, SAVE)

    def __init__(self, tag: str, channel: Callable, autosave: Path, indexes: Callable[[], dict[str, int]],
                 index, charge: Callable[[int, int], str], run_dir: Path, *,
                 save_wait_s: float = SAVE_WAIT_S, apply_s: float = APPLY_S, **kw):
        """``charge(order, centi)``: "paid", "short" (too little experience) or why it did not go;
        ``charge(0, 0)`` asks whether it could go now ("paid": yes)."""
        super().__init__(tag, lambda order, rule=None: None, channel, indexes, **kw)
        self.autosave, self.index, self.charge = Path(autosave), index, charge
        self.save_wait_s, self.apply_s = save_wait_s, apply_s
        self.path = Path(run_dir) / f"{self.tag}_{FILE}"
        self._lock = threading.RLock()
        self._next_save = float("-inf")
        self._seen: object = None
        self.next, self.orders = 1, []
        self._read()

    _stamp = EventRoute._stamp
    _save = EventRoute._save

    def usable(self) -> bool:
        return all(self._usable(name) for name in self.needed)

    # the file

    def _read(self) -> None:
        try:
            got = json.loads(self.path.read_text(encoding="utf-8"))
            self.next, self.orders = int(got["next"]), list(got["orders"])
        except FileNotFoundError:
            pass
        except (OSError, ValueError, KeyError, TypeError) as exc:
            raise RuntimeError(f"{self.path} cannot be read ({exc}): what is not paid is unknown") from exc

    def _write(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        part = self.path.with_suffix(".tmp")
        part.write_text(json.dumps({"next": self.next, "orders": self.orders[-200:]}, indent=1),
                        encoding="utf-8")
        os.replace(part, self.path)

    def _open(self) -> dict | None:
        """The first order whose price is not settled. ``state``: ``sent`` (nothing says yet whether
        the game ran it), ``check`` (a save has to say), ``owed``, ``paid``, ``void``."""
        return next((r for r in self.orders if r["state"] in ("sent", "check", "owed")), None)

    # paying

    def _owe(self, rec: dict, moved: int | None) -> None:
        got, how = taken(rec["full"], rec["asked"], moved)
        rec.update(state="owed", took=got, how=how, centi=max(0, (rec["full"] - got) * 100 // UNIT))
        self._write()
        self._log(f"templates {self.tag}: order {rec['order']} ({rec['name']}): the designer's price is "
                  f"{rec['full'] / UNIT:g} army experience, the game took {got / UNIT:g} ({how}); "
                  f"{rec['centi'] / 100:g} to collect")

    def _ack(self, rec: dict, ack) -> None:
        if not ack:
            return
        rec["acked"] = True
        if ack.refused or not ack.posted:
            rec["state"] = "void"
            rec["how"] = ack.refused or (
                f"the game's own check refused it{cmdchannel.said(ack)}" if cmdchannel.said(ack)
                else "the game's own check refused it (companies that exclude one another, or "
                     "too little army experience)")
        elif ack.full is not None and ack.asked is not None:
            rec["full"], rec["asked"], rec["estimated"] = ack.full, ack.asked, False
        self._write()

    def _heard(self, rec: dict, channel, wait_s: float) -> None:
        """What the DLL has said of an order sent by this process, waiting up to ``wait_s``."""
        deadline = self._clock() + wait_s
        while rec["state"] == "sent":
            if not rec["acked"]:
                self._ack(rec, channel.late(rec["seq"]))
            done = channel.applied(rec["seq"]) if rec["state"] == "sent" else None
            if done is not None and done.ok:
                self._owe(rec, done.taken)
            elif done is not None:
                rec["state"], rec["how"] = "check", done.why
                self._write()
            elif self._clock() >= deadline:
                return
            else:
                self._sleep(0.05)

    def settle(self, channel, *, wait_s: float = 0.0, ask_save: bool = True) -> str:
        """Take the open order as far as it goes. "" when nothing is open any longer, else why one
        still is."""
        with self._lock:
            rec = self._open()
            if rec is None:
                return ""
            if rec["state"] == "sent" and rec.get("seq") and rec["pid"] == os.getpid() and channel:
                self._heard(rec, channel, wait_s)
                if rec["state"] == "sent" and self._clock() - rec["clock"] < QUIET_S:
                    return "the game has not run the last change yet"
            if rec["state"] in ("sent", "check"):
                if not ask_save or not channel or self._clock() < self._next_save:
                    return "whether the game made the last change is not known yet"
                self._next_save = self._clock() + SAVES_S
                text = self._save(channel)
                if rec["state"] == "sent" and rec.get("seq") and rec["pid"] == os.getpid():
                    self._heard(rec, channel, 0.0)      # the DLL's queue is in order: an answer is there
                if rec["state"] in ("sent", "check"):
                    self._check(text)
            rec = self._open()
            if rec is None:
                return ""
            said = self.charge(rec["order"], rec["centi"])
            if said != "paid":
                return (f"{rec['centi'] / 100:g} army experience of the last change is still to be paid "
                        f"({'the country has too little' if said == 'short' else said})")
            rec["state"] = "paid"
            self._write()
            self._log(f"templates {self.tag}: order {rec['order']} paid in full")
            return ""

    def _check(self, text: str) -> None:
        """Every order only a save can tell of, against one: paid there, made there and not paid (at
        most the first after the last paid: no order is taken while one is owed), or not there."""
        paid = paid_in(text, self.tag)
        first = True
        for rec in sorted((r for r in self.orders if r["state"] in ("sent", "check")),
                          key=lambda r: r["order"]):
            if rec["order"] <= paid:
                rec["state"] = "paid"
                continue
            if first and _in_save(rec, text, self.tag):
                self._owe(rec, None)
            else:
                rec["state"] = "void"
                self._log(f"templates {self.tag}: order {rec['order']} ({rec['name']}) is not in the "
                          "game: nothing is owed for it")
            first = False
        self._write()

    def new_timeline(self) -> None:
        """An earlier save was loaded: whether its orders happened and were paid is that save's to
        say, for every one of them."""
        with self._lock:
            for rec in self.orders:
                if rec["state"] != "void":
                    rec["state"] = "check"
            self._write()
            self._next_save = float("-inf")

    def tick(self) -> str:
        """The responder's: collect what is open, and look at a newer save for the templates."""
        self.kept()
        if self._open() is None or not self._lock.acquire(blocking=False):
            return ""
        try:
            return self.settle(self.channel())
        except NotNow as exc:
            return str(exc)
        finally:
            self._lock.release()

    def kept(self) -> list[str]:
        """What a newer save says of the templates ordered (the last order on each): logged once a
        save, a template that is no longer as ordered among them, with who uses it, and how many
        prices could not be read from the experience."""
        from .designs import own_save
        from .tech_view import save_date

        last = {r["name"]: r for r in self.orders if r["state"] == "paid"}
        own = own_save(self.tag) if last else None
        if own is None or own is self._seen:
            return []
        self._seen = own
        names = {t.name: t for t in T.read_templates(own.text, self.tag)}
        used, out = in_use(own.text, self.tag), []
        for name, rec in last.items():
            if _in_save(rec, own.text, self.tag):
                said = "as ordered" + (", marked obsolete" if names[name].obsolete else "")
            else:
                said = f"not as ordered: {T._shape(names[name])}" if name in names else "gone"
            if name in names:
                divisions, lines = used.get(names[name].ident[1], (0, 0))
                said += f", used by {divisions} divisions and {lines} training lines"
            out.append(f"{name}: {said}")
        known = [r for r in self.orders if "took" in r]
        unread = sum(r["how"] != "read" for r in known)
        self._log(f"templates {self.tag}: in the save of {save_date(own.text)}: " + "; ".join(out)
                  + f". {unread} of {len(known)} charges were not read from the experience")
        return out

    # the order

    def __call__(self, order: dict, rule: str | None = None):
        from .baked import Delivered

        args = dict((order or {}).get("arguments") or {})
        what = f"{ORDER} {args.get('action')} {args.get('name') or args.get('template') or ''}".rstrip()
        with self._lock:
            try:
                channel = self._ready()
                made, rec = self._send(channel, args)
            except Refused as exc:
                self._log(f"templates {self.tag}: {what}: {exc}; nothing posted")
                return Delivered("live", False, text=f"{what} refused: {exc}. Nothing changed and "
                                                     "nothing was paid")
            except NotNow as exc:
                if exc.later:
                    self._log(f"templates {self.tag}: {what}: {exc}")
                else:
                    self._once(str(exc))
                return Delivered("live", False, guard=exc.later, text=f"{what} not carried: {exc}")
            except Exception as exc:  # noqa: BLE001 - said, and nothing else carries it
                self._log(f"templates {self.tag}: {what} failed: {type(exc).__name__}: {exc}")
                return Delivered("live", False, text=f"{what} not carried: {type(exc).__name__}: {exc}")
            left = ""
            if rec["state"] != "void":
                try:
                    left = self.settle(channel, wait_s=self.apply_s, ask_save=False)
                except Exception as exc:  # noqa: BLE001 - the command is in the game; the tick goes on
                    left = f"{type(exc).__name__}: {exc}"
            if rec["state"] == "void":
                self._log(f"templates {self.tag}: {what} not posted: {rec['how']}")
                return Delivered("live", False, text=f"{what} refused: {rec['how']}. Nothing changed "
                                                     "and nothing was paid")
            price = f"{'about ' if rec['estimated'] else ''}{rec['full'] / UNIT:g} army experience"
            self._log(f"templates {self.tag}: {what} posted, {made['words']}; {price}"
                      + (f"; {left}" if left else ""))
            if not rec["acked"]:
                return Delivered("live", False, pending=True,
                                 text=f"{what} was sent and not answered yet: it may still run. Look at "
                                      "view templates_detail before you order it again")
            return Delivered("live", True, text=f"{made['words']}. Saved as the division designer does, "
                                                f"for {price}" + (f" ({left})" if left else ""))

    def _send(self, channel, args: dict) -> tuple[dict, dict]:
        """Work the order out against a new save, write the debt down, then post. The record stays
        open when nothing says whether the command went."""
        from .designs import read_own

        if self.index is None:
            raise Refused("the playset's unit files are not loaded")
        why = self.settle(channel, wait_s=self.apply_s)
        if why:
            raise NotNow(f"{why}; one template change at a time", later=True)
        why = self.charge(0, 0)
        if why != "paid":
            raise NotNow(f"its full price could not be collected now ({why})", later=True)
        text = self._save(channel)
        made = plan(args, read_own(text, self.tag), self.tag, self.index)
        values, edit = made["values"], made["command"] == UPDATE
        recipe = cmdchannel.recipe_for(made["command"], layouts=self.layouts, allow_static=self.unproven,
                                       country=self._index(self.tag), **values)
        full = round(made["estimate"] * UNIT)
        factor = T.load_units(self.index).defines.get(T.AI_FACTOR, 1.0)
        rec = {"order": max(self.next, paid_in(text, self.tag) + 1), "state": "sent", "acked": False,
               "name": values["now_name"], "base": values["base"] if edit else None,
               "cells": values["cells"], "full": full, "asked": round(full * factor), "estimated": True,
               "pid": os.getpid(), "clock": self._clock(), "how": ""}
        self.next = rec["order"] + 1
        self.orders.append(rec)
        self._write()
        try:
            ack = channel.post_wait(recipe, self.ack_s)
        except cmdchannel.NotReady as exc:              # it was not sent
            rec["state"], rec["how"] = "void", str(exc)
            self._write()
            raise self._later(str(exc)) from exc
        rec["seq"] = ack.seq
        self._ack(rec, ack)
        self._write()
        return made, rec


def charger(delivery, tag: str) -> Callable[[int, int], str]:
    """The route's ``charge`` over a Delivery's live session: the op alone, never the plan (a charge
    that did not go is sent again by the route, and the game takes it once)."""
    def charge(order: int, centi: int) -> str:
        from . import memchannel

        why = delivery.why_not_live()
        if why is not None or order == 0:
            return why or "paid"
        got = delivery.session.post(tag, f"templatecmd.{CHARGE}", {"order": order, "centi": centi})
        if isinstance(got, memchannel.Ack):
            return {1: "paid", 2: "short"}.get(got.ok, "the running game's mod does not know the charge")
        return f"the charge was not acknowledged ({type(got).__name__})"
    return charge


def tick(tag: str) -> str:
    route = ROUTES.get(tag.upper())
    return route.tick() if route is not None else ""


def new_timeline(tag: str) -> None:
    route = ROUTES.get(tag.upper())
    if route is not None:
        route.new_timeline()


_LIST = {"type": "array", "items": {"type": "object", "properties": {
    "type": {"type": "string"}, "count": {"type": "integer", "minimum": 1},
    "column": {"type": "integer", "minimum": 1}}, "required": ["type"]}}
_COMPANIES = {"type": "array", "items": {"type": "string"}}


@hooks.order(
    ORDER,
    "Make, copy, change or rename a division template now, as the division designer's save button does "
    "(DLL), for the army experience the designer asks. action: create (from nothing), copy (a new "
    "template from template) or edit (template itself: every division that uses it follows). "
    "name: the new template's name, or a new name for an edited one. Battalions are {type, count, "
    "column}; column (from 1) is optional. Removals are done first. A column holds one kind of "
    "battalion group; a regimental company needs enough battalions in its column. Look at view "
    "templates_detail first (id=<template> for its columns and prices). Refused with the reason, and "
    "nothing paid, when the designer would not save it: a locked template, no room, a unit you have "
    "not unlocked, too little experience.",
    {"type": "object", "properties": {
        "action": {"type": "string", "enum": ["create", "copy", "edit"]},
        "template": {"type": "string", "description": "The template to copy or edit, by its name."},
        "template_id": {"type": "integer", "description": "Its id, when two have one name."},
        "name": {"type": "string"},
        "add_battalions": _LIST, "remove_battalions": _LIST,
        "add_support": _COMPANIES, "remove_support": _COMPANIES,
        "add_regimental": _LIST, "remove_regimental": _LIST},
     "required": ["action"]})
def set_template(args: dict, tag: str, index) -> list[str]:
    # TemplateRoute carries the order; this body is reached only without it.
    raise hooks.OrderError(
        "set_template goes only through the division designer's own command (the command DLL, "
        "templates=command; its layout is not confirmed, so also unproven=templates), and this game "
        "has no such route")
