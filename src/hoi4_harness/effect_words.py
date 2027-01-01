"""What an idea, law, focus, decision or event option does, in the words its tooltip uses (#1314).

A person hovers a spirit, a law, an advisor, a focus, a decision or an event option and reads:

* each modifier by the game's own name with its number ("Stability: +0.1"): the playset's
  localisation ``MODIFIER_<KEY>``, or the key itself for a modifier a mod defines in
  ``common/modifier_definitions`` (that file's comment: "modifier_token will be used for tooltip
  localization");
* each effect in words ("political power +75", "adds spirit Four Year Plan"), the text of a
  ``custom_effect_tooltip`` in place of its key, and ``effect_tooltip`` blocks as written;
* never what a ``hidden_effect`` does, the AI's ``ai_chance`` / ``ai_will_do`` weights, nor the
  flags and variables scripts keep for themselves.

Percent or not. The engine decides which modifiers it shows as a percent, and the install's
modifiers_documentation.md gives only "Number with N decimal places" for all 750 of them. Only a
modifier a playset defines in ``common/modifier_definitions`` says (``value_type = percentage``
or ``percentage_in_hundred``). So a percent sign is written only there; every other number is the
value as the game stores it (0.1 where the screen may say +10%, 0.015 for the conscription law),
and the looks carry :data:`NUMBERS_NOTE` once. A guess from the name would be wrong for some
(``conscription`` is a factor without ``_factor``; ``max_planning`` is a percent too).

Effects the renderer does not know keep their game name and value (``set_demilitarized_zone no``):
no word is invented for them.
"""

from __future__ import annotations

import re

from . import savescan as S
from .modcontext import script as P

#: Said once per look that shows numbers from this module.
NUMBERS_NOTE = ("numbers are as the game stores them: a modifier the screen shows as a percent "
                "reads 0.1 for +10%; a % sign is written only where the playset's files say the "
                "modifier is a percent")

#: Never shown anywhere: what a hidden_effect does and the AI's weights.
HIDDEN = frozenset({"hidden_effect", "ai_chance", "ai_will_do"})
#: The script's own bookkeeping: flags, variables, arrays, the log. No tooltip lists them.
BOOKKEEPING = frozenset({
    "log", "set_country_flag", "clr_country_flag", "set_global_flag", "clr_global_flag",
    "set_state_flag", "clr_state_flag", "set_character_flag", "clr_character_flag",
    "set_unit_leader_flag", "set_variable", "add_to_variable", "subtract_from_variable",
    "multiply_variable", "divide_variable", "clamp_variable", "round_variable", "modulo_variable",
    "set_temp_variable", "add_to_temp_variable", "subtract_from_temp_variable",
    "multiply_temp_variable", "divide_temp_variable", "clamp_temp_variable", "round_temp_variable",
    "set_variable_to_random", "set_temp_variable_to_random", "add_to_array", "remove_from_array",
    "clear_array", "resize_array", "add_to_temp_array", "remove_from_temp_array",
    "clear_temp_array", "mark_focus_tree_layout_dirty",
})
#: Keys of an option, idea or decision block that are not effects (its name, conditions, art).
META = frozenset({
    "name", "trigger", "original_recipient_only", "set_cosmetic_tag", "drop_cosmetic_tag", "icon",
    "picture", "allowed", "visible", "available", "cancel", "allowed_civil_war",
    "allowed_to_remove", "on_add", "on_remove", "cost", "removal_cost", "sprite", "ledger",
    "highlight_states", "search_filters", "is_good", "historical_ai", "prerequisite",
    "mutually_exclusive", "x", "y", "relative_position_id", "dynamic", "default",
    "custom_tooltip_key",
})
DROP = HIDDEN | BOOKKEEPING | META
#: Blocks whose entries are shown as written (the tooltip lists them but does not run them).
SHOWN_AS_IS = ("effect_tooltip",)
#: ``key = value`` effects said in words: key -> what it changes.
AMOUNTS = {
    "add_political_power": "political power", "add_stability": "stability",
    "add_war_support": "war support", "army_experience": "army experience",
    "navy_experience": "navy experience", "air_experience": "air experience",
    "add_manpower": "manpower", "add_command_power": "command power",
    "add_research_slot": "research slots", "add_threat": "world tension",
    "add_extra_state_shared_building_slots": "building slots in the state",
    "add_compliance": "compliance", "add_resistance": "resistance",
    "add_fuel": "fuel", "add_mio_funds": "MIO funds", "add_mio_size": "MIO size",
}
#: Scope words a block may open with, shown as written ("every owned state: ...").
_SCOPE_HINT = re.compile(r"^(?:every|random|all|any)_|^(?:ROOT|FROM|PREV|THIS|owner|controller|"
                         r"capital_scope|overlord|faction_leader)$")
