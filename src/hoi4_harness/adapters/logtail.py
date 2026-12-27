"""Read state from the LLM Bridge mod's telemetry in ``game.log``.

This is the best read path the harness has. A save file is exact but stale and
expensive to parse; a screenshot is live but needs a vision call. The mod makes
the game itself print a structured line every tick, and tailing a log file is
free and immediate.

Pair it with a writer (``--adapter logtail+input``). It observes; it does not act.
"""

from __future__ import annotations

import functools
import re
from collections.abc import Iterable
from pathlib import Path

from .. import country_watch, game_calendar, topbar_alerts
from ..paths import find_in_game_dir
from ..types import (
    ActionCall,
    ActionResult,
    CampaignStats,
    GameEvent,
    GameState,
    ModObserved,
    PowerBalance,
    ResearchSlot,
    StateForces,
    War,
)
from . import observe_lines
from .base import AdapterInfo, GameAdapter
from .clock import wait_for_days

#: Must match LLMB_SCHEMA_VERSION in the mod's telemetry effect.
SCHEMA_VERSION = 5

PREFIX = "LLMB|"
LINE = re.compile(r"LLMB\|v(?P<version>\d+)\|(?P<kind>\w+)\|(?P<fields>.*)$")
#: The engine stamps every line with the in-game date: [hh:mm:ss][Y.M.D.H][file:line].
ENGINE_DATE = re.compile(
    r"^\[\d{2}:\d{2}:\d{2}\]\[(?P<date>\d{4}\.\d{1,2}\.\d{1,2})\.(?P<hour>\d{1,2})\]")



# Numeric event codes the mod emits, mapped to harness event kinds and severity.
EVENT_CODES = {
    "1": ("war_declared", "critical"),
    "2": ("capitulation", "critical"),
    "3": ("focus_complete", "notable"),
    "4": ("research_done", "notable"),
    "10": ("posture_defensive", "info"),
    "11": ("posture_offensive", "info"),
    "12": ("directives_cleared", "info"),
    # Mirrored from modgen.EVENT_TARGET_SELECTED / EVENT_DIRECTIVE_RAISED.
    "5": ("construction_complete", "notable"),
    "13": ("directive_target_selected", "info"),
    "14": ("directive_raised", "info"),
    # Mirrored from modgen.EVENT_THEATER_POSTURE; detail is "<posture> <TAG>".
    "15": ("theater_posture", "info"),
    # Schema v5: the harness marked the player's country (llm_bridge_mark_harness).
    "16": ("harness_marked", "info"),
    "17": ("harness_unmarked", "info"),
    # The strong directive weights for Expert AI as the base AI (docs/expert-ai.md).
    "18": ("strong_directives_on", "info"),
    "19": ("strong_directives_off", "info"),
    # The telemetry cadence was set (cadence.py, modgen.EVENT_TELEMETRY_CADENCE); detail is
    # the hours between two ticks.
    "20": ("telemetry_cadence", "info"),
    # Why the world changed (#234 item 4, mod on_actions): tag = ROOT, other = FROM.
    "21": ("war_joined", "notable"),        # ROOT entered a war against FROM
    "22": ("justifying", "notable"),        # ROOT is justifying a war goal against FROM
    "23": ("annexed", "notable"),           # ROOT annexed FROM
    "24": ("puppeted", "notable"),          # ROOT became FROM's puppet
    "25": ("joined_faction", "notable"),    # ROOT joined FROM's faction
    # A state changing hands, to or from the player; detail is the state's name (#234 item 5).
    "26": ("state_control", "notable"),     # ROOT took control of the state from FROM
    "27": ("core_state_lost", "critical"),  # ROOT took one of FROM's (the player's) cores
    # Landings, conferences, nukes, operatives, governments (#246 item 19); detail is the state's
    # name for a landing or a drop.
    "30": ("enemy_landing", "critical"),     # ROOT landed by sea in the player's state
    "31": ("own_landing", "notable"),        # the player landed by sea in FROM's state
    "32": ("enemy_paradrop", "critical"),    # ROOT dropped paratroopers into the player's state
    "33": ("own_paradrop", "notable"),
    "34": ("peace_conference_started", "notable"),  # ROOT a winner, FROM a loser
    "35": ("peace_conference_ended", "notable"),
    "36": ("nuke_dropped", "critical"),      # ROOT dropped a nuclear bomb, anywhere
    "37": ("operative_captured", "notable"), # in ROOT's country, working for FROM
    "38": ("ruling_party_changed", "notable"),  # THIS changed its ruling party, anywhere
    # on_before_peace_conference_start (#394): ROOT a winner, FROM a loser, before kind 34.
    "39": ("peace_conference_before", "notable"),
    # Requests touching a harness country (#844, llm_bridge_world_on_actions.txt).
    "60": ("faction_offer", "notable"),      # ROOT (a faction leader) offered FROM membership
    "61": ("call_to_arms_answered", "notable"),  # FROM joined ROOT's war at ROOT's call
}

#: Event kinds that say the same thing every pulse: reported once per (kind, tag, other).
ONCE_PER_PAIR = ("justifying",)
#: Codes the mod emits for wars touching the player or map changes anywhere: never filtered
#: by tag (the mod did that).
WORLD_CODES = ("21", "23", "24", "25", "36", "38")
#: The mod's capitulation code; logged in the capitulating country's scope.
CAPITULATION_CODE = "2"

#: Counters on the state line that only ever go up. The game has no on_action
#: for a finished tech or building (1.19.5.0), so a rise between two state
#: lines IS the completion. Field -> what the brief calls one.
COUNTERS = {
    "techs": "technology",
    "built_civ": "civilian factory",
    "built_mil": "military factory",
    "built_dock": "dockyard",
    "built_infra": "infrastructure level",
}
#: Which counters are construction (the rest is research).
CONSTRUCTION_COUNTERS = ("built_civ", "built_mil", "built_dock", "built_infra")

# Telemetry field -> (GameState attribute, converter)
FIELDS = {
    "pp": ("political_power", float),
    "stab": ("stability", lambda v: float(v) / 100.0),
    "ws": ("war_support", lambda v: float(v) / 100.0),
    "civ": ("civilian_factories", int),
    "mil": ("military_factories", int),
    "doc": ("dockyards", int),
    "mp": ("manpower", int),
    # Own surrender progress, 0-1 (additive in v5; absent from older mods: stays None).
    "surr": ("surrender_progress", lambda v: float(v) / 100.0),
    # The top bar's tooltips (parity wave 4d, additive in v5; absent from older mods: stay None).
    "ppg": ("pp_growth", float),
    "wsb": ("ws_bombing", lambda v: float(v) / 100.0),
    "wsc": ("ws_casualties", lambda v: float(v) / 100.0),
    "wsv": ("ws_convoys", lambda v: float(v) / 100.0),
    "mpdep_k": ("manpower_deploying", lambda v: round(float(v) * 1000)),
    "dep_k": ("army_manpower_k", float),
    # The fuel stock and the convoys of the top bar (perception package P1, #831): logged since
    # the live front tier, read here only now. An older mod's line leaves them unknown.
    "fuel_k": ("fuel", lambda v: float(v) * 1000),
    "convoys": ("convoys", lambda v: int(float(v))),
}

