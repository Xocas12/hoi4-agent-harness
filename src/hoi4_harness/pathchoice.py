"""The paths open to a country before a campaign starts, and the choice of one (#160).

Two things come from the playset's files:

* the **AI behaviour rules**: ``common/game_rules/*.txt`` defines, per country, a rule such
  as ``GER_ai_behavior`` whose options (``DEFAULT``, ``FASCIST``, ``KAISER`` ...) steer the
  game's AI down one route of the focus tree when Historical AI Focuses is off. Names and
  descriptions are the English localisation's;
* a **focus tree summary**: the branches (what hangs off each root focus), and inside each
  the focuses that commit the country to something: an ideology change, a war goal, a
  puppet, a faction.

``choose_path`` shows both to the model once, reads back ``{"choice": ..., "reason": ...}``
and returns a ``PathChoice`` the run keeps. Where the playset has no rule for the country
(a mod, a minor) the choice is a plain path name and steers the guidance only.

Nothing here touches the game.
"""

from __future__ import annotations

import json
import re
import threading
from collections import deque
from dataclasses import asdict, dataclass, field

from . import gencache
from .adapters.savegame import parse_clausewitz
from .identifiers import IdentifierIndex, _as_list, _parse, _uncommented
from .loctext import file_keys, strip_codes

AI_GROUP = "RULE_GROUP_AI_BEHAVIOR"

#: What a completion reward does that commits the country to a path, by the effect that does it.
COMMIT_KEYS = {
    "set_politics": "ideology", "add_popularity": "ideology", "set_party_rank": "ideology",
    "create_wargoal": "war goal", "declare_war_on": "war", "start_civil_war": "war",
    "annex_country": "war goal",
    "puppet": "puppet", "set_autonomy": "puppet", "release_puppet": "puppet",
    "create_faction": "faction", "add_to_faction": "faction", "join_faction": "faction",
    "add_to_war": "war",
}
#: Rewards worth counting as what a branch "gets".
GAIN_KEYS = ("add_ideas", "add_research_slot", "add_political_power", "add_war_support",
             "add_stability", "add_tech_bonus", "army_experience", "add_building_construction",
             "country_event", "unlock_decision_tooltip", "add_manpower", "add_timed_idea")


@dataclass
class RuleOption:
    name: str
    text: str = ""
    desc: str = ""
    required_dlc: str = ""
    default: bool = False


@dataclass
class AiRule:
    token: str
    title: str
    options: list[RuleOption] = field(default_factory=list)

    @property
    def default(self) -> RuleOption | None:
        return next((o for o in self.options if o.default), self.options[0] if self.options else None)

    def option(self, name: str) -> RuleOption | None:
        wanted = str(name).strip().lower()
        return next((o for o in self.options if o.name.lower() == wanted
                     or (o.text and o.text.lower() == wanted)), None)


@dataclass
class Commit:
    focus: str
    name: str
    kind: str                 # ideology | war goal | war | puppet | faction
    detail: str = ""


@dataclass
class Branch:
    root: str
    name: str
    focuses: int = 0
    commits: list[Commit] = field(default_factory=list)
    gains: dict[str, int] = field(default_factory=dict)


@dataclass
class PathMenu:
    country: str
    rules: list[AiRule] = field(default_factory=list)
    trees: list[str] = field(default_factory=list)
    branches: list[Branch] = field(default_factory=list)
    #: ``focus: [focuses it excludes]`` for the focuses that commit to something.
    exclusive: dict[str, list[str]] = field(default_factory=dict)

    @property
    def rule(self) -> AiRule | None:
        return self.rules[0] if self.rules else None

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class PathChoice:
    country: str
    rule: str | None          # the rule token, None when the playset has none for the country
    option: str               # the option name, or the model's own path name without a rule
    reason: str
    source: str = "model"     # model | default (the reply could not be read)

    def to_dict(self) -> dict:
        return asdict(self)


# --- reading the files ---------------------------------------------------------


#: playset identity -> every English localisation key's text, read once per process: the focus
#: and spirits screens and the path choice each asked for a few keys and re-read all ~600 yml
#: files every time (25-30 s on a first read, 8-14 s on the first focus or spirits look).
#: The playset is kept with its entry, so an id() key is never reused by another object.
_LOC_CACHE: dict[tuple, tuple[object, dict[str, str]]] = {}
_LOC_LOCK = threading.Lock()


