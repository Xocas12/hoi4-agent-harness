"""What the country can pick on the politics and officer-corps screens, live (view ``picks``, #851):
the laws of each law category, the advisors of each slot, and the officer-corps spirits, each with
its cost, what it does, and whether the game would let the country take it now.

A player sees on the politics screen every law of each category the country may have, the one in
force, and the others greyed out with the reason when their ``available`` fails; each advisor slot
with the candidates the country may see, their cost and traits; and in the officer corps the
spirits with their experience cost. The alert strip shows ``pick_new_idea`` when something can be
taken (rows A20, G3, G5, G18). Before this the model had a count of advisor candidates and learnt
that a law was not available from a refusal after it ordered it.

Where it comes from:

* the catalog (game files): every law (an idea in a ``common/ideas`` category with ``law = yes``),
  every advisor role (``common/characters``, read as politics_live reads it) and every officer-corps
  spirit (an idea in a category whose ``common/idea_tags`` type is army_spirit, navy_spirit or
  air_spirit), with its ``allowed``, ``visible`` and ``available`` blocks and its cost (the idea's
  ``cost``, else its category's in ``common/idea_tags``, else the group that holds its slot);
* live, once a game day: the mod effect this module writes with the plan at install
  (``llmb_<TAG>_picks.txt``, ``@hooks.mod_files``) runs, in the country, each item's own
  ``allowed`` and ``visible`` blocks and logs it only when both hold (what the screen draws),
  with ``s=2`` held, ``s=1`` its ``available`` holds, ``s=0`` drawn but greyed.
  The end line carries the political power and the three experience pools, so the view can say
  what the country can afford. An item whose conditions read the character itself, FROM or PREV,
  or script the game's documentation does not list, has no probe and is not shown.

The costs are the definitions' base costs: modifiers that change a category's cost (the tooltip's
``<category>_cost_factor``) are not applied.
"""

from __future__ import annotations

import re
import threading
from dataclasses import dataclass, field
from types import SimpleNamespace

from . import hooks
from . import savescan as SC
from .domain_glue import detector, save_text_of

SPIRIT_TYPES = ("army_spirit", "navy_spirit", "air_spirit")
_WORD = re.compile(r"^[A-Za-z0-9_]+$")
#: Kinds as the lines carry them.
KINDS = {"l": "law", "a": "advisor", "s": "spirit", "i": "office"}
#: The officer corps' kinds (A53): its spirits.
OFFICER_KINDS = ("s",)


@dataclass
class Pick:
    kind: str                  # l, a, s
    id: str                    # the idea (law, spirit) or the advisor's idea token
    group: str                 # law category, advisor slot, spirit category
    cost: float | None
    currency: str              # pp, army_xp, navy_xp, air_xp
    conditions: dict = field(default_factory=dict)
    character: str = ""


# --- the catalog ------------------------------------------------------------------------------------


def _idea_tags(index) -> tuple[dict[str, dict], dict[str, float]]:
    """(category -> {type, cost}, slot -> the cost of the group that lists it)."""
    from .modcontext import script as S

    cats: dict[str, dict] = {}
    slot_cost: dict[str, float] = {}
    for path in index.playset.layered("common/idea_tags"):
        for key, _op, body in S.parse(path.read_text(encoding="utf-8-sig", errors="replace")):
            if key != "idea_categories" or not isinstance(body, list):
                continue
            for cat, _o, spec in body:
                if not cat or not isinstance(spec, list):
                    continue
                cost = S.number(S.text(spec, "cost"))
                cats[cat] = {"type": S.text(spec, "type"), "cost": cost}
                for k, _o2, v in spec:
                    if k == "slot" and isinstance(v, str) and cost is not None:
                        slot_cost[v] = cost
    return cats, slot_cost


def _ideas(index, cats: dict[str, dict], slot_cost: dict[str, float]) -> list[Pick]:
    from .modcontext import script as S

    out: dict[str, Pick] = {}
    for path in index.playset.layered("common/ideas"):
        for key, _op, body in S.parse(path.read_text(encoding="utf-8-sig", errors="replace")):
            if key != "ideas" or not isinstance(body, list):
                continue
            for cat, _o, spec in body:
                if not cat or not isinstance(spec, list):
                    continue
                law = S.text(spec, "law") == "yes"
                kind = (cats.get(cat) or {}).get("type")
                if not law and kind not in SPIRIT_TYPES:
                    continue
                for ident, _o2, idea in spec:
                    if not ident or not isinstance(idea, list) or not _WORD.match(ident):
                        continue
                    cost = S.number(S.text(idea, "cost"))
                    if cost is None:
                        cost = (cats.get(cat) or {}).get("cost")
                    if cost is None:
                        cost = slot_cost.get(cat)
                    currency = "pp" if law else kind.replace("_spirit", "_xp")
                    out[ident] = Pick("l" if law else "s", ident, cat, cost, currency,
                                      {k: S.block(idea, k) or []
                                       for k in ("allowed", "visible", "available")})
    return list(out.values())