_TAG = re.compile(r"^[A-Z][A-Z0-9]{2}$")
_NUMBER = re.compile(r"^-?\d+(?:\.\d+)?$")
#: A look's default text is cut here; the look by id gives all of it.
SHORT_CHARS = 240


def _num(value: str) -> str:
    """``0.1`` -> ``+0.1``, ``-0.015`` -> ``-0.015``, ``75`` -> ``+75``; anything else unchanged."""
    if not isinstance(value, str) or not _NUMBER.match(value):
        return str(value)
    number = float(value)
    text = f"{number:g}" if abs(number) >= 1e-4 or number == 0 else value
    return text if text.startswith("-") else "+" + text


class Words:
    """The renderer for one playset: names from its localisation, percent types from its
    ``common/modifier_definitions``."""

    def __init__(self, index, event_title=None):
        self.index = index
        self._types: dict[str, str] | None = None
        self._scripted: dict[str, list] | None = None
        #: event id -> its title (event_steer passes its catalog's); None: the id is shown.
        self.event_title = event_title

    # --- names ------------------------------------------------------------------------------

    def _loc(self, keys) -> dict[str, str]:
        if self.index is None:
            return {}
        try:
            return S.loc(self.index, set(keys))
        except TypeError:          # a stand-in playset without localisation: ids stay ids
            return {}

    def name(self, key: str) -> str:
        """The playset's name for an idea, decision, focus, equipment or other id; the id when
        it has none."""
        text = S.clean(self._loc([key]).get(key, ""))
        return text or key

    def modifier_name(self, key: str) -> str:
        """``MODIFIER_<KEY>`` (the game's own modifiers), else the key's own text (a mod's
        modifier_definitions token), else the key unchanged."""
        found = self._loc([f"MODIFIER_{key.upper()}", key])
        text = found.get(f"MODIFIER_{key.upper()}") or found.get(key) or ""
        text = re.sub(r"£\S+", "", S.clean(text)).strip(" :")
        return text or key

    @property
    def types(self) -> dict[str, str]:
        """modifier token -> ``value_type`` from the playset's ``common/modifier_definitions``."""
        if self._types is None:
            self._types = S.cached(self.index, "modifier_value_types", _value_types) \
                if self.index is not None else {}
        return self._types

    def modifier(self, key: str, value: str) -> str:
        """One modifier line: its name and its number, a percent only where the files say so."""
        kind = self.types.get(key)
        number = None
        try:
            number = float(value)
        except (TypeError, ValueError):
            pass
        if number is not None and kind == "percentage":
            shown = f"{number * 100:+g}%"
        elif number is not None and kind == "percentage_in_hundred":
            shown = f"{number:+g}%"
        elif value in ("yes", "no"):
            shown = value
        else:
            shown = _num(value)
        return f"{self.modifier_name(key)} {shown}"

    def modifiers(self, nodes) -> list[str]:
        """A ``modifier = { ... }`` block's lines."""
        out = []
        for key, _op, value in nodes:
            if key in DROP or key is None:
                continue
            if key in ("custom_modifier_tooltip", "custom_effect_tooltip"):
                text = self.tooltip(value) if isinstance(value, str) else ""
                if text:
                    out.append(text)
                continue
            if isinstance(value, list):
                inner = self.modifiers(value)
                if inner:
                    out.append(f"{self._scope(key)}: " + ", ".join(inner))
                continue
            out.append(self.modifier(key, value))
        return out

    @property
    def scripted(self) -> dict[str, list]:
        """scripted effect name -> its body, from the playset's ``common/scripted_effects``: the
        tooltip of ``GER_remove_mefo_bills = yes`` is what that effect does."""
        if self._scripted is None:
            self._scripted = S.cached(self.index, "scripted_effect_bodies", _scripted_effects) \
                if self.index is not None else {}
        return self._scripted

    def tooltip(self, key: str) -> str:
        return S.clean(self._loc([key]).get(key, ""))

    @staticmethod
    def _is_scope(key: str) -> bool:
        return bool(_TAG.match(key) or key.isdigit() or _SCOPE_HINT.match(key))

    def _scope(self, key: str) -> str:
        if _TAG.match(key):
            return S.clean(self.name(key)) if self.name(key) != key else key
        if key.isdigit():
            state = self.name(f"STATE_{key}")
            return f"state {key}" + (f" ({state})" if state != f"STATE_{key}" else "")
        return key.replace("_", " ")

    # --- effects ----------------------------------------------------------------------------

    def effects(self, nodes, depth: int = 0) -> list[str]:
        """An effect block's lines, in the order of the block."""
        out: list[str] = []
        for key, op, value in nodes:
            if key is None or key in HIDDEN or key in BOOKKEEPING or (depth == 0 and key in META):
                continue
            line = self._one(key, op, value, depth)
            if line:
                out.append(line)
        return out

    def _ids(self, value) -> list[str]:
        if isinstance(value, list):
            return [v for k, _o, v in value if k is None and isinstance(v, str)]
        return [value]

    def _get(self, value, key: str) -> str | None:
        if not isinstance(value, list):
            return None
        return next((v for k, _o, v in value if k == key and isinstance(v, str)), None)

    def _one(self, key: str, op: str, value, depth: int) -> str:
        if value == "yes" and key in self.scripted and depth < 4:
            return "; ".join(self.effects(self.scripted[key], depth + 1))
        if key in ("custom_effect_tooltip", "custom_tooltip"):
            return self.tooltip(value) if isinstance(value, str) else ""
        if key in SHOWN_AS_IS and isinstance(value, list):
            return "; ".join(self.effects(value, depth))
        if key in ("if", "else_if", "else") and isinstance(value, list):
            limit = next((v for k, _o, v in value if k == "limit" and isinstance(v, list)), None)
            then = self.effects([n for n in value if n[0] != "limit"], depth + 1)
            if not then:
                return ""
            head = "else" if key == "else" else ("if " if key == "if" else "else if ") + \
                (P.readable(limit) if limit else "always")
            return f"{head}: " + "; ".join(then)
        if key == "random_list" and isinstance(value, list):
            parts = []
            for weight, _o, body in value:
                if isinstance(body, list):
                    inner = self.effects([n for n in body if n[0] != "modifier"], depth + 1)
                    parts.append(f"{weight}: " + ("; ".join(inner) or "nothing"))
            return "one of (by weight) " + " | ".join(parts)
        if key in ("country_event", "news_event", "state_event") or key.endswith("_event") \
                and key not in ("add_event",):
            ident = value if isinstance(value, str) else self._get(value, "id")
            if not ident:
                return ""
            title = self.event_title(ident) if self.event_title else None
            when = []
            for unit in ("days", "hours"):
                got = self._get(value, unit)
                if got:
                    when.append(f"{got} {unit}")
            return (f"event {title + ' (' + ident + ')' if title else ident} follows"
                    + (" in " + ", ".join(when) if when else ""))
        if key in ("add_ideas", "remove_ideas"):
            names = [self.name(i) for i in self._ids(value)]
            verb = "adds" if key == "add_ideas" else "removes"
            return f"{verb} spirit " + ", ".join(names) if names else ""
        if key == "add_timed_idea" and isinstance(value, list):
            idea = self._get(value, "idea")
            days = self._get(value, "days")
            return f"adds spirit {self.name(idea or '?')}" + (f" for {days} days" if days else "")
        if key == "swap_ideas" and isinstance(value, list):
            return (f"replaces spirit {self.name(self._get(value, 'remove_idea') or '?')} with "
                    f"{self.name(self._get(value, 'add_idea') or '?')}")
        if key in AMOUNTS and isinstance(value, str):
            return f"{AMOUNTS[key]} {_num(value)}"
        if key == "add_named_threat" and isinstance(value, list):
            return f"world tension {_num(self._get(value, 'threat') or '?')}"
        if key == "add_tech_bonus" and isinstance(value, list):
            what = [v for k, _o, v in value if k in ("category", "technology") and isinstance(v, str)]
            return (f"research bonus {self._get(value, 'bonus') or '?'} for "
                    + (", ".join(self.name(w) for w in what) or "?")
                    + f" ({self._get(value, 'uses') or 1} use)")
        if key == "add_equipment_to_stockpile" and isinstance(value, list):
            return (f"{self._get(value, 'amount') or '?'} "
                    f"{self.name(self._get(value, 'type') or '?')} to the stockpile")
        if key == "add_popularity" and isinstance(value, list):
            return (f"{self.name(self._get(value, 'ideology') or '?')} popularity "
                    f"{_num(self._get(value, 'popularity') or '?')}")
        if key == "unlock_decision_tooltip":
            ident = value if isinstance(value, str) else self._get(value, "decision")
            return f"unlocks decision {self.name(ident or '?')}"
        if key == "add_dynamic_modifier" and isinstance(value, list):
            return f"adds modifier {self.name(self._get(value, 'modifier') or '?')}"
        if key == "remove_dynamic_modifier" and isinstance(value, list):
            return f"removes modifier {self.name(self._get(value, 'modifier') or '?')}"
        if key == "modifier" and isinstance(value, list):
            return ", ".join(self.modifiers(value))
        if isinstance(value, list) and value and not self._is_scope(key) and all(
                not isinstance(v, list) for _k, _o, v in value):
            # an effect's arguments (add_building_construction = { type = .. level = .. }):
            # every one is part of what the tooltip says
            args = [str(v) if k is None else f"{k} {self.name(v) if '_' in str(v) else v}"
                    for k, _o, v in value if k not in HIDDEN]
            return f"{key.replace('_', ' ')}: " + ", ".join(args)
        if isinstance(value, list):
            inner = self.effects(value, depth + 1)
            if not inner:
                return ""
            if depth >= 3:
                return f"{self._scope(key)}: ..."
            return f"{self._scope(key)}: " + "; ".join(inner)
        shown = value
        if isinstance(value, str) and (_TAG.match(value) or "_" in value):
            shown = self.name(value) if self.name(value) != value else value
        return f"{key.replace('_', ' ')} {shown}" if op == "=" else f"{key} {op} {shown}"

    # --- the entry points -------------------------------------------------------------------

    def of_script(self, text: str, *, full: bool = False, limit: int = SHORT_CHARS) -> str:
        """Effect script text (a focus reward, an option, a complete_effect) in words."""
        return _cut("; ".join(self.effects(_parse(text))), None if full else limit)

    def of_modifiers(self, text: str, *, full: bool = False, limit: int = SHORT_CHARS) -> str:
        """A modifier block's body in words."""
        return _cut(", ".join(self.modifiers(_parse(text))), None if full else limit)

    def of_idea(self, effects: str, *, full: bool = False, limit: int = SHORT_CHARS) -> str:
        """``spirits.Idea.effects`` (``modifier: a = 1 | research_bonus: ...``) in words."""
        parts = []
        for part in (effects or "").split(" | "):
            block, _sep, body = part.partition(": ")
            nodes = _parse(body)
            if block == "modifier":
                parts += self.modifiers(nodes)
            elif block == "targeted_modifier":
                tag = self._get(nodes, "tag")
                inner = self.modifiers([n for n in nodes if n[0] != "tag"])
                if inner:
                    parts.append(f"towards {self._scope(tag) if tag else '?'}: " + ", ".join(inner))
            elif block == "research_bonus":
                parts += [f"research speed {self.name(k)} {_num(v)}"
                          for k, _o, v in nodes if k and isinstance(v, str)]
            elif block == "equipment_bonus":
                for k, _o, v in nodes:
                    if k and isinstance(v, list):
                        stats = [f"{s} {_num(x)}" for s, _o2, x in v
                                 if s and s != "instant" and isinstance(x, str)]
                        parts.append(f"{self.name(k)}: " + ", ".join(stats))
            elif block == "tooltip":
                text = self.tooltip(body.strip())
                if text:
                    parts.append(text)
            elif block == "rule":
                parts += [f"{k.replace('_', ' ')} {v}" for k, _o, v in nodes if k and isinstance(v, str)]
            elif body:
                parts.append(f"{block}: {body}")
        return _cut(", ".join(p for p in parts if p), None if full else limit)


    def of_bonuses(self, text: str, *, full: bool = False, limit: int = SHORT_CHARS) -> str:
        """An MIO trait's ``equipment_bonus: .. | production_bonus: .. | for a b`` in words."""
        labels = {"equipment_bonus": "equipment", "production_bonus": "production",
                  "organization_modifier": "the MIO"}
        parts = []
        for part in (text or "").split(" | "):
            block, sep, body = part.partition(": ")
            if not sep:
                parts.append(part)          # "for <equipment types>"
                continue
            inner = self.modifiers(_parse(body))
            if inner:
                parts.append(f"{labels.get(block, block)}: " + ", ".join(inner))
        return _cut("; ".join(parts), None if full else limit)


