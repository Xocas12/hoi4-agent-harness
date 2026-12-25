"""Calibrating the memory route against a save (#574): which offsets are true on this build.

``memsight`` reads a field only when its status is ``confirmed``. This module is what confirms:
given the running (paused) game's memory and a text save written at the same paused moment, it

1. pairs each engine object with its record in the save: a country by its tag index in the
   game's country table, an operation, battle, division or project by its id (the id's own
   offset is found as the one where every id of the save turns up once), a timed decision by its
   place in the list;
2. for every field, checks the offset derived from the executable against the save's value on
   every paired object, and where there is none (or it disagrees) searches the object for an
   offset and encoding at which all of them agree;
3. finds how a class is listed: a list in a holder object whose entries are exactly the paired
   objects, or the scan itself when it found no object the save does not have;
4. writes the outcome into the table: ``confirmed`` needs agreement on every paired object, at
   least :data:`MIN_DISTINCT` distinct non-zero values (over the rounds run), and one offset left
   (or the derived one among them, or the same ones left after a second round). Less evidence is
   ``candidate`` and the candidates are kept for the next round to narrow; a derived offset the
   save contradicts is ``refuted``.

Nothing here writes to the game; the reader it is given holds no write call (memsight.ReadOnly).
"""

from __future__ import annotations

import hashlib
import re
import struct
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field

from . import battles, cmdmap, memsight
from .adapters import savegame as sg
from .memsight import CONFIRMED, NUMERIC, Reader
from .savescan import SaveScan

#: Distinct non-zero save values a field must agree with before it is confirmed.
MIN_DISTINCT = 3
#: Candidates kept for the next round; a longer list is not kept (it cannot be narrowed).
MAX_ALTS = 64
#: Value hashes kept as evidence (a field needs three; more is for the record).
MAX_SEEN = 64
#: How far a second offset is searched when the first hop of a derived path is kept.
HOP_SPAN = 0x800
_SIZE = {"char4": 4, "tag": 4, "str": 8, "country_ptr": 8, "ptr": 8}
_TOL = {"fixed32": 0.00051, "fixed64": 0.0000051}


# --- what the save says ------------------------------------------------------------------------


def _f(value) -> float | None:
    if isinstance(value, list) and value:
        value = value[0]
    return sg._number(str(value).strip('"')) if value is not None else None


def _i(value) -> int | None:
    number = _f(value)
    return None if number is None else int(number)


def _id(value) -> int | None:
    if isinstance(value, list) and value:
        value = value[0]
    if isinstance(value, dict):
        value = value.get("id")
    return _i(value)


def _text(value) -> str | None:
    return str(value).strip('"') if isinstance(value, str) else None


def _named(block) -> list[tuple[str, dict]]:
    """``{ name={...} name={...} }`` (a repeated name is a list) -> ``[(name, {...})]``."""
    out = []
    for part in sg._as_list(block):
        if not isinstance(part, dict):
            continue
        for name, value in part.items():
            out += [(name, v) for v in sg._as_list(value) if isinstance(v, dict)]
    return out