def _advisors(index) -> list[Pick]:
    from .adapters.console import default_advisor_cost
    from .politics_live import _advisor_map, _role_conditions

    roles, _tokens = _advisor_map(index)
    conditions = _role_conditions(index)
    default: dict = {}
    out = []
    for char in sorted(roles):
        for r in roles[char]:
            if not r.token or not r.slot or not _WORD.match(r.token):
                continue
            if r.cost is None and r.slot not in default:
                default[r.slot] = default_advisor_cost(index, r.slot)
            cost = r.cost if r.cost is not None else default[r.slot]
            out.append(Pick("a", r.token, r.slot, cost, "pp",
                            conditions.get((char, r.slot, r.token)) or {}, character=char))
    return out


def _offices(index) -> list[Pick]:
    """Offices held by ideas (idea_slots: a mod's ministers, chiefs, manufacturers; none in
    vanilla), probed like a law: has_idea, then their own available block."""
    from .idea_slots import offices

    return [Pick("i", o.id, o.slot, o.cost, "pp",
                 {k: o.conditions.get(k) or [] for k in ("allowed", "visible", "available")})
            for o in sorted(offices(index).values(), key=lambda o: o.id)]


def catalog(index) -> list[Pick]:
    cats, slot_cost = _idea_tags(index)
    return _ideas(index, cats, slot_cost) + _advisors(index) + _offices(index)


# --- the mod ----------------------------------------------------------------------------------------


def _refusal(p: Pick) -> str:
    from .modcontext import script as S
    from .policy_effects import _UNSCOPED, CHARACTER_TRIGGERS

    blocks = [p.conditions.get(k) or [] for k in ("allowed", "visible", "available")]
    if any(S.mentions(b, _UNSCOPED) for b in blocks):
        return "its conditions read FROM/PREV"
    if any(S.mentions(b, CHARACTER_TRIGGERS) for b in blocks):
        return "its conditions test the character itself"
    return ""


#: The country flag that makes the next pick run print every row (a full set, ``full=1``): set by
#: the live op ``picks_full`` (a responder's start, a reload it sees) and every FULL_DAYS days.
FULL_FLAG = "llmb_pk_full"
#: The installed name of that op (mb_ops names a domain op ``<module>.<name>``).
FULL_OP = "picks.picks_full"
#: Days between two full sets when nobody asks (a game with no live channel, a reload unseen).
FULL_DAYS = 30


def state_var(i: int) -> str:
    """The country variable keeping row ``i``'s last printed state, plus one (0: never drawn)."""
    return f"llmb_pk_s{i}"


def _probe(p: Pick, i: int = 0) -> list[str]:
    """Row ``i`` of the country's probe. Its state this day goes to the temp variable llmb_pk_t
    as the state plus one (0 not drawn, 1 greyed out, 2 can be taken, 3 held). A line is printed
    only when that differs from the state the row last printed (``state_var``), or in a full
    run; ``s=-1`` says a row is no longer drawn (#1211: 560 pick lines a day in V1-B, nearly all
    the same as the day before)."""
    from .modcontext import script as S

    t = "llmb_pk_t"
    line = f"LLMB|v5|pick|tag=[ROOT.GetTag]|k={p.kind}|id={p.id}"
    if p.kind == "i":
        # An office (idea_slots): held or not; who else the screen offers is read on demand,
        # one slot at a time (idea_slots check_office_slot).
        state = [f"\tset_temp_variable = {{ {t} = 0 }}",
                 f"\tif = {{ limit = {{ has_idea = {p.id} }} set_temp_variable = {{ {t} = 3 }} }}"]
    else:
        drawn = " ".join(S.inline(p.conditions.get(k) or []) for k in ("allowed", "visible")).strip()
        available = S.inline(p.conditions.get("available") or []).strip()
        if p.kind == "a" and p.character and _WORD.match(p.character):
            # An advisor is on the country's screen only while it has the character (#1152): the
            # roles of a character another country holds (CZE_sergej_ingr in ENG's list) woke ENG
            # with "you can take" it, and has_idea on such a role's idea is a script error.
            drawn = f"has_character = {p.character} {drawn}".strip()
        held = [f"\t\tif = {{ limit = {{ has_idea = {p.id} }} set_temp_variable = {{ {t} = 3 }} }}"]
        if p.kind == "a" and p.character and _WORD.match(p.character):
            # #1238: a character in a faction intelligence slot (V1-B: Canaris, Heydrich, Turing,
            # Menzies) keeps its idea but is not hired in its slot: greyed out, not held.
            hired = f"has_idea = {p.id} {p.character} = {{ is_hired_as_advisor = yes }}"
            held = [f"\t\tif = {{ limit = {{ {hired} }} set_temp_variable = {{ {t} = 3 }} }}",
                    f"\t\telse_if = {{ limit = {{ has_idea = {p.id} }} set_temp_variable = {{ {t} = 1 }} }}"]
        state = [f"\tset_temp_variable = {{ {t} = 0 }}",
                 f"\tif = {{ limit = {{ {drawn or 'always = yes'} }}",
                 *held,
                 f"\t\telse_if = {{ limit = {{ {available or 'always = yes'} }} "
                 f"set_temp_variable = {{ {t} = 2 }} }}",
                 f"\t\telse = {{ set_temp_variable = {{ {t} = 1 }} }}",
                 "\t}"]
    var = state_var(i)
    full = f"AND = {{ has_country_flag = {FULL_FLAG} check_variable = {{ {t} > 0 }} }}"
    middle = [] if p.kind == "i" else [
        f'\t\telse_if = {{ limit = {{ check_variable = {{ {t} = 2 }} }} log = "{line}|s=1" }}',
        f'\t\telse_if = {{ limit = {{ check_variable = {{ {t} = 1 }} }} log = "{line}|s=0" }}']
    return state + [
        f"\tif = {{ limit = {{ OR = {{ {full} NOT = {{ check_variable = {{ {var} = {t} }} }} }} }}",
        f"\t\tset_variable = {{ {var} = {t} }}",
        f'\t\tif = {{ limit = {{ check_variable = {{ {t} = 3 }} }} log = "{line}|s=2" }}',
        *middle,
        f'\t\telse = {{ log = "{line}|s=-1" }}',
        "\t\tadd_to_temp_variable = { llmb_pk_n = 1 }",
        "\t}"]