def visible(nodes) -> list:
    """Parsed effect nodes without what no tooltip shows (:data:`HIDDEN` and
    :data:`BOOKKEEPING`: hidden_effect, the AI's weights, flags and variables), at any depth."""
    out = []
    for key, op, value in nodes or []:
        if key in HIDDEN or key in BOOKKEEPING:
            continue
        out.append((key, op, visible(value) if isinstance(value, list) else value))
    return out


def _parse(text: str) -> list:
    try:
        return P.parse(text or "")
    except Exception:  # noqa: BLE001 - a malformed block reads as nothing, not as a crash
        return []


def _cut(text: str, limit: int | None) -> str:
    if limit is None or len(text) <= limit:
        return text
    return text[:limit].rsplit(" ", 1)[0].rstrip(",;") + " ..."


def _scripted_effects(index) -> dict[str, list]:
    out: dict[str, list] = {}
    for path in S.files(index, "common/scripted_effects"):
        for token, _op, body in _parse(S.read(path)):
            if token and isinstance(body, list):
                out[token] = body
    return out


def _value_types(index) -> dict[str, str]:
    out: dict[str, str] = {}
    for path in S.files(index, "common/modifier_definitions"):
        for token, _op, body in _parse(S.read(path)):
            if token and isinstance(body, list):
                kind = next((v for k, _o, v in body if k == "value_type" and isinstance(v, str)), None)
                if kind:
                    out[token] = kind
    return out


def words_for(index) -> Words:
    """One renderer per playset index, with event titles from its event catalog."""
    held = getattr(index, "_llmb_effect_words", None) if index is not None else None
    if held is not None:
        return held
    titles: dict[str, str] = {}

    def event_title(ident: str) -> str | None:
        if not titles and index is not None:
            from .event_steer import catalog_for
            cat = catalog_for(index)
            keys = {e.title for e in cat.values() if e.title}
            found = S.loc(index, keys)
            titles.update({i: S.clean(found.get(e.title or "", "")) for i, e in cat.items()})
            titles.setdefault("", "")
        return titles.get(ident) or None

    made = Words(index, event_title)
    if index is not None:
        try:
            index._llmb_effect_words = made
        except AttributeError:
            pass
    return made
