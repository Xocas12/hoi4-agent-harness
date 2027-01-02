"""Who makes five of the country's choices: the LLM, or the game's own AI (#477).

Each kind has a setting, ``llm`` (the default) or ``game_ai``:

* ``focus``: the national focus started next;
* ``events``: the option taken in each event window;
* ``diplomacy``: whether a request from another country is accepted or refused;
* ``production``: how many factories each equipment family gets;
* ``prototypes``: the option taken when a special project's prototype reward is a choice.

With ``game_ai`` nothing here runs for that kind, and the game plays it as before (the plan's
steering, if any, still applies). With ``llm`` the :class:`Desk` finds the decision point in the
game's log lines and screens, asks the LLM the concrete question, and delivers the answer through
the live channel, so that the game's AI, which runs the country, takes that choice where the game
allows it. How exact each kind is, and why, is in docs/llm-decisions.md. In short:

* focus: exact. ``pick_focus`` sets the pick gate's two variables (steer_patch.pick_gate): every
  other focus weighs 0 and the picked one w + 10, and a historical focus list (an AI
  strategy plan) is switched off for the country while it holds its pick. The AI starts a focus
  the day its slot frees (rehearsal 8), so the question is asked when the current focus starts,
  a whole focus ahead. If the answer is late, the slot waits for it, as it waits for a person.
* events: exact for an event answered before it fires (``only`` on the option, ``forbid`` on the
  others, event_steer). The AI answers on the hour an event opens (213 of 218 windows in the
  rehearsal 8 logs), so the LLM answers ahead: announced chains, events a focus fires, events
  answered "every time". An event nobody could expect falls to the game's AI.
* prototypes: exact once a reward rolls, not seen in a game yet (#554): the reward's split copy
  that carries only the picked option is the one that can roll (projects_raids.reward_split).
* diplomacy, production: steered, not exact (an ai_strategy or a weight the engine weighs with
  its own; rehearsal 8 saw production minimums not held). See the doc.

Nothing here touches the console or the screen: the variables are set through the mailbox ops,
as every live order is.
"""

from __future__ import annotations

import collections
import json
import math
import os
import queue
import re
import threading
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path

from . import game_calendar

KINDS: tuple[str, ...] = ("focus", "events", "diplomacy", "production", "prototypes")
LLM, GAME_AI = "llm", "game_ai"
#: The settings' environment variable (the same text as play-ai --decide).
ENV = "HOI4_DECISIONS"
SETTINGS_FILE = "decisions.json"
LOG_FILE = "decisions.jsonl"

_KIND_WORDS = {"focus": "focus", "focuses": "focus", "event": "events", "events": "events",
               "diplomacy": "diplomacy", "diplo": "diplomacy", "diplomatic": "diplomacy",
               "production": "production", "prototype": "prototypes", "prototypes": "prototypes",
               "all": "all"}
_WHO_WORDS = {"llm": LLM, "model": LLM, "ai": GAME_AI, "game": GAME_AI, "game_ai": GAME_AI,
              "game-ai": GAME_AI}


class DecisionError(ValueError):
    pass


# --- delivery routes ------------------------------------------------------------------------------
#
# The decision point, the LLM call and the per-kind setting are the same whatever makes the game
# carry the answer out. Only that last step, the route, differs per kind.
#
# The interface. A route is a callable ``route(order: dict) -> Delivered``, one per kind
# (``Desk(routes={kind: route})``, :func:`routes_for`). ``order`` is ``{"name": ..., "arguments":
# {...}}``, the decision in plain words; the route translates it, the desk never does:
#
#   kind        name                      arguments
#   focus       pick_focus                {"focus": "<focus id>"}  start this focus next, no other
#                                         {"wait": true}           no focus starts until one is picked
#                                         {"release": true}        the game's AI chooses again
#   events      answer_events             {"events": {"<event id>": <option number, 1-based>}}
#                                         ({"every_time": true} too: answer each firing so)
#   diplomacy   diplomacy_steer           {"target": "<TAG>", "action": "<action>",
#                                          "answer": "accept" | "refuse" | "clear"}
#   production  production_target         {"equipment": "<family>", "factories": <n>}
#                                         {"equipment": "<family>", "clear": true}
#   prototypes  prefer_prototype_option   {"option": "<option token>"}
#
# The result is baked.Delivered (or anything with ``channel``, ``ok`` and ``text``):
#
# * ``channel == "live"``: the game acknowledged the order (the mod route: the mailbox ack;
#   a command route: the command was posted and its ack line logged). ``ok`` False with
#   ``guard`` True means the game's own check refused it (cost, condition).
# * ``channel == "queued"``: accepted, not yet in the game (the channel is not ready); it will be
#   carried when it is. The desk treats it as taken.
# * ``channel == "plan"``, None, or a raised exception: not delivered. The desk records it; a focus
#   pick counts as a failed answer and is asked again.
#
# Whether the game then did what was ordered is read back from the log, not from the ack (a
# focus line, an event's evchoice line), as the desk already does for the mod route.
#
# * ``mod``: today's route, the mailbox ops and the patched weights (pick gate, event_steer,
#   ai_strategy). Works without anything injected, so it is the route on Linux and macOS too.
# * ``command``: the command DLL (#479, docs/llm-control-design.md) posting the command object
#   the UI posts for the same choice. Built for production (prodcmd.ProductionRoute, #502:
#   ``--command-route production``), for events and diplomacy (deskcmd.EventRoute and
#   DiplomacyRoute, #502: ``--command-route events,diplomacy``; their layouts are read from the
#   executable and not yet posted, so they post only as ``events-unproven`` /
#   ``diplomacy-unproven``), for focus (deskcmd.FocusRoute, #725: ``--command-route focus``,
#   ``focus-unproven`` until its layout is confirmed) and for the front intents
#   (``--command-route fronts``, below);
#   COMMAND_CLASSES says which class each other kind would post, from the 1.20.2.1 command map
#   (scripts/hoi4_command_map.py). A command route delivers the mod's order as well, first, and
#   falls back to it alone, with the reason logged, whenever the command cannot be posted.
MOD_ROUTE, COMMAND_ROUTE = "mod", "command"
ROUTES = (MOD_ROUTE, COMMAND_ROUTE)
COMMAND_CLASSES: dict[str, tuple[str, ...]] = {
    # posted_by is empty for both in the map: the AI starts a focus without a command; the
    # first is built (deskcmd.FocusRoute, #725)
    "focus": ("CSetNationalFocusCommand", "CDropCurrentNationalFocusCommand"),
    "events": ("CSelectEventOptionCommand",),                       # session (the UI's button)
    # a send is CDiplomaticActionCommand (built: deskcmd.DiplomacyRoute); the AI's answer to a
    # request is the "acting" command, which nothing posts ahead of the request
    "diplomacy": ("CDiplomaticActionCommand", "CIncomingDiplomaticActionActingCommand"),
    "production": ("CSetProductionLineCommand", "CAddProductionLineCommand",
                   "CAddProductionLineFactoriesCommand", "CRemoveProductionLineCommand",
                   "CChangeProductionLinePriorityCommand", "CSetProductionLinePriorityCommand"),
    "prototypes": ("CPrototypeRewardOptionCommand",),               # session (the UI's choice)
}


#: Routed like the five kinds, but not a desk question: the model states a front intent with a
#: tool (front_intent.py, #530) and its unit orders go by this kind's route. On the command route
#: the order is ``{"name": "unit_order", "arguments": {"division": "<id>:<type>", "province": n,
#: "kind": "redeploy" | "move"}}`` (micro/tactical.py); the mod route carries the intent's
#: ``set_front_order`` posts either way.
FRONTS = "fronts"
ROUTED: tuple[str, ...] = (*KINDS, FRONTS)
FRONT_COMMAND_CLASSES: tuple[str, ...] = ("CStrategicRedeploymentCommand", "CMoveCommand")


def routes_for(deliver, command=None, use_command: Iterable[str] = ()) -> dict[str, Callable]:
    """One route per kind (the five, and ``fronts``): ``command`` for the kinds named in
    ``use_command`` when a command route is given, the mod route (``deliver``) for the rest.
    ``command`` is one route for every kind named, or ``{kind: route}`` with one per kind."""
    wanted = set(use_command)
    unknown = wanted - set(ROUTED)
    if unknown:
        raise DecisionError(f"no such kind: {', '.join(sorted(unknown))}")
    if wanted and command is None:
        raise DecisionError("the command route is not available (it needs the command DLL, #479)")
    per_kind = command if isinstance(command, dict) else {k: command for k in wanted}
    missing = wanted - set(per_kind)
    if missing:
        raise DecisionError(f"no command route was given for {', '.join(sorted(missing))}")
    return {k: (per_kind[k] if k in wanted else deliver) for k in ROUTED}


def default() -> dict[str, str]:
    return {kind: LLM for kind in KINDS}


def parse(spec) -> dict[str, str]:
    """``{kind: "llm"|"game_ai"}`` from ``"events=game_ai,focus=llm"``, ``"all=game_ai"``, a dict
    or None. Kinds not named are ``llm``. DecisionError names a word it does not know."""
    out = default()
    if spec is None or spec == "":
        return out
    if isinstance(spec, dict):
        items = list(spec.items())
    else:
        items = []
        for part in re.split(r"[,\s]+", str(spec)):
            if not part:
                continue
            kind, sep, who = part.partition("=")
            if not sep:
                raise DecisionError(f"{part!r}: write kind=llm or kind=game_ai")
            items.append((kind, who))
    for kind, who in items:
        k = _KIND_WORDS.get(str(kind).strip().lower())
        w = _WHO_WORDS.get(str(who).strip().lower())
        if k is None:
            raise DecisionError(f"unknown decision kind {kind!r}; known: {', '.join(KINDS)}, all")
        if w is None:
            raise DecisionError(f"{kind}={who!r}: say llm or game_ai")
        for name in (KINDS if k == "all" else (k,)):
            out[name] = w
    return out


def text(settings: dict[str, str]) -> str:
    return ",".join(f"{k}={settings.get(k, LLM)}" for k in KINDS)


def from_env(environ=None) -> dict[str, str]:
    return parse((environ if environ is not None else os.environ).get(ENV))


def enabled(settings: dict[str, str]) -> bool:
    return any(settings.get(k) == LLM for k in KINDS)