class _FullOp:
    """A LiveOp-shaped op with no arguments: the next pick run of the country prints every row.
    No order kind carries it (the responder posts it)."""

    name = "picks_full"
    args_schema: tuple = ()
    repeat = None
    order = ""
    cost = None
    tables: tuple = ()
    routes = ()

    @staticmethod
    def effect_body(tag: str, args: dict) -> str:
        return f"set_country_flag = {FULL_FLAG}"


LIVE_OPS = [_FullOp()]


class FullRequester:
    """The responder's side: ask for a full set once the live channel is attached (a responder
    that starts, or restarts, mid-game reads deltas only after one) and after each reload it sees
    (the deltas then compare with the save's states, not the reader's), and after a run the
    reader rejected for a lost line (``gaps``: that run's changes are not printed again)."""

    def __init__(self):
        self.sent: tuple | None = None

    def tick(self, delivery, rewinds: int = 0, gaps: int = 0) -> bool:
        from .owner_sweep import token

        attached = token(getattr(delivery, "session", None))   # the game process; None: no channel
        if attached is None:
            return False
        key = (attached, rewinds, gaps)
        if self.sent == key:
            return False
        item = delivery.probe(FULL_OP, {}, f"picks_full|{rewinds}")
        if item is None:
            return False
        self.sent = key
        return True


def effect_name(tag: str) -> str:
    return f"llmb_{tag.upper()}_emit_picks"


def effect_file(tag: str) -> str:
    return f"common/scripted_effects/llmb_{tag.upper()}_picks.txt"


def on_actions_file(tag: str) -> str:
    return f"common/on_actions/llmb_{tag.upper()}_picks.txt"


def _catalog_cached(index) -> list[Pick]:
    return SC.cached(index, "picks_catalog", catalog)


def _defined(index) -> set[str]:
    """The scripted triggers and effects the playset defines (vanilla's ITA_is_italian_tag...): a
    condition may call them, as the game's own files do."""
    def build(index):
        names: set[str] = set()
        for folder in ("common/scripted_effects", "common/scripted_triggers"):
            for path in index.playset.layered(folder):
                text = path.read_text(encoding="utf-8-sig", errors="replace")
                names.update(m.group(1) for m in re.finditer(r"(?m)^([A-Za-z_][\w.]*)\s*=\s*\{", text))
        return names

    return SC.cached(index, "picks_defined", build)