def _playset_key(playset) -> tuple:
    """The game folder and the mods in load order; a playset without a game folder (a test's
    stand-in) is keyed by the object itself."""
    game = getattr(playset, "game_dir", None)
    if not game:
        return ("object", id(playset))
    return (str(game), tuple(str(getattr(m, "path", m)) for m in (getattr(playset, "mods", None) or ())))


def _all_localisation(index: IdentifierIndex) -> dict[str, str]:
    """Every English key of the playset; a later (or ``replace/``) definition wins, as in the game.
    Each file's lines come from the generated-files cache (``loctext.file_keys``, #1005)."""
    key = _playset_key(index.playset)
    with _LOC_LOCK:
        held = _LOC_CACHE.get(key)
        if held is not None:
            return held[1]
        found: dict[str, str] = {}
        files = [p for p in index.playset.layered("localisation", "*.yml")
                 if "english" in p.as_posix().lower()]
        files.sort(key=lambda p: "replace" in p.parent.parts)
        for path in files:
            replacing = "replace" in path.parent.parts
            for k, value in file_keys(path):
                if replacing or k not in found:
                    found[k] = value
        gencache.flush()
        _LOC_CACHE[key] = (index.playset, found)
        return found


def _localisation(index: IdentifierIndex, wanted: set[str]) -> dict[str, str]:
    """English text for ``wanted`` keys; a later (or ``replace/``) definition wins, as in the game.
    The playset's files are read once per process (``_all_localisation``)."""
    every = _all_localisation(index)
    return {k: every[k] for k in wanted if k in every}


def _clean(text: str) -> str:
    """Localisation markup out: ``@GER`` flags, ``§Y`` colour codes, ``\\n`` breaks."""
    text = strip_codes(text)
    text = re.sub(r"@[A-Z0-9]{3}\s*", "", text).replace("\\n", " ")
    return re.sub(r"\s+", " ", text).strip()


def _rule_blocks(index: IdentifierIndex) -> dict[str, dict]:
    rules: dict[str, dict] = {}
    for path in index.playset.layered("common/game_rules"):
        try:
            parsed = parse_clausewitz(_uncommented(path))
        except Exception:  # noqa: BLE001 - one unreadable file must not hide the rest
            continue
        for token, block in parsed.items():
            if isinstance(block, dict):
                rules[token] = block        # a later file (a mod) replaces the rule, as in the game
    return rules


def ai_rules(index: IdentifierIndex, tag: str) -> list[AiRule]:
    """The AI behaviour rules defined for ``tag`` (usually one: ``<TAG>_ai_behavior``)."""
    tag = tag.upper()
    blocks = {tok: b for tok, b in _rule_blocks(index).items()
              if tok.upper().startswith(tag + "_")
              and (str(b.get("group", "")).strip('"') == AI_GROUP
                   or tok.lower().endswith("ai_behavior"))}
    keys: set[str] = set()
    for block in blocks.values():
        keys.add(str(block.get("name", "")).strip('"'))
        for entry in [*_as_list(block.get("default")), *_as_list(block.get("option"))]:
            if isinstance(entry, dict):
                keys |= {str(entry.get(k, "")).strip('"') for k in ("text", "desc")}
    loc = _localisation(index, keys - {""})
    rules = []
    for token, block in sorted(blocks.items()):
        title_key = str(block.get("name", "")).strip('"')
        rule = AiRule(token=token, title=_clean(loc.get(title_key, title_key or token)))
        for is_default, entries in ((True, _as_list(block.get("default"))),
                                    (False, _as_list(block.get("option")))):
            for entry in entries:
                if not isinstance(entry, dict) or "name" not in entry:
                    continue
                text_key = str(entry.get("text", "")).strip('"')
                desc_key = str(entry.get("desc", "")).strip('"')
                rule.options.append(RuleOption(
                    name=str(entry["name"]).strip('"'),
                    text=_clean(loc.get(text_key, text_key)),
                    desc=_clean(loc.get(desc_key, desc_key)) if desc_key else "",
                    required_dlc=str(entry.get("required_dlc", "")).strip('"'),
                    default=is_default))
        rules.append(rule)
    return rules