def expectations(save: SaveScan | str, unit_tags: tuple[str, ...] = ()) -> dict:
    """What the save holds for every class of the table, as records keyed by field name.
    ``_owner`` is the country a record belongs to; ``_index`` a country's tag index (1-based
    place in the save's country order). Divisions are read for ``unit_tags`` only (a country's
    units block is most of the save)."""
    scan = save if isinstance(save, SaveScan) else SaveScan(save)
    order = scan.order()
    out: dict = {"order": order, "country": [], "operation": [], "timed_decision": [], "land_combat": [],
                 "project": [], "unit": []}
    for index, tag in enumerate(order, start=1):
        politics = scan.country(tag, "politics") or {}
        fuel = scan.country(tag, "fuel_status") or {}
        convoys = None
        stock = (scan.country(tag, "convoys") or {}).get("equipment")
        if isinstance(stock, dict):
            amounts = [_f(e.get("amount")) for e in sg._as_list(stock.get("equipment"))
                       if isinstance(e, dict)]
            convoys = sum(a for a in amounts if a is not None) if amounts else None
        out["country"].append({
            "_owner": tag, "_index": index, "tag_text": tag,
            "political_power": _f(politics.get("political_power")),
            "command_power": _f(scan.country_value(tag, "command_power")),
            "fuel": _f(fuel.get("fuel")), "fuel_capacity": _f(fuel.get("max_fuel")), "convoys": convoys})
        running = (scan.country(tag, "operations") or {}).get("running")
        for name, op in _named(running):
            out["operation"].append({"_owner": tag, "_name": name, "id": _id(op.get("id")),
                                     "duration_days": _i(op.get("duration")),
                                     "target": _text(op.get("target"))})
        status = scan.country(tag, "decision_status") or {}
        for row in sg._as_list(status.get("active_timed_decision")):
            if isinstance(row, dict):
                state = _text(row.get("state"))
                out["timed_decision"].append({"_owner": tag, "name": _text(row.get("decision")),
                                              "days_left": _i(row.get("days")),
                                              "state": 0 if state == "active" else None})
        pool = ((scan.country(tag, "program_status") or {}).get("project_pool") or {})
        for name, project in _named(pool.get("project") if isinstance(pool, dict) else None):
            proto = (project.get("progress") or {}).get("prototype_state") or {} \
                if isinstance(project.get("progress"), dict) else {}
            out["project"].append({"_owner": tag, "_name": name, "id": _id(project.get("id")), "owner": tag,
                                   "progress": _f(proto.get("project_progress")),
                                   "phase_progress": _f(proto.get("phase_progress"))})
        if tag in unit_tags:
            units = scan.country(tag, "units") or {}
            for d in sg._as_list(units.get("division")):
                if isinstance(d, dict):
                    out["unit"].append({"_owner": tag, "id": _id(d.get("id")), "owner": tag,
                                        "province": _i(d.get("location")),
                                        "supply_ratio": _f(d.get("army_current_supply_ratio")),
                                        "organisation": _f(d.get("organisation"))})
    for raw in battles.read_combat(scan.text):
        if raw.kind != "land":
            continue
        att, dfn = raw.attacker.tags, raw.defender.tags
        out["land_combat"].append({"_owner": None, "id": _i(raw.ident), "province": raw.province,
                                   "duration_hours": raw.hours,
                                   "attacker": att[0] if len(att) == 1 else None,
                                   "defender": dfn[0] if len(dfn) == 1 else None})
    return out


# --- fitting ---------------------------------------------------------------------------------


@dataclass(frozen=True, order=True)
class Cand:
    at: tuple[int, ...]
    type: str

    def row(self) -> dict:
        return {"at": [hex(x) for x in self.at], "type": self.type}

    @classmethod
    def of(cls, row: dict | None) -> Cand | None:
        at = memsight.path_of(row)
        return cls(at, row["type"]) if at is not None and row.get("type") else None


def _size(typ: str) -> int:
    return struct.calcsize(NUMERIC[typ][0]) if typ in NUMERIC else _SIZE.get(typ, 8)


def same(got, want, typ: str) -> bool:
    """Does a decoded value equal the save's? Fixed point to half its last decimal, floats to
    six digits, integers and text exactly."""
    if got is None or want is None:
        return False
    if isinstance(want, str) or isinstance(got, str):
        return got == want
    if typ in _TOL:
        return abs(got - want) <= _TOL[typ]
    if typ in ("f32", "f64"):
        return abs(got - want) <= 1e-6 * max(1.0, abs(want))
    return float(got) == float(want)


def _informative(value) -> bool:
    return value not in (None, 0, 0.0, "")


@dataclass
class Result:
    cls: str
    name: str
    status: str
    at: str = "-"
    note: str = ""


@dataclass
class Report:
    rows: list[Result] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    def add(self, *args, **kw) -> None:
        self.rows.append(Result(*args, **kw))

    def confirmed(self) -> list[Result]:
        return [r for r in self.rows if r.status == CONFIRMED]

    def lines(self) -> list[str]:
        out = [f"{r.status:<11} {(r.cls + '.' + r.name):<32} {r.at:<28} {r.note}".rstrip() for r in self.rows]
        return out + [f"note: {n}" for n in self.notes]