def mod_texts(index, tag: str) -> dict[str, str]:
    """The country's pick probe and the on_daily hook that runs it, written with the plan at install
    (``@hooks.mod_files``): every law and officer-corps spirit, and the advisor roles whose
    ``allowed`` block holds for ``tag`` (an advisor of another country is on no screen of its)."""
    from . import mod_docs
    from .modcontext import script as S

    tag = tag.upper()
    dlcs = getattr(getattr(index, "playset", None), "dlcs", None)
    snapshot = mod_docs.load_snapshot()
    defined = _defined(index)

    def unknown(text: str) -> list[str]:
        checker = mod_docs.Checker(snapshot, defined)
        checker.file(effect_file(tag), f"llmb_probe = {{ {text} }}")
        return sorted({k for _rel, k, _w in checker.missing})

    body: list[str] = []
    kept: list[Pick] = []
    left_out: list[str] = []
    for p in sorted(_catalog_cached(index), key=lambda x: (x.kind, x.group, x.id)):
        allowed = S.tag_truth(p.conditions.get("allowed") or [], tag, dlcs)
        # An advisor when its allowed block holds for the country outright (ModContext.advisors, the
        # hire_advisor op's set), or may hold and the character is the country's by its id
        # (ITA_is_italian_tag = yes): the game then runs the block. A law or spirit unless the
        # block rules the country out.
        if allowed is False or (p.kind == "a" and allowed is not True
                                and not p.character.upper().startswith(f"{tag}_")):
            continue
        refused = _refusal(p)
        if refused:
            left_out.append(f"{p.id}: {refused}")
            continue
        lines = _probe(p, len(kept))
        words = unknown("\n".join(lines))
        if words:
            left_out.append(f"{p.id}: its conditions use {', '.join(words)}, which the game's "
                            "documentation does not list")
            continue
        kept.append(p)
        body += lines
    head = [f"# GENERATED by hoi4-harness (hooks:picks) tag={tag}, from the playset's common/ideas,",
            "# common/idea_tags and common/characters, at install. Do not edit by hand.",
            "#",
            "# What the politics and officer-corps screens draw for the country, once a game day (#851):",
            "# every law, advisor role and officer-corps spirit whose own allowed and visible blocks",
            "# hold, with s=2 held (has_idea), s=1 its available block holds, s=0 drawn but greyed out,",
            "# s=-1 no longer drawn. A row prints only when its state changed since it last printed",
            f"# (country variables llmb_pk_s<i>), except in a full run (flag {FULL_FLAG}: the live op",
            f"# picks_full, and every {FULL_DAYS} days), which prints every drawn row; full=1 on the end",
            "# line.",
            "# The end line counts the pick lines (the reader keeps a run only when it saw all of them)",
            "# and carries the political power and the three experience pools (country dynamic",
            "# variables political_power, army_experience, navy_experience, air_experience). has_idea,",
            "# has_character, is_hired_as_advisor (in the character's scope, by its token, as vanilla",
            "# DEN.txt writes it), has_variable, check_variable, else_if, set_variable, add_to_variable:",
            "# triggers_documentation.md, effects_documentation.md. It writes only its own temp and",
            "# country variables (llmb_pk_*), its flag and log lines.",
            "#",
            "#   LLMB|v5|pick|tag=GER|k=l|id=war_economy|s=1        (k: l law, a advisor, s spirit)",
            "#   LLMB|v5|pickend|tag=GER|n=84|full=1|pp=120.5|army=78.3|navy=33.0|air=500.0",
            "",
            f"{effect_name(tag)} = {{",
            "\tset_temp_variable = { llmb_pk_n = 0 }",
            # the country's first run (a new game, or an install added to a save) is a full one
            "\tif = { limit = { NOT = { has_variable = llmb_pk_days } } "
            f"set_country_flag = {FULL_FLAG} }}",
            "\tadd_to_variable = { llmb_pk_days = 1 }",
            f"\tif = {{ limit = {{ check_variable = {{ llmb_pk_days > {FULL_DAYS - 1} }} }} "
            f"set_variable = {{ llmb_pk_days = 0 }} set_country_flag = {FULL_FLAG} }}",
            "\tset_temp_variable = { llmb_pk_f = 0 }",
            f"\tif = {{ limit = {{ has_country_flag = {FULL_FLAG} }} "
            "set_temp_variable = { llmb_pk_f = 1 } }"]
    tail = ["\tset_temp_variable = { llmb_pk_pp = political_power }",
            "\tset_temp_variable = { llmb_pk_army = army_experience }",
            "\tset_temp_variable = { llmb_pk_navy = navy_experience }",
            "\tset_temp_variable = { llmb_pk_air = air_experience }",
            '\tlog = "LLMB|v5|pickend|tag=[THIS.GetTag]|n=[?llmb_pk_n]|full=[?llmb_pk_f]|pp=[?llmb_pk_pp]|'
            'army=[?llmb_pk_army]|navy=[?llmb_pk_navy]|air=[?llmb_pk_air]"',
            f"\tclr_country_flag = {FULL_FLAG}",
            "}", "",
            "# Left out (no probe, not shown):", *[f"# {line}" for line in left_out], ""]
    on_actions = [f"# GENERATED by hoi4-harness (hooks:picks) tag={tag}. Do not edit by hand.",
                  "#",
                  f"# The pick probe, once a day for {tag} (#851). on_daily fires once per country with",
                  "# ROOT that country (common/on_actions/_documentation.md:9). A file of its own:",
                  "# on_actions blocks of the same hook in several files all run.",
                  "",
                  "on_actions = {",
                  "\ton_daily = {",
                  "\t\teffect = {",
                  "\t\t\tif = {",
                  f"\t\t\t\tlimit = {{ tag = {tag} llm_bridge_is_harness = yes }}",
                  f"\t\t\t\t{effect_name(tag)} = yes",
                  "\t\t\t}",
                  "\t\t}",
                  "\t}",
                  "}", ""]
    return {effect_file(tag): "\n".join(head + body + tail), on_actions_file(tag): "\n".join(on_actions)}


@hooks.mod_files
def files(index, tag: str, plan, refused) -> dict[str, str]:
    """Written with every plan: the probe is the country's own."""
    if not re.match(r"^[A-Z][A-Z0-9]{2}$", str(tag).upper()) or not hasattr(index, "playset"):
        return {}
    return mod_texts(index, tag)


# --- the live lines ---------------------------------------------------------------------------------

_LINE = re.compile(r"LLMB\|v5\|(pick|pickend)\|(.*)$")
_STAMP = re.compile(r"^\[[^\]]*\]\[(?P<y>\d{4})\.(?P<m>\d{1,2})\.(?P<d>\d{1,2})")


def parse_line(line: str) -> dict | None:
    m = _LINE.search(line.rstrip("\r\n"))
    if not m:
        return None
    out: dict = {}
    for part in m.group(2).split("|"):
        key, sep, value = part.partition("=")
        if sep:
            out[key] = value
    if any("[" in v for v in out.values()):
        return None
    out["_line"] = m.group(1)
    stamp = _STAMP.match(line)
    if stamp:
        out["_date"] = f"{int(stamp['y']):04d}-{int(stamp['m']):02d}-{int(stamp['d']):02d}"
    return out


def _float(raw) -> float | None:
    try:
        return float(raw)
    except (TypeError, ValueError):
        return None