def _walk(value):
    """Every (key, value) pair inside a parsed block, however deep."""
    if isinstance(value, dict):
        for key, inner in value.items():
            if key == "_items":
                continue
            for item in _as_list(inner):
                yield key, item
                yield from _walk(item)
    elif isinstance(value, list):
        for item in value:
            yield from _walk(item)


def _commits(focus_id: str, name: str, reward) -> list[Commit]:
    found: list[Commit] = []
    for key, value in _walk(reward):
        kind = COMMIT_KEYS.get(key)
        if kind is None:
            continue
        detail = ""
        if isinstance(value, dict):
            detail = " ".join(str(value[k]) for k in ("ruling_party", "ideology", "target", "type")
                              if k in value)
        elif isinstance(value, str):
            detail = value.strip('"')
        found.append(Commit(focus_id, name, kind, detail))
    # one line per (kind, detail): a focus that sets three ideologies' popularity is one commit each
    seen, unique = set(), []
    for commit in found:
        if (commit.kind, commit.detail) not in seen:
            seen.add((commit.kind, commit.detail))
            unique.append(commit)
    return unique


def _focus_blocks(index: IdentifierIndex, tree_ids: set[str]) -> list[dict]:
    """The raw focus blocks of the named trees, plus the shared focuses they list."""
    blocks: list[dict] = []
    shared: dict[str, dict] = {}
    wanted_shared: list[str] = []
    for path in index.playset.layered("common/national_focus"):
        try:
            # #1005: the parse the index made of the same file, from the generated-files cache
            parsed = _parse(path)
        except Exception:  # noqa: BLE001
            continue
        for block in _as_list(parsed.get("shared_focus")):
            if isinstance(block, dict) and "id" in block:
                shared[str(block["id"])] = block
        for tree in _as_list(parsed.get("focus_tree")):
            if isinstance(tree, dict) and str(tree.get("id", "")) in tree_ids:
                blocks = [b for b in blocks if not (b.get("_tree") == tree.get("id"))]
                for entry in _as_list(tree.get("focus")):
                    if isinstance(entry, dict) and "id" in entry:
                        blocks.append({**entry, "_tree": str(tree.get("id"))})
                wanted_shared += [str(s) for s in _as_list(tree.get("shared_focus"))
                                  if isinstance(s, str)]
    blocks += [{**shared[s], "_tree": "shared"} for s in wanted_shared if s in shared]
    return blocks


def _prereqs(block: dict) -> list[str]:
    out: list[str] = []
    for entry in _as_list(block.get("prerequisite")):
        if isinstance(entry, dict):
            out += [str(f) for f in _as_list(entry.get("focus")) if isinstance(f, str)]
    return out


def _exclusive(block: dict) -> list[str]:
    out: list[str] = []
    for entry in _as_list(block.get("mutually_exclusive")):
        if isinstance(entry, dict):
            out += [str(f) for f in _as_list(entry.get("focus")) if isinstance(f, str)]
    return out


def _x(block: dict) -> float:
    try:
        return float(block.get("x", 0))
    except (TypeError, ValueError):
        return 0.0


