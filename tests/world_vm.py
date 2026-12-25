"""A small world for the mod's world-diplomacy script (llm_bridge_world*.txt): many countries,
scopes (THIS/ROOT/PREV/FROM/var:), scoped flags (name@ROOT), factions, guarantees, pacts, access,
lend-lease, states and divisions. It runs the mod's own text through the script parser, so a
wrong scope or a branch that prints twice shows up as a wrong line here.

It models only what that script uses; any other key is recorded in ``unknown`` and the tests
assert that list is empty. Where the game's answer is unknown the model takes the strict side:
``is_in_faction_with`` a country's own tag is false, so the script must not depend on it.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from hoi4_harness.modcontext.script import parse

MOD = Path(__file__).resolve().parents[1] / "mod" / "llm_bridge"
FILES = ("common/scripted_effects/llm_bridge_world.txt",
         "common/scripted_triggers/llm_bridge_world_triggers.txt")
ON_ACTIONS = "common/on_actions/llm_bridge_world_on_actions.txt"


@dataclass(eq=False)
class C:
    tag: str
    harness: bool = False
    major: bool = False
    flags: set[str] = field(default_factory=set)
    vars: dict[str, object] = field(default_factory=dict)
    leader: str | None = None          # faction leader's tag (own tag when it leads)
    guarantees: set[str] = field(default_factory=set)     # tags this country guarantees
    access_to: set[str] = field(default_factory=set)      # tags whose land it may cross
    lendlease_to: set[str] = field(default_factory=set)
    naps: set[str] = field(default_factory=set)
    wars: set[str] = field(default_factory=set)
    neighbours: set[str] = field(default_factory=set)
    #: The ruling party and its ideology as the game's loc objects print them (GetRulingParty,
    #: GetRulingIdeology).
    party: str = ""
    ideology: str = ""


@dataclass(eq=False)
class S:
    id: int
    controller: str
    neighbours: set[int] = field(default_factory=set)
    divisions: list[str] = field(default_factory=list)   # owner tag of each division
    one_state_island: bool = False
    coastal: bool = False


@dataclass(eq=False)
class D:
    owner: str


class World:
    def __init__(self, mod_dir: Path = MOD):
        self.countries: dict[str, C] = {}
        self.states: dict[int, S] = {}
        self.effects: dict[str, list] = {}
        self.triggers: dict[str, list] = {}
        for rel in FILES:
            for key, _, value in parse((mod_dir / rel).read_text(encoding="utf-8-sig")):
                if key and isinstance(value, list):
                    (self.triggers if "scripted_triggers" in rel else self.effects)[key] = value
        self.on_actions: dict[str, list] = {}
        for key, _, value in parse((mod_dir / ON_ACTIONS).read_text(encoding="utf-8-sig")):
            if key == "on_actions":
                for on, _, body in value:
                    if on:
                        effect = next(v for k, _, v in body if k == "effect")
                        self.on_actions[on] = effect
        self.log: list[str] = []
        self.unknown: list[str] = []
        self.day = 0
        #: Global flags and the day each was set (has_global_flag's ``days`` reads the age).
        self.global_flags: dict[str, int] = {}
        #: Which war each warring pair is in (``war(..., name=)``): has_war_together_with is "on
        #: the same side of a war" (triggers_documentation.md:5091), so two separate wars on one
        #: enemy are not together. Unnamed wars are all one war, the old model.
        self.war_names: dict[frozenset, str] = {}

    # --- the world ---------------------------------------------------------------------------

    def add(self, tag: str, **kw) -> C:
        self.countries[tag] = C(tag, **kw)
        return self.countries[tag]

    def border(self, a: str, b: str) -> None:
        self.countries[a].neighbours.add(b)
        self.countries[b].neighbours.add(a)

    def war(self, a: str, b: str, name: str = "") -> None:
        self.countries[a].wars.add(b)
        self.countries[b].wars.add(a)
        self.war_names[frozenset((a, b))] = name

    def peace(self, a: str, b: str) -> None:
        self.countries[a].wars.discard(b)
        self.countries[b].wars.discard(a)

    def nap(self, a: str, b: str, on: bool = True) -> None:
        for x, y in ((a, b), (b, a)):
            (self.countries[x].naps.add if on else self.countries[x].naps.discard)(y)

    # --- time --------------------------------------------------------------------------------

    def fire(self, on: str, root: str, from_: str | None = None) -> None:
        body = self.on_actions.get(on)
        if body is None:
            return
        r = self.countries[root]
        ctx = {"THIS": r, "ROOT": r, "PREV": None, "FROM": self.countries.get(from_ or "")}
        self._block(ctx, body)

    def tick(self, days: int = 1) -> None:
        """on_daily for every country, and on_weekly every seventh day, as the game does."""
        for _ in range(days):
            self.day += 1
            for tag in list(self.countries):
                self.fire("on_daily", tag)
            if self.day % 7 == 0:
                for tag in list(self.countries):
                    self.fire("on_weekly", tag)

    def lines(self) -> list[str]:
        out, self.log = self.log, []
        return out

    # --- scopes ------------------------------------------------------------------------------

    def _target(self, ctx, raw: str):
        if raw in ("THIS", "ROOT", "PREV", "FROM"):
            return ctx[raw]
        if raw.startswith("var:"):
            return ctx["THIS"].vars.get(raw[4:])
        if raw == "THIS.faction_leader":
            leader = ctx["THIS"].leader
            return self.countries.get(leader) if leader else None
        if re.fullmatch(r"[A-Z][A-Z0-9]{2}", raw):
            return self.countries.get(raw)
        self.unknown.append(f"target {raw}")
        return None

    @staticmethod
    def _enter(ctx, scope):
        return {"THIS": scope, "ROOT": ctx["ROOT"], "PREV": ctx["THIS"], "FROM": ctx["FROM"]}

    def _flag(self, ctx, raw: str) -> str:
        if "@" in raw:
            name, who = raw.split("@", 1)
            return f"{name}@{ctx[who].tag}"
        return raw

    def _is_scope_key(self, key: str) -> bool:
        return key in ("THIS", "ROOT", "PREV", "FROM", "OWNER", "CONTROLLER") or key.startswith("var:") \
            or bool(re.fullmatch(r"[A-Z][A-Z0-9]{2}", key))

    def _scope_of(self, ctx, key: str):
        this = ctx["THIS"]
        if key == "OWNER":
            return self.countries.get(this.owner) if isinstance(this, D) else None
        if key == "CONTROLLER":
            return self.countries.get(this.controller) if isinstance(this, S) else None
        return self._target(ctx, key)

    # --- effects -----------------------------------------------------------------------------

    def _block(self, ctx, nodes) -> None:
        done = None
        for key, _op, value in nodes:
            if key in ("if", "else_if", "else"):
                if key == "if":
                    done = False
                elif done is None:
                    self.unknown.append(f"{key} without if")
                    continue
                if done:
                    continue
                limit = next((v for k, _, v in value if k == "limit"), []) if key != "else" else []
                if key == "else" or self._all(ctx, limit):
                    done = True
                    self._block(ctx, [n for n in value if n[0] != "limit"])
                continue
            done = None
            self._effect(ctx, key, value)

    def _effect(self, ctx, key, value) -> None:
        this = ctx["THIS"]
        if key == "log":
            self.log.append(self._expand(ctx, value))
        elif key == "set_country_flag":
            this.flags.add(self._flag(ctx, value))
        elif key == "set_global_flag":
            self.global_flags.setdefault(value, self.day)
        elif key == "clr_country_flag":
            this.flags.discard(self._flag(ctx, value))
        elif key == "set_variable":
            (name, _, raw), = value
            this.vars[name] = self._target(ctx, raw)
        elif key == "clear_variable":
            this.vars.pop(value, None)
        elif key == "every_other_country":
            limit = next((v for k, _, v in value if k == "limit"), [])
            body = [n for n in value if n[0] != "limit"]
            for other in list(self.countries.values()):
                if other is this:
                    continue
                inner = self._enter(ctx, other)
                if self._all(inner, limit):
                    self._block(inner, body)
        elif self._is_scope_key(key):
            scope = self._scope_of(ctx, key)
            if scope is not None:
                self._block(self._enter(ctx, scope), value)
        elif value == "yes" and key in self.effects:
            self._block(ctx, self.effects[key])
        else:
            self.unknown.append(f"effect {key}")

    def _expand(self, ctx, text: str) -> str:
        def repl(m):
            who, what = m.group(1), m.group(2)
            if what == "GetTag" and who in ctx and ctx[who] is not None:
                return ctx[who].tag
            if what in ("GetRulingParty", "GetRulingIdeology") and who in ctx and ctx[who] is not None:
                return ctx[who].party if what == "GetRulingParty" else ctx[who].ideology
            self.unknown.append(f"loc {m.group(0)}")
            return m.group(0)
        return re.sub(r"\[(\w+)\.(\w+)\]", repl, text)

    # --- triggers ----------------------------------------------------------------------------

    def _all(self, ctx, nodes) -> bool:
        return all(self._trigger(ctx, k, op, v) for k, op, v in nodes)

    def _country_rel(self, ctx, key, raw) -> bool:
        this, other = ctx["THIS"], self._target(ctx, raw)
        if other is None:
            return False
        if key == "is_guaranteed_by":
            return this.tag in other.guarantees
        if key == "has_guaranteed":
            return other.tag in this.guarantees
        if key == "gives_military_access_to":
            return this.tag in other.access_to
        if key == "has_military_access_to":
            return other.tag in this.access_to
        if key == "is_lend_leasing":
            return other.tag in this.lendlease_to
        if key == "has_non_aggression_pact_with":
            return other.tag in this.naps
        if key == "has_war_with":
            return other.tag in this.wars
        if key == "has_war_together_with":
            # On one side of one war: a common enemy in the same war, not at war with each other.
            names = self.war_names
            return other is not this and other.tag not in this.wars and any(
                names.get(frozenset((this.tag, e)), "") == names.get(frozenset((other.tag, e)), "")
                for e in this.wars & other.wars)
        if key == "is_in_faction_with":
            return other is not this and this.leader is not None and this.leader == other.leader
        if key == "tag":
            return other is this
        if key == "is_controlled_by":
            return isinstance(this, S) and this.controller == other.tag
        raise KeyError(key)

    def _trigger(self, ctx, key, op, value) -> bool:
        this = ctx["THIS"]
        yes = value == "yes"
        if key == "NOT":
            return not any(self._trigger(ctx, k, o, v) for k, o, v in value)
        if key == "OR":
            return any(self._trigger(ctx, k, o, v) for k, o, v in value)
        if key == "AND":
            return self._all(ctx, value)
        if key in ("is_guaranteed_by", "has_guaranteed", "gives_military_access_to",
                   "has_military_access_to", "is_lend_leasing", "has_non_aggression_pact_with",
                   "has_war_with", "has_war_together_with", "is_in_faction_with", "tag",
                   "is_controlled_by"):
            return self._country_rel(ctx, key, value)
        if key == "has_country_flag":
            return self._flag(ctx, value) in this.flags
        if key == "has_global_flag":
            if isinstance(value, str):
                return value in self.global_flags
            spec = {k: (o, v) for k, o, v in value}
            name = spec.pop("flag")[1]
            if name not in self.global_flags:
                return False
            for k, (o, v) in spec.items():
                if k != "days" or o not in (">", "<"):
                    self.unknown.append(f"has_global_flag {k} {o}")
                    return False
                age = self.day - self.global_flags[name]
                if not (age > int(v) if o == ">" else age < int(v)):
                    return False
            return True
        if key == "always":
            return yes
        if key == "is_coastal":
            return this.coastal == yes
        if key == "has_variable":
            return value in this.vars
        if key == "is_in_faction":
            return (this.leader is not None) == yes
        if key == "is_faction_leader":
            return (this.leader == this.tag) == yes
        if key == "is_major":
            return this.major == yes
        if key == "has_war":
            return bool(this.wars) == yes
        if key == "llm_bridge_is_harness":
            return this.harness == yes
        if key == "is_one_state_island":
            return this.one_state_island == yes
        if key == "any_country":
            return any(self._all(self._enter(ctx, c), value) for c in list(self.countries.values()))
        if key == "any_neighbor_country":
            return any(self._all(self._enter(ctx, self.countries[t]), value) for t in sorted(this.neighbours)
                       if t in self.countries)
        if key == "any_enemy_country":
            return any(self._all(self._enter(ctx, self.countries[t]), value) for t in sorted(this.wars)
                       if t in self.countries)
        if key == "any_state":
            return any(self._all(self._enter(ctx, s), value) for s in self.states.values())
        if key == "all_neighbor_state":
            return all(self._all(self._enter(ctx, self.states[i]), value) for i in sorted(this.neighbours))
        if key == "any_state_division":
            return any(self._all(self._enter(ctx, D(o)), value) for o in this.divisions)
        if self._is_scope_key(key):
            scope = self._scope_of(ctx, key)
            return scope is not None and self._all(self._enter(ctx, scope), value)
        if yes and key in self.triggers:
            return self._all(ctx, self.triggers[key])
        self.unknown.append(f"trigger {key}")
        return False