class Probe:
    """The pick lines of one country: the run being read and the last complete one."""

    def __init__(self, tag: str):
        self.tag = tag.upper()
        self._rows: list[dict] = []
        #: (kind, id) -> 2 held, 1 can be taken, 0 greyed out, as the lines say
        self._said: dict[tuple[str, str], int] = {}
        #: #1238: advisor ids (idea tokens) the newest save shows in a faction intelligence post
        #: and not appointed (:func:`faction_posts`). The probe's triggers read them as hired.
        self.posts: frozenset[str] = frozenset()
        self.funds: dict[str, float] = {}
        self.date: str | None = None
        self.runs = 0
        #: Complete full runs seen: changes are laid on the picture only after one.
        self.full_runs = 0
        #: Runs rejected for a lost line (the responder then asks for a full set).
        self.gaps = 0

    @property
    def state(self) -> dict[tuple[str, str], int]:
        """The picture: (kind, id) -> 2 held, 1 can be taken, 0 greyed out. An advisor in a
        faction intelligence post holds no seat in its slot, so it is never held (#1238)."""
        if not self.posts:
            return self._said
        return {key: 0 if s == 2 and key[0] == "a" and key[1] in self.posts else s
                for key, s in self._said.items()}

    def feed(self, row: dict) -> bool:
        if row.get("tag", "").upper() != self.tag:
            return False
        if row["_line"] == "pick":
            self._rows.append(row)
            return False
        rows, self._rows = self._rows, []
        try:
            n = int(float(row.get("n", "")))
        except ValueError:
            return False
        if n != len(rows):
            # A run with a line lost: its changes will not be printed again, so the responder
            # asks for a full set (FullRequester keys on this count).
            self.gaps += 1
            return False
        # A full run (full=1, or an install from before #1211 with no full field) replaces the
        # picture; a run of changes is laid on the last full one, and waits for one.
        full = row.get("full", "1") in ("1", "1.0")
        if not full and not self.full_runs:
            return False
        state = {} if full else dict(self._said)
        for r in rows:
            try:
                key, s = (r.get("k", "?"), r.get("id", "?")), int(float(r.get("s", "0")))
            except ValueError:
                continue
            if s < 0:
                state.pop(key, None)
            else:
                state[key] = s
        self._said = state
        self.full_runs += full
        self.funds = {k: v for k in ("pp", "army", "navy", "air") if (v := _float(row.get(k))) is not None}
        self.date = row.get("_date") or self.date
        self.runs += 1
        return True

    def affordable(self, pick: Pick) -> bool | None:
        have = self.funds.get(pick.currency.replace("_xp", ""))
        if have is None or pick.cost is None:
            return None
        return have >= pick.cost

    def takeable(self, catalog_by_id: dict[tuple[str, str], Pick]) -> set[tuple[str, str]]:
        """What can be taken now: drawn, available and affordable."""
        return {key for key, s in self.state.items() if s == 1 and key in catalog_by_id
                and self.affordable(catalog_by_id[key]) is not False}


_STATES: dict[str, Probe] = {}
_LOCK = threading.RLock()
_CATALOG: dict[int, tuple[object, dict]] = {}


#: A faction's intelligence post as the save writes it: ``upgrades.slots``, ``owner="ENG"
#: advisor=ENG_alan_turing``.
_POST = re.compile(r'owner="([A-Z0-9]{3})"\s+advisor=(\w+)')


def faction_posts(scan, tag: str) -> frozenset[str]:
    """#1238: the advisor ids (idea tokens) of ``tag``'s characters that sit in a faction
    intelligence post and are not among its ``appointed_advisors``. Seen in a full game: ENG's
    Turing read as held from 1941.04.02, two days after taking a post (1941.3.30)."""
    tag = tag.upper()
    names = {name for owner, name in _POST.findall(scan.text) if owner == tag}
    if not names:
        return frozenset()
    appointed = {SC.ident(e.get("character")) for e in
                 SC.items((scan.country(tag, "characters") or {}).get("appointed_advisors"))
                 if isinstance(e, dict)}
    chars, out = scan.characters(), set()
    for name in names:
        ident, block = chars.by_name(name)
        if ident is None or ident in appointed:
            continue
        out |= {str(r["idea_token"]) for r in SC.items((block.get("advisors") or {}).get("advisor"))
                if isinstance(r, dict) and r.get("idea_token")}
    return frozenset(out)


def read_posts(tag: str, text: str) -> None:
    """Take the faction posts of the newest save's ``text`` into the probe ('' changes nothing)."""
    if text:
        probe_for(tag).posts = faction_posts(SC.SaveScan(text), tag)


@detector
def detect_posts(prev_ctx, ctx) -> list:
    """#1238: each save says who sits in a faction post; no alert of its own."""
    if ctx is not None:
        read_posts(str(ctx.tag).upper(), save_text_of(ctx))
    return []


def probe_for(tag: str) -> Probe:
    tag = tag.upper()
    with _LOCK:
        if tag not in _STATES:
            _STATES[tag] = Probe(tag)
        return _STATES[tag]


def reset() -> None:
    with _LOCK:
        _STATES.clear()
        _WAKE.clear()


def catalog_by_id(index) -> dict[tuple[str, str], Pick]:
    if index is None:
        return {}
    held = _CATALOG.get(id(index))
    if held is None or held[0] is not index:
        held = (index, {(p.kind, p.id): p for p in catalog(index)})
        _CATALOG[id(index)] = held
    return held[1]


#: The index the news hook names new picks by (bound by the view's first call).
_INDEX: list = [None]


