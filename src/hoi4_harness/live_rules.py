"""Rules with a condition or a repeat, in a running game (#349).

A rule in the plan the game read at launch runs in the mod (baked.compile_plan, every game hour).
A rule the model adds or changes later cannot: the mod's files are read only at launch. While the
live channel is on, such a rule is held here and judged by the harness, and its orders go out
through the live queue (live_queue) when it fires. It also goes into the plan, marked
``"live": true``, so a relaunch carries it (the mod then runs it, and this file is reset).

Ownership, so no rule fires twice: at install (a fresh launch) ``live_rules.json`` is reset and
the launched rule ids recorded; a launched rule is never evaluated here. Dropping a launched rule
posts op 26 (``plan_off``), which sets the flag its compiled limit checks.

Where each condition's value comes from:

* ``after``, ``before``: the game hour of the newest line stamp (perception);
* ``enemy_in_state``, ``enemy_in_own_territory``: the front picture (perception's ``enemy_in``,
  the mod's ``div`` lines: enemy divisions inside states this country controls, #515);
* ``front_with``: the same picture (perception's ``front_holders``: the countries holding a state
  on the line, every div line not of this country being an enemy-held state that borders one of
  its own, #577). The picture lists a state only when a division of either side stands in it, so
  an enemy state bordering ours with nobody in it is not counted live (the launch plan's trigger
  counts it);
* ``pp_over``, ``stability_over``, ``war_support_over``: the country's own ``state`` line
  (perception.TRACKED: own numbers, no fog question);
* ``at_war``, ``at_war_with``, ``war_between``, ``capitulated``, ``exists``, ``faction_with``,
  ``controls_state``, ``focus_done``, ``surrender_over``: op 25 (``cond``) asks the game, which
  answers true (ok=1) or false (ok=2) for that one condition (baked.trigger's text).

``all``, ``any`` and ``not`` combine in three values (true, false, unknown); a rule fires only on
true. A probe goes out only for an unknown condition that decides the result, at most one per
rule per game hour and :data:`PROBES_PER_DAY` per game day across all rules, and only after a
line that may have changed it (an ``evt`` line: war, capitulation, annexation, faction, focus; a
``ctl`` line for the state) or once every :data:`RECHECK_HOURS` game hours as a backstop.

An answer is judged at least once before such a line can discard it (#357): in a war an ``evt``
line comes every few game hours, faster than the responder's tick, and every answer used to go
stale before any tick saw it, so no rule asked of the game ever fired. A fresh answer counts
whatever lines came after it, and however old it is, until one :meth:`LiveRules.tick` has
judged with it; from then on the lines and :data:`RECHECK_HOURS` make it stale as before. At
speed the game runs some 16 game hours a second, so a tick held up a second or two used to let a
true answer age past RECHECK_HOURS unjudged, and the rule was asked again instead of firing. An
answer a rule needs together with another stays fresh for it while that one probe is on its way
(a rule with two game conditions would otherwise re-ask one or the other for ever), and while the
rule waits out its one probe per game hour to send it; a re-probe after ok=0 or a timeout does
not renew the hold, so an answer cannot outlive the lines that came after it for long.

Fog: the harness learns only true or false for conditions in the vetted ``baked.CONDITIONS``
vocabulary, and only the model's own top-bar numbers. Nothing reads the world tree or the save.
"""

from __future__ import annotations

import json
import os
import re
import threading
from collections.abc import Callable, Iterable
from pathlib import Path

from .playset_countries import majors

RULES_FILE = "live_rules.json"
#: The shape of a country tag (front_with); ``refusal`` also checks it against the playset's tags.
_TAG = re.compile(r"^[A-Z][A-Z0-9]{2}$")
#: The conditions the harness judges from the lines, and the state-line field each reads.
LINE_ATOMS = {"pp_over": "pp", "stability_over": "stab", "war_support_over": "ws"}
TIME_ATOMS = ("after", "before")
#: The conditions judged from the front picture (perception's ``enemy_in``: the states this
#: country controls with an enemy division in them, as of the newest complete ``div`` run, #515).
FRONT_ATOMS = ("enemy_in_state", "enemy_in_own_territory", "front_with")
#: The conditions op 25 asks the game.
GAME_ATOMS = ("at_war", "at_war_with", "war_between", "capitulated", "exists", "faction_with",
              "controls_state", "focus_done", "surrender_over")