class Calibration:
    """One round. ``reader`` reads any field with an offset (``strict=False``) and has the save's
    country order; ``found`` is the scan (class -> addresses); ``expect`` is :func:`expectations`."""

    def __init__(self, reader: Reader, expect: dict, found: dict[str, list[int]] | None = None, *,
                 today: str = "", log: Callable[[str], None] | None = None):
        self.r, self.table, self.expect = reader, reader.table, expect
        self.found = found or {}
        self.today, self.log = today, log
        self.report = Report()
        self._blobs: dict[tuple[int, int], bytes | None] = {}
        #: The span of the class being fitted (0: read each value by itself).
        self.span = 0
        #: (class, field) -> the status this round's check gave it (fields with nothing to check
        #: against are not in it).
        self.decided: dict[tuple[str, str], str] = {}

    # --- reading candidates -----------------------------------------------------------------

    def blob(self, address: int, span: int) -> bytes | None:
        key = (address, span)
        if key not in self._blobs:
            data = self.r.mem.read(address, span) if memsight.LOW <= address <= memsight.HIGH else b""
            self._blobs[key] = data if len(data) >= 8 else None
        return self._blobs[key]

    def read(self, address: int, cand: Cand):
        """The value at a candidate. A plain number inside the object comes from one read of the
        whole object (a search tries hundreds of offsets on thousands of objects)."""
        if len(cand.at) == 1 and (cand.type in NUMERIC or cand.type == "tag") and self.span:
            data = self.blob(address, self.span)
            fmt = NUMERIC[cand.type][0] if cand.type in NUMERIC else "<i"
            if data is not None and cand.at[0] + struct.calcsize(fmt) <= len(data):
                value = struct.unpack_from(fmt, data, cand.at[0])[0]
                if cand.type == "tag":
                    return self.r.tag_at(value)
                div = NUMERIC[cand.type][1]
                return value / div if div != 1 else value
        at = self.r.resolve(address, cand.at)
        return None if at is None else self.r.decode(at, cand.type)

    def fits(self, cand: Cand, pairs: list[tuple[int, object]]) -> bool:
        return bool(pairs) and all(same(self.read(a, cand), want, cand.type) for a, want in pairs)

    def _search(self, pairs, types, span: int, prefix: tuple[int, ...] = ()) -> list[Cand]:
        """Every (offset, type) under ``prefix`` at which all pairs agree. The pair with the most
        telling value is tried first, so a wrong offset costs one read."""
        pairs = sorted(pairs, key=lambda p: not _informative(p[1]))
        out = []
        for typ in types:
            size = _size(typ)
            step = 4 if size <= 4 else 8
            for off in range(0, max(0, span - size + 1), step):
                cand = Cand((*prefix, off), typ)
                if self.fits(cand, pairs):
                    out.append(cand)
                    if len(out) > MAX_ALTS:
                        return out
        return out

    def _hops(self, address: int, span: int, through: str) -> list[int]:
        """Offsets in the object that hold a pointer to an object of class ``through``."""
        data = self.blob(address, span) or b""
        return [off for off in range(0, len(data) - 7, 8)
                if self.r.is_a(struct.unpack_from("<Q", data, off)[0], through)]

    def candidates(self, cls: str, fd: dict, pairs) -> tuple[list[Cand], bool]:
        """``(the candidates that fit, whether the derived offset was among those tried and
        failed)``. Tried in order: the derived offset, last round's candidates, a search."""
        derived = Cand.of(fd) if fd.get("status") in ("unconfirmed", "refuted", CONFIRMED) else None
        prior = [c for c in (Cand.of(row) for row in fd.get("alts") or []) if c is not None]
        if fd.get("status") == "candidate" and Cand.of(fd) is not None:
            prior = [Cand.of(fd), *prior]
        if derived is not None and self.fits(derived, pairs):
            return [derived], False
        failed = derived is not None
        if prior:
            return [c for c in prior if self.fits(c, pairs)], failed
        span = self.table.span(cls)
        types = list(fd.get("search") or ([derived.type] if derived else []))
        out: list[Cand] = []
        if derived is not None and len(derived.at) > 1:
            out += self._search(pairs, [derived.type], HOP_SPAN, prefix=derived.at[:-1])
        through = fd.get("through")
        if through and pairs:
            for hop in self._hops(pairs[0][0], span, through):
                out += self._search(pairs, types, self.table.span(through), prefix=(hop,))
        if not out:
            out += self._search(pairs, types, span)
        return out, failed

    # --- deciding ---------------------------------------------------------------------------

    def decide(self, cls: str, name: str, fd: dict, pairs) -> None:
        """Fit one field on its (address, save value) pairs and write the outcome into ``fd``."""
        pairs = [(a, w) for a, w in pairs if w is not None]
        self.span = self.table.span(cls)
        if not pairs:
            self.report.add(cls, name, fd.get("status", "unknown"),
                            note="nothing in this save to check it against")
            return
        before, was = Cand.of(fd), fd.get("status")
        fits, failed = self.candidates(cls, fd, pairs)
        told = {w for _a, w in pairs if _informative(w)}
        distinct = len(told)
        if not fits:
            if (failed or fd.get("status") == "candidate") and distinct:
                fd["status"] = "refuted"
                fd["refuted"] = f"{self.today}: disagreed with the save on {len(pairs)} object(s)"
                fd.pop("alts", None)
                fd.pop("evidence", None)
                self.report.add(cls, name, "refuted", _where(Cand.of(fd)),
                                f"the derived offset disagreed with the save ({len(pairs)} objects) "
                                "and no other offset fits")
            else:
                self.report.add(cls, name, fd.get("status", "unknown"),
                                note=f"no offset agrees with the save on {len(pairs)} object(s)")
            return
        derived = before if not failed and was in ("unconfirmed", CONFIRMED) else None
        best = derived if derived in fits else min(fits)
        # Evidence belongs to one offset: another offset, or a refutation, starts it again.
        kept = fd.get("evidence") if best == before and not failed and was != "refuted" else None
        ev, fresh = _union(kept, told, len(pairs))
        enough = ev["distinct"] >= MIN_DISTINCT
        # Several offsets that fit are told apart only by a round that brings new values: copies
        # that still agree on three values the last round did not have are the same field.
        settled = len(fits) == 1 or derived in fits or (kept is not None and fresh >= MIN_DISTINCT)
        if failed:
            fd["refuted"] = f"{self.today}: the derived offset {_where(Cand.of(fd))} disagreed with the save"
        fd.update(best.row())
        fd["evidence"] = ev
        others = [c.row() for c in fits if c != best]
        if enough and settled and len(fits) <= MAX_ALTS:
            fd["status"] = CONFIRMED
            fd["confirmed"] = (f"{self.today}: agreed with the save on {ev['pairs']} object(s), "
                               f"{ev['distinct']} distinct values, {ev['rounds']} round(s)")
        else:
            fd["status"] = "candidate"
        if others and len(fits) <= MAX_ALTS:
            fd["alts"] = others
        else:
            fd.pop("alts", None)
        why = "" if fd["status"] == CONFIRMED else (
            f"{len(fits)} offsets fit" if len(fits) > 1 else
            f"only {ev['distinct']} distinct value(s) so far (needs {MIN_DISTINCT})")
        self.decided[(cls, name)] = fd["status"]
        self.report.add(cls, name, fd["status"], _where(best),
                        f"{len(pairs)} objects, {distinct} distinct" + (f"; {why}" if why else ""))

    # --- pairing ----------------------------------------------------------------------------

    def pair_by_key(self, cls: str, groups: list[tuple[list[int], list[dict]]]) -> list[tuple[int, dict]]:
        """Pair objects with records by the class's key field: the offset where the most records'
        keys turn up in exactly one object of their group (one group for a class found by scan,
        one per country for a class reached through a country's list: ids may repeat between
        countries). The key field is then decided on those pairs."""
        key = self.table.klass(cls).get("key")
        fd = self.table.field(cls, key) if key else None
        total = 0
        work = []
        for addrs, records in groups:
            keys = Counter(rec[key] for rec in records if rec.get(key) is not None) if fd else {}
            wanted = {rec[key]: rec for rec in records if keys.get(rec.get(key)) == 1}
            if wanted and addrs:
                work.append((addrs, wanted))
                total += len(wanted)
        if not work:
            return []
        self.span = span = self.table.span(cls)
        need = max(1, int(0.9 * total))
        stored = [c for c in [Cand.of(fd), *(Cand.of(r) for r in fd.get("alts") or [])] if c]
        everywhere = [Cand((off,), typ) for typ in fd.get("search") or ["i32"]
                      for off in range(0, span - _size(typ) + 1, 4 if _size(typ) <= 4 else 8)]
        best: tuple[int, Cand | None, list] = (0, None, [])
        for tried in (stored, everywhere):
            for cand in tried:
                pairs = []
                for addrs, wanted in work:
                    seen: dict = {}
                    for a in addrs:
                        seen.setdefault(self.read(a, cand), []).append(a)
                    pairs += [(seen[k][0], rec) for k, rec in wanted.items() if len(seen.get(k, ())) == 1]
                if len(pairs) > best[0]:
                    best = (len(pairs), cand, pairs)
            if best[0] >= need:
                break
        score, cand, pairs = best
        if cand is None or score < need:
            objects = sum(len(addrs) for addrs, _w in work)
            self.report.add(cls, key, fd.get("status", "unknown"),
                            note=f"no offset holds the save's ids ({total} records, {objects} objects)")
            return []
        if Cand.of(fd) != cand:
            fd.update({**cand.row(), "status": "candidate"})
            fd.pop("alts", None)
            fd.pop("evidence", None)
        self.decide(cls, key, fd, [(a, rec[key]) for a, rec in pairs])
        return pairs

    # --- the round --------------------------------------------------------------------------

    def run(self) -> Report:
        self.report.notes.append(f"country order: {len(self.expect['order'])} tags in the save")
        countries, rooted = self._countries()
        by_tag = {rec["_owner"]: a for a, rec in countries}
        self._fields("country", countries, skip="political_power" if not rooted else None)
        if rooted:
            self._settle_root()
        for cls, kl in self.table.classes.items():
            if kl.get("helper") or cls in ("country", "game_state"):
                continue
            records = self.expect.get(cls) or []
            if kl.get("locate") == "member":
                pairs = self._members(cls, kl, by_tag, records)
            else:
                addrs = [a for a in self.found.get(cls, ()) if self.r.is_a(a, cls)]
                pairs = self.pair_by_key(cls, [(addrs, records)])
                self._listing(cls, kl, addrs, pairs, records)
            self._fields(cls, pairs, skip=kl.get("key"))
        return self.report

    def _fields(self, cls: str, pairs: list[tuple[int, dict]], skip: str | None = None) -> None:
        for name, fd in (self.table.klass(cls).get("fields") or {}).items():
            if name == skip or fd.get("type") in ("array", "vector") or fd.get("of"):
                continue
            if not fd.get("save"):
                self.report.add(cls, name, fd.get("status", "unknown"), _where(Cand.of(fd)),
                                "the save has no value to check it against")
                continue
            self.decide(cls, name, fd, [(a, rec.get(name)) for a, rec in pairs])

    def _countries(self) -> tuple[list[tuple[int, dict]], bool]:
        """``(pairs, through the root)``. Countries by tag index in the root's table when the
        root is a game state object and the table reads as countries; which index the save's
        first country has (1, or 0) is the one where the derived political power agrees more.
        Otherwise by scan, with the political power as the key."""
        records = self.expect["country"]
        root, rd = self.r.root(), self.table.root("game_state") or {}
        fd = self.table.field("game_state", "countries") or {}
        table = self.r.countries() if root else None
        self.span = self.table.span("country")
        power = Cand.of(self.table.field("country", "political_power"))
        best: tuple[int, int, list] = (-1, 1, [])
        for base in (1, 0):
            pairs = [(table[i], rec) for rec in records
                     if 0 <= (i := rec["_index"] - 1 + base) < len(table or ()) and table[i]]
            agree = sum(1 for a, rec in pairs if power and _informative(rec.get("political_power"))
                        and same(self.read(a, power), rec["political_power"], power.type))
            if agree > best[0]:
                best = (agree, base, pairs)
        _agree, base, pairs = best
        if pairs and len(pairs) >= 0.9 * len(records):
            fd["index_base"] = self.r.index_base = base
            self.report.notes.append(f"{len(pairs)} of {len(records)} countries found by tag index "
                                     f"(the save's first country has index {base})")
            return pairs, True
        why = ("the root pointer is not a game state object" if not root else
               "the country table did not read as a list of countries" if not table else
               f"only {len(pairs)} of the save's {len(records)} countries are in the table")
        row = rd if not root else fd
        if records and row:
            row["status"] = "refuted"
            row["refuted"] = f"{self.today}: {why}"
        self.report.add("root", "game_state", rd.get("status", "unknown"), f"image+{rd.get('rva')}", why)
        addrs = [a for a in self.found.get("country", ()) if self.r.is_a(a, "country")]
        kl = self.table.klass("country")
        kl["key"] = "political_power"
        try:
            pairs = self.pair_by_key("country", [(addrs, records)])
        finally:
            kl.pop("key", None)
        self.report.notes.append("countries paired by scan and political power: "
                                 f"{len(pairs)} of {len(records)}")
        return pairs, False

    def _settle_root(self) -> None:
        """The root and the country table are as proven as the best country field this round
        read through them: a field that agrees with the save on every country proves the table
        it came by. A field confirmed in an earlier round and not checked now proves nothing."""
        rd, fd = self.table.root("game_state") or {}, self.table.field("game_state", "countries") or {}
        now = [s for (cls, _name), s in self.decided.items() if cls == "country"]
        status = CONFIRMED if CONFIRMED in now else "candidate" if "candidate" in now else None
        for name, row in (("root game_state", rd), ("game_state.countries", fd)):
            if status and row.get("status") != CONFIRMED:
                row["status"] = status
            if status == CONFIRMED:
                row.setdefault("confirmed",
                               f"{self.today}: a country field read through it agrees with the save")
            cls, _, fname = name.partition(".")
            where = f"image+{rd.get('rva')}" if row is rd else _where(Cand.of(fd))
            self.report.add(cls if fname else "root", fname or "game_state", row.get("status", "unknown"),
                            where, "as proven as the country fields read through it")
        if status == CONFIRMED:
            self.table.doc.setdefault("image", {})["tag_order"] = {
                "tags": list(self.expect["order"]), "playset": memsight.playset_key(self.expect["order"])}

    def _find_list(self, cls: str, fd: dict, owners: list[tuple[int, int]]) -> None:
        """A list field whose place is not derived (``via``: the pointers that lead to its
        object): the first offset, in that object or one pointer further, where every sampled
        country has a list of exactly as many objects of the class as the save says."""
        via = tuple(memsight.hexint(x) for x in fd.get("via") or ())
        span = memsight.hexint(fd.get("span") or 0x200)
        sample = [(a, n) for a, n in owners if n][:6]
        if not sample:
            return

        def holds(path: tuple[int, ...], typ: str) -> bool:
            for owner, count in sample:
                where = self.r.resolve(owner, path)
                got = self.r.decode(where, typ, of=cls) if where else None
                if got is None or len([p for p in got if p]) != count:
                    return False
            return True

        first = self.r.resolve(sample[0][0], (*via, 0))
        hops = [()] + [(off,) for off in range(0, span, 8)
                       if first and self.r.ptr(first + off) and self.r.ptr(first + off) % 8 == 0]
        for hop in hops:
            for off in range(0, span, 8):
                for typ in ("array", "vector"):
                    if holds((*via, *hop, off), typ):
                        fd.update({"at": [hex(x) for x in (*via, *hop, off)], "type": typ,
                                   "status": "candidate",
                                   "derived": fd.get("derived", "") + " Place found by the calibration: the "
                                   "list that is as long as the save's for every country sampled."})
                        return

    def _members(self, cls: str, kl: dict, by_tag: dict[str, int],
                 records: list[dict]) -> list[tuple[int, dict]]:
        """Objects reached through a country's list. The list field is confirmed when, for every
        country, it holds as many objects of the class as the save has records (``variants``: or
        as many as the records a named filter keeps, when the engine's list holds only those)."""
        pcls, pfield = kl["parent"]
        fd = self.table.field(pcls, pfield) or {}
        by_owner: dict[str, list[dict]] = {}
        for rec in records:
            by_owner.setdefault(rec["_owner"], []).append(rec)
        if memsight.path_of(fd) is None and fd.get("via"):
            self._find_list(cls, fd, [(a, len(by_owner.get(t, ()))) for t, a in by_tag.items()])
        if memsight.path_of(fd) is None:
            self.report.add(pcls, pfield, fd.get("status", "unknown"), note="the list was not found")
            return []
        lists = {tag: self.r.value(owner, pcls, pfield) for tag, owner in by_tag.items()}
        strange: set[int] = set()
        for tag, got in lists.items():
            if got is None and by_owner.get(tag):
                strange |= self._strangers(by_tag[tag], fd)
        best = None
        for variant in ["all", *(kl.get("variants") or {})]:
            keep = (kl.get("variants") or {}).get(variant)
            good = bad = filled = 0
            groups = []
            for tag, got in lists.items():
                want = [r for r in by_owner.get(tag, []) if keep is None or r.get(keep[0]) == keep[1]]
                if got is None:
                    bad += bool(want)
                    continue
                got = [p for p in got if p]
                if len(got) != len(want):
                    bad += 1
                    continue
                good += 1
                filled += bool(want)
                groups.append((got, want))
            if best is None or (bad, -filled) < (best[1], -best[2]):
                best = (good, bad, filled, groups, variant)
        good, bad, filled, groups, variant = best
        if kl.get("pair") == "order":
            pairs = [pair for got, want in groups for pair in zip(got, want, strict=True)]
        else:
            pairs = self.pair_by_key(cls, groups)
        note = f"{good} countries agree ({filled} with entries), {bad} do not"
        if variant != "all":
            note += f"; the list holds the {variant} entries only"
            fd["holds"] = variant
        if strange:
            note += "; entries start with vtable rva " + ", ".join(hex(v) for v in sorted(strange)[:4])
        if bad and by_tag:
            fd["status"] = "refuted"
            fd["refuted"] = f"{self.today}: {note}"
        elif filled:
            lengths = {f"{tag}:{len(by_owner.get(tag, ()))}" for tag in by_tag if by_owner.get(tag)}
            ev, _fresh = _union(fd.get("evidence"), lengths, good)
            fd["evidence"] = ev
            fd["status"] = CONFIRMED if ev["distinct"] >= MIN_DISTINCT else "candidate"
            if fd["status"] == CONFIRMED:
                fd["confirmed"] = (f"{self.today}: the list's length is the save's for every country, "
                                   f"{ev['distinct']} distinct (country, length) seen with entries")
        self.report.add(pcls, pfield, fd.get("status", "unknown"), _where(Cand.of(fd)), note)
        return pairs

    def _strangers(self, owner: int, fd: dict) -> set[int]:
        """Vtable RVAs of a list's entries when they are not the class the table names."""
        at = memsight.path_of(fd)
        where = self.r.resolve(owner, at) if at else None
        got = self.r.decode(where, fd.get("type") or "array") if where else None
        out = set()
        for p in got or []:
            vt = self.r.q(p) if p else None
            if vt:
                out.add(vt - self.r.base)
        return out

    def _listing(self, cls: str, kl: dict, addrs: list[int], pairs, records: list[dict]) -> None:
        """How the class is listed at read time: a holder's list whose entries are exactly the
        paired objects (read fresh each look), else the scan when it found nothing the save lacks
        (two rounds without a stray object)."""
        row = kl.get("instances")
        if row is None:
            return
        paired = {a for a, _rec in pairs}
        ids = {rec.get(kl.get("key")) for _a, rec in pairs}
        if not paired or len(paired) != len(records):
            self.report.add(cls, "(list)", row.get("status", "unknown"),
                            note=f"{len(paired)} of {len(records)} save records paired; nothing decided")
            return
        for hcls in kl.get("holders") or []:
            holders = [self.r.root()] if hcls == "game_state" else \
                [a for a in self.found.get(hcls, ()) if self.r.is_a(a, hcls)]
            if len(holders) != 1 or not holders[0]:
                continue
            for off in range(0, self.table.span(hcls), 8):
                for typ in ("array", "vector"):
                    got = self.r.decode(holders[0] + off, typ, of=cls)
                    if got and {p for p in got if p} == paired:
                        name = f"{cls}_list"
                        fields = self.table.klass(hcls).setdefault("fields", {})
                        fd = fields.setdefault(name, {"save": f"the save's {cls} records", "derived": (
                            "found by the calibration: the list in this object whose entries are "
                            "exactly the objects paired with the save")})
                        same_place = Cand.of(fd) == Cand((off,), typ) and row.get("route") == "holder"
                        ev, _fresh = _union(row.get("evidence") if same_place else None, ids, len(paired))
                        status = CONFIRMED if ev["distinct"] >= MIN_DISTINCT else "candidate"
                        fd.update({"at": [hex(off)], "type": typ, "of": cls, "status": status})
                        row.update({"route": "holder", "holder": hcls, "field": name, "status": status,
                                    "evidence": ev})
                        self.report.add(cls, "(list)", status, f"{hcls}+{off:#x} ({typ})",
                                        f"{len(paired)} entries, exactly the save's")
                        return
        strays = len(addrs) - len(paired)
        if row.get("route") == "holder":
            self.report.add(cls, "(list)", row.get("status", "unknown"),
                            note="the holder list of an earlier round was not found again")
            row.update({"status": "unknown", "route": None})
            return
        # The scan is the list only if it never finds an object the save lacks, and that has to
        # hold across a change: a round whose objects are the last round's shows nothing died.
        old = row.get("evidence") if row.get("route") == "scan" else None
        ev, _fresh = _union(old, ids, len(paired))
        gone = bool(old) and len(ids) < ev["distinct"]
        ev["exact"] = (old or {}).get("exact", 0) + (strays == 0)
        ev["turnover"] = (old or {}).get("turnover", 0) + gone
        status = "refuted" if ev["exact"] != ev["rounds"] else \
            CONFIRMED if ev["exact"] >= 2 and ev["turnover"] else "candidate"
        row.update({"route": "scan", "status": status, "evidence": ev})
        self.report.add(cls, "(list)", status, "scan",
                        f"{len(addrs)} objects found, {len(paired)} in the save, {strays} stray")