#: How much of the log's start identifies it: a session's first line carries
#: its own timestamp, so a new game.log differs here even on a reused inode.
HEAD_BYTES = 256
#: How much of the log one read takes. A reader's first poll is the whole log (18.7 MB after one
#: live session), and a block bounds what is held of it at once (#991).
BLOCK_BYTES = 4 * 1024 * 1024

# Fields the mod does not emit yet. Reported as unknown rather than defaulted.
#: The net political power trend spans up to this many days of state lines.
PP_TREND_DAYS = 30
#: A one-day drop in political power at least this large is a purchase; the last few are kept.
PP_SPEND_MIN = 10
PP_SPENDS_KEPT = 6
#: Days of readings behind the slow trends (manpower, own surrender progress).
TREND_DAYS = 90
#: The recent window shown beside the 90-day manpower trend (#493): "bleeding 90k a month" was
#: said in 1941-09 while manpower had been rising for weeks; the 90-day rate alone hid the turn.
RECENT_TREND_DAYS = 30
TREND_FIELDS = ("manpower", "surrender_progress")

NOT_EMITTED = [
    "research", "production", "construction", "fronts", "wars", "national_focus",
    "completed_focuses",
    # Unread until a state line carries fuel_k / convoys (an older mod's does not): unknown, not
    # zero (the overnight campaign's brief said "fuel 0" for a Germany holding 408k, 2026-11-22).
    "fuel", "convoys",
    # Hybrid control: the mod raises flags but reports only posture changes, as
    # events. Posture becomes known the first time one arrives.
    "posture", "ai_directives", "delegated_armies",
    # Per-theater posture is learned from theater_posture events, as posture is.
    "theater_postures",
]

#: The live map's world-wide lines (mod llm_bridge_live.txt and on_state_control_changed): every
#: state's controller flip and the owner sweep. They carry no country of the player's and are
#: read by live_front.py; this reader ignores them.
LIVE_MAP_KINDS = frozenset({"ctl", "own", "ownbegin", "ownend"})

#: Events that say what the AI's posture now is.
POSTURE_EVENTS = {"posture_defensive": "defensive", "posture_offensive": "offensive"}


def _int(raw: str | None) -> int | None:
    try:
        return int(float(raw)) if raw is not None else None
    except ValueError:
        return None      # a token the game did not expand prints literally


def _percent(raw: str | None) -> float | None:
    try:
        return float(raw) / 100.0 if raw is not None else None
    except ValueError:
        return None


def find_log(explicit: Path | None = None) -> Path | None:
    """Locate game.log, including a Documents folder redirected into OneDrive."""
    return find_in_game_dir("logs", "game.log", explicit=explicit)


def parse_date(raw: str) -> str | None:
    """Accept the shapes the game's date token can produce.

    Which one you get depends on the token used in the mod and on locale, so the
    parser is permissive and returns ``None`` rather than guessing.
    """
    raw = raw.strip()
    # The game writes Y.M.D and, in log prefixes, Y.M.D.H -- the hour is noise here.
    match = re.fullmatch(r"(\d{4})\.(\d{1,2})\.(\d{1,2})(?:\.\d{1,2})?", raw)
    if match:
        year, month, day = (int(part) for part in match.groups())
        return _iso(year, month, day)
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", raw):
        return raw
    # The game's date text: "12:00, 1 January, 1936" (hour prefix, commas).
    match = re.fullmatch(r"(?:\d{1,2}:\d{2},?\s*)?(\d{1,2})\s+(\w+),?\s+(\d{4})", raw)
    if match:
        months = ["january", "february", "march", "april", "may", "june", "july",
                  "august", "september", "october", "november", "december"]
        name = match.group(2).lower()
        if name in months:
            return _iso(int(match.group(3)), months.index(name) + 1, int(match.group(1)))
    return None


def _iso(year: int, month: int, day: int) -> str | None:
    """The ISO date, or None for an impossible one ("1936.2.30"; a mod with another calendar), as
    the docstring of parse_date promises rather than a ValueError (#722)."""
    try:
        return game_calendar.iso(year, month, day)        # the game's calendar (#706)
    except ValueError:
        return None


def _manpower(state: GameState, fields: dict[str, str]) -> None:
    """``manpower`` is the top bar's free figure when the line has ``mpf_k`` (#517), with the pool
    (``mp_k``, else the old ``mp``) beside it; without ``mpf_k`` it is the pool, named so."""
    pool = None
    for key, scale in (("mp_k", 1000), ("mp", 1)):
        try:
            pool = round(float(fields[key]) * scale)
            break
        except (KeyError, ValueError):
            continue
    try:
        free = round(float(fields["mpf_k"]) * 1000)
    except (KeyError, ValueError):
        free = None
    try:
        training = float(fields.get("mpdep_k", "")) * 1000
    except ValueError:
        training = 0.0
    if (free is not None and pool and abs(free - pool) <= 0.005 * pool and training > 0.02 * pool
            and fields.get("mpf_over", "").strip() != "1"):
        # has_manpower read the pool itself although divisions in training draw on it: the free
        # figure is not what the top bar shows (#517 review). Say pool rather than claim the bar.
        free = None
    if free is not None:
        state.manpower = free
        state.manpower_pool = pool
        state.manpower_source = "free_over" if fields.get("mpf_over", "").strip() == "1" else "free"
        if "manpower" in state.unknown_fields:
            state.unknown_fields.remove("manpower")
    elif pool is not None:
        state.manpower = pool
        state.manpower_pool = None
        state.manpower_source = "pool"
        if "manpower" in state.unknown_fields:
            state.unknown_fields.remove("manpower")

