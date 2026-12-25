"""Running a campaign: the setup the game needs, the loop, and the log a person reads.

``run_campaign`` is what ``hoi4-harness play --campaign`` calls. Around the ordinary
agent loop it adds exactly what an unattended run of a game the harness does not own
needs:

* the **start**: mark the player's country for the mod (``llmb_harness``), hand it to the
  game's AI with the console's ``human_ai``, and prove from the log that the AI took it
  (the state line's ``ai=``). ``human_ai`` is a *toggle*, so it is sent only when the log
  says the AI is not running the country yet: a resumed run finds it on and leaves it;
* a **supervisor** that looks at every turn (the game process, the AI flag, the war
  events), writes the time series and the ``campaign.log`` line, and takes a recovery
  ``savegame`` every N in-game months;
* the **stops**: the end date, a spent budget, a dead or silent game, a window that never
  comes back. Each ends the run with a reason, the game left paused and resumable.

None of it presses a key that is not the console key, the console's own text, or the
space bar the clock already used; nothing here presses Escape.
"""

from __future__ import annotations

import json
import re
import time
import traceback
from collections.abc import Callable
from datetime import date
from pathlib import Path

from .. import cadence
from ..adapters.base import GameLost
from ..adapters.clock import days_between
from ..adapters.savegame import read_game_rule, read_historical_ai
from ..agent.llm.base import LLMClient
from ..agent.loop import AgentLoop, RunReport, Supervisor
from ..agent.memory import Memory
from ..agent.policy import own_capitulation, player_tag
from ..config import HarnessConfig
from ..env import HOI4Env
from ..keepawake import keep_awake_for
from ..observation.render import unnamed_enemies
from ..types import GameState
from .inbox import GuidanceBoard
from .progress import ProgressTracker
from .saves import SaveTracker

CAMPAIGN_LOG = "campaign.log"
STATE_FILE = "campaign_state.json"
#: How many times the log is read for the ``ai=`` flip, and the pause between reads.
VERIFY_TRIES = 6
VERIFY_SECONDS = 2.0
_PARA = "\n\n"


class CampaignStartError(RuntimeError):
    """The campaign could not be set up: the game is not in the state it needs."""


class CampaignLog:
    """``campaign.log``: one human-readable line per turn, and the notes between them.

    Appended to and flushed on every line, so a person tailing it overnight sees the
    run as it is, and a crash loses nothing."""

    def __init__(self, path: Path | None, echo: Callable[[str], None] | None = None):
        self.path, self.echo = path, echo
        if path is not None:
            path.parent.mkdir(parents=True, exist_ok=True)

    def line(self, text: str) -> None:
        stamped = f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {text}"
        if self.path is not None:
            with self.path.open("a", encoding="utf-8") as handle:
                handle.write(stamped + "\n")
        if self.echo is not None:
            self.echo(text)

    def show(self, text: str) -> None:
        """Text for the person at the console only (a briefing): the log keeps where it is saved."""
        if self.echo is not None:
            self.echo(text)