def focus_branches(index: IdentifierIndex, tag: str) -> tuple[list[str], list[Branch], dict[str, list[str]]]:
    """The tree ids ``tag`` has, its branches, and what the committing focuses exclude.

    A branch is everything reached from one root focus (one with no prerequisite); a focus
    reachable from several roots belongs to the nearest, the leftmost on a tie."""
    trees = index.trees_for(tag.upper())
    blocks = _focus_blocks(index, {t.id for t in trees})
    by_id = {str(b["id"]): b for b in blocks}
    keys = set(by_id) | {str(b["id"]) for b in blocks}
    loc = _localisation(index, keys)
    name_of = lambda fid: _clean(loc.get(fid, fid))  # noqa: E731
    children: dict[str, list[str]] = {fid: [] for fid in by_id}
    for fid, block in by_id.items():
        for parent in _prereqs(block):
            if parent in children:
                children[parent].append(fid)
    roots = sorted((fid for fid, b in by_id.items() if not _prereqs(b)),
                   key=lambda fid: (_x(by_id[fid]), fid))
    owner: dict[str, str] = {r: r for r in roots}
    queue = deque(roots)
    while queue:
        fid = queue.popleft()
        for child in sorted(children.get(fid, []), key=lambda c: (_x(by_id[c]), c)):
            if child not in owner:
                owner[child] = owner[fid]
                queue.append(child)
    branches = {r: Branch(root=r, name=name_of(r)) for r in roots}
    exclusive: dict[str, list[str]] = {}
    for fid, root in owner.items():
        block, branch = by_id[fid], branches[root]
        branch.focuses += 1
        reward = block.get("completion_reward")
        for key, _value in _walk(reward):
            if key in GAIN_KEYS:
                branch.gains[key] = branch.gains.get(key, 0) + 1
        commits = _commits(fid, name_of(fid), reward)
        branch.commits += commits
        if commits and _exclusive(block):
            exclusive[fid] = _exclusive(block)
    return [t.id for t in trees], list(branches.values()), exclusive


def build_menu(index: IdentifierIndex, tag: str) -> PathMenu:
    tree_ids, branches, exclusive = focus_branches(index, tag)
    return PathMenu(country=tag.upper(), rules=ai_rules(index, tag), trees=tree_ids,
                    branches=branches, exclusive=exclusive)


# --- showing it ----------------------------------------------------------------


def _grouped(commits: list[Commit]) -> list[tuple[str, str, dict[str, list[str]]]]:
    """``(focus id, name, {kind: [details]})`` in order, one entry per focus."""
    out: dict[str, tuple[str, str, dict[str, list[str]]]] = {}
    for c in commits:
        entry = out.setdefault(c.focus, (c.focus, c.name, {}))
        detail = c.detail.split()[0] if c.detail else ""
        if detail in ("PREV", "ROOT", "THIS", "FROM"):
            detail = ""
        details = entry[2].setdefault(c.kind, [])
        if detail and detail not in details:
            details.append(detail)
    return list(out.values())


def render_menu(menu: PathMenu, limit: int | None = None, max_branches: int | None = None) -> str:
    """The menu as text. ``limit`` caps the committing focuses listed per branch (the prompt
    uses it: the German tree has well over a hundred)."""
    lines = [f"Paths open to {menu.country}"]
    if menu.rule is None:
        lines.append(f"AI behaviour rule: none in this playset for {menu.country} (a path you "
                     "pick steers the guidance only).")
    for rule in menu.rules:
        lines.append(f"AI behaviour rule {rule.token} ({rule.title}), options:")
        for opt in rule.options:
            star = " [default]" if opt.default else ""
            dlc = f" (needs DLC: {opt.required_dlc})" if opt.required_dlc else ""
            lines.append(f"  {opt.name}: {opt.text or opt.name}{star}{dlc}")
            if opt.desc:
                lines.append(f"      {opt.desc}")
    lines.append(f"Focus tree: {', '.join(menu.trees) or 'none'}; {len(menu.branches)} branches")
    shown = menu.branches if max_branches is None else menu.branches[:max_branches]
    for branch in shown:
        label = f"{branch.name} [{branch.root}]" if branch.name != branch.root else branch.root
        lines.append(f"  Branch {label}: {branch.focuses} focuses")
        if branch.gains:
            lines.append("      gets: " + ", ".join(f"{k} x{n}" for k, n in sorted(branch.gains.items())))
        groups = _grouped(branch.commits)
        for focus, name, kinds in groups[:limit]:
            what = "; ".join(f"{kind} {' '.join(details)}".strip() for kind, details in kinds.items())
            lines.append(f"      commits: {name} [{focus}]: {what}")
            if focus in menu.exclusive:
                lines.append(f"          excludes: {', '.join(menu.exclusive[focus])}")
        if limit is not None and len(groups) > limit:
            lines.append(f"      ... {len(groups) - limit} more committing focuses")
    if len(shown) < len(menu.branches):
        lines.append(f"  ... {len(menu.branches) - len(shown)} more branches")
    return "\n".join(lines)


def menu_json(menu: PathMenu) -> str:
    return json.dumps(menu.to_dict(), indent=2)