#: Steps surrender_over is asked in (op 25's table).
SURRENDER_STEPS = tuple(round(i / 10, 1) for i in range(1, 10))
#: Game hours an answer of the game stays good without a line that may have changed it.
RECHECK_HOURS = 24
#: Game hours a fired rule waits before it tries again an order the game's guard refused.
RETRY_HOURS = 24
PROBES_PER_DAY = 6
#: war_between pairs: every pair among this many target tags, picked by :func:`pair_tags` (the
#: model's own country, the person's, the majors, then the rest by weight): 190 pairs.
PAIR_TAGS = 20
#: The majors, after the model's own tag and the person's, in the war_between pairs.
MAJORS = ("GER", "SOV", "ENG", "FRA", "ITA", "JAP", "USA")
#: evt kinds that may change a game condition (perception's codes): war declared, capitulation,
#: enters a war, annexed, puppeted, joins a faction; ``focus``: the own focus line.
RELEVANT_EVTS = frozenset({"1", "2", "21", "23", "24", "25", "focus"})


# --- op 25's table --------------------------------------------------------------------------------


def pair_tags(tag: str, targets: Iterable[str], first: Iterable[str] = ()) -> list[str]:
    """The :data:`PAIR_TAGS` target tags whose pairs op 25 can ask war_between of: ``tag`` (the
    model's country), ``first`` (the person's country, the other models'), the majors, then the
    rest in modgen.DEFAULT_TAGS order (roughly by weight), then alphabetically. The targets come
    sorted alphabetically, and a plain slice of them used to give AFA..D01 and no major."""
    from .modgen import DEFAULT_TAGS

    targets = [t.upper() for t in targets]
    have = set(targets)
    out: list[str] = []
    for t in (tag, *first, *majors(MAJORS, live=False), *DEFAULT_TAGS, *sorted(targets)):
        t = str(t or "").upper()
        if t in have and t not in out:
            out.append(t)
        if len(out) >= PAIR_TAGS:
            break
    return out


def cond_items(index, tag: str, targets: Iterable[str], first: Iterable[str] = ()) -> list[str]:
    """Every condition op 25 can ask, as ``<atom>:<value>`` strings. ``first``: tags whose
    war_between pairs come before the majors' (the person's country)."""
    targets = [t.upper() for t in targets]
    items = ["at_war:yes", "at_war:no"]
    for atom in ("at_war_with", "capitulated", "exists", "faction_with"):
        items += [f"{atom}:{t}" for t in targets]
    majors = sorted(pair_tags(tag, targets, first))   # atom_item asks a pair in sorted order
    for i, a in enumerate(majors):
        items += [f"war_between:{a}|{b}" for b in majors[i + 1:]]
    items += [f"surrender_over:{step:g}" for step in SURRENDER_STEPS]
    states = sorted(int(s) for s in (getattr(index, "states", None) or {}) if str(s).isdigit())
    items += [f"controls_state:{s}" for s in states]
    try:
        focuses = sorted(index.focuses_for(tag.upper())) if hasattr(index, "focuses_for") else []
    except Exception:  # noqa: BLE001 - no focus tree read: no focus_done probes
        focuses = []
    items += [f"focus_done:{f}" for f in focuses]
    return items


def item_atom(item: str) -> dict:
    """The condition (``{atom: value}``) of one op 25 table entry."""
    atom, _, value = str(item).partition(":")
    if atom == "at_war":
        return {"at_war": value == "yes"}
    if atom == "war_between":
        return {"war_between": value.split("|")}
    if atom == "surrender_over":
        return {"surrender_over": float(value)}
    if atom == "controls_state":
        return {"controls_state": int(value)}
    return {atom: value}