def load_state(run_dir: Path) -> dict:
    """What the run keeps between runs of the harness (``campaign_state.json``)."""
    try:
        return json.loads((Path(run_dir) / STATE_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def save_state(run_dir: Path, **updates) -> None:
    """Merge ``updates`` into the state file; a failed write never ends a run."""
    record = {**load_state(run_dir), **updates}
    try:
        (Path(run_dir) / STATE_FILE).write_text(json.dumps(record), encoding="utf-8")
    except OSError:
        pass


def _save_dir(config: HarnessConfig) -> Path | None:
    if config.save_dir:
        return Path(config.save_dir)
    from ..adapters.savegame import find_save_dir
    return find_save_dir()


RULE_TRIES = 3


def historical_rule_lines(value: bool | None, wanted: str = "any") -> list[str]:
    """The campaign.log lines for the Historical AI Focuses rule: what the save says, and
    a warning when that is not what the profile's ``campaign_historical_ai`` asks for."""
    shown = "unknown (the save does not say)" if value is None else "on" if value else "off"
    lines = [f"historical AI focuses: {shown}"]
    wanted = (wanted or "any").lower()
    if (value is False and wanted == "on") or (value is True and wanted == "off"):
        lines.append(
            f"WARNING: historical AI focuses is {shown} but this profile says "
            f"campaign_historical_ai={wanted}. The AI picks the country's focuses, so this rule "
            "decides the political path and runs are not comparable across it; the run goes on")
    return lines


def path_rule_lines(choice: dict, found: str | None) -> list[str]:
    """The campaign.log lines for the chosen path's rule as the first save records it (#160)."""
    token, want = choice.get("rule"), choice.get("option")
    if found is None:
        return [f"path rule {token}: the first save does not record it (chosen {want}); the "
                "lobby step could not be confirmed from the save"]
    if found.lower() == str(want).lower():
        return [f"path rule {token} = {found} in the first save: matches the choice"]
    return [f"WARNING: path rule {token} is {found} in the first save but {want} was chosen: the "
            "lobby did not set it; the AI will not follow the chosen path"]


def _choose_path(config: HarnessConfig, planner, env: HOI4Env, run_dir: Path, log: CampaignLog,
                 clicker=None, pause: Callable[[float], None] = time.sleep,
                 briefing: str | None = None, resume: bool = False) -> None:
    """#160: before the start, show the model its country's paths, record its choice, set the
    rule in the lobby (when asked) and add the choice to the guidance. Asked once per run:
    a resumed run keeps the recorded choice."""
    from .. import pathchoice
    from ..agent.llm import build_llm

    if not config.campaign_choose_path:
        return
    state = load_state(run_dir)
    recorded = state.get("path_choice")
    menu_rule = None
    if recorded:
        choice = pathchoice.PathChoice(**recorded)
        log.line(f"path already chosen by an earlier run, kept: {choice.option} ({choice.reason})")
        # Live 11-29: the first start chose the path, then its lobby step failed (the game was
        # not at the lobby yet). The second start kept the choice and skipped the lobby, so
        # nothing would have set the rule or pressed START. A fresh start (not --resume) whose
        # lobby never completed runs it again.
        if (not resume and choice.rule is not None and config.campaign_lobby_rule
                and not state.get("lobby_set")):
            tag = (config.country or "").upper()
            if config.campaign_lobby_scan and env.index is not None and tag:
                menu_rule = pathchoice.build_menu(env.index, tag).rule
            log.line("the lobby step of the earlier start did not complete: running it again")
            _run_lobby(config, menu_rule, choice, clicker, log, pause, run_dir)
    else:
        tag = (config.country or "").upper()
        if env.index is None or not tag:
            log.line("path choice skipped: it needs a playset (game_dir) and a country")
            return
        client = planner if planner is not None else (
            build_llm(config.planner) if config.planner_active else None)
        if client is None:
            log.line("path choice skipped: no model to ask")
            return
        menu = pathchoice.build_menu(env.index, tag)
        choice = pathchoice.choose_path(client, menu, briefing=briefing)
        menu_rule = menu.rule
        save_state(run_dir, path_choice=choice.to_dict(), path_menu_branches=len(menu.branches))
        if choice.source == "default":
            log.line(f"WARNING: {choice.reason}")
        log.line(f"path chosen for {tag}: {choice.option}"
                 + (f" ({choice.rule})" if choice.rule else "") + f"; reason: {choice.reason}")
        if choice.rule is None:
            log.line(f"no AI behaviour rule for {tag} in this playset: the choice steers the "
                     "guidance only; no lobby step")
        elif config.campaign_lobby_rule:
            _run_lobby(config, menu_rule, choice, clicker, log, pause, run_dir)
        else:
            log.line(f"the rule is NOT set in the lobby (campaign_lobby_rule is off): set "
                     f"{choice.rule}={choice.option} and Historical AI Focuses off by hand "
                     "before the game starts")
    config.objective = config.objective.rstrip() + _PARA + pathchoice.guidance_text(choice)


def _run_lobby(config, menu_rule, choice, clicker, log: CampaignLog, pause, run_dir: Path) -> None:
    """Set the chosen rule in the lobby and press START; record it so a later start does not
    run it twice."""
    from . import lobby

    try:
        if config.campaign_new_game:
            clicker = clicker or _lobby_clicker(config)
            _walk_to_lobby(config, clicker, log, pause)
        if config.campaign_lobby_scan:
            _scan_lobby(config, menu_rule, choice, clicker, log, pause)
        else:
            steps = lobby.steps_for(choice.rule, choice.option, config.campaign_lobby_points)
            lobby.run_steps(steps, clicker or _lobby_clicker(config), log.line, pause=pause)
    except lobby.LobbyError as exc:
        log.line(f"cannot start: the lobby step failed: {exc}")
        raise CampaignStartError(f"the lobby step failed: {exc}") from exc
    save_state(run_dir, lobby_set=True)
    log.line(f"lobby: {choice.rule}={choice.option} and Historical AI Focuses off set "
             "(see the lines above for what was clicked); the first save is read back "
             "to confirm")


def _walk_to_lobby(config, clicker, log: CampaignLog, pause, ocr=None, window_rect=None) -> None:
    """campaign/new_game.py: from the main menu to the lobby with the country selected."""
    from .new_game import NewGameWalker

    if ocr is None:
        from ..adapters.ocr import WindowsOcr

        ocr = WindowsOcr()
    if window_rect is None:
        from ..adapters.window import client_rect as window_rect
    NewGameWalker(ocr, clicker, window_rect, log.line, tag=config.country or "",
                  label=config.campaign_new_game_label or None, pause=pause).run()


def _lobby_clicker(config):  # pragma: no cover - live only
    """The real lobby clicker, which brings the game to the front itself once the person has been
    idle for ``campaign_take_focus_idle_seconds`` (a fresh process asks; a person keeps their
    window), waiting up to ``campaign_focus_wait_minutes``."""
    from ..adapters.headless import idle_gated
    from ..adapters.window import take_focus_fresh
    from ..rival.safety import system_input_watch
    from . import lobby

    take = None
    if config.campaign_take_focus:
        take = idle_gated(take_focus_fresh, system_input_watch().idle_seconds,
                          config.campaign_take_focus_idle_seconds)
    return lobby.LiveClicker(config.window_title, take=take,
                             wait_seconds=60.0 * float(config.campaign_focus_wait_minutes or 0))


def _scan_lobby(config, rule, choice, clicker, log: CampaignLog, pause) -> None:
    """The lobby by reading the window (campaign/lobby_scan.py): Custom Game Rules, the scan,
    the Historical box, START. In calibration only the read-only report runs, then the start
    is ended on purpose."""
    from ..adapters.ocr import WindowsOcr
    from ..adapters.window import client_rect
    from . import lobby, lobby_scan

    clicker = clicker or _lobby_clicker(config)
    scanner = lobby_scan.RuleScanner(
        WindowsOcr(), clicker, client_rect, log.line,
        layout=lobby_scan.layout_from(config.campaign_lobby_points), pause=pause,
        calibrate=config.campaign_lobby_calibrate, dump=config.campaign_lobby_dump or None)
    labels = [rule.title, rule.token] if rule else [choice.rule]
    opt = rule.option(choice.option) if rule else None
    wanted = [opt.text, opt.name] if opt else [choice.option]
    lobby_scan.run_scan_path(scanner, lobby.steps_for(choice.rule, choice.option,
                                                      config.campaign_lobby_points, scan=True),
                             labels, wanted, clicker, log.line, pause)
    if config.campaign_lobby_calibrate:
        raise CampaignStartError("lobby calibration done: the window was read and logged, "
                                 "nothing was clicked and the campaign did not start")


def _start_briefing(config, planner, briefer, env, run_dir: Path, log: CampaignLog, resume: bool,
                    opener=None):
    """#165: the briefing before the first turn. ``(BriefingRun, (context text, date))``; the
    run is None when the briefing is off, the text None when it could not be written. A
    resumed run keeps the briefing it wrote and asks for no new one."""
    from ..agent.llm import build_llm
    from ..briefing import parse_schedule
    from .briefer import BriefingRun

    if not config.campaign_briefing:
        return None, None
    parse_schedule(config.campaign_rebrief)          # a bad schedule fails here, not a year in
    if briefer is not None:
        client = briefer
    elif config.briefing.provider:
        client = build_llm(config.briefing)
    else:
        client = planner if planner is not None else (
            build_llm(config.planner) if config.planner_active else None)
    if client is None:
        log.line("briefing skipped: no model to ask")
        return None, None
    run = BriefingRun(config, client, env, run_dir, log, lambda: load_state(run_dir),
                      lambda **kw: save_state(run_dir, **kw), _save_dir(config), opener)
    # A start that failed before the game ran (no date recorded yet: live 11-29 the lobby step
    # failed twice) left a briefing of the same start; the retry keeps it instead of paying
    # for a new one each time.
    if resume or not load_state(run_dir).get("date"):
        kept = run.recorded()
        if kept:
            log.line("briefing already written by an earlier run, kept"
                     + ("" if resume else " (that start never reached the game)"))
            return run, kept
    return run, run.run("the campaign start", (config.country or "").upper())


def _months_between(earlier: str, later: str) -> int:
    try:
        a, b = date.fromisoformat(earlier), date.fromisoformat(later)
    except ValueError:
        return 0
    return (b.year - a.year) * 12 + (b.month - a.month) - (1 if b.day < a.day else 0)


class CampaignSupervisor(Supervisor):
    """What the loop calls around each turn of a campaign."""

    def __init__(self, config: HarnessConfig, env: HOI4Env, tracker: ProgressTracker,
                 log: CampaignLog, run_dir: Path, watchdog=None):
        self.config, self.env, self.tracker, self.log = config, env, tracker, log
        self.run_dir, self.watchdog = run_dir, watchdog
        self.loop: AgentLoop | None = None
        #: The briefing agent (briefer.BriefingRun) when ``campaign_briefing`` is on (#165).
        self.briefing = None
        #: The micro controller's runtime (micro/runtime.py), built on the first turn it is on.
        self.micro = None
        self.support = None
        self._rule_misses = 0
        self._path_misses = 0
        #: The automatic restart (campaign/restart.py), when ``campaign_on_memory = "restart"``
        #: and the run is live; None otherwise. ``resume_game`` marks the country and sets
        #: ``human_ai`` again once the game is back.
        self.restarter = None
        self.resume_game: Callable[[], None] = self._resume_game
        self.restarts = 0                 # automatic restarts made by this process
        self.sleep: Callable[[float], None] = time.sleep
        self.wall: Callable[[], float] = time.time
        #: The person's guidance (``hoi4-harness guide``): the board the brief reads from.
        self._logged_guidance: set[int] = set(load_state(run_dir).get("guidance_seen") or [])
        self.guidance = GuidanceBoard(run_dir, load_state(run_dir).get("guidance_seen"))
        #: Weekly camp dates on which the player held 0 states (two in a row end the run).
        self._empty_reads: list[str] = []
        self.last_save: str | None = None
        self.saves_taken = 0
        self.saves = SaveTracker(run_dir, _save_dir(config), config.campaign_keep_saves,
                                 log=log.line) if not config.dry_run else None
        saved = load_state(run_dir)
        self.last_save = saved.get("last_recovery_save")
        if isinstance(saved.get("player_capitulation"), dict):
            tracker.capitulation = saved["player_capitulation"]
        try:
            self.saves_taken = int(saved.get("recovery_saves", 0))
        except (TypeError, ValueError):
            self.saves_taken = 0

    # --- the loop's hooks ---------------------------------------------------------

    def before_turn(self, state: GameState) -> str | None:
        if self.watchdog is not None:
            self.watchdog.check_process()
        spend = self.loop.budget.summary() if self.loop else None
        turn = self.loop.report.turns if self.loop else 0
        self.tracker.events(state.events, state.date)
        self._read_guidance(state)
        stop = self._country_switch(state)
        if stop:
            return stop
        self._mission_alerts(state)
        self.tracker.record(state, spend, turn)
        if (self.config.campaign_verify_ai and self.config.campaign_human_ai
                and state.ai_controlled is False):
            return ("the game's AI is no longer running the country (the state line says "
                    "ai=0): human_ai was toggled off, or the game was restarted. Not "
                    "playing on as a human country; resume to set it up again")
        stop = self._player_capitulated(state)
        if stop:
            return stop
        stop = self._no_states_left(state)
        if stop:
            return stop
        self._recovery_save(state)
        if self.saves is not None:
            self.saves.prune()
            self.note_rule()
        self._rebrief(state)
        self._micro(state)
        self._queued_law(state)
        self._auto_fronts(state)
        return self._memory_check(state)

    def _auto_fronts(self, state: GameState) -> None:
        """auto_fronts.py (#307): in sovereign mode, every idle army is handed a front."""
        from .. import auto_fronts as AF
        from .. import sovereign
        from ..types import ActionCall

        if (self.config.dry_run or not self.config.sovereign_auto_fronts
                or not state.wars or not sovereign.is_sovereign(self.config.control_map())):
            return
        tried = AF.load(self.run_dir)
        pairs = AF.plan(state, tried, state.date)
        if not pairs:
            return
        try:
            results = self.env.act_many(
                [ActionCall("assign_army_front", {"army": army, "enemy": enemy, "mode": AF.MODE},
                            rationale="auto front: an army with divisions and no front")
                 for army, enemy in pairs], state.date or "", auto=True)
        except Exception as exc:  # noqa: BLE001 - a click path failing must not end the run
            self.log.line(f"auto fronts: {type(exc).__name__}: {exc}")
            return
        AF.save(self.run_dir, AF.note(tried, pairs, state.date))
        for (army, enemy), result in zip(pairs, results, strict=False):
            # a click is unverified until a save shows the plan: sent, not refused
            how = ("sent" if result.ok else "sent, unverified" if (result.error_kind == "unverified"
                                                       or "UNVERIFIED" in (result.message or ""))
                   else "refused")
            self.log.line(f"auto front: {army} vs {enemy}: {how} ({result.message or ''})"[:300])

    def _queued_law(self, state: GameState) -> None:
        """law_queue.py: a law refused only for political power goes out the first turn there is
        enough. While it waits the AI is steered off its own political-power spends and the clock
        stops the day the cost is projected to be in hand. Any other refusal drops it, with the
        reason in the log."""
        from .. import law_queue
        from ..types import ActionCall

        policy = getattr(getattr(self, "loop", None), "policy", None)
        if policy is not None:
            policy.clock_cap_days = None
        if self.config.dry_run:
            return
        queued = law_queue.load(self.run_dir)
        if not queued:
            return
        power = getattr(state, "political_power", None)
        if law_queue.due(queued, power):
            try:
                (result,) = self.env.act_many(
                    [ActionCall("change_law", {"law": queued["law"]},
                                rationale="queued law: political power reached")],
                    state.date or "", auto=True)[:1]
            except Exception as exc:  # noqa: BLE001 - a queued law must not end the run
                self.log.line(f"queued law {queued['law']}: {type(exc).__name__}: {exc}")
                return
            if result.ok:
                law_queue.drop(self.run_dir)
                self._release_pp(queued, state)
                self.log.line(f"queued law {queued['law']} sent at {power:g} political power")
                return
            if "political power" not in (result.message or ""):
                law_queue.drop(self.run_dir)
                self._release_pp(queued, state)
                self.log.line(f"queued law {queued['law']} dropped: {result.message}")
                return
        queued = law_queue.observe(self.run_dir, queued, power, state.date)
        if queued.get("held") is None:
            queued["held"] = self._hold_pp(state)
            law_queue.save(self.run_dir, queued)
        days = law_queue.days_until(queued, power)
        if policy is not None and days is not None:
            policy.clock_cap_days = max(1, days)

    def _hold_pp(self, state: GameState) -> list[str]:
        """Steer the AI off its political-power spends; returns the steers this set (a steer the
        model already gave at ``less`` is its own and is left alone)."""
        from .. import law_queue
        from .. import steering as ST
        from ..types import ActionCall

        standing = ST.Standing(self.run_dir).orders
        pairs = [(k, i) for k, i in law_queue.HOLD if standing.get(f"{k} {i}") != "less"]
        if not pairs:
            return []
        try:
            results = self.env.act_many(
                [ActionCall("steer_spending", {"kind": k, "id": i, "level": "less"},
                            rationale="queued law: keep political power in hand") for k, i in pairs],
                state.date or "", auto=True)
        except Exception as exc:  # noqa: BLE001 - holding power is a help, not a must
            self.log.line(f"queued law: holding political power failed: {type(exc).__name__}: {exc}")
            return []
        held = [f"{k} {i}" for (k, i), r in zip(pairs, results, strict=False) if r.ok]
        if held:
            self.log.line(f"queued law: AI steered off political-power spends ({', '.join(held)})")
        return held

    def _release_pp(self, queued: dict, state: GameState) -> None:
        from .. import steering as ST
        from ..types import ActionCall

        held = [key.split(" ", 1) for key in queued.get("held") or [] if " " in key]
        if not held:
            return
        try:
            self.env.act_many(
                [ActionCall("steer_spending", {"kind": k, "id": i, "level": ST.CLEAR},
                            rationale="queued law gone: the AI spends political power again")
                 for k, i in held], state.date or "", auto=True)
        except Exception as exc:  # noqa: BLE001
            self.log.line(f"queued law: releasing political power failed: {type(exc).__name__}: {exc}")

    def _own_missions(self, state: GameState) -> list[tuple[str, int]]:
        from .. import missions as MI

        world = getattr(getattr(self.env, "world", None), "world", None)
        full = getattr(world, "full", None)
        tag = (player_tag(state, self.config.country) or "").upper()
        country = getattr(full, "countries", {}).get(tag) if full is not None else None
        return MI.running(getattr(country, "decisions", None), getattr(world, "date", None),
                          state.date)

    def _mission_alerts(self, state: GameState) -> None:
        """#246 item 27: a mission about to time out is a critical event, once per mission."""
        from .. import missions as MI

        try:
            running = self._own_missions(state)
        except Exception:  # noqa: BLE001 - a save that cannot be read costs the warning only
            return
        if not hasattr(self, "_missions_warned"):
            self._missions_warned: set[str] = set()
        self._missions_warned &= {name for name, _ in running}
        ends = self._mission_ends(running)
        for event in MI.alerts(running, state.date, self._missions_warned, ends, self._mission_says(ends)):
            self._queue_event(state, event)

    def _queue_event(self, state: GameState, event) -> None:
        """An event of the harness's own: into this turn's state, for the wake rule, and into the
        log reader's queue, so the brief (which reads the state again) shows it until the loop
        acknowledges it like any event of the game's."""
        from . import switch as SW

        state.events = [event, *list(state.events or [])]
        for obj in SW.readers(self.env.adapter):
            pending = getattr(obj, "_pending", None)
            if isinstance(pending, list):
                pending.insert(0, event)
                break

    def _mission_ends(self, running) -> dict[str, list[str]]:
        from .. import missions as MI

        index = getattr(self.env, "index", None)
        return MI.escapes(getattr(index, "playset", None), [name for name, _ in running])

    def _mission_says(self, ends: dict[str, list[str]]) -> dict[str, str]:
        from .. import missions as MI

        index = getattr(self.env, "index", None)
        return MI.focus_says(getattr(index, "playset", None), [f for fs in ends.values() for f in fs])

    def mission_brief_lines(self, state: GameState) -> list[str]:
        from .. import missions as MI

        try:
            running = self._own_missions(state)
            ends = self._mission_ends(running)
            return MI.brief_lines(running, ends, self._mission_says(ends))
        except Exception:  # noqa: BLE001
            return []

    def _country_switch(self, state: GameState) -> str | None:
        """Follow the player to a new country (campaign/switch.py). A state line under another
        tag reading ai=0 asks for a save now; the newest save's ``player=`` decides. On a switch
        the run marks the new tag, starts it as a campaign start would, and replaces ``state``
        with the new country's so this very turn is played as it. None, or a stop reason."""
        from . import switch as SW

        if self.config.dry_run or getattr(self.config, "rival", None):
            return None
        old = (player_tag(state, self.config.country) or "").upper()
        if not old:
            return None
        if not hasattr(self, "_switch_asked"):
            self._switch_asked: set[str] = set()
            self._switch_save: str | None = None
        human = {}
        for obj in SW.readers(self.env.adapter):
            human.update(getattr(obj, "human_tags", None) or {})
        for tag in SW.hints(human, old, state.date, self._switch_asked):
            self._switch_asked.add(tag)
            self.log.line(f"{tag} reads ai=0 (a human country): asking for a save to see whether "
                          "the player switched to it")
            self.last_save = None
            self._recovery_save(state)
        new = None
        if self.saves is not None and self.saves.save_dir is not None:
            self.saves.collect()
            latest = self.saves.latest()
            name = latest.get("name") if latest else None
            if name and name != self._switch_save:
                self._switch_save = name
                who = SW.save_player(self.saves.save_dir / name)
                if who and who != old:
                    new = who
        if not new:
            return None
        why = f"the save {self._switch_save} names {new} as the player"
        self.log.line(f"COUNTRY SWITCH at {state.date}: {old} -> {new} ({why})")
        console = _console(self.env.adapter)
        if console is not None:
            console.send_lines(SW.mark_lines(old, new))
        self.config.country = new
        SW.retarget(self.env.adapter, new)
        if self.env.chat is not None and hasattr(self.env.chat, "tag"):
            self.env.chat.tag = new
        self.tracker.capitulation = None
        self._empty_reads = []
        switches = list(load_state(self.run_dir).get("country_switches") or [])
        switches.append({"date": state.date, "from": old, "to": new})
        save_state(self.run_dir, country=new, country_switches=switches,
                   player_capitulation=None, human_ai_sent=False, rebrief=None)
        try:
            self.resume_game()
        except (CampaignStartError, RuntimeError) as exc:
            self.log.line(f"after the switch to {new} the run could not continue: {exc}")
            return (f"the player switched from {old} to {new} and the run could not take {new} "
                    f"over: {exc}. Run the same command with --resume")
        fresh = self.env.read_state()
        vars(state).update(vars(fresh))
        from ..types import GameEvent

        self._queue_event(state, GameEvent("country_switch",
                                           SW.brief_text(old, new, state.date, why),
                                           "critical", state.date))
        if self.briefing is not None:
            try:
                made = self.briefing.run(f"the player now plays {new}", new, state.date)
                if made and self.loop is not None:
                    self.loop.memory.briefing = made[0]
            except Exception as exc:  # noqa: BLE001 - a failed briefing keeps the old one
                self.log.line(f"briefing for {new} failed: {type(exc).__name__}: {exc}")
        return None

    def _micro(self, state: GameState) -> None:
        """#85: the micro controller under the LLM, when the profile asks for one (off by default).
        A controller that fails costs its own turn's orders, never the run."""
        kind = getattr(self.config, "micro_controller", "off")
        if self.config.dry_run:
            return
        if kind != "off":
            try:
                if self.micro is None:
                    from ..micro.runtime import MicroRuntime, build_controller

                    controller = build_controller(
                        kind, self.config.micro_model, float(getattr(self.config, "micro_explore", 0.0)),
                        int(getattr(self.config, "micro_explore_seed", 0)))
                    self.micro = MicroRuntime(controller, self.env, self.run_dir, self.log.line)
                for line in self.micro.step(state):
                    self.log.line(line)
            except Exception as exc:  # noqa: BLE001
                self.log.line(f"micro controller: {type(exc).__name__}: {exc}")
        if getattr(self.config, "micro_support", False) is True:
            try:
                if self.support is None:
                    from ..micro.support import SupportRuntime

                    self.support = SupportRuntime(self.env, self.run_dir, self.log.line)
                current = {}
                obs = getattr(self.micro, "last_obs", None) if self.micro is not None else None
                if obs is not None:
                    current = dict(obs.current)
                    current.update({int(k): v for k, v in self.micro.ours.items() if k.isdigit()})
                else:
                    from ..front_orders import Standing

                    current = {int(k): v for k, v in Standing(self.run_dir).orders.items() if k.isdigit()}
                for line in self.support.step(state, current, obs):
                    self.log.line(line)
            except Exception as exc:  # noqa: BLE001
                self.log.line(f"micro support: {type(exc).__name__}: {exc}")

    def _rebrief(self, state: GameState) -> None:
        """#165: brief again when the schedule says so (a date, a year, a new war, a
        capitulation, a faction change). The new briefing replaces the old in the player's
        context from the next turn; a failed one leaves the old in place."""
        from .. import briefing as B
        from ..world import _days
        from . import briefer as BR

        if self.briefing is None or self.loop is None or not self.config.campaign_rebrief:
            return
        schedule = B.parse_schedule(self.config.campaign_rebrief)
        saved = load_state(self.run_dir)
        kept = saved.get("rebrief")
        if not kept:
            first = (saved.get("briefing") or {}).get("date") or state.date
            if (_days(first, state.date) or 0) < 0:      # a save from after the game's date
                first = state.date
            save_state(self.run_dir, rebrief={"last": first, **BR.snapshot(state),
                                              "done": [], "cap": False})
            return
        tag = player_tag(state, self.config.country)
        fell = own_capitulation(state, tag) is not None
        last = kept.get("last") or state.date
        gap = _days(last, state.date)
        if gap is not None and gap < BR.MIN_GAP_DAYS:
            return
        reason = B.due(schedule, date=state.date, last=last, seen_wars=set(kept.get("wars", [])),
                       wars=BR.major_wars_of(state), faction_before=kept.get("faction"),
                       faction_now=state.faction, capitulated=fell and not kept.get("cap"),
                       done_dates=set(kept.get("done", [])))
        if not reason:
            return
        done = set(kept.get("done", []))
        done |= {i for i in schedule if i[:1].isdigit() and B._ymd(state.date) >= B._ymd(i)}
        made = self.briefing.run(reason, tag, state.date)
        save_state(self.run_dir, rebrief={"last": state.date, **BR.snapshot(state),
                                          "done": sorted(done), "cap": bool(fell or kept.get("cap"))})
        if made:
            self.loop.memory.briefing = made[0]

    def _memory_check(self, state: GameState, read=None) -> str | None:
        """The game's private memory against ``campaign_memory_limit_gb``: past it, a recovery
        save now (whatever the month) and then a stop or a warning."""
        limit = self.config.campaign_memory_limit_gb
        if not limit or self.config.dry_run:
            return None
        if read is None:
            if self.watchdog is None:
                return None               # no live game process to look at (a fake game, a test)
            from .watch import process_private_gb
            read = process_private_gb
        used = read(self.config.campaign_game_process or "hoi4.exe")
        restarting = self.config.campaign_on_memory == "restart" and self.restarter is not None
        if restarting:
            self.restarter.remember_pid()          # the pid this run knows, while one game runs
        if used is None or used < limit:
            return None
        self.log.line(f"HOI4 holds {used:.0f} GB of private memory (limit {limit:g} GB): it "
                      "leaks over a long run and crashes when the system's commit runs out")
        if self.config.campaign_on_memory not in ("stop", "restart"):
            return None
        self.last_save = None                     # a save now, not in N months
        asked_at = self.wall()
        saves_before = self.saves_taken
        self._recovery_save(state)
        if restarting and self.restarts < self.config.campaign_restart_max:
            if self.saves_taken == saves_before:
                return (f"HOI4 holds {used:.0f} GB of private memory and the recovery save could "
                        "not be asked for, so the game was not restarted. Restart it by hand "
                        "and run the same command with --resume")
            return self._restart_game(state, asked_at)
        if self.config.campaign_on_memory == "restart":
            why = ("no live game to restart (a fake game, or no input driver)"
                   if self.restarter is None else
                   f"{self.restarts} automatic restarts already made (campaign_restart_max)")
            self.log.line(f"restart not done: {why}; stopping as campaign_on_memory = stop would")
        return (f"HOI4 holds {used:.0f} GB of private memory (limit {limit:g} GB). A recovery "
                f"save was asked for at {state.date}. Restart the game with -debug_mode, load "
                "that save, and run the same command with --resume: the run marks the country, "
                "turns human_ai on and carries on")

    def _restart_game(self, state: GameState, asked_at: float) -> str | None:
        """The game restarts itself (campaign/restart.py), then the country is marked and
        ``human_ai`` turned on again in this process. None: carry on; a string: stop, resumably."""
        from .restart import RestartFailed

        self.log.line(f"restarting the game at {state.date} (campaign_on_memory = restart)")
        try:
            result = self.restarter.restart(asked_at)
        except RestartFailed as exc:
            self.log.line(f"restart failed: {exc}")
            return str(exc)
        self.restarts += 1
        save_state(self.run_dir, game_restarts=self.restarts)
        self.log.line(f"game restarted from {result.save.name}; marking the country and "
                      "handing it to the AI again")
        try:
            self.resume_game()
        except (CampaignStartError, GameLost, RuntimeError) as exc:
            self.log.line(f"after the restart the run could not continue: {exc}")
            return (f"the game was restarted and {result.save.name} is loading, but the run could "
                    f"not pick it up: {exc}. Run the same command with --resume")
        if self.watchdog is not None:
            self.watchdog.reset()
        self.log.line(f"restart #{self.restarts} done; the campaign goes on")
        return None

    def _resume_game(self) -> None:
        begin(self.env, self.config, self.log, sleep=self.sleep, run_dir=self.run_dir)

    def _player_capitulated(self, state: GameState) -> str | None:
        """Note the player's own capitulation (the brief, ``campaign_state.json`` and the
        report keep saying it) and, with ``campaign_stop_on_capitulation`` on, return the
        stop reason. Off (the default) the run goes on: a capitulated country still exists
        in HOI4 (government in exile), so neither the process nor the log goes away."""
        tag = player_tag(state, self.config.country)
        fell = own_capitulation(state, tag)
        if fell is None:
            return None
        date, victor = fell
        if self.tracker.capitulation is None:
            self.tracker.capitulation = {"date": date, "to": victor, "tag": tag.upper()}
            save_state(self.run_dir, player_capitulation=self.tracker.capitulation)
            self.log.line(f"{tag.upper()} CAPITULATED on {date}"
                          + (f" to {victor}" if victor else "")
                          + (": stopping" if self.config.campaign_stop_on_capitulation
                             else ": playing on as a government in exile"))
        if self.config.campaign_stop_on_capitulation:
            return f"{tag.upper()} capitulated ({date})"
        return None

    def _no_states_left(self, state: GameState) -> str | None:
        """A stop reason once the player's country holds no states: it has been annexed
        and there is nothing left to play.

        The game gives no single "this country is gone" line, so this reads the weekly
        ``camp`` line's ``ostates``. One 0 is not enough (a line can be mid-transfer), and
        the same line re-read on the next turn is not a second read, so it takes 0 on two
        different weekly lines. A country that stops reporting at all is the watchdog's
        case (``GameLost``), not this one."""
        camp = state.campaign
        if camp is None or camp.owned_states is None:
            return None
        if camp.owned_states > 0:
            self._empty_reads = []
            return None
        stamp = camp.date or state.date
        if stamp not in self._empty_reads:
            self._empty_reads.append(stamp)
        if len(self._empty_reads) >= 2:
            tag = player_tag(state, self.config.country).upper() or "the country"
            return (f"{tag} holds no states (0 on the weekly reports of {self._empty_reads[0]} "
                    f"and {self._empty_reads[1]}): it no longer exists, nothing is left to play")
        return None

    def _read_guidance(self, state: GameState) -> None:
        """Pick up what the person wrote since the last turn: log and record each new item
        once, and ask the policy to wake the model for it. The model only ever weighs it."""
        new = self.guidance.poll()
        for item in new:
            if item.id in self._logged_guidance:
                continue
            self._logged_guidance.add(item.id)
            self.log.line(f"guidance #{item.id} from the player: {item.text}")
            if self.loop is not None:
                self.loop.transcript.write("guidance", date=state.date, id=item.id,
                                           ts=item.ts, text=item.text)
        if self.loop is not None:
            chat = getattr(self.loop.env, "chat", None)
            said = chat.wake_reason() if chat is not None else None
            if said:
                self.log.line(f"chat: {said}")
            self.loop.policy.pending_wake = self.guidance.wake_reason() or said

    def after_turn(self, state: GameState, *, woke: bool, reason: str, actions: list[str],
                   tokens: int) -> None:
        if woke:
            self.guidance.shown()
            self.tracker.reviewed()
            chat = getattr(self.loop.env, "chat", None) if self.loop is not None else None
            if chat is not None:
                chat.mark_seen()
        self.log.line(self.turn_line(state, woke, reason, actions, tokens))
        self._write_state(state)

    # --- pieces ------------------------------------------------------------------

    def turn_line(self, state: GameState, woke: bool, reason: str, actions: list[str],
                  tokens: int) -> str:
        """``1938-05-01 wake: scheduled review | wars POL 37% | states 41 (3.8%) ...``"""
        camp = state.campaign
        wars = ", ".join(
            f"{w.against}" + (f" {w.surrender_progress * 100:.0f}%"
                              if w.surrender_progress is not None else "")
            for w in state.wars) or (f"{unnamed_enemies(state)} unnamed"
                                     if unnamed_enemies(state) else "none")
        held = "?"
        if camp is not None and camp.owned_states is not None:
            held = str(camp.owned_states)
            if camp.controlled_states is not None:
                held += f" owned / {camp.controlled_states} controlled"
            if camp.state_share is not None:
                held += f" ({camp.state_share * 100:.1f}%)"
        spend = self.loop.budget.summary() if self.loop else {}
        cap = f"/{self.config.budget.max_usd:.2f}" if self.config.budget.max_usd else ""
        marker = f"wake: {reason}" if woke else "ai plays"
        acts = ", ".join(actions) if actions else "-"
        return (f"{state.date}  {marker} | wars: {wars} | states {held} | "
                f"divs {camp.divisions if camp and camp.divisions is not None else '?'} | "
                f"${spend.get('usd', 0):.2f}{cap} {spend.get('llm_calls', 0)} calls "
                f"{tokens} tok | {acts}")

    def _recovery_save(self, state: GameState) -> None:
        months = self.config.campaign_save_months
        if not months or self.config.dry_run:
            return
        days = int(getattr(self.config, "campaign_save_days", 0) or 0)
        if self.last_save is not None and state.date:
            if days > 0:
                from ..adapters.clock import days_between

                if days_between(self.last_save, state.date) < days:
                    return
            elif _months_between(self.last_save, state.date) < months:
                return
        console = getattr(getattr(self.env.adapter, "writer", None), "router", None)
        console = getattr(console, "console", None)
        if console is None:
            return
        try:
            if self.saves is not None:
                self.saves.before_send(state.date)
            console.send_lines(["savegame"])
        except GameLost:
            raise
        except Exception as exc:  # noqa: BLE001 - a failed recovery save must not end the run
            self.log.line(f"recovery save at {state.date} failed: {type(exc).__name__}: {exc}")
            self.last_save = state.date       # try again in N months, not on every turn
            return
        self.last_save, self.saves_taken = state.date, self.saves_taken + 1
        self.log.line(f"recovery save asked for at {state.date} (#{self.saves_taken})")

    def final_save(self, date: str | None, wait: float = 90.0) -> bool:
        """At the end date, one more save, claimed before the run ends. The benchmark scores the
        newest save; live 11-29 the AI arm ended on 1937-06-04 and was scored on its 1937-05-10
        monthly save, three and a half weeks short of where the run stopped."""
        if (self.saves is None or self.config.dry_run or not self.config.campaign_save_months
                or not date or self.last_save == date):
            return False          # campaign_save_months = 0: the run takes no saves at all
        console = getattr(getattr(self.env.adapter, "writer", None), "router", None)
        console = getattr(console, "console", None)
        if console is None:
            return False
        # A monthly save still being written is claimed first: asking for another would replace
        # its pending record and leave that file on disk, untracked and never pruned.
        waited = 0.0
        self.saves.collect()
        while self.saves.data.get("pending") and waited < wait:
            self.sleep(2.0)
            waited += 2.0
            self.saves.collect()
        if self.last_save == date:
            return False
        before = len(self.saves.data["saves"])
        try:
            self.saves.before_send(date)
            console.send_lines(["savegame"])
        except Exception as exc:  # noqa: BLE001 - the run is over either way
            self.log.line(f"final save at {date} failed: {type(exc).__name__}: {exc}")
            return False
        waited = 0.0
        while waited < wait:
            self.sleep(2.0)
            waited += 2.0
            self.saves.collect()
            if len(self.saves.data["saves"]) > before:
                self.last_save = date
                self.log.line(f"final save at {date}: {self.saves.data['saves'][-1]['name']}")
                return True
        self.log.line(f"final save at {date}: asked for, not on disk after {wait:.0f}s")
        return False

    def note_rule(self) -> None:
        """Once the first recovery save is on disk, read the Historical AI Focuses rule
        (and the chosen path's AI behaviour rule, #160) from its header, log them, and keep
        them in the run state. A warning, never a stop."""
        self._note_historical()
        self._note_path_rule()

    def _note_path_rule(self) -> None:
        state = load_state(self.run_dir)
        choice = state.get("path_choice")
        if (self.saves is None or not choice or not choice.get("rule")
                or "path_rule_in_save" in state):
            return
        saves = self.saves.data["saves"]
        if not saves or self.saves.save_dir is None:
            return
        found = read_game_rule(self.saves.save_dir / saves[0]["name"], choice["rule"])
        if found is None:
            self._path_misses += 1
            if self._path_misses < RULE_TRIES:
                return
        save_state(self.run_dir, path_rule_in_save=found)
        for line in path_rule_lines(choice, found):
            self.log.line(line)

    def rules_brief_lines(self, state: GameState) -> list[str]:
        """#246 item 30: the game's difficulty and rules, from the first recovery save's header
        (read once, kept in the run state). Said every full brief: they decide what the AI does."""
        kept = load_state(self.run_dir)
        if "difficulty" not in kept and self.saves is not None and self.saves.save_dir is not None:
            saves = self.saves.data.get("saves") or []
            if saves:
                found = None
                try:
                    with open(self.saves.save_dir / saves[0]["name"], "rb") as handle:
                        head = handle.read(4096).decode("utf-8", errors="replace")
                    m = re.search(r'^difficulty="?(\w+)"?', head, re.M)
                    found = m.group(1) if m else None
                except OSError:
                    found = None
                save_state(self.run_dir, difficulty=found)
                kept["difficulty"] = found
        bits = []
        if kept.get("difficulty"):
            bits.append(f"difficulty {kept['difficulty']}")
        if kept.get("historical_ai") is not None:
            bits.append("historical AI focuses " + ("ON (the other countries follow history)"
                                                    if kept["historical_ai"] else
                                                    "OFF (the other countries may go off history)"))
        rule = kept.get("path_rule_in_save")
        if rule:
            bits.append(f"path rule {rule}")
        return ["Game rules: " + "; ".join(bits)] if bits else []

    def _note_historical(self) -> None:
        if self.saves is None or "historical_ai" in load_state(self.run_dir):
            return
        saves = self.saves.data["saves"]
        if not saves or self.saves.save_dir is None:
            return
        value = read_historical_ai(self.saves.save_dir / saves[0]["name"])
        if value is None:
            self._rule_misses += 1
            if self._rule_misses < RULE_TRIES:
                return                      # the file may still be growing: look again next turn
        save_state(self.run_dir, historical_ai=value)
        for line in historical_rule_lines(value, self.config.campaign_historical_ai):
            self.log.line(line)

    def _write_state(self, state: GameState) -> None:
        save_state(self.run_dir, last_recovery_save=self.last_save,
                   recovery_saves=self.saves_taken, date=state.date,
                   guidance_seen=sorted(self.guidance.seen))


# --- the start ----------------------------------------------------------------


def user_dir_for(config: HarnessConfig) -> Path | None:
    """The game's user folder (the one holding ``dlc_load.json``) for ``base_ai = auto``.

    The fake game has none unless its save folder sits in one, so a test never reads the real
    playset of the machine it runs on."""
    if config.save_dir:
        parent = Path(config.save_dir).parent
        return parent if (parent / "dlc_load.json").is_file() else None
    if config.fake_game:
        return None
    found = _save_dir(config)
    return found.parent if found is not None else None


def _base_ai(config: HarnessConfig, log: CampaignLog, console, tag: str,
             run_dir: Path | None) -> str:
    """Resolve the AI underneath (docs/expert-ai.md), log it, and under Expert AI turn on the
    strong directive weights, so its own country plans (500-5000) do not drown the model's
    directives (150). The independent mode does not steer the game's AI, so it only logs."""
    from ..baseai import resolve

    base, why = resolve(config.base_ai, user_dir_for(config))
    log.line(f"base AI: {base} ({why})")
    if run_dir is not None:
        save_state(run_dir, base_ai=base)
    if base != "expert_ai":
        return base
    cmap = config.control_map()
    if not (cmap.steer == "llm" and cmap.human_ai):
        # The weights matter only when the model steers a game AI that runs the country
        # (control map: steer on and human_ai on); otherwise there is nothing to out-shout.
        log.line(f"Expert AI runs only the countries where is_ai = yes: here the opponents, not "
                 f"{tag.upper()}; the strong directive weights are not needed")
        return base
    if console is None:
        log.line("WARNING: Expert AI is the base AI but this adapter has no console: the "
                 "directives keep their normal weights, which its own plans drown out")
        return base
    console.send_lines([f"effect {tag.upper()} llm_bridge_strong_directives"])
    log.line("strong directive weights on (llmb_strong_directives): the directives add "
             "10000 per strategy on top of their normal weight")
    return base


def begin(env: HOI4Env, config: HarnessConfig, log: CampaignLog,
          sleep: Callable[[float], None] = time.sleep, run_dir: Path | None = None) -> GameState:
    """Put the game in the state a campaign needs, and return what the log then says.

    Pauses the game and reads it (asking the mod for a first line if it has not logged
    one). Then, if the game's AI is not already running the country: mark the player's
    country, toggle ``human_ai``, ask for fresh telemetry, and read it back. A toggle is
    sent at most once, and only on a log that says ``ai=0``: if ``ai=`` is not on the
    line at all the harness cannot tell whether the toggle would turn the AI on or off,
    and refuses to guess."""
    adapter = env.adapter
    console = _console(adapter)
    if not config.country or console is None:
        try:
            env.reset()
        except RuntimeError as exc:
            raise CampaignStartError(
                f"{exc} Pass --country, so the harness can ask the mod for a first line.") from exc
    else:
        _first_fresh_line(env, config, log, console, sleep)
    state = env.read_state()
    tag = (state.country if state.country and state.country != "___" else config.country) or ""
    if not tag:
        raise CampaignStartError("the player's country tag is not known; pass --country")
    _base_ai(config, log, console, tag, run_dir)
    cadence.apply(console, tag, config.telemetry_hours, log.line)
    if config.campaign_control == "llm":
        cmap = config.control_map()
        not_game = {d for d, c in cmap.domains.items() if c in ("llm", "script")}
        from .. import sovereign

        if sovereign.is_sovereign(cmap):
            driver = getattr(getattr(getattr(adapter, "writer", None), "router", None), "driver", None)
            coordinates = getattr(getattr(driver, "config", None), "coordinates", None) or {}
            problems = sovereign.preflight(
                cmap, offered=env.allowed_actions,
                refused=(config.campaign_hands or {}).get("refused"),
                coordinates=coordinates, state=state)
            if problems:
                raise CampaignStartError(
                    "sovereign mode cannot start (the model owns the country and the game's AI "
                    "runs only the armies, which are handed over by clicks): "
                    + " | ".join(problems))
            if config.sovereign_auto_fronts:
                import functools

                env.brief_hooks.append(functools.partial(sovereign.brief_lines, auto_fronts=True))
            else:
                env.brief_hooks.append(sovereign.brief_lines)
        if state.ai_controlled is True:
            raise CampaignStartError(
                f"independent mode (campaign_control=llm) needs {tag} to be a human country, but "
                "the state line reads ai=1: the game's AI is running it (an earlier game_ai run, "
                "or a save taken under human_ai). human_ai is a toggle and the harness will not "
                "send it here; toggle it off in the game's console yourself, or load a save from "
                "before, then run again"
                + (f" (the control map gives {', '.join(sorted(not_game))} to the model or a "
                   "script, not to the game's AI)" if not_game else ""))
        log.line(f"independent mode: the model plays {tag} itself; human_ai is not sent")
        hands = getattr(adapter, "hands", None)
        if hands is not None:
            # Which mouse tools are live and which were refused, and why: the camera record and
            # the recorded points are things a person provides, so say it where it is read.
            for line in hands.lines(env.allowed_actions):
                log.line(line)
        from ..economy import lines as economy_lines

        for line in economy_lines(cmap, env.allowed_actions, config.campaign_hands):
            log.line(line)
        for line in (*sovereign.lines(cmap, env.allowed_actions), *sovereign.notes(state)):
            log.line(line)
        return state
    if not config.campaign_human_ai:
        log.line("human_ai is off by configuration: the game is not handed to the AI")
        return state
    if state.ai_controlled is True:
        log.line(f"the game's AI already runs {tag} (ai=1): human_ai left as it is")
        return state
    if (not config.campaign_verify_ai and run_dir is not None
            and load_state(run_dir).get("human_ai_sent")):
        # Verification is off, so the log cannot say whether the toggle took; a resumed run
        # that already sent it must not send it again, which would hand the country back.
        log.line("human_ai was sent by an earlier run and verification is off: not sent again")
        return state
    if state.ai_controlled is None:
        raise CampaignStartError(
            "the state line has no ai= field, so the harness cannot tell whether human_ai is "
            "on, and it is a toggle. Is the mod schema v5? (hoi4-harness verify-bridge)")
    if console is None:
        raise CampaignStartError("this adapter has no console to send human_ai through")
    lines = [f"effect {tag} llm_bridge_mark_harness", "human_ai",
             *console.refresh_lines(tag.upper()), f"effect {tag} llm_bridge_emit_campaign"]
    log.line(f"handing {tag} to the game's AI: {'; '.join(lines[:2])}")
    console.send_lines(lines)
    if run_dir is not None:
        save_state(run_dir, human_ai_sent=True)
    for _ in range(VERIFY_TRIES):
        state = env.read_state()
        if state.ai_controlled is True:
            log.line(f"human_ai took: the state line reads ai=1 for {tag}")
            return state
        sleep(VERIFY_SECONDS)
    if config.campaign_verify_ai:
        raise CampaignStartError(
            "human_ai did not take: after the toggle the state line still reads ai=0. The "
            "country is not under the AI (or `is_ai` does not follow the toggle in this build: "
            "see docs/campaign.md, pre-flight 1). Not playing on. It was sent once; do not "
            "send it again by hand without looking at the game first")
    log.line("human_ai sent; the state line still reads ai=0 and verification is off")
    return state


def _state_lines(adapter) -> int | None:
    """How many state lines the log reader has read, or None when it does not count them."""
    reader = getattr(adapter, "reader", None)
    for obj in (reader, getattr(reader, "log", None), adapter):
        count = getattr(obj, "state_lines", None)
        if isinstance(count, int):
            return count
    return None


def _first_fresh_line(env, config, log, console, sleep) -> None:
    """Ask the mod for a line and wait for one NEWER than the request.

    The log may hold the previous game's lines: after loading another save (11-28) the start
    read a 1936 game's ``ai=1`` for a 1940 save. And a game just started from the lobby sits on
    "Initializing Game..." for minutes, losing what is typed then; the request is repeated."""
    tag = config.country.upper()
    try:
        env.reset()
    except RuntimeError:
        log.line("no telemetry in game.log yet: asking the mod for a line")
    before = _state_lines(env.adapter)
    waited, step, limit = 0.0, 15.0, float(config.campaign_start_wait_s or 0)
    console.send_lines(console.refresh_lines(tag))
    while True:
        try:
            env.reset()
            now = _state_lines(env.adapter)
            if before is None or now is None or now > before:
                return
            why = "no line newer than the request yet"
        except RuntimeError as exc:
            why = str(exc)
        if waited >= limit:
            raise CampaignStartError(
                f"the game logs nothing new from the LLM Bridge mod after requests for "
                f"{waited:.0f} s ({why}). Is the mod enabled, the game loaded, and HOI4_LOG_PATH "
                "the live game.log?")
        sleep(step)
        waited += step
        if waited % 45 == 0:
            # Still loading (a lobby START takes minutes on a loaded PC): ask again.
            log.line(f"no fresh line after {waited:.0f} s: the game may still be loading; "
                     "asking again")
            console.send_lines(console.refresh_lines(tag))


def _console(adapter):
    writer = getattr(adapter, "writer", None)
    return getattr(getattr(writer, "router", None), "console", None)


# --- running ------------------------------------------------------------------


def _check_ready(config: HarnessConfig, planner: LLMClient | None) -> None:
    if config.adapter != "headless":
        raise CampaignStartError("a campaign runs headless (adapter = headless)")
    if config.dry_run:
        raise CampaignStartError(
            "a campaign sends keys: pass --live (against the real game, with it loaded, paused "
            "and in front) or use --fake-game")
    from ..config import UNPRICED_PROVIDERS

    # Claude Code through the CLI and the mailbox are on a subscription: no per-call spend to cap.
    priced = config.planner_active and config.planner.provider not in UNPRICED_PROVIDERS
    if priced and config.budget.max_usd is None:
        raise CampaignStartError(
            "a campaign spends money unattended: give it a hard cap with --max-usd N")
    if priced and not (config.budget.usd_per_m_input or config.budget.usd_per_m_output):
        raise CampaignStartError(
            "the budget has no prices, so --max-usd would count every call as free: set "
            "budget.usd_per_m_input / usd_per_m_output (the campaign profile does)")


def run_campaign(
    config: HarnessConfig,
    *,
    planner: LLMClient | None = None,
    resume: bool = False,
    quiet: bool = False,
    echo: Callable[[str], None] | None = None,
    env: HOI4Env | None = None,
    until: str | None = None,
    profile: str | Path | None = None,
    lobby_clicker=None,
    briefer: LLMClient | None = None,
    briefing_opener=None,
) -> tuple[RunReport, dict]:
    """Run a campaign to its end date or its first reason to stop.

    Returns the loop's report and a summary dict (``stopped_reason``, the dates, the
    spend, where the files are). Raises ``CampaignStartError`` when the game is not
    ready and ``GameLost`` never: that is a clean stop with a reason. Any other failure is
    written to ``campaign.log`` and the transcript, then raised, so a crash is loud and
    the run can be resumed."""
    _check_ready(config, planner)
    run_dir = Path(config.run_dir)
    run_dir.mkdir(parents=True, exist_ok=True)
    out = echo or (lambda line: None)
    log = CampaignLog(run_dir / CAMPAIGN_LOG, None if quiet else out)
    if profile:
        save_state(run_dir, profile=str(profile))
    # A sleeping or locked PC types into nothing: hold it awake for the whole run (a no-op
    # for a dry run or the fake game), and let go however the run ends.
    with keep_awake_for(config, log.line):
        return _run(config, planner, resume, env, until, run_dir, log, lobby_clicker,
                    briefer, briefing_opener)


def _run(config: HarnessConfig, planner: LLMClient | None, resume: bool, env: HOI4Env | None,
         until: str | None, run_dir: Path, log: CampaignLog,
         lobby_clicker=None, briefer: LLMClient | None = None,
         briefing_opener=None) -> tuple[RunReport, dict]:
    from ..agent.llm import build_llm
    from ..cli import _env_from_config

    if resume:
        switched = load_state(run_dir).get("country")
        if switched and switched != (config.country or "").upper():
            # The player switched country in an earlier stretch of this run (campaign/switch.py).
            log.line(f"resuming as {switched}: the run switched to it from {config.country}")
            config.country = switched
    env = env or _env_from_config(config)
    adapter = env.adapter
    if resume and config.country:
        from .switch import retarget

        retarget(adapter, config.country)
    end = until or config.campaign_until
    tracker = ProgressTracker(run_dir=run_dir, until=end, max_usd=config.budget.max_usd,
                              objective=_objective_label(config))
    env.brief_hooks.append(tracker.brief_lines)
    if getattr(config, "observe_world", False) and env.world is None:
        # The forces, battles and intel picture from the newest save (world.py), as rival runs get.
        from ..world import build_observer

        env.attach_world(build_observer(config, env.index, getattr(adapter, "fake_game", None)))
    from ..cadence import console as _console_of

    channel = _console_of(adapter)
    if channel is not None and hasattr(channel, "late_brief_lines"):
        env.brief_hooks.append(channel.late_brief_lines)
    if config.chat and env.chat is None:
        # #133: `hoi4-harness chat --to <TAG>` reaches the campaign's country. Live 11-29 a
        # campaign with chat on never showed the message: only the co-op path attached it.
        from ..chat import ChatChannel, ChatLog

        tag = (config.country or "LLM").upper()
        env.attach_chat(ChatChannel(ChatLog(config.chat_path), tag, run_dir / "chat_seen.json"))
        log.line(f"chat: on for {tag} (hoi4-harness chat --to {tag} \"...\"); a direct "
                 "message wakes the model")
    watchdog = getattr(adapter, "watchdog", None)
    patient = getattr(adapter, "patient_focus", None)
    if patient is not None:
        patient.log = log.line
    sleep = getattr(getattr(adapter, "fake_game", None), "sleep", None) or time.sleep
    cap = f"${config.budget.max_usd:.2f}" if config.budget.max_usd else "none"
    log.line(f"campaign {'resumed' if resume else 'started'}: {config.country or '?'} until {end}, "
             f"cap {cap}, model {config.planner.model}")
    brief_run, first = _start_briefing(config, planner, briefer, env, run_dir, log, resume,
                                       briefing_opener)
    _choose_path(config, planner, env, run_dir, log, clicker=lobby_clicker, pause=sleep,
                 briefing=first[0] if first else None, resume=resume)
    try:
        begin(env, config, log, sleep=sleep, run_dir=run_dir)
    except (CampaignStartError, GameLost) as exc:
        log.line(f"cannot start: {exc}")
        raise
    if watchdog is not None:
        watchdog.reset()
    save_state(run_dir, save_dir=str(_save_dir(config) or ""))
    supervisor = CampaignSupervisor(config, env, tracker, log, run_dir, watchdog)
    env.brief_hooks.append(supervisor.mission_brief_lines)
    env.brief_hooks.append(supervisor.rules_brief_lines)
    supervisor.briefing = brief_run
    supervisor.sleep = sleep
    if config.campaign_on_memory == "restart":
        from .restart import build_for_run

        supervisor.restarter = build_for_run(
            config, adapter, log.line, lambda: load_state(run_dir),
            lambda **kw: save_state(run_dir, **kw), _save_dir(config))
        if supervisor.restarter is None:
            log.line("campaign_on_memory = restart, but there is no live game to restart here: "
                     "the guard will stop the run as `stop` does")
    loop = AgentLoop(
        env=env,
        planner=planner if planner is not None
        else (build_llm(config.planner) if config.planner_active else None),
        config=config,
        memory=Memory.load(run_dir / "memory.json") if resume else Memory(),
        transcript_path=run_dir / "transcript.jsonl",
        resume=resume,
        progress=None,
        supervisor=supervisor,
    )
    supervisor.loop = loop
    routine = getattr(config, "routine_planner", None)
    if routine is not None and routine.provider and config.planner_active and planner is None:
        loop.routine_planner = build_llm(routine)
        log.line(f"tiered wakes: routine wakes on {routine.model}, critical ones on "
                 f"{config.planner.model}")
    if first:
        loop.memory.briefing = first[0]
    env.brief_hooks.append(supervisor.guidance.brief_lines)
    if hasattr(adapter, "interrupt"):
        chat = env.chat
        if chat is None:
            adapter.interrupt = supervisor.guidance.waiting
        else:
            # A direct chat message ends the wait as guidance does (#133). Both are asked, so
            # neither hides the other's news.
            def interrupt(guide=supervisor.guidance.waiting, talk=chat.waiting) -> bool:
                return bool(guide()) | bool(talk())
            adapter.interrupt = interrupt
    if resume and loop.report.resumed_from:
        log.line(f"resuming: {loop.report.turns} turns already played, "
                 f"${loop.budget.spend.usd:.2f} already spent")
    try:
        report = loop.run(config.turns, until=end)
        if report.reached_end_date:
            supervisor.final_save(report.end_date)
    except Exception as exc:
        log.line(f"CRASH: {type(exc).__name__}: {exc}")
        loop.transcript.write("crash", error=f"{type(exc).__name__}: {exc}",
                              trace=traceback.format_exc(limit=8))
        raise
    finally:
        loop.memory.save(run_dir / "memory.json")
        if supervisor.saves is not None:
            try:
                supervisor.saves.prune()     # the last save is on disk by now: claim it, trim
                supervisor.note_rule()
            except OSError:
                pass
    try:
        # The last turn's end state, which no turn start saw: the series ends where the run did.
        tracker.record(env.read_state(), loop.budget.summary(), report.turns)
    except Exception as exc:  # noqa: BLE001 - the game may be the reason the run stopped
        log.line(f"no final sample: {type(exc).__name__}: {exc}")
    reason = report.stopped_reason or (
        "reached the end date" if report.reached_end_date else "ran out of turns")
    log.line(f"STOP: {reason} at {report.end_date or '?'}; spent ${loop.budget.spend.usd:.2f}")
    save_state(run_dir, stopped_reason=report.stopped_reason, stopped_at=report.end_date,
               reached_end_date=report.reached_end_date)
    if report.stopped_reason or not report.reached_end_date:
        for line in resume_lines(run_dir, config.save_dir and Path(config.save_dir)
                                 or _save_dir(config)):
            log.line(line)
    summary = {
        "stopped_reason": report.stopped_reason, "reached_end_date": report.reached_end_date,
        "end_date": report.end_date, "start_date": report.start_date, "turns": report.turns,
        "spend": report.spend, "run_dir": str(run_dir),
        "days_played": days_between(report.start_date, report.end_date),
    }
    return report, summary


def resume_command(run_dir: Path, profile: str | None = None) -> str:
    """The exact line that continues a stopped run (docs/campaign.md)."""
    return (f"hoi4-harness play --campaign --live --resume --profile {profile or '<profile.json>'} "
            f"--run-dir {run_dir} --max-usd <N more if the budget was the reason>")


def resume_lines(run_dir: Path, save_dir: Path | None) -> list[str]:
    """Where a stopped run can be picked up: the newest harness save and the command."""
    tracker = SaveTracker(run_dir, save_dir, 1)
    tracker.collect()
    latest = tracker.latest()
    state = load_state(run_dir)
    where = (f"load the recovery save {latest['name']} (taken at {latest.get('date') or '?'}) in "
             f"{save_dir}" if latest else "no recovery save of this run is on disk: "
             "continue the game as it is if it is still open")
    return [f"RESUME: {where}; pause it, bring the game window to the front, then run: "
            + resume_command(run_dir, state.get("profile"))]


def _objective_label(config: HarnessConfig) -> str:
    text = (config.objective or "").strip().partition(":")[0].rstrip(".")
    return text[:80] if text else "conquer the world"