def _mark(value) -> str:
    return hashlib.sha1(repr(value).encode()).hexdigest()[:8]


def _union(ev: dict | None, values, pairs: int) -> tuple[dict, int]:
    """Evidence with this round added: ``distinct`` counts the union of the values seen over the
    rounds (kept as short hashes), so a value that stood still between two rounds counts once.
    Returns the evidence and how many values this round were new."""
    ev = ev or {}
    seen = list(ev.get("seen") or [])
    new = [m for m in sorted({_mark(v) for v in values}) if m not in seen]
    seen = (seen + new)[:MAX_SEEN]
    return {"rounds": ev.get("rounds", 0) + 1, "pairs": ev.get("pairs", 0) + pairs,
            "distinct": len(seen), "seen": seen}, len(new)


def _where(cand: Cand | None) -> str:
    return "-" if cand is None else " -> ".join(hex(x) for x in cand.at) + f" ({cand.type})"


def scan_targets(reader: Reader) -> dict[int, str]:
    """vtable address -> class for every class the calibration may need to find by scan."""
    out = {}
    for cls, kl in reader.table.classes.items():
        if kl.get("locate") in ("scan", "index") and reader.vtable(cls) is not None:
            out[reader.vtable(cls)] = cls
    return out


def paused(reader: Reader, wait: Callable[[], None]) -> bool:
    """True when the countries' political power (derived offset) reads the same twice, ``wait``
    apart: a game that is running changes it within a day. True too when it cannot be read."""
    def snap():
        table = reader.countries() or []
        return [reader.value(p, "country", "political_power") for p in table if p]

    first = snap()
    wait()
    return first == snap()