def _index():
    """The playset index: the one the view was opened with, else the live politics ops' (bound at
    install, politics_live._index)."""
    if _INDEX[0] is not None:
        return _INDEX[0]
    try:
        from .politics_live import _index as bound

        return bound()
    except Exception:  # noqa: BLE001 - no index: no names, no note
        return None


@hooks.news
def news(line: str, tag: str) -> str | None:
    """Gather the pick lines; at the end of a run, name what has become possible to take (the
    alert strip's pick_new_idea)."""
    if "LLMB|v5|pick" not in line:
        return None
    row = parse_line(line)
    if row is None:
        return None
    with _LOCK:
        probe = probe_for(str(tag))
        known = catalog_by_id(_index())
        before = probe.takeable(known) if probe.runs else None
        if not probe.feed(row) or before is None:
            return None
        new = sorted(probe.takeable(known) - before)
    if not new:
        return None
    with _LOCK:
        held = _WAKE.setdefault(str(tag).upper(), {"items": [], "last": ""})
        held["items"] += [key for key in new if key not in held["items"]]
    return _words("you can now take: ", new)


def _words(head: str, keys) -> str:
    names = [f"{KINDS[k]} {i}" for k, i in keys[:6]]
    more = f" and {len(keys) - 6} more" if len(keys) > 6 else ""
    return head + ", ".join(names) + more + " (look view=picks)"


# --- the alert icon -----------------------------------------------------------------------------------

#: Game days between two wakes for picks (A20, A53): the icon stays lit, a player glances at it
#: when it comes on, not every time one more advisor becomes affordable.
WAKE_DAYS = 7
#: tag -> {"items": the picks newly takeable since the last wake, "last": that wake's date}
_WAKE: dict[str, dict] = {}


def _iso(date) -> str:
    text = str(date or "").replace(".", "-")[:10]
    parts = text.split("-")
    try:
        y, m, d = (int(x) for x in parts[:3])
    except ValueError:
        return ""
    return f"{y:04d}-{m:02d}-{d:02d}"


def detect(owner, lines, date) -> list:
    """The alert strip's pick_new_idea (A20) and an officer-corps pick (A53) as a wake: what has
    become possible to take since the last wake, at most once every WAKE_DAYS game days (the
    chat note of :func:`news` still comes each time). Called by ``responder.line_alerts``."""
    from . import alerts as A
    from .decisions import days_between

    tag, today = str(getattr(owner, "tag", "")).upper(), _iso(date)
    with _LOCK:
        held = _WAKE.get(tag)
        if not held or not held["items"] or not today:
            return []
        if held["last"] and days_between(held["last"], today) < WAKE_DAYS:
            return []
        known = catalog_by_id(_index())
        probe = probe_for(tag)
        items = [key for key in held["items"]
                 if key in probe.takeable(known)] if probe.runs else list(held["items"])
        held["items"] = []
        if not items:
            return []
        held["last"] = today
    corps = [key for key in items if key[0] in OFFICER_KINDS]
    head = ("Alert strip: you can take something new (officer corps included): " if corps
            else "Alert strip: you can take something new: ")
    return [A.Alert("pick_new_idea", A.WAKE, tag, _words(head, items), today,
                    f"picks|{today}")]


# --- seats per advisor slot (#1261) -------------------------------------------------------------------
#
# V1-B: GER's plan sent hire_advisor GER_viktor_schutze about 50 times in 1941 while its high_command
# slot held 3 of 3, and each refusal read "political power, or the order's own condition". The
# politics screen shows a full slot at a glance; these give the LLM the same: the seats each slot
# has, who holds them, and the refusal of a hire into a full slot, named as such.

#: The start of a full-slot refusal (:func:`full_slot_refusal`); :func:`seat_of` reads it back.
SLOT_FULL = "the {slot} slot is full"
_SLOT_FULL_RE = re.compile(r"\bthe (\w+) slot is full\b")


def seats(index, tag: str) -> dict[str, dict]:
    """Advisor slot -> ``{"taken", "of", "free", "held_by"}`` from the live pick probe (an advisor
    the probe reads as held, state 2: hired, #1238) and the slot's ``character_slot`` count
    (policy_effects.slot_capacity). {} before the probe's first run."""
    from .policy_effects import slot_capacity

    probe = probe_for(tag)
    if index is None or not probe.runs:
        return {}
    capacity = SC.cached(index, "slot_capacity", slot_capacity)
    known = catalog_by_id(index)
    out: dict[str, dict] = {}
    for pick in known.values():
        if pick.kind == "a" and pick.group in capacity:
            out.setdefault(pick.group, {"taken": 0, "of": capacity[pick.group], "held_by": []})
    for (kind, ident), state in sorted(probe.state.items()):
        pick = known.get((kind, ident))
        if kind != "a" or state != 2 or pick is None or pick.group not in out:
            continue
        who = pick.character or ident
        out[pick.group]["taken"] += 1
        out[pick.group]["held_by"].append(SC.clean(SC.name_of(index, who, who)))
    for row in out.values():
        row["free"] = max(0, row["of"] - row["taken"])
    return out


def seats_line(index, tag: str) -> dict[str, str]:
    """The view's ``seats``: one short line per slot, so it reads like the screen at a glance."""
    lines = {}
    for slot, row in sorted(seats(index, tag).items()):
        who = f": {', '.join(row['held_by'])}" if row["held_by"] else ""
        lines[slot] = f"{row['taken']} of {row['of']} taken, {row['free']} free{who}"
    return lines