def atom_item(atom: str, value) -> str | None:
    """The op 25 table entry asking ``{atom: value}``, or None when op 25 cannot ask it."""
    if atom == "at_war":
        return f"at_war:{'yes' if value else 'no'}"
    if atom == "war_between":
        if not isinstance(value, list) or len(value) != 2:
            return None
        a, b = sorted(str(v).upper() for v in value)
        return f"war_between:{a}|{b}"
    if atom == "surrender_over":
        try:
            step = round(float(value), 1)
        except (TypeError, ValueError):
            return None
        return f"surrender_over:{step:g}" if abs(step - float(value)) < 1e-9 else None
    if atom == "controls_state":
        try:
            return f"controls_state:{int(value)}"
        except (TypeError, ValueError):
            return None
    if atom in ("at_war_with", "capitulated", "exists", "faction_with"):
        return f"{atom}:{str(value).upper()}"
    if atom == "focus_done":
        return f"focus_done:{value}"
    return None


def _atoms(cond) -> list[tuple[str, object]]:
    if isinstance(cond, list):
        return [a for c in cond for a in _atoms(c)]
    if not isinstance(cond, dict) or len(cond) != 1:
        return []
    (key, value), = cond.items()
    if key in ("all", "any"):
        return [a for c in (value or []) for a in _atoms(c)]
    if key == "not":
        return _atoms(value)
    return [(key, value)]


def refusal(rule: dict, items: Iterable[str] | None) -> str | None:
    """Why the harness cannot judge ``rule``'s condition live, or None."""
    known = set(items) if items is not None else None
    for atom, value in _atoms(rule.get("when", {"always": True})):
        if atom in LINE_ATOMS or atom in TIME_ATOMS or atom == "always":
            continue
        if atom in FRONT_ATOMS:
            got = _front_value(atom, value)
            if got is None:
                return {"enemy_in_state": f"{atom} {value!r} is not a state id",
                        "front_with": f"{atom} takes a country tag or true"}.get(atom, f"{atom} takes true")
            if atom == "front_with" and got is not True and known is not None \
                    and f"exists:{got}" not in known:
                return f"front_with {value!r} is not a country tag in this playset"
            continue
        if atom not in GAME_ATOMS:
            return f"{atom} is not a condition the live channel can check"
        item = atom_item(atom, value)
        if item is None:
            hint = " (steps of 0.1 while the game runs)" if atom == "surrender_over" else ""
            return f"{atom} {value!r} cannot be checked live{hint}"
        if known is not None and item not in known:
            return f"{atom} {value!r} is not in the live condition table"
    return None


def _front_value(atom: str, value):
    """``enemy_in_own_territory``: True (it takes true); ``enemy_in_state``: the state id;
    ``front_with``: True or the tag; None: not a value the atom takes."""
    if atom == "enemy_in_own_territory":
        return True if value is True else None
    if atom == "front_with":
        if value is True:
            return True
        tag = str(value).strip().upper() if isinstance(value, str) else ""
        return tag if _TAG.match(tag) else None
    try:
        state = int(str(value).strip())
    except (TypeError, ValueError):
        return None
    return state if state > 0 else None


# --- three-valued evaluation ----------------------------------------------------------------------


def _date_hour(text: str) -> int | None:
    from .perception import game_hour

    try:
        y, m, d = (int(p) for p in str(text).split("."))
    except ValueError:
        return None
    return game_hour((y, m, d, 0))