class CalibrationError(RuntimeError):
    """The round could not be run (wrong build, game not paused)."""


def vtables_of(exe: bytes, rtti_names: list[str]) -> dict[str, int | None]:
    """RTTI name -> RVA of the class's primary vtable in the executable ``exe`` (one pass)."""
    img = cmdmap.read_image(exe)
    tds = cmdmap._type_descriptors(img)
    tables = cmdmap._vtables(img, cmdmap._locators(img, tds))
    by_name: dict[str, list[int]] = {}
    for td, name in tds.items():
        by_name.setdefault(name, []).append(td)
    return {name: tables.get(by_name[name][0]) if len(by_name.get(name, ())) == 1 else None
            for name in rtti_names}


def check_vtables(table: memsight.Table, exe: bytes) -> list[str]:
    """What in the table's class list does not match the executable, in words (empty: all does)."""
    stamp = cmdmap.read_image(exe).timestamp
    if stamp != table.timestamp:
        return [f"the table is for PE timestamp {table.timestamp}, the executable has {stamp}"]
    names = {cls: kl["rtti"] for cls, kl in table.classes.items() if kl.get("rtti")}
    real = vtables_of(exe, list(names.values()))
    return [f"{cls}: vtable rva {table.vtable_rva(cls):#x} in the table, "
            f"{'none' if real[rtti] is None else hex(real[rtti])} in the executable"
            for cls, rtti in names.items() if real[rtti] != table.vtable_rva(cls)]