def _event_text(event_kind: str, detail: str, fields: dict[str, str] | None = None) -> str:
    """What the brief says for an event.

    ``detail`` is free text only where the mod fills it in (a target, a raised
    directive). Elsewhere it is the unset variable's ``0``, which must never
    reach the brief as a bare ``-  0``.
    """
    detail = detail.strip()
    label = event_kind.replace("_", " ")
    if detail in ("", "0"):
        # A war or a surrender names its two sides (the scope it ran in, and FROM), so a
        # campaign's report can say who declared on whom.
        tag, other = (fields or {}).get("tag", "").strip(), (fields or {}).get("other", "").strip()
        if event_kind == "war_declared" and tag and other:
            return f"war declared: {tag} on {other}"
        if event_kind == "capitulation" and tag:
            return f"capitulation: {tag}" + (f" (to {other})" if other else "")
        if tag and other:
            said = {"war_joined": f"{tag} entered the war against {other}",
                    "justifying": f"{tag} is justifying a war goal against {other}",
                    "annexed": f"{tag} annexed {other}",
                    "puppeted": f"{tag} became a puppet of {other}",
                    "joined_faction": f"{tag} joined {other}'s faction"}.get(event_kind)
            if said:
                return said
        return label
    if event_kind == "nuke_dropped":
        # #818: the mod names the dropper (tag), the state (detail, state) and its owner and
        # controller; the old line's detail was the word "nuke".
        from .. import nuclear

        drop = nuclear.from_fields({**(fields or {}), "kind": nuclear.KIND, "detail": detail})
        if drop is not None:
            return nuclear.text(drop, "", short=True)
    if event_kind in ("state_control", "core_state_lost"):
        tag, other = (fields or {}).get("tag", "").strip(), (fields or {}).get("other", "").strip()
        lost = " (one of your own cores)" if event_kind == "core_state_lost" else ""
        return f"{detail}: {tag} took control from {other}{lost}"
    if event_kind == "telemetry_cadence":
        return f"telemetry cadence: every {detail} in-game hours"
    if event_kind == "directive_target_selected":
        return f"target selected: {detail}"
    if event_kind == "directive_raised":
        return f"directive raised: {detail}"
    if event_kind == "theater_posture":
        return f"theater posture: {detail}"
    return detail


def engine_date(line: str) -> str | None:
    """The in-game date from a log line's own prefix, if it has one.

    Worth preferring over anything the mod prints: the engine stamps it on every
    line, so it cannot be broken by a script token that did not expand.
    """
    match = ENGINE_DATE.match(line.strip())
    return parse_date(match.group("date")) if match else None


def engine_hour(line: str) -> int | None:
    """The in-game hour (0-23) from a log line's own prefix: with the telemetry cadence below
    a day, several state lines share a date and only this tells them apart."""
    match = ENGINE_DATE.match(line.strip())
    return int(match.group("hour")) if match else None


@functools.lru_cache(maxsize=8192)
def _stamp_date(raw: str) -> str | None:
    """:func:`parse_date` of a stamp's date, once per text: a day's lines all carry the same one,
    and a session's log has two hundred thousand lines (#991)."""
    return parse_date(raw)


def _stamp(line: str) -> tuple[str | None, str | None]:
    """A line's own date and hour, as :func:`engine_date` and ``str(engine_hour(line))`` give
    them, from one match of its prefix (#991)."""
    match = ENGINE_DATE.match(line.strip())
    if not match:
        return None, None
    return _stamp_date(match.group("date")), str(int(match.group("hour")))


def _lines(data: bytes) -> list[str]:
    r"""The lines of ``data`` (whole lines: it ends with a line break), each without its break, as
    a text file opened with ``errors="replace"`` and universal newlines reads them: ``\r\n`` and
    a lone ``\r`` end a line as ``\n`` does, and nothing else does (#991)."""
    lines = data.decode("utf-8", errors="replace").replace("\r\n", "\n").replace("\r", "\n").split("\n")
    lines.pop()                  # after the last line break: nothing
    return lines


def parse_line(line: str) -> tuple[str, dict[str, str]] | None:
    """One ``LLMB|`` line -> (kind, fields). ``None`` if it is not ours."""
    match = LINE.search(line)
    if not match:
        return None
    if int(match.group("version")) != SCHEMA_VERSION:
        raise ValueError(
            f"LLM Bridge schema v{match.group('version')} but this harness speaks "
            f"v{SCHEMA_VERSION}. Update the mod or the harness -- do not run mismatched."
        )
    fields: dict[str, str] = {}
    for chunk in match.group("fields").split("|"):
        key, _, value = chunk.partition("=")
        if _:
            fields[key.strip()] = value.strip()
    return match.group("kind"), fields


#: A war with an enemy that has fewer divisions than this and no border is reported as notable,
#: not critical (it does not wake the planner by itself).
MINOR_ENEMY_DIVISIONS = 10

def _drop_after(seen: dict, day: str) -> bool:
    """Forget the readings of ``seen`` dated after ``day``; True when there were any.

    A state line older than one already read means an earlier save was loaded in the same game
    process (the log is not replaced): the later days are a future that no longer happened. Kept,
    they stayed the trend's newest day, and a country whose manpower was rising after the load
    was told it was falling at the abandoned timeline's rate (#705). ISO dates compare as text."""
    gone = [d for d in seen if d > day]
    for d in gone:
        del seen[d]
    return bool(gone)


def _border(fields: dict[str, str]):
    from ..micro.foe_sight import border_fields

    return border_fields(fields)


def _seen(tag: str, rows: list[StateForces], date, enemies=None) -> list[StateForces]:
    """#840/#1150: the enemy counts a player sees. The mod counts a whole state; every row is cut
    by micro/foe_sight.fog_count: exact only for a state in full sight, else the newest fresh
    save read's enemies next to our lines, else the intel ledger's range for the controller,
    else presence only. Every reader of ``foe`` gets the cut value, not the mod's."""
    from ..micro import foe_sight

    if enemies:
        foe_sight.note_enemies(tag, enemies)
    for row in rows:
        got = foe_sight.live(tag, date, row.state, row.controller, row.foe, cont=row.cont,
                             enemies=enemies, border=row.foe_border)
        row.foe, row.foe_basis, row.foe_shown = got.count, got.basis, got.shown
        row.foe_weak = min(row.foe_weak, row.foe) if got.basis in ("exact", "seen") else 0
        # #1150: the contact weak count is the mod's whole-state one; only where the count itself
        # is exact or seen is it kept
    return rows