def evaluate(cond, facts: dict, answers: dict[str, bool]) -> tuple[bool | None, set[str]]:
    """``(value, deciding)``: true, false or None (unknown), and the op 25 items whose unknown
    answers could decide it (empty when the value is known or no probe can help)."""
    if isinstance(cond, list):
        return evaluate({"all": cond}, facts, answers) if cond else (True, set())
    if not isinstance(cond, dict) or len(cond) != 1:
        return None, set()
    (key, value), = cond.items()
    if key == "always":
        return True, set()
    if key in ("all", "any"):
        parts = [evaluate(c, facts, answers) for c in (value or [])]
        stop = key == "any"       # any: one true decides; all: one false decides
        if any(v is stop for v, _ in parts):
            return stop, set()
        unknown = [need for v, need in parts if v is None]
        if not unknown:
            return (not stop), set()
        return None, set().union(*unknown)
    if key == "not":
        v, need = evaluate(value, facts, answers)
        return (None if v is None else not v), need
    if key in TIME_ATOMS:
        hour, at = facts.get("hour"), _date_hour(value)
        if hour is None or at is None:
            return None, set()
        return (hour > at if key == "after" else hour < at), set()
    if key == "front_with":
        holders, want = facts.get("front_holders"), _front_value(key, value)
        if holders is None or want is None:
            return None, set()
        return (bool(holders) if want is True else want in holders), set()
    if key in FRONT_ATOMS:
        held, want = facts.get("enemy_in"), _front_value(key, value)
        if held is None or want is None:
            return None, set()
        return (bool(held) if want is True else want in held), set()
    if key in LINE_ATOMS:
        have = facts.get(LINE_ATOMS[key])
        if have is None:
            return None, set()
        return float(have) > float(value), set()
    item = atom_item(key, value)
    if item is None:
        return None, set()
    if item in answers:
        return answers[item], set()
    return None, {item}


# --- the rules the harness holds ------------------------------------------------------------------