def rebase(table: memsight.Table, exe: bytes, today: str = "") -> list[str]:
    """Move the table to another build of the executable: the PE timestamp and every class's
    vtable RVA are read from ``exe``; every offset derived or confirmed on the old build goes
    back to ``unconfirmed`` (evidence, candidates and the stored country order are dropped), so
    the next round checks each against the save again and searches where it no longer fits.
    Returns what changed, in words."""
    img = cmdmap.read_image(exe)
    old = table.timestamp
    if old == img.timestamp:
        return []
    notes = [f"table moved from PE timestamp {old} to {img.timestamp}"]
    table.doc["image"] = {"pe_timestamp": img.timestamp, "rebased": f"{today}: from {old}"}
    names = {cls: kl["rtti"] for cls, kl in table.classes.items() if kl.get("rtti")}
    real = vtables_of(exe, list(names.values()))
    rows = [*(table.doc.get("roots") or {}).values()]
    for cls, kl in table.classes.items():
        rva = real.get(names.get(cls, ""))
        if cls in names:
            kl["vtable_rva"] = None if rva is None else hex(rva)
            if rva is None:
                notes.append(f"{cls}: the executable has no class {names[cls]}")
        if "instances" in kl:
            kl["instances"] = {"status": "unknown", "route": None}
        rows += list((kl.get("fields") or {}).values())
    for row in rows:
        for key in ("evidence", "alts", "confirmed", "refuted"):
            row.pop(key, None)
        has = row.get("rva") is not None or memsight.path_of(row) is not None
        row["status"] = "unconfirmed" if has else "unknown"
        if has:
            row["confidence"] = "low"
            row["derived"] = f"carried over from the build with PE timestamp {old}: " + row.get("derived", "")
    return notes