# --- the model's choice --------------------------------------------------------

CHOOSE_SYSTEM = (
    "You are about to play a Hearts of Iron IV campaign for one country, from the 1936 start, "
    "to conquer as much of the world as you can by the end of 1948. Before it starts you choose "
    "which path your country takes. Read the options and answer with one JSON object and "
    'nothing else: {"choice": "<option name>", "reason": "<one or two sentences>"}.')


def choice_prompt(menu: PathMenu, briefing: str | None = None, short: bool = False) -> str:
    rule = menu.rule
    if rule is not None:
        ask = (f"Choose one option of {rule.token}, by its name "
               f"({', '.join(o.name for o in rule.options)}).")
    else:
        ask = ("The playset has no AI behaviour rule for this country, so name the path you want "
               "in a few words (a branch or a focus from the list). It steers your own guidance "
               "for the campaign.")
    if short:
        return (render_menu(menu, limit=3, max_branches=6) + "\n\n" + ask
                + "\nAnswer with the JSON object only.")
    head = (f"{briefing.strip()}\n\nThe briefing informs your choice; it does not make it.\n\n"
            if briefing else "")
    return f"{head}{render_menu(menu, limit=25)}\n\n{ask}"


def parse_choice(text: str, menu: PathMenu) -> tuple[str, str] | None:
    """``(option or path, reason)`` from the model's reply, or None when it names nothing usable."""
    match = re.search(r"\{.*\}", text or "", flags=re.S)
    if not match:
        return _named_in_prose(text or "", menu)
    try:
        data = json.loads(match.group(0))
    except ValueError:
        return None
    if not isinstance(data, dict):
        return None
    pick = str(data.get("choice") or data.get("option") or "").strip()
    reason = str(data.get("reason") or "").strip()
    if not pick:
        return None
    if menu.rule is not None:
        option = menu.rule.option(pick)
        return (option.name, reason) if option else None
    return pick, reason


def _named_in_prose(text: str, menu: PathMenu) -> tuple[str, str] | None:
    """A reply with no JSON that names exactly one option as a whole word (Haiku answered in
    prose on 2026-11-27: "The fascist branch is already locked in ...")."""
    if menu.rule is None:
        return None
    hits = [o.name for o in menu.rule.options
            if re.search(r"(?<![A-Za-z0-9_])" + re.escape(o.name) + r"(?![A-Za-z0-9_])", text, re.I)]
    if len(hits) != 1:
        return None
    return hits[0], " ".join(text.split())[:300]


def choose_path(client, menu: PathMenu, *, max_tokens: int = 2000,
                briefing: str | None = None) -> PathChoice:
    """Ask ``client`` once. An unreadable or invalid reply falls back to the rule's default
    option (or "no path chosen" without a rule) and says so in the reason; it is never asked again."""
    from contextlib import nullcontext

    from .agent.llm.base import Msg

    def ask(prompt: str):
        # prose(): the reply as the model wrote it. Without it the claude-cli client asks for
        # its {"text", "calls"} tool envelope, and an answer shaped {"choice", "reason"} came back
        # as text "" (the empty reply of 2026-11-27).
        scope = client.prose() if hasattr(client, "prose") else nullcontext()
        with scope:
            return client.complete(CHOOSE_SYSTEM, [Msg(role="user", text=prompt)], tools=None,
                                   max_tokens=max_tokens)

    response = ask(choice_prompt(menu, briefing))
    if parse_choice(getattr(response, "text", "") or "", menu) is None:
        # One more try with a short prompt: no briefing, a few branches. A reply that was empty
        # or cut off is often a prompt too big for the call, not a model with no opinion.
        first = response
        response = ask(choice_prompt(menu, None, short=True))
        if not (getattr(response, "text", "") or "").strip():
            response = first            # report the first reply if the retry is empty too
    rule = menu.rule
    parsed = parse_choice(getattr(response, "text", "") or "", menu)
    if parsed is not None:
        option, reason = parsed
        return PathChoice(menu.country, rule.token if rule else None, option,
                          reason or "(no reason given)")
    fallback = rule.default.name if rule and rule.default else "no path chosen"
    # Say what came back: the live run of 2026-11-27 fell back with no trace of the reply (600
    # tokens cut Haiku off mid-reasoning, before its JSON). The limit is now 2000.
    text = " ".join((getattr(response, "text", "") or "").split())
    stop = getattr(response, "stop_reason", None)
    seen = f" (stop: {stop}; the reply began: {text[:160]!r})" if text else f" (stop: {stop}; empty reply)"
    return PathChoice(menu.country, rule.token if rule else None, fallback,
                      "the model's reply did not name a valid choice; the rule's default is used"
                      + seen, source="default")