def seat_free(tag: str, slot: str) -> bool | None:
    """Whether ``slot`` has a free seat now; None when the probe has not run or the slot is
    unknown."""
    row = seats(_index(), tag).get(slot)
    return None if row is None else row["free"] > 0


def full_slot_refusal(tag: str, args: dict) -> str | None:
    """Why the game refused ``hire_advisor`` ``args`` when the role's slot is full on the probe:
    the slot, its seats and who holds them. None when the slot has a free seat or is unknown
    (the guard then said no for another reason)."""
    try:
        from .politics_live import _role_token

        token = _role_token(tag, args)
    except Exception:  # noqa: BLE001 - not a known role: the generic reason stands
        return None
    index = _index()
    pick = catalog_by_id(index).get(("a", token))
    row = seats(index, tag).get(pick.group) if pick is not None else None
    if row is None or row["free"] > 0:
        return None
    return (f"{SLOT_FULL.format(slot=pick.group)}: {row['taken']} of {row['of']} seats taken, by "
            f"{', '.join(row['held_by']) or 'advisors the screen shows'}. Fire one of them "
            "(fire_advisor) or hire for another slot; a rule's hire waits until a seat frees up")


#: The order kinds :func:`pick_refusal` explains, with the probe's kind letter.
PICK_ORDERS = {"change_law": "l", "hire_advisor": "a"}
_CURRENCY = {"pp": "political power", "army_xp": "army experience",
             "navy_xp": "navy experience", "air_xp": "air experience"}


def pick_refusal(tag: str, name: str, args: dict) -> str | None:
    """Why the game refused ``change_law`` or ``hire_advisor`` ``args``, from the last pick run
    (#1341): already held, not enough to pay, or greyed out with what it needs; for a hire, a full
    slot (:func:`full_slot_refusal`). None when the probe shows none of these."""
    kind = PICK_ORDERS[name]
    index = _index()
    try:
        if kind == "a":
            from .politics_live import _role_token

            ident = _role_token(tag, args)
        else:
            ident = str(args["law"])
    except Exception:  # noqa: BLE001 - not a known role or no law: the generic reason stands
        return None
    probe = probe_for(tag)
    state = probe.state.get((kind, ident))
    as_of = f" (as of {probe.date})" if probe.date else ""
    if state == 2:
        return f"{tag.upper()} already has {ident}{as_of}"
    if kind == "a":
        full = full_slot_refusal(tag, args)
        if full:
            return full
    pick = catalog_by_id(index).get((kind, ident))
    if pick is None or state is None:
        return None
    why = []
    have = probe.funds.get(pick.currency.replace("_xp", ""))
    if pick.cost is not None and have is not None and have < pick.cost:
        why.append(f"it costs {pick.cost:g} {_CURRENCY[pick.currency]} and you had {have:g}")
    if state == 0:
        from .modcontext import script as S

        need = S.readable(pick.conditions.get("available") or [], limit=4)
        why.append("the screen shows it greyed out" + (f"; it needs {need}" if need else ""))
    return f"{ident}: {'; '.join(why)}{as_of}" if why else None


def seat_of(why: str) -> str | None:
    """The slot a full-slot refusal names, or None."""
    found = _SLOT_FULL_RE.search(str(why or ""))
    return found.group(1) if found else None


# --- the view ---------------------------------------------------------------------------------------


def _effects(index, pick: Pick, ideas: dict) -> str:
    if pick.kind == "a":
        return ""
    idea = ideas.get(pick.id)
    if idea is None or not idea.effects:
        return ""
    from .effect_words import words_for

    return words_for(index).of_idea(idea.effects)


def view(index, me: str, ident: str | None) -> dict:
    probe = probe_for(me)
    if not probe.runs:
        return {"view": "picks", "country": me,
                "note": "no live pick line has arrived yet (they come once a game day while the game "
                        "runs)"}
    known = catalog_by_id(index)
    from .spirits import _ideas

    ideas = SC.cached(index, "spirit_ideas", _ideas) if index is not None else {}
    groups: dict[str, dict[str, list]] = {}
    for (kind, ident_), state in sorted(probe.state.items()):
        pick = known.get((kind, ident_))
        if pick is None:
            continue
        label = KINDS.get(kind, kind)
        row: dict = {"id": ident_,
                     "name": SC.clean(SC.name_of(index, ident_, ident_)) if index is not None else ident_}
        if pick.character:
            row["character"] = pick.character
        if pick.cost is not None:
            row["cost"] = pick.cost
            row["cost_in"] = {"pp": "political power", "army_xp": "army experience",
                              "navy_xp": "navy experience", "air_xp": "air experience"}[pick.currency]
        effects = _effects(index, pick, ideas)
        if effects:
            row["effects"] = effects
        if state == 2:
            row["state"] = "held"
        elif state == 1:
            row["state"] = ("can take" if probe.affordable(pick) is not False
                            else "available, not enough to pay")
        else:
            from .modcontext import script as S

            row["state"] = "greyed out"
            why = S.readable(pick.conditions.get("available") or [], limit=4)
            if why:
                row["needs"] = why
        if kind == "i":
            _office_row(index, ident_, row)
        groups.setdefault(label, {}).setdefault(pick.group, []).append(row)
    _advisor_traits(index, groups)
    _office_checks(index, me, groups, probe)
    out: dict = {"view": "picks", "country": me, "live_as_of": probe.date, "funds": probe.funds}
    # #1261: near the top, so a cut-off view still shows which advisor slots are full
    taken = seats_line(index, me)
    if taken:
        out["seats"] = taken
    if ident:
        key = ident.strip().lower()
        picked = {k: v for k, v in groups.items() if k == key.rstrip("s")}
        if not picked:
            picked = {k: {g: rows for g, rows in v.items() if g.lower() == key} for k, v in groups.items()}
            picked = {k: v for k, v in picked.items() if v}
        if not picked:
            return {"error": f"no {ident!r}: laws, advisors, spirits, offices, or a category or slot name"}
        groups = picked
    out.update({f"{k}s": v for k, v in groups.items()})
    out["note"] = ("what the politics and officer-corps screens draw for you now: held, can take, "
                   "available but not enough to pay, or greyed out with what it needs. Costs are the "
                   "base costs; a cost modifier is not applied. "
                   "id=laws|advisors|spirits|offices|<category or slot>")
    return out