def run_round(mem, table: memsight.Table, save_text: str, *, unit_tags: tuple[str, ...] = (),
              today: str = "", wait: Callable[[], None] | None = None,
              log: Callable[[str], None] | None = None) -> Report:
    """One calibration round of the process ``mem`` against ``save_text``; the outcome is written
    into ``table`` (in memory: the caller saves it). ``wait`` (a pause of a second or two) turns
    on the check that the game is paused."""
    mem = memsight.ReadOnly(mem)
    date = re.search(r'^date="([^"]+)"', save_text[:4000], re.M)
    rounds = table.doc.setdefault("image", {}).setdefault("rounds", [])
    stamp = date.group(1) if date else None
    if stamp and stamp in rounds:
        raise CalibrationError(f"the save of {stamp} was already used for a round: a second round needs "
                               "another paused moment (let the game run some days, pause, save again)")
    base = memsight.find_base(mem, table.timestamp)
    if base is None:
        raise CalibrationError(f"no image loaded in the process has the table's PE timestamp "
                               f"{table.timestamp}: another build (rebase the table to this executable)")
    expect = expectations(save_text, unit_tags)
    reader = Reader(mem, table, base, order=expect["order"], strict=False)
    if wait is not None and not paused(reader, wait):
        raise CalibrationError("the game is not paused: political power changed between two reads")
    targets = scan_targets(reader)
    if log is not None:
        log(f"image at {base:#x}; scanning for {len(targets)} classes")
    found = memsight.scan_instances(mem, targets)
    if log is not None:
        log("found: " + ", ".join(f"{cls} {len(a)}" for cls, a in sorted(found.items())))
    report = Calibration(reader, expect, found, today=today, log=log).run()
    if stamp:
        rounds.append(stamp)
    return report