class LogTailAdapter(GameAdapter):
    """Follows game.log and rebuilds GameState from the mod's telemetry."""

    supported_actions = frozenset()

    def __init__(
        self,
        log_path: Path | None = None,
        country: str | None = None,
        poll_seconds: float = 0.5,
    ):
        self.log_path = find_log(log_path)
        self.poll_seconds = poll_seconds
        self.country = country
        self._offset = 0
        #: The file the offset belongs to: (device, inode) and its first bytes.
        #: Both, because a deleted and recreated file can get the same inode.
        self._identity: tuple[int, int] | None = None
        self._head = b""
        # The log reader sees the game a tick at a time, counting from zero. None
        # means 'sees it whole' to verification, which then rejected a change the
        # paused game had not ticked to show yet (seen live on a fresh load).
        self._state = GameState(unknown_fields=list(NOT_EMITTED), telemetry_ticks=0)
        #: Political power by date from the state lines, for the net trend (PP_TREND_DAYS).
        self._pp_seen: dict[str, float] = {}
        self._pp_spends: list[tuple[str, int]] = []
        self._once_seen: set[tuple[str, str, str]] = set()
        self._trend_seen: dict[str, dict[str, float]] = {}
        self._pending: list[GameEvent] = []
        self._seen_any = False
        #: State lines read so far: the campaign start waits for one newer than its request, since
        #: the log can still hold the previous game's lines after a save was loaded (11-28).
        self.state_lines = 0
        #: Tags other than the kept one whose state line read ai=0, with the date last seen: a human
        #: country the reader does not keep. A hint that the player switched country (a civil war
        #: side, a mod's tag switch), confirmed by a save's player= (campaign/switch.py).
        self.human_tags: dict[str, str] = {}
        #: tag -> last counter values seen, for completion events.
        self._counters: dict[str, dict[str, int]] = {}
        #: tag -> the tick being read / the last tick that was complete. A tick
        #: is a state line plus the focus/research probe lines after it; it is
        #: complete once the next state line for the same tag arrives.
        self._ticks: dict[str, dict] = {}
        self._closed: dict[str, dict] = {}
        self._research_event: dict[str, GameEvent] = {}
        #: War declarations an ``evt`` line has announced that no ``war`` line has
        #: confirmed yet, and the first date each enemy was seen at war.
        self._declared = 0
        self._war_since: dict[str, str | None] = {}
        self._seen_baseline = False
        #: enemy -> the date the mod announced a war the lines have not shown yet.
        self._announced: dict[str, str] = {}
        #: tag -> the ``div`` lines of the front picture being read (see _front).
        self._front_lines: dict[str, list[StateForces]] = {}

    def info(self) -> AdapterInfo:
        return AdapterInfo(
            name="logtail",
            readable=True,
            writable=False,
            clock_control=False,
            notes=(
                f"log={self.log_path or 'not found'}; requires the LLM Bridge mod "
                f"(schema v{SCHEMA_VERSION})"
            ),
        )

    # --- reading -------------------------------------------------------------

    def poll(self) -> int:
        """Consume whatever has been appended since the last poll.

        Returns the number of telemetry lines applied. A truncated log (size
        shrank) or a replaced one (a new file, as a game restart writes) is a
        new session: it is read from the start, and nothing the old session
        reported carries over. A last line
        the game has not finished writing is left for the next poll: read early,
        ``mp=214000`` is ``mp=21`` and ``kind=12`` is ``kind=1``, a war.

        The appended bytes are read in blocks and cut into lines here (#991): a text file's
        ``tell()`` before every ``readline()`` decoded its chunk again for each line, and with
        the stamp matched twice and its date parsed for every line a reader's first poll of a
        session's log (18.7 MB, 200,000 lines) took 7 to 10 s of CPU where it takes 2 to 3 s
        now. The lines, the order and the offset (a byte count, as before) are the same.
        """
        if not self.log_path or not self.log_path.exists():
            raise FileNotFoundError(
                "No game.log found. Set HOI4_LOG_PATH, and check the LLM Bridge mod is enabled."
            )
        stat = self.log_path.stat()
        identity = (stat.st_dev, stat.st_ino)
        with self.log_path.open("rb") as raw:
            head = raw.read(HEAD_BYTES)
        replaced = self._identity not in (None, identity) or (
            self._head and not head.startswith(self._head)
        )
        if stat.st_size < self._offset or replaced:
            # Size alone misses a new log that has already grown past the old
            # offset before this poll: it would be read from the middle.
            self._offset = 0
            self._state = GameState(unknown_fields=list(NOT_EMITTED), telemetry_ticks=0)
            self._pp_seen = {}
            self._pp_spends = []
            self._trend_seen = {}
            self._pending = []
            self._counters = {}
            self._ticks, self._closed, self._research_event = {}, {}, {}
            self._declared, self._war_since, self._seen_baseline = 0, {}, False
            self._announced = {}
            self._front_lines = {}
        self._identity = identity
        self._head = head
        applied = 0
        taken = 0                # bytes of whole lines read in this poll
        with self.log_path.open("rb") as handle:
            handle.seek(self._offset)
            rest = b""
            while True:
                block = handle.read(BLOCK_BYTES)
                data = rest + block if rest else block
                if block:
                    # More may follow: cut after the last \n, so no \r\n is cut in two.
                    cut = data.rfind(b"\n") + 1
                else:
                    # The end of the file: what follows the last line break is a line the game
                    # has not finished, and stays unread. A \r ends a line too, as it did with
                    # universal newlines, also as the file's last byte.
                    cut = max(data.rfind(b"\n"), data.rfind(b"\r")) + 1
                for line in _lines(data[:cut]):
                    if PREFIX not in line:
                        continue
                    parsed = parse_line(line)
                    if parsed:
                        kind, fields = parsed
                        stamped, hour = _stamp(line)
                        if stamped:
                            fields.setdefault("_engine_date", stamped)
                            fields.setdefault("_engine_hour", hour)
                        self._apply(kind, fields)
                        applied += 1
                taken += cut
                rest = data[cut:]
                if not block:
                    break
        # Moved only once every line was applied: a line that raises (a mod of another schema)
        # leaves the offset where it was, as before.
        self._offset += taken
        return applied

    def _concerns_player(self, kind: str, fields: dict[str, str]) -> bool:
        """Whether a line is about the country this reader keeps to.

        A state line is the country's own. An event line names the scope the
        on_action ran in (``tag``) and, where there is one, the other side
        (``other``): a war is logged in the declarer's scope, so a war declared
        *on* the player only matches through ``other``.
        """
        tags = [fields.get("tag")]
        if kind == "evt":
            code = fields.get("kind", "").strip()
            if code in WORLD_CODES or (code == CAPITULATION_CODE and not fields.get("other")):
                # A capitulation comes with no ``other`` (12-18: POL, HOL, BEL, LUX, FRA and NOR
                # all fell unseen, #371); the mod logs only one that touches a harness country.
                # The mod already kept these to wars that touch the player, or to rare map
                # changes anywhere (#234 item 4): "ENG entered the war against CZE" while CZE
                # fights the player names neither side as the player.
                return True
            tags.append(fields.get("other"))
        tags = [t.strip().upper() for t in tags if t]
        return not tags or self.country.upper() in tags

    def _apply(self, kind: str, fields: dict[str, str]) -> None:
        if kind in LIVE_MAP_KINDS:
            return      # the world map's lines (live_front.py reads them); nothing of this country
        state = self._state
        if self.country and not self._concerns_player(kind, fields):
            if kind == "state" and fields.get("ai", "").strip() == "0" and fields.get("tag"):
                when = fields.get("_engine_date") or parse_date(fields.get("date", "")) or ""
                self.human_tags[fields["tag"].strip().upper()] = when
            return

        if kind in {"state", "boot"}:
            self._seen_any = True
            self.state_lines += 1
            if "tag" in fields:
                state.country = fields["tag"]
            iso = fields.get("_engine_date") or parse_date(
                fields.get("date", "") or fields.get("start", "")
            )
            if iso:
                if state.capitulations and state.date and _days(iso, state.date) > 1:
                    # A save from an earlier day was loaded: a capitulation after it is another
                    # timeline's (#371). The log's own jitter is at most a day.
                    state.capitulations = {t: d for t, d in state.capitulations.items() if d <= iso}
                state.date = iso
                # The hour belongs to the date it came with; a date from the printed token
                # has none, and a stale hour beside a new date would mislead.
                state.hour = (int(fields["_engine_hour"]) if fields.get("_engine_date")
                              and fields.get("_engine_hour", "").isdigit() else None)
            for key, (attribute, convert) in FIELDS.items():
                if key in fields:
                    try:
                        setattr(state, attribute, convert(fields[key]))
                    except ValueError:
                        # A token the game did not expand prints literally. Treat
                        # it as missing, never as zero.
                        if attribute not in state.unknown_fields:
                            state.unknown_fields.append(attribute)
                        continue
                    if attribute in state.unknown_fields:
                        state.unknown_fields.remove(attribute)
            if kind == "state":
                _manpower(state, fields)
            if kind == "state":
                # The rest of the top bar (fuel capacity and change, command power, casualties,
                # idle factories, tension, shortfalls, experience): topbar_alerts.py, #831.
                state.raw["topbar"] = topbar_alerts.update(state.raw.get("topbar"), fields,
                                                           state.date)
                self._pp_trend(state)
                self._trends(state)
                if fields.get("ai") in ("0", "1"):
                    state.ai_controlled = fields["ai"] == "1"
                self._split_trade(fields)
                self._derive_completions(fields)
                self._open_tick(fields)
        elif kind in country_watch.KINDS:
            # Energy, convoy and mine danger, trains, invasions landing (#935): the brief's readings.
            country_watch.feed_state(state.raw, kind, fields, self.country or state.country or "",
                                     state.date or "")
        elif kind in {"focus", "research"}:
            self._probe(kind, fields)
        elif kind == "fprog":
            # how far the running focus is, to the nearest 5% (focus_stall.py's daily line, G10)
            try:
                step = int(float(fields.get("p", "")))
            except ValueError:
                return                                     # a token the game did not expand
            state.raw["focus_progress"] = {"id": fields.get("id", "").strip(), "percent": step,
                                           "date": fields.get("_engine_date") or state.date or ""}
        elif kind == "bop":
            self._balance(fields)
        elif kind == "intel":
            self._intel(fields)
        elif kind == "war":
            self._war_line(fields)
        elif kind in {"div", "divend"}:
            self._front(kind, fields)
        elif kind == "camp":
            self._campaign(fields)
        elif kind in observe_lines.KINDS:
            if state.observed is None:
                state.observed = ModObserved()
            observe_lines.apply(state.observed, kind, fields, fields.get("_engine_date") or state.date)
        elif kind == "evt":
            code = fields.get("kind", "")
            event_kind, severity = EVENT_CODES.get(code, (code or "unknown", "info"))
            if event_kind == "war_declared":
                self._announce_war(fields)
            if event_kind == "capitulation" and fields.get("tag", "").strip():
                fell = fields["tag"].strip().upper()
                state.capitulations.setdefault(fell, fields.get("_engine_date") or state.date)
            if event_kind in POSTURE_EVENTS or event_kind == "directives_cleared":
                state.posture = POSTURE_EVENTS.get(event_kind)
                if "posture" in state.unknown_fields:
                    state.unknown_fields.remove("posture")
            if event_kind == "theater_posture":
                posture, _, tag = fields.get("detail", "").strip().partition(" ")
                if posture and tag:
                    state.theater_postures[tag.strip().upper()] = posture
                    if "theater_postures" in state.unknown_fields:
                        state.unknown_fields.remove("theater_postures")
            if event_kind == "directives_cleared":
                state.theater_postures = {}
                if "theater_postures" in state.unknown_fields:
                    state.unknown_fields.remove("theater_postures")
            if event_kind == "directives_cleared":
                # Standing down clears every directive: from here on the list is
                # complete, not just what has been seen.
                state.ai_directives = []
                if "ai_directives" in state.unknown_fields:
                    state.unknown_fields.remove("ai_directives")
            elif event_kind == "directive_raised":
                # Each raise logs "<directive> <TAG>" as a literal. Directives
                # raised before the harness started reading are not in this list
                # until a stand-down resets it; a raise it did see always is.
                entry = fields.get("detail", "").strip()
                if entry and entry not in state.ai_directives:
                    state.ai_directives.append(entry)
                if "ai_directives" in state.unknown_fields:
                    state.unknown_fields.remove("ai_directives")
            if event_kind in ONCE_PER_PAIR:
                pair = (event_kind, fields.get("tag", ""), fields.get("other", ""))
                if pair in self._once_seen:
                    return
                self._once_seen.add(pair)
            self._pending.append(
                GameEvent(
                    kind=event_kind,
                    text=_event_text(event_kind, fields.get("detail", ""), fields),
                    severity=severity,
                    # The line's own day: the kept country's clock stops when its lines do,
                    # and a war of 05-15 was filed under 05-02 (12-17 review).
                    date=fields.get("_engine_date") or state.date,
                )
            )

    def _campaign(self, fields: dict[str, str]) -> None:
        """The weekly ``camp`` line: the conquest numbers, as of the line's day."""
        def flag(key: str) -> bool | None:
            return {"1": True, "0": False}.get(fields.get(key, "").strip())

        self._state.campaign = CampaignStats(
            date=fields.get("_engine_date") or self._state.date,
            owned_states=_int(fields.get("ostates")), controlled_states=_int(fields.get("cstates")),
            divisions=_int(fields.get("divs")), enemies=_int(fields.get("enemies")),
            capitulated=_int(fields.get("capit")), in_faction=flag("infac"),
            faction_leader=flag("leader"), faction_members=_int(fields.get("fmem")),
            countries_existing=_int(fields.get("exist")),
            countries_independent=_int(fields.get("indep")), world_states=_int(fields.get("wstates")))

    def _front(self, kind: str, fields: dict[str, str]) -> None:
        """The front picture: ``div`` lines (one per state holding a division),
        then a ``divend`` that says how many there were.

        The picture replaces the last one only when its closing line arrives
        and the count matches, so a poll that lands mid-run, or a run the game
        was killed in the middle of, never shows half a front. A ``divend``
        with n=0 is a real answer: nothing is in contact (or no war).
        """
        tag = fields.get("tag", "").strip().upper()
        lines = self._front_lines.setdefault(tag, [])
        if kind == "div":
            try:
                lines.append(StateForces(
                    state=int(fields["state"]), controller=fields.get("ctl", "").strip().upper() or None,
                    own=int(fields["own"]), own_weak=int(fields.get("own_weak", 0)),
                    foe=int(fields["foe"]), foe_weak=int(fields.get("foe_weak", 0)),
                    cont=_int(fields.get("cont")), foe_border=_border(fields)))
            except (KeyError, ValueError):
                pass          # a token that did not expand: leave the line out, the count will not match
            return
        try:
            expected = int(fields["n"])
        except (KeyError, ValueError):
            lines.clear()
            return
        picture = lines[-expected:] if expected else []
        complete = len(lines) >= expected
        lines.clear()
        if not complete:
            return
        enemies = {w.against for w in self._state.wars or [] if w.against} or None
        self._state.state_forces = sorted(_seen(tag, picture, fields.get("_engine_date")
                                                or self._state.date, enemies), key=lambda f: f.state)
        self._state.state_forces_date = fields.get("_engine_date") or self._state.date
        # A complete run is a real answer, n=0 included: the front is known from here on.
        if "fronts" in self._state.unknown_fields:
            self._state.unknown_fields.remove("fronts")

    def _open_tick(self, fields: dict[str, str]) -> None:
        """A state line starts a tick: the probe lines after it say what is running.

        The previous tick for this country is complete now, so it is compared
        with the one before it. A day with no ``focus`` line means no focus is
        running; waiting for the next state line is what makes that safe, since
        a poll can land between a state line and the probe lines behind it.
        """
        tag = fields.get("tag", "").strip().upper()
        done = self._ticks.get(tag)
        if done is not None:
            self._close_tick(tag, done)
        # The brief keeps showing the last complete day until this one closes.
        # Clearing here would report "no focus" between a state line and the
        # probe lines behind it -- and that wakes the planner for nothing.
        try:
            slots = int(fields["rslots"])
        except (KeyError, ValueError):
            slots = None          # an older mod: busy slots only, an idle one cannot be seen
        self._ticks[tag] = {"date": fields.get("_engine_date"), "focus": set(), "research": set(),
                            "war": {}, "rslots": slots, "bop": {}}

    def _probe(self, kind: str, fields: dict[str, str]) -> None:
        tag = fields.get("tag", "").strip().upper()
        ident = fields.get("id", "").strip()
        tick = self._ticks.get(tag)
        if tick is None or not ident:
            return
        stamp = fields.get("_engine_date")
        if stamp and tick["date"] and stamp != tick["date"]:
            return        # another day's tick; lines for two days can interleave
        state = self._state
        tick[kind].add(ident)
        # A probe line is positive evidence, so it shows at once; only absence
        # waits for the day to close.
        if kind == "focus":
            state.national_focus = ident
        elif ident not in [slot.technology for slot in state.research]:
            state.research.append(ResearchSlot(index=len(state.research), technology=ident))
        if ("national_focus" if kind == "focus" else "research") in state.unknown_fields:
            state.unknown_fields.remove("national_focus" if kind == "focus" else "research")

    def _pp_trend(self, state: GameState) -> None:
        """Net political power a day over up to PP_TREND_DAYS of state lines."""
        if not state.date or state.political_power is None or "political_power" in state.unknown_fields:
            return
        pp = float(state.political_power)
        if _drop_after(self._pp_seen, state.date):
            self._pp_spends = [(day, spent) for day, spent in self._pp_spends if day <= state.date]
        last = max(self._pp_seen) if self._pp_seen else None
        if last is not None and last < state.date and self._pp_seen[last] - pp >= PP_SPEND_MIN:
            # A day's drop this large is a purchase (a law, an advisor, a decision), not upkeep.
            # Live 11-29 run c had 28 of them (180 -> 33 on 1937-05-05) and the brief folded them
            # into "net +1.0/day"; the model guessed at "decisions we can't see" (#234 item 2).
            self._pp_spends.append((state.date, round(self._pp_seen[last] - pp)))
        self._pp_seen[state.date] = pp
        self._pp_spends = self._pp_spends[-PP_SPENDS_KEPT:]
        state.pp_spends = list(self._pp_spends)
        dates = sorted(self._pp_seen)[-(PP_TREND_DAYS + 1):]
        self._pp_seen = {d: self._pp_seen[d] for d in dates}
        try:
            days = game_calendar.days_between(dates[0], dates[-1])
        except ValueError:
            return
        if days >= 3:
            state.pp_per_day = (self._pp_seen[dates[-1]] - self._pp_seen[dates[0]]) / days
            state.pp_trend_days = days

    def _trends(self, state: GameState) -> None:
        """Change a month of manpower and own surrender progress over up to TREND_DAYS."""
        if not state.date:
            return
        longest = 0
        for name in TREND_FIELDS:
            value = getattr(state, name, None)
            if value is None or name in state.unknown_fields:
                continue
            seen = self._trend_seen.setdefault(name, {})
            _drop_after(seen, state.date)
            seen[state.date] = float(value)
            dates = sorted(seen)
            try:
                newest = game_calendar.day_number(dates[-1])
                kept = [d for d in dates if newest - game_calendar.day_number(d) <= TREND_DAYS]
            except ValueError:
                continue
            self._trend_seen[name] = {d: seen[d] for d in kept}
            days = newest - game_calendar.day_number(kept[0])
            if days >= 14:
                state.trends[name] = (seen[kept[-1]] - seen[kept[0]]) / days * 30
                longest = max(longest, days)
            else:
                state.trends.pop(name, None)      # too short again after a load (#705)
            if name == "manpower":
                recent = [d for d in kept if newest - game_calendar.day_number(d) <= RECENT_TREND_DAYS]
                span = newest - game_calendar.day_number(recent[0])
                if span >= 14 and span < days:
                    state.trends["manpower_recent"] = (seen[recent[-1]] - seen[recent[0]]) / span * 30
                    state.trends["manpower_recent_days"] = span
                else:
                    state.trends.pop("manpower_recent", None)
                    state.trends.pop("manpower_recent_days", None)
        if longest:
            state.trend_days = longest            # of this line's windows, not the longest ever

    def _intel(self, fields: dict[str, str]) -> None:
        """``intel|tag|of|civ|army|navy|air``: the country's intel against ``of``, x100. A value
        the game did not expand is left out, never read as zero."""
        other = fields.get("of", "").strip().upper()
        if not other:
            return
        values = {}
        for key, name in (("civ", "civilian"), ("army", "army"), ("navy", "navy"), ("air", "air")):
            try:
                values[name] = max(0.0, min(1.0, float(fields[key]) / 100))
            except (KeyError, ValueError):
                continue
        if values:
            self._state.intel = {**self._state.intel, other: values}

    def _balance(self, fields: dict[str, str]) -> None:
        """A balance of power bar on one day: ``bop|tag|id|value|weekly``, both x100.

        Like a probe line it belongs to the tick open for that country; a bar that
        stops logging leaves the state when the day closes without it."""
        tag = fields.get("tag", "").strip().upper()
        ident = fields.get("id", "").strip()
        tick = self._ticks.get(tag)
        if tick is None or not ident:
            return
        stamp = fields.get("_engine_date")
        if stamp and tick["date"] and stamp != tick["date"]:
            return
        try:
            value = float(fields["value"]) / 100
        except (KeyError, ValueError):
            return                 # an unexpanded token is missing, never zero
        try:
            weekly: float | None = float(fields["weekly"]) / 100
        except (KeyError, ValueError):
            weekly = None
        tick.setdefault("bop", {})[ident] = PowerBalance(ident, value, weekly)
        current = [b for b in self._state.power_balances if b.id != ident]
        self._state.power_balances = sorted(current + [PowerBalance(ident, value, weekly)],
                                            key=lambda b: b.id)

    def _war_line(self, fields: dict[str, str]) -> None:
        """One enemy of the player on one day: ``war|tag|enemy|divs|border|surr``.

        Like a probe line it belongs to the tick open for that country, and only
        a complete tick says who is *not* an enemy any more.
        """
        tag = fields.get("tag", "").strip().upper()
        enemy = fields.get("enemy", "").strip().upper()
        tick = self._ticks.get(tag)
        if tick is None or not enemy:
            return
        stamp = fields.get("_engine_date")
        if stamp and tick["date"] and stamp != tick["date"]:
            return
        tick["war"][enemy] = fields
        if enemy not in self._war_since:
            # First sight of this enemy. Before any complete day it is part of the
            # baseline, not news; after one, the mod's own declaration (if it came)
            # has already said so and a war line alone is the report.
            self._war_since[enemy] = tick["date"] if self._seen_baseline else None
            if self._seen_baseline:
                if self._declared > 0:
                    self._declared -= 1
                else:
                    # A small enemy far away (no border, under 10 divisions) is news, not an
                    # emergency: 11-28 Liberia joining the war against Germany woke the planner
                    # as a critical event. An unread border stays critical. The size is what
                    # the player's intel ledger shows (fog.show), never the mod's exact count
                    # (fog audit row 10). Only a range wholly under 10 is small: a size shown
                    # as ??? (no reading, or before the first save) or a range reaching 10
                    # stays critical, since a big far enemy downgraded is the worse mistake.
                    from .. import fog

                    found = self._war(enemy, fields)
                    shown = (fog.show("divisions", found.enemy_divisions, enemy,
                                      fog.intel_for(self._state.country).get(enemy),
                                      fog.seed_date(self._state.country, self._state.date))
                             if found.enemy_divisions is not None else fog.HIDDEN)
                    numbers = [int(x) for x in re.findall(r"\d+", fog.untag(shown))]
                    minor = (found.borders is False and bool(numbers)
                             and numbers[-1] < MINOR_ENEMY_DIVISIONS)
                    self._pending.append(GameEvent(
                        kind="war_declared", text=f"at war with {enemy}"
                        + (f" (no border, divisions {shown} by your intel)" if minor else ""),
                        severity="notable" if minor else "critical", date=self._state.date))
        # Positive evidence shows at once, like a probe line; only a complete day
        # without the enemy takes it off the list.
        if not any(w.against == enemy for w in self._state.wars):
            self._state.wars = [*self._state.wars, self._war(enemy, fields)]

    def _announce_war(self, fields: dict[str, str]) -> None:
        """The mod's ``war_declared`` event: the player's war, said at the moment it
        starts, a day before the ``war`` lines can. It puts the enemy on the list
        now (with nothing known about it yet) so the brief the planner is woken
        with already says who the war is against."""
        player = (self.country or "").upper()
        tag, other = fields.get("tag", "").strip().upper(), fields.get("other", "").strip().upper()
        enemy = other if tag == player else tag
        if not enemy or not player or enemy == player or enemy in self._war_since:
            if not enemy or not player:
                self._declared += 1
            return
        since = fields.get("_engine_date") or self._state.date
        self._war_since[enemy] = self._announced[enemy] = since
        self._state.wars = [*self._state.wars, War(against=enemy, since=since)]

    @staticmethod
    def _war(enemy: str, fields: dict[str, str], since: str | None = None) -> War:
        return War(
            against=enemy, since=since,
            enemy_divisions=_int(fields.get("divs")),
            borders={"1": True, "0": False}.get(fields.get("border", "").strip()),
            surrender_progress=_percent(fields.get("surr")))

    def _close_tick(self, tag: str, tick: dict) -> None:
        last = self._closed.get(tag)
        self._closed[tag] = tick
        self._state.telemetry_ticks = (self._state.telemetry_ticks or 0) + 1
        self._show_tick(tick)
        date_ = self._state.date
        self._war_events(last, tick, date_)
        if last is None:
            return
        for focus in sorted(last["focus"] - tick["focus"]):
            self._pending.append(GameEvent(
                kind="focus_complete", text=f"focus complete: {focus}",
                severity="notable", date=date_))
        gone = sorted(last["research"] - tick["research"])
        if not gone:
            return
        names = ", ".join(gone)
        event = self._research_event.pop(tag, None)
        if event is not None and any(e is event for e in self._pending):
            # The techs counter already reported this one, a day ahead and
            # without a name; say which it was rather than report it twice.
            event.text += f": {names}"
        elif tag not in self._counters or "techs" not in self._counters[tag]:
            self._pending.append(GameEvent(
                kind="research_done", text=f"research complete: {names}",
                severity="notable", date=date_))

    def _show_tick(self, tick: dict) -> None:
        """Make a complete day's probe lines the state: what ran that day, and nothing else."""
        state = self._state
        state.national_focus = min(tick["focus"]) if tick["focus"] else None
        state.research = [ResearchSlot(index=i, technology=t) for i, t in enumerate(sorted(tick["research"]))]
        # The state line's research slot count (``rslots``) is what makes an idle slot visible:
        # the probe lines name only the busy ones.
        for index in range(len(state.research), tick.get("rslots") or 0):
            state.research.append(ResearchSlot(index=index, technology=None))
        wars = [self._war(enemy, fields, self._war_since.get(enemy))
                for enemy, fields in sorted(tick["war"].items())]
        # A war the mod announced is on the list from the announcement; the day
        # that closes now may be from before it, so it only comes off once a day
        # from the announcement on has closed without a line for it.
        for w in state.wars:
            if w.against in tick["war"]:
                self._announced.pop(w.against, None)
            elif tick["date"] is None or tick["date"] <= self._announced.get(w.against, ""):
                wars.append(w)
            else:
                self._announced.pop(w.against, None)
        for gone in set(self._war_since) - {w.against for w in wars}:
            del self._war_since[gone]
        self._seen_baseline = True
        state.wars = wars
        state.power_balances = sorted(tick.get("bop", {}).values(), key=lambda b: b.id)
        for name in ("national_focus", "research", "wars"):
            if name in state.unknown_fields:
                state.unknown_fields.remove(name)

    def _war_events(self, last: dict | None, tick: dict, date_: str) -> None:
        """A war that went away between two complete days (a new one is reported
        the moment its first line, or the mod's event, arrives).

        The first day read is a baseline: a war that was already on when the
        harness started is not news, and neither is one that ended before it did.
        """
        if last is None:
            return
        for enemy in sorted(set(last["war"]) - set(tick["war"])):
            self._pending.append(GameEvent(
                kind="war_ended", text=f"war with {enemy} is over", severity="notable", date=date_))

    def _split_trade(self, fields: dict[str, str]) -> None:
        """Separate owned civilian factories from ones on loan through trade.

        The game's civilian count includes trade (seen live: 20, of which 9
        owned and 11 from trade). ``owned`` is ``num_of_controlled_factories``
        -- measured live, it matches the top bar's own count, while
        ``num_of_factories`` includes trade despite its documentation. What it
        leaves after military factories and dockyards is the owned civilian
        count. A split that does not add up is not used.
        """
        state = self._state
        try:
            owned = int(fields["owned"])
            civ, mil, doc = int(fields["civ"]), int(fields["mil"]), int(fields["doc"])
        except (KeyError, ValueError):
            state.trade_civilian_factories = None
            return
        owned_civ = owned - mil - doc
        if 0 <= owned_civ <= civ:
            state.civilian_factories = owned_civ
            state.trade_civilian_factories = civ - owned_civ
        else:
            state.trade_civilian_factories = None

    def _derive_completions(self, fields: dict[str, str]) -> None:
        """Turn a rise in a completion counter into the event the game never fires.

        Compared against the previous state line of the same country. The first
        line only sets the baseline, and a counter that fell (a new game in the
        same log) resets it rather than reporting anything. Focus completion
        has no counter: 1.19.5.0 exposes no variable for it.
        """
        now: dict[str, int] = {}
        for key in COUNTERS:
            try:
                now[key] = int(fields[key])
            except (KeyError, ValueError):
                continue
        tag = fields.get("tag", "").strip().upper()
        before = self._counters.get(tag)
        self._counters[tag] = {**(before or {}), **now}
        if before is None:
            return
        date_ = self._state.date

        def rise(key: str) -> int:
            return now[key] - before[key] if key in now and key in before else 0

        if rise("techs") > 0:
            n = rise("techs")
            event = GameEvent(
                kind="research_done",
                text=f"research complete: {n} new technolog{'y' if n == 1 else 'ies'} "
                     f"({now['techs']} researched)",
                severity="notable", date=date_)
            self._pending.append(event)
            self._research_event[tag] = event
        built = [f"+{rise(k)} {COUNTERS[k]}" for k in CONSTRUCTION_COUNTERS if rise(k) > 0]
        if built:
            self._pending.append(GameEvent(
                kind="construction_complete", text="construction complete: " + ", ".join(built),
                severity="notable", date=date_))

    def read_state(self) -> GameState:
        """The state now, with every event the loop has not acknowledged yet.

        Reading never drains the queue. It used to, and the clock wait polls
        through this read: the poll that saw a war declaration ended the wait
        early and took the event with it, so the loop's next read found nothing
        and the planner was never woken for the war (#62). Events now leave
        only through ``acknowledge_events``.
        """
        self.poll()
        if not self._seen_any:
            raise RuntimeError(
                "game.log has no LLM Bridge telemetry. Enable the mod, or use "
                "the 'Emit telemetry now' decision to force a line."
            )
        self._state.events = list(self._pending)
        return self._state

    def peek_state(self) -> GameState:
        """Same as ``read_state``, which no longer drains anything.

        Kept for callers that ask for a non-draining read by name, such as the
        input driver's verification polling.
        """
        return self.read_state()

    def acknowledge_events(self, events: Iterable[GameEvent]) -> None:
        """Drop exactly these events, matched by identity.

        By identity, not by value: two directive raises on the same day can be
        equal field for field, and acknowledging one must not drop the other.
        Whatever arrived after the read that returned ``events`` stays queued.
        """
        answered = {id(event) for event in events}
        self._pending = [event for event in self._pending if id(event) not in answered]

    def apply(self, call: ActionCall) -> ActionResult:
        return self.unsupported(call)

    def advance(self, days: int) -> GameState:
        """Watch the clock until the date has moved, or something critical lands.

        This adapter never touches the clock -- it has no write channel and, in
        co-op, no business taking it. The game runs at whatever speed the player
        or the writer set.
        """
        return wait_for_days(self.read_state, days, self.poll_seconds)


def _days(earlier: str, later: str) -> int:
    """Days from ``earlier`` to ``later`` (ISO dates); 0 when either does not parse."""
    try:
        return game_calendar.days_between(earlier[:10], later[:10])
    except ValueError:
        return 0