def guidance_text(choice: PathChoice) -> str:
    """The paragraph that goes into the campaign's objective: the path, and why."""
    what = (f"the {choice.option} path ({choice.rule})" if choice.rule else
            f"the path \"{choice.option}\"")
    text = (f"Your country's path, chosen before the campaign began: {what}. Your reason then: "
            f"{choice.reason} Plan the conquest around it: the focuses and wars on that path are "
            "the ones to expect and to point the AI at; do not plan as if the other branches were open.")
    if choice.rule is None:
        text += " (The playset has no rule to set it, so only you hold to it.)"
    return text



# --- progress along the tree, for the brief -------------------------------------------------

#: The game's own label for focuses that take land; with the war-goal and puppet rewards it
#: marks the focuses a conquest path waits for (Anschluss gives no war goal: an event does it).
ANNEX_FILTER = "FOCUS_FILTER_ANNEXATION"
_CONTROL = {"OR", "AND", "NOT", "IF", "ELSE", "ELSE_IF", "if", "else", "else_if", "limit",
            "custom_trigger_tooltip", "tooltip", "hidden_trigger", "count_triggers", "amount"}
_TREES: dict[tuple[int, str], tuple[dict[str, dict], dict[str, str]]] = {}


def _tree(index: IdentifierIndex, tag: str) -> tuple[dict[str, dict], dict[str, str]]:
    key = (id(index), tag)
    if key not in _TREES:
        blocks = _focus_blocks(index, {t.id for t in index.trees_for(tag)})
        by_id = {str(b["id"]): b for b in blocks}
        loc = _localisation(index, set(by_id))
        names = {fid: _clean(loc.get(fid, fid)) for fid in by_id}
        # A name that is another key ("$GER_ussr_war_goal$") is that key's text, else the id.
        for fid, name in names.items():
            if name.startswith("$") and name.endswith("$"):
                ref = name.strip("$")
                names[fid] = _clean(_localisation(index, {ref}).get(ref, fid))
        # Scripted names the game fills in at run time ("War with [GER.GetTheUSSRName]", live
        # 11-29): "the USSR" where the function names it, else the bracket is dropped.
        for fid, name in names.items():
            name = re.sub(r"\[(?:\w+\.)?GetThe(\w+?)Name\]", lambda m: "the " + m.group(1), name)
            names[fid] = re.sub(r"\s*\[[^\]]*\]\s*", " ", name).strip() or fid
        _TREES[key] = (by_id, names)
    return _TREES[key]


def _territorial(fid: str, block: dict) -> bool:
    raw = block.get("search_filters")
    if isinstance(raw, dict):                 # a bare list parses as {"_items": [...]}
        raw = raw.get("_items")
    filters = [f for item in _as_list(raw) for f in str(item).split()]
    if ANNEX_FILTER in filters:
        return True
    return any(c.kind in ("war goal", "war", "puppet")
               for c in _commits(fid, fid, block.get("completion_reward")))


def _gates(block: dict, limit: int = 5) -> list[str]:
    """The trigger names in a focus's ``available`` block: what a player reads in its tooltip."""
    found: list[str] = []

    def visit(value) -> None:
        if isinstance(value, list):
            for item in value:
                visit(item)
            return
        if not isinstance(value, dict):
            return
        for key, inner in value.items():
            if key == "_items" or key in ("has_dlc", "limit"):
                continue
            if key in _CONTROL or (len(key) == 3 and key.isupper()):
                # into OR / IF / a country scope; a trigger's own arguments are not gates
                for item in _as_list(inner):
                    visit(item)
            elif key not in found:
                found.append(key)

    visit(block.get("available"))
    return found[:limit]