def _read(run_dir: Path | None) -> dict:
    if run_dir is None:
        return {}
    try:
        raw = json.loads((Path(run_dir) / SETTINGS_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return raw if isinstance(raw, dict) else {}


def _read_json(path: Path | None):
    if path is None:
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _write(run_dir: Path | None, raw: dict) -> None:
    if run_dir is None:
        return
    path = Path(run_dir) / SETTINGS_FILE
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(raw, indent=1), encoding="utf-8")
    except OSError:
        pass


def save(run_dir: Path, settings: dict[str, str]) -> Path:
    """Record the settings in ``<run>/decisions.json`` (the state kept there stays)."""
    raw = _read(run_dir)
    raw["settings"] = dict(settings)
    _write(run_dir, raw)
    return Path(run_dir) / SETTINGS_FILE


#: the state file's key for the event answers kept across a restart (#827)
EVENTS_STATE = "event_answers"


def load_state(run_dir: Path | None) -> dict:
    """What the file keeps besides the settings (``focus_hold_posted``)."""
    return {k: v for k, v in _read(run_dir).items() if k != "settings"}


def _mark_state(run_dir: Path | None, **fields) -> None:
    raw = _read(run_dir)
    raw.update(fields)
    _write(run_dir, raw)


# --- the log lines ------------------------------------------------------------------------------

_DATE = re.compile(r"\]\[(\d{4})\.(\d{1,2})\.(\d{1,2})(?:\.(\d{1,2}))?\]")
_FOCUS = re.compile(r"LLMB\|v\d+\|focus\|tag=(?P<tag>[A-Z0-9]{3})\|id=(?P<id>[^|\s]+)")
_LLMB_KIND = re.compile(r"LLMB\|v\d+\|(?P<k>[a-z_]+)\|")
_LLMB_FIELD = re.compile(r"\|([a-z_]+)=([^|\s]*)")
_TAG3 = re.compile(r"^[A-Z][A-Z0-9]{2}$")
#: What each change that asks a batch ahead is called in the question (#915).
CHANGES = {"war": "a war involving you began", "capitulation": "a country in your wars capitulated",
           "faction": "your faction changed", "focus": "you completed a focus"}


def log_date(line: str) -> str | None:
    """``YYYY-MM-DD`` of a dated game.log line."""
    m = _DATE.search(line)
    return f"{int(m.group(1)):04d}-{int(m.group(2)):02d}-{int(m.group(3)):02d}" if m else None


def days_between(a: str, b: str) -> int:
    """b - a in days (0 when either is not a date)."""
    try:
        ya, ma, da = (int(x) for x in a.split("-"))
        yb, mb, db = (int(x) for x in b.split("-"))
        return game_calendar.ymd_number(yb, mb, db) - game_calendar.ymd_number(ya, ma, da)
    except (ValueError, AttributeError):
        return 0


class LogTail:
    """New whole lines of game.log since it was opened (a shorter file starts over)."""

    def __init__(self, path: Path | None):
        self.path = Path(path) if path else None
        self.offset = self.path.stat().st_size if self.path and self.path.exists() else 0

    def read(self) -> list[str]:
        if self.path is None or not self.path.exists():
            return []
        size = self.path.stat().st_size
        if size < self.offset:
            self.offset = 0
        if size == self.offset:
            return []
        with self.path.open("rb") as handle:
            handle.seek(self.offset)
            data = handle.read(size - self.offset)
        cut = data.rfind(b"\n")
        if cut < 0:
            return []
        self.offset += cut + 1
        return data[:cut].decode("utf-8", errors="replace").splitlines()


# --- settings that shape the questions ----------------------------------------------------------

#: The order questions are asked in (lower first): a focus slot waits for its answer.
PRIORITY = {"focus": 0, "events": 1, "prototypes": 2, "diplomacy": 3, "production": 4}
#: How long one LLM decision may take (s).
DEADLINE_S = 150.0
#: Decisions asked per real hour at most, every kind together; past it a question waits.
CALLS_PER_HOUR = 60
#: Queued orders' results kept that settled before the desk noted them (Desk.settled).
EARLY_KEPT = 64
#: Failed focus answers in a row before the hold is released to the game's AI.
FOCUS_FAILURES = 3
#: Game days a standing pick may go unstarted with the slot empty before it is asked again.
FOCUS_STUCK_DAYS = 3
#: Game days a focus the game did not start after a pick is not offered again (#615).
FOCUS_COOLING_DAYS = 60
#: Game days the focus question waits for a picture of this game's focuses (#546): a save of
#: the running game, or the save it was started from. Past it the question is asked with what is
#: known, and says that the completed focuses are not known.
FOCUS_PICTURE_DAYS = 31
EVENTS_PER_QUESTION = 8
#: Standing answers asked ahead (#915): at speed 5 an event is answered by the game's AI on the
#: hour it opens, so only an answer that stands before it fires is the LLM's. In the L1 soak and
#: rehearsal A the LLM's share of the events that fired was 0%: the desk asked after the firing.
#: Events per bulk question, and the questions asked at the start (the rest come with the
#: situation's changes and each month).
PREANSWER_PER_QUESTION = 10
PREANSWER_START_BATCHES = 3
#: Game days before the same kind of change (a war, a capitulation, a faction change, a focus
#: completed) asks another batch.
PREANSWER_COOLDOWN_DAYS = 30
#: Characters of one event's view in a bulk question (the full question cuts at 2500).
PREANSWER_VIEW_CHARS = 1500
#: The order the bulk questions come in: after every other question (they are ahead of time).
PREANSWER_PRIORITY = 9
#: ``{tag: {event id: firings}}``: the events that fired for each country in past runs (#915),
#: in the harness home (``HOI4_HARNESS_HOME``), shared by every run on this machine.
HISTORY_FILE = "event_history.json"
#: The shipped seed (scripts/event_history_seed.py): per country, the event ids and how many of
#: the earlier games' logs they fired in. Added to the machine's own history.
SEED_FILE = Path(__file__).resolve().parent / "data" / "event_history_seed.json"
#: Diplomacy: how many countries are asked about, and the requests from them we answer.
DIPLO_COUNTRIES = 10
ANSWERABLE = ("non_aggression_pact", "offer_military_access", "offer_join_faction",
              "request_licensed_production", "ask_for_state_control", "give_state_control",
              "request_foreign_manpower", "request_expeditionary_forces",
              # #1028: the requests a country can only answer (diplo_live.REQUESTS)
              "military_access", "docking_rights", "air_base_access", "call_allies", "alliance",
              "lend_lease", "market_access_rights")
#: Game days the diplomacy question waits for the loaded save's standing answers (#764). Past it
#: the question is asked with what is known.
DIPLO_WAIT_DAYS = 31
CONTEXT_CHARS = 4000
VIEW_CHARS = 9000


@dataclass(order=True)
class Question:
    priority: int
    seq: int
    kind: str = field(compare=False)
    key: str = field(compare=False)
    prompt: str = field(compare=False)
    #: ``answer -> [(kind, order, note, value), ...]``; raises DecisionError for a bad answer.
    handle: Callable[[dict], list] = field(compare=False)
    #: called with the reason when no usable answer came
    failed: Callable[[str], None] | None = field(compare=False, default=None)
    #: False: asked with the game running (an answer for an event's next firing, #667).
    hold: bool = field(compare=False, default=True)
    #: True: asked of the fast bulk lane (``Desk.ask_bulk``, the ``preanswer`` role, #915).
    bulk: bool = field(compare=False, default=False)


def fire_ids(text: str) -> list[str]:
    """Event ids a script fires (``country_event``/``news_event``, bare or with ``id =``)."""
    from .event_steer import _FIRE

    out = []
    for m in _FIRE.finditer(text or ""):
        if m.group("bare"):
            out.append(m.group("bare"))
            continue
        found = re.search(r"(?<![A-Za-z0-9_])id\s*=\s*([A-Za-z0-9_.\-]+)", m.group("body") or "")
        if found:
            out.append(found.group(1))
    return out


def _reward_text(reward) -> str:
    if reward is None:
        return ""
    if isinstance(reward, str):
        return reward
    # identifiers.Focus.reward is the parsed block: flatten it back to key = value text
    def flat(node) -> str:
        if isinstance(node, dict):
            return " ".join(f"{k} = {flat(v)}" if not isinstance(v, list)
                            else " ".join(f"{k} = {flat(x)}" for x in v) for k, v in node.items())
        if isinstance(node, (list, tuple)):
            if all(isinstance(x, (list, tuple)) and len(x) >= 2 for x in node):
                return "{ " + " ".join(f"{x[0]} = {flat(x[-1])}" for x in node) + " }"
            return "{ " + " ".join(flat(x) for x in node) + " }"
        return str(node)
    return flat(reward)


def focus_candidates(focuses: dict, done: Iterable[str], current: str | None) -> list[str]:
    """Focuses whose prerequisites ``done`` plus ``current`` meet and that nothing taken closes:
    what can follow the current focus. The game still judges each one's ``available`` when the
    pick is taken."""
    taken = {f for f in done if f} | ({current} if current else set())
    closed: set[str] = set()
    for f in taken:
        closed.update(getattr(focuses.get(f), "exclusive", None) or [])
    out = []
    for fid, focus in focuses.items():
        if fid in taken or fid in closed:
            continue
        if any(x in taken for x in (getattr(focus, "exclusive", None) or [])):
            continue
        if all(any(g in taken for g in group) for group in (focus.prerequisites or [])):
            out.append(fid)
    return sorted(out)


def prototype_choices(view) -> dict[str, list[str]]:
    """``{reward: [option, ...]}`` of the prototype choices the special_projects view lists
    (``prototype_choices`` rows anywhere in it: ``{"reward", "options"}``)."""
    out: dict[str, list[str]] = {}

    def walk(node) -> None:
        if isinstance(node, dict):
            for key, value in node.items():
                if key == "prototype_choices" and isinstance(value, list):
                    for row in value:
                        if isinstance(row, dict) and row.get("reward"):
                            options = [str(o.get("option") or o.get("id") if isinstance(o, dict) else o)
                                       for o in row.get("options") or []]
                            if len(options) >= 2:
                                out[str(row["reward"])] = options
                else:
                    walk(value)
        elif isinstance(node, list):
            for item in node:
                walk(item)

    walk(view)
    return out


class FocusPicture(tuple):
    """``(completed, current)`` as a save shows them, with the running focus's ``progress``
    (days done) and the save's date ``saved`` ("YYYY-MM-DD"); both None when not known (#629)."""

    def __new__(cls, completed, current, progress=None, saved=None):
        self = super().__new__(cls, (completed, current))
        self.progress, self.saved = progress, saved
        return self


def save_focus(path: Path, tag: str) -> FocusPicture | None:
    """``(completed focuses, current focus)`` (a :class:`FocusPicture`) of ``tag`` in a text save,
    from its own ``focus`` block alone (no parse of the whole save, which takes seconds);
    None when the save cannot be
    read or has no block for the country. A country with no ``focus`` block has completed
    none and runs none."""
    from . import industry_save as isave
    from .adapters.savegame import opened_text, save_date

    try:
        text = opened_text(Path(path))     # a shared handle (#1554), the text the readers share
    except OSError:
        return None
    if not text.startswith("HOI4txt"):
        return None
    countries = re.search(r"(?m)^countries=\{", text)
    own = isave.find(text, tag.upper(), 1, countries.end()) if countries else None
    if own is None:
        return None
    block = isave.find(text, "focus", 2, own[0], own[1])
    if block is None:
        return FocusPicture([], None)
    node = isave.parse(text, block[0] + 1, block[1])
    completed = [str(v) for v in isave.every(node, "completed") if isinstance(v, str)]
    current = isave.get(node, "current")
    try:
        progress = float(isave.get(node, "progress"))
    except (TypeError, ValueError):
        progress = None
    dated = re.search(r'(?m)^date="?([\d.]+)', text[:2000])
    return FocusPicture(completed, str(current) if isinstance(current, str) and current else None,
                        progress, save_date(dated.group(1)) if dated else None)


class GameFocus:
    """The desk's ``focus_state`` for a running game (#546): ``(completed, current)`` from the
    newest save of this game (``watch() -> (completed, current) | None``, None until the watch
    has read one), and until then from the save the game was started from: the text save in
    ``save_dir`` that world.started_from the day the log shows the game was loaded at (``loaded()
    -> "YYYY-MM-DD" | None``), by the start-save rule the world readers use (#558): up to
    ``slack()`` days before it (world.Campaign.start_slack: two for the load the session started
    from, none after a later load, so the left timeline's start save is never the picture); of
    several, the one written last. A new 1936 game with no such save has completed nothing. None while
    neither is known: the desk then waits before it asks."""

    def __init__(self, tag: str, watch, save_dir: Path | None, loaded, log=None, slack=None):
        self.tag = tag.upper()
        self.watch, self.save_dir, self.loaded = watch, Path(save_dir) if save_dir else None, loaded
        #: ``() -> int``: the days a start save may be dated before the load day (None: two)
        self.slack = slack
        #: a load was seen (``reloaded``): with ``slack`` given, the exact day only from then on,
        #: whatever the log reader says (a read error that leaves it on the old load, a relaunch
        #: of the game that starts its count again)
        self._reloaded = False
        self._log = log or (lambda message: None)
        self._start: tuple[str, tuple] | None = None      # (loaded day, picture)
        #: the watch's picture when a save was loaded (``reloaded``): not taken until it changes
        self._stale: tuple | None = None
        #: the save the picture before the first save of this game came from (a name), or why none
        self.source = ""
        #: that save's path, once found (Desk's standing diplomacy answers read it too)
        self.start_path: Path | None = None

    @property
    def stale(self) -> bool:
        """The watch still holds the save of a timeline that was left (``reloaded``)."""
        return self._stale is not None

    def __call__(self) -> tuple[list[str], str | None] | None:
        got = self.watch() if self.watch is not None else None
        if got is not None and self._stale is not None and \
                (list(got[0] or []), got[1] or None) == self._stale:
            got = None                      # still the save of the timeline that was left
        if got is not None:
            self._stale = None
            self.source = "the newest save of this game"
            return FocusPicture(list(got[0] or []), got[1] or None,
                                getattr(got, "progress", None), getattr(got, "saved", None))
        day = self.loaded() if self.loaded is not None else None
        if not day:
            self.source = "no save of this game read and the game not loaded yet"
            return None
        if self._start is None or self._start[0] != day:
            found = self._find(day)
            if found is None:
                return None                 # looked for again next time: a save may be mid-write
            self._start = (day, found)
        return self._start[1]

    def reloaded(self) -> None:
        """A save was loaded (the log's date went back): the watch's picture is of the timeline
        that was left until it reads another save, and the start save is looked for again."""
        got = self.watch() if self.watch is not None else None
        self._stale = (list(got[0] or []), got[1] or None) if got is not None else None
        self._start = None
        self.start_path = None
        self._reloaded = True

    def _find(self, day: str) -> tuple | None:
        from . import world as W
        from .adapters.savegame import save_date, save_files

        try:
            files = save_files(self.save_dir) if self.save_dir and self.save_dir.is_dir() else []
        except OSError:
            files = []
        if self.slack is None:
            slack = W.RELOAD_SLACK_DAYS
        else:
            slack = 0 if self._reloaded else self.slack()
        for path, _mtime in W.start_first(files):
            head = W._head(path)
            m = re.search(r'\bdate="?([\d.]+)', head) if head and head.startswith("HOI4txt") else None
            saved = save_date(m.group(1)) if m else None
            if not W.started_from(saved, day, slack):
                continue
            got = save_focus(path, self.tag)
            if got is not None:
                self.source = f"{path.name}, the save the game was started from"
                self.start_path = path
                self._log(f"decisions {self.tag}: focus: the completed focuses are read from "
                          f"{path.name} ({len(got[0])} completed) until a save of this game is read")
                return got
        if day[:7] == "1936-01" and days_between("1936-01-01", day) <= W.RELOAD_SLACK_DAYS:
            self.source = "the 1936 start: no focus completed"
            return [], None
        self.source = f"no save dated {day} in the save folder"
        return None


def _factories_cap() -> int | None:
    """production_target's schema maximum for ``factories`` (tools.order_schema), or None."""
    try:
        from . import tools

        value = tools.order_schema("production_target")["properties"]["factories"].get("maximum")
        return int(value) if value is not None else None
    except Exception:  # noqa: BLE001 - no schema: nothing to cap against
        return None


def _cut(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[:limit] + " ...(cut)"


class Desk:
    """The decision points of one LLM country.

    ``feed(lines)`` takes new game.log lines; ``month()`` runs on a new save; ``step()`` asks one
    question (``start`` runs the loop on a thread, reading a :class:`LogTail`).

    ``ask(prompt) -> dict | None``: one LLM decision. ``deliver(order) -> Delivered``: the
    responder's baked.Delivery (the mod route); ``routes`` swaps it per kind (routes_for).
    ``look(view, id) -> dict``: the game's screens. ``focus_state()
    -> (completed, current)``: from the newest save. ``context() -> str``: put before each
    question (the country's situation). ``bypassed() -> {focus id}``: the focuses whose bypass holds.
    ``unavailable() -> {focus id}``: the focuses whose ``available`` fails on the newest save.
    ``standing() -> {(target, action): answer} | None``: the diplomacy answers the save this
    timeline was loaded from already holds (None while it is not known)."""

    def __init__(self, tag: str, settings: dict[str, str], *, ask, deliver, index=None, look=None,
                 focus_state=None, context=None, run_dir: Path | None = None, log=None,
                 clock=time.time, calls_per_hour: int = CALLS_PER_HOUR, others=(), routes=None,
                 bypassed=None, unavailable=None, standing=None, ask_bulk=None,
                 history: Path | None = None, seed: Path | None = SEED_FILE):
        self.tag = tag.upper()
        self.settings = {k: settings.get(k, LLM) for k in KINDS}
        self.ask_fn, self.deliver_fn = ask, deliver
        #: the fast lane for the standing event answers asked in bulk (#915); ``ask`` without one
        self.ask_bulk_fn = ask_bulk or ask
        #: event_history.json (#915): None keeps it in the run folder
        self.history_path = (Path(history) if history is not None
                             else (Path(run_dir) / HISTORY_FILE if run_dir else None))
        #: the shipped seed of earlier games' events (#915); None: none
        self.seed_path = Path(seed) if seed is not None else None
        #: clock.ClockHold (#481): the game clock waits while a question is answered, when the
        #: harness owns the clock and the command DLL is attached. None: never touched.
        self.clock_hold = None
        self.routes = {k: deliver for k in KINDS}
        self.routes.update(routes or {})
        self.index, self.look_fn = index, look
        self.focus_state_fn, self.context_fn = focus_state, context
        #: ``() -> {focus id}``: the focuses whose bypass holds on the newest save (#615)
        self.bypassed_fn = bypassed
        #: ``() -> {focus id}``: the focuses whose ``available`` fails on the newest save (#615)
        self.unavailable_fn = unavailable
        #: focus id -> the day it was found not started after a pick (#615)
        self.refused: dict[str, str] = {}
        self.run_dir = Path(run_dir) if run_dir else None
        self._log = log or (lambda message: None)
        self.clock = clock
        self.calls_per_hour = calls_per_hour
        self.others = [t.upper() for t in others if t and t.upper() != self.tag]
        self._queue: queue.PriorityQueue = queue.PriorityQueue()
        self._queued: dict[str, int] = {}     # key -> the seq of its newest question
        self._seq = 0
        self._calls: list[float] = []
        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.date = ""
        # focus
        self.current: str | None = None
        self.focus_day = ""
        self.pick: str | None = None
        self.pick_day = ""
        #: the live queue's item id of the pick's order while it waits there: not in the game yet
        self.pick_item: str | None = None
        #: ``(focus id, "YYYY-MM-DD")``: the focus a save showed running, and the day it ends (#629)
        self.running: tuple[str, str] | None = None
        self.focus_failures = 0
        self.released = False
        self.synced = False             # the focus picture matches the game (a save or a line)
        #: why the focus question waits for a picture of this game's focuses, and since when (#546)
        self.focus_waiting: str | None = None
        self.focus_waiting_day = ""
        #: the wait ran out on this timeline: later questions are asked with what is known
        self.focus_unknown_ok = False
        self._tail: LogTail | None = None
        self.seen_done: list[str] = []
        #: the completed focuses of the last picture read (``_note_reopened``)
        self.pictured: set[str] = set()
        # events
        from .event_steer import Windows

        self.windows = Windows(self.tag)
        self.answers: dict[str, int] = {}
        self.every_time: dict[str, int] = {}
        self.asked_events: set[str] = set()
        #: Event ids the game's AI answered with no answer standing, asked once each for their
        #: next firing (#667).
        self.asked_after: set[str] = set()
        #: event id -> the option of an answer whose weights still wait in the live queue: not in
        #: the game yet, so a firing meanwhile is the game's AI's (B2, #915)
        self.events_queued: dict[str, int] = {}
        # the steered kinds
        self.diplo: dict[tuple[str, str], str] = {}
        #: ``() -> {(target, action): answer} | None``: the answers the loaded save holds
        self.standing_fn = standing
        #: whether ``diplo`` was filled from the loaded save on this timeline
        self.diplo_seeded = False
        #: the diplomacy question waits for the loaded save's answers (#764): the day the wait
        #: began ("" before the first dated line), None when not waiting
        self.diplo_waiting: str | None = None
        self.mix: dict[str, int] = {}
        #: production orders that did not go through since the last production question, by the
        #: name the model wrote: why (#578). The next question says so.
        self.unsent: dict[str, str] = {}
        #: the live queue's item id -> (kind, value) of an order the route queued: when it settles
        #: in the plan channel, :meth:`settled` takes it back out of what stands (#578)
        self._waiting: dict[str, tuple[str, object]] = {}
        self._early: dict[str, object] = {}
        #: results the live queue's thread could not hand over while the desk was busy (#929)
        self._settle_later: collections.deque = collections.deque()
        self.prototype_answered: set[str] = set()
        #: the game date the restored event answers were last kept at (#827): a first line earlier
        #: than this means a save was loaded while no responder ran, and they do not hold
        self._events_day = ""
        #: the event ids the restore brought (#915): until the first dated line says whether they
        #: hold, the start's bulk questions do not count them as asked, and ids this run asked or
        #: answered itself (``_asked_now``) survive a drop of them
        self._restored_ids: set[str] = set()
        self._asked_now: set[str] = set()
        self._answered_now: set[str] = set()
        #: start questions not answered or failed yet (#915): their answers also go into the
        #: files the game reads at launch (start_answers.py), done once this is back to 0
        self._start_open = 0
        #: the events this launch's start effect answers (start_answers.applied), once read
        self._launch_answers: dict[str, int] | None = None
        #: ``(event id, date)`` of the last firing recorded (#827)
        self._last_firing: tuple[str, str] | None = None
        #: kind of change -> the game day a bulk question was last asked for it (#915)
        self._preanswered: dict[str, str] = {}
        #: firings since event_history.json was last written, and the file as last read (#915)
        self._fired_now: dict[str, int] = {}
        self._history_seen: dict[str, int] | None = None
        #: countries a recent change involved: events naming them rank higher (#915)
        self._involved: set[str] = set()
        self._restore_events()

    def on(self, kind: str) -> bool:
        return self.settings.get(kind) == LLM

    # --- the event answers across a restart (#827) ----------------------------------------------

    def _restore_events(self) -> None:
        """The event answers an earlier start of this country stored: the game still holds them
        (the mod's steer rows), so a restarted responder knows them too, records their firings as
        the LLM's and does not ask about them again."""
        kept = load_state(self.run_dir).get(EVENTS_STATE)
        if not isinstance(kept, dict):
            return
        def ints(raw) -> dict[str, int]:
            out = {}
            for k, v in (raw or {}).items() if isinstance(raw, dict) else ():
                try:
                    out[str(k)] = int(v)
                except (TypeError, ValueError):
                    continue
            return out
        self.answers.update(ints(kept.get("answers")))
        self.every_time.update(ints(kept.get("every_time")))
        self.asked_events.update(str(x) for x in kept.get("asked_events") or ())
        self.asked_after.update(str(x) for x in kept.get("asked_after") or ())
        self._events_day = str(kept.get("date") or "")
        self._restored_ids = (set(self.answers) | set(self.every_time) | set(self.asked_events)
                              | set(self.asked_after))

    def _keep_events(self) -> None:
        """Store the event answers in the run folder's state file, for a restart (#827)."""
        if self.run_dir is None:
            return
        try:
            _mark_state(self.run_dir, **{EVENTS_STATE: {
                "date": self.date or self._events_day, "answers": dict(self.answers),
                "every_time": dict(self.every_time), "asked_events": sorted(self.asked_events),
                "asked_after": sorted(self.asked_after)}})
        except OSError:
            pass

    def _forget_events(self) -> None:
        self.answers.clear()
        self.every_time.clear()
        self.asked_events.clear()
        self.asked_after.clear()

    def _forget_restored(self) -> None:
        """The restored answers do not hold (#827): drop them, but not what this run asked or was
        answered before the first dated line (#915: the start's bulk questions are asked before
        the game has loaded, and their answers are this timeline's)."""
        for held in (self.answers, self.every_time):
            for ident in (self._restored_ids - self._answered_now) & set(held):
                del held[ident]
        gone = self._restored_ids - self._asked_now
        self.asked_events.difference_update(gone)
        self.asked_after.difference_update(gone)


    # --- the record ---------------------------------------------------------------------------

    def record(self, kind: str, what: str, **fields) -> None:
        """One line in ``<run>/decisions.jsonl`` and the log: what a live test reads."""
        note = fields.get("why") or fields.get("text") or ""
        self._log(f"decisions {self.tag}: {kind}: {what}" + (f" ({note})" if note else ""))
        if self.run_dir is None:
            return
        row = {"t": round(self.clock(), 1), "date": self.date, "tag": self.tag, "kind": kind,
               "what": what, **fields}
        try:
            with (self.run_dir / LOG_FILE).open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(row, default=str) + "\n")
        except OSError:
            pass

    # --- start --------------------------------------------------------------------------------

    def begin(self) -> None:
        """At start. With focus=game_ai, a hold an earlier run of this country posted is released
        (one post), so the game's AI and its historical focus lists choose as before. With
        focus=llm the first question is asked now."""
        if not self.on("focus") and load_state(self.run_dir).get("focus_hold_posted"):
            got = self._deliver("focus", {"name": "pick_focus", "arguments": {"release": True}},
                                "focus=game_ai: the hold an earlier run set is released")
            # only a live ack clears it: a queued release can be lost with the queue (#477 review)
            if got is not None and getattr(got, "channel", "") == "live" and getattr(got, "ok", False):
                _mark_state(self.run_dir, focus_hold_posted=False)
        if self.on("focus"):
            self._wait("the game has started")
            if self.focus_state_fn is not None and self.current is None:
                self._read_running(self._picture())
            self._ask_focus("the game has started")
        self.month(first=True)
        self.preanswer("the game has started", PREANSWER_START_BATCHES)
        if self._start_open == 0 and self._launch_window():
            from . import start_answers

            start_answers.record(self.run_dir, done=True)       # nothing for the launch files

    # --- lines --------------------------------------------------------------------------------

    def feed(self, lines: list[str]) -> None:
        with self._lock:
            self._drain_settled()
            for line in lines:
                if "LLMB|" not in line:
                    continue
                day = log_date(line)
                if day and self._events_day:
                    if days_between(self._events_day, day) < -1:    # loaded while none ran (#827)
                        self._forget_restored()
                        self._keep_events()
                    self._events_day = ""
                    self._restored_ids = set()
                if day and day != self.date:
                    if self.date and days_between(self.date, day) < -1:
                        self._new_timeline()
                    new_month = bool(self.date) and day[:7] != self.date[:7]
                    self.date = day
                    if new_month:
                        self.month()
                    if not self.focus_day:
                        self.focus_day = day     # counted from the first line seen
                    self._day()
                    if self.focus_waiting is not None:
                        self._ask_focus(self.focus_waiting)     # known now, or waited long enough
                    if self.diplo_waiting is not None:
                        if not self.diplo_waiting:
                            self.diplo_waiting = day
                        self._diplomacy_when_known()            # known now, or waited long enough
                if self.on("focus"):
                    m = _FOCUS.search(line)
                    if m and m["tag"] == self.tag:
                        self._focus_line(m["id"])
                if self.on("events"):
                    self._situation(line)
            if self.on("events"):
                self._event_lines(lines)

    def _new_timeline(self) -> None:
        """An earlier save was loaded, or a new game: none of that timeline's answers hold (the
        save has its own variables), so everything is asked and sent again."""
        self.current, self.focus_day, self.pick, self.pick_day = None, "", None, ""
        self.synced = False
        self.pick_item, self.running = None, None
        self.released, self.focus_failures = False, 0
        self.focus_waiting, self.focus_waiting_day = None, ""
        self.focus_unknown_ok = False
        self.seen_done.clear()
        self.refused.clear()
        self.pictured = set()
        # the watch still holds the left timeline's save: not this timeline's picture (#546)
        reloaded = getattr(self.focus_state_fn, "reloaded", None)
        if reloaded is not None:
            reloaded()
        for route in {id(r): r for r in self.routes.values()}.values():
            reset = getattr(route, "reset", None)   # a command route's answers that still waited
            if reset is not None:
                reset()
        from . import templatecmd, tradecmd

        templatecmd.new_timeline(self.tag)      # what is paid is the loaded save's to say (#1233)
        tradecmd.new_timeline(self.tag)         # a purchase made after that save is not a cut one (#1244)
        self._forget_events()
        self._keep_events()
        self.diplo.clear()
        self.diplo_seeded = False
        if self.diplo_waiting is not None:
            self.diplo_waiting = ""         # the new timeline's first day starts the wait again
        self.mix.clear()
        self.unsent.clear()
        self._waiting.clear()
        self._early.clear()
        self.prototype_answered.clear()
        self._preanswered.clear()
        self._involved.clear()
        self.record("all", "the log's date went back (a save was loaded): asking again")
        if self.on("focus"):
            self._wait("a save was loaded")
            self._ask_focus("a save was loaded")
        # the loaded save holds none of this timeline's answers: the standing ones are asked again
        self.preanswer("a save was loaded", PREANSWER_START_BATCHES)

    def _wait(self, why: str) -> None:
        """Hold the slot with no pick, so the game's AI starts nothing before the LLM answers."""
        got = self._deliver("focus", {"name": "pick_focus", "arguments": {"wait": True}},
                            f"no focus starts until the LLM picks one ({why})")
        if got is not None and getattr(got, "channel", "") != "plan":
            _mark_state(self.run_dir, focus_hold_posted=True)

    def _day(self) -> None:
        if not self.on("focus") or self.released:
            return
        if self.running is not None and self.running[0] == self.current \
                and days_between(self.date, self.running[1]) > 0:
            self.focus_day = self.date      # the save says the slot is busy, lines or not (#629)
            return
        if days_between(self.focus_day, self.date) < 2:
            return
        # A whole day with no focus line of ours: the slot is empty.
        if self.current is not None:
            self.seen_done.append(self.current)
            self.record("focus", f"{self.current} completed")
            self.current = None
        # a pick still in the live queue has not reached the game: not judged (#629)
        stuck = (self.pick and not self.pick_item
                 and days_between(self.pick_day or self.date, self.date) >= FOCUS_STUCK_DAYS
                 and days_between(self.focus_day, self.date) > FOCUS_STUCK_DAYS)
        if stuck:
            note = (f"{self.pick} was picked {days_between(self.pick_day, self.date)} days ago and "
                    "has not started: the game does not allow it now")
            self.record("focus", "pick not started", why=note, focus=self.pick)
            self.refused[self.pick] = self.date
            self.pick = None
            self._ask_focus(note)
        elif not self.pick and self.focus_waiting is None:
            self._ask_focus("your focus slot is empty")

    def _focus_line(self, fid: str) -> None:
        self.focus_day = self.date
        if fid == self.current:
            self.synced = True
            return
        if not self.synced and self.current is None and fid != self.pick:
            # the first focus line of a run started mid-game: it was running before the desk
            # (no save read yet), not a choice against the pick; the pick may have been made
            # without knowing what is done, so it is asked again
            self.synced = True
            self.current = fid
            self.record("focus", f"{fid} was already running", focus=fid, pick=self.pick,
                        followed=None)
            self._ask_focus(f"{fid} is running")
            return
        self.synced = True
        self.refused.pop(fid, None)          # the game started it after all
        if self.current:
            self.seen_done.append(self.current)
        self.current = fid
        followed = None if not self.pick else self.pick == fid
        self.record("focus", f"{fid} started" + ("" if followed is None else
                                                 ": the LLM's pick" if followed
                                                 else f", not the LLM's pick {self.pick}"),
                    focus=fid, pick=self.pick, followed=followed)
        self.pick, self.pick_day, self.pick_item = None, "", None
        self._ask_focus(f"{fid} has just started")
        if self.on("events"):
            self.expect_events()

    # --- focus ----------------------------------------------------------------------------------

    def _focuses(self) -> dict:
        if self.index is None or not hasattr(self.index, "focuses_for"):
            return {}
        try:
            return self.index.focuses_for(self.tag) or {}
        except Exception:  # noqa: BLE001 - no tree: the question lists nothing
            return {}

    def _picture(self):
        """``(completed, current)`` from ``focus_state``; None when it says this game's focuses
        are not known yet (no save of this game read: GameFocus) or cannot be read."""
        if self.focus_state_fn is None:
            return [], None
        try:
            return self.focus_state_fn()
        except Exception:  # noqa: BLE001 - not known
            return None

    def _read_running(self, got) -> None:
        """Take the running focus from a save's picture: after a start or a load the slot is not
        empty, and with the save's ``progress`` it is known until when (#629)."""
        self.current = (got[1] or None) if got else None
        # WorldWatch says ([], None) before it has read a save: that is not a picture
        self.synced = bool(got and (got[0] or got[1]))
        self.running = None
        progress, saved = getattr(got, "progress", None), getattr(got, "saved", None)
        cost = getattr(self._focuses().get(self.current), "cost", None) if self.current else None
        if progress is None or not saved or not cost:
            return
        left = math.ceil(cost * 7 - progress)
        if left > 0:
            self.running = (self.current, game_calendar.add_days(saved, left))

    def _done(self) -> list[str]:
        got = self._picture()
        done = list(got[0] or []) if got else []
        return [*done, *[f for f in self.seen_done if f not in done]]

    def _refused(self) -> dict[str, str]:
        """``{focus id: day}`` of the picks the game did not start, still cooling (#615)."""
        self.refused = {fid: day for fid, day in self.refused.items()
                        if days_between(day, self.date or day) < FOCUS_COOLING_DAYS}
        return self.refused

    def _bypassed(self) -> set[str]:
        if self.bypassed_fn is None:
            return set()
        try:
            return set(self.bypassed_fn() or ())
        except Exception:  # noqa: BLE001 - not judged: nothing is left out
            return set()

    def _unavailable(self) -> set[str]:
        if self.unavailable_fn is None:
            return set()
        try:
            return set(self.unavailable_fn() or ())
        except Exception:  # noqa: BLE001 - not judged: nothing is left out
            return set()

    def _note_reopened(self, completed: list[str]) -> None:
        """The game can take a completed focus back (``uncomplete_national_focus``: rehearsal 10's
        GER replaced an inner circle advisor, and ``GER_ascension_of_speer`` could be taken
        again). A focus an earlier picture listed and this one does not is recorded as open again,
        so the run shows why it was offered (#546)."""
        done = set(completed)
        if not done:
            return                      # a picture with no list says nothing
        for fid in sorted(self.pictured - done):
            if fid in self.seen_done:
                self.seen_done.remove(fid)
            self.record("focus", f"{fid} is open again: the newest save no longer lists it as "
                                 "completed", reopened=fid)
        self.pictured = done

    def _ask_focus(self, reason: str) -> None:
        got = self._picture()
        known = got is not None
        if known:
            self._note_reopened(list(got[0] or []))
        if not known:
            # #546: what is completed in this game is not known yet (no save of it read, the save
            # it was started from not found): a focus the game finished long ago would be offered,
            # picked and held for a month. The slot stays held (no pick) until it is known.
            if self.focus_waiting is None and not self.focus_unknown_ok:
                self.focus_waiting, self.focus_waiting_day = reason, self.date
                why = getattr(self.focus_state_fn, "source", "") or "no save of this game read yet"
                self.record("focus", "question waits for this game's completed focuses", why=why)
                return
            if not self.focus_waiting_day and self.date:
                self.focus_waiting_day = self.date          # counted from the first dated line
            if not self.focus_unknown_ok and (
                    not self.date
                    or days_between(self.focus_waiting_day or self.date, self.date) < FOCUS_PICTURE_DAYS):
                return
            self.focus_unknown_ok = True
            reason = (f"{reason}; no save of this game was read in {FOCUS_PICTURE_DAYS} days, so the "
                      "completed focuses are not known: the game will not start one already done")
        self.focus_waiting, self.focus_waiting_day = None, ""
        if known and self.current is None and not self.synced:
            # what begin() could not read, or a load emptied: the running focus (#629)
            self._read_running(self._picture())
        focuses = self._focuses()
        current = self.current
        candidates = focus_candidates(focuses, self._done(), current) if focuses else []
        refused, gone, shut = self._refused(), self._bypassed(), self._unavailable()
        left_out = ""
        if refused:
            left_out += ("Refused by the game: "
                         + ", ".join(f"{fid} (picked, not started by {day})"
                                     for fid, day in sorted(refused.items()))
                         + ". Do not pick it again; pick another focus.\n")
        skipped = [fid for fid in candidates if fid in gone and fid not in refused]
        if skipped:
            left_out += (f"Left out, bypassed (the game will not start them): {', '.join(skipped)}.\n")
        closed_now = [fid for fid in candidates if fid in shut and fid not in refused and fid not in gone]
        if closed_now:
            left_out += ("Left out, their condition (available) fails on the newest save (the game "
                         f"will not start them now): {', '.join(closed_now)}.\n")
        candidates = [fid for fid in candidates
                      if fid not in refused and fid not in gone and fid not in shut]
        when = f"when {current} completes" if current else "now (your focus slot is empty)"
        listed = []
        for fid in candidates[:80]:
            f = focuses[fid]
            days = f", {round(f.cost * 7)} days" if getattr(f, "cost", None) else ""
            closes = f", closes {', '.join(f.exclusive)}" if getattr(f, "exclusive", None) else ""
            listed.append(f"- {fid}{days}{closes}")
        prompt = (f"DECISION: national focus. Choose the focus {self.tag} starts {when} ({reason}). "
                  "Only the focus you choose will be started, and none until you choose.\n"
                  + ("Focuses whose prerequisites will be met (the game still checks each one's own "
                     "conditions when it starts):\n" + "\n".join(listed) + "\n" if listed else "")
                  + left_out
                  + "Answer with the JSON object {\"focus\": \"<focus id>\", \"why\": \"...\"}.")

        def handle(answer: dict) -> list:
            fid = str(answer.get("focus") or "").strip()
            if not fid:
                raise DecisionError("no focus named")
            if focuses and fid not in focuses:
                raise DecisionError(f"{fid} is not a focus of {self.tag}'s tree")
            if fid == self.current:                            # the game moved on since asked
                raise DecisionError(f"{fid} is running now: pick the focus that follows it")
            if fid in self._done():
                raise DecisionError(f"{fid} is completed already in this game: a completed focus "
                                    "cannot be taken again; pick one from the list")
            if fid in self._refused():
                raise DecisionError(f"{fid} was picked and the game did not start it: it is not "
                                    "offered for now; pick another focus from the list")
            if fid in self._bypassed():
                raise DecisionError(f"{fid} is bypassed (its bypass condition holds): the game "
                                    "will not start it; pick another focus from the list")
            if fid in self._unavailable():
                raise DecisionError(f"{fid} cannot start now: its condition (available) fails on "
                                    "the newest save; pick another focus from the list")
            if candidates and fid not in candidates:
                raise DecisionError(f"{fid} cannot follow now: a prerequisite is missing or it is closed")
            return [("focus", {"name": "pick_focus", "arguments": {"focus": fid}},
                     str(answer.get("why") or ""), fid)]

        self._put("focus", "focus", prompt, handle, self._focus_failed)

    def _focus_failed(self, why: str) -> None:
        self.focus_failures += 1
        if self.released:
            return
        if self.focus_failures >= FOCUS_FAILURES:
            self._deliver("focus", {"name": "pick_focus", "arguments": {"release": True}},
                          f"{self.focus_failures} focus decisions failed ({why}): the hold is "
                          "released and the game's AI picks")
            self.released = True
        else:
            self._ask_focus(f"the last answer could not be used: {why}")

    # --- events ---------------------------------------------------------------------------------

    def _event_lines(self, lines: list[str]) -> None:
        from .event_steer import _TAKEN

        before = set(self.windows.expected)
        self.windows.feed(lines, self.index)
        unanswered: dict[str, int] = {}
        fired = False
        catalog = None
        for line in lines:
            m = _TAKEN.search(line)
            if not m or m["tag"] != self.tag:
                continue
            ident, n = m["id"], int(m["n"])
            # one firing can log several option lines (news events): one firing is recorded (#827)
            firing = (ident, log_date(line) or self.date)
            if firing == self._last_firing:
                continue
            self._last_firing = firing
            fired = True
            self._fired_now[ident] = self._fired_now.get(ident, 0) + 1
            if catalog is None:
                catalog = self._event_catalog()
            known = catalog.get(ident)
            extra = {"choice": False} if known is not None and len(known.options) < 2 else {}
            posted = self.answers.pop(ident, None)
            waiting = self.events_queued.get(ident)
            if posted is not None:
                self.record("events", f"{ident}: option {n} taken", event=ident, option=n,
                            llm=posted, followed=posted == n, **extra)
            elif waiting is not None and self._launched(ident) == waiting:
                self.record("events", f"{ident}: option {n} taken", event=ident, option=n,
                            llm=waiting, followed=waiting == n, via="launch files", **extra)
            elif waiting is not None:
                self.record("events", f"{ident}: option {n} taken by the game's AI (the LLM's "
                            f"answer {waiting} was still in the live queue)", event=ident,
                            option=n, llm=None, followed=None, queued=waiting, **extra)
            else:
                self.record("events", f"{ident}: option {n} taken by the game's AI (no answer stood)",
                            event=ident, option=n, llm=None, followed=None, **extra)
                if ident not in self.every_time:
                    unanswered.setdefault(ident, n)
            if ident in self.every_time:
                self._post_events({ident: self.every_time[ident]}, "answered every time")
        if fired:
            self._keep_events()
            self._keep_history()
        if unanswered:
            self.answer_afterwards(unanswered)
        if set(self.windows.expected) - before:
            self.expect_events()

    def _event_catalog(self) -> dict:
        try:
            events = self.windows.bind(self.index)
            return events.catalog if events is not None else {}
        except Exception:  # noqa: BLE001 - no event files: nothing known about the options
            return {}

    def answer_afterwards(self, taken: dict[str, int]) -> None:
        """Events the game's AI just answered with no answer standing (#667): one question, with
        the game running, that stores an answer for their next firing (``every_time``). Asked once
        per event id; an event that fires only once costs one question and changes nothing. At
        speed 5 nobody can be asked before the game's timeout: in rehearsal 10 S1 the AI took all
        49 events that fired for GER, and many ids fire again (news, repeated country events)."""
        if not self.on("events"):
            return
        try:
            events = self.windows.bind(self.index)
            catalog = events.catalog if events is not None else {}
        except Exception:  # noqa: BLE001 - no event files: nothing to answer
            events, catalog = None, {}
        batch: dict[str, int] = {}
        for ident, n in taken.items():
            event = catalog.get(ident)
            if event is None or event.hidden or len(event.options) < 2:
                continue
            if ident in self.asked_after or ident in self.every_time:
                continue
            batch[ident] = n
            if len(batch) >= EVENTS_PER_QUESTION:
                break
        if not batch:
            return
        self.asked_after.update(batch)
        self._keep_events()
        parts = []
        for ident, n in batch.items():
            view = events.view(ident, known="met") if events is not None else {}
            parts.append(f"## {ident} (fired just now; the game's AI took option {n})\n"
                         + _cut(json.dumps(view, default=str), 2500))
        prompt = ("DECISION: events, for next time. These events fired for your country and the "
                  "game's AI answered them before you could. They may fire again. Choose the option "
                  "you want each time they fire from now on, by its number; the game takes it the "
                  "moment the event opens.\n\n" + "\n\n".join(parts)
                  + "\n\nAnswer with the JSON object {\"answers\": [{\"event\": \"<id>\", "
                    "\"option\": <n>, \"why\": \"...\"}]}.")

        def handle(answer: dict) -> list:
            rows = answer.get("answers")
            if not isinstance(rows, list):
                raise DecisionError("no answers list")
            chosen: dict[str, int] = {}
            for row in rows:
                if not isinstance(row, dict):
                    continue
                ident = str(row.get("event") or "")
                try:
                    n = int(row.get("option"))
                except (TypeError, ValueError):
                    continue
                if ident in batch and n >= 1:
                    chosen[ident] = n
            if not chosen:
                raise DecisionError("no usable answer")
            self.every_time.update(chosen)
            self._keep_events()
            return [("events", {"name": "answer_events", "arguments": {"events": chosen}},
                     "for the next firing: " + "; ".join(f"{k}: {v}" for k, v in chosen.items()),
                     chosen)]

        self._put("events", "events-after:" + ",".join(sorted(batch)), prompt, handle, hold=False)

    def _expected(self) -> dict[str, str]:
        """event id -> why it is expected, for the events not answered or asked yet."""
        out: dict[str, str] = {}
        for ident, (low, _high, by) in self.windows.expected.items():
            out[ident] = f"announced by {by}, due from {low}"
        focuses = self._focuses()
        for fid, why in ((self.current, "fired when your current focus completes"),
                         (self.pick, "fired by the focus you picked next")):
            focus = focuses.get(fid) if fid else None
            for ident in fire_ids(_reward_text(getattr(focus, "reward", None))):
                out.setdefault(ident, f"{why} ({fid})")
        try:
            events = self.windows.bind(self.index)
            catalog = events.catalog if events is not None else {}
        except Exception:  # noqa: BLE001 - no event files: nothing can be answered ahead
            catalog = {}
        keep = {}
        for ident, why in out.items():
            event = catalog.get(ident)
            if event is None or event.hidden or len(event.options) < 2:
                continue
            if ident in self.answers or ident in self.asked_events:
                continue
            keep[ident] = why
        return keep

    def expect_events(self) -> None:
        """Ask about the expected events nobody has answered (one question, a batch)."""
        if not self.on("events"):
            return
        pending = self._expected()
        if not pending:
            return
        events = self.windows.bind(self.index)
        batch = dict(list(pending.items())[:EVENTS_PER_QUESTION])
        self.asked_events.update(batch)
        self._keep_events()
        parts = []
        for ident, why in batch.items():
            view = events.view(ident, known="announced") if events is not None else {}
            parts.append(f"## {ident} ({why})\n" + _cut(json.dumps(view, default=str), 2500))
        prompt = ("DECISION: events. These events are expected for your country. The game takes "
                  "the option you choose the moment the event opens; without an answer the game's "
                  "AI picks. Choose an option for each, by its number.\n\n" + "\n\n".join(parts)
                  + "\n\nAnswer with the JSON object {\"answers\": [{\"event\": \"<id>\", "
                    "\"option\": <n>, \"every_time\": false, \"why\": \"...\"}]} (every_time: the "
                    "same answer each time this event fires again).")

        def handle(answer: dict) -> list:
            rows = answer.get("answers")
            if not isinstance(rows, list):
                raise DecisionError("no answers list")
            chosen: dict[str, int] = {}
            for row in rows:
                if not isinstance(row, dict):
                    continue
                ident = str(row.get("event") or "")
                try:
                    n = int(row.get("option"))
                except (TypeError, ValueError):
                    continue
                if ident in batch and n >= 1:
                    chosen[ident] = n
                    if row.get("every_time"):
                        self.every_time[ident] = n
            if not chosen:
                raise DecisionError("no usable answer")
            self._keep_events()
            return [("events", {"name": "answer_events", "arguments": {"events": chosen}},
                     "; ".join(f"{k}: {v}" for k, v in chosen.items()), chosen)]

        def failed(_why: str) -> None:
            self.asked_events.difference_update(batch)

        self._put("events", "events:" + ",".join(sorted(batch)), prompt, handle, failed)

    def _post_events(self, chosen: dict[str, int], why: str) -> None:
        got = self._deliver("events", {"name": "answer_events", "arguments": {"events": chosen}}, why)
        if got is not None and getattr(got, "channel", "") != "plan":
            self._events_sent(got, chosen)

    def _events_sent(self, got, chosen: dict[str, int]) -> None:
        """An event answer the route took. Live: it stands now. Queued: it stands once the queue
        posts its weights (:meth:`settled`); until then a firing is the game's AI's. In B2 the
        channel was found 5 minutes after the load, and an answer counted as standing while it
        waited in the queue was not followed (#915)."""
        item = getattr(got, "item", None)
        if getattr(got, "channel", "") == "queued" and item:
            with self._lock:
                self.events_queued.update(chosen)
            self._queued_order(item, "events", dict(chosen))
            return
        self.answers.update(chosen)
        self._keep_events()

    # --- standing answers asked ahead (#915) ---------------------------------------------------

    def _history(self) -> dict[str, int]:
        """event id -> how often it fired for this country in past runs (event_history.json)."""
        if self._history_seen is None:
            self._history_seen = {}
            for raw in (_read_json(self.history_path), _read_json(self.seed_path)):
                mine = raw.get(self.tag) if isinstance(raw, dict) else None
                for k, v in (mine.items() if isinstance(mine, dict) else ()):
                    try:
                        self._history_seen[str(k)] = self._history_seen.get(str(k), 0) + int(v)
                    except (TypeError, ValueError):
                        continue
        return self._history_seen

    def _keep_history(self) -> None:
        """Add this run's firings to event_history.json, read again first: every country's
        responder writes the same file."""
        if not self._fired_now:
            return
        fired, self._fired_now = self._fired_now, {}
        seen = self._history()
        for ident, n in fired.items():
            seen[ident] = seen.get(ident, 0) + n
        if self.history_path is None:
            return
        raw = _read_json(self.history_path)
        raw = raw if isinstance(raw, dict) else {}
        mine = raw.get(self.tag) if isinstance(raw.get(self.tag), dict) else {}
        for ident, n in fired.items():
            try:
                mine[ident] = int(mine.get(ident, 0)) + n
            except (TypeError, ValueError):
                mine[ident] = n
        raw[self.tag] = mine
        try:
            self.history_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.history_path.with_name(f"{self.history_path.name}.{os.getpid()}.tmp")
            tmp.write_text(json.dumps(raw, indent=1, sort_keys=True), encoding="utf-8")
            os.replace(tmp, self.history_path)
        except OSError:
            pass

    def _situation(self, line: str) -> None:
        """A war, a capitulation or a faction change that involves this country, or a focus it
        completed: the events it can receive change, so a batch is asked ahead (once per kind of
        change in PREANSWER_COOLDOWN_DAYS)."""
        m = _LLMB_KIND.search(line)
        if not m:
            return
        kind, fields = m["k"], dict(_LLMB_FIELD.findall(line[m.end() - 1:]))
        me = self.tag
        a, b = fields.get("tag", "").upper(), fields.get("other", "").upper()
        target = fields.get("target", "").upper()
        change = None
        if kind == "evt" and fields.get("kind") in ("1", "21") and me in (a, b):
            change = "war"
        elif kind == "declare" and me in (a, target):
            change = "war"
        elif kind == "evt" and fields.get("kind") == "2" and a \
                and (me in (a, b) or a in self._involved):
            change = "capitulation"
        elif kind == "diplo" and fields.get("k") in ("faction_join", "faction_create",
                                                     "faction_leave") and me in (a, b):
            change = "faction"
        elif kind == "focus" and a == me:
            change = "focus"
        if change is None:
            return
        self._involved.update(t for t in (a, b, target) if t and t != me and _TAG3.match(t))
        day = log_date(line) or self.date
        last = self._preanswered.get(change)
        if last and day and 0 <= days_between(last, day) < PREANSWER_COOLDOWN_DAYS:
            return
        self._preanswered[change] = day or last or ""
        self.preanswer(CHANGES[change], 1)

    def _preanswer_candidates(self) -> list[tuple[str, str]]:
        """``[(event id, why it is listed)]``: the events this country can receive that have no
        answer and were not asked, the likeliest first. Which: the events of the files the
        country's rows of the weight table install (steer_patch.tag_rows), as only those can be
        answered live (none without the table). Likeliest: fired for it in past
        runs, then naming it, then announced or fired by its focus, then naming a country in a
        recent change, then able to fire on their own (a trigger, not only fired by another
        script)."""
        catalog = self._event_catalog()
        if not catalog:
            return []
        try:
            from . import steer_patch

            # the files the country's table installs: every steerable event in them is gated,
            # those naming only other countries too (an event the game sends this country)
            files = {item.file for item in steer_patch.tag_rows(self.index, self.tag)
                     if item.kind == "event"}
            table = steer_patch.build(self.index)
            ids = {item.parent for item in getattr(table, "items", ())
                   if item.kind == "event" and item.parent and item.file in files
                   and item.steerable}
            named = steer_patch._event_scan(self.index, table)
        except Exception:  # noqa: BLE001 - no weight table: nothing can be answered live
            return []
        history = self._history()
        expected = self._expected()
        ranked = []
        try:
            screens = self.windows.bind(self.index)
        except Exception:  # noqa: BLE001
            screens = None
        for ident in ids:
            event = catalog.get(ident)
            if event is None or event.hidden or len(event.options) < 2:
                continue
            seen = getattr(screens, "seen", None)
            if seen is not None and not seen(event):
                continue        # #1314: an event only other countries get is on none of its screens
            if ident in self.answers or ident in self.asked_events or ident in self.every_time \
                    or ident in self.asked_after:
                # #915: before the first dated line the restored state may be another
                # timeline's (livechecks B4 asked its 30 start events from the bottom of the
                # list: the likeliest were "asked" in the run before the save was loaded)
                if not (self._events_day and ident in self._restored_ids
                        and ident not in self._asked_now):
                    continue
            tags = named.get(ident, frozenset())
            fired = history.get(ident, 0)
            score, whys = 0, []
            if fired:
                score += 1000 * min(fired, 50)
                whys.append(f"fired for you in earlier games ({fired})")
            if self.tag in tags:
                score += 300
                whys.append("its text names your country")
            if ident in expected:
                score += 200
                whys.append(expected[ident])
            near = sorted(set(tags) & self._involved)
            if near:
                score += 100
                whys.append("names " + ", ".join(near[:3]) + ", in a recent change")
            if not getattr(event, "triggered_only", True):
                score += 50
                whys.append("can fire on its own")
            ranked.append((-score, ident, "; ".join(whys) or "a news event every country can get"))
        ranked.sort()
        return [(ident, why) for _s, ident, why in ranked]

    def preanswer(self, reason: str, batches: int = 1) -> int:
        """Ask for standing answers ahead of time (#915): ``batches`` bulk questions of the
        likeliest events not answered yet, on the fast lane, with the game running. The model
        chooses every option; an event it leaves out is the game's AI's. Returns the questions
        put."""
        if not self.on("events") or batches < 1:
            return 0
        ranked = self._preanswer_candidates()
        if not ranked:
            return 0
        try:
            events = self.windows.bind(self.index)
        except Exception:  # noqa: BLE001
            events = None
        put = 0
        start = self._launch_window()
        for i in range(batches):
            batch = dict(ranked[i * PREANSWER_PER_QUESTION:(i + 1) * PREANSWER_PER_QUESTION])
            if not batch:
                break
            self._ask_ahead(batch, reason, events, start=start)
            put += 1
        self.record("events", f"asked ahead: {put} question{'s' if put != 1 else ''}",
                    why=reason, candidates=len(ranked))
        return put

    def _launched(self, ident: str) -> int | None:
        """The option this launch's start effect set for ``ident`` (#915), or None."""
        if not self._launch_answers:
            from . import start_answers

            self._launch_answers = start_answers.applied(self.run_dir)
        return self._launch_answers.get(ident)

    def _launch_window(self) -> bool:
        """The game has not run yet (no dated line): an answer now can still go into the files the
        game reads at launch (#915, start_answers.py)."""
        return not self.date and self.run_dir is not None

    def _start_answered(self, chosen: dict[str, int] | None) -> None:
        """One start question settled: its answers' rows into start_answers.json (#915)."""
        from . import start_answers

        rows = []
        for ident, n in (chosen or {}).items():
            try:
                from . import event_steer, steer_patch

                posts, _ = event_steer.live_orders(
                    {"name": "answer_events", "arguments": {"events": {ident: n}}}, self.index, self.tag)
                rows += [(a["kind"], a["row"], steer_patch.step_number(a["step"]))
                         for a in (p["arguments"] for p in posts)]
            except Exception:  # noqa: BLE001 - not answerable live: not in the launch files either
                continue
        self._start_open = max(0, self._start_open - 1)
        start_answers.record(self.run_dir, rows, {k: v for k, v in (chosen or {}).items()},
                             done=self._start_open == 0, settled=True)

    def _ask_ahead(self, batch: dict[str, str], reason: str, events, start: bool = False) -> None:
        self.asked_events.update(batch)
        self._asked_now.update(batch)
        if start:
            self._start_open += 1
        self._keep_events()
        parts = []
        for ident, why in batch.items():
            view = events.view(ident) if events is not None else {}
            parts.append(f"## {ident} ({why})\n"
                         + _cut(json.dumps(view, default=str), PREANSWER_VIEW_CHARS))
        prompt = ("DECISION: events, answered ahead (" + reason + "). At this game speed an event "
                  "window is answered by the game's AI within the hour it opens, before you could "
                  "be asked, so these are asked now: events your country can receive, the likeliest "
                  "first. For each, choose the option you want, by its number. Your answer stands "
                  "every time the event fires (every_time false: only the next time). An option with a "
                  "trigger can be taken only while its trigger holds (news events often have one "
                  "option per country or ideology): choose one your country can take, or the "
                  "game's AI picks among the rest. Leave an event out to let the game's AI answer "
                  "it.\n\n" + "\n\n".join(parts)
                  + "\n\nAnswer with the JSON object {\"answers\": [{\"event\": \"<id>\", "
                    "\"option\": <n>, \"every_time\": true, \"why\": \"...\"}]}.")

        def handle(answer: dict) -> list:
            rows = answer.get("answers")
            if not isinstance(rows, list):
                raise DecisionError("no answers list")
            chosen: dict[str, int] = {}
            for row in rows:
                if not isinstance(row, dict):
                    continue
                ident = str(row.get("event") or "")
                try:
                    n = int(row.get("option"))
                except (TypeError, ValueError):
                    continue
                if ident in batch and n >= 1:
                    chosen[ident] = n
                    self._answered_now.add(ident)
                    if row.get("every_time", True) is not False:
                        self.every_time[ident] = n
            if not chosen:
                if rows == []:
                    # every event left out: the game's AI answers them, as the question offers.
                    # Not a failure, so they are not asked again (#915: SOV's bulk questions
                    # were refused 9 times in B4 and the same ten events asked each time)
                    self.record("events", "left to the game's AI", events=sorted(batch))
                    self._keep_events()
                    if start:
                        self._start_answered({})
                    return []
                raise DecisionError("no usable answer")     # failed() settles a start question
            if start:
                self._start_answered(chosen)
            self._keep_events()
            # one order per event: an event that cannot go live does not stop the others
            return [("events", {"name": "answer_events", "arguments": {"events": {k: v}}},
                     f"answered ahead: {k}: {v}", {k: v}) for k, v in chosen.items()]

        def failed(_why: str) -> None:
            self.asked_events.difference_update(batch)
            self._keep_events()
            if start:
                self._start_answered(None)

        self._put("events", "events-ahead:" + ",".join(sorted(batch)), prompt, handle, failed,
                  hold=False, bulk=True, priority=PREANSWER_PRIORITY)

    # --- the monthly kinds ----------------------------------------------------------------------

    def month(self, first: bool = False) -> None:
        """A new save (monthly): the standing answers are asked again. ``first``: the call at the
        start, which asks its own batches ahead (:meth:`begin`)."""
        for route in {id(r): r for r in self.routes.values()}.values():
            retry = getattr(route, "retry", None)       # a command route's orders that had to wait
            if retry is not None:
                kind = getattr(route, "kind", "") or "production"
                try:
                    for what in retry():
                        self.record(kind, "carried late", text=what)
                    # a target that waits, or was given up, is a row too (#544): not silent
                    for what, text in getattr(route, "unsettled", None) or ():
                        self.record(kind, what, text=text)
                except Exception as exc:  # noqa: BLE001
                    self._log(f"decisions {self.tag}: retry: {type(exc).__name__}: {exc}")
        if self.on("diplomacy"):
            self._diplomacy_when_known()
        if self.on("production"):
            self._ask_production()
        if self.on("prototypes"):
            self._ask_prototypes()
        if self.on("events"):
            self.expect_events()
            if not first:
                self.preanswer("a new month", 1)

    def _look(self, name: str, ident: str | None = None):
        if self.look_fn is None:
            return None
        try:
            return self.look_fn(name, ident)
        except Exception as exc:  # noqa: BLE001
            return {"error": f"{name} could not be read: {exc}"}

    def _diplo_countries(self) -> list[str]:
        from .diplo_live import steer_targets
        from .playset_countries import majors as first

        known = [t for t in steer_targets(getattr(self, "index", None)) if t != self.tag]
        majors = [t for t in first(("GER", "ENG", "FRA", "ITA", "SOV", "USA", "JAP")) if t in known]
        out: list[str] = []
        for t in [*[o for o in self.others if o in known], *majors, *known]:
            if t not in out:
                out.append(t)
        return out[:DIPLO_COUNTRIES]

    def _seed_diplomacy(self) -> None:
        """Fill ``diplo`` from the save this timeline was loaded from, once it is known: an answer
        the save holds is standing in the game, and the same answer is not posted again
        (rehearsal 10: about 80 diplomacy_steer items queued after every load)."""
        if self.diplo_seeded or self.standing_fn is None:
            return
        try:
            got = self.standing_fn()
        except Exception as exc:  # noqa: BLE001 - not known: every answer is sent, as before
            self._log(f"decisions {self.tag}: diplomacy: standing answers: {exc}")
            return
        if got is None:
            return
        self.diplo_seeded = True
        for key, answer in got.items():
            self.diplo.setdefault(key, answer)
        if got:
            self.record("diplomacy", "standing in the save", count=len(got))

    def _diplomacy_when_known(self) -> None:
        """Ask the diplomacy question once the answers the loaded save holds are known (#764). At
        session start no dated line has been read, so the save the game loaded is not known yet:
        livechecks B2 (LC_B1_1939, made under the harness) posted 80 diplomacy_steer answers per
        country at the start and found 36 of GER's standing in the save a month later. Without a
        reader of standing answers, or after DIPLO_WAIT_DAYS, it is asked with what is known."""
        self._seed_diplomacy()
        if self.diplo_seeded or self.standing_fn is None:
            self.diplo_waiting = None
            self._ask_diplomacy()
            return
        if self.diplo_waiting is None:
            self.diplo_waiting = self.date
            self.record("diplomacy", "waiting for the loaded save's standing answers")
            return
        if self.diplo_waiting and self.date \
                and days_between(self.diplo_waiting, self.date) >= DIPLO_WAIT_DAYS:
            self.diplo_waiting = None
            self.record("diplomacy", "the loaded save's answers are not known: asked with what is known")
            self._ask_diplomacy()

    def _ask_diplomacy(self) -> None:
        from .diplo_live import STEER_ACTIONS, their_request
        from .person_requests import ASKED_STEER

        self._seed_diplomacy()
        countries = self._diplo_countries()
        actions = "\n".join(f"- {a}: {their_request(a)}" for a in ANSWERABLE)
        standing = {f"{t}:{a}": v for (t, a), v in self.diplo.items()}
        # what the diplomacy route can send now, by command (deskcmd.DiplomacyRoute, #502); none
        # on the mod route, and the question is then the one it always was
        sendable = [a for a in getattr(self.routes.get("diplomacy"), "sendable", ()) or ()
                    if a in STEER_ACTIONS]
        off = {a: why for a, why in (getattr(self.routes.get("diplomacy"), "unsendable", None)
                                     or {}).items() if a in STEER_ACTIONS}
        requests = getattr(self.routes.get("diplomacy"), "requests", None)
        hold = getattr(requests, "usable_hold", None)
        if hold is not None and hold():     # #1477
            left_out = ("one you leave out waits for you and you are asked when it comes, but the game's AI "
                        "judges " + ", ".join(a for a in ANSWERABLE if a not in ASKED_STEER))
        else:
            left_out = "a request you leave out is judged by the game's AI"
        prompt = (f"DECISION: diplomatic answers. Other countries may send {self.tag} these "
                  f"requests:\n{actions}\nFor each country below, say how you answer each request "
                  f"it may send: accept or refuse ({left_out}). "
                  "The game gives your answer when the request arrives, and it stands until "
                  "you change it; an acceptance is spent once what they asked for is in force. A "
                  "human-played country is not covered: "
                  + ("the answer_request order answers it"
                     if requests is not None
                     else "your AI answers it on its own reasons")
                  + ".\nCountries: "
                  + ", ".join(countries)
                  + (f"\nYour answers standing now: {json.dumps(standing)}" if standing else "")
                  + ("\nYou can also send one of these to a country now, as the diplomacy screen "
                     "would: " + ", ".join(sendable) + ". The game's own cost and conditions "
                     "apply, and the other country decides."
                     + "".join(f" {a} cannot be sent: {why}." for a, why in off.items())
                     if sendable else "")
                  + "\n\nAnswer with the JSON object {\"answers\": {\"<TAG>\": {\"<request>\": "
                    "\"accept\" or \"refuse\"}}, "
                  + ("\"send\": {\"<TAG>\": [\"<request>\"]}, " if sendable else "")
                  + "\"why\": \"...\"}.")

        def handle(answer: dict) -> list:
            table = answer.get("answers")
            if not isinstance(table, dict):
                raise DecisionError("no answers table")
            self._seed_diplomacy()          # the save may be known by now: only changes are sent
            orders = []
            for target, row in table.items():
                target = str(target).upper()
                if target not in countries or not isinstance(row, dict):
                    continue
                for action, said in row.items():
                    said = str(said).lower()
                    if action not in ANSWERABLE or said not in ("accept", "refuse"):
                        continue
                    if self.diplo.get((target, action)) == said:
                        continue
                    orders.append(("diplomacy", {"name": "diplomacy_steer", "arguments": {
                        "target": target, "action": action, "answer": said}},
                        f"{target} {action}: {said}", (target, action, said)))
            sends = answer.get("send") if sendable else None
            for target, row in (sends.items() if isinstance(sends, dict) else ()):
                target = str(target).upper()
                if target not in countries or not isinstance(row, list):
                    continue
                for action in row:
                    if action not in sendable or self.diplo.get((target, action)) == "send":
                        continue                    # not one it can send, or sent already
                    orders = [o for o in orders if o[3][:2] != (target, action)]   # a send replaces
                    orders.append(("diplomacy", {"name": "diplomacy_steer", "arguments": {
                        "target": target, "action": action, "answer": "send"}},
                        f"{target} {action}: send", (target, action, "send")))
            return orders

        self._put("diplomacy", "diplomacy", prompt, handle)

    def _ask_production(self) -> None:
        screen = self._look("production")
        with self._lock:
            standing = dict(self.mix)       # Desk.settled changes it from the queue's thread
        if screen is not None:
            # what the lines are now, against the mix standing: the live test's evidence
            self.record("production", "screen", mix=standing,
                        lines=_cut(json.dumps((screen or {}).get("lines") if isinstance(screen, dict)
                                              else screen, default=str), 3000))
        mix = json.dumps(standing) if standing else "none yet"
        names = self._production_names()
        with self._lock:
            unsent, self.unsent = dict(self.unsent), {}
        failed = ("\nNot in the game (these orders did not go through, so they are not in the "
                  "mix standing): " + "; ".join(f"{k}: {_cut(v, 600)}" for k, v in unsent.items())
                  if unsent else "")
        prompt = (f"DECISION: production. Set {self.tag}'s production mix: how many military "
                  "factories (dockyards for ships and convoys) each equipment family, ship role "
                  "or plane role gets. The game's AI is told to keep at least that many on each and "
                  "builds the newest version you have researched. Keep the total at or under the "
                  "factories you have: past it the AI shares them out itself. Your production "
                  "screen:\n" + _cut(json.dumps(screen, default=str), VIEW_CHARS)
                  + f"\nThe mix standing now: {mix}" + failed
                  + (f"\nThe names you can use: {', '.join(names)}" if names else "")
                  + "\n\nAnswer with the JSON object {\"mix\": "
                    "{\"<equipment, family or role>\": <factories>}, \"why\": \"...\"} "
                    "(0 drops one).")

        def handle(answer: dict) -> list:
            table = answer.get("mix")
            if not isinstance(table, dict):
                raise DecisionError("no mix")
            orders, named = [], set()
            with self._lock:
                standing = dict(self.mix)   # Desk.settled changes it from the queue's thread
            for said, factories in table.items():
                # the family the order sets, or refused here with the names that work (#578)
                equipment, refused = self._production_family(str(said))
                if refused is None:
                    named.add(equipment)    # named with an unreadable count: left standing
                try:
                    n = int(factories)
                except (TypeError, ValueError):
                    continue
                if refused is not None:
                    self.record("production", "refused", equipment=str(said), why=refused)
                    with self._lock:
                        self.unsent[str(said)] = f"refused: {refused}"
                    continue
                cap = _factories_cap()
                if cap is not None and n > cap:
                    # #884: the tool path refuses past the schema's maximum; the desk sends that
                    # maximum and says so, rather than a count no tool call could carry
                    self.record("production", "capped", equipment=equipment, asked=n, sent=cap,
                                why=f"{n} factories asked, {cap} sent (production_target's maximum)")
                    n = cap
                if n < 0 or standing.get(equipment, 0) == n:
                    continue
                args = ({"equipment": equipment, "clear": True} if n == 0
                        else {"equipment": equipment, "factories": n})
                orders.append(("production", {"name": "production_target", "arguments": args},
                               f"{equipment}: {n}", (equipment, n)))
            for equipment in [e for e in standing if e not in named]:
                orders.append(("production", {"name": "production_target", "arguments": {
                    "equipment": equipment, "clear": True}}, f"{equipment}: dropped", (equipment, 0)))
            return orders

        self._put("production", "production", prompt, handle)

    def _production_names(self) -> list[str]:
        """The names production_target takes in this playset (the op 21 table), or [] unknown."""
        if self.index is None:
            return []
        from .production import ROLES, live_families

        try:
            names = live_families(self.index)
        except Exception:  # noqa: BLE001 - the question is asked without the list
            return []
        return names if set(names) - set(ROLES) else []

    def _production_family(self, said: str) -> tuple[str, str | None]:
        """``(family, None)``: the family a mix name sets (medium_tank -> medium_tank_chassis);
        ``(said, why)``: it is not one, and why, with the names that work (#578)."""
        from .production import family_refusal, target_id

        refused = family_refusal(said, self.index)
        if refused is not None:
            return said, refused
        if self.index is None:
            return said, None
        try:
            return target_id(said, self.index)[0], None
        except Exception:  # noqa: BLE001 - no equipment read: the route names what is wrong
            return said, None

    def _queued_order(self, item: str, kind: str, value) -> None:
        """Watch a queued order until it settles (:meth:`settled`)."""
        with self._lock:
            early = self._early.pop(item, None)
            self._waiting[item] = (kind, value)
        if early is not None:
            self.settled(item, early)

    def settled(self, item, out) -> None:
        """Delivery's listener: a queued order settled. One that ended in the plan channel did
        not reach the game: it leaves what stands, and the next question says so (#578). A focus
        pick that reached it is judged "not started" from this day on (#629).

        Called on the live queue's thread, which posts nothing until it returns. The desk holds
        its lock while it reads lines and puts questions, which can read a save for seconds, so a
        busy lock defers the result to the desk's own thread instead of waiting (#929)."""
        if not self._lock.acquire(blocking=False):
            self._settle_later.append((item, out))
            return
        try:
            self._drain_settled()               # ones deferred earlier go first, in order
            self._settled_now(item, out)
        finally:
            self._lock.release()

    def _drain_settled(self) -> None:
        while self._settle_later:
            try:
                item, out = self._settle_later.popleft()
            except IndexError:
                return
            self._settled_now(item, out)

    def _settled_now(self, item, out) -> None:
        key = getattr(item, "id", item)
        with self._lock:
            waited = self._waiting.pop(key, None)
            if waited is None:
                # settled before the desk noted the item (the ack came just after the route's
                # quick wait): kept for :meth:`_queued` to read
                self._early[key] = out
                while len(self._early) > EARLY_KEPT:
                    self._early.pop(next(iter(self._early)))
                return
            kind, value = waited
            lost = getattr(out, "channel", "") == "plan"
            if kind == "events":
                for ident, n in value.items():
                    if self.events_queued.get(ident) == n:
                        del self.events_queued[ident]
                if not lost:
                    self.answers.update(value)
                    self._keep_events()
                    return
            if kind == "focus":
                if key != self.pick_item:
                    return                  # a later pick stands
                self.pick_item, self.pick_day = None, self.date
                if not lost:
                    return
                self.pick = None            # asked again once the slot is empty
            if not lost:
                return
            text = getattr(out, "text", "") or "not delivered"
            if kind == "production":
                equipment, n = value
                if n and self.mix.get(equipment) == n:
                    self.mix.pop(equipment, None)
                self.unsent[equipment] = text
        self.record(kind, "not delivered", order=getattr(item, "order", None), why=text)

    def _ask_prototypes(self) -> None:
        view = self._look("special_projects")
        if view is None:
            return
        pending = {k: v for k, v in prototype_choices(view).items()
                   if k not in self.prototype_answered}
        if not pending:
            return
        listed = "\n".join(f"- reward {reward}: options {', '.join(options)}"
                           for reward, options in pending.items())
        prompt = ("DECISION: prototype rewards. When one of your special projects rolls one of "
                  "these rewards at the end of a prototype iteration, it can only come with the "
                  "option you pick here (not yet verified in a game). The game still decides when "
                  "and whether the reward rolls; a reward that already rolled is not changed.\n"
                  + listed
                  + "\nYour special projects:\n" + _cut(json.dumps(view, default=str), VIEW_CHARS)
                  + "\n\nAnswer with the JSON object {\"options\": {\"<reward>\": \"<option>\"}, "
                    "\"why\": \"...\"}.")

        def handle(answer: dict) -> list:
            table = answer.get("options")
            if not isinstance(table, dict):
                raise DecisionError("no options")
            orders = []
            for reward, option in table.items():
                if reward in pending and str(option) in pending[reward]:
                    # reward:option: two rewards can offer the same option token (#554)
                    orders.append(("prototypes", {"name": "prefer_prototype_option",
                                                  "arguments": {"option": f"{reward}:{option}"}},
                                   f"{reward}: {option}", str(reward)))
            return orders

        self._put("prototypes", "prototypes", prompt, handle)

    # --- asking -------------------------------------------------------------------------------

    def _put(self, kind: str, key: str, prompt: str, handle, failed=None, hold: bool = True,
             bulk: bool = False, priority: int | None = None) -> None:
        with self._lock:
            # the newest question for a key replaces a waiting one (it knows more); the old one
            # stays in the heap and is skipped in step (#477 review)
            self._seq += 1
            self._queued[key] = self._seq
            self._queue.put(Question(PRIORITY[kind] if priority is None else priority, self._seq,
                                     kind, key, prompt, handle, failed, hold, bulk))
        # The clock stops where the question arises, not when its turn comes (#481). A question
        # the hourly budget keeps waiting does not hold the game meanwhile.
        if hold and self.clock_hold is not None and self._budget_ok():
            self._early_hold(f"decision: {kind}")

    def _early_hold(self, why: str | None) -> None:
        """``why``: hold the clock early for a question; None: let an early hold go again."""
        hold = self.clock_hold
        try:
            if why is not None:
                hold.begin(why, early=True)
            elif hasattr(hold, "drop_early"):
                hold.drop_early()
        except Exception as exc:  # noqa: BLE001 - the question is asked with or without the hold
            self._log(f"decisions {self.tag}: early clock hold: {type(exc).__name__}: {exc}")

    def pending(self) -> list[str]:
        with self._lock:
            return sorted(self._queued)

    def _budget_ok(self) -> bool:
        now = self.clock()
        self._calls = [t for t in self._calls if now - t < 3600]
        return len(self._calls) < self.calls_per_hour

    def step(self) -> bool:
        """Ask one question. False when none waits, or the hourly budget is spent."""
        if self._settle_later:
            with self._lock:
                self._drain_settled()
        if not self._budget_ok():
            if self.clock_hold is not None:
                self._early_hold(None)
            return False
        while True:
            try:
                q: Question = self._queue.get_nowait()
            except queue.Empty:
                if self.clock_hold is not None:
                    self._early_hold(None)      # the question it was for was dropped
                return False
            with self._lock:
                if self._queued.get(q.key) != q.seq:
                    continue                    # replaced by a newer question for the same key
                del self._queued[q.key]
            break
        self._calls.append(self.clock())
        context = ""
        if self.context_fn is not None:
            try:
                context = _cut(str(self.context_fn() or ""), CONTEXT_CHARS)
            except Exception:  # noqa: BLE001
                context = ""
        prompt = (f"Game date {self.date or 'unknown'}.\n" + (context + "\n\n" if context else "")
                  + q.prompt)
        hold = self.clock_hold
        if hold is None or not q.hold:
            return self._answer(q, prompt)
        hold.begin(f"decision: {q.kind}")     # the game clock waits for the answer (#481)
        try:
            return self._answer(q, prompt)
        finally:
            if self.pending() and self._budget_ok():
                # another question waits: the clock is kept for it, not let run in between
                self._early_hold("decision: the next question")
            hold.end()

    def _answer(self, q: Question, prompt: str) -> bool:
        began = self.clock()
        error = ""
        lane = {"lane": "preanswer"} if q.bulk else {}
        try:
            answer = (self.ask_bulk_fn if q.bulk else self.ask_fn)(prompt)
        except Exception as exc:  # noqa: BLE001 - a failed call is a failed answer
            answer, error = None, f"{type(exc).__name__}: {exc}"
        took = round(self.clock() - began, 1)
        if answer is None:
            error = error or "no answer (timed out or unreadable)"
            self.record(q.kind, "no answer", why=error, seconds=took, **lane)
            if q.failed:
                q.failed(error)
            return True
        try:
            orders = q.handle(answer)
        except DecisionError as exc:
            self.record(q.kind, "answer refused", why=str(exc), answer=answer, seconds=took,
                        **lane)
            if q.failed:
                q.failed(str(exc))
            return True
        self.record(q.kind, "answered", answer=answer, seconds=took, **lane)
        # the log moved on during the call: catch up first, so the pick's day is today's
        # (an old date would make the next lines read as the pick not starting, #477 review)
        seq_before = self._seq
        if self._tail is not None:
            try:
                lines = self._tail.read()
            except OSError:
                lines = []
            if lines:
                self.feed(lines)
        if self.clock_hold is not None and orders and q.hold:
            self.clock_hold.applying()        # the mod reads orders on the hourly tick
        for kind, order, note, value in orders:
            got = self._deliver(kind, order, note)
            if got is None or getattr(got, "channel", "") == "plan":
                if kind == "focus" and q.failed:
                    q.failed(getattr(got, "text", "") or "not delivered")
                if kind == "production":
                    with self._lock:
                        self.unsent[value[0]] = getattr(got, "text", "") or "not delivered"
                continue
            if kind == "diplomacy" and value[2] == "send" and not getattr(got, "ok", False):
                continue                    # not sent: not standing, and it can be offered again
            if kind == "events":
                self._events_sent(got, value)
                continue
            self._took(kind, value)
            if kind == "production" and getattr(got, "channel", "") == "queued" \
                    and getattr(got, "item", None):
                self._queued_order(got.item, kind, value)
            if kind == "focus":
                if getattr(got, "channel", "") == "queued" and getattr(got, "item", None):
                    self.pick_item = got.item
                    self._queued_order(got.item, kind, value)
                with self._lock:
                    # a focus question the catch-up read queued is answered by this pick
                    if self._queued.get("focus", 0) > seq_before:
                        del self._queued["focus"]
        return True

    def _took(self, kind: str, value) -> None:
        if kind == "focus":
            self.pick, self.pick_day, self.focus_failures = value, self.date, 0
            self.pick_item = None
            self.released = False       # a hold is on again: watch it (#477 review)
            _mark_state(self.run_dir, focus_hold_posted=True)
            if self.on("events"):
                self.expect_events()
        elif kind == "events":
            self.answers.update(value)
            self._keep_events()
        elif kind == "diplomacy":
            target, action, said = value
            self.diplo[(target, action)] = said
        elif kind == "production":
            equipment, n = value
            with self._lock:
                if n:
                    self.mix[equipment] = n
                else:
                    self.mix.pop(equipment, None)
        elif kind == "prototypes":
            self.prototype_answered.add(value)

    def _deliver(self, kind: str, order: dict, note: str):
        try:
            got = self.routes.get(kind, self.deliver_fn)(order)
        except Exception as exc:  # noqa: BLE001
            self.record(kind, "not delivered", order=order, why=f"{type(exc).__name__}: {exc}")
            return None
        self.record(kind, "delivered", order=order, channel=getattr(got, "channel", None),
                    ok=getattr(got, "ok", None), text=getattr(got, "text", ""), note=note)
        return got

    # --- the thread ---------------------------------------------------------------------------

    def start(self, tail: LogTail | None = None, poll_s: float = 0.5) -> Desk:
        self._tail = tail
        if self.on("events") and self._launch_window():
            from . import start_answers

            # before "chat open": play-ai waits (start_answers.WAIT_S at most) for a country that has
            # this file, for the start answers to go into the launch files (#915)
            start_answers.record(self.run_dir)

        def run() -> None:
            try:
                self.begin()
            except Exception as exc:  # noqa: BLE001
                self._log(f"decisions {self.tag}: start: {type(exc).__name__}: {exc}")
            while not self._stop.is_set():
                if tail is not None:
                    try:
                        lines = tail.read()
                    except OSError:
                        lines = []
                    if lines:
                        self.feed(lines)
                try:
                    if not self.step():
                        self._stop.wait(poll_s)
                except Exception as exc:  # noqa: BLE001 - the desk must outlive one bad turn
                    self._log(f"decisions {self.tag}: {type(exc).__name__}: {exc}")
                    self._stop.wait(5.0)

        self._thread = threading.Thread(target=run, name=f"decide-{self.tag}", daemon=True)
        self._thread.start()
        return self

    def stop(self) -> None:
        self._stop.set()
        if self.clock_hold is not None:
            try:
                self.clock_hold.close()
            except Exception:  # noqa: BLE001
                pass
