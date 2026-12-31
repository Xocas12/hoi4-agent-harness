"""The play-ai texts in a game that is not vanilla (#1159).

The system prompts, tool descriptions and reference files are written for vanilla 1.20.2.1. A few
sentences in them state a vanilla fact: an event chain of 1935, what a democracy pays, a tag as an
example. How far they hold is read from the playset (guidance/scope.py), never from a mod's name:

* vanilla: every text is returned as it is, the same object.
* a total conversion: the sentence is left out. Nothing is put in its place but what the order or
  the playset's own files say.
* a mod that adds to vanilla: the sentence stays, and says it is the base game's.

A price or a time that comes from ``common/defines`` is the playset's own in both. The table names
the exact words it replaces; tests/test_1159_play_ai_vanilla_facts.py fails when a text no longer
holds them.

One game per process: ``use`` keeps its playset (baked.make_plan and responder.Responder set it).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from functools import cached_property

from .guidance import scope as S

_EMBARGO = ("EMBARGO_COST", "EMBARGO_THREAT_THRESHOLD")

#: The defines the harness itself charges or waits by (#1160), with the values of 1.20.2.1. Read
#: them with :func:`define`: a playset that sets one has its own.
DEFINES = {
    "EMBARGO_COST": 100, "REVOKE_EMBARGO_COST": 0, "EMBARGO_THREAT_THRESHOLD": 30,
    "GUARANTEE_COST": 15, "REVOKE_GUARANTEE_COST": 15,
    "NUM_DAYS_TO_ENABLE_KICKING_NEW_MEMBERS_OF_FACTION": 90,
    "BASE_CONDITIONAL_PEACE_WARESCORE_RATIO": 0.5,
    "ASSUME_FACTION_LEADERSHIP_PP_COST": 200, "ASSUME_FACTION_LEADERSHIP_COOLDOWN_DAYS": 180,
    "BECOME_FACTION_LEADER_INFLUENCE_THRESHOLD": 0.4, "FACTION_INITIATIVE_CHANGE_RULE_COST": 1,
    "NAVAL_INVASION_PREPARE_DAYS": 60, "BASE_NAVAL_INVASION_DIVISION_CAP": 4,
    "NAVAL_INVASION_PLAN_CAP": 1,
    "ASSIGN_FACILITY_TO_FACTION_INITIATIVE_COST": 1, "MAX_PROJECT_COUNT": 3,
    "FACTION_ASSIGN_SCIENTIST_COST": 25, "AMOUNT_OF_SUPPORTIVE_SCIENTISTS": 3,
}


@dataclass(frozen=True)
class Fact:
    """``old``: the words as written for vanilla. ``conversion`` and ``modded``: what they become.
    ``defines``: the defines ``old`` rests on; a playset that changes one gets ``conversion``.
    ``only_defines``: the fact is the engine's, so a conversion that keeps them keeps it."""

    old: str
    conversion: str
    modded: str | None = None
    defines: tuple[str, ...] = ()
    only_defines: bool = False