def _days_of(block: dict) -> float:
    try:
        return float(block.get("cost", 10)) * 7
    except (TypeError, ValueError):
        return 70.0


def focus_days_left(index: IdentifierIndex, tag: str, decisions: dict | None, focus: str | None,
                    save_date: str | None, today: str | None) -> int | None:
    """Days left on the running focus (#246 item 25): the tree's ``cost`` x 7 (FOCUS_POINT_DAYS)
    less the save's ``focus.progress``, which counts days (checked on 1936-37 saves 11-29: SPR's
    progress 40 on 03-16 for a focus taken early February), less the days since the save. None
    when the save is on another focus, or the tree is not readable. Focus-speed modifiers are not
    in the save, so this is the base time: an upper bound when the country has any."""
    from .world import _days

    if not focus or not isinstance(decisions, dict) or decisions.get("focus_current") != focus:
        return None
    progress = decisions.get("focus_progress")
    if progress is None:
        return None
    try:
        by_id, _names = _tree(index, tag.upper())
    except Exception:  # noqa: BLE001 - no tree files: no estimate
        return None
    block = by_id.get(focus)
    if block is None:
        return None
    age = max((_days(save_date, today) if save_date and today else 0) or 0, 0)
    return max(round(_days_of(block) - float(progress) - age), 0)


def path_progress(index: IdentifierIndex, tag: str, done, current: str | None = None,
                  n: int = 4, bypassed=()) -> list[str]:
    """Where the tree's territorial focuses stand: done, takeable now (prerequisites met; the
    gates its ``available`` checks), or how many focuses and days away along the cheapest chain.

    Live 11-29 Germany's model waited two years for "the Anschluss focus to fire" while the AI
    took other focuses: the prerequisite was long done, and the brief never said so or what the
    focus still needed (a deployed army stronger than Austria's)."""
    by_id, names = _tree(index, tag.upper())
    done = set(done)
    if not by_id:
        return []
    closed = set()
    for fid in done:
        closed |= set(_exclusive(by_id.get(fid, {})))
    memo: dict[str, tuple[float, float, list[str]] | None] = {}

    def chain(fid: str, depth: int = 0):
        if fid in done:
            return (0, 0.0, [])
        if fid in closed or fid not in by_id or depth > 60:
            return None
        if fid in memo:
            return memo[fid]
        memo[fid] = None                     # a cycle reads as unreachable
        steps, days, path = 1, _days_of(by_id[fid]), [fid]
        for entry in _as_list(by_id[fid].get("prerequisite")):
            options = [str(f) for f in _as_list(entry.get("focus"))] if isinstance(entry, dict) else []
            best = None
            for option in options:
                got = chain(option, depth + 1)
                if got is not None and (best is None or got[1] < best[1]):
                    best = got
            if options and best is None:
                return None
            if best is not None:
                steps, days, path = steps + best[0], days + best[1], best[2] + path
        memo[fid] = (steps, days, path)
        return memo[fid]

    rows = []
    for fid, block in by_id.items():
        if fid in done or not _territorial(fid, block):
            continue
        got = chain(fid)
        if got is None:
            continue
        steps, days, path = got
        rows.append((days, fid, steps, path))
    rows.sort()
    if not rows:
        return []
    now = f"; the current focus is {names.get(current, current)}" if current else ""
    out = [f"Territorial focuses of your tree (nearest first{now}):"]
    for days, fid, steps, path in rows[:n]:
        name = f"{names.get(fid, fid)} [{fid}]"
        if fid == current:
            out.append(f"  {name}: in progress now")
        elif steps == 1 and fid in bypassed:
            out.append(f"  {name}: bypassed now (its bypass condition holds, so the game will not "
                       "start it: do not pick it)")
        elif steps == 1:
            gates = _gates(by_id[fid])
            out.append(f"  {name}: takeable now (prerequisites done), {days:.0f} days to complete"
                       + (f"; its availability checks {', '.join(gates)}" if gates else ""))
        else:
            via = " -> ".join(names.get(p, p) for p in path[:-1][:4])
            out.append(f"  {name}: {steps} focuses away, ~{days:.0f} days (via {via})")
    return out