def _office_checks(index, me: str, groups: dict, probe) -> None:
    """Offices: the daily pass logs only holders. A slot the country checked on demand
    (check_office_slot) adds the screen's other rows from that check, dated."""
    from . import idea_slots

    if index is None or not idea_slots.offices(index):
        return
    offices = groups.setdefault("office", {})
    for slot, (date, states) in sorted(idea_slots.checks_for(me).items()):
        rows = [r for r in offices.get(slot, []) if r.get("state") == "held"]
        held = {r["id"] for r in rows}
        for ident, s in sorted(states.items()):
            if ident in held or s == 2:
                continue
            pick = Pick("i", ident, slot, (idea_slots.offices(index).get(ident) or
                                           SimpleNamespace(cost=None)).cost, "pp")
            row = {"id": ident, "name": SC.clean(SC.name_of(index, ident, ident)),
                   "state": ("can take" if s == 1 and probe.affordable(pick) is not False
                             else "available, not enough to pay" if s == 1 else "greyed out"),
                   "checked": date}
            if pick.cost is not None:
                row.update(cost=pick.cost, cost_in="political power")
            _office_row(index, ident, row)
            rows.append(row)
        offices[slot] = rows
    for slot in sorted(idea_slots.checkable_slots(index)):
        if slot not in idea_slots.checks_for(me):
            offices.setdefault(slot, []).append(
                {"note": f"only the holder is read daily: send check_office_slot slot={slot}, "
                         "then look again, for who else the screen offers"})


def _office_row(index, ident: str, row: dict) -> None:
    """An office's extras: why no player picks it (and what sets it instead), its party, and
    its dismissal cost (idea_slots)."""
    from . import idea_slots

    office = idea_slots.offices(index).get(ident)
    if office is None:
        return
    if office.fixed:
        row["pick"] = "not on the screen: " + office.fixed
        party = idea_slots.ideology(index, office)
        if party:
            row["party"] = party
        sources = idea_slots.set_by(index).get(ident)
        row["set_by"] = (", ".join(sources) if sources else
                         "no script names it: the mod picks it itself (for a minister tied to a "
                         "party, when that party comes to power)")
    else:
        slot = idea_slots.slots(index).get(office.slot)
        if slot is not None and slot.removal_cost is not None and slot.removal_cost >= 0:
            row["dismiss_cost"] = slot.removal_cost


def _advisor_traits(index, groups: dict) -> None:
    """Each advisor row gets its traits with what they do (leader_info's reading of
    common/country_leader), from the character's role in common/characters."""
    if index is None or "advisor" not in groups:
        return
    from .leader_info import _effects
    from .modcontext import script as S

    wanted = {row["character"] for rows in groups["advisor"].values() for row in rows if row.get("character")}
    found: dict[str, list[str]] = {}
    for path in index.playset.layered("common/characters"):
        text = path.read_text(encoding="utf-8-sig", errors="replace")
        if not any(c in text for c in wanted):
            continue
        for key, _op, body in S.parse(text):
            if key != "characters" or not isinstance(body, list):
                continue
            for char, _o, spec in body:
                if char in wanted and isinstance(spec, list):
                    for advisor in S.blocks(spec, "advisor"):
                        token = S.text(advisor, "idea_token")
                        found[f"{char}:{token}"] = S.bare(S.block(advisor, "traits") or [])
    for rows in groups["advisor"].values():
        for row in rows:
            names = found.get(f"{row.get('character')}:{row['id']}") or []
            if names:
                row["traits"] = _effects(index, names)


@hooks.view("picks", "what you can take on the politics and officer-corps screens, live: every law of "
                     "each category, the advisors of each slot and the officer-corps spirits, with cost, "
                     "effects or traits, and held / can take / greyed out (and what it needs); "
                     "id=laws|advisors|spirits|<category or slot>")
def picks_view(ctx: hooks.ViewContext, ident: str | None) -> dict:
    _INDEX[0] = ctx.index if ctx.index is not None else _INDEX[0]
    me = str(ctx.tag).upper()
    if ident and len(ident.strip()) == 3 and ident.strip().isupper() and ident.strip() != me:
        return {"error": "another country's politics screen is not yours to read"}
    read_posts(me, ctx.text())
    return view(ctx.index, me, ident)