FACTS = (
    # surrender.SYSTEM_TEXT, in every role's system prompt
    Fact(" (Italy's war on Ethiopia can)", "", " (in the base game, Italy's war on Ethiopia can)"),
    Fact("the other side holds at least half of the war score (the game's \"War score in favor for the "
         "other side must be at least 50%\")",
         "the other side holds a large enough share of the war score",
         defines=("BASE_CONDITIONAL_PEACE_WARESCORE_RATIO",), only_defines=True),
    # responder.system_text (plan) and the guide view's line
    Fact("A play guide (levels, checked numbers, players' opinions) is at",
         "A play guide (how the game's engine works) is at",
         "A play guide (levels, vanilla's checked numbers, players' opinions of vanilla) is at"),
    Fact("how the game works and, in vanilla, numbers checked against its files and players' opinions; ",
         "how the game's engine works; "),
    # baked_effects.ORDERS and diplo_live.LIVE_NOTES: trade_embargo
    Fact("as the diplomacy screen does: an embargo costs 100 political power and needs the target to "
         "have generated 30 world tension (EMBARGO_COST, EMBARGO_THREAT_THRESHOLD), both scaled by your "
         "embargo_cost_factor and embargo_threshold_factor (a democracy pays 50 and needs 15, a "
         "fascist country pays 200); lifting it is free.",
         "as the diplomacy screen does: an embargo costs {EMBARGO_COST} political power, scaled by your "
         "embargo_cost_factor, and needs the target to have generated {EMBARGO_THREAT_THRESHOLD} world "
         "tension, scaled by your embargo_threshold_factor; lifting it {REVOKE_EMBARGO_COST}.",
         "as the diplomacy screen does: an embargo costs 100 political power and needs the target to "
         "have generated 30 world tension (EMBARGO_COST, EMBARGO_THREAT_THRESHOLD), both scaled by your "
         "embargo_cost_factor and embargo_threshold_factor (in the base game a democracy pays 50 and "
         "needs 15, a fascist country pays 200); lifting it is free.", (*_EMBARGO, "REVOKE_EMBARGO_COST")),
    Fact(" While the game runs an embargo costs what the screen charges (100 political power before your "
         "embargo_cost_factor: half for a democracy, double for a fascist country) and needs the target "
         "to have generated 30 world tension before your embargo_threshold_factor; lifting it is free.",
         "",
         " While the game runs an embargo costs what the screen charges (100 political power before your "
         "embargo_cost_factor: in the base game half for a democracy, double for a fascist country) and "
         "needs the target to have generated 30 world tension before your embargo_threshold_factor; "
         "lifting it is free.", (*_EMBARGO, "REVOKE_EMBARGO_COST")),
    # policy_effects.GUARANTEE_RULES, said when a guarantee is refused
    Fact("(its ideology's limit, e.g. 25% for a democracy and 40% for a neutral country, plus its spirits')",
         "(its ideology's limit, plus its spirits')",
         "(its ideology's limit, in the base game e.g. 25% for a democracy and 40% for a neutral country, "
         "plus its spirits')"),
    Fact("can_guarantee_other_ideologies (democracies in vanilla)", "can_guarantee_other_ideologies"),
    # world_file: the index of the world folder
    Fact('{"view": "find", "id": "Sudetenland"}', '{"view": "find", "id": "<word>"}'),
)

#: (define, vanilla's value, the words around it): the playset's own value goes in.
NUMBERS = (
    ("BASE_CONDITIONAL_PEACE_MONTHS", "3", "the war has gone on for at least {} months"),
    ("BASE_IMPROVE_RELATION_COST", "10", "improve relations ({} political power"),
    ("BASE_SEND_ATTACHE_COST", "100", "send an attache ({} political power"),
    ("AGENCY_UPGRADE_DAYS", "30", "{} days per upgrade as a player does"),
    ("AGENCY_UPGRADE_DAYS", "30", "queue_upgrade ({} days each"),
    ("AGENCY_CREATION_FACTORIES", "5", "found ({} civilian factories"),
    ("AGENCY_CREATION_DAYS", "30", "civilian factories for {} days), cancel_founding"),
    ("DAYS_BETWEEN_AIR_PRIORITIES_UPDATE", "4", "re-plans every {} days"),
    ("REVOKE_GUARANTEE_COST", "15", "as the diplomacy screen does: {} political power. Runs only"),
    ("GUARANTEE_COST", "15", "the political power price ({} for each guarantee"),
    ("NUM_DAYS_TO_ENABLE_KICKING_NEW_MEMBERS_OF_FACTION", "90", "a member for at least {} days"),
    ("RECALL_VOLUNTEERS_AFTER_ARRIVAL_COOLDOWN", "180", "The game's {}-day wait after the volunteers"),
    ("FACTION_INITIATIVE_CHANGE_RULE_COST", "1", "pays its price ({} faction initiative)"),
)

#: A country tag given as an example.
_EXAMPLE_TAG = re.compile(r",? e\.g\. ([A-Z][A-Z0-9]{2})(?![A-Za-z0-9])")