class LiveRules:
    """The rules added while the game runs, judged here.

    ``fire(rule)``: send the rule's orders (through the live queue). ``probe(item, rule_id)``:
    queue one op 25 post (the answer comes back through :meth:`answer`). ``plan_off(version)``:
    post op 26 for a launch-plan rule."""

    def __init__(self, tag: str, run_dir: Path | None, *, fire: Callable[[dict], None],
                 probe: Callable[[str, str], None], plan_off: Callable[[str], object] | None = None,
                 items: Iterable[str] | None = None, log: Callable[[str], None] | None = None):
        self.tag = tag.upper()
        self.run_dir = Path(run_dir) if run_dir else None
        self.fire_fn, self.probe_fn = fire, probe
        self.plan_off_fn = plan_off or (lambda rid: None)
        self.items = set(items) if items is not None else None
        self._log = log or (lambda message: None)
        self._lock = threading.RLock()
        self.rules: dict[str, dict] = {}
        self.state: dict[str, dict] = {}
        self.launched: set[str] = set()
        #: rule id -> the launched version (baked.plan_version): what op 26 switches off
        self.versions: dict[str, str] = {}
        self.facts: dict = {}
        #: item -> (answer, game hour it was given)
        self.answers: dict[str, tuple[bool, int | None]] = {}
        #: items answered since the last tick(): they count until a pass has judged with them (#357)
        self.unjudged: set[str] = set()
        #: judged items a rule needs together with another answer still to come: item -> {the
        #: awaited item: the hour its probe was queued}. The hold lasts while that one probe is on
        #: its way (a re-probe after ok=0 or a timeout does not renew it), whatever lines come
        self.holds: dict[str, dict[str, int]] = {}
        #: item -> the game hour from which its answer must be newer (a line may have changed it)
        self.stale_from: dict[str, int] = {}
        self._all_stale_from: int | None = None
        self.asked: dict[str, int] = {}             # item -> hour its probe was queued
        self.probes_by_day: dict[int, int] = {}
        #: ``() -> None`` called (outside the lock) when the lines reach a new game day: the
        #: responder judges on a thread of its own then, so a held rule is probed and fired while a
        #: long tick (a model call, a chat turn) holds the tick's own pass up (#906)
        self.on_day: Callable[[], None] | None = None
        #: ``(slot) -> bool | None``: whether an advisor slot has a free seat (picks.seat_free). A
        #: rule whose hire the game refused for a full slot waits on it (#1261, :meth:`wait_seat`)
        self.seat_free: Callable[[str], bool | None] | None = None
        self._day_seen: int | None = None
        self.fired: list[tuple[str, int | None]] = []
        self._load()

    # --- storage ---------------------------------------------------------------------------------

    def _path(self) -> Path | None:
        return self.run_dir / RULES_FILE if self.run_dir else None

    def _load(self) -> None:
        path = self._path()
        if path is None or not path.exists():
            return
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        self.launched = set(raw.get("launched") or [])
        self.versions = dict(raw.get("versions") or {})
        self.rules = dict(raw.get("rules") or {})
        self.state = dict(raw.get("state") or {})

    def save(self) -> None:
        path = self._path()
        if path is None:
            return
        body = {"tag": self.tag, "launched": sorted(self.launched), "versions": self.versions,
                "rules": self.rules, "state": self.state}
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_name(path.name + ".tmp")
            tmp.write_text(json.dumps(body, indent=1, default=str), encoding="utf-8")
            os.replace(tmp, path)
        except OSError:
            pass

    @staticmethod
    def reset_at_install(run_dir: Path | None, plan: dict | None, tag: str = "") -> None:
        """A fresh launch: the plan the game just read runs every rule it holds (the ``live``
        ones too), so the harness holds none, and records which ids the mod owns."""
        if run_dir is None:
            return
        from .baked import plan_version

        rules = [r for r in (plan or {}).get("rules") or []
                 if isinstance(r, dict) and r.get("id") and r.get("delivered") != "live"]
        launched = sorted(str(r.get("id")) for r in rules)
        versions = {str(r.get("id")): plan_version(r) for r in rules}
        path = Path(run_dir) / RULES_FILE
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"tag": tag.upper(), "launched": launched, "versions": versions,
                                    "rules": {}, "state": {}}, indent=1), encoding="utf-8")

    # --- the model's changes ----------------------------------------------------------------------

    def held(self, rid: str) -> bool:
        return rid in self.rules

    def is_launched(self, rid: str) -> bool:
        return rid in self.launched

    def check(self, rule: dict) -> str | None:
        """Why ``rule`` cannot be held live, or None."""
        return refusal(rule, self.items)

    def add(self, rule: dict) -> None:
        rid = str(rule["id"])
        with self._lock:
            self.rules[rid] = dict(rule)
            self.state[rid] = {"last_fire": None, "fired": False, "probed_at": None}
            self.save()

    def rearm(self, rid: str, orders: list[dict]) -> bool:
        """A fired one-shot rule whose ``orders`` the game's guard refused (political power, the
        order's own condition): hold it again with just those orders, so it fires again once its
        condition holds, at most every RETRY_HOURS game hours. False: not held here."""
        with self._lock:
            rule = self.rules.get(rid)
            if rule is None or rule.get("every_weeks") or not orders:
                return False
            hour = self.facts.get("hour")
            self.rules[rid] = {**rule, "do": [dict(o) for o in orders]}
            self.state[rid] = {**self.state.get(rid, {}), "fired": False,
                               "not_before": None if hour is None else hour + RETRY_HOURS}
            self.save()
            return True

    def wait_seat(self, rid: str, slot: str) -> bool:
        """#1261: the game refused rule ``rid``'s hire because ``slot`` is full. The rule is not
        judged (so not sent) again until :attr:`seat_free` says a seat is free; a new version of
        the rule from the model (:meth:`add`) starts over. False: not held here."""
        with self._lock:
            if rid not in self.rules:
                return False
            self.state[rid] = {**self.state.get(rid, {}), "wait_seat": slot}
            self.save()
            return True

    def _seat_waits(self, rid: str, st: dict) -> bool:
        """The rule still waits for a seat (unknown counts as still full: the game said full)."""
        slot = st.get("wait_seat")
        if not slot:
            return False
        try:
            free = self.seat_free(slot) if self.seat_free is not None else None
        except Exception:  # noqa: BLE001 - no reading: keep waiting
            free = None
        if free is not True:
            return True
        st.pop("wait_seat", None)
        st["not_before"] = None
        self._log(f"live rule {rid}: a seat in {slot} is free, its hire may go again")
        return False

    def hold(self, rid: str, order: dict) -> bool:
        """Stop posting ``order`` for rule ``rid`` (#1172: the game's guard refused it twice for
        the same reason). A rule left with no orders is dropped. False: not held here."""
        from .plan_readback import _order_key

        with self._lock:
            rule = self.rules.get(rid)
            if rule is None:
                return False
            key = _order_key(order)
            rest = [o for o in rule.get("do") or [] if not (isinstance(o, dict) and _order_key(o) == key)]
            if rest:
                self.rules[rid] = {**rule, "do": rest}
            else:
                self.rules.pop(rid)
                self.state.pop(rid, None)
            self.save()
            return True

    def drop(self, rid: str) -> str:
        """Drop a rule now: ``held`` (the harness stops judging it), ``launched`` (op 26 was
        queued for the mod's copy) or ``unknown``."""
        with self._lock:
            if rid in self.rules:
                self.rules.pop(rid)
                self.state.pop(rid, None)
                self.save()
                return "held"
        if rid in self.launched:
            self.plan_off_fn(self.versions.get(rid, rid))
            with self._lock:
                self.launched.discard(rid)
                self.save()
            return "launched"
        return "unknown"

    # --- what the game's lines say -------------------------------------------------------------------

    def on_batch(self, info: dict) -> None:
        """perception's batch hook: the newest stamp, the own state numbers, and which evt kinds
        and ctl states the batch carried (no foreign number is read: fog)."""
        from .perception import game_hour

        new_day = False
        with self._lock:
            hour = game_hour(info.get("stamp"))
            if hour is not None:
                self.facts["hour"] = hour
                day = hour // 24
                new_day = self._day_seen is not None and day > self._day_seen
                if self._day_seen is None or day > self._day_seen:
                    self._day_seen = day
            for key, value in (info.get("numbers") or {}).items():
                if key in ("pp", "stab", "ws"):
                    self.facts[key] = value
            if info.get("enemy_in") is not None:
                self.facts["enemy_in"] = {int(s) for s in info["enemy_in"]}
            if info.get("front_holders") is not None:
                self.facts["front_holders"] = {str(t).upper() for t in info["front_holders"]}
            now = self.facts.get("hour")
            if now is None:
                return
            if any(str(k) in RELEVANT_EVTS for k in info.get("evts") or ()):
                # a war, capitulation, annexation, faction change or completed focus may change
                # any game condition: every answer must be newer than this hour
                self._all_stale_from = now
            for state in info.get("ctl") or ():
                self.stale_from[f"controls_state:{int(state)}"] = now
        if new_day and self.on_day is not None:
            try:
                self.on_day()
            except Exception as exc:  # noqa: BLE001 - the lines go on whatever the judge does
                self._log(f"live rules {self.tag}: new day: {type(exc).__name__}: {exc}")

    def answer(self, item: str, ok: int) -> None:
        """op 25's ack: ok=1 true, ok=2 false (ok=0: the game did not know it: no answer)."""
        with self._lock:
            self.asked.pop(item, None)
            if ok in (1, 2):
                self.answers[item] = (ok == 1, self.facts.get("hour"))
                self.unjudged.add(item)
                self.holds.pop(item, None)

    def _known(self) -> dict[str, bool]:
        hour = self.facts.get("hour")
        out = {}
        for item, (value, at) in self.answers.items():
            if item in self.unjudged or self._hold_on(item, hour):
                out[item] = value       # not judged yet, or held for one probe still on its way
                continue
            if at is None or hour is None:
                continue
            if hour - at >= RECHECK_HOURS:
                continue
            floor = max(self.stale_from.get(item, -1), self._all_stale_from or -1)
            if at < floor:
                continue        # judged once already, and a line since may have changed it
            out[item] = value
        return out

    # --- judging ----------------------------------------------------------------------------------

    def tick(self) -> list[str]:
        """Judge every held rule once; fire the true ones; probe what decides the unknown ones.
        Returns the ids fired."""
        fired = []
        probed = False
        with self._lock:
            hour = self.facts.get("hour")
            known = self._known()
            #: answers a rule needs with a probe on its way: item -> {awaited item: hour asked}
            waiting: dict[str, dict[str, int]] = {}
            #: answers a rule could not yet ask the rest for (one probe per rule per game hour)
            pending: set[str] = set()
            # the rule probed longest ago asks first, so PROBES_PER_DAY cannot starve one rule
            order = sorted(self.rules.items(), key=lambda kv: (
                (self.state.get(kv[0]) or {}).get("probed_at") is not None,
                (self.state.get(kv[0]) or {}).get("probed_at") or 0))
            for rid, rule in order:
                st = self.state.setdefault(rid, {"last_fire": None, "fired": False, "probed_at": None})
                weeks = rule.get("every_weeks")
                if st.get("fired") and not weeks:
                    continue
                if self._seat_waits(rid, st):
                    continue            # a hire refused for a full slot: not until a seat frees
                if st.get("not_before") is not None and (hour is None or hour < st["not_before"]):
                    continue            # an order the guard refused: not again yet
                if weeks and st.get("last_fire") is not None:
                    if hour is None or hour < st["last_fire"] + int(weeks) * 168:
                        continue
                value, deciding = evaluate(rule.get("when", {"always": True}), self.facts, known)
                if value is True:
                    st["fired"] = True
                    st["last_fire"] = hour
                    fired.append(rid)
                    self.fired.append((rid, hour))
                elif value is None and deciding and hour is not None:
                    probed = self._probe(rid, st, sorted(deciding), hour) or probed
                    mine = self._items(rule) & set(known)
                    on_way = {i: self.asked[i] for i in deciding
                              if i in self.asked and hour - self.asked[i] < RECHECK_HOURS}
                    if on_way:
                        # the answer that decides it is on its way: keep the ones it goes with
                        for item in mine:
                            waiting.setdefault(item, {}).update(on_way)
                    elif self._gated(st, hour):
                        # judged in the hour of the rule's last probe, so the next one cannot go
                        # out yet: keep them unjudged until a later pass can ask the rest
                        pending |= mine
            # this pass judged with every fresh answer it could use: later lines and age may
            # discard them, except those a rule needs together with one probe still on its way
            # (a hold starts once, when the answer is first judged: re-asking the other item
            # does not renew it): in a war an evt line comes between any two answers
            for item in set(known) & self.unjudged - pending:
                if item in waiting:
                    self.holds[item] = waiting[item]
            self.unjudged -= set(known) - pending
            for item in [i for i in self.holds if not self._hold_on(i, hour)]:
                del self.holds[item]
            if fired or probed:
                self.save()
        for rid in fired:
            try:
                self.fire_fn(self.rules[rid])
            except Exception as exc:  # noqa: BLE001 - a failed send is logged, the rule stays fired
                self._log(f"live rule {rid}: could not send its orders ({type(exc).__name__}: {exc})")
        return fired

    @staticmethod
    def _items(rule: dict) -> set[str]:
        """The op 25 items ``rule``'s condition reads."""
        out = set()
        for atom, value in _atoms(rule.get("when", {"always": True})):
            item = atom_item(atom, value) if atom in GAME_ATOMS else None
            if item is not None:
                out.add(item)
        return out

    def _hold_on(self, item: str, hour: int | None) -> bool:
        """``item`` is held, and a probe it waits on is still the one on its way, or answered and
        not yet judged."""
        for other, at in (self.holds.get(item) or {}).items():
            if other in self.unjudged:
                return True
            if self.asked.get(other) == at and hour is not None and hour - at < RECHECK_HOURS:
                return True
        return False

    def _gated(self, st: dict, hour: int) -> bool:
        """A probe for this rule would go out but for the one-per-game-hour limit."""
        at = st.get("probed_at")
        return (at is not None and hour - at < 1
                and self.probes_by_day.get(hour // 24, 0) < PROBES_PER_DAY)

    def _probe(self, rid: str, st: dict, items: list[str], hour: int) -> bool:
        """Queue at most one probe for ``rid``; True when one went out."""
        if st.get("probed_at") is not None and hour - st["probed_at"] < 1:
            return False
        day = hour // 24
        for item in items:
            if item in self.asked and hour - self.asked[item] < RECHECK_HOURS:
                continue        # asked already, the answer is on its way
            if self.probes_by_day.get(day, 0) >= PROBES_PER_DAY:
                return False
            self.probes_by_day[day] = self.probes_by_day.get(day, 0) + 1
            self.asked[item] = hour
            st["probed_at"] = hour
            self.probe_fn(item, rid)
            return True         # one probe per rule per game hour
        return False