@dataclass
class Fitter:
    """The texts of one playset."""

    playset: object = None
    _done: dict[str, str] = field(default_factory=dict, repr=False)

    @cached_property
    def scope(self) -> S.Scope:
        try:
            return S.of(self.playset)
        except (OSError, AttributeError, TypeError, ValueError):    # a test's stand-in, a folder gone
            return S.VANILLA

    @property
    def conversion(self) -> bool:
        return self.scope.kind == "conversion"

    @cached_property
    def changed(self) -> dict[str, str]:
        """The defines the texts rest on that this playset sets to another value: name -> value."""
        base = {name: value for name, value, _words in NUMBERS} | DEFINES
        if self.scope.kind == "vanilla":
            return {}
        seen = re.compile(rf"\b({'|'.join(base)})\s*=\s*(-?[\d.]+)")
        found: dict[str, str] = {}
        for path in self.playset.layered("common/defines", "*.lua"):
            try:
                text = path.read_text(encoding="utf-8-sig", errors="replace")
            except OSError:
                continue
            found |= dict(seen.findall(re.sub(r"--[^\n]*", "", text)))
        return {k: f"{float(v):g}" for k, v in found.items() if float(v) != float(base[k])}

    def define(self, name: str) -> float:
        """The value of one of :data:`DEFINES` in this playset."""
        return float(self.changed.get(name, DEFINES[name]))

    @cached_property
    def tags(self) -> frozenset[str]:
        out: set[str] = set()
        for path in self.playset.layered("common/country_tags"):
            try:
                text = path.read_text(encoding="utf-8-sig", errors="replace")
            except OSError:
                continue
            out.update(re.findall(r"^\s*([A-Z][A-Z0-9]{2})\s*=", text, re.M))
        return frozenset(out)

    def text(self, text: str) -> str:
        if self.scope.kind == "vanilla" or not text:
            return text
        if text not in self._done:
            self._done[text] = self._fit(text)
        return self._done[text]

    def _filled(self, words: str) -> str:
        """The embargo's text with the playset's own price and threshold (#1160)."""
        if "{EMBARGO_COST}" not in words:
            return words
        if self.define("EMBARGO_THREAT_THRESHOLD") <= 0:      # nothing to wait for, so nothing said
            words = re.sub(r", and needs the target.*?embargo_threshold_factor", "", words)
        lift = self.define("REVOKE_EMBARGO_COST")
        for name in _EMBARGO:
            words = words.replace("{" + name + "}", f"{self.define(name):g}")
        return words.replace("{REVOKE_EMBARGO_COST}",
                             f"costs {lift:g} political power" if lift else "is free")

    def _fit(self, text: str) -> str:
        for fact in FACTS:
            if fact.old not in text:
                continue
            moved = any(d in self.changed for d in fact.defines)
            if moved or (self.conversion and not fact.only_defines):
                text = text.replace(fact.old, self._filled(fact.conversion))
            elif fact.modded is not None:
                text = text.replace(fact.old, fact.modded)
        if self.define("EMBARGO_THREAT_THRESHOLD") <= 0:
            text = text.replace("Waits until both hold.", "Waits until you have the political power.")
        for name, value, words in NUMBERS:
            if name in self.changed:
                text = text.replace(words.format(value), words.format(self.changed[name]))
        return _EXAMPLE_TAG.sub(lambda m: m[0] if not self.tags or m[1] in self.tags else "", text)

    def schema(self, node):
        """A JSON Schema with its descriptions fitted (the same object in vanilla)."""
        if self.scope.kind == "vanilla":
            return node
        if isinstance(node, dict):
            return {k: self.text(v) if k == "description" and isinstance(v, str) else self.schema(v)
                    for k, v in node.items()}
        return [self.schema(v) for v in node] if isinstance(node, list) else node


_current = Fitter()


def use(playset) -> None:
    """The playset of this process's game (None: vanilla)."""
    global _current
    if _current.playset is not playset:
        _current = Fitter(playset)


def current() -> Fitter:
    return _current


def define(name: str) -> float:
    """What the screen of this process's game charges or waits by (#1160)."""
    return _current.define(name)


def fit(text: str) -> str:
    return _current.text(text)
