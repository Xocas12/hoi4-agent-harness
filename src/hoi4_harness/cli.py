"""Command line entry point.

Play a game against LLM countries (README.md, docs/play-ai.md):

    hoi4-harness play-ai --me GER --ai SOV --start 1936   set up, plan, launch HOI4, tidy up after
    hoi4-harness doctor                     what is installed and reachable
    hoi4-harness platform                   where the game, its user folder and logs are found
    hoi4-harness control                    print a control profile (docs/control-levels.md)
    hoi4-harness chat --to SOV "..."        talk to the LLM countries from a terminal
    hoi4-harness clock state                the session's game clock, through the command DLL
    hoi4-harness debrief                    after a game: each LLM country says what it was doing
    hoi4-harness cost / speed5              tokens per role, and how close a run came to speed 5

Offline, with no game and no account:

    hoi4-harness play --turns 20            the agent loop against a mock game and a scripted model
    hoi4-harness actions                    the agent's vocabulary
    hoi4-harness observe                    one situation brief, then exit
    hoi4-harness replay run.jsonl --turn 3  rebuild a turn's prompt, compare models
    hoi4-harness eval economy_ramp          run a scenario and score it
    hoi4-harness eval --no-llm              score every scenario on reflexes alone
    hoi4-harness compare economy_ramp       the same scenario across models, one table
    hoi4-harness measure --campaign wartime_1939_1941   brief size and wake rate in a war
    hoi4-harness experiment defensive_war   model-only vs AI-only vs hybrid, same seeds
    hoi4-harness tactics run hold_line --controller scripted --seeds 20   tactical simulator (#85)

Reading an install, a playset or a save:

    hoi4-harness index --game-dir PATH      what countries and focuses a playset defines
    hoi4-harness paths --country GER        the AI behaviour rule options and focus branches
    hoi4-harness mod-actions --country GER  what a country can do in a playset, and what its mods are
    hoi4-harness mod-atlas --out DIR        every custom window, button and decision, as pages
    hoi4-harness verify-bridge              check the mod's tokens against an install and a log
    hoi4-harness save-inspect               what a save contains, for mapping it
    hoi4-harness map --state 141            where a state or province is, in map pixels
    hoi4-harness mod-directives --tags ...  regenerate the mod's per-target directives
    hoi4-harness mod-probe                  regenerate the focus/research probe from the install

Fake game only. These drove a real game with keys and clicks, which the no-input rule removed
(docs/no-input.md, #568): on a real game they refuse.

    hoi4-harness play --headless --fake-game   the headless loop against a fake game
    hoi4-harness fakegame                   a fake game as its own process (play --fake-game-files)
    hoi4-harness headless-check             what headless play rests on, against a fake game
    hoi4-harness play --handover / handover co-op handover queue, against a fake game
    hoi4-harness check-scripts              pre-flight the click scripts of the fake game
    hoi4-harness calibrate --fake-game      screen coordinates for the click adapters

Everything except play-ai defaults to the mock adapter and the scripted model, so a fresh clone
does something useful with no API key and no game installed.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import sys
import threading
import time
from contextlib import nullcontext
from pathlib import Path

from . import __version__, cadence, paths
from .actions import catalog
from .adapters import ADAPTERS, build_adapter
from .agent.llm import PROVIDERS, build_llm
from .agent.loop import AgentLoop
from .agent.memory import Memory
from .calibration import DEFAULT_FILENAME, DEFAULT_TARGETS
from .config import HarnessConfig, RetiredConfigKey
from .confirm import TerminalConfirmer
from .control import ALIASES, ControlError
from .env import HOI4Env
from .eval.runner import PlaysetMismatch
from .guidance import LEVELS as guide_levels
from .guidance import available as guidance_packs
from .keepawake import keep_awake_for
from .replay import ReplayError, list_turns, replay_turn
from .skills import SkillError


def _read_control_map(value: str):
    """``--control-map``: a JSON or TOML file, inline JSON, or ``domain=controller,...``."""
    path = Path(value)
    if path.suffix.lower() in (".json", ".toml") and path.exists():
        text = path.read_text(encoding="utf-8")
        if path.suffix.lower() == ".toml":
            from . import tomlcompat

            data = tomlcompat.loads(text)
        else:
            data = json.loads(text)
        return data.get("control", data) if isinstance(data, dict) else data
    if value.lstrip().startswith("{"):
        return json.loads(value)
    return value


def _apply_setup_file(config: HarnessConfig, args: argparse.Namespace) -> None:
    """``--setup FILE``: what the setup window would run (setup_model.py). The flags come after."""
    from .setup_model import Setup

    try:
        setup = Setup.load(Path(args.setup))
    except (FileNotFoundError, ValueError) as exc:
        raise SystemExit(f"--setup: {exc}") from exc
    problems = setup.problems()
    if problems:
        raise SystemExit("--setup: " + " ".join(problems))
    setup.apply_to(config)


#: ``--player-<flag> TAG=VALUE`` -> the key in HarnessConfig.rival_players.
_PLAYER_FLAGS = (("player_provider", "provider"), ("player_model", "model"),
                 ("player_base_url", "base_url"), ("player_key_env", "api_key_env"),
                 ("player_max_usd", "max_usd"), ("player_instruction", "instruction"),
                 ("player_price", "price"))


def _apply_player_flags(config: HarnessConfig, args: argparse.Namespace) -> None:
    """Per-country settings from the flags, and the run-wide model flags laid over the countries
    a ``--setup`` file listed (a flag beats the file)."""
    players = config.rival_players
    for attr, key in (("provider", "provider"), ("model", "model"), ("base_url", "base_url")):
        if getattr(args, attr, None):
            for row in players.values():
                row[key] = getattr(args, attr)
                if attr == "provider":
                    row.pop("model", None)
                    row["base_url"] = getattr(args, "base_url", None) or ""
                    row.pop("api_key_env", None)
    if getattr(args, "max_usd", None) is not None:
        for row in players.values():
            row.pop("max_usd", None)
    for attr, key in _PLAYER_FLAGS:
        for item in getattr(args, attr, None) or []:
            tag, sep, value = item.partition("=")
            tag = tag.strip().upper()
            if not sep or not tag:
                raise SystemExit(f"--{attr.replace('_', '-')} wants TAG=VALUE, not {item!r}")
            row = players.setdefault(tag, {})
            try:
                if key == "max_usd":
                    row[key] = float(value)
                elif key == "price":
                    low, _, high = value.partition(",")
                    row["usd_per_m_input"], row["usd_per_m_output"] = float(low), float(high or 0)
                else:
                    row[key] = value
            except ValueError:
                raise SystemExit(f"--{attr.replace('_', '-')} {item!r}: not a number") from None


#: Flags deleted in #586 with the menu walks they started (an agent does not click, #568). Each
#: still parses, so its user gets this sentence instead of argparse's "unrecognized arguments".
RETIRED_FLAGS: dict[str, str] = {
    "--lobby-rule": "the harness no longer clicks the path's rule into the lobby",
    "--lobby-scan": "the harness no longer reads and clicks the Custom Game Rules window",
    "--lobby-calibrate": "the harness no longer reads and clicks the Custom Game Rules window",
    "--new-game": "the harness no longer walks from the main menu to the lobby",
}


class _RetiredFlag(argparse.Action):
    """A flag deleted in #586: using it stops with what replaced it (no input is sent)."""

    def __init__(self, option_strings, dest, why: str = "", **kwargs):
        kwargs.update(nargs=0, default=argparse.SUPPRESS, help=argparse.SUPPRESS)
        super().__init__(option_strings, dest, **kwargs)
        self.why = why

    def __call__(self, parser, namespace, values, option_string=None):
        parser.exit(2, f"{option_string} was removed in #586: {self.why}, because an agent does "
                       "not click (#568). Set the lobby yourself, or load a save with no input: "
                       "`play-ai --continue-save [SAVE]`. See docs/no-input.md\n")


def _retired_flags(parser: argparse.ArgumentParser, flags: dict[str, str]) -> None:
    for flag, why in flags.items():
        parser.add_argument(flag, dest=f"_retired_{flag.strip('-').replace('-', '_')}",
                            action=_RetiredFlag, why=why)


def _config_from_args(args: argparse.Namespace) -> HarnessConfig:
    # Precedence, lowest first: defaults -> environment -> profile file -> flags.
    profile = getattr(args, "profile", None)
    config = HarnessConfig.from_file(profile) if profile else HarnessConfig.from_env()
    if getattr(args, "setup", None):
        _apply_setup_file(config, args)
    if getattr(args, "adapter", None):
        config.adapter = args.adapter
    if getattr(args, "provider", None):
        config.planner.switch_provider(args.provider)
    if getattr(args, "model", None):
        config.planner.model = args.model
    if getattr(args, "base_url", None):
        config.planner.base_url = args.base_url
    if getattr(args, "effort", None):
        config.planner.effort = args.effort
    if getattr(args, "turns", None):
        config.turns = args.turns
    if getattr(args, "days", None):
        config.days_per_turn = args.days
    if getattr(args, "max_usd", None) is not None:
        config.budget.max_usd = args.max_usd
    if getattr(args, "live", False):
        config.dry_run = False
    if getattr(args, "no_window_guard", False):
        config.enforce_window_focus = False
    if getattr(args, "advisor", False):
        config.advisor = True
    if getattr(args, "handover", False):
        config.handover = True
    if getattr(args, "handover_mode", None):
        config.handover_mode = args.handover_mode
        config.handover = True
    if getattr(args, "handover_hotkey", None):
        config.handover_hotkey = args.handover_hotkey
    if getattr(args, "handover_idle_seconds", None) is not None:
        config.handover_idle_seconds = args.handover_idle_seconds
    if getattr(args, "human", None):
        config.human_domains = [d.strip() for d in args.human.split(",") if d.strip()]
    if getattr(args, "mp_human", None):
        config.mp_human_tags = [t.strip().upper() for t in args.mp_human.split(",") if t.strip()]
        config.multiplayer = True
    if getattr(args, "mp_client", False):
        config.multiplayer = True
        config.clock_owner = "player"
    if getattr(args, "run_dir", None):
        config.run_dir = Path(args.run_dir)
    if getattr(args, "guidance", None):
        config.guidance = args.guidance
    if getattr(args, "guide_level", None):
        config.guide_level = args.guide_level
    if getattr(args, "skill_names", None):
        config.skills = [*config.skills, *args.skill_names]
    if getattr(args, "skills_dirs", None):
        config.skills_dirs = [Path(d) for d in args.skills_dirs]
    if getattr(args, "system_prompt", None):
        config.system_prompt_path = Path(args.system_prompt)
    if getattr(args, "objective", None):
        config.objective = args.objective
    if getattr(args, "actions", None):
        config.enabled_actions = [name.strip() for name in args.actions.split(",") if name.strip()]
    if getattr(args, "without", None):
        config.disabled_actions = [name.strip() for name in args.without.split(",") if name.strip()]
    if getattr(args, "allow_all", False):
        config.require_confirmation = False
    if getattr(args, "no_reflex", False):
        config.reflex_enabled = False
    if getattr(args, "player_clock", False):
        config.clock_owner = "player"
    if getattr(args, "no_llm", False):
        config.planner_enabled = False
    if getattr(args, "country", None):
        config.country = args.country.upper()
    if getattr(args, "start_date", None):
        config.start_date = args.start_date
    if getattr(args, "seed", None) is not None:
        config.seed = args.seed
    if getattr(args, "game_dir", None):
        config.game_dir = Path(args.game_dir)
    if getattr(args, "no_dlc", False):
        config.dlcs = []
    elif getattr(args, "dlcs", None):
        config.dlcs = list(args.dlcs)
    if getattr(args, "user_dir", None):
        config.user_dir = Path(args.user_dir)
    if getattr(args, "log_path_arg", None):
        config.log_path = Path(args.log_path_arg)
    if getattr(args, "mods", None):
        config.mod_dirs = [Path(m) for m in args.mods]
    if getattr(args, "mod_context", False):
        config.mod_context = True
    if getattr(args, "fetch_workshop", False):
        config.mod_context_fetch = True
    if getattr(args, "operational_control", None):
        config.operational_control = args.operational_control
    if getattr(args, "script", None):
        config.planner.extra["script"] = args.script
    if getattr(args, "headless", False):
        config.adapter = "headless"
    if getattr(args, "headless_clock", None):
        config.headless_clock = args.headless_clock
    if getattr(args, "headless_reader", None):
        config.headless_reader = args.headless_reader
    if getattr(args, "save_days", None) is not None:
        config.headless_save_days = args.save_days
    if getattr(args, "telemetry_hours", None) is not None:
        config.telemetry_hours = args.telemetry_hours
    if config.telemetry_hours is not None:
        try:
            config.telemetry_hours = cadence.validate(config.telemetry_hours)
        except ValueError as exc:
            raise ControlError(str(exc)) from None
    if getattr(args, "fake_game", False) or getattr(args, "fake_game_dir", None):
        config.fake_game = True
    if getattr(args, "fake_game_dir", None):
        config.fake_game_dir = Path(args.fake_game_dir)
    if getattr(args, "fake_game_files", None):
        config.fake_game_files = Path(args.fake_game_files)
    if getattr(args, "campaign_mode", False):
        config.campaign = True
    if getattr(args, "until", None):
        config.campaign_until = args.until
    if getattr(args, "choose_path", False):
        config.campaign_choose_path = True
    if getattr(args, "briefing_flag", False):
        config.campaign_briefing = True
    if getattr(args, "rebrief", None):
        config.campaign_rebrief = [x.strip() for x in args.rebrief.split(",") if x.strip()]
        config.campaign_briefing = True
    if getattr(args, "briefing_web", False):
        config.briefing_web_search = True
    spec = getattr(args, "control", None)
    if spec:
        if "=" in spec or spec in ALIASES:
            config.control = spec            # a control map: --control focus=llm,research=script
        elif spec in ("game_ai", "llm"):
            config.campaign_control = spec
        else:
            raise SystemExit(f"play: --control wants game_ai, llm, economy, sovereign or domain=controller "
                             f"pairs (focus=llm,research=script), not {spec!r}")
    if getattr(args, "control_map", None):
        config.control = _read_control_map(args.control_map)
    if getattr(args, "steer", None):
        config.steer = args.steer
    if getattr(args, "army_controller", None):
        config.army_controller = args.army_controller
    if getattr(args, "allow_contested", False):
        config.allow_contested = True
    if getattr(args, "campaign_input", None):
        config.campaign_input = args.campaign_input
    if getattr(args, "no_human_ai", False):
        config.campaign_human_ai = False
    if getattr(args, "no_verify_ai", False):
        config.campaign_verify_ai = False
    config.control_map()        # a map that cannot be honoured stops here, with the reason
    if config.campaign:
        from .campaign.setup import apply_defaults

        apply_defaults(config)
    if getattr(args, "rival", None):
        config.rival = args.rival.upper()
    if getattr(args, "rival_act_when", None):
        config.rival_act_when = args.rival_act_when
    if getattr(args, "transport", None):
        config.console_transport = args.transport
    if getattr(args, "inbox_dir", None):
        config.inbox_dir = Path(args.inbox_dir)
    for item in getattr(args, "rival_share", None) or []:
        tag, _, weight = item.partition("=")
        try:
            config.rival_shares[tag.strip().upper()] = float(weight)
        except ValueError:
            raise SystemExit(f"play: --rival-share wants TAG=WEIGHT (FRA=2), not {item!r}") from None
    if getattr(args, "rival_window_cap", None) is not None:
        config.rival_window_cap = args.rival_window_cap
    if getattr(args, "rival_paused_seconds", None) is not None:
        config.rival_paused_seconds = args.rival_paused_seconds
    if getattr(args, "rival_idle_seconds", None) is not None:
        config.rival_idle_seconds = args.rival_idle_seconds
    if getattr(args, "rival_start_wait", None) is not None:
        config.rival_start_wait_minutes = args.rival_start_wait
    if getattr(args, "rival_exit_wait", None) is not None:
        config.rival_exit_wait_seconds = args.rival_exit_wait
    if getattr(args, "fake_human_script", None):
        config.fake_human_script = Path(args.fake_human_script)
    if getattr(args, "instruction", None):
        config.instruction = args.instruction
    _apply_player_flags(config, args)
    if config.rival:
        from .rival.setup import RivalConfigError
        from .rival.setup import apply_defaults as apply_rival

        try:
            apply_rival(config)
        except RivalConfigError as exc:
            raise SystemExit(f"play: {exc}") from exc
    if getattr(args, "mailbox", None) is not None:
        config.planner.switch_provider("mailbox")
        if args.mailbox:
            config.planner.extra["mailbox_dir"] = args.mailbox
    if config.planner.provider == "mailbox" and not config.planner.extra.get("mailbox_dir"):
        config.planner.extra["mailbox_dir"] = str(Path(config.run_dir) / "mailbox")
    if getattr(args, "mailbox_timeout", None):
        config.planner.extra["mailbox_timeout_minutes"] = args.mailbox_timeout
    if config.fake_game or config.fake_game_files:
        # A fake game has no window to focus and nothing a keystroke can hurt, so
        # it is the one target where --live is the point, not a risk.
        config.adapter, config.dry_run = "headless", False
    return config


def _env_from_config(config: HarnessConfig) -> HOI4Env:
    """The environment, with the playset's identifier index when one is configured."""
    return HOI4Env(build_adapter(config), config, index=config.build_index())


def _renderer_line(config: HarnessConfig) -> str:
    """The renderer pdx_settings.txt names. OpenGL leaks 20-32 GB an hour in HOI4 1.20 (#157)."""
    from .campaign.preflight import renderer_check

    try:
        user = config.user_dir if config.user_dir is not None else paths.find_game_dir()
    except Exception as exc:  # noqa: BLE001 - doctor reports, never raises
        return f"unknown ({type(exc).__name__}: {exc})"
    if user is None:
        return "unknown -- no Hearts of Iron IV user folder found (pass --user-dir)"
    check = renderer_check(user)
    if check.status == "FAIL":
        return f"opengl -- LEAKS 20-32 GB an hour (issue #157). {check.detail.split('Fix: ', 1)[-1]}"
    return check.detail


def cmd_doctor(args: argparse.Namespace) -> int:
    config = _config_from_args(args)
    print(f"hoi4-agent-harness {__version__}")
    print(f"python           {sys.version.split()[0]}")
    print(f"adapter          {config.adapter}")
    planner = f"{config.planner.provider}:{config.planner.model}"
    print(f"planner          {planner if config.planner_enabled else 'disabled (reflex only)'}")
    print(f"control          {config.control_map().describe_short()}")
    print(f"dry run          {config.dry_run}")
    print(f"clock owner      {config.clock_owner}")
    print(f"guidance         {config.system_prompt_path or config.guidance}")
    print(f"confirm gate     {config.require_confirmation}")
    budget = config.budget
    if config.planner_enabled and config.planner.provider != "scripted" and not (
        budget.usd_per_m_input or budget.usd_per_m_output
    ):
        print("pricing          UNSET -- spend will read $0.00; set HOI4_USD_PER_M_INPUT/OUTPUT")
    elif budget.usd_per_m_input or budget.usd_per_m_output:
        cached = budget.usd_per_m_cached_input
        print(
            f"pricing          ${budget.usd_per_m_input}/M in, ${budget.usd_per_m_output}/M out, "
            + (f"${cached}/M cache read" if cached is not None else "cache reads at the input rate")
        )

    print(f"renderer         {_renderer_line(config)}")

    for module, extra in (
        ("anthropic", "anthropic"),
        ("openai", "openai"),
        ("google.genai", "google"),
        ("mss", "screen"),
    ):
        try:
            __import__(module)
            print(f"  [x] {module}")
        except ImportError:
            print(f"  [ ] {module}  (pip install 'hoi4-agent-harness[{extra}]')")

    try:
        from .adapters.window import check_focus

        focus = check_focus(config.window_title)
        if focus.supported:
            print(f"game focused     {focus.focused}" + (f" ({focus.title})" if focus.title else ""))
        else:
            print(f"game focused     unknown -- {focus.reason}")
    except Exception as exc:  # noqa: BLE001 - doctor reports, never raises
        print(f"game focused     check failed: {exc}")

    try:
        adapter = build_adapter(config)
        info = adapter.info()
        print(f"adapter ok       {info.name}: read={info.readable} write={info.writable}")
        print(f"                 {info.notes}")
    except Exception as exc:  # noqa: BLE001 - doctor reports, never raises
        print(f"adapter FAILED   {type(exc).__name__}: {exc}")
        return 1
    return 0


def cmd_actions(args: argparse.Namespace) -> int:
    if args.json:
        print(json.dumps([spec.__dict__ for spec in catalog.ACTIONS], indent=2, default=str))
        return 0
    for spec in catalog.ACTIONS:
        flag = " [confirm]" if spec.requires_confirmation else ""
        required = ", ".join(spec.parameters.get("required", []))
        print(f"{spec.name}{flag}  ({spec.category})")
        print(f"    {spec.description}")
        print(f"    required: {required or '-'}")
    return 0


def cmd_observe(args: argparse.Namespace) -> int:
    config = _config_from_args(args)
    try:
        env = _env_from_config(config)
        observation = env.reset()
    except (FileNotFoundError, RuntimeError) as exc:
        print(f"observe: {exc}", file=sys.stderr)
        return 1
    print(observation.brief)
    return 0


def cmd_campaign(args: argparse.Namespace, config: HarnessConfig) -> int:
    """``play --campaign``: the unattended run (docs/campaign.md)."""
    from .adapters.base import GameLost
    from .campaign.runner import CampaignStartError, run_campaign

    def echo(line: str) -> None:
        print(line, file=sys.stderr)

    try:
        _, summary = run_campaign(config, resume=bool(getattr(args, "resume", False)),
                                  quiet=args.quiet, echo=echo,
                                  profile=getattr(args, "profile", None))
    except CampaignStartError as exc:
        print(f"campaign: {exc}", file=sys.stderr)
        return 2
    except GameLost as exc:
        print(f"campaign: {exc}", file=sys.stderr)
        return 1
    except (FileNotFoundError, RuntimeError, ValueError) as exc:
        print(f"campaign: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 3
    print(json.dumps(summary, indent=2, default=str))
    return 0 if summary["reached_end_date"] else 1


def cmd_rival(args: argparse.Namespace, config: HarnessConfig) -> int:
    """``play --rival TAG``: steer an AI country in the person's single-player game."""
    from .adapters.base import GameLost
    from .rival.runner import RivalStartError, run_rival

    def echo(line: str) -> None:
        print(line, file=sys.stderr)

    from .players import RunMark

    try:
        with RunMark(_run_tags(config), _player_describe(config), config.run_dir):
            _, summary = run_rival(config, resume=bool(getattr(args, "resume", False)),
                                   quiet=args.quiet, echo=echo, until=getattr(args, "until", None))
    except RivalStartError as exc:
        print(f"rival: {exc}", file=sys.stderr)
        return 2
    except GameLost as exc:
        print(f"rival: {exc}", file=sys.stderr)
        return 1
    except (FileNotFoundError, RuntimeError, ValueError) as exc:
        print(f"rival: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 3
    print(json.dumps(summary, indent=2, default=str))
    return 0 if summary["reached_end_date"] or not summary["stopped_reason"] else 1


def cmd_campaign_check(args: argparse.Namespace) -> int:
    """``campaign-check``: the unattended-night preflight, nothing touched (docs/campaign.md)."""
    from .campaign.preflight import FAIL, WARN, run_checks

    config = _config_from_args(args)
    checks = run_checks(config, user_dir=Path(args.user_dir) if args.user_dir else None,
                        max_usd=args.max_usd)
    for check in checks:
        print(check.line())
    fails = sum(c.status == FAIL for c in checks)
    warns = sum(c.status == WARN for c in checks)
    print(f"{len(checks)} checks: {fails} FAIL, {warns} WARN")
    return 1 if fails else 0


def cmd_ai_intent(args: argparse.Namespace) -> int:
    """#234: the game's AI's plans in a save, named by the calibrated type table."""
    from . import ai_intent as AI
    from .world_full import country_order

    if args.calibration_lines:
        print("\n".join(AI.calibration_lines()))
        return 0
    if not args.save:
        print("ai-intent: --save PATH is needed", file=sys.stderr)
        return 1
    from .shared_read import text_shared

    text = text_shared(Path(args.save))          # a save: never in the game's way (#1554)
    version = AI.save_version(text) or "unknown"
    order = country_order(text)
    if args.calibrate:
        table = AI.calibrate(text, order=order)
        if not table:
            print(f"ai-intent: no planted weights found on {AI.CALIBRATION_HOST}; run the "
                  "--calibration-lines in the console, save, and pass that save", file=sys.stderr)
            return 1
        AI.save_types(version, table)
        missing = sorted(set(AI.CALIBRATED) - set(table.values()))
        print(f"calibrated {len(table)} types for {version}: " + ", ".join(
            f"{k}={v}" for k, v in sorted(table.items()))
              + (f"; not seen: {', '.join(missing)}" if missing else ""))
        return 0
    types = AI.load_types(version)
    found = AI.plans(text, args.tag, order, types)
    if not types:
        print(f"(no type table for {version}: numbers only; run --calibrate first)")
    for plan in sorted(found, key=lambda p: -p.value)[: args.limit]:
        print(f"{plan.kind:24} {plan.target} {plan.value}")
    return 0


def cmd_sensing_audit(args: argparse.Namespace) -> int:
    """#234 item 7: the save facts each wake's brief left out."""
    from .adapters.savegame import find_save_dir
    from .sensing_audit import audit, render

    run_dir = Path(args.run_dir)
    if not (run_dir / "transcript.jsonl").exists():
        print(f"sensing-audit: {run_dir} has no transcript.jsonl", file=sys.stderr)
        return 1
    save_dir = Path(args.save_dir) if args.save_dir else find_save_dir()
    if save_dir is None:
        print("sensing-audit: no save folder (--save-dir)", file=sys.stderr)
        return 1
    text = render(audit(run_dir, save_dir, args.country, limit=args.limit))
    out = run_dir / "sensing-audit.md"
    out.write_text(text, encoding="utf-8")
    print(text if args.print_report else f"wrote {out}")
    return 0


def cmd_bench(args: argparse.Namespace) -> int:
    """Step 1 of the plan: fixed saves, the model against the game's AI alone (bench.py)."""
    from . import bench as BN

    runs = Path(args.runs)
    if args.report:
        print(BN.report(BN.read_results(runs)))
        return 0
    # #586: each scenario relaunched the game and loaded its save by click (GameRestarter.load),
    # which is gone with the rest of the menu walks: an agent does not click (docs/no-input.md).
    print("bench: the game is no longer relaunched and loaded by click (an agent does not click, "
          "#568), and the campaign route it drove needs input on a real game; nothing run. The "
          "runnable benchmark is `hoi4-harness bench-live` (#572, docs/benchmark.md): play-ai "
          "--continue-save loads each save, the command DLL runs the clock")
    return 2


def cmd_soak(args: argparse.Namespace) -> int:
    """``soak``: a game from a save to an end date in as many legs as it takes (#654)."""
    from . import soak

    return soak.main(args.rest)


def cmd_bench_live(args: argparse.Namespace) -> int:
    """``bench-live``: the LLM against the plain game AI over seeds, with no input (#572)."""
    from . import bench_live

    return bench_live.main(args.rest)


def cmd_night(args: argparse.Namespace) -> int:
    """Step 5 of the plan: keep a campaign going overnight (night.py)."""
    import subprocess as _sp

    from . import night as NT
    from .adapters.savegame import find_save_dir
    from .campaign.watch import process_pids
    from .rival.safety import system_input_watch

    config = HarnessConfig.from_file(args.profile)
    config.dry_run = False
    if args.game_dir:
        config.game_dir = Path(args.game_dir)
    save_dir = Path(config.save_dir) if config.save_dir else find_save_dir()
    run_dir = Path(args.run_dir)
    run_dir.mkdir(parents=True, exist_ok=True)
    log_path = run_dir / "night.log"

    def log(text: str) -> None:
        line = f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {text}"
        print(line, flush=True)
        with open(log_path, "a", encoding="utf-8") as handle:
            handle.write(line + "\n")

    def relaunch(save: Path):
        # #586: the relaunch walked the Load menu by click (GameRestarter, deleted).
        raise RuntimeError(f"the game is no longer relaunched and loaded by click (an agent does "
                           f"not click, #568): load {save.name} yourself, or start the game with "
                           "`play-ai --continue-save`; see docs/no-input.md")

    night = NT.Night(Path(args.profile), run_dir, save_dir, config.game_dir,
                     max_rounds=args.max_rounds, idle_needed=args.idle_minutes * 60)
    watch = system_input_watch()
    seams = NT.Seams(run=lambda cmd: _sp.call(cmd), idle_seconds=watch.idle_seconds,
                     game_running=lambda: bool(process_pids(config.campaign_game_process
                                                            or "hoi4.exe")),
                     relaunch=relaunch, log=log)
    log("night: " + night.go(seams))
    return 0


def cmd_run_check(args: argparse.Namespace) -> int:
    """The patterns that lost the 12-15 runs, found by script in a run folder (runcheck.py)."""
    from . import bench as BN
    from . import runcheck as RC

    run_dir = Path(args.run_dir)
    if not run_dir.is_dir():
        print(f"run-check: {run_dir} is not a folder", file=sys.stderr)     # #895
        return 1
    results = BN.read_results(Path(args.runs) if args.runs else run_dir.parent)
    found = RC.check_run(run_dir, results)
    text = RC.render(run_dir, found, RC.not_run(run_dir, results))
    (run_dir / "review-checks.md").write_text(text, encoding="utf-8")
    print(text)
    return 0


def cmd_review_run(args: argparse.Namespace) -> int:
    """#219: a model reads a finished run and writes mistakes and fixes (review.md)."""
    from .review import DEFAULT_BUDGET, review_run

    client = None
    if not args.digest_only:
        from . import role_models as RM
        from .agent.llm import build_llm
        from .config import LLMConfig
        from .usage_ledger import Recorder, client_hook

        try:
            model = RM.gather(getattr(args, "role_model", None),
                              getattr(args, "models_config", None)).get("judge", args.model)
        except (RM.RoleModelError, OSError, ValueError) as exc:
            print(f"review-run: {exc}", file=sys.stderr)
            return 1
        client = build_llm(LLMConfig(provider=args.provider, model=model,
                                     max_tokens=args.max_tokens))
        if hasattr(client, "on_usage"):     # the claude CLI: its turns go in the run's ledger
            run_dir = Path(args.run_dir)
            client.on_usage = client_hook(Recorder(run_dir, run_dir.name), "judge", model)
    try:
        paths = review_run(Path(args.run_dir), client, digest_only=args.digest_only,
                           budget=args.budget or DEFAULT_BUDGET)
    except FileNotFoundError as exc:
        print(f"review-run: {exc}", file=sys.stderr)
        return 1
    for path in paths:
        print(f"wrote {path}")
    return 0


def cmd_campaign_report(args: argparse.Namespace) -> int:
    from .campaign.report import write_report

    if args.budget:
        from .campaign.budget import load_budget

        try:
            text = load_budget(Path(args.run_dir)).render()
        except FileNotFoundError as exc:
            print(f"campaign-report: {exc}", file=sys.stderr)
            return 1
        print(text)
        if args.out:
            Path(args.out).write_text(text, encoding="utf-8")
        return 0

    try:
        text, path = write_report(Path(args.run_dir), out=Path(args.out) if args.out else None)
    except FileNotFoundError as exc:
        print(f"campaign-report: {exc}", file=sys.stderr)
        return 1
    if args.print_report:
        print(text)
    else:
        print(f"wrote {path}")
    return 0


def _chat_target_note(chat_path: Path, to: str) -> str | None:
    """#898: a line when nobody will read the message: no play-ai session beside the chat file,
    or a tag that is not one of the session's LLM countries."""
    session = Path(chat_path).parent / "session.json"
    try:
        data = json.loads(session.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return (f"note: no play-ai session in {Path(chat_path).parent} (no session.json): nothing "
                "reads this chat file until one starts there")
    except (OSError, ValueError):
        return None
    ais = [str(t).upper() for t in (data.get("ais") or [])] if isinstance(data, dict) else []
    target = str(to or "").upper()
    if ais and target not in ais and target != "GLOBAL":
        return (f"note: {target} is not an LLM country in this session ({', '.join(ais)}): "
                "nobody will answer it")
    return None


def cmd_chat(args: argparse.Namespace) -> int:
    """``chat``: talk to the LLM countries in a single-player game (#133)."""
    from .chat import ChatLog

    log = ChatLog(Path(args.chat) if args.chat else None)
    text = " ".join(args.text).strip()
    if text:
        try:
            sent = log.post("person", args.to, text)
        except ValueError as exc:
            print(f"chat: {exc}", file=sys.stderr)
            return 1
        print(f"#{sent.id} to {sent.to}: {sent.text}")
        note = _chat_target_note(log.path, sent.to)
        if note:
            print(note)
        if not args.follow:
            return 0
    shown = 0
    for message in log.visible_to("person")[-args.last:]:
        print(f"#{message.id} {message.line()}")
        shown = message.id
    if not args.follow:
        if shown == 0:
            print(f"(no messages yet in {log.path})")
        return 0
    print(f"(following {log.path}; Ctrl+C to stop)")
    try:
        while True:
            for message in log.visible_to("person"):
                if message.id > shown:
                    print(f"#{message.id} {message.line()}", flush=True)
                    shown = message.id
            time.sleep(1.0)
    except KeyboardInterrupt:
        return 0


def _user_of_mod_dir(mod_dir) -> Path | None:
    """The user folder an installed mod is in (``<user>/mod/<name>``), or None (#909)."""
    if not mod_dir:
        return None
    folder = Path(mod_dir).resolve()
    if folder.parent.name.lower() != "mod" or not (folder.parent.parent / "dlc_load.json").exists():
        return None
    return folder.parent.parent


def _user_from_mod_dir(mod_dir) -> Path | None:
    """Make the user folder the one ``mod_dir`` is installed in (#909), for this process and every
    lookup in it (HOI4_USER_DIR): a responder started by hand without HOI4_USER_DIR otherwise
    read another folder's dlc_load.json, saves and game.log. Says so when another was named."""
    from . import paths

    named = _user_of_mod_dir(mod_dir)
    override = paths.user_dir_override()
    if named is None or (override is not None and override.resolve() == named):
        return named
    was = paths.find_game_dir()
    if was is not None and was.resolve() != named:
        print(f"baked: the user folder is {named} (the one --mod-dir is in), not {was}", flush=True)
    os.environ[paths.USER_DIR_ENV] = str(named)
    return named


def _session_mods(run_dir: Path, user: Path | None) -> list[Path]:
    """The mods of the playset the session's game loads (#909): the ones play-ai recorded in
    session.json when it set the game up (one folder up from a country's run dir), else the ones
    ``user``'s dlc_load.json enables now. A responder started again later reads the same playset
    as the first one did, whatever dlc_load.json holds by then."""
    try:
        session = json.loads((Path(run_dir).parent / "session.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        session = None
    entries = session.get("mods") if isinstance(session, dict) else None
    if user is None or not isinstance(entries, list):
        return _playset_mods(user)
    from .playset_files import mod_folders_of

    return [f for f in mod_folders_of(user, [str(e) for e in entries]) if f.is_dir()]


def _playset_mods(user: Path | None) -> list[Path]:
    """The mod folders ``user``'s dlc_load.json enables that are on disk, in load order."""
    if user is None:
        return []
    from .playset_files import enabled_mod_dirs

    try:
        return [f for f in enabled_mod_dirs(user)[1] if f.is_dir()]
    except Exception:  # noqa: BLE001 - an unreadable dlc_load.json: the game's own files only
        return []


def playset_refusal(mod_dir: Path, tag: str, user: Path | None, game_dir: Path,
                    live: bool) -> str | None:
    """Wave 3d: why the installed tables do not fit the playset the game will load, or None."""
    if user is None:
        return None
    from .playset_files import check_installed, running_hash

    return check_installed(mod_dir, [tag], running_hash(user, game_dir), live=live)


def _mod_dir_outside_user(mod_dir) -> str | None:
    """Why ``baked`` must not start with this ``--mod-dir`` (#819), before any user folder is
    read: the mod is installed into one user folder while the playset, saves and logs would be
    read from another (HOI4_USER_DIR, else the default lookup). A responder started by hand
    without play-ai's environment did that on the rig and read the default Documents folder."""
    from . import paths

    if not mod_dir or paths.user_dir_override() is not None:
        # play-ai always names the folder (HOI4_USER_DIR) for its children: nothing is looked up
        return None
    folder = Path(mod_dir).resolve().parent.parent          # <user>/mod/llm_bridge
    if any(Path(p).resolve() == folder for p in paths.game_dirs()):
        return None
    return (f"--mod-dir {mod_dir} is not in the default user folder, which this responder would "
            "look up and read the playset, saves and logs from (HOI4_USER_DIR is not set). Start "
            f"responders through play-ai, or set HOI4_USER_DIR to {folder}.")


def cmd_baked(args: argparse.Namespace) -> int:
    """``baked``: write a plan for an LLM country and compile it into the mod (docs/baked-plan.md)."""
    from . import baked, paths
    from .agent.llm.claude_cli import ClaudeCliClient

    tag = args.tag.upper()
    from .startup_clock import Timeline

    # #823: process start to the chat open, stage by stage (the start log's "startup:" line)
    clock = args._startup = Timeline(tag)
    clock.mark("imports")
    llm_tags = [t.strip().upper() for t in (args.llm_tags or "").split(",") if t.strip()]
    if args.no_person:
        person = None
        others = [t for t in llm_tags if t != tag]
        player = others[0] if others else "NONE"     # the tree's name and the world's "other"
    elif args.player:
        person = player = args.player.upper()
    elif args.remove:
        person = player = None
    else:
        print("baked: pass --player TAG (the person's country) or --no-person", file=sys.stderr)
        return 2
    refused = _mod_dir_outside_user(args.mod_dir)
    if refused:
        print(f"baked: {refused}", file=sys.stderr)
        return 2
    _user_from_mod_dir(args.mod_dir)
    user = paths.find_game_dir()
    mod_dir = Path(args.mod_dir) if args.mod_dir else (user / "mod" / "llm_bridge" if user else None)
    if args.remove:
        if mod_dir is None:
            print("baked: the game's user folder was not found; pass --mod-dir", file=sys.stderr)
            return 1
        for path in baked.uninstall(mod_dir):
            print(f"removed {path}")
        return 0
    if mod_dir is None or not mod_dir.exists():
        print(f"baked: no installed llm_bridge mod at {mod_dir}; run scripts/live_setup.py "
              "prepare --apply first", file=sys.stderr)
        return 1
    run_dir = Path(args.run_dir or f"runs/baked-{tag.lower()}")
    was = baked.saved_start(run_dir)
    if args.new or (was is not None and was != args.start and not args.plan_file):
        # A new game (#384): the last one's timeline, chat refusals, live rules, front history and
        # the rest of the run dir move aside before any reader opens them; its plan as well.
        from .matchup_aside import KEEP_IN_COUNTRY, set_aside_matchup

        aside = set_aside_matchup(run_dir, "a new game (baked --new)" if args.new else
                                  f"a new game: the {args.start} start, not the {was} one",
                                  keep=KEEP_IN_COUNTRY)
        if aside is not None:
            print(f"the last game's files in {run_dir} are set aside in {aside.folder}", flush=True)
            if aside.failed:
                print(f"could not be moved (in use): {', '.join(aside.failed)}", flush=True)
    # The playset the game will load (wave 3d): the mods dlc_load.json enables, in order, so the
    # index and every table built from it are the merged playset's (llm_bridge is not among them).
    mod_folders = _session_mods(run_dir, user)
    channel = (baked.offline_channel(Path(args.game_dir), tag, mod_folders) if mod_folders
               else baked.offline_channel(Path(args.game_dir), tag))
    clock.mark("playset index")
    from . import role_models as RM

    try:
        writer = RM.gather(getattr(args, "role_model", None),
                           getattr(args, "models_config", None)).get("planner", args.model)
    except (RM.RoleModelError, OSError, ValueError) as exc:
        print(f"models: {exc}; the plan is written by {args.model}", flush=True)
        writer = args.model
    client = ClaudeCliClient(model=writer, timeout_seconds=600)
    from .usage_ledger import Recorder, client_hook

    try:
        client.on_usage = client_hook(Recorder(run_dir, tag), "planner", writer)
    except AttributeError:          # a stand-in client (tests) takes no hook
        pass
    instructions = None
    note = run_dir / "instructions.txt"
    if args.instructions:
        given = args.instructions
        if given.startswith("@"):
            given = Path(given[1:]).read_text(encoding="utf-8")
        run_dir.mkdir(parents=True, exist_ok=True)
        note.write_text(given, encoding="utf-8")
        instructions = given
    elif note.exists():
        instructions = note.read_text(encoding="utf-8")
    from .situation import keep_brief, read_brief

    if getattr(args, "brief", None):
        keep_brief(run_dir, args.brief)
    brief = read_brief(run_dir)
    game_log = (user / "logs" / "game.log") if user else None
    if not getattr(args, "restarted", False):
        # #908: before any reader opens it; a restarted responder keeps its running game's log
        from .old_log import set_aside_old_log

        aside = set_aside_old_log(game_log)
        if aside is not None:
            print(f"game.log held another game's lines: set aside as {aside.name}", flush=True)
    if user:
        # From here a save must belong to this session's game (world.fits): a stale autosave of
        # another campaign in the folder is never the AI's picture of the world (rehearsal 12-18).
        from . import world as W

        W.begin_campaign(game_log, start_save=os.environ.get(W.START_SAVE_ENV))
    # The live lines, the own country and the save's world, built once: the plan's read of the
    # newest save is kept for the chat (it takes about two minutes on a 74 MB save).
    from .world_file import TREE_ROOT, begin_tree

    tree_dir = TREE_ROOT(tag, player) if args.chat else None
    if tree_dir is not None:
        # Before any reader or model session sees the folder: a tree of another campaign (or of
        # any, with --new) is moved aside, one not judged yet is held aside (#376).
        gate = begin_tree(tree_dir, new=bool(args.new))
        if gate is not None and gate.aside is not None:
            print(f"world tree of an earlier game set aside: {gate.aside}"
                  + (" (held until the game's load date is known)" if gate.held else ""), flush=True)
    sight = (baked.GameSight.build(user, Path(args.game_dir), channel.index, tag, player, game_log,
                                   tree_dir=tree_dir, run_dir=run_dir,
                                   maps=bool(getattr(args, "maps", True)), person=person is not None)
             if user else None)
    clock.mark("world sight")
    baked.use_channel(tag, channel)
    try:
        plan = None if args.new else baked.load(run_dir, args.start)
    except baked.PlanUnreadable as exc:
        # not "no plan" (#710): a fresh plan written now would replace the game's plan
        raise SystemExit(f"baked: the saved plan is there but unreadable, so no new plan is "
                         f"written over it: {exc}. Close what holds it and run again (--new "
                         "plans afresh on purpose).") from exc
    if args.plan_file:
        plan = json.loads(Path(args.plan_file).read_text(encoding="utf-8"))
    if plan is None:
        rival = (f"the person plays {player}" if person else
                 f"no person; the other LLM country is {player}")
        print(f"asking {args.model} for {tag}'s plan ({rival})...", flush=True)
        # A new game's plan (#384): a saved plan for this bookmark is kept above, and any other
        # was set aside with its game. It sees the bookmark's start-day world when a save of that
        # day exists (X2, #406), never the newest save.
        world, lookup, start_save = baked.start_context(
            user, Path(args.game_dir), channel.index, tag, player, args.start, keep_dir=run_dir,
            person=person is not None)
        print(f"planning from {start_save.name if start_save else 'the bookmark alone'}", flush=True)
        plan, compiled = baked.make_plan(client, channel, tag, player, request="",
                                         instructions=instructions, world=world, lookup=lookup,
                                         person=person is not None, start=args.start, brief=brief)
    else:
        compiled = baked.compile_plan(plan, tag, channel, (person,) if person else ())
    clock.mark("plan compile")
    for path in baked.install(compiled, mod_dir, tag):
        print(f"wrote {path}")
    clock.mark("plan install")
    print(f"saved {baked.save(run_dir, plan, compiled, args.start)}")
    print(f"{len(compiled.rules)} rules compiled: {', '.join(compiled.rules)}")
    for problem in compiled.refused:
        print(f"left out: {problem}")
    from . import plan_waiting

    if not getattr(args, "restarted", False):       # the game reads this plan: what it lacks (#1223)
        plan_waiting.write(run_dir, compiled.waiting)
    for entry in plan_waiting.read(run_dir):
        print(f"not in the launch plan: {plan_waiting.words(entry)}: it needs a save, and none has been "
              "read yet. Once one is read it goes to the running game, or the LLM is told that it was "
              "dropped")
    if plan.get("summary"):
        print(f"plan: {plan['summary']}")
    if not args.chat:
        return 0
    return _baked_chat(args, tag, person, player, llm_tags, plan, channel, mod_dir, run_dir,
                       instructions, game_log, user, sight, tree_dir)


_SAY_LOCK = threading.Lock()


def say_line(line: str, stream=None) -> None:
    """One whole line to ``stream`` (stdout): the responder's threads (the live channel, the
    delivery's ack listener, the tick) all say things, and ``print`` writes the text and the
    newline separately, so two lines could run together in chat.out."""
    stream = stream if stream is not None else sys.stdout
    with _SAY_LOCK:
        stream.write(f"{line}\n")
        stream.flush()

def _session_slots(args, run_dir, llm_tags, tag, say):
    """The session's model slots (multi_llm.ModelSlots, #576), counted for every LLM country of
    the session; kept on ``args`` for the decision desk. None for a single LLM country."""
    from . import multi_llm

    countries = len({*(t.upper() for t in llm_tags or ()), tag.upper()})
    if countries < 2:
        # one LLM country: its turns run as they always did, with no slot to wait for
        args._slots = None
        return None
    slots = multi_llm.session_slots(run_dir, countries, log=say)
    say(f"model slots: {slots.slots} for {countries} LLM "
        f"countr{'y' if countries == 1 else 'ies'} (plan jobs, goal reviews, speak turns, the "
        "decision desk; chat replies never wait)")
    args._slots = slots
    return slots


def _role_setup(args, tag, run_dir, say):
    """The per-role models (role_models.py) and the usage ledger (usage_ledger.py) of one
    responder: ``(overrides, recorder, split_roles)``. A bad ``--role-model`` is said once and the
    defaults stand. Kept on ``args`` for the decision desk."""
    from . import role_models as RM
    from .usage_ledger import Recorder

    try:
        overrides = RM.gather(getattr(args, "role_model", None), getattr(args, "models_config", None))
    except (RM.RoleModelError, OSError, ValueError) as exc:
        say(f"models: {exc}; every role keeps its default model")
        overrides = {}
    plan_model = getattr(args, "plan_model", None) or "sonnet"
    chat_model = getattr(args, "chat_model", None) or "haiku"
    split = []
    if RM.resolve("goal_review", plan_model, chat_model, overrides) != RM.resolve(
            "planner", plan_model, chat_model, overrides):
        split.append("goal_review")
    if RM.resolve("fact_guard", plan_model, chat_model, overrides) != chat_model:
        split.append("fact_guard")
    say(f"models: {RM.describe(plan_model, chat_model, overrides)}")
    usage = Recorder(run_dir, tag)
    args._role_overrides, args._usage = overrides, usage
    return overrides, usage, tuple(split)


def _start_decisions(args, tag, responder, delivery, channel, sight, run_dir, tree_dir, game_log,
                     llm_tags, person, say, user=None):
    """The decision desk (decisions.py, #477): the five kinds set to llm are asked of the LLM at
    their decision points and delivered live. None when every kind is game_ai, or without the
    live channel (then the game's AI makes those choices, under the plan's steering)."""
    from . import decisions, deskcmd

    profile = getattr(args, "_profile", None)
    if profile is not None:
        settings = profile.decide()          # #641: llm where the profile says decide or command
    else:
        try:
            settings = (decisions.parse(args.decide) if getattr(args, "decide", None) is not None
                        else decisions.from_env())
        except decisions.DecisionError as exc:
            say(f"decisions: {exc}; every kind stays with the game's AI")
            settings = decisions.parse("all=game_ai")
    decisions.save(run_dir, settings)
    say(f"decisions: {decisions.text(settings)}")
    if not args.live_channel:
        if decisions.enabled(settings):
            say("decisions: the LLM's choices need the live channel (--live-channel); without it "
                "the game's AI makes them, steered by the plan")
        return None
    if not decisions.enabled(settings) and not decisions.load_state(run_dir).get("focus_hold_posted"):
        return None                       # every kind is the game's: nothing here runs
    from .responder import _parse_answer, default_session_factory

    make = default_session_factory(args.chat_model, args.plan_model, say, tag=tag,
                                   role_models=getattr(args, "_role_overrides", None),
                                   usage=getattr(args, "_usage", None))
    sessions = {"decide": make("decide", responder._write_system("plan"), tree_dir, {}, None)}
    if settings.get("events", decisions.LLM) == decisions.LLM:
        # the standing event answers asked in bulk, on the fast model (#915)
        sessions["preanswer"] = make("preanswer", responder._write_system("plan"), tree_dir, {},
                                     None)

    slots = getattr(args, "_slots", None)

    def asker(role: str):
        def ask(prompt: str):
            with slots.hold(role) if slots is not None else contextlib.nullcontext():
                reply = sessions[role].ask(prompt, deadline_s=decisions.DEADLINE_S)
            if getattr(reply, "timed_out", False) or getattr(reply, "is_error", False):
                return None
            return _parse_answer(reply)
        return ask

    ask = asker("decide")
    ask_bulk = asker("preanswer") if "preanswer" in sessions else None

    watch = getattr(sight, "watch", None)
    from . import world as W

    # #546: until a save of this game is read, the completed focuses are those of the save the
    # game was started from; the desk does not ask while neither is known
    focus_state = decisions.GameFocus(
        tag, getattr(watch, "focus_state", None), (Path(user) / "save games") if user else None,
        lambda: W.CAMPAIGN.loaded() if W.CAMPAIGN is not None else None, log=say,
        slack=lambda: W.CAMPAIGN.start_slack() if W.CAMPAIGN is not None else W.RELOAD_SLACK_DAYS)
    look = getattr(sight, "lookup", None)
    index = getattr(channel, "index", None)

    def bypassed() -> set[str]:
        from . import focus_bypass

        if focus_state.stale:
            return set()              # the watch's save is of the timeline that was left
        world = getattr(watch, "world", None)
        return focus_bypass.bypassed(index, tag, focus_bypass.from_public(world, tag))

    def unavailable() -> set[str]:
        from . import focus_bypass

        if focus_state.stale:
            return set()
        world = getattr(watch, "world", None)
        # the harness's country is run by the game's AI: its is_ai = yes branches apply (#615)
        return focus_bypass.unavailable(index, tag, focus_bypass.from_public(
            world, tag, ai=True, index=index))

    def standing():
        """The diplomacy answers the save of this timeline holds: the watch's save when it is of
        this timeline, else the save the game was loaded from (None while neither is known)."""
        from . import diplo_live
        from .adapters.savegame import save_bytes

        path = getattr(watch, "_path", None) if not focus_state.stale else None
        if path is None:
            focus_state()                   # finds the start save once the load day is known
            path = focus_state.start_path
        return diplo_live.standing_from_save(save_bytes(Path(path)), tag) if path else None

    def context() -> str:
        return responder._world_text()

    from .home import home_dir

    routes = _command_routes(args, tag, delivery, index, run_dir, user, say, person=person)
    desk = decisions.Desk(tag, settings, ask=ask, ask_bulk=ask_bulk, deliver=delivery.deliver,
                          history=home_dir() / decisions.HISTORY_FILE,
                          index=index, look=look, focus_state=focus_state, bypassed=bypassed,
                          unavailable=unavailable, standing=standing,
                          context=context, run_dir=run_dir, log=say, others=[*llm_tags, person or ""],
                          routes=routes)
    if isinstance(diplomacy := routes.get("diplomacy"), deskcmd.DiplomacyRoute):
        diplomacy.seeded = desk.diplo.get       # the answers the loaded save holds (#1477)
    numbers = getattr(delivery, "country_numbers", None)
    if numbers is not None:           # one save after a launch, for the country numbers (#1206)
        numbers.fresh = getattr(responder, "fresh_save", None)
        responder.country_numbers = numbers
    listeners = getattr(delivery, "listeners", None)
    if isinstance(listeners, list):
        listeners.append(desk.settled)  # a queued order that ends in the plan leaves the mix (#578)
    return desk.start(decisions.LogTail(game_log))


def _live_reset(run_dir, plan, tag, *, restarted: bool, say) -> None:
    """The live queue, the live-held rules and the focus steer at a responder's start.

    A fresh launch: the plan the game reads carries every queued order and every rule added
    live, so the queue and the harness's rules start empty (#349). A watchdog restart while the
    session's game keeps running (``--restarted``, #676): the running game read none of the
    orders still waiting for the channel nor the rules added mid-game, so both are kept."""
    from .live_queue import QUEUE_FILE
    from .live_queue import clear as clear_queue
    from .live_rules import RULES_FILE, LiveRules

    if restarted:
        queued = 0
        try:
            queued = sum(1 for line in (Path(run_dir) / QUEUE_FILE).read_text(
                encoding="utf-8").splitlines() if line.strip())
        except OSError:
            pass
        held = 0
        try:
            held = len(json.loads((Path(run_dir) / RULES_FILE).read_text(encoding="utf-8"))
                       .get("rules") or {})
        except (OSError, ValueError, AttributeError):
            pass
        say(f"restarted while the game runs: kept {queued} queued live order(s) and {held} "
            "live-held rule(s) (#676)")
        return
    clear_queue(run_dir)
    LiveRules.reset_at_install(run_dir, plan, tag)
    from .focus_steer import reset_at_install as reset_focus_steer

    reset_focus_steer(run_dir, tag)      # the save may not hold the last live focus path


def _baked_chat(args, tag, person, player, llm_tags, plan, channel, mod_dir, run_dir, instructions,
                game_log, user, sight, tree_dir) -> int:
    """``baked --chat``: one Responder (responder.py) until Ctrl+C."""
    from . import baked
    from .chat import ChatChannel, ChatLog
    from .chat_policy import Policy
    from .players import RunMark
    from .responder import TICK_S, LiveLink, Responder, default_session_factory

    say = say_line
    from . import control_profile as CP

    # #641: the control profile and what runs underneath it, before the install (the patched
    # copies follow the profile)
    profile = _control_profile(args, say)
    CP.save(run_dir, profile)
    for line in CP.describe(profile):
        say(line)
    mods, strong = _ai_mods_report(profile, user, say)
    clock = getattr(args, "_startup", None)
    if clock is None:
        from .startup_clock import Timeline

        clock = Timeline(tag)
    clock.mark("control profile")

    log = ChatLog(Path(args.chat_file) if args.chat_file else None)
    chat = ChatChannel(log, tag, seen_path=run_dir / "chat_seen.json")
    from .initiative import talk as talk_preset

    talk = getattr(args, "talk", None) or "normal"
    # The session's LLM countries (play-ai passes them all): in a 1v1 the person's line to
    # everyone wakes this country. Not given (a hand-started run): it may not be alone, so no.
    policy = Policy(run_dir, log, llm_tags=sorted({*llm_tags, tag}) if llm_tags else None,
                    **talk_preset(talk)[1])
    link = None
    if args.live_channel and user is not None:
        try:
            # the opponent's provinces go into the province-building table (#349): the person's
            # country, or in a --no-person run the other LLM country
            rival = person or (player if player and player != "NONE" else None)
            # the person's country and the other models' first in the war_between pairs
            first = [t for t in (person, *llm_tags) if t and t != tag]
            # #1282: play-ai names the session's LLM countries to every helper, and each one's
            # install allows exactly those. A helper told of no other country (a hand-started
            # run, or a stack left at its default) cannot tell "alone" from "not told", so it
            # only adds itself to the countries the files name: it never takes one out
            others = {t for t in llm_tags if t and t != tag}
            for path in baked.install_live_for(mod_dir, tag, channel, plan=plan, person=rival,
                                               first=first, profile=profile, strong=strong,
                                               llm=sorted({*others, tag}) if others else None):
                say(f"wrote {path}")
            from .multi_llm import op_budget, op_sizes

            # every LLM country's op files share the one mod (#576): each within its budget
            sizes = op_sizes(mod_dir)
            if sizes:
                say("live op files in the mod, MB: " + ", ".join(
                    f"{t} {n / 1e6:.2f}" for t, n in sorted(sizes.items())))
            for line in op_budget(mod_dir):
                say(f"live channel: {line}")
        except Exception as exc:  # noqa: BLE001 - without the tables every order waits for a launch
            say(f"live channel: install failed ({type(exc).__name__}: {exc}); orders go into the plan")
        clock.mark("live tables")
        why = playset_refusal(mod_dir, tag, user, Path(args.game_dir), live=True)
        if why:
            # The tables a post encodes through are another playset's: every op number would
            # name the wrong decision, state or button. Refuse rather than open the chat.
            say(f"cannot start: {why}")
            return 1
        _live_reset(run_dir, plan, tag, restarted=bool(getattr(args, "restarted", False)), say=say)
        pid_files = [Path(p) for p in args.pid_files] or [Path(run_dir) / "pids.json"]
        def link_say(line: str, clock=clock) -> None:
            if line.startswith(f"live channel {tag}: attached"):
                clock.event("live channel attached")
                line += f" ({clock.events['live channel attached']:.1f} s after the process start)"
                clock.save(run_dir, cache=_cache_stats())
            say(line)

        from .debrief import session_tags

        # #1145: the session's other LLM countries, so one locate per game finds every slot
        link = LiveLink(tag, pid_files=pid_files, save_dir=user / "save games", game_log=game_log,
                        mod_dir=mod_dir, run_dir=run_dir, save=args.live_save, log=link_say,
                        peers=session_tags(Path(run_dir).parent)).start()
        clock.mark("live link")
    delivery = baked.Delivery(tag, (lambda: link.session) if link else None,
                              enabled=bool(args.live_channel), run_dir=run_dir, log=say,
                              queue=bool(args.live_channel), index=channel.index)
    news = baked.GameNews(game_log, tag, person or player)
    news.read()                                   # start from now: old lines are not news
    if sight is not None:
        news.events = sight.own.events
        _save_turn(args, tag, sight, say, at_once=person is None)
        sight.start()
    elif getattr(channel, "index", None) is not None:
        # No sight (no Documents folder): the event titles still come from the game files, so a
        # World News window reads "'Second Vienna Award' (news.15)", not a bare id (rehearsal 6).
        from .event_steer import Events

        news.events = Events(channel.index, tag)
    from .perception import Perception

    # The fast path (perception.py): game.log every 25 ms, wakes from their own thread, so a lost
    # core state reaches the plan job within a game hour even at speed 5. Starts at the log's end.
    perception = Perception(game_log, tag) if game_log else None
    if perception is not None and person:
        perception.ledger.person = person.upper()     # the Conditional Surrender lines (#394)
    state_index = getattr(getattr(sight, "own", None), "index", None) or getattr(channel, "index", None)
    if perception is not None and state_index is not None:
        from .world import _state_name

        # Control alerts name the state, not only its id (#495: "785" for Picardy).
        perception.state_name = lambda sid, index=state_index: _state_name(index, sid)
    held = _clock_setup(args, tag, person, run_dir, user, say)
    front_command, front_pair, front_no_route = _front_setup(args, tag, run_dir, user, say)
    overrides, usage, split = _role_setup(args, tag, run_dir, say)
    responder = Responder(tag, chat=chat, policy=policy, run_dir=run_dir, tree_dir=tree_dir,
                          plan=plan, channel=channel, mod_dir=mod_dir, person=person,
                          llm_tags=llm_tags, sight=sight, news=news, delivery=delivery,
                          session_factory=default_session_factory(args.chat_model, args.plan_model, say,
                                                                  tag=tag, role_models=overrides,
                                                                  usage=usage),
                          split_roles=split,
                          instructions=instructions, send_map=args.send_map,
                          live=bool(args.live_channel), log=say, perception=perception, talk=talk,
                          clock_hold=held.plan, clock_tool=held.tool, clock_peek=held.peek,
                          urgent_hold=getattr(held, "urgent", None),
                          front_command=front_command, front_pair=front_pair,
                          front_no_route=front_no_route, slots=_session_slots(args, run_dir, llm_tags,
                                                                              tag, say),
                          profile=profile, base_ai=_base_name(mods),
                          command_dll=_command_link(args, run_dir, user, say) is not None)
    if getattr(args, "_slots", None) is not None:
        args._slots.mark = responder.mark       # every wait for a slot, in the timeline (#1575)
    responder.clock_sweep = held.sweep
    responder.command_gate = getattr(_command_link(args, run_dir, user, say), "gate", None)
    if user is not None:      # every harness save puts a person's own autosave back (#1090)
        from . import save_guard

        # #1557: every save asked for is said in this log with what it was for, and a save
        # that can wait is not asked for while a country's hold has the game paused. Its own
        # name: ``link`` is the LiveLink the delivery reads its session from (#1564)
        cmd_link = _command_link(args, run_dir, user, say)
        from .watch import log_hour

        save_guard.configure(Path(user) / "save games" / "autosave.hoi4", person=person is not None,
                             log=lambda line: say(f"responder {tag}: {line}"),
                             holds=cmd_link.pid_files[0].parent / "clock" if cmd_link is not None
                             else None,
                             # #1572: a save's age is counted in game days as well
                             hour=lambda: log_hour(Path(user) / "logs" / "game.log"))
        _steady_save(responder, cmd_link, tag, person)
    responder.fresh_save = _fresh_save(args, person, run_dir, user, sight, say)     # #1082
    from .responder import GATHER_WAR_ENV, gather_from_env

    gather = getattr(args, "plan_gather", None)
    responder.plan_gather_s = _plan_gather(gather, os.environ, getattr(held.plan, "paced", False))
    war = getattr(args, "plan_gather_war", None)
    responder.plan_gather_war_s = (float(war) if war is not None
                                   else gather_from_env(name=GATHER_WAR_ENV))
    if responder.plan_gather_s > 0:
        from .responder import GATHER_WAR_SHARE

        at_war = (responder.plan_gather_war_s if responder.plan_gather_war_s is not None
                  else responder.plan_gather_s * GATHER_WAR_SHARE)
        say(f"planning: news that can wait gathers for {responder.plan_gather_s:g} s after a turn "
            f"({at_war:g} s while {tag} is at war)")
    if held.tool is not None:
        held.tool._mark = responder.mark
    if talk != "normal":
        say(f"talk: {talk}")
    clock.mark("responder")
    desk = _start_decisions(args, tag, responder, delivery, channel, sight, run_dir, tree_dir,
                            game_log, llm_tags, person, say, user=user)
    if desk is not None:
        desk.clock_hold = held.desk(responder.mark)
        responder.desk_routes = desk.routes     # a rig's order file goes the desk's way (#1222)
    clock.mark("decision desk")
    responder.start_perception()
    responder.pacer = _pacer_setup(args, tag, person, responder, getattr(held, "game", None),
                                   run_dir, user, game_log, say)
    # #361: the chat turn on its own thread, so a reply never waits for a long tick.
    responder.start_chat()
    clock.mark("chat thread")
    clock.ready()
    to = f"hoi4-harness chat --to {tag}" if person else "hoi4-harness chat-overlay --spectate"
    say(f"chat open: hoi4-harness chat-overlay, or {to} \"...\" (Ctrl+C to stop)")
    say(clock.line(cache=_cache_stats()))
    clock.save(run_dir, cache=_cache_stats())
    with RunMark([tag], lambda t: ("claude-cli", args.chat_model), str(run_dir), status="planned"):
        return _run_responder(responder, Path(run_dir), say, desk=desk, link=link, tick_s=TICK_S)


def _cache_stats() -> dict:
    from . import gencache

    return gencache.stats()


def _save_turn(args, tag: str, sight, say, at_once: bool = False) -> None:
    """#1173: one save pass at a time among the session's responders (save_turn.py). The
    turn's file sits in the session's folder, beside the pid file every responder of a play-ai
    session is given; a responder started without one has nobody to take turns with.

    #1572, ``at_once`` (nobody plays): on a PC with save_turn.AT_ONCE_CPUS logical processors
    and save_turn.AT_ONCE_FREE_MB of memory free the responders take no turns: each reads a new
    save when it sees it. ``HOI4_SAVE_TURN_WAIT`` set to anything decides instead; the turns
    taken then are given back as soon as the two parses are done. With a person playing
    nothing changes."""
    from . import save_turn

    pid_files = [Path(p) for p in getattr(args, "pid_files", None) or ()]
    watch = getattr(sight, "watch", None)
    if not pid_files or watch is None:
        return
    if at_once and not (os.environ.get(save_turn.WAIT_ENV) or "").strip() and save_turn.at_once():
        say(f"save turn {tag}: none taken: nobody plays and this PC has {os.cpu_count()} logical "
            f"processors and over {save_turn.AT_ONCE_FREE_MB} MB of memory free, so every responder "
            f"reads a new save when it sees it ({save_turn.WAIT_ENV}=60 brings the turns back)")
        if (os.environ.get("HOI4_SHARED_PARSE") or "1").strip().lower() not in ("0", "off", "no", "false"):
            # #1591: and the half of a save that is the same for all of them is parsed once
            from . import save_worker

            save_worker.share(pid_files[0].parent, lambda line: say(f"{tag} {line}"))
        from .adapters import savegame

        savegame.keep_several(lambda line: say(f"{tag} {line}"))    # #1592: it has the memory too
        return
    watch.turn = save_turn.Turn(pid_files[0].parent / save_turn.FILE, tag, log=say)
    watch.give_early = bool(at_once)        # #1572, nobody plays: on after the parses


def _steady_save(responder, link, tag: str, person: str | None) -> None:
    """#1572: with nobody playing, this responder keeps the session's steady save going with
    the others (save_guard.steady): one save for every country's sections, asked for by
    whichever responder finds it due. Never with a person playing, nor without the command
    DLL. ``responder.steady_save`` stops it: set when the responder ends (_run_responder),
    so a responder that is closing asks for no more saves and the others carry on."""
    from . import cmdchannel, save_guard

    if person is not None or link is None:
        # #1588: the log says that there is none, and why
        save_guard.not_steady("a person plays a country" if person is not None
                              else "this session has no command DLL to ask through")
        return

    def channel():
        got = link.channel()
        if got is None:
            raise cmdchannel.NotReady("the command DLL is not in the game")
        return got

    responder.steady_save = save_guard.start_steady(
        lambda: channel().post_wait(cmdchannel.recipe_for("CAutosave", flag=1), 10.0),
        f"the steady save for every country's sections (asked for by {tag})")


def _run_responder(responder, run_dir: Path, say, *, desk=None, link=None, tick_s: float) -> int:
    """The responder's tick loop until Ctrl+C or play-ai's quit file (#679), then ``close()``:
    the clock hold is released, the claude sessions closed, typing cleared. play-ai starts the
    responders with no console, so Ctrl+C never reaches them; its ``finish()`` writes
    ``<run_dir>/responder.quit`` and waits before it terminates one."""
    from .responder_watch import QUIT_FILE

    quit_file = Path(run_dir) / QUIT_FILE
    quit_file.unlink(missing_ok=True)             # an earlier session's ask is not this one's
    ended = threading.Event()

    def _refuse_turns() -> None:
        # #1607: U1599A's ENG ran a diplomacy turn 19 s after the ask to stop and started a new
        # planning session: from the ask on, no model turn starts in this seat's process
        from .agent.llm import claude_session

        if not claude_session.turns_refused():
            claude_session.refuse_new_turns("play-ai asked this seat to stop")
            say("chat: asked to stop: no new model turn starts in this seat (#1607)")

    def watch_quit() -> None:
        # #1585: the ask to stop hands the units back at once, even while a turn holds the tick
        while not ended.wait(0.5):
            if quit_file.exists():
                _refuse_turns()
                hand_back = getattr(responder, "hand_back", None)
                if hand_back is not None:
                    try:
                        hand_back()
                    except Exception as exc:  # noqa: BLE001 - close() tries again
                        say(f"chat: the hand-back at the stop: {type(exc).__name__}: {exc}")
                return

    threading.Thread(target=watch_quit, name="quit-watch", daemon=True).start()
    try:
        responder.start_leases()                  # #1458: the DLL's leases do not wait for a tick
        while True:
            try:
                responder.tick()
            except Exception as exc:          # a failed call must not end the chat
                say(f"chat: {type(exc).__name__}: {exc}")
                if _wait_or_quit(threading.Event(), quit_file, 10.0):
                    break
            # An urgent fast wake (responder.kick) runs the next tick at once (its speak-first
            # turn); otherwise every TICK_S, which is also how fresh the tree's pages are.
            if _wait_or_quit(responder.kick, quit_file, tick_s):
                break
        say("play-ai asked this responder to stop: closing (#679)")
        return 0
    except KeyboardInterrupt:
        return 0
    finally:
        ended.set()
        _refuse_turns()
        steady = getattr(responder, "steady_save", None)
        if steady is not None:
            steady.set()                          # #1572: the others keep the steady save going
        if desk is not None:
            desk.stop()
        responder.close()
        if link is not None:
            link.stop()
        quit_file.unlink(missing_ok=True)


def _wait_or_quit(event, quit_file: Path, seconds: float, step: float = 0.5) -> bool:
    """Wait up to ``seconds`` for ``event``; True as soon as ``quit_file`` exists."""
    deadline = time.monotonic() + seconds
    while True:
        if quit_file.exists():
            return True
        left = deadline - time.monotonic()
        if left <= 0 or event.wait(min(step, left)):
            return quit_file.exists()


def _command_dll(asked: str | None, game_dir: Path, runs: Path, say) -> Path | None:
    """The llmb_cmd.dll of ``--command-dll [PATH]`` (or $HOI4_COMMAND_DLL): a built one, or with
    no path (``build``) one compiled for the installed game under the runs folder. None, with a
    line saying why, when there is none: the session then runs without the command route."""
    from . import cmdchannel

    asked = asked or os.environ.get(cmdchannel.ENV) or None
    if not asked:
        return None
    if asked != "build":
        path = Path(asked).resolve()
        if path.is_file():
            return path
        say(f"--command-dll: {path} is not a file; the command route is off for this session")
        return None
    dll = cmdchannel.build_dll(Path(game_dir) / "hoi4.exe", Path(runs))
    if dll is None:
        say("--command-dll: the DLL could not be built for this game (no clang on PATH or in "
            "LLMB_CC, or the build failed); the command route is off for this session")
    return dll


from .play_defaults import DLL_LOST, DLL_OFF  # noqa: E402,F401 - play-ai's defaults (#1046)


def _dll_request(args, environ=None, windows: bool | None = None) -> tuple[str | None, bool]:
    """play_defaults.dll_request from play-ai's arguments."""
    from . import play_defaults

    return play_defaults.dll_request(getattr(args, "command_dll", None),
                                     no_command_dll=getattr(args, "no_command_dll", False),
                                     no_launch=getattr(args, "no_launch", False),
                                     environ=environ, windows=windows)


class _DllBuild:
    """play-ai's command DLL, built in a thread while the countries plan (about 10 s once, then
    reused from the runs folder by cmdchannel.build_dll), resolved once where it is needed.
    ``expected``: a DLL is asked for; :meth:`result` the path, or None after one line why."""

    def __init__(self, asked: str | None, game_dir: Path, runs: Path, say, by_default: bool = False):
        self.asked, self.by_default, self._say = asked, by_default, say
        self._lines: list[str] = []
        self._done = asked is None
        self._path: Path | None = None
        self._thread = None
        if asked is None:
            return
        if asked != "build":           # a path: nothing to build, checked now
            self._path = _command_dll(asked, game_dir, runs, say)
            self._done = True
            return
        self._thread = threading.Thread(target=self._build, args=(game_dir, runs),
                                        name="command-dll-build", daemon=True)
        self._thread.start()

    @property
    def expected(self) -> bool:
        return self._path is not None if self._done else self.asked is not None

    def _build(self, game_dir: Path, runs: Path) -> None:
        from . import cmdchannel

        try:
            self._path = _command_dll("build", game_dir, runs, self._lines.append)
        except Exception as exc:  # noqa: BLE001 - never a refusal: the mod route stays
            self._lines.append(f"the build raised {type(exc).__name__}: {exc}")
            self._path = None
        if self._path is None:
            cc = cmdchannel.compiler()
            why = ("no C compiler was found (set LLMB_CC to clang.exe from llvm-mingw, or put clang "
                   "on PATH)" if cc is None else
                   f"the build with {cc} failed (python mod/command_dll/build.py --exe "
                   f"\"{Path(game_dir) / 'hoi4.exe'}\" --out <folder> shows why)")
            off = "; --no-command-dll turns it off" if self.by_default else ""
            from . import shipped_dll

            why = f"{shipped_dll.find(Path(game_dir) / 'hoi4.exe')[1]}, and {why}"
            self._lines = [f"Command DLL: could not be built: {why}. The game starts on the mod "
                           f"route: {DLL_LOST}{off}."]

    def result(self) -> Path | None:
        if self._thread is not None:
            self._thread.join()
            self._thread = None
            for line in self._lines:
                self._say(line)
        self._done = True
        return self._path


def _ranged(low: float, high: float, what: str):
    """An argparse type: a number from ``low`` to ``high``, refused with the range otherwise
    (#889: pace.from_env drops a value out of range, and the person would never know)."""

    def parse(text: str) -> float:
        try:
            value = float(text)
        except ValueError:
            raise argparse.ArgumentTypeError(f"{text!r} is not a number") from None
        if not low <= value <= high:
            raise argparse.ArgumentTypeError(f"{value:g} is outside {low:g} to {high:g} ({what})")
        return value

    return parse


def _hold_cap_type(text: str) -> float:
    from .clock import MAX_HOLD_S

    return _ranged(1.0, MAX_HOLD_S, "seconds one hold may last")(text)


_hold_share_type = _ranged(0.0, 1.0, "the share of wall time, 0.05 is 5%")


def _plan_gather(flag, environ, paced: bool) -> float:
    """The planner's gather in seconds: ``--plan-gather``, else HOI4_PLAN_GATHER_S, else under a
    paced hold the gather the passing soak ran with (#647 d: a paced hold with every wake a turn
    of its own is a configuration no live run has shown), else none."""
    from .responder import GATHER_ENV, PACED_GATHER_S, gather_from_env

    if flag is not None:
        return float(flag)
    if str(environ.get(GATHER_ENV, "")).strip():
        return gather_from_env(environ)
    return PACED_GATHER_S if paced else 0.0


def _pause_args(parser) -> None:
    """``--pause`` and its older name ``--clock-hold`` (#854, pausing.py)."""
    from . import pausing

    parser.add_argument("--pause", dest="pause", choices=pausing.CHOICES, default=None,
                        help="who may pause the game (docs/control-levels.md, #854). auto (the "
                             "default): with a person in the game nobody pauses it (no harness "
                             "hold, no game_clock tool for the LLM); unattended, urgent. off: the "
                             "harness never holds the clock and the LLM may not pause. urgent: "
                             "only an urgent alert holds it, for at most --hold-cap seconds and "
                             "--hold-share of the wall time (docs/speed5.md). own: as urgent, only "
                             "for an alert about the country itself. all (or pause): every "
                             "planning turn and desk question; slow: the same at speed 1. Also "
                             "pause= in --control / HOI4_CONTROL")
    parser.add_argument("--clock-hold", dest="clock_hold", choices=pausing.CHOICES, default=None,
                        help="the older name of --pause")
    _pace_arg(parser)


def _pace_arg(parser) -> None:
    """``--pace`` (#1567, pacer.py)."""
    from . import pacer

    parser.add_argument("--pace", dest="pace", choices=pacer.MODES, default=None,
                        help="auto (the default): with nobody playing a country, the harness lowers "
                             "the game speed while an LLM country is behind (its picture of the "
                             "world too old, a planning turn waiting too long) and raises it again "
                             "once all keep up; only for short stretches to one under "
                             f"{pacer.FLOOR:g} game days an hour on this PC, and never with a person "
                             "in the game. off: it never changes the speed by itself. Also pace= in "
                             "--control / HOI4_CONTROL (docs/control-levels.md)")


def _fresh_save_args(parser) -> None:
    """``--fresh-save`` (#1082, fresh_save.py)."""
    from . import fresh_save

    parser.add_argument("--fresh-save", dest="fresh_save", choices=fresh_save.MODES, default=None,
                        help="ask the game for a save when the LLM is about to decide on one more "
                             "than a game week old (on_demand), also once a game week (weekly), or "
                             "never (off, the default in every game, a person playing or not, until "
                             "the cost of a save is measured, #1199). At most one save a game week "
                             "for the whole session, none while a save a week old or newer is on "
                             "disk. A person's own autosave is put back; the harness keeps its copy "
                             f"as {fresh_save.KEEP_NAME}")


def _fresh_save(args, person: str | None, run_dir: Path, user: Path | None, sight, say):
    """The responder's fresh-save asker (#1082), or None without the command DLL or a user folder."""
    from . import cmdchannel, fresh_save

    link = _command_link(args, run_dir, user, say)
    if link is None or user is None:
        return None

    def post() -> bool:
        channel = link.channel()
        if channel is None:
            return False
        ack = channel.post_wait(cmdchannel.recipe_for("CAutosave", flag=1), 10.0)
        return bool(ack) and not getattr(ack, "refused", None)

    def reading() -> bool:
        for holder in (sight, getattr(sight, "observer", None), getattr(sight, "world", None)):
            lock = getattr(holder, "_refresh_lock", None)
            if lock is not None:
                if not lock.acquire(blocking=False):
                    return True
                lock.release()
        return False

    return fresh_save.FreshSave(Path(user) / "save games" / "autosave.hoi4", post=post,
                                mode=getattr(args, "fresh_save", None) or "off",
                                person=person is not None, reading=reading, log=say,
                                tag=getattr(args, "tag", "") or "",
                                shared=link.pid_files[0].parent / "fresh_save.date")


def _clock_setup(args, tag: str, person: str | None, run_dir: Path, user: Path | None, say):
    """What a responder holds the game clock with (#481): ``plan`` (the plan job's ClockHold),
    ``desk(mark)`` (the decision desk's), ``tool`` (the model's game_clock) and ``sweep`` (lifts a
    pause a dead holder left). Every one is None unless the harness owns the clock and the session
    has the command DLL: with a person at the clock, no object that could touch it exists here."""
    from types import SimpleNamespace

    from . import clock as game_clock
    from . import pace as pace_mod

    # #1522: every responder runs at the same thread switch interval, whoever owns the clock
    # (0.5 ms, the setting of a process that paused, made each waiting thread spin on Windows)
    game_clock.quick_threads()
    say(game_clock.threads_line())
    parts = _clock_parts(args, tag, person, run_dir, user, say)
    none = SimpleNamespace(plan=None, tool=None, sweep=None, desk=lambda mark=None: None, game=None,
                           peek=None)
    if parts is None:
        say("clock: no command DLL in this session; the game runs while the model decides")
        return none
    game, folder, _link = parts
    if game.owner != game_clock.HARNESS:
        say("clock: a person owns it; the harness never pauses the game or changes its speed")
        return none
    from . import pausing

    # #854: one setting says who may pause: --pause / --clock-hold, the profile's pause=, auto
    profile = getattr(args, "_profile", None)
    try:
        setting = pausing.setting(args, profile)
    except ValueError as exc:
        say(f"clock: {exc}; nobody pauses the game")
        setting = pausing.OFF
    person_in = bool(person)
    mode = pausing.hold_mode(setting, person_in)
    timing = profile.levels.get("timing") if profile is not None else None
    allow = pausing.tool(setting, person_in, timing)
    name = tag.lower()
    for line in pausing.describe(setting, timing, person_in):
        say(f"clock: {line.strip()}")

    def tool():
        if allow == pausing.TOOL_NONE:
            return None
        return game_clock.ClockTool(game, tag, folder, log=say, allow=allow,
                                    why_not_pause=f"pausing is not yours in this game (pause={setting}"
                                                  + (f", timing={timing}" if timing else "") + ")")

    if mode == "off":
        say("clock: the harness's; not held" + (" (a person plays: pause=auto holds nothing)"
                                                if setting == pausing.AUTO else f" (pause={setting})"))
        # no hold, but the tool may set the speed: anything it leaves is lifted if this process dies
        sweeper = game_clock.ClockHold(game, f"{name}-sweep", folder, log=say)
        return SimpleNamespace(plan=None, tool=tool(),
                               sweep=sweeper.sweep, desk=lambda mark=None: None, game=game, peek=None)
    if mode in pace_mod.PACED_MODES:
        # A game that runs at speed 5 (#647): the plan job holds only for an urgent wake, capped
        # and within a budget; the desk never holds. A look under such a hold peeks as under any.
        pace = pace_mod.from_env({pace_mod.CAP_ENV: getattr(args, "hold_cap", None) or
                                  os.environ.get(pace_mod.CAP_ENV, ""),
                                  pace_mod.SHARE_ENV: getattr(args, "hold_share", None) or
                                  os.environ.get(pace_mod.SHARE_ENV, "")})
        say(f"clock: the harness's; {pace.text()} while {tag} decides"
            + (" (only an alert about the country itself)" if mode == pace_mod.OWN_MODE else ""))
        plan = pace_mod.PacedHold(game, f"{name}-plan", folder, pace=pace, scope=mode, log=say)
        # The urgent lane's own hold (#761), on the same budget: an urgent alert no rule answers
        # gets a short turn of its own, beside whatever the plan job is doing.
        urgent = pace_mod.PacedHold(game, f"{name}-urgent", folder, pace=pace, scope=mode, log=say)
        return SimpleNamespace(
            plan=plan, urgent=urgent, tool=tool(),
            sweep=plan.sweep,
            game=game, peek=game_clock.ClockPeek(game, f"{name}-peek", folder, log=say),
            desk=lambda mark=None: None)
    say(f"clock: the harness's; held ({mode}) while {tag} decides")
    plan = game_clock.ClockHold(game, f"{name}-plan", folder, mode=mode, log=say)
    # A look made while the game is held paused lets it run for the hours it needs (#545).
    peek = game_clock.ClockPeek(game, f"{name}-peek", folder, log=say) if mode == "pause" else None
    return SimpleNamespace(
        plan=plan, tool=tool(), sweep=plan.sweep, game=game,
        peek=peek,
        desk=lambda mark=None: game_clock.ClockHold(game, f"{name}-desk", folder, mode=mode, log=say,
                                                    mark=mark))


def _pacer_setup(args, tag: str, person: str | None, responder, game, run_dir: Path,
                 user: Path | None, game_log, say):
    """The responder's part in the pace of an unattended game (#1567, pacer.py), started; None when
    the setting is off, a person plays, or the harness does not own the clock."""
    from . import clock as game_clock
    from . import pacer

    try:
        setting = pacer.setting(args, getattr(args, "_profile", None))
    except ValueError as exc:
        say(f"pace: {exc}; the speed is left alone")
        return None
    if setting == pacer.OFF or person or game is None or game.owner != game_clock.HARNESS:
        say("pace: the harness never changes the game speed by itself ("
            + ("pace=off" if setting == pacer.OFF else "a person is in the game" if person
               else "the clock is not the harness's") + ")")
        return None
    _clock, folder, link = _clock_parts(args, tag, person, run_dir, user, say)
    say(pacer.describe(setting))
    # its own clock, with a short wait: a tick without an answer is left out, never waited for
    mine = game_clock.Clock(link.channel, game.owner, game=lambda: link.pid, timeout=1.5)
    return pacer.Pacer(mine, folder, tag, pacer.Seat(responder), lambda: pacer.log_hour(game_log),
                       log=say, mark=responder.mark).start()


def _clock_parts(args, tag: str, person: str | None, run_dir: Path, user: Path | None, say):
    """``(clock, folder, link)`` for a responder: the game clock through the command DLL (#481).
    None when this session has no command DLL. The clock refuses by itself when a person owns it."""
    from . import clock as game_clock

    link = _command_link(args, run_dir, user, say)
    if link is None:
        return None
    try:
        owner = game_clock.owner_for(person, getattr(args, "clock", None))
    except ValueError as exc:
        say(f"clock: {exc}; the clock is left alone")
        return None
    return (game_clock.Clock(link.channel, owner, game=lambda: link.pid),
            link.pid_files[0].parent / "clock", link)


def _command_link(args, run_dir: Path, user: Path | None, say):
    """The responder's one cmdchannel.Link into the session's game (the clock and the command
    routes share it), or None when this session has no command DLL."""
    from . import cmdchannel

    dll = getattr(args, "command_dll", None) or os.environ.get(cmdchannel.ENV)
    if not dll or dll == "build" or not Path(dll).is_file():
        return None
    made = getattr(args, "_command_link", None)
    if made is not None and made.dll == Path(dll):
        return made
    pid_files = [Path(p) for p in args.pid_files] or [Path(run_dir) / "pids.json"]
    live_save = getattr(args, "live_save", None)

    def save() -> Path | None:
        if live_save:
            return Path(live_save)
        if user is None:
            return None
        from .fresh_save import newest_save

        return newest_save(Path(user) / "save games")   # never the file being written (#1467)

    gate = None
    tag = getattr(args, "tag", None)
    countries = {t.strip().upper() for t in (getattr(args, "llm_tags", None) or "").split(",")
                 if t.strip()} | ({str(tag).upper()} if tag else set())
    if tag and len(countries) > 1:
        from .multi_llm import CommandGate

        # one DLL and pipe per game: every responder's posts are tagged and rate limited together,
        # next to the session's pid file (#576)
        gate = CommandGate(pid_files[0].parent, str(tag))
    args._command_link = cmdchannel.Link(pid_files, save, Path(dll), log=say, gate=gate)
    return args._command_link


#: ``--command-route`` words for the front intents (#530): ``fronts`` posts unit orders beside
#: the mod steering; ``fronts-unpaired`` posts them alone, the control arm of the live comparison.
FRONT_ROUTES = {"fronts": True, "fronts-unpaired": False, "fronts-nohold": True, "fronts-conc": True}


def _asked_routes(args) -> list[str]:
    """The command-route words: the control profile's (#641) when the session has one, which
    folds ``--command-route`` in; else the words of ``--command-route``, in the order given."""
    profile = getattr(args, "_profile", None)
    if profile is not None:
        return [*profile.route_words(), *profile.unknown_routes]
    return [k.strip().lower() for k in (getattr(args, "command_route", None) or "").split(",")
            if k.strip()]


def _ai_mods_report(profile, user, say) -> tuple[list, bool | None]:
    """The AI mods under the LLM countries (ai_mods.py, #641): their report said line by line,
    and whether the strong directive weights go on (None: the playset cannot be read)."""
    from . import ai_mods

    try:
        found = ai_mods.find(user)
    except Exception as exc:  # noqa: BLE001 - a report never stops a session
        say(f"AI mods: not read ({type(exc).__name__}: {exc})")
        return [], None
    if found is None:
        say("AI mods: the launcher's playset could not be read; assuming the game's own AI")
        return [], None
    mods, bridge = found
    for line in ai_mods.report(profile, mods, bridge):
        say(line)
    strong = ai_mods.strong_directives(mods, profile)
    if strong:
        say("strong directive weights on: an AI mod is underneath and you steer strategy or fronts")
    return mods, strong


def _base_name(mods) -> str | None:
    from . import ai_mods

    return ai_mods.base_name(mods)


def _control_profile(args, say=None):
    """The session's control profile (control_profile.resolve, #641) from ``--control``,
    ``--control-file``, ``--decide`` and ``--command-route``, kept on ``args``. Raises
    ControlError when ``say`` is None; otherwise says why and keeps the old flags alone."""
    from . import control_profile as CP

    cached = getattr(args, "_profile", None)
    if cached is not None:
        return cached
    try:
        profile = CP.resolve(getattr(args, "control", None), getattr(args, "control_file", None),
                             getattr(args, "decide", None), getattr(args, "command_route", None))
    except CP.ControlError as exc:
        if say is None:
            raise
        say(f"control profile: {exc}; the old flags alone decide (--decide, --command-route)")
        route = getattr(args, "command_route", None)
        try:
            profile = CP.resolve(None, None, getattr(args, "decide", None), route, environ={})
        except CP.ControlError:
            say("decisions: every kind stays with the game's AI")
            profile = CP.resolve(None, None, "all=game_ai", route, environ={})
    args._profile = profile
    return profile


def _front_command(args, tag: str, run_dir: Path, user: Path | None, say):
    """``(route, pair)`` for the responder's front desk (front_intent.FrontDesk): the command
    route of the ``fronts`` kind (micro/tactical.command_route) when ``--command-route`` names
    it and this session has the command DLL, else None, and then every intent goes by the mod
    route alone. ``pair`` is False only for ``fronts-unpaired``.

    The route is given even while the DLL is not in the game yet: it asks the session's link at
    each order, and the desk asks it why not when an intent is given, so an intent stated before
    the game has settled goes by the mod route with that reason."""
    from .micro import tactical

    words = [k for k in _asked_routes(args) if k in FRONT_ROUTES]
    if not words:
        return None, True
    pair = any(FRONT_ROUTES[k] for k in words)       # named both ways: the paired one
    if not getattr(args, "live_channel", False):
        say("--command-route: fronts needs the live channel (--live-channel) for its steering; "
            "front intents stay on the mod route")
        return None, True
    link = _command_link(args, run_dir, user, say) if user is not None else None
    if link is None:
        why = ("no Documents folder to read the game's saves from" if user is None
               else "no command DLL in this session (--command-dll)")
        say(f"--command-route: {why}; front intents stay on the mod route")
        return None, True
    # the saves folder: the front desk reads the own divisions from a fresh save there, and asks
    # the game for an autosave when none is (#639)
    live_save = getattr(args, "live_save", None)
    saves = Path(live_save).parent if live_save else Path(user) / "save games"
    route = tactical.command_route(link.channel, why=lambda: link.error, saves=saves)
    if "fronts-nohold" in words:
        # #798: each intent's orders go out once; no hold pass orders the divisions back
        route.hold = False
        say(f"front intents {tag}: unit orders are posted once, with no hold pass (nohold=micro)")
    if "fronts-conc" in words:
        # #923: the hold pass keeps force in the destination's sector, not on the state itself
        route.sector = True
        say(f"front intents {tag}: the hold pass leaves divisions within "
            f"{tactical.SECTOR_STEPS} provinces of the destination alone (conc=micro)")
    if pair:
        say(f"front intents {tag}: unit orders go through the command route, beside the mod "
            "steering (thin, reinforce, withdraw)")
    else:
        say(f"front intents {tag}: unit orders go through the command route WITHOUT the mod "
            "steering (fronts-unpaired: the control arm of the pairing check, not for a session "
            "you mean to play)")
    return route, pair


def _front_setup(args, tag: str, run_dir: Path, user: Path | None, say) -> tuple:
    """``(route, pair, no_route)`` for the responder's front desk: :func:`_front_command`, and
    when it gives no route, why not if the DLL is not the reason (:func:`_front_no_route`)."""
    route, pair = _front_command(args, tag, run_dir, user, say)
    return route, pair, (_front_no_route(args) if route is None else None)


def _front_no_route(args) -> str | None:
    """Why front intents have no direct unit orders when the DLL is not the reason (#549): the
    session has the command DLL, but ``--command-route`` does not name ``fronts``. None when there
    is no DLL (the front desk then says the DLL is not attached, which is true)."""
    from . import cmdchannel

    dll = getattr(args, "command_dll", None) or os.environ.get(cmdchannel.ENV)
    if not dll or dll == "build" or not Path(dll).is_file():
        return None
    words = _asked_routes(args)
    if any(k in FRONT_ROUTES for k in words):
        return None
    flag = "--command-route " + ",".join([*words, "fronts"])
    return (f"the unit route is not enabled for this game: --command-route does not name fronts "
            f"({flag} would enable it)")


def _command_routes(args, tag: str, delivery, index, run_dir: Path, user: Path | None, say,
                    person: str | None = None) -> dict:
    """The decision desk's routes (decisions.routes_for): the command route for the kinds
    ``--command-route`` names, when this session has the command DLL; the mod route otherwise.
    Three decision kinds are built (#502): production (prodcmd.ProductionRoute), events and
    diplomacy (deskcmd.EventRoute, DiplomacyRoute); and focus (deskcmd.FocusRoute) and
    ``set_doctrine`` (deskcmd.DoctrineRoute, put in ``delivery.command_routes``: doctrines are
    not a desk kind), #725, posted only as ``focus-unproven`` / ``doctrines-unproven`` until
    their layouts are confirmed. Each delivers the mod's order as well and
    stays on it alone, with the reason logged, whenever the DLL is not in the game or a layout
    is not confirmed. The event layout is read from the executable and not yet posted, so
    ``events`` posts nothing until it is confirmed; ``events-unproven`` posts it as read (the
    rehearsal's word). Diplomacy, projects and research offer the orders whose layouts passed
    live; their ``-unproven`` words add the rest.
    The ``fronts`` words are the front desk's (``_front_command``), not a decision kind's."""
    from . import country_index, decisions, deskcmd, prodcmd

    asked = [k for k in _asked_routes(args) if k not in FRONT_ROUTES]
    if not asked:
        return decisions.routes_for(delivery.deliver)
    #: word -> (kind, post a layout that is only read from the executable)
    words = {"production": ("production", False),
             "production-unproven": ("production", True), "events": ("events", False),
             "events-unproven": ("events", True), "diplomacy": ("diplomacy", False),
             "diplomacy-unproven": ("diplomacy", True), "focus": ("focus", False),
             "focus-unproven": ("focus", True), "doctrines": ("doctrines", False),
             "doctrines-unproven": ("doctrines", True), "projects": ("projects", False),
             "projects-unproven": ("projects", True), "raids": ("raids", False),
             "raids-unproven": ("raids", True), "research": ("research", False),
             "research-unproven": ("research", True), "intelligence": ("intelligence", False),
             "intelligence-unproven": ("intelligence", True), "air": ("air", False),
             "air-unproven": ("air", True), "navy": ("navy", False),
             "navy-unproven": ("navy", True), "templates": ("templates", False),
             "templates-unproven": ("templates", True), "trade": ("trade", False),
             "trade-unproven": ("trade", True)}
    for word in sorted(set(asked) - set(words)):
        say(f"--command-route: {word} has no command route; it stays on the mod route")
    unproven: dict[str, bool] = {}
    for word in asked:
        if word in words:
            kind, flag = words[word]
            unproven[kind] = unproven.get(kind, False) or flag
    built = [k for k in ("production", "events", "diplomacy", "focus", "doctrines", "projects",
                         "raids", "research", "intelligence", "air", "navy", "templates", "trade")
             if k in unproven]
    link = _command_link(args, run_dir, user, say) if built else None
    if built and (link is None or user is None):
        say(f"--command-route: no command DLL in this session (--command-dll); {', '.join(built)} "
            f"stay{'s' if len(built) == 1 else ''} on the mod route")
        return decisions.routes_for(delivery.deliver)
    if not built:
        return decisions.routes_for(delivery.deliver)
    game_dir = Path(args.game_dir)

    indexes = country_index.for_session(game_dir, Path(user), link, log=say)
    if hasattr(delivery, "command_routes"):
        delivery.country_numbers = indexes      # the runner gives it the first-save asker (#1206)
    autosave = Path(user) / "save games" / "autosave.hoi4"
    routes: dict = {}
    if "production" in built:
        routes["production"] = prodcmd.ProductionRoute(
            tag, delivery.deliver, link.channel, autosave, index, indexes, log=say)
        say("decisions: production goes through the command route (the lines are edited; the "
            "mod's minimum is set as well)")
        command_routes = getattr(delivery, "command_routes", None)
        if isinstance(command_routes, dict):
            from . import linecmd, live_routes

            route = linecmd.LineRoute(tag, link.channel, autosave, indexes, index, run_dir,
                                      unproven=unproven["production"], log=say)
            if route.usable():
                command_routes.update({name: route for name in linecmd.ORDERS})
                linecmd.ROUTES[tag.upper()] = route
                live_routes.carry_by_command(linecmd.ORDERS)
                say("decisions: set_line_factories, move_line and close_line go through the "
                    "production screen's own commands")
            else:
                say("decisions: the line orders have not been seen live: they are not offered until "
                    "--command-route names production-unproven")
    if "events" in built:
        routes["events"] = deskcmd.EventRoute(tag, delivery.deliver, link.channel, autosave, indexes,
                                              unproven=unproven["events"], log=say)
        say("decisions: events go through the command route as well as the mod (an event pending "
            f"for {tag} is answered by the game's own command"
            + ("" if unproven["events"] else "; its layout is not confirmed, so nothing is posted "
               "until it is, or until --command-route names events-unproven") + ")")
    if "diplomacy" in built:
        # the mod's own route, as Delivery.deliver hands a rule's send back to this one (#1474)
        routes["diplomacy"] = deskcmd.DiplomacyRoute(tag, getattr(delivery, "deliver_mod", delivery.deliver),
                                                     link.channel, indexes,
                                                     unproven=unproven["diplomacy"], log=say)
        say("decisions: diplomacy goes through the command route as well as the mod (a send is "
            "posted as the diplomacy screen's command"
            + ("" if routes["diplomacy"].usable() else "; its layout is not confirmed, so nothing is "
               "posted until it is, or until --command-route names diplomacy-unproven") + ")")
        command_routes = getattr(delivery, "command_routes", None)
        if isinstance(command_routes, dict):
            from . import likely_answer, live_routes, person_requests, send_request, sent_requests
            from .requestcmd import HeldRequestRoute

            sends = send_request.SendRoute(tag, link.channel, autosave, indexes,
                                           unproven=unproven["diplomacy"], log=say)
            routes["diplomacy"].waits = sends.waits
            # what became of each request sent, by either route (#1475)
            sends.ledger = routes["diplomacy"].ledger = sent_requests.SENT[tag.upper()] = (
                sent_requests.SentRequests(tag, autosave.parent, run_dir, save=sends.save_now, log=say))
            # whether they would agree, before it is sent, and why not, after (#1475)
            likely_answer.ASK[tag.upper()] = likely_answer.AnswerRoute(
                tag, lambda order, rule=None: None, link.channel, indexes,
                unproven=unproven["diplomacy"], log=say).ask
            sends.ledger.why = lambda country, request: likely_answer.why_not(tag, country, request)
            command_routes[deskcmd.STEER_ORDER] = routes["diplomacy"].carry
            if sends.offers(send_request.ORDER):
                command_routes[send_request.ORDER] = sends
                send_request.ROUTED.add(tag.upper())
                live_routes.carry_by_command([send_request.ORDER])
                say("decisions: send_request goes through the command route (access, docking and "
                    "air base requests, as the diplomacy screen's command)")
            requests = HeldRequestRoute(tag, link.channel, indexes, run_dir, person=person,
                                        autosave=autosave, unproven=unproven["diplomacy"], log=say)
            if all(requests._usable(name) for name in requests.needed):
                routes["diplomacy"].requests = requests
                requests.ahead = routes["diplomacy"].answer_to      # its standing answers (#1477)
                command_routes[person_requests.ORDER] = requests
                person_requests.ROUTED.add(tag.upper())
                if person:
                    person_requests.PERSON[tag.upper()] = person.upper()
                live_routes.carry_by_command([person_requests.ORDER])
                say("decisions: answer_request goes through the command route (a person's requests: "
                    + ("held for the LLM and answered by the popup's own command; where the DLL cannot "
                       "hold them, " if person and requests.usable_hold() else "")
                    + "the matching proposal, or the country's automatic response)")
                if requests.usable_hold():
                    say(f"decisions: held for {tag} to answer: " + requests.holds_text())
                    # one filter list per country (#1275): the air and navy route's, when it has
                    # one, sends this route's entries with its own
                    deskcmd.REQUEST_HOLDS[tag.upper()] = requests
                    deskcmd.AI_FILTERS[tag.upper()] = requests
    if "focus" in built:
        routes["focus"] = deskcmd.FocusRoute(tag, delivery.deliver, link.channel, autosave, indexes,
                                             index=index, unproven=unproven["focus"], log=say)
        say("decisions: a focus pick goes through the command route as well as the mod's pick gate "
            "(started by the focus window's own command when the slot is free"
            + ("" if unproven["focus"] else "; its layout is not confirmed, so nothing is posted "
               "until it is, or until --command-route names focus-unproven") + ")")
    if "doctrines" in built:
        from .baked_effects import doctrines

        command_routes = getattr(delivery, "command_routes", None)
        if isinstance(command_routes, dict):
            command_routes[deskcmd.DOCTRINE_ORDER] = deskcmd.DoctrineRoute(
                tag, delivery.deliver_mod, link.channel, autosave, indexes,
                lambda: doctrines(index) if index is not None else {},
                unproven=unproven["doctrines"], log=say)
            say("decisions: set_doctrine goes through the command route instead of the mod (the "
                "officer corps screen's own command; the mod's order only when it cannot be posted"
                + ("" if unproven["doctrines"] else "; its layouts are not confirmed, so nothing "
                   "is posted until they are, or until --command-route names doctrines-unproven")
                + ")")
        built = [k for k in built if k != "doctrines"]     # not a desk kind: no desk route
    if "projects" in built:
        from . import live_routes, projectcmd

        command_routes = getattr(delivery, "command_routes", None)
        if isinstance(command_routes, dict):
            route = projectcmd.ProjectRoute(
                tag, link.channel, autosave, indexes, lambda: projectcmd.specializations(index),
                dlcs=getattr(getattr(index, "playset", None), "dlcs", None),
                prices=projectcmd.recruit_prices(index), unproven=unproven["projects"], log=say)
            command_routes.update({name: route for name in projectcmd.ORDERS})
            live_routes.carry_by_command(projectcmd.ORDERS)
            projectcmd.ROUTES[tag.upper()] = route          # #1293: the responder keeps its hold
            held = [name for name in projectcmd.ORDERS if not route.offers(name)]
            say("decisions: start_special_project goes through the projects screen's own commands, "
                "as do its scientists, cancelling and dismantling (#1020, #1292)"
                + (f"; not offered, as their layouts are not confirmed: {', '.join(held)}" if held
                   else ""))
        built = [k for k in built if k != "projects"]      # not a desk kind: no desk route
    if "raids" in built:
        from . import live_routes, projects_raids

        command_routes = getattr(delivery, "command_routes", None)
        if isinstance(command_routes, dict):
            route = deskcmd.RaidRoute(tag, delivery.deliver_mod, link.channel, autosave, indexes,
                                      index, unproven=unproven["raids"], log=say)
            for name in deskcmd.RAID_ORDERS:
                command_routes[name] = route
            projects_raids.ROUTED.add(tag.upper())
            projects_raids.ODDS[tag.upper()] = route.odds          # #1247
            projects_raids.REACH[tag.upper()] = route.reach        # #1256
            # #1120, #1218: the LLM runs this country's raids, so the game's raid AI is held for
            # it (the hold's layout is confirmed; a lease the DLL lets lapse by itself)
            deskcmd.RAID_HOLDS[tag.upper()] = route.keep_hold
            deskcmd.RAID_WARNS[tag.upper()] = route.read_saves     # #1502: each newest save
            deskcmd.RAID_SWEEPS[tag.upper()] = route.sweep         # W1b: daily, its own thread
            projects_raids.SAVE_FED.add(tag.upper())                 # #1502 W1: its own save read
            live_routes.carry_by_command(deskcmd.RAID_ORDERS)
            say("decisions: plan_raid, launch_raid, cancel_raid, set_raid_risk and "
                "set_raid_auto_launch go through the command route "
                "(the raids screen's own commands; no effect carries a raid, so there is no mod "
                "route"
                "; the game's raid AI is held for this country while the harness runs)")
        built = [k for k in built if k != "raids"]         # not a desk kind: no desk route
    if "research" in built:
        from . import live_routes, researchcmd, savescan, tech_view

        command_routes = getattr(delivery, "command_routes", None)
        route = researchcmd.ResearchRoute(
            tag, link.channel, autosave, indexes,
            lambda: savescan.cached(index, "tech_tree", tech_view.tree) if index is not None else {},
            index, unproven=unproven["research"], log=say)
        if isinstance(command_routes, dict) and route.usable():
            command_routes[researchcmd.ORDER] = route
            live_routes.carry_by_command([researchcmd.ORDER])
            say("decisions: set_research goes through the command route (the research screen's own "
                "command; steer_research stays the mod's)")
        elif isinstance(command_routes, dict):
            say("decisions: research has a command route, but its layout is not confirmed: "
                "set_research is not offered until it is, or until --command-route names "
                "research-unproven")
        built = [k for k in built if k != "research"]      # not a desk kind: no desk route
    if "templates" in built:
        from . import live_routes, templatecmd

        command_routes = getattr(delivery, "command_routes", None)
        route = templatecmd.TemplateRoute(tag, link.channel, autosave, indexes, index,
                                          templatecmd.charger(delivery, tag), run_dir,
                                          unproven=unproven["templates"], log=say)
        if isinstance(command_routes, dict) and route.usable():
            command_routes[templatecmd.ORDER] = route
            templatecmd.ROUTES[tag.upper()] = route
            live_routes.carry_by_command([templatecmd.ORDER])
            say("decisions: set_template goes through the command route (the division designer's own "
                "command, at the designer's full price)")
        else:
            say("decisions: templates have a command route, but its layouts are not confirmed: "
                "set_template is not offered until they are, or until --command-route names "
                "templates-unproven")
        built = [k for k in built if k != "templates"]     # not a desk kind: no desk route
    if "trade" in built:
        from . import live_routes, tradecmd

        command_routes = getattr(delivery, "command_routes", None)
        route = tradecmd.TradeRoute(tag, link.channel, autosave, indexes, index, run_dir,
                                    unproven=unproven["trade"], log=say)
        if isinstance(command_routes, dict) and route.usable():
            command_routes[tradecmd.ORDER] = route
            tradecmd.ROUTES[tag.upper()] = route
            live_routes.carry_by_command([tradecmd.ORDER])
            say("decisions: trade_resource goes through the command route (the trade screen's own "
                "command; the game's AI still trades beside it and may cut a purchase)")
        else:
            say("decisions: trade has a command route, but its layout is not confirmed: "
                "trade_resource is not offered until it is, or until --command-route names "
                "trade-unproven")
        built = [k for k in built if k != "trade"]         # not a desk kind: no desk route
    if "intelligence" in built:
        _intelligence_route(tag, delivery, link, autosave, indexes, index,
                            unproven["intelligence"], say)
        built = [k for k in built if k != "intelligence"]  # not a desk kind: no desk route
    domains = [k for k in ("air", "navy") if k in built]
    if domains:
        from . import airnavy_cmd, live_routes

        command_routes = getattr(delivery, "command_routes", None)
        if isinstance(command_routes, dict):
            profile = getattr(args, "_profile", None)
            filtered = [k for k in domains if k in getattr(profile, "aifilter", ())]
            route = deskcmd.AirNavyRoute(tag, delivery.deliver_mod, link.channel, autosave, indexes,
                                         index, domains=domains,
                                         unproven=[k for k in domains if unproven[k]],
                                         filtered=filtered, log=say)
            for name in deskcmd.AIRNAVY_ORDERS:
                command_routes[name] = route
            airnavy_cmd.ROUTED.add(tag.upper())
            airnavy_cmd.BOOKS[tag.upper()] = route
            live_routes.carry_by_command(deskcmd.AIRNAVY_ORDERS)
            if filtered:
                # #1275: the DLL keeps the game's AI off the fleets and wings the LLM ordered.
                # #1459: on by itself in the commander preset; aifilter=off turns it off
                deskcmd.AI_FILTERS[tag.upper()] = route
                say(f"decisions: the game's AI may not order the {' and '.join(filtered)} units the "
                    "LLM ordered (the command DLL's AI filter; aifilter=off turns it off); they "
                    "go back to it on release, while the LLM is offline, when the harness stops, "
                    "and by themselves within "
                    f"{route.FILTER_LEASE_S} s if it dies")
            closed = [k for k in domains if not unproven[k]]
            say(f"decisions: {' and '.join(domains)} orders (wing_order, fleet_order) go through the "
                "command route (the air and navy screens' own commands, with agreeing steering and "
                "standing orders against the AI's undo)"
                + (f"; the {' and '.join(closed)} layouts are not confirmed, so nothing is posted "
                   "until they are, or until --command-route names air-unproven / navy-unproven"
                   if closed else "") + ")")
        built = [k for k in built if k not in ("air", "navy")]   # not desk kinds
    _offer_only_postable(delivery, say)
    return decisions.routes_for(delivery.deliver, routes, built)


def _offer_only_postable(delivery, say) -> None:
    """#1248: a kind a command route carries is offered only when the route can post it, and
    an action it cannot post is taken out of the kind's choices (by the layouts' status)."""
    from . import live_routes

    command_routes = getattr(delivery, "command_routes", None)
    if not isinstance(command_routes, dict):
        return
    for kind in live_routes.offer_only_postable(command_routes):
        say(f"decisions: {kind} is not offered: its command layouts are not confirmed for this "
            "game build, so the command route cannot post it")
    for kind in sorted(command_routes):
        for arg, values in live_routes.withheld_values(kind).items():
            say(f"decisions: {kind} {arg} {', '.join(values)} not offered: their command layouts "
                "are not confirmed for this game build")


def _intelligence_route(tag: str, delivery, link, autosave: Path, indexes, index, unproven: bool,
                        say) -> None:
    """The intelligence screens' orders by command (#1075) and the hold on the AI's spies (#1074),
    when their layouts may be posted; otherwise the agency stays with the AI and its steers."""
    from . import espionage, live_routes, prodcmd, spycmd

    command_routes = getattr(delivery, "command_routes", None)
    if not isinstance(command_routes, dict):
        return

    def on_hold(held: bool) -> None:
        live_routes.replace_by_command(spycmd.STEERS, spycmd.STEERS_OFF if held else None)

    route = spycmd.SpyRoute(tag, delivery.deliver_mod, link.channel, autosave, indexes, index,
                            unproven=unproven, log=say, on_hold=on_hold)
    if not route.usable():
        say("decisions: the intelligence commands' layouts are not confirmed, so nothing is posted: "
            "the game's AI runs the agency and the steering orders stand, until they are confirmed "
            "or --command-route names intelligence-unproven")
        return
    try:
        indexes()
    except prodcmd.NotNow as exc:
        if not exc.later:       # a mod whose country numbers are not confirmed (#1198): no order, no hold
            say(f"decisions: the intelligence commands post nothing in this game ({exc}): the "
                "game's AI runs the agency and the steering orders stand")
            return
    for name in spycmd.ORDERS:
        command_routes[name] = route
    espionage.ROUTED.add(tag.upper())
    live_routes.carry_by_command(spycmd.ORDERS)
    live_routes.open_values("run_agency", "action", route.master_orders())
    live_routes.open_values("change_operation", "change", route.change_orders())
    route.holder.start()
    say(f"decisions: {', '.join(spycmd.ORDERS)} go through the command route (the intelligence "
        "screen's own commands; no effect does it at a player's cost, so there is no mod route), "
        "and the game's AI is held off this country's spies while the harness runs")


def cmd_play_ai(args: argparse.Namespace) -> int:
    """``play-ai``: play single player against LLM countries, set up in one go."""
    from . import paths, play_session
    from .setup_model import find_install, load_countries

    if args.shortcut:
        print(f"created {play_session.make_shortcut()}")
        return 0
    game_dir = Path(args.game_dir) if args.game_dir else find_install()
    # Not the working folder (cwd): a Continue from another folder, or from the desktop shortcut,
    # must find the same session, and a OneDrive checkout must not hold the live world tree.
    runs = Path(args.runs) if args.runs else play_session.default_runs_root()
    if args.hook_docs and not args.user_dir:
        print("Cannot start: --hook-docs needs --user-dir (the folder the hooked game uses)",
              file=sys.stderr)
        return 1
    debug_on, debug_line, debug_refused = play_session.rig_debug_mode(
        bool(getattr(args, "rig_debug_mode", False)), hook_docs=bool(args.hook_docs),
        no_launch=bool(args.no_launch))
    if debug_refused:
        print(f"Cannot start: {debug_line}", file=sys.stderr)
        return 1
    if debug_line:
        print(debug_line)
    if args.user_dir:
        # The test mode (#339): this folder for everything play-ai and what it starts write and
        # read, the harness's own small files and the session folder included.
        user_dir = Path(args.user_dir).resolve()
        if not (args.hook_docs or args.no_launch):
            # An unhooked game would use the real Documents folder while the harness read PATH.
            print("Cannot start: --user-dir launches the game only with --hook-docs (without it the "
                  "game would use the real Documents folder); add --hook-docs, or --no-launch for "
                  "a dry run", file=sys.stderr)
            return 1
        if not user_dir.is_dir():
            print(f"Cannot start: --user-dir {user_dir} is not a folder", file=sys.stderr)
            return 1
        from .docs_hook import HookError

        try:
            play_session.check_user_dir(user_dir)
        except HookError as exc:
            print(f"Cannot start: --user-dir {exc}", file=sys.stderr)
            return 1
        if not args.runs:
            runs = user_dir / "harness-runs"
        play_session.use_user_dir(user_dir, runs.resolve())
    else:
        user_dir = paths.find_game_dir()
    if game_dir is None or user_dir is None:
        print("Cannot start: Hearts of Iron IV was not found (pass --game-dir)", file=sys.stderr)
        return 1
    me, ais = (args.me or "").upper(), [t.strip().upper() for t in (args.ai or "").split(",") if t.strip()]
    if args.no_person and not ais:
        # #889: nobody plays, so there is no country to ask the person for
        print("Cannot start: --no-person needs the LLM countries in --ai (e.g. --ai GER,SOV)",
              file=sys.stderr)
        return 1
    if args.no_person:
        me = None
    elif not me or not ais:
        try:
            from . import paths, playset_names

            # the countries as the playset the game will load names them (a mod's own RUS)
            user = (Path(args.user_dir).resolve() if args.user_dir else None) or next(
                (d for d in paths.game_dirs() if (d / "dlc_load.json").is_file()), None)
            playset = playset_names.user_playset(game_dir, user)
            if playset is not None and playset.mods:
                print(f"Reading the country names of {playset.name} (the first time takes a while)...")
            me, ais = play_session.ask_countries(load_countries(game_dir, playset))
        except EOFError:
            print("Cannot start: no countries given and no terminal to ask in: pass --me and --ai "
                  "(e.g. --me POL --ai GER)", file=sys.stderr)
            return 1
    if not args.user_dir:
        if not args.runs:
            # A session kept by an earlier play-ai (under the folder it ran in, or the checkout the
            # old shortcut ran in) is continued, not replaced by a new 1936 game.
            runs = play_session.choose_runs_root(runs, play_session.matchup_name(me, ais),
                                                 new=args.new)
        runs = runs.resolve()
        play_session.use_runs_root(runs)
    print(f"Sessions are kept in {runs} (the LLM's world view in {os.environ.get('HOI4_TREE_ROOT')}).")
    from . import control_profile as CP

    try:
        profile = _control_profile(args)
    except CP.ControlError as exc:
        print(f"Cannot start: {exc}", file=sys.stderr)
        return 1
    for line in CP.describe(profile):
        print(line)
    decide = profile.decide()
    told = {}
    for item in args.tell or []:
        tag, _, text = item.partition(":")
        told[tag.strip().upper()] = text.strip()
    briefs = {}
    for item in getattr(args, "brief", None) or []:
        # TAG:PATH for one country, PATH for every AI country ("C:/..." is a path, not a tag).
        head, sep, rest = item.partition(":")
        if sep and len(head) == 3 and head.isalnum():
            briefs[head.upper()] = rest.strip()
        else:
            briefs["*"] = item.strip()
    from . import clock as game_clock

    owner = game_clock.owner_for(me or None, getattr(args, "clock", None))
    asked_dll, by_default = _dll_request(args)
    # Built in a thread while the countries plan (play_session.Session.run resolves it after
    # plans()): the default adds no start-up time, and a failed build is one line, never a refusal.
    command_dll = _DllBuild(asked_dll, game_dir, runs, print, by_default)
    dll_on = command_dll.expected
    from . import pace as pace_mod
    from .responder import GATHER_ENV, GATHER_WAR_ENV

    for flag, env_name in (("hold_cap", pace_mod.CAP_ENV), ("hold_share", pace_mod.SHARE_ENV),
                           ("plan_gather", GATHER_ENV), ("plan_gather_war", GATHER_WAR_ENV)):
        if getattr(args, flag, None) is not None:
            os.environ[env_name] = str(getattr(args, flag))        # the responders read it
    from . import pausing

    try:
        pause_setting = pausing.setting(args, profile)
    except ValueError as exc:
        print(f"Cannot start: {exc}", file=sys.stderr)
        return 1
    from . import pacer

    pace_setting = pacer.setting(args, profile)
    hold = pausing.hold_mode(pause_setting, bool(me))
    allow = pausing.tool(pause_setting, bool(me), profile.levels.get("timing"))
    llm_clock = {pausing.TOOL_NONE: "the LLM countries have no clock tool",
                 pausing.TOOL_SPEED: "the LLM countries may set the speed but not pause",
                 pausing.TOOL_FULL: "the LLM countries may pause and set the speed"}[allow]
    if owner == game_clock.HARNESS and dll_on and hold in pace_mod.PACED_MODES:
        print(f"The game clock is the harness's (pause={pause_setting}): {pace_mod.from_env().text()}"
              + (" about the country itself" if hold == pace_mod.OWN_MODE else "")
              + " while an LLM country decides (desk questions and other turns are answered with "
              f"the game running), and {llm_clock}.")
    elif owner == game_clock.HARNESS and dll_on and hold != "off":
        print(f"The game clock is the harness's (pause={pause_setting}): it is held ({hold}) while "
              f"an LLM country decides, and {llm_clock}.")
    elif owner == game_clock.HARNESS and dll_on:
        print(f"The game clock is the harness's (pause={pause_setting}): the harness never pauses "
              f"the game, and {llm_clock}.")
    if owner == game_clock.HARNESS and dll_on:
        print(pacer.describe(pace_setting))
    elif dll_on:
        print("The game clock is yours: the harness does not pause the game or change its speed.")
    elif owner == game_clock.HARNESS:
        # #878: no DLL, no hold. Said before the countries plan, so a person who asked the harness
        # for the clock is not left thinking the game waits while an LLM country decides.
        asked = (" (--clock harness)" if getattr(args, "clock", None) == game_clock.HARNESS
                 else "")
        print(f"Nobody holds the game clock{asked}: without --command-dll it runs at the game's own "
              "speed while an LLM country decides, and the LLM countries cannot pause it or set "
              "its speed. Holding it needs --command-dll.")
    from . import role_models as RM

    try:
        role_models = RM.gather(getattr(args, "role_model", None), getattr(args, "models_config", None))
    except (RM.RoleModelError, OSError, ValueError) as exc:
        print(f"Cannot start: {exc}", file=sys.stderr)
        return 1
    session = play_session.Session(me, ais, game_dir=game_dir, user_dir=user_dir,
                                   run_root=runs, model=args.model, instructions=told, briefs=briefs,
                                   new=args.new, spectate=args.spectate,
                                   chat_model=args.chat_model, live_channel=args.live_channel,
                                   start=args.start, hook_docs=args.hook_docs,
                                   launch_game=not args.no_launch, debrief=args.debrief,
                                   talk=getattr(args, "talk", None) or "normal",
                                   vanilla=bool(getattr(args, "vanilla", False)),
                                   decide=decide, clock_owner=owner,
                                   # a build still running is resolved by the session after the
                                   # plans; a path or none is passed as it is
                                   command_dll=(command_dll if command_dll.asked == "build"
                                                else command_dll.result()),
                                   clock_hold=hold, pause=pause_setting, pace=pace_setting,
                                   command_route=",".join(profile.route_words()) or None,
                                   control=profile.text(),
                                   continue_save=getattr(args, "continue_save", None),
                                   role_models=role_models, debug_mode=debug_on,
                                   arm=getattr(args, "arm", None) or "llm",
                                   fresh_save=getattr(args, "fresh_save", None),
                                   answer_ticks=args.answer_ticks,
                                   # #1093: each country's start is read ahead while it plans
                                   warmup=True)
    code = session.run()
    if args.pause_at_end:
        input("Press Enter to close this window.")
    return code


def cmd_check(args: argparse.Namespace) -> int:
    """``check``: what Play needs on this PC, each problem with its fix (#1054)."""
    from . import prereqs

    checks = prereqs.check_all(Path(args.game_dir) if args.game_dir else None)
    for line in prereqs.report(checks):
        print(line)
    return 1 if any(c.level == prereqs.PROBLEM for c in checks) else 0


def cmd_control(args: argparse.Namespace) -> int:
    """``control``: the resolved control profile and the AI mod report, read only (#641)."""
    import dataclasses

    from . import control_profile as CP
    from . import pacer, paths, pausing

    try:
        profile = _control_profile(args)
        if getattr(args, "pace", None):
            profile = dataclasses.replace(profile, pace=pacer.word(args.pace))
        if getattr(args, "pause", None):
            profile = dataclasses.replace(profile, pause=pausing.word(args.pause))
    except (CP.ControlError, ValueError) as exc:
        print(f"control: {exc}", file=sys.stderr)
        return 2
    if args.json:
        timing = profile.levels["timing"]
        print(json.dumps({"preset": profile.preset, "levels": dict(profile.levels),
                          "unproven": sorted(profile.unproven), "unpaired": profile.unpaired,
                          "route_words": profile.route_words(), "decide": profile.decide(),
                          "pause": profile.pause, "pace": profile.pace,
                          "pausing": {who: {"harness_hold": pausing.hold_mode(profile.pause, person),
                                            "llm_clock": pausing.tool(profile.pause, person, timing)}
                                      for who, person in (("no_person", False), ("person", True))}},
                         indent=1))
        return 0
    for line in CP.describe(profile):
        print(line)
    user = Path(args.user_dir) if args.user_dir else paths.find_game_dir()
    _ai_mods_report(profile, user, print)
    return 0


def cmd_clock(args: argparse.Namespace) -> int:
    """``clock``: pause, resume, set the speed of, or save a play-ai session's game through the
    command DLL. Nothing is typed or clicked; a clock a person owns is refused."""
    from . import clock as game_clock

    def say(text: str) -> None:
        print(text, file=sys.stderr)

    try:
        clock = game_clock.for_session(Path(args.run), dll=args.command_dll, user_dir=args.user_dir,
                                       log=say)
        if args.speed is not None and args.what != "speed":
            raise game_clock.ClockRefused(f"{args.what} takes no number")
        if args.what == "pause":
            print("paused" if clock.pause() else "already paused")
        elif args.what == "resume":
            print("resumed" if clock.resume() else "already running")
        elif args.what == "speed":
            if args.speed is None:
                raise game_clock.ClockRefused("speed needs a number, 1 to 5")
            from .pacer import asked

            folder = Path(args.run) / "clock"
            folder.mkdir(parents=True, exist_ok=True)
            with game_clock._DirLock(folder / "lock"):
                clock.set_speed(args.speed)
                asked(folder, args.speed, command=True)     # the pacer's top speed (#1567)
            print(f"speed {args.speed}")
        elif args.what == "save":
            clock.save()
            print("autosave asked for (save games/autosave.hoi4)")
        if args.what in ("state", "pause", "resume", "speed"):
            print(clock.state().text())
    except (game_clock.ClockRefused, ValueError) as exc:   # ValueError: a layout not confirmed
        print(f"clock: {exc}", file=sys.stderr)
        return 1
    return 0


def cmd_debrief(args: argparse.Namespace) -> int:
    """``debrief``: after a play-ai game, each AI country says what it was really doing."""
    from . import debrief

    run = Path(args.run)
    if not (run / "session.json").exists() and not any(run.glob("*/baked_plan.json")):
        print(f"debrief: {run} is not a play-ai session folder (no session.json)", file=sys.stderr)
        return 1
    from . import role_models as RM

    try:
        model = RM.gather(getattr(args, "role_model", None),
                          getattr(args, "models_config", None)).get("debrief", args.model)
    except (RM.RoleModelError, OSError, ValueError) as exc:
        print(f"debrief: {exc}", file=sys.stderr)
        return 1
    path = debrief.run(run, model=model, cap_s=args.cap)
    return 0 if path else 1


def cmd_cost(args: argparse.Namespace) -> int:
    """``cost <run>``: tokens and API-equivalent cost per role and per country (usage_ledger.py)."""
    from . import usage_ledger

    run = Path(args.run)
    if not run.exists():
        print(f"cost: {run} does not exist", file=sys.stderr)
        return 1
    rep = usage_ledger.report(run)
    if args.json:
        print(json.dumps({"run": str(run), "estimated": rep.estimated,
                          "api_equivalent_usd": round(rep.usd(), 4),
                          "lines": [{**{k: getattr(x, k) for k in (
                              "tag", "role", "model", "turns", "input", "cache_read", "cache_write",
                              "output", "estimated")}, "api_equivalent_usd": x.usd}
                                    for x in rep.lines]}, indent=2))
    else:
        print(usage_ledger.text(rep, markdown=args.markdown))
    return 0 if rep.lines else 1


def cmd_speed5(args: argparse.Namespace) -> int:
    """``speed5 <run>``: how close a run is to a seamless game at speed 5 (speed5.py, #644)."""
    from . import speed5

    return speed5.main([str(args.run)] + (["--json"] if args.json else []))


def cmd_production_ledger(args: argparse.Namespace) -> int:
    """``production-ledger``: the production ledger of a session after the fact (#570): what each
    production order did, from the session's rows, its game.log and any saves."""
    from . import prod_ledger

    run = Path(args.run)
    folder = run / args.tag.lower() if (run / args.tag.lower()).is_dir() else run
    if not (folder / "deliver.jsonl").exists() and not args.log:
        print(f"production-ledger: no deliver.jsonl in {folder} and no --log", file=sys.stderr)
        return 1
    led = prod_ledger.build(folder, args.tag, Path(args.log) if args.log else None,
                            [Path(p) for p in args.save or []])
    text = led.page() + "\n" + led.section()
    if args.out:
        Path(args.out).write_text(text, encoding="utf-8")
        print(f"production ledger written to {args.out}")
    else:
        print(text)
    return 0


def cmd_setup(args: argparse.Namespace) -> int:
    """``setup``: the window for who plays which country, with which model (docs/setup.md)."""
    from .setup_gui import run

    return run()


def cmd_chat_overlay(args: argparse.Namespace) -> int:
    """``chat-overlay``: the chat drawn on the game window (hoi4_harness/chat_overlay.py)."""
    from .chat_overlay import LINGER_S, run, run_stand_in

    if getattr(args, "stand_in", False):
        return run_stand_in()
    linger = getattr(args, "linger", None)
    return run(args.to, Path(args.chat) if args.chat else None,
               spectate=True if getattr(args, "spectate", False) else None,
               parent_pid=getattr(args, "parent_pid", None),
               pid_file=Path(args.pid_file) if getattr(args, "pid_file", None) else None,
               linger_s=LINGER_S if linger is None else float(linger) * 60,
               **overlay_countries(args))


def overlay_countries(args: argparse.Namespace) -> dict:
    """``chat-overlay --me/--ai``: ``{"me", "ais"}`` for chat_overlay.run, or {} when neither
    was given (the panel then reads the registry and game.log as before)."""
    me = (getattr(args, "me", None) or "").strip().upper() or None
    ais = [t.strip().upper() for v in (getattr(args, "ai", None) or []) for t in v.split(",")
           if t.strip()]
    if me is None and not getattr(args, "ai", None):
        return {}
    return {"me": me, "ais": ais}


def cmd_chat_gui(args: argparse.Namespace) -> int:
    """``chat-gui``: the chat window (docs/chat.md)."""
    from .chat_gui import run

    return run(Path(args.chat) if args.chat else None)


def cmd_guide(args: argparse.Namespace) -> int:
    """``guide``: leave advice for a running campaign, or list / clear what stands."""
    from .campaign import inbox

    run_dir = Path(args.run_dir)
    if not run_dir.is_dir():
        print(f"guide: {run_dir} is not a run directory", file=sys.stderr)
        return 1
    text = " ".join(args.text).strip()
    did = False
    if args.expire is not None:
        gone = inbox.expire(run_dir, args.expire)
        print(f"expired {len(gone)} item(s) older than {args.expire:g} day(s)")
        did = True
    if args.remove:
        gone = inbox.clear(run_dir, args.remove)
        print(f"removed {len(gone)} item(s): {', '.join(f'#{i}' for i in gone) or 'none matched'}")
        did = True
    if args.clear:
        gone = inbox.clear(run_dir)
        print(f"cleared {len(gone)} item(s)")
        did = True
    if text:
        try:
            item = inbox.add(run_dir, text)
        except ValueError as exc:
            print(f"guide: {exc}", file=sys.stderr)
            return 1
        print(f"added #{item.id}: the run reads it at its next turn and wakes the model for it")
        did = True
    if args.list or not did:
        items = inbox.active(run_dir)
        if not items:
            print("no standing guidance")
        for item in items:
            print(f"#{item.id} [{item.ts}] {item.text}")
    return 0


def cmd_domains(args: argparse.Namespace) -> int:
    """``domains``: move a co-op domain between the person and the model, mid-game (#31)."""
    from .control import DOMAINS
    from .coop import DomainBoard

    run_dir = Path(args.run_dir)
    if not run_dir.is_dir():
        print(f"domains: {run_dir} is not a run directory", file=sys.stderr)
        return 1
    board = DomainBoard(run_dir)
    moves = [(d, "human") for d in args.take] + [(d, "llm") for d in args.give]
    for domain, to in moves:
        names = list(DOMAINS) if domain == "all" else [domain]
        for name in names:
            try:
                row = board.post(name, to)
            except ValueError as exc:
                print(f"domains: {exc}", file=sys.stderr)
                return 1
            who = "you hold" if to == "human" else "the model holds"
            print(f"#{row['id']}: {who} {name} from the run's next turn")
    if not moves:
        rows = board.rows()
        if not rows:
            print("no domain has moved in this run")
        for row in rows:
            print(f"#{row['id']} {row['domain']} -> {'you' if row['to'] == 'human' else 'the model'}"
                  f" ({row.get('source', 'command')})")
    return 0


def cmd_play(args: argparse.Namespace) -> int:
    config = _config_from_args(args)
    if config.campaign:
        return cmd_campaign(args, config)
    if config.rival:
        with keep_awake_for(config, lambda line: print(line, file=sys.stderr)):
            return cmd_rival(args, config)
    if config.handover and config.advisor:
        print("play: --advisor never acts, so there is nothing to hand over; pick one",
              file=sys.stderr)
        return 2
    from .coop import validate as validate_coop

    if problems := validate_coop(config):
        print("play: " + "; ".join(problems), file=sys.stderr)
        return 2
    try:
        env = _env_from_config(config)
        first = env.reset()
    except (FileNotFoundError, RuntimeError) as exc:
        print(f"play: {exc}", file=sys.stderr)
        return 1
    if config.multiplayer:
        from .adapters.mp_chat import attach as attach_mp_chat

        attach_mp_chat(env, config)         # send_message to a human goes to the game's own chat
    if config.telemetry_hours is not None and config.adapter == "headless":
        tag = (config.country or first.state.country or "").strip()
        tag = "" if tag == "___" else tag
        cadence.apply(cadence.console(env.adapter), tag, config.telemetry_hours,
                      lambda line: print(line, file=sys.stderr))
    run_dir = config.run_dir
    resume = bool(getattr(args, "resume", False))

    def echo(line: str) -> None:
        print(line, file=sys.stderr)      # stdout stays the final JSON, for piping

    loop = AgentLoop(
        env=env,
        planner=build_llm(config.planner) if config.planner_active else None,
        config=config,
        # A fresh run starts with no memory, as it starts with an empty
        # transcript; only --resume carries the old one forward.
        memory=Memory.load(run_dir / "memory.json") if resume else Memory(),
        transcript_path=run_dir / "transcript.jsonl",
        resume=resume,
        progress=None if args.quiet else echo,
    )
    if resume and loop.report.resumed_from:
        print(f"resuming {run_dir}: {loop.report.turns} turns already played", file=sys.stderr)
    if env.handover is not None:
        # What the player was shown as queued is what runs when they hand over,
        # across a restart; a fresh run starts empty.
        if resume and (restored := env.handover.restore()):
            print(f"handover: {restored} queued action(s) restored", file=sys.stderr)
        elif not resume:
            env.handover.clear()
    from .coop import CoopGuidance, wants_guidance

    if wants_guidance(config) and loop.supervisor is None:
        if env.chat is None and (config.chat or not config.multiplayer):
            # The person talks to the model, and gets "here is what I did", in the file chat
            # (`hoi4-harness chat`); a multiplayer game talks through the game's own chat.
            from .chat import ChatChannel, ChatLog

            tag = (config.country or first.state.country or "LLM").upper()
            env.attach_chat(ChatChannel(ChatLog(config.chat_path), tag, run_dir / "chat_seen.json"))
        loop.supervisor = CoopGuidance(run_dir, loop)
        if config.multiplayer and env.mp_chat is not None:
            from .adapters.mp_chat import find_driver
            from .adapters.mp_chat_reader import build_reader

            fake = getattr(env.adapter, "fake_game", None)
            reader, note = build_reader(config, find_driver(env.adapter), env.mp_chat,
                                        backend=getattr(fake, "chat_ocr", None))
            if reader is not None:
                loop.supervisor.incoming = reader
            echo(f"multiplayer chat: {note if reader is not None else 'not read (' + note + ')'}")
    listener = None
    if env.handover is not None:
        from .coop import build_hotkey_listener, wire_handover

        if wire_handover(env, config) is not None and config.handover_mode == "approve" \
                and env.confirm_hook is None:
            # Approve mode IS the confirmation: ask in the terminal even without --confirm.
            env.confirm_hook = TerminalConfirmer(loop.transcript)
        try:
            listener = build_hotkey_listener(config)
            if listener is not None:
                listener.start(env.handover.grant)
                echo(f"handover: hotkey {config.handover_hotkey} grants a window")
        except RuntimeError as exc:
            print(f"play: {exc}", file=sys.stderr)
            return 2
    if getattr(args, "confirm", False):
        # The hook is the gate's only UI; without this flag a live gated action
        # runs unanswered, which is what keeps unattended runs working.
        env.confirm_hook = TerminalConfirmer(loop.transcript)
        if not config.require_confirmation:
            echo("confirm: the gate is off (--allow-all), so nothing will be asked")
        elif config.dry_run:
            echo("confirm: dry run refuses irreversible actions before the prompt; use --live")
    # Only a headless run types into the game; keep the PC awake for it (no-op when not live).
    awake = (keep_awake_for(config, lambda line: print(line, file=sys.stderr))
             if config.adapter == "headless" else nullcontext())
    try:
        with awake:
            report = loop.run(config.turns)
    finally:
        if listener is not None:
            listener.stop()
    loop.memory.save(run_dir / "memory.json")
    print(json.dumps(report.to_dict(), indent=2, default=str))
    return 0


def cmd_headless_check(args: argparse.Namespace) -> int:
    from .headless_check import run_checks

    args.headless = True
    config = _config_from_args(args)
    if config.dry_run:
        print("headless-check: it sends keys and starts the clock, so it needs --live "
              "(or a fake game). Load the game, pause it, put it in front, and re-run.",
              file=sys.stderr)
        return 2
    try:
        adapter = build_adapter(config)
    except (FileNotFoundError, ValueError) as exc:
        print(f"headless-check: {exc}", file=sys.stderr)
        return 1
    results = run_checks(adapter, days=args.days or 7)
    failed = [r.name for r in results if not r.ok]
    print(f"{len(results) - len(failed)} of {len(results)} passed"
          + (f"; failed: {', '.join(failed)}" if failed else ""))
    return 1 if failed else 0


def cmd_fakegame(args: argparse.Namespace) -> int:
    import threading

    from .fakegame import FakeGame, demo_index

    base = Path(args.dir)
    if args.game_dir:
        from .identifiers import IdentifierIndex, Playset

        index = IdentifierIndex.build(Playset.from_paths(Path(args.game_dir)))
    else:
        index = demo_index(base / "playset")
    game = FakeGame(base / "user", country=args.country.upper(), seed=args.seed or 1936,
                    start=args.start_date or "1936-01-01", index=index)
    print(f"fake game running. log: {game.log_path}", file=sys.stderr)
    print(f"play against it with: hoi4-harness play --headless --fake-game-files {base / 'user'}",
          file=sys.stderr)
    stop = threading.Event()
    try:
        game.serve(stop, time_scale=args.time_scale)
    except KeyboardInterrupt:
        stop.set()
    return 0


def cmd_replay(args: argparse.Namespace) -> int:
    try:
        if args.list_turns:
            print(list_turns(Path(args.transcript)))
            return 0
        if args.turn is None:
            print("replay: pass --turn N to choose a turn (see --list)", file=sys.stderr)
            return 2
        config = _config_from_args(args)
        print(replay_turn(Path(args.transcript), args.turn, config).render())
        return 0
    except (ReplayError, ValueError) as exc:
        # ValueError: a misconfigured provider reaches build_llm here, and its
        # message already says what is wrong and what the options are.
        print(f"replay: {exc}", file=sys.stderr)
        return 1


def _refuse_scenario_overrides(args: argparse.Namespace, command: str) -> bool:
    """A scenario fixes its own game: the mock, its country, its start and its
    seed. Flags that would change them are refused rather than dropped, so a
    score is never mistaken for one measured on something else."""
    given = [
        flag for flag, value in (
            ("--adapter", getattr(args, "adapter", None) not in (None, "mock")),
            ("--country", getattr(args, "country", None)),
            ("--start-date", getattr(args, "start_date", None)),
            ("--seed", getattr(args, "seed", None) is not None),
        ) if value
    ]
    if given:
        print(f"{command}: a scenario fixes its adapter, country, start and seed; "
              f"drop {', '.join(given)} (vary seeds with --seeds N)", file=sys.stderr)
    return bool(given)


def cmd_eval(args: argparse.Namespace) -> int:
    from .eval import SCENARIOS, ScoreCard, run_scenario, run_seeds, write_baselines

    if _refuse_scenario_overrides(args, "eval"):
        return 2
    config = _config_from_args(args)
    if getattr(args, "write_baseline", False) and config.planner_enabled:
        # A baseline recorded from a model run would corrupt the thing every
        # score is compared against, so refuse rather than quietly mis-record.
        print(
            "--write-baseline records reflex-only scores; pass --no-llm to measure them.",
            file=sys.stderr,
        )
        return 2

    seeds = max(1, getattr(args, "seeds", 1) or 1)
    if getattr(args, "write_baseline", False) and seeds > 1:
        print("--write-baseline records one reflex-only run per scenario; drop --seeds.",
              file=sys.stderr)
        return 2
    if args.scenario and args.scenario not in SCENARIOS:
        print(f"eval: unknown scenario {args.scenario!r}. Known: {', '.join(SCENARIOS)}",
              file=sys.stderr)
        return 2

    keys = [args.scenario] if args.scenario else list(SCENARIOS)
    failed = 0
    cards: dict[str, ScoreCard] = {}
    for key in keys:
        if seeds > 1:
            aggregate = run_seeds(SCENARIOS[key], config, seeds, transcript_dir=config.run_dir)
            print(aggregate.render())
            print()
            # --strict means every run passes, not the median one.
            failed += aggregate.low < 1.0
            continue
        card = run_scenario(key, config, transcript_dir=config.run_dir)
        print(card.render())
        print()
        failed += card.score < 1.0
        cards[key] = card
    if getattr(args, "write_baseline", False):
        write_baselines(cards)
    return 0 if not args.strict else min(failed, 1)


def cmd_compare(args: argparse.Namespace) -> int:
    from .eval import compare

    if _refuse_scenario_overrides(args, "compare"):
        return 2
    config = _config_from_args(args)
    specs = [s.strip() for s in args.models.split(",") if s.strip()] if args.models else None
    try:
        print(compare(args.scenario, specs, config, seeds=max(1, args.seeds or 1)).render())
    except KeyError as exc:
        # The scenario is resolved before any model runs; the message names the
        # known ones.
        print(f"compare: {exc.args[0]}", file=sys.stderr)
        return 2
    return 0


def cmd_measure(args: argparse.Namespace) -> int:
    from .eval import CAMPAIGNS, measure, run_scenario

    if bool(args.transcript) == bool(args.campaign):
        print("measure: give a transcript, or --campaign NAME to play one first", file=sys.stderr)
        return 2
    if args.campaign:
        if args.campaign not in CAMPAIGNS:
            print(f"measure: unknown campaign {args.campaign!r}. Known: {', '.join(CAMPAIGNS)}",
                  file=sys.stderr)
            return 2
        if _refuse_scenario_overrides(args, "measure"):
            return 2
        config = _config_from_args(args)
        run_scenario(CAMPAIGNS[args.campaign], config, transcript_dir=config.run_dir)
        path = config.run_dir / f"{args.campaign}.jsonl"
    else:
        path = Path(args.transcript)
        if not path.exists():
            print(f"measure: no such transcript {path}", file=sys.stderr)
            return 1
    print(measure(path).render())
    return 0


def cmd_memory_probe(args: argparse.Namespace) -> int:
    from . import memory_probe as mp

    if args.compare:
        print(mp.compare(Path(args.compare)))
        return 0
    if not args.save or not args.variant:
        print("memory-probe: give --save and --variant (or --compare DIR)", file=sys.stderr)
        return 2
    print(f"memory-probe {args.variant}: {mp.VARIANTS[args.variant].question}")
    print("Set the game up like this, then the probe samples (it never touches the game):")
    for line in mp.manual_steps(args.variant, args.save):
        print("  " + line)
    if args.steps_only:
        return 0
    from .campaign.watch import process_private_bytes

    log = args.log or os.environ.get("HOI4_LOG_PATH")
    clock = None
    if log:
        from .rival.safety import LogClock

        clock = LogClock(Path(log))
    name = args.process
    result = mp.run_probe(
        save=args.save, minutes=args.minutes, variant=args.variant, out_dir=Path(args.out),
        read_bytes=lambda: process_private_bytes(name), interval=args.interval, label=args.label or "",
        read_date=(clock.last_date if clock else (lambda: None)))
    print(result.render())
    print(f"csv: {result.csv_path}")
    print(f"summary: {result.summary_path}")
    return 0 if result.summary()["samples"] else 1


def cmd_reconcile(args: argparse.Namespace) -> int:
    from .eval import reconcile as rc

    try:
        rates = dict(rc.parse_rate(r) for r in args.rate or [])
        for path in (args.transcript, args.export):
            if not Path(path).is_file():
                print(f"reconcile: no such file {path}", file=sys.stderr)
                return 2
        harness = rc.read_transcript_keyed(args.transcript)
        if not harness:
            print(f"reconcile: {args.transcript} has no llm records (a scripted or empty run?)",
                  file=sys.stderr)
            return 2
        export = rc.read_export_keyed(args.export, args.format)
        if args.by == "day":
            report = rc.reconcile_daily(harness, export, rates, args.tolerance)
            print(rc.render_daily(report))
            return 0 if report.ok else 1
        report = rc.reconcile(rc.fold(harness), rc.fold(export), rates, args.tolerance)
    except rc.ReconcileError as exc:
        print(f"reconcile: {exc}", file=sys.stderr)
        return 2
    print(rc.render(report))
    return 0 if report.ok else 1


def provider_check_env(args: argparse.Namespace, base: dict[str, str]) -> dict[str, str]:
    """The environment a live conformance run gets: the opt-in, the cap, the chosen providers.
    Keys are inherited from ``base`` and never read or printed here."""
    env = dict(base)
    env["HOI4_LIVE_PROVIDERS"] = "1"
    if args.max_calls is not None:
        env["HOI4_LIVE_MAX_CALLS"] = str(args.max_calls)
    if args.provider:
        env["HOI4_LIVE_ONLY"] = ",".join(args.provider)
    return env


def cmd_provider_check(args: argparse.Namespace) -> int:
    """Run the live provider conformance suite (#22), opt-in, capped, keys never printed."""
    import subprocess

    from .eval import live_conformance as lc

    suite = Path(__file__).resolve().parents[2] / "tests" / "live"
    if not suite.is_dir():
        print("provider-check: tests/live is not here (run it from a source checkout)",
              file=sys.stderr)
        return 2
    env = provider_check_env(args, dict(os.environ))
    plan = lc.render_plan(env, lc.runnable(env))
    print(plan)
    if "nothing will run" in plan:
        return 2
    if args.plan:
        return 0
    cmd = [sys.executable, "-m", "pytest", str(suite), "-v", "-rs", "-p", "no:cacheprovider"]
    return subprocess.run(cmd, env=env, cwd=str(suite.parent.parent)).returncode


def cmd_mailbox(args: argparse.Namespace) -> int:
    """The answering side of ``--mailbox``: wait for a request, show it, answer it."""
    import json as _json

    from .agent.llm import mailbox as mb

    directory = Path(args.dir)
    if args.verb == "wait":
        state, req = mb.wait_for_request(directory, args.timeout)
        if state == "closed":
            print("CLOSED: the run has ended; no more requests")
            return 3
        if state == "timeout":
            print(f"TIMEOUT: no request in {args.timeout:.0f} s; wait again")
            return 2
        print((directory / mb.REQUEST_MD).read_text(encoding="utf-8"))
        return 0
    if args.verb == "show":
        req = mb.pending(directory)
        print((directory / mb.REQUEST_MD).read_text(encoding="utf-8") if req else "no request waiting")
        return 0 if req else 2
    if args.verb == "system":
        try:
            print((directory / mb.SYSTEM_MD).read_text(encoding="utf-8"))
        except OSError:
            print(f"no system prompt in {directory}: no run has written one there yet")
            return 2
        return 0
    try:
        raw = Path(args.file).read_text(encoding="utf-8") if args.file else args.json
    except OSError as exc:
        print(f"REFUSED: cannot read {args.file}: {exc.strerror or exc}")
        return 1
    if not raw:
        print("answer: give --file PATH or --json TEXT", file=sys.stderr)
        return 2
    try:
        answer = _json.loads(raw)
    except ValueError as exc:
        print(f"REFUSED: not JSON: {exc}")
        return 1
    seq, problems = mb.write_answer(directory, answer, source=args.file or None,
                                    force=getattr(args, "force", False))
    if problems:
        print("REFUSED: " + "; ".join(problems))
        return 1
    print(f"answered request {seq}")
    return 0


def cmd_inbox(args: argparse.Namespace) -> int:
    """``inbox status|probe|clear``: what the inbox holds, and whether the game reloads it."""
    from . import native, paths
    from .adapters.logtail import find_log
    from .inbox import Inbox, default_mod_dir
    from .rival.setup import human_tags_in_log

    mod_dir = Path(args.inbox_dir) if args.inbox_dir else default_mod_dir(paths.find_game_dir())
    log = Path(args.log) if args.log else find_log()
    if mod_dir is None:
        print("inbox: no installed mod found; pass --inbox-dir", file=sys.stderr)
        return 2
    box = Inbox(mod_dir, log_path=log)
    problems = native.installed_mod_problems(mod_dir)
    if args.verb == "status":
        print(f"mod:  {mod_dir}" + ("" if not problems else "  NOT READY: " + "; ".join(problems)))
        from .inbox import switch_on

        print("switch: " + ("on" if switch_on(mod_dir) else
                            "off (the daily hook fires nothing; --transport inbox turns it on, "
                            "read at the next game load; #701)"))
        print(f"log:  {log}")
        if native.game_running():
            print(f"game: {native.check_debug_mode(native.game_command_line()).message}")
        else:
            print("game: not running")
        print(f"pending: {len(box.pending)} batch(es)")
        for b in box.pending:
            print(f"  {b.id} {b.tag}: " + " | ".join(b.script))
        print(f"acknowledged in this log: {len(box.acked)}")
        return 0
    if args.verb == "clear":
        n = len(box.pending)
        box.pending = []
        box._write()
        print(f"cleared {n} batch(es); the inbox is empty")
        return 0
    # probe: a batch that only asks for a state line. The game must be running, unpaused.
    if problems:
        print("inbox probe: the installed mod has no inbox: " + "; ".join(problems), file=sys.stderr)
        return 2
    humans = human_tags_in_log(log)
    if not humans:
        print("inbox probe: game.log shows no human country yet (load a game first)", file=sys.stderr)
        return 2
    tag = humans[-1]
    from .inbox import switch_on

    if not switch_on(mod_dir):
        # #701: the daily hook is off until the switch is on, and the game reads the switch at
        # load: a running game started with it off never fires the inbox.
        print("inbox probe: the inbox switch was off; posting turns it on, and the game reads it "
              "at the next load, so restart the game (with -debug_mode) before this can pass",
              file=sys.stderr)
    started = time.monotonic()
    (batch,) = box.post([f"effect {tag} llm_bridge_emit_state"])
    print(f"posted probe batch {batch.id} for {tag}; unpause the game and wait "
          f"(up to {args.timeout:.0f} s)...", flush=True)
    if box.wait([batch.id], args.timeout, poll_seconds=0.5):
        print(f"ACKNOWLEDGED after {time.monotonic() - started:.1f} s via "
              f"{box.acked[batch.id]}: the game reloads the inbox")
        return 0
    print(f"NO ACKNOWLEDGEMENT in {args.timeout:.0f} s. Is the game unpaused, started with "
          "-debug_mode, and running the installed mod? The batch stays posted; "
          "`hoi4-harness inbox clear` removes it.")
    return 1


def _run_tags(config: HarnessConfig) -> list[str]:
    return list(config.rivals) if len(config.rivals) > 1 else [config.rival]


def _player_describe(config: HarnessConfig):
    from .rival.setup import planner_config_for

    def describe(tag: str) -> tuple[str, str]:
        planner = planner_config_for(config, tag)
        return planner.provider, planner.model
    return describe


def _adopt_setup(args: argparse.Namespace) -> None:
    """``native --setup FILE``: the file's run options where a flag did not say otherwise, and its
    saved keys into this process's environment (never argv, never printed)."""
    from .setup_model import Setup, inject_environment

    try:
        setup = Setup.load(Path(args.setup))
    except (FileNotFoundError, ValueError) as exc:
        raise SystemExit(f"--setup: {exc}") from exc
    args.launch = bool(getattr(args, "launch", False) or setup.launch_game)
    args.keep_running = bool(getattr(args, "keep_running", False) or setup.keep_running)
    if not getattr(args, "until", None) and setup.until:
        args.until = setup.until
    if not getattr(args, "game_dir", None) and setup.game_dir:
        args.game_dir = setup.game_dir
    if not getattr(args, "my_country", None) and setup.my_country:
        args.my_country = setup.my_country
    inject_environment(setup)


def cmd_start(args: argparse.Namespace) -> int:
    """``start --setup FILE``: exactly what the setup window's Start runs."""
    if not getattr(args, "setup", None):
        print("start: --setup FILE is required (hoi4-harness setup writes "
              "~/.hoi4-harness/setup.json)", file=sys.stderr)
        return 2
    return cmd_native(args)


def cmd_native(args: argparse.Namespace) -> int:
    """``native --rival TAG``: rival mode through the inbox, following the game's lifetime."""
    from . import native, paths
    from .inbox import default_mod_dir
    from .players import RunMark

    def echo(line: str) -> None:
        print(line, file=sys.stderr, flush=True)

    # The console (keys) is the default: the first live run (2026-11-22) found that 1.20 does not
    # reload the inbox files from the mod folder, so `--transport inbox` is opt-in. The keys act in
    # the person's pauses (`paused`), or whenever the keyboard is idle (`idle`, unattended runs).
    args.live = True
    args.transport = getattr(args, "transport", None) or "keys"
    if not getattr(args, "rival_act_when", None):
        args.rival_act_when = "inbox" if args.transport == "inbox" else "paused"
    for name in ("launch", "keep_running", "no_debug_check"):
        if not hasattr(args, name):
            setattr(args, name, False)
    if getattr(args, "setup", None):
        _adopt_setup(args)
    elif not getattr(args, "rival", None):
        print("native: --rival TAG[,TAG...] (or --setup FILE) says which countries the LLM plays",
              file=sys.stderr)
        return 2
    base = _config_from_args(args)
    if not getattr(args, "provider", None) and base.planner.provider == "scripted":
        # No provider chosen anywhere (flag, profile or setup file): the Claude Code CLI, as before.
        # A flag here would also have overwritten every country's own provider.
        base.planner.switch_provider("claude-cli")
    tags = _run_tags(base)
    mine = (getattr(args, "my_country", None) or "").strip().upper()
    if mine and mine in tags:
        echo(f"native: {mine} is the country you play; the LLM cannot play it too")
        return 2
    with RunMark(tags, _player_describe(base), base.run_dir, status="waiting") as mark:
        code = _native_loop(args, base, echo, mark, native, paths, default_mod_dir)
        mark.status = "finished" if code == 0 else "stopped"
        return code


def _native_loop(args, base, echo, mark, native, paths, default_mod_dir) -> int:
    mod_dir = base.inbox_dir or default_mod_dir(paths.find_game_dir())
    problems = native.installed_mod_problems(mod_dir)
    if problems:
        echo("native: the installed mod has no inbox yet: " + "; ".join(problems))
        echo("native: with the game CLOSED, install it: python scripts/live_setup.py prepare --apply")
        return 2
    from .playset_files import stale

    why = stale(mod_dir, paths.find_game_dir()) if paths.find_game_dir() else None
    if why:
        echo(f"native: WARNING: {why}")
    base_run = Path(base.run_dir)
    process = base.campaign_game_process
    code = 0
    while True:
        mark.set("waiting")
        if args.launch and not native.game_running(process):
            if base.game_dir is None:
                echo("native: --launch needs --game-dir (the HOI4 install)")
                return 2
            echo("native: starting Hearts of Iron IV with -debug_mode")
            native.launch_game(base.game_dir)
        native.wait_for_game(lambda: native.game_running(process), time.sleep, echo)
        check = native.check_debug_mode(native.game_command_line(process))
        echo(f"native: {check.message}")
        if check.ok is False and not args.no_debug_check:
            if not args.keep_running:
                return 2
        else:
            config = _config_from_args(args)
            config.run_dir = native.session_dir(base_run)
            if getattr(args, "breakaway", False):
                from .adapters.logtail import find_log
                from .late import wait_for_breakaway

                found = wait_for_breakaway(
                    config.log_path or find_log(), config.rival, args.breakaway_ideology, echo,
                    alive=lambda: native.game_running(process))
                if found is None:
                    echo("native: the game quit before the breakaway appeared")
                    if not args.keep_running:
                        return 1
                    continue
                config.rival = found.tag
            if getattr(args, "wait_for_country", False) or getattr(args, "breakaway", False):
                # A late country: no deadline on the start (the game runs the mark when it exists).
                config.rival_start_wait_minutes = 10 ** 6
            echo(f"native: playing {config.rival} in the background; run folder {config.run_dir}")
            with keep_awake_for(config, echo):
                code = cmd_rival(args, config)
        if not args.keep_running:
            return code
        while native.game_running(process):
            time.sleep(10)
        echo("native: the game has quit; waiting for the next start")


def cmd_handover(args: argparse.Namespace) -> int:
    """Grant (or take back) the keyboard for a running --handover session."""
    from .handover import QUEUE_FILENAME, HandoverQueue

    config = _config_from_args(args)
    queue = HandoverQueue(config.run_dir)
    if args.release:
        queue._release()
        print("control taken back: the harness stops before its next action")
        return 0
    pending = config.run_dir / QUEUE_FILENAME
    if pending.exists():
        items = json.loads(pending.read_text(encoding="utf-8"))
        for item in items:
            print(f"  #{item['position']} {item['action']} {json.dumps(item['arguments'])}")
        if not items:
            print("nothing queued")
    queue.grant()
    print(f"control handed over ({queue.grant_path}); the harness runs its queue at the next turn")
    return 0


def cmd_mod_directives(args: argparse.Namespace) -> int:
    """Regenerate the mod's per-target directive files, or check they are current."""
    from . import modgen

    mod_dir = Path(args.mod_dir)
    tags = [t for t in (args.tags or "").split(",") if t.strip()] or list(modgen.DEFAULT_TAGS)
    try:
        if args.check:
            from . import front_reflex

            # the front reflex's generated files (front_reflex.generated_files) drift too
            stale = modgen.drift(mod_dir, tags) + front_reflex.drift(mod_dir)
            for path in stale:
                print(f"stale: {path}", file=sys.stderr)
            return 1 if stale else 0
        from . import front_reflex

        # the reflex's files first: the hourly chain calls the domain hooks found in the mod
        for path in list(front_reflex.write(mod_dir)) + modgen.write(mod_dir, tags):
            print(f"wrote {path}")
    except ValueError as exc:
        print(f"mod-directives: {exc}", file=sys.stderr)
        return 2
    return 0


def cmd_mod_probe(args: argparse.Namespace) -> int:
    """Regenerate the focus/research probe from the configured install."""
    from . import modgen

    config = _config_from_args(args)
    if config.game_dir is None:
        print("mod-probe: point --game-dir (or HOI4_GAME_DIR) at the HOI4 install", file=sys.stderr)
        return 2
    try:
        index = config.build_index()
    except FileNotFoundError as exc:
        print(f"mod-probe: {exc}", file=sys.stderr)
        return 2
    print(f"wrote {modgen.write_probe(Path(args.mod_dir), index)}")
    return 0


def cmd_map(args: argparse.Namespace) -> int:
    """Where a state or province is on the map: centroid, a point inside it, neighbours."""
    from .identifiers import Playset
    from .mapdata import MapError, MapLayer

    config = _config_from_args(args)
    if config.game_dir is None:
        print("map: point --game-dir (or HOI4_GAME_DIR) at the HOI4 install", file=sys.stderr)
        return 2
    if (args.state is None) == (args.province is None):
        print("map: give exactly one of --state or --province", file=sys.stderr)
        return 2
    try:
        playset = Playset.from_paths(config.game_dir, config.mod_dirs)
        cache = False if args.no_cache else (Path(args.cache_dir) if args.cache_dir else None)
        layer = MapLayer.load(playset, cache)
        print(f"map              {layer.width}x{layer.height} px, {len(layer.provinces)} provinces, "
              f"{len(layer.states)} states ({'cache' if layer.from_cache else 'read from the picture'})")
        if args.state is not None:
            _print_state(layer, args.state)
        else:
            _print_province(layer, args.province)
    except (FileNotFoundError, MapError) as exc:
        print(f"map: {exc}", file=sys.stderr)
        return 1
    return 0


def _print_state(layer, sid: int) -> None:
    state = layer._state(sid)
    cx, cy = layer.state_centroid(sid)
    ix, iy = layer.interior_point("state", sid)
    inside = layer.state_of(layer.province_at(round(cx), round(cy)) or -1) == sid
    print(f"state {sid}        {state.name_key}" + (f"  owner {state.owner}" if state.owner else ""))
    print(f"provinces        {len(state.provinces)}: {' '.join(str(p) for p in state.provinces)}")
    print(f"pixels           {layer.state_pixels(sid)}")
    print(f"bounding box     x {layer.state_bbox(sid)[0]}..{layer.state_bbox(sid)[2]}, "
          f"y {layer.state_bbox(sid)[1]}..{layer.state_bbox(sid)[3]}")
    print(f"centroid         ({cx:.1f}, {cy:.1f})" + ("" if inside else "  -- outside the state"))
    print(f"click point      ({ix}, {iy})  province {layer.province_at(ix, iy)}")


def _print_province(layer, pid: int) -> None:
    prov = layer.provinces.get(pid)
    if prov is None or not prov.pixels:
        raise FileNotFoundError(f"province {pid} is not on the map")
    ix, iy = layer.interior_point("province", pid)
    print(f"province {pid}    {prov.kind}, {prov.terrain}" + (", coastal" if prov.coastal else ""))
    state = layer.state_of(pid)
    print(f"state            {state if state is not None else '-'}")
    print(f"pixels           {prov.pixels}")
    print(f"bounding box     x {prov.bbox[0]}..{prov.bbox[2]}, y {prov.bbox[1]}..{prov.bbox[3]}")
    print(f"centroid         ({prov.centroid[0]:.1f}, {prov.centroid[1]:.1f})")
    print(f"click point      ({ix}, {iy})")
    shown = [f"{n}{'~' if n in layer.straits.get(pid, ()) else ''}" for n in layer.neighbours(pid)]
    print(f"neighbours       {' '.join(shown) or '-'}   (~ = strait, no shared border)")


def cmd_dlc(args: argparse.Namespace) -> int:
    """Which DLCs are installed, disabled and active, and the features each turns on."""
    from . import dlc

    config = _config_from_args(args)
    if config.game_dir is None:
        from . import setup_model

        config.game_dir = setup_model.find_install()
    if config.game_dir is None:
        print("dlc: point --game-dir (or HOI4_GAME_DIR) at the HOI4 install", file=sys.stderr)
        return 2
    picture = config.dlc_set()
    print(f"source           {picture.source}")
    if picture.source == "explicit":
        print("(an explicit list: the installed and disabled lists are not read)")
    else:
        print(f"installed        {len(picture.installed)}: " + ("; ".join(picture.installed) or "-"))
        print(f"disabled         {len(picture.disabled)}: " + ("; ".join(picture.disabled) or "-"))
    if picture.active is None:
        print("active           unknown: nothing is filtered by DLC")
    else:
        print(f"active           {len(picture.active)}: " + ("; ".join(sorted(picture.active)) or "-"))
    for note in picture.notes:
        print(f"  NOTE           {note}")
    print()
    print("features the game files tie to a DLC:")
    for row in dlc.feature_table(picture.active):
        state = "unknown" if row["on"] is None else "ON" if row["on"] else "off"
        print(f"  {state:8s} {row['label']}  (needs {' or '.join(row['needs'])})")
    print("balance of power bars:")
    for bar, name in sorted(dlc.BOP_DLC.items()):
        state = ("unknown" if picture.active is None else "ON" if name in picture.active else "off")
        print(f"  {state:8s} {bar}  (needs {name})")
    print("everything else the DLCs add is gated per item (focus, decision, law, project, ...) by "
          "its own has_dlc conditions, which the harness evaluates; see docs/dlc.md")
    return 0


def cmd_index(args: argparse.Namespace) -> int:
    """What exists in the configured playset: countries, focuses, technologies, states."""
    config = _config_from_args(args)
    if config.game_dir is None:
        print("index: point --game-dir (or HOI4_GAME_DIR) at the HOI4 install", file=sys.stderr)
        return 2
    try:
        index = config.build_index()
    except FileNotFoundError as exc:
        print(f"index: {exc}", file=sys.stderr)
        return 1
    summary = index.summary()
    print(f"playset          {summary['playset']}  [{summary['fingerprint']}]")
    for mod in index.playset.mods:
        print(f"  mod            {mod.name} {mod.version}".rstrip() + f"  ({mod.path})")
    for warning in index.playset.load_order_warnings():
        print(f"  WARNING        {warning}")
    print(f"countries        {summary['tags']}: {' '.join(sorted(index.tags)[:40])}"
          + (" ..." if summary["tags"] > 40 else ""))
    print(f"focus trees      {summary['focus_trees']} ({summary['focuses']} focuses)")
    print(f"technologies     {summary['technologies']}")
    print(f"states           {summary['states']}")
    if args.country:
        tag = args.country.upper()
        trees = index.trees_for(tag)
        focuses = index.focuses_for(tag)
        print()
        print(f"{tag}: {', '.join(t.id for t in trees) or 'no focus tree'}"
              f" -- {len(focuses)} focuses")
        roots = [f.id for f in focuses.values() if not f.prerequisites]
        print(f"  start with: {', '.join(roots) or '-'}")
        if args.all:
            for focus_id in sorted(focuses):
                print(f"  {focus_id}")
    return 0


def cmd_paths(args: argparse.Namespace) -> int:
    """The paths open to a country: its AI behaviour rule options and its focus tree branches."""
    from . import pathchoice

    config = _config_from_args(args)
    if config.game_dir is None:
        print("paths: point --game-dir (or HOI4_GAME_DIR) at the HOI4 install", file=sys.stderr)
        return 2
    if not args.country:
        print("paths: name a country with --country TAG", file=sys.stderr)
        return 2
    try:
        index = config.build_index()
    except FileNotFoundError as exc:
        print(f"paths: {exc}", file=sys.stderr)
        return 1
    tag = args.country.upper()
    if getattr(index, "tags", None) and tag not in index.tags:
        # #897: as mod-actions; a generic tree for a country nobody defines is no menu
        print(f"paths: there is no country '{tag}' in this playset", file=sys.stderr)
        return 1
    menu = pathchoice.build_menu(index, args.country)
    print(pathchoice.menu_json(menu) if args.json else pathchoice.render_menu(menu))
    return 0


def cmd_brief_world(args: argparse.Namespace) -> int:
    """The briefing agent on its own: the dossier of the world and the country from a save and
    the playset, and the orientation the configured model writes from it (#165)."""
    from . import briefing as B
    from .adapters.savegame import find_save_dir
    from .agent.llm import build_llm
    from .world import newest_save

    config = _config_from_args(args)
    if config.game_dir is None:
        print("brief-world: point --game-dir (or HOI4_GAME_DIR) at the HOI4 install", file=sys.stderr)
        return 2
    if not args.country:
        print("brief-world: name a country with --country TAG", file=sys.stderr)
        return 2
    tag = args.country.upper()
    try:
        index = config.build_index()
    except FileNotFoundError as exc:
        print(f"brief-world: {exc}", file=sys.stderr)
        return 1
    save = Path(args.save) if args.save else config.briefing_save
    if save is None:
        folder = config.save_dir or find_save_dir()
        save = newest_save(Path(folder), None, tag) if folder else None
    layer = None
    if save is not None:
        try:
            from .mapdata import MapLayer

            layer = MapLayer.load(index.playset)
        except Exception as exc:  # noqa: BLE001
            print(f"brief-world: no map layer ({type(exc).__name__}: {exc})", file=sys.stderr)
    if save is None:
        print("brief-world: no save found (--save PATH); the dossier has the playset's files only",
              file=sys.stderr)
    spec = config.briefing if config.briefing.provider else config.planner
    client = None if args.dossier_only else build_llm(spec)
    web_on, why = (False, "web search is off")
    if client is not None:
        web_on, why = B.enable_web(client, args.web or config.briefing_web_search)
    if args.web or config.briefing_web_search:
        print(f"brief-world: {why}", file=sys.stderr)
    dossier = B.build_dossier(config, index, tag, save=save, layer=layer, offline=not web_on)
    if args.dossier_only:
        print(dossier.render())
        return 0
    made = B.brief(client, dossier, web=web_on, max_tokens=spec.max_tokens)
    out = Path(args.out) if args.out else config.run_dir
    path = B.save_briefing(out, made, dossier)
    print(made.text)
    print(f"saved: {path} (dossier beside it in {Path(out) / 'briefings'}); "
          f"{made.input_tokens:,} in / {made.output_tokens:,} out", file=sys.stderr)
    if made.missing:
        print("brief-world: the briefing lacks: " + ", ".join(made.missing), file=sys.stderr)
    return 0


def cmd_mod_atlas(args: argparse.Namespace) -> int:
    """Every minigame surface of the playset as pages, with coverage and static checks (#590)."""
    from .modcontext.atlas import Atlas, render_checks, static_checks
    from .modcontext.catalog import SurfaceCatalog

    config = _config_from_args(args)
    if config.game_dir is None:
        print("mod-atlas: point --game-dir (or HOI4_GAME_DIR) at the HOI4 install", file=sys.stderr)
        return 2
    try:
        index = config.build_index()
    except FileNotFoundError as exc:
        print(f"mod-atlas: {exc}", file=sys.stderr)
        return 1
    atlas = Atlas(SurfaceCatalog(index.mod_context()), own_only=not args.include_vanilla)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    title = "Mod atlas: " + (", ".join(m.name for m in index.playset.mods) or "the base game")
    (out / "atlas.md").write_text(atlas.render(title), encoding="utf-8")
    data = atlas.to_json()
    if not args.no_checks:
        result = static_checks(atlas, [t.upper() for t in args.probe_tags])
        (out / "checks.md").write_text("# Static checks\n\n" + render_checks(result) + "\n",
                                       encoding="utf-8")
        data["checks"] = result.to_dict()
    (out / "atlas.json").write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding="utf-8")
    cov = data["coverage"]
    print(f"mod-atlas: {sum(r['total'] for r in cov['windows'].values())} screens, "
          f"{sum(r['total'] for r in cov['items'].values())} items -> {out}")
    return 0


def cmd_mod_actions(args: argparse.Namespace) -> int:
    """What a country can do in the playset, and what the mods are about."""
    import time

    from .modcontext import playset_briefs

    config = _config_from_args(args)
    if config.game_dir is None:
        print("mod-actions: point --game-dir (or HOI4_GAME_DIR) at the HOI4 install", file=sys.stderr)
        return 2
    started = time.perf_counter()
    try:
        index = config.build_index()
    except FileNotFoundError as exc:
        print(f"mod-actions: {exc}", file=sys.stderr)
        return 1
    indexed = time.perf_counter() - started
    ctx = index.mod_context()
    tag = (args.country or config.country or "").upper()
    if not tag:
        print("mod-actions: name a country with --country TAG", file=sys.stderr)
        return 2
    if index.tags and tag not in index.tags:
        print(f"mod-actions: there is no country '{tag}' in this playset", file=sys.stderr)
        return 1
    surface = ctx.surface(tag)
    surface_time = time.perf_counter() - started - indexed
    briefs = playset_briefs(index.playset.mods, cache_dir=config.mod_context_cache_dir,
                            offline=args.offline)
    timing = {"index_s": round(indexed, 1), "surface_s": round(surface_time, 1)}
    if args.json:
        data = surface.to_dict()
        if not args.all:
            data["decisions"] = data["decisions"][:args.limit]
            data["focus"]["details"] = data["focus"]["details"][:args.limit]
            data["new_technologies"] = data["new_technologies"][:args.limit]
        data["world"] = [b.to_dict() for b in briefs]
        data["timing"] = timing
        print(json.dumps(data, indent=2, ensure_ascii=False))
        return 0
    print(f"playset          {surface.playset}  [{index.fingerprint()}]")
    for b in briefs:
        print(f"world            {b.text}   [{b.source}{', ' + b.how if b.how else ''}]")
    print(f"country          {tag}")
    for key, value in surface.counts.items():
        print(f"  {key.replace('_', ' '):<26}{value}")
    print(f"  {'timing':<26}index {timing['index_s']}s, surface {timing['surface_s']}s")
    cap = None if args.all else args.limit
    print("\ncategories")
    for c in surface.categories[:cap]:
        gui = "  [custom GUI]" if c.get("custom_gui") else ""
        print(f"  {c['id']:<40} {c['decisions']:>4}  {c['name']}{gui}")
    print("\ndecisions")
    for d in surface.decisions[:cap]:
        cost = f" {d['cost']:g} political power" if d.get("cost") else ""
        days = f" {d['days_remove']}d" if d.get("days_remove") else ""
        kind = "never" if d.get("blocked") else "inert" if d.get("inert") else d["kind"]
        print(f"  {d['id']:<48} {kind:<8}{cost}{days}  {d.get('name', '')}")
    print(f"\nfocus tree       {', '.join(surface.focus['trees']) or 'none'} "
          f"({surface.focus['focuses']} focuses)")
    for f in surface.focus["available_now"][:cap]:
        print(f"  start with     {f['id']}  {f['name']}")
    print(f"\nnew technologies {len(surface.new_technologies)}")
    for t in surface.new_technologies[:cap]:
        print(f"  {t['id']:<40} {t['folder'] or '-':<24} {t['name']}")
    mech = surface.mechanics
    for label in ("ideologies", "resources", "buildings", "on_actions"):
        entry = mech[label]
        print(f"new {label:<13}{len(entry['new'])} ({entry['dropped']} base ones dropped): "
              f"{' '.join(entry['new'][:12])}")
    print(f"spirits / laws / advisors   {len(surface.spirits)} / {len(surface.laws)} / "
          f"{len(surface.advisors)}")
    ev = surface.events
    print(f"events           {ev['events']} in {ev['namespaces']} namespaces; {tag}: "
          f"{', '.join(f'{k} ({v})' for k, v in list(ev['country'].items())[:8]) or 'none'}")
    for line in surface.excluded:
        print(f"excluded         {line}")
    return 0


def cmd_experiment(args: argparse.Namespace) -> int:
    from .eval.experiment import run_experiment

    if _refuse_scenario_overrides(args, "experiment"):
        return 2
    config = _config_from_args(args)
    try:
        result = run_experiment(args.scenario, config, seeds=args.seeds,
                                transcript_dir=config.run_dir / "experiment")
    except KeyError as exc:
        print(f"experiment: {exc.args[0]}", file=sys.stderr)
        return 2
    print(result.render())
    if getattr(args, "markdown", None):
        Path(args.markdown).write_text(result.markdown() + "\n", encoding="utf-8")
    return 0


def cmd_save_inspect(args: argparse.Namespace) -> int:
    """Show what a real save contains, so the save mapping is written from the file."""
    from .adapters.savegame import find_save_dir, inspect, latest_save

    config = _config_from_args(args)
    path = Path(args.save) if args.save else None
    if path is None:
        save_dir = find_save_dir(config.save_dir)
        path = latest_save(save_dir) if save_dir else None
    if path is None or not path.exists():
        print("save-inspect: no save found; pass a path or set HOI4_SAVE_DIR", file=sys.stderr)
        return 1
    print(inspect(path))
    return 0


def cmd_verify_bridge(args: argparse.Namespace) -> int:
    """Check the bridge mod's tokens against the install, and its telemetry against a log."""
    from .adapters.logtail import find_log
    from .bridge_check import check_log, check_tokens

    config = _config_from_args(args)
    checked, failed = 0, False
    if config.game_dir is not None:
        report = check_tokens(config.game_dir)
        print(report.render())
        checked += 1
        failed |= not report.ok
    log = find_log(config.log_path)
    if log is not None and log.exists():
        if checked:
            print()
        report = check_log(log, player=config.country)
        print(report.render())
        checked += 1
        failed |= not report.ok
    if not checked:
        print("verify-bridge: give --game-dir (tokens) and/or HOI4_LOG_PATH (telemetry)",
              file=sys.stderr)
        return 2
    return 1 if failed else 0


def cmd_prompt(args: argparse.Namespace) -> int:
    """Print the exact system prompt a run would use. Nothing is hidden."""
    from .agent.prompts import system_for

    config = _config_from_args(args)
    print(system_for(config, config.build_index()))
    return 0


def cmd_skills(args: argparse.Namespace) -> int:
    from . import skills as sk

    if args.skills_command == "new":
        directory = Path(args.new_dir) if args.new_dir else sk.harness_home() / "skills"
        print(f"wrote {sk.scaffold(args.name, directory, args.new_mods or (), args.new_tags or ())}")
        return 0
    config = _config_from_args(args)
    if config.game_dir is not None:
        mods = config.build_index().playset.mods
    else:
        from .identifiers import Mod

        mods = [Mod.load(Path(m)) for m in config.mod_dirs]
    found = sk.discover(config.skills_dirs, mods)
    tag = config.country
    if args.skills_command == "show":
        match = next((s for s in found if s.name.lower() == args.name.lower()), None)
        if match is None:
            raise sk.SkillError(f"No skill named {args.name!r}. Found: "
                                f"{', '.join(s.name for s in found) or 'none'}")
        reason = sk.why(match, mods, tag, config.skills)
        print(f"{match.name}  ({match.path}, from {match.source}, ~{match.tokens} tokens)")
        print(f"applies: {reason or 'no' + ('' if match.has_harness_keys else ' (Claude Code skill only)')}")
        print()
        print(match.body)
        return 0
    chosen = sk.select(found, mods, tag, config.skills)
    selection = sk.fit(chosen, config.skill_tokens, config.guidance)
    reasons = {s.name: r for s, r in chosen}
    if not found:
        print("no skills found. Searched:")
    for source, folder in sk.search_paths(config.skills_dirs, mods):
        print(f"  {source:<14}{folder}")
    for s in found:
        if s in selection.included:
            state = f"INCLUDED ({reasons[s.name]})"
        elif s in selection.left_out:
            state = f"left out for space ({reasons[s.name]})"
        elif s in selection.duplicates:
            state = "skipped: the strategy guidance pack is already in the prompt"
        else:
            state = "not applied" + ("" if s.has_harness_keys else " (Claude Code skill only)")
        print(f"{s.name:<24} ~{s.tokens:>5} tok  {s.source:<14} {state}")
        print(f"    {s.path}")
    return 0


def calibration_targets(config: HarnessConfig) -> list[str]:
    """What to calibrate when the operator names nothing: every concrete target
    the recorded UI scripts click, else the default panel list. A templated
    target ('construction.{building}') cannot be aimed at, so it is reported
    and left for the operator to name per value."""
    from .adapters.ui_scripts import DEFAULT_FILENAME as SCRIPTS_FILENAME
    from .adapters.ui_scripts import expanded_targets, load_scripts

    path = config.ui_scripts_path or config.run_dir / SCRIPTS_FILENAME
    if not Path(path).exists():
        return list(DEFAULT_TARGETS)
    targets = expanded_targets(load_scripts(path))
    templated = [t for t in targets if "{" in t]
    for target in templated:
        print(f"note: {target} depends on the action's arguments; calibrate each value by name",
              file=sys.stderr)
    return [t for t in targets if "{" not in t] or list(DEFAULT_TARGETS)


def cmd_tactics(args: argparse.Namespace) -> int:
    from .tactics import CONTROLLERS, list_scenarios
    from .tactics.evaluate import evaluate, run_episode, table

    if args.tactics_command == "list":
        for name in list_scenarios():
            print(name)
        return 0
    if args.tactics_command == "train":
        from .tactics.learned import PARAMS_PATH
        from .tactics.train import train

        scenarios = None if args.scenario == "all" else [args.scenario]
        if scenarios and scenarios[0] not in list_scenarios():
            print(f"tactics: unknown scenario {scenarios[0]!r}", file=sys.stderr)
            return 2
        policy = train(args.minutes, args.seed, scenarios)
        policy.save(args.out or PARAMS_PATH)
        print(f"saved {args.out or PARAMS_PATH}")
        return 0
    if args.tactics_command == "train-plans":
        from .tactics.learned_plans import PARAMS_PATH as PLAN_PARAMS
        from .tactics.train_plans import train as train_plans

        policy = train_plans(args.minutes, args.seed)
        policy.save(args.out or PLAN_PARAMS)
        print(f"saved {args.out or PLAN_PARAMS}")
        return 0
    names = list_scenarios() if args.scenario == "all" else [args.scenario]
    unknown = [n for n in names if n not in list_scenarios()]
    if unknown:
        known = ", ".join(list_scenarios())
        print(f"tactics: unknown scenario {unknown[0]!r}. Known: {known}", file=sys.stderr)
        return 2
    groups = {"both": ["vanilla", "scripted"], "all": list(CONTROLLERS)}
    controllers = groups.get(args.controller, [args.controller])
    if "learned" in controllers and getattr(args, "params", None):
        from .tactics.learned import LearnedController, Policy

        learned = LearnedController(Policy.load(args.params))
        controllers = [learned if c == "learned" else c for c in controllers]
    if args.tactics_command == "episode":
        print(json.dumps(run_episode(names[0], args.seed, controllers[0], args.opponent), indent=2))
        return 0
    rows = [evaluate(n, c, args.seeds, args.opponent, args.first_seed) for n in names for c in controllers]
    if args.json:
        print(json.dumps(rows, indent=2))
    else:
        print(table(rows))
        rate = sum(r["steps_per_second"] for r in rows) / len(rows)
        print(f"\n{args.seeds} seeds per row against the {args.opponent} opponent; "
              f"about {rate:.0f} environment steps per second (6 game hours each, controller included).")
    return 0


def cmd_check_scripts(args: argparse.Namespace) -> int:
    """Pre-flight for the input driver: scripts parse, placeholders exist,
    every concrete click target is calibrated. Nothing touches the game."""
    from .adapters.ui_scripts import DEFAULT_FILENAME as SCRIPTS_FILENAME
    from .adapters.ui_scripts import load_scripts, missing_targets, targets_in
    from .calibration import load_calibration

    config = _config_from_args(args)
    scripts_path = config.ui_scripts_path or config.run_dir / SCRIPTS_FILENAME
    calibration_path = config.calibration_path or config.run_dir / DEFAULT_FILENAME
    if not Path(scripts_path).exists():
        print(f"check-scripts: no {scripts_path}; copy profiles/ui_scripts.1.19.json there",
              file=sys.stderr)
        return 2
    try:
        scripts = load_scripts(scripts_path)
    except ValueError as exc:
        print(f"scripts INVALID  {exc}")
        return 1
    print(f"scripts          {scripts_path}: {', '.join(sorted(scripts)) or 'none'}")
    coordinates: dict = {}
    if Path(calibration_path).exists():
        try:
            calibration = load_calibration(calibration_path)
        except (RuntimeError, ValueError) as exc:
            print(f"calibration INVALID  {exc}")
            return 1
        coordinates = calibration.coordinates
        width, height = calibration.screen
        print(f"calibration      {calibration_path}: {len(coordinates)} targets at {width}x{height}")
    else:
        print(f"calibration      none at {calibration_path}")
    missing = missing_targets(scripts, coordinates)
    for target in missing:
        print(f"  MISSING        {target}")
    for target in (t for t in targets_in(scripts) if "{" in t):
        prefix = target.split("{", 1)[0]
        have = sorted(k for k in coordinates if k.startswith(prefix))
        print(f"  per value      {target}: " + (", ".join(have) if have else "none calibrated yet"))
    if missing:
        print(f"{len(missing)} target(s) to calibrate: hoi4-harness calibrate {' '.join(missing)}")
        return 1
    print("ok: every concrete target is calibrated")
    return 0


def cmd_calibrate(args: argparse.Namespace) -> int:
    from .calibration import capture_calibration, save_calibration

    config = _config_from_args(args)
    if not (config.fake_game or config.fake_game_files):
        # #873: the coordinates are for the click adapters, which act on a fake game only
        print("calibrate: screen coordinates are for the click adapters, which run against a fake "
              "game only since the no-input rule (docs/no-input.md, #568); add --fake-game",
              file=sys.stderr)
        return 2
    out = Path(args.out) if args.out else config.run_dir / DEFAULT_FILENAME
    targets = args.targets or calibration_targets(config)
    try:
        calibration = capture_calibration(targets)
    except EOFError:
        print("calibrate: no terminal to read the Enter presses from", file=sys.stderr)
        return 2
    except RuntimeError as exc:  # most likely the missing 'input' extra; report, don't crash
        print(f"calibrate FAILED   {type(exc).__name__}: {exc}")
        return 1
    save_calibration(calibration, out)
    width, height = calibration.screen
    print(f"Wrote {len(calibration.coordinates)} targets at {width}x{height} to {out}")
    return 0


def _run_options(p: argparse.ArgumentParser) -> None:
    """The setup window's fields as flags (docs/setup.md); play, native and start share them."""
    p.add_argument("--setup", metavar="FILE",
                   help="a setup file written by `hoi4-harness setup` (~/.hoi4-harness/setup.json): "
                        "the countries, models, instructions and options it holds; flags win")
    p.add_argument("--instruction", metavar="TEXT",
                   help="a standing instruction for the whole run, e.g. 'go alt-history Germany "
                        "and ally the UK' (per country: --player-instruction)")
    for flag, what in (("provider", "anthropic, openai, google, claude-cli"),
                       ("model", "a model name"), ("base-url", "a local OpenAI-compatible server"),
                       ("key-env", "the environment variable holding that country's key"),
                       ("max-usd", "its spend cap in dollars"),
                       ("price", "IN,OUT dollars per million tokens, what the cap counts with"),
                       ("instruction", "its own standing instruction")):
        p.add_argument(f"--player-{flag}", dest=f"player_{flag.replace('-', '_')}",
                       action="append", metavar="TAG=VALUE",
                       help=f"one country's {what} (repeatable)")


def _role_model_args(parser) -> None:
    """``--role-model ROLE=MODEL`` and ``--models-config FILE`` (role_models.py)."""
    parser.add_argument("--role-model", dest="role_model", action="append", default=None,
                        metavar="ROLE=MODEL",
                        help="the model of one role: planner, goal_review, chat, quick, speak, "
                             "decide, fact_guard, urgent, judge, debrief = haiku, sonnet, opus or a "
                             "claude-... id; repeat it or separate with commas (default: "
                             "--plan-model / --chat-model as before; HOI4_ROLE_MODELS)")
    parser.add_argument("--models-config", dest="models_config", metavar="FILE",
                        help="a JSON file of role: model ({\"role_models\": {...}}); --role-model wins")


def build_parser() -> argparse.ArgumentParser:
    # #873: the docstring is laid out in columns; keep it as written
    parser = argparse.ArgumentParser(prog="hoi4-harness", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--version", action="version", version=__version__)
    sub = parser.add_subparsers(dest="command", required=True)

    def common(p: argparse.ArgumentParser) -> None:
        p.add_argument("--adapter", choices=ADAPTERS)
        p.add_argument("--provider", choices=PROVIDERS)
        p.add_argument("--model")
        p.add_argument("--base-url", dest="base_url")
        p.add_argument("--effort", choices=["low", "medium", "high"])
        p.add_argument("--run-dir", dest="run_dir")
        p.add_argument("--live", action="store_true",
                       help="allow irreversible actions (default: dry run)")
        p.add_argument("--max-usd", type=float)
        p.add_argument("--no-window-guard", dest="no_window_guard", action="store_true",
                       help="send input even when the game is not the focused window")
        p.add_argument("--profile", help="JSON/TOML file holding a whole configuration")
        p.add_argument("--guidance", metavar="NAME|PATH",
                       help="how much to coach the model: " + ", ".join(guidance_packs())
                            + ", or a path to your own file")
        p.add_argument("--guide-level", dest="guide_level", choices=guide_levels,
                       help="the level the play guide opens at when the model names none "
                            "(docs/guidance.md)")
        p.add_argument("--skill", dest="skill_names", action="append", metavar="NAME",
                       help="include this skill pack in the prompt (repeatable; docs/skills.md)")
        p.add_argument("--skills-dir", dest="skills_dirs", action="append", metavar="PATH",
                       help="look for skill packs here first (repeatable)")
        p.add_argument("--system-prompt", dest="system_prompt", metavar="PATH",
                       help="replace the entire system prompt, mechanics included")
        p.add_argument("--objective", help="the standing objective given every turn")
        p.add_argument("--actions", metavar="A,B,C", help="only allow these actions")
        p.add_argument("--without", metavar="A,B,C", help="forbid these actions")
        p.add_argument("--allow-all", dest="allow_all", action="store_true",
                       help="skip the confirmation gate on irreversible actions")
        p.add_argument("--no-reflex", dest="no_reflex", action="store_true",
                       help="disable the deterministic reflex layer; the model decides everything")
        p.add_argument("--operational-control", dest="operational_control",
                       choices=["llm", "ai", "game_ai"],
                       help="llm: the model moves units; ai: the game's AI does, and the model "
                            "sets directives and postures; game_ai: the AI runs the whole "
                            "country (campaign mode)")
        p.add_argument("--control-map", dest="control_map", metavar="FILE|JSON|PAIRS",
                       help="who runs each domain (focus, research, construction, production, "
                            "politics, diplomacy, army, navy, air): llm, script, game or off. A "
                            "JSON/TOML file, inline JSON or domain=controller pairs; the old "
                            "--operational-control levels are presets of it "
                            "(docs/modular-control.md)")
        p.add_argument("--steer", choices=["llm", "off", "auto"],
                       help="with a control map: whether the model steers the game's AI "
                            "(directives, posture, delegation); auto: when the AI owns something")
        p.add_argument("--army-controller", dest="army_controller", metavar="NAME",
                       help="with army=script: the tactical controller (scripted, learned, "
                            "vanilla_like, ...)")
        p.add_argument("--allow-contested", dest="allow_contested", action="store_true",
                       help="with a control map: warn instead of refusing where the game's AI "
                            "(human_ai) would undo what the model or a script does")
        p.add_argument("--player-clock", dest="player_clock", action="store_true",
                       help="a person is playing: never pause, resume or set game speed")
        p.add_argument("--no-llm", dest="no_llm", action="store_true",
                       help="never wake the planner: reflexes only, zero model calls")
        p.add_argument("--country", help="country tag: the mock's country (default SWE), or the one "
                       "the log reader keeps to (default: whichever the game reports)")
        p.add_argument("--start-date", dest="start_date", help="start date (mock adapter)")
        p.add_argument("--seed", type=int, help="mock adapter seed")
        p.add_argument("--game-dir", dest="game_dir", metavar="PATH",
                       help="HOI4 install folder: check ids against what the game loads")
        p.add_argument("--dlc", dest="dlcs", action="append", metavar="NAME",
                       help="treat exactly these DLCs as active (repeatable), instead of the "
                            "installed ones minus the launcher's disabled list (docs/dlc.md)")
        p.add_argument("--no-dlc", dest="no_dlc", action="store_true",
                       help="treat no DLC as active")
        p.add_argument("--user-dir", dest="user_dir", metavar="PATH",
                       help="the game's user folder, where dlc_load.json is (default: found)")
        p.add_argument("--headless", action="store_true",
                       help="read the game's log, act through the console and the keyboard of "
                            "the FAKE game (no real key is ever sent): docs/headless.md")
        p.add_argument("--headless-clock", dest="headless_clock",
                       choices=["auto", "console", "keys", "exact"],
                       help="with --headless: how the clock is driven (docs/headless.md)")
        p.add_argument("--headless-reader", dest="headless_reader",
                       choices=["log+save", "logtail", "savegame"],
                       help="with --headless: what reads the game (default log+save: the log "
                            "plus a text save taken through the console)")
        p.add_argument("--save-days", dest="save_days", type=int, metavar="N",
                       help="with log+save: at most one periodic save per N in-game days "
                            "(0: only at the start and around verified actions)")
        p.add_argument("--transport", choices=["keys", "inbox"],
                       help="how console actions reach the game: keys (type `run` into the "
                            "console) or inbox (a mod file the game reloads by itself when "
                            "started with -debug_mode: no keyboard, no focus; docs/inbox.md)")
        p.add_argument("--inbox-dir", dest="inbox_dir", metavar="PATH",
                       help="with --transport inbox: the installed llm_bridge mod folder "
                            "(default: <Documents>/Paradox Interactive/Hearts of Iron IV/mod/llm_bridge)")
        p.add_argument("--telemetry-hours", dest="telemetry_hours", type=int, metavar="H",
                       help="with --headless: how often the mod writes its telemetry, in "
                            "in-game hours: 1, 2, 3, 4, 6, 8 or 12 (several a day), 24 (once a "
                            "day) or a multiple of 24 (every N days). Default: leave the game "
                            "as it is (once a day). docs/mod-bridge.md has the cost")
        p.add_argument("--fake-game", dest="fake_game", action="store_true",
                       help="with --headless: run against a fake game in this process, no HOI4")
        p.add_argument("--fake-game-dir", dest="fake_game_dir", metavar="PATH",
                       help="where the fake game keeps its log and files (implies --fake-game)")
        p.add_argument("--fake-game-files", dest="fake_game_files", metavar="PATH",
                       help="with --headless: talk to a `hoi4-harness fakegame` process by its files")
        p.add_argument("--mod", dest="mods", action="append", metavar="PATH",
                       help="an active mod folder; repeat in load order")
        p.add_argument("--mod-context", dest="mod_context", action="store_true",
                       help="add a 'This playset' section to the prompt and the list_decisions / "
                            "describe_action tools (docs/mods.md); needs --game-dir")
        p.add_argument("--fetch-workshop", dest="fetch_workshop", action="store_true",
                       help="with --mod-context: fetch a mod's Steam page when it is not cached "
                            "(default: cache only, no network)")

    doctor = sub.add_parser("doctor", help="check the environment")
    common(doctor)
    doctor.set_defaults(func=cmd_doctor)

    # The platform layer's own commands (``platform``, and the probes of docs/platforms.md).
    from .plat import commands as plat_commands

    plat_commands.register(sub)

    actions = sub.add_parser("actions", help="list the action catalog")
    actions.add_argument("--json", action="store_true")
    actions.set_defaults(func=cmd_actions)

    prompt = sub.add_parser("prompt", help="print the system prompt a run would use")
    common(prompt)
    prompt.set_defaults(func=cmd_prompt)

    skills = sub.add_parser("skills", help="skill packs: list, new, show (docs/skills.md)")
    skills_sub = skills.add_subparsers(dest="skills_command", required=True)
    s_list = skills_sub.add_parser("list", help="found skills, where, and which apply to this run")
    common(s_list)
    s_list.set_defaults(func=cmd_skills)
    s_new = skills_sub.add_parser("new", help="write a template SKILL.md")
    s_new.add_argument("name")
    s_new.add_argument("--mod", dest="new_mods", action="append", metavar="NAME",
                       help="a mod name or workshop id the skill is for (repeatable)")
    s_new.add_argument("--tag", dest="new_tags", action="append", metavar="TAG",
                       help="a country tag the skill is for (repeatable)")
    s_new.add_argument("--dir", dest="new_dir", metavar="PATH",
                       help="where to put it (default: ~/.hoi4-harness/skills)")
    s_new.set_defaults(func=cmd_skills)
    s_show = skills_sub.add_parser("show", help="print a skill and why it does or does not apply")
    s_show.add_argument("name")
    common(s_show)
    s_show.set_defaults(func=cmd_skills)

    observe = sub.add_parser("observe", help="print one situation brief")
    common(observe)
    observe.set_defaults(func=cmd_observe)

    play = sub.add_parser("play", help="run the agent loop")
    common(play)
    play.add_argument("--turns", type=int)
    _run_options(play)
    play.add_argument("--advisor", action="store_true",
                      help="recommend, never act: every tool call is shown to the player instead")
    play.add_argument("--handover", action="store_true",
                      help="co-op: queue every action until the player runs `hoi4-harness handover`")
    play.add_argument("--handover-mode", dest="handover_mode",
                      choices=["hotkey", "idle", "approve"],
                      help="what opens a handover window (implies --handover): hotkey (you grant "
                           "it), idle (game paused and you are quiet), approve (you say yes to "
                           "each action)")
    play.add_argument("--handover-hotkey", dest="handover_hotkey", metavar="KEYS",
                      help="a global hotkey that grants a window, e.g. ctrl+alt+h (Windows; "
                           "off by default)")
    play.add_argument("--handover-idle-seconds", dest="handover_idle_seconds", type=float,
                      help="idle mode: seconds without keyboard or mouse before it may act")
    play.add_argument("--human", metavar="DOMAINS",
                      help="co-op: the domains you keep (focus,research,construction,production,"
                           "politics,diplomacy,army,navy,air); the model never acts in them")
    play.add_argument("--mp-human", dest="mp_human", metavar="TAGS",
                      help="multiplayer: the countries people play (GER,SOV); --country is the "
                           "one the harness plays. Actions aimed at them are refused")
    play.add_argument("--mp-client", dest="mp_client", action="store_true",
                      help="multiplayer client: player clock, the model never pauses the game")
    play.add_argument("--days", type=int, help="in-game days per turn")
    play.add_argument(
        "--resume",
        action="store_true",
        help="continue an interrupted run in --run-dir, rebuilding state from its transcript",
    )
    play.add_argument("--script", metavar="PATH",
                      help="scripted provider: replay these responses (JSON), then fall back "
                           "to the keyword policy; offline, no model call")
    play.add_argument("--mailbox", nargs="?", const="", metavar="DIR",
                      help="no model call: write each request into DIR (default <run-dir>/mailbox) "
                           "and wait for an answer from outside, e.g. a Claude Code agent running "
                           "'hoi4-harness mailbox wait/answer'; see docs/mailbox.md")
    play.add_argument("--mailbox-timeout", dest="mailbox_timeout", type=float, metavar="MIN",
                      help="mailbox: give up (the run stops) after MIN minutes without an answer")
    play.add_argument("--campaign", dest="campaign_mode", action="store_true",
                      help="the unattended campaign: the game's AI runs the country (human_ai), "
                           "the model steers it; see docs/campaign.md")
    play.add_argument("--until", metavar="YYYY-MM-DD",
                      help="stop when the game reaches this date (campaign default 1948-12-31)")
    play.add_argument("--choose-path", dest="choose_path", action="store_true",
                      help="campaign: before the start the model picks its country's path (AI "
                           "behaviour rule + focus tree summary; see `paths`) and the choice "
                           "shapes the guidance (#160)")
    play.add_argument("--briefing", dest="briefing_flag", action="store_true",
                      help="campaign: before the start a briefing model writes an orientation "
                           "(the situation and the open paths, no plan) for the player (#165; "
                           "docs/briefing.md)")
    play.add_argument("--rebrief", metavar="SCHEDULE",
                      help="with --briefing: brief again at yearly, halfyearly, YYYY-MM-DD or on "
                           "war, capitulation, faction (comma list)")
    play.add_argument("--briefing-web", dest="briefing_web", action="store_true",
                      help="with --briefing: let the briefing model search the web for mods")
    # #586: the lobby and menu walks are deleted; the flags stay only to say what replaced them.
    _retired_flags(play, RETIRED_FLAGS)
    play.add_argument("--control", metavar="game_ai|llm|economy|sovereign|DOMAIN=CONTROLLER,...",
                      help="campaign: who plays the country. game_ai (default): the game's AI "
                           "runs it, the model steers. llm: independent mode, the model plays "
                           "it itself with the hands-on actions (not live-verified; "
                           "docs/campaign.md). economy: the model runs research, production "
                           "and construction by hand. sovereign: the model owns the country "
                           "and the game's AI runs only the armies it gives a front "
                           "(docs/modular-control.md). Or a control map, domain=controller pairs "
                           "(focus=llm,research=script,army=game; controllers llm, script, game, "
                           "off; docs/modular-control.md)")
    play.add_argument("--campaign-input", dest="campaign_input", choices=["mouse", "none"],
                      help="campaign --control llm: mouse (default) adds research and army "
                           "tools the harness performs with the mouse, while the game window is "
                           "in front; none keeps the keyboard-and-console run")
    play.add_argument("--no-human-ai", dest="no_human_ai", action="store_true",
                      help="campaign: do not hand the country to the game's AI")
    play.add_argument("--no-verify-ai", dest="no_verify_ai", action="store_true",
                      help="campaign: carry on when the state line still reads ai=0 after human_ai "
                           "(only if you can see the AI running the country yourself)")
    play.add_argument("--rival", metavar="TAG[,TAG...]",
                      help="single player: steer this AI country (the game's AI runs it) while "
                           "you play another; acts only in your pauses; several at once as "
                           "FRA,ENG,SOV, or 'majors' for the 1936 great powers minus yours; "
                           "see docs/rival.md")
    play.add_argument("--rival-share", dest="rival_share", action="append", metavar="TAG=WEIGHT",
                      help="several rivals: this country's weight in the split of --max-usd "
                           "(default 1 each, an equal split); repeat per country")
    play.add_argument("--rival-window-cap", dest="rival_window_cap", type=int, metavar="N",
                      help="several rivals: the most actions one window types across all of "
                           "them, taken in turn (default 12)")
    play.add_argument("--rival-act-when", dest="rival_act_when",
                      choices=["paused", "handover", "never", "inbox", "idle"],
                      help="rival: when the queue may be typed: paused (you paused and left the "
                           "keyboard alone), handover (only when you run `hoi4-harness handover`), "
                           "never (shown, not run)")
    play.add_argument("--rival-paused-seconds", dest="rival_paused_seconds", type=float,
                      metavar="N", help="rival, paused: the in-game date must have stood still "
                                        "this long (default 10)")
    play.add_argument("--rival-idle-seconds", dest="rival_idle_seconds", type=float, metavar="N",
                      help="rival, paused: no keyboard or mouse input for this long (default 5)")
    play.add_argument("--rival-start-wait", dest="rival_start_wait", type=float, metavar="MINUTES",
                      help="rival: how long the start waits for a window to mark the country "
                           "(default 30)")
    play.add_argument("--rival-exit-wait", dest="rival_exit_wait", type=float, metavar="SECONDS",
                      help="rival: how long the exit waits for a window to unmark it (default 60)")
    play.add_argument("--fake-human-script", dest="fake_human_script", metavar="PATH",
                      help="with --fake-game --rival: a JSON script of what the fake person does "
                           "([[seconds, \"pause\"], ...]; default: play 45 s, pause 90 s)")
    play.add_argument("--quiet", action="store_true",
                      help="no per-turn progress line on stderr")
    play.add_argument("--confirm", action="store_true",
                      help="ask a person before every irreversible action (needs --live)")
    play.set_defaults(func=cmd_play)

    campaign_check = sub.add_parser(
        "campaign-check",
        help="before leaving a campaign overnight: check the mod, settings, disk, key, budget and "
             "power plan without touching the game (exit 1 on any FAIL)")
    campaign_check.add_argument("--profile", required=True, help="the campaign profile to check")
    campaign_check.add_argument("--max-usd", type=float, help="the cap you will run with")
    campaign_check.add_argument("--user-dir", dest="user_dir", metavar="PATH",
                                help="the Hearts of Iron IV user directory (default: found next to "
                                     "HOI4_SAVE_DIR, else searched for)")
    campaign_check.set_defaults(func=cmd_campaign_check)

    guide = sub.add_parser(
        "guide",
        help="give a running campaign guidance (advice the model weighs; it is woken for it and "
             "sees it in every brief until cleared), or --list / --clear / --expire it")
    guide.add_argument("--run-dir", dest="run_dir", required=True, metavar="PATH",
                       help="the campaign's run directory")
    guide.add_argument("text", nargs="*", help="the guidance, e.g. \"Take Poland before France\"")
    guide.add_argument("--list", action="store_true", help="show the standing guidance")
    guide.add_argument("--clear", action="store_true", help="remove all standing guidance")
    guide.add_argument("--remove", type=int, action="append", metavar="ID",
                       help="remove one item by its number (repeatable)")
    guide.add_argument("--expire", type=float, metavar="DAYS",
                       help="remove items older than DAYS days")
    guide.set_defaults(func=cmd_guide)

    domains = sub.add_parser(
        "domains",
        help="co-op: take a domain back from the model or hand it over, mid-game "
             "(--take army, --give army; no flags lists what moved)")
    domains.add_argument("--run-dir", dest="run_dir", required=True, metavar="PATH",
                         help="the co-op run's directory")
    domains.add_argument("--take", action="append", default=[], metavar="DOMAIN",
                         help="you hold DOMAIN from now on (or all); the model stops acting there")
    domains.add_argument("--give", action="append", default=[], metavar="DOMAIN",
                         help="the model holds DOMAIN from now on (or all)")
    domains.set_defaults(func=cmd_domains)

    check_p = sub.add_parser("check", help="what Play needs on this PC, with the fix for each problem")
    check_p.add_argument("--game-dir", dest="game_dir", metavar="PATH", help="the game's install folder")
    check_p.set_defaults(func=cmd_check)

    play_ai = sub.add_parser(
        "play-ai", help="play single player against LLM countries: backs up your settings, sets the "
                        "game up, lets the AIs plan, opens the chat, launches HOI4, tidies up after")
    play_ai.add_argument("--me", help="your country, e.g. GER (asked if missing)")
    play_ai.add_argument("--ai", help="the AI countries, e.g. SOV,ENG (asked if missing)")
    play_ai.add_argument("--model", default="sonnet", help="haiku, sonnet or opus (sonnet)")
    play_ai.add_argument("--tell", action="append", metavar="TAG:TEXT",
                         help="instructions for one AI before the game, e.g. 'SOV:be cautious'")
    play_ai.add_argument("--brief", action="append", metavar="[TAG:]PATH",
                         help="a brief about the country and the mod situation (text or markdown), read "
                              "before the AI sets its goals and kept in its context; TAG:PATH for one "
                              "country, PATH for every AI country")
    play_ai.add_argument("--new", action="store_true",
                         help="a new game: set the last one's chat and plans aside, plan from the bookmark")
    play_ai.add_argument("--start", choices=("1936", "1939"), default=None,
                         help="the bookmark you will pick in the game; the AIs plan from it (default: "
                              "the saved plans' bookmark when continuing, else 1936)")
    play_ai.add_argument("--no-person", dest="no_person", action="store_true",
                         help="only LLM countries play (--ai names them all)")
    play_ai.add_argument("--spectate", action="store_true",
                         help="also see what the LLM countries say to each other (Overheard)")
    _role_model_args(play_ai)
    play_ai.add_argument("--chat-model", dest="chat_model", default="haiku",
                         help="the chat sessions' model (haiku)")
    play_ai.add_argument("--talk", choices=("quiet", "normal", "chatty"), default="normal",
                         help="how much the LLM countries say on their own (normal); replies to you "
                              "and lines at a war on your country or its fall are not affected")
    play_ai.add_argument("--answer-ticks", dest="answer_ticks", choices=("uncertain", "game"),
                         default="uncertain",
                         help="the diplomacy window's yes and no marks for AI countries: a question "
                              "mark, since an LLM country answers for itself (uncertain, the "
                              "default), or the game's own guess (game)")
    play_ai.add_argument("--live-channel", dest="live_channel", action="store_true", default=True,
                         help="deliver orders into the running game through the live memory channel "
                              "(the default, #360)")
    play_ai.add_argument("--no-live-channel", dest="live_channel", action="store_false",
                         help="no live channel: a revised plan runs from the next launch")
    play_ai.add_argument("--clock", choices=("harness", "player"), default=None,
                     help="who owns the game clock (#481). player: the person sets the speed and "
                          "pauses, and the harness never does (the default when a person plays). "
                          "harness: nobody is at the clock (the default with --no-person; say it "
                          "for a rehearsal with --me), so the game is held while an LLM country "
                          "decides. Needs --command-dll")
    _pause_args(play_ai)
    _fresh_save_args(play_ai)
    play_ai.add_argument("--hold-cap", dest="hold_cap", type=_hold_cap_type, default=None, metavar="SECONDS",
                     help="with --clock-hold urgent: the longest one hold lasts (20)")
    play_ai.add_argument("--hold-share", dest="hold_share", type=_hold_share_type, default=None,
                         metavar="FRACTION",
                     help="with --clock-hold urgent: the share of wall time holds may take (0.05)")
    play_ai.add_argument("--plan-gather", dest="plan_gather", type=float, default=None, metavar="SECONDS",
                     help="news that can wait (not urgent, nobody to answer) gathers for this many "
                          "wall seconds after a planning turn before it gets one of its own, so a "
                          "turn reads a batch (#652; default 0: every wake is a turn). At speed 5 "
                          "30 s is about 12 game days")
    play_ai.add_argument("--plan-gather-war", dest="plan_gather_war", type=float, default=None,
                     metavar="SECONDS",
                     help="the same while the country is at war, when that news is about its own "
                          "fronts (#768; default: a third of --plan-gather)")
    play_ai.add_argument("--command-dll", dest="command_dll", nargs="?", const="build", default=None,
                     metavar="PATH",
                     help="load llmb_cmd.dll into the game this session starts (the command "
                          "route, docs/llm-control-design.md): PATH to a built one, or no value "
                          "to use the ready-made one, or build one for another build of the game "
                          "(that needs clang: $LLMB_CC, PATH, or a common llvm-mingw install). "
                          "Default: $HOI4_COMMAND_DLL, else on: built "
                          "once while the countries plan and reused; on Windows when the session "
                          "launches the game only. Without a compiler the game starts on the mod "
                          "route and one line says what is lost")
    play_ai.add_argument("--no-command-dll", dest="no_command_dll", action="store_true",
                     help="no command DLL in this session (the mod route only; the same as "
                          "HOI4_COMMAND_DLL=off)")
    play_ai.add_argument("--control", default=None, metavar="PRESET,DOMAIN=LEVEL,...",
                     help="how much the LLM takes over from the game's AI (or an AI mod), per "
                          "domain (#641, docs/control-levels.md): a preset (advisor, general, "
                          "standard, commander) and/or domain=level pairs, levels ai, steer, "
                          "decide, command. Default: $HOI4_CONTROL, else commander,micro=ai "
                          "(#1046; --control commander gives unit micro too); --decide "
                          "and --command-route alone apply over standard, and with a profile "
                          "they are folded in")
    play_ai.add_argument("--control-file", dest="control_file", default=None, metavar="PATH",
                     help="a control profile as JSON: {\"preset\": ..., \"levels\": {...}}; "
                          "--control applies over it")
    play_ai.add_argument("--command-route", dest="command_route", default=None, metavar="KINDS",
                     help="the kinds carried out through the command DLL as well as the mod, "
                          "comma separated: production, events, diplomacy (#502, "
                          "docs/llm-decisions.md; events-unproven posts "
                          "the event layout, which is not yet confirmed), focus and doctrines "
                          "(#725, docs/control-levels.md; focus-unproven and doctrines-unproven "
                          "post their layouts as read; set_doctrine goes by command instead of "
                          "the mod), raids (#1023, docs/raid-commands.md: plan_raid, launch_raid "
                          "and cancel_raid by command only; raids-unproven posts their layouts "
                          "as read), intelligence (#1075, docs/intelligence-commands.md: the agency, "
                          "operatives, missions and ciphers by command only, with the game's AI "
                          "held off that country's spies; intelligence-unproven posts its layouts "
                          "as read), air and navy (#1084, docs/air-navy-commands.md: wing_order and "
                          "fleet_order by command only; air-unproven and navy-unproven post "
                          "their layouts as read), fronts "
                          "(#530, docs/front-intent.md: a front_intent move or pull back posts "
                          "unit orders beside its mod steering). Needs --command-dll; without it "
                          "the kind stays on the mod route")
    play_ai.add_argument("--decide", default=None, metavar="KIND=WHO,...",
                         help="who makes each choice for the AI countries: focus, events, diplomacy, "
                              "production, prototypes = llm (the default for all five) or game_ai, "
                              "e.g. --decide events=game_ai,production=game_ai, or all=game_ai "
                              "(docs/llm-decisions.md; default from HOI4_DECISIONS)")
    play_ai.add_argument("--arm", choices=("llm", "plain", "reflex"), default="llm",
                         help="who plays the AI countries, for the benchmark (#572, docs/benchmark.md): "
                              "llm (the default), plain (no model, no plan: the game's own AI) or "
                              "reflex (an empty plan, the mod's reflexes, no model)")
    play_ai.add_argument("--vanilla", action="store_true",
                         help="play vanilla plus the AI mod instead of your own playset (your mods "
                              "come back afterwards); by default your mods load, the AI mod last")
    play_ai.add_argument("--game-dir", dest="game_dir", metavar="PATH",
                         help="the Hearts of Iron IV install folder, where hoi4.exe is (default: "
                              "found through Steam; `hoi4-harness platform` shows what was found)")
    play_ai.add_argument("--runs", default=None,
                         help="where sessions are kept (~/.hoi4-harness/play/runs; with --user-dir, "
                              "<user-dir>/harness-runs)")
    play_ai.add_argument("--user-dir", dest="user_dir", metavar="PATH",
                         help="test mode: this Hearts of Iron IV user folder for everything play-ai writes "
                              "and reads, instead of the one in Documents; needs --hook-docs or "
                              "--no-launch, and a folder outside Documents (docs/play-vs-llm.md)")
    # rig only, hidden: -debug_mode for the edited-save checks; needs HOI4_RIG_DEBUG_MODE=1 too
    play_ai.add_argument("--rig-debug-mode", dest="rig_debug_mode", action="store_true",
                         help=argparse.SUPPRESS)
    play_ai.add_argument("--hook-docs", dest="hook_docs", action="store_true",
                         help="test mode, with --user-dir: launch the game under the Frida Documents hook "
                              "so it uses --user-dir, not the real Documents folder")
    play_ai.add_argument("--continue-save", dest="continue_save", nargs="?", const="", default=None,
                         metavar="SAVE",
                         help="have the game load a save from its command line (-continuelastsave), "
                              "so nobody walks the menus: SAVE as the game lists it, or no name for "
                              "the save its own Continue button names. Without this flag you load "
                              "or start the game yourself; play-ai never clicks")
    play_ai.add_argument("--no-launch", dest="no_launch", action="store_true",
                         help="every step but launching the game (a dry run)")
    play_ai.add_argument("--shortcut", action="store_true",
                         help="put a 'Play HOI4 vs AI' shortcut on the desktop and stop")
    play_ai.add_argument("--pause-at-end", dest="pause_at_end", action="store_true",
                         help=argparse.SUPPRESS)
    play_ai.add_argument("--no-debrief", dest="debrief", action="store_false",
                         help="no post-game debrief from the AI (it runs by default, capped at 90 s)")
    play_ai.set_defaults(func=cmd_play_ai)

    clock_p = sub.add_parser(
        "clock", help="a play-ai session's game clock from a terminal, through the command DLL: "
                      "state, pause, resume, speed N, save. No key is sent; a clock a person owns "
                      "is refused")
    clock_p.add_argument("what", choices=("state", "pause", "resume", "speed", "save"))
    clock_p.add_argument("speed", nargs="?", type=int, help="with speed: 1 (slowest) to 5")
    clock_p.add_argument("--run", required=True, help="the session folder (play-<you>-vs-<ais>)")
    clock_p.add_argument("--command-dll", dest="command_dll", default=None,
                         help="the built llmb_cmd.dll (default: the one the session was started with)")
    clock_p.add_argument("--user-dir", dest="user_dir", default=None,
                         help="the game's user folder (default: the session's)")
    clock_p.set_defaults(func=cmd_clock)

    control_p = sub.add_parser(
        "control", help="print a control profile (#641, docs/control-levels.md) and what the "
                        "enabled AI mods override against it; starts nothing")
    control_p.add_argument("--control", default=None, metavar="PRESET,DOMAIN=LEVEL,...")
    control_p.add_argument("--control-file", dest="control_file", default=None, metavar="PATH")
    control_p.add_argument("--decide", default=None, metavar="KIND=WHO,...")
    control_p.add_argument("--command-route", dest="command_route", default=None, metavar="KINDS")
    control_p.add_argument("--user-dir", dest="user_dir", default=None, metavar="PATH",
                           help="the game's user folder whose dlc_load.json names the playset "
                                "(default: found); only read")
    control_p.add_argument("--pause", dest="pause", default=None, metavar="MODE",
                           help="who may pause the game: auto, off, urgent, own, all, slow (#854)")
    control_p.add_argument("--pace", dest="pace", default=None, metavar="MODE",
                           help="whether the harness slows a game its LLM countries cannot follow: "
                                "auto, off (#1567)")
    control_p.add_argument("--json", action="store_true", help="the profile as JSON")
    control_p.set_defaults(func=cmd_control)

    debrief_p = sub.add_parser(
        "debrief", help="after a play-ai game: each AI country says what it was really doing "
                        "(writes <run>/debrief.md)")
    debrief_p.add_argument("--run", required=True,
                           help="the session folder, e.g. runs/play-pol-vs-ger")
    debrief_p.add_argument("--model", default="sonnet", help="the plan model (sonnet)")
    debrief_p.add_argument("--cap", type=float, default=90.0, help="seconds to wait at most (90)")
    _role_model_args(debrief_p)
    debrief_p.set_defaults(func=cmd_debrief)
    cost_p = sub.add_parser(
        "cost", help="tokens and API-equivalent cost per role and per country of a run (a play-ai "
                     "session folder, one country's folder or a rehearsal folder); runs from "
                     "before the usage ledger are estimated from their logs and marked so")
    cost_p.add_argument("run", help="the run folder")
    cost_p.add_argument("--markdown", action="store_true", help="a Markdown table (as in the debrief)")
    cost_p.add_argument("--json", action="store_true", help="the figures as JSON")
    cost_p.set_defaults(func=cmd_cost)
    speed5_p = sub.add_parser(
        "speed5", help="how close a run is to a seamless game at speed 5: game days per wall "
                       "second, the share of wall time the clock was held, holds by reason, the "
                       "model's seconds per role (docs/speed5.md); exit 1 when the target is missed")
    speed5_p.add_argument("run", help="a play-ai session folder, or one country's folder")
    speed5_p.add_argument("--json", action="store_true", help="the figures as JSON")
    speed5_p.set_defaults(func=cmd_speed5)

    ledger_p = sub.add_parser(
        "production-ledger", help="after a game: each production order, whether the lines took it, "
                                  "and the stock and fill month by month (#570)")
    ledger_p.add_argument("--run", required=True, help="the session folder or the country's folder in it")
    ledger_p.add_argument("--tag", required=True, help="the LLM's country, e.g. GER")
    ledger_p.add_argument("--log", help="the session's game.log (the equip, res and ack lines)")
    ledger_p.add_argument("--save", action="append", help="a text save of the session (repeat)")
    ledger_p.add_argument("--out", help="write the page and the debrief section here")
    ledger_p.set_defaults(func=cmd_production_ledger)

    baked = sub.add_parser(
        "baked", help="an LLM country with no console: its plan is compiled into the mod before the "
                      "game starts, and you can chat with it (docs/baked-plan.md)")
    baked.add_argument("--tag", required=True, help="the LLM's country, e.g. SOV")
    baked.add_argument("--player", help="the person's country, e.g. GER (omit with --no-person)")
    baked.add_argument("--no-person", dest="no_person", action="store_true",
                       help="no person plays: only LLM countries (--llm-tags names the others)")
    baked.add_argument("--llm-tags", dest="llm_tags", default="",
                       help="every LLM-played country of the game, comma-separated (the chat "
                            "names them; this one is skipped). With another country named, the "
                            "AI strategies of the installed mod are allowed for exactly these")
    baked.add_argument("--game-dir", dest="game_dir", required=True)
    baked.add_argument("--model", default="sonnet")
    baked.add_argument("--run-dir", dest="run_dir")
    baked.add_argument("--mod-dir", dest="mod_dir", help="the installed llm_bridge (default: found)")
    baked.add_argument("--plan-file", dest="plan_file", help="compile this plan instead of asking")
    baked.add_argument("--new", action="store_true",
                       help="a new game: set the run dir's last game aside and plan from the bookmark")
    baked.add_argument("--start", choices=("1936", "1939"), default="1936",
                       help="the bookmark the game starts from (1936): a new plan is written for it")
    baked.add_argument("--chat", action="store_true", help="then answer the chat until Ctrl+C")
    baked.add_argument("--decide", default=None, metavar="KIND=WHO,...",
                       help="who makes each choice: focus, events, diplomacy, production, prototypes "
                            "= llm (default) or game_ai, e.g. events=game_ai or all=game_ai "
                            "(docs/llm-decisions.md; default from HOI4_DECISIONS)")
    baked.add_argument("--chat-file", dest="chat_file")
    baked.add_argument("--remove", action="store_true", help="remove the plan from the mod")
    baked.add_argument("--instructions", help="what the person tells the model before the game (text, "
                       "or @file); kept in the run folder. Without it the model plays by its own judgement")
    baked.add_argument("--brief", help="a brief about the country and the mod situation (a text or "
                       "markdown file); kept in the run folder as brief.md")
    baked.add_argument("--chat-model", dest="chat_model", default="haiku",
                       help="the chat session's model (haiku)")
    baked.add_argument("--talk", choices=("quiet", "normal", "chatty"), default="normal",
                       help="how much the country says on its own (normal; play-ai --talk)")
    baked.add_argument("--plan-model", dest="plan_model", default="sonnet",
                       help="the background plan job's model (sonnet)")
    _role_model_args(baked)
    baked.add_argument("--restarted", action="store_true",
                       help="set by play-ai's watchdog when it starts a responder again while the "
                            "game runs: the queued live orders and the live-held rules are kept "
                            "(#676)")
    baked.add_argument("--live-channel", dest="live_channel", action="store_true",
                       help="deliver always-rules through the live memory channel once the game "
                            "runs (Track 5); otherwise every order waits for the next launch")
    baked.add_argument("--clock", choices=("harness", "player"), default=None,
                     help="who owns the game clock (#481). player: the person sets the speed and "
                          "pauses, and the harness never does (the default when a person plays). "
                          "harness: nobody is at the clock (the default with --no-person; say it "
                          "for a rehearsal with --me), so the game is held while an LLM country "
                          "decides. Needs --command-dll")
    _pause_args(baked)
    _fresh_save_args(baked)
    baked.add_argument("--hold-cap", dest="hold_cap", type=_hold_cap_type, default=None, metavar="SECONDS",
                     help="with --clock-hold urgent: the longest one hold lasts (20)")
    baked.add_argument("--hold-share", dest="hold_share", type=_hold_share_type, default=None,
                         metavar="FRACTION",
                     help="with --clock-hold urgent: the share of wall time holds may take (0.05)")
    baked.add_argument("--plan-gather", dest="plan_gather", type=float, default=None, metavar="SECONDS",
                     help="news that can wait (not urgent, nobody to answer) gathers for this many "
                          "wall seconds after a planning turn before it gets one of its own, so a "
                          "turn reads a batch (#652; default 0: every wake is a turn). At speed 5 "
                          "30 s is about 12 game days")
    baked.add_argument("--plan-gather-war", dest="plan_gather_war", type=float, default=None,
                     metavar="SECONDS",
                     help="the same while the country is at war, when that news is about its own "
                          "fronts (#768; default: a third of --plan-gather)")
    baked.add_argument("--command-dll", dest="command_dll", nargs="?", const="build", default=None,
                     metavar="PATH",
                     help="load llmb_cmd.dll into the game this session starts (the command "
                          "route, docs/llm-control-design.md): PATH to a built one, or no value "
                          "to build it for the installed game (needs clang). Default: "
                          "$HOI4_COMMAND_DLL, else off")
    baked.add_argument("--control", default=None, metavar="PRESET,DOMAIN=LEVEL,...",
                     help="how much the LLM takes over from the game's AI (or an AI mod), per "
                          "domain (#641, docs/control-levels.md): a preset (advisor, general, "
                          "standard, commander) and/or domain=level pairs, levels ai, steer, "
                          "decide, command. Default: $HOI4_CONTROL, else commander,micro=ai "
                          "(#1046; --control commander gives unit micro too); --decide "
                          "and --command-route alone apply over standard, and with a profile "
                          "they are folded in")
    baked.add_argument("--control-file", dest="control_file", default=None, metavar="PATH",
                     help="a control profile as JSON: {\"preset\": ..., \"levels\": {...}}; "
                          "--control applies over it")
    baked.add_argument("--command-route", dest="command_route", default=None, metavar="KINDS",
                     help="the kinds carried out through the command DLL as well as the mod, "
                          "comma separated: production, events, diplomacy (#502, "
                          "docs/llm-decisions.md; events-unproven posts "
                          "the event layout, which is not yet confirmed), focus and doctrines "
                          "(#725, docs/control-levels.md; focus-unproven and doctrines-unproven "
                          "post their layouts as read; set_doctrine goes by command instead of "
                          "the mod), raids (#1023, docs/raid-commands.md: plan_raid, launch_raid "
                          "and cancel_raid by command only; raids-unproven posts their layouts "
                          "as read), intelligence (#1075, docs/intelligence-commands.md: the agency, "
                          "operatives, missions and ciphers by command only, with the game's AI "
                          "held off that country's spies; intelligence-unproven posts its layouts "
                          "as read), air and navy (#1084, docs/air-navy-commands.md: wing_order and "
                          "fleet_order by command only; air-unproven and navy-unproven post "
                          "their layouts as read), fronts "
                          "(#530, docs/front-intent.md: a front_intent move or pull back posts "
                          "unit orders beside its mod steering). Needs --command-dll; without it "
                          "the kind stays on the mod route")
    baked.add_argument("--pid-file", dest="pid_files", action="append", default=[],
                       help="pids.json naming the game this run started (the live channel attaches "
                            "only to it; repeatable)")
    baked.add_argument("--live-save", dest="live_save",
                       help="the save the game was started from (text, not ironman; default the newest)")
    baked.add_argument("--send-map", dest="send_map", action="store_true",
                       help="attach the control/momentum map images to the prompts")
    baked.add_argument("--no-maps", dest="maps", action="store_false",
                       help="do not draw the world tree's maps/*.png")
    baked.set_defaults(func=cmd_baked)

    chat = sub.add_parser(
        "chat", help="talk to the LLM countries in a single-player game: send a message, show the "
                     "chat, or follow it (docs/chat.md)")
    chat.add_argument("text", nargs="*", help='the message, e.g. "Poland, join me against the Soviets"')
    chat.add_argument("--to", default="global", metavar="TAG|global",
                      help="a country tag for a direct message (default: global, everyone)")
    chat.add_argument("--last", type=int, default=20, metavar="N", help="messages to show (20)")
    chat.add_argument("--follow", "-f", action="store_true", help="keep showing new messages")
    chat.add_argument("--chat", metavar="PATH", help="the chat file (default ~/.hoi4-harness/chat.jsonl "
                                                     "or HOI4_CHAT)")
    chat.set_defaults(func=cmd_chat)

    intent = sub.add_parser(
        "ai-intent", help="the game's AI's plans toward other countries, from a text save (#234)")
    intent.add_argument("--save", metavar="PATH")
    intent.add_argument("--tag", default="GER")
    intent.add_argument("--limit", type=int, default=30)
    intent.add_argument("--calibration-lines", dest="calibration_lines", action="store_true",
                        help="print the console lines that plant one strategy of each kind")
    intent.add_argument("--calibrate", action="store_true",
                        help="read a save taken after those lines and store the type table")
    intent.set_defaults(func=cmd_ai_intent)

    sens = sub.add_parser(
        "sensing-audit", help="for each wake of a run: the save facts its brief left out (#234)")
    sens.add_argument("--run-dir", dest="run_dir", required=True, metavar="PATH")
    sens.add_argument("--save-dir", dest="save_dir", metavar="PATH")
    sens.add_argument("--country", default="GER")
    sens.add_argument("--limit", type=int, default=0)
    sens.add_argument("--print", dest="print_report", action="store_true")
    sens.set_defaults(func=cmd_sensing_audit)

    bn = sub.add_parser(
        "bench", help="the benchmark: fixed saves played by the model and by the game's AI alone, "
                      "scored on the outcome (bench.py). Report-only since #586: each scenario "
                      "was loaded by a menu walk; only --report runs")
    bn.add_argument("--scenarios", default="bench/scenarios.json", metavar="PATH")
    bn.add_argument("--profile", default="bench/profile.json", metavar="PATH",
                    help="the base campaign profile (the model arm as it is)")
    bn.add_argument("--arms", default="ai,model",
                    help="ai, model, and any arm the profile's bench_arms names (default ai,model)")
    bn.add_argument("--repeats", type=int, default=1)
    bn.add_argument("--only", default="", help="comma-separated scenario keys")
    bn.add_argument("--runs", default="runs/bench", metavar="PATH")
    bn.add_argument("--game-dir", dest="game_dir", metavar="PATH")
    bn.add_argument("--report", action="store_true", help="print the table of results and stop")
    bn.set_defaults(func=cmd_bench)

    bl = sub.add_parser(
        "bench-live", add_help=False,
        help="the live benchmark (#572): scenarios x arms (llm, plain, reflex) x seeds, loaded by "
             "play-ai --continue-save, clock through the command DLL, no input: plan, run, report "
             "(docs/benchmark.md)")
    bl.add_argument("rest", nargs=argparse.REMAINDER)
    bl.set_defaults(func=cmd_bench_live)
    sk = sub.add_parser(
        "soak", add_help=False,
        help="play a game from a save to an end date in as many legs as it takes, unattended and "
             "with no input: play-ai --continue-save per leg, the next leg from the autosave when "
             "the game exits or stalls, a speed-5 report (#654, docs/speed5.md): plan, run, report")
    sk.add_argument("rest", nargs=argparse.REMAINDER)
    sk.set_defaults(func=cmd_soak)

    nt = sub.add_parser(
        "night", help="keep a campaign going unattended: resume after every recoverable stop, "
                      "relaunching the game on the run's newest save when needed (night.py)")
    nt.add_argument("--profile", required=True, metavar="PATH")
    nt.add_argument("--run-dir", dest="run_dir", required=True, metavar="PATH")
    nt.add_argument("--max-rounds", dest="max_rounds", type=int, default=8)
    nt.add_argument("--idle-minutes", dest="idle_minutes", type=float, default=5.0,
                    help="keyboard and mouse idle this long before a resume")
    nt.add_argument("--game-dir", dest="game_dir", metavar="PATH")
    nt.set_defaults(func=cmd_night)

    rev = sub.add_parser(
        "review-run", help="after a campaign: a model reads the run and writes review.md "
                           "(mistakes, harness gaps, fixes) (#219)")
    rev.add_argument("--run-dir", dest="run_dir", required=True, metavar="PATH")
    rev.add_argument("--digest-only", dest="digest_only", action="store_true",
                     help="write review-digest.md (what the model would read) and stop")
    rev.add_argument("--provider", default="claude-cli")
    rev.add_argument("--model", default="sonnet")
    rev.add_argument("--max-tokens", dest="max_tokens", type=int, default=6000)
    rev.add_argument("--budget", type=int, default=0,
                     help="digest size in characters (default 60000, about 15k tokens)")
    _role_model_args(rev)
    rev.set_defaults(func=cmd_review_run)
    rc = sub.add_parser(
        "run-check", help="after a run: find by script the patterns that lost earlier runs "
                          "(refusals, order flips, standing checks, unspent manpower) -> review-checks.md")
    rc.add_argument("run_dir")
    rc.add_argument("--runs", default="", metavar="PATH",
                    help="the bench folder with results.jsonl (default: the run folder's parent)")
    rc.set_defaults(func=cmd_run_check)

    report = sub.add_parser(
        "campaign-report", help="write the markdown report of a campaign run directory")
    report.add_argument("--run-dir", dest="run_dir", required=True, metavar="PATH")
    report.add_argument("--out", metavar="PATH", help="default: <run-dir>/campaign-report.md")
    report.add_argument("--print", dest="print_report", action="store_true",
                        help="print the report instead of only writing it")
    report.add_argument("--budget", action="store_true",
                        help="print the performance budget instead: wall-clock minutes per game "
                             "month, split into model, game and overhead time, per game year "
                             "(--out also writes it)")
    report.set_defaults(func=cmd_campaign_report)

    check = sub.add_parser(
        "headless-check",
        help="try each claim headless play rests on (console clock, refresh) and say which hold"
             " (fake game only since the no-input rule, docs/no-input.md)")
    common(check)
    check.add_argument("--days", type=int, help="days for the pause_in_hours check (default 7)")
    check.set_defaults(func=cmd_headless_check)

    fakegame = sub.add_parser(
        "fakegame", help="run a fake HOI4 that speaks the mod's log, run file and keys")
    fakegame.add_argument("--dir", default="runs/fakegame", metavar="PATH",
                          help="where it keeps its files (default runs/fakegame)")
    fakegame.add_argument("--country", default="SWE")
    fakegame.add_argument("--seed", type=int)
    fakegame.add_argument("--start-date", dest="start_date")
    fakegame.add_argument("--game-dir", dest="game_dir", metavar="PATH",
                          help="use an install's content instead of the built-in demo playset")
    fakegame.add_argument("--time-scale", dest="time_scale", type=float, default=1.0,
                          help="game seconds per wall second multiplier (default 1.0)")
    fakegame.set_defaults(func=cmd_fakegame)

    replay = sub.add_parser("replay", help="replay one turn from a transcript and compare models")
    replay.add_argument("transcript", metavar="PATH", help="a transcript.jsonl written by play or eval")
    replay.add_argument("--turn", type=int, help="which planner turn to replay (see --list)")
    replay.add_argument("--list", dest="list_turns", action="store_true",
                        help="show the turns in the transcript, then exit")
    common(replay)
    replay.set_defaults(func=cmd_replay)

    native = sub.add_parser(
        "native", help="you play; an LLM plays another country through the inbox, with no "
                       "keyboard, console or focus (docs/inbox.md)")
    common(native)
    _run_options(native)
    native.add_argument("--rival", metavar="TAG[,TAG...]",
                        help="the country (or countries) the LLM plays (or give --setup)")
    native.add_argument("--my-country", dest="my_country", metavar="TAG",
                        help="the country you play: refused as an LLM country, and labelled in chat-gui")
    native.add_argument("--keep-running", dest="keep_running", action="store_true",
                        help="when the game quits, wait for the next start and play again")
    native.add_argument("--launch", action="store_true",
                        help="start hoi4.exe with -debug_mode if it is not running (needs --game-dir)")
    native.add_argument("--no-debug-check", dest="no_debug_check", action="store_true",
                        help="play even when the game seems to run without -debug_mode")
    native.add_argument("--until", metavar="YYYY-MM-DD", help="stop at this in-game date")
    native.add_argument("--rival-act-when", dest="rival_act_when",
                        choices=["paused", "handover", "never", "inbox", "idle"],
                        help="when orders are typed: paused (your pauses; default with keys), idle "
                             "(whenever the keyboard is idle: unattended runs), inbox (default with "
                             "--transport inbox)")
    native.add_argument("--breakaway", action="store_true",
                        help="--rival TAG is the country a civil war splits: play the side that "
                             "breaks away from it (a new D01-D50 tag), once it exists "
                             "(docs/late-countries.md)")
    native.add_argument("--breakaway-ideology", dest="breakaway_ideology", metavar="IDEOLOGY",
                        help="with --breakaway: the side whose ruling ideology matches (fascism, "
                             "communism, democratic, neutrality)")
    native.add_argument("--wait-for-country", dest="wait_for_country", action="store_true",
                        help="the rival does not exist yet (released later): wait for it with no "
                             "deadline")
    native.add_argument("--quiet", action="store_true", help="no per-turn progress line on stderr")
    native.set_defaults(func=cmd_native)

    start = sub.add_parser(
        "start", help="run what the setup window runs: `start --setup FILE` is `native` with the "
                      "countries, models and instructions read from the file (docs/setup.md)")
    common(start)
    _run_options(start)
    start.add_argument("--rival", metavar="TAG[,TAG...]", help="only these countries of the file")
    start.add_argument("--my-country", dest="my_country", metavar="TAG", help=argparse.SUPPRESS)
    for flag in ("--keep-running", "--launch", "--no-debug-check"):
        start.add_argument(flag, dest=flag[2:].replace("-", "_"), action="store_true",
                           help="as for native")
    start.add_argument("--until", metavar="YYYY-MM-DD", help="stop at this in-game date")
    start.add_argument("--quiet", action="store_true", help="no per-turn progress line on stderr")
    start.set_defaults(func=cmd_start)

    sub.add_parser("setup", help="open the Play window: choose your country and the AI's, press "
                                 "Play (docs/setup.md)").set_defaults(func=cmd_setup)
    overlay = sub.add_parser("chat-overlay", help="the chat drawn on the game window: HOI4-styled, "
                             "shown only while the game is in front, Ctrl+Enter to write")
    overlay.add_argument("--to", default="global", metavar="TAG|global",
                         help="the channel to open on: global (Everyone, the default) or a tag")
    overlay.add_argument("--spectate", action="store_true",
                         help="also show the LLM countries' private lines (Overheard; a debug view)")
    overlay.add_argument("--chat", metavar="PATH", help="the chat file (default ~/.hoi4-harness/chat.jsonl)")
    overlay.add_argument("--parent-pid", dest="parent_pid", type=int, metavar="PID",
                         help="exit once this process is gone (play-ai passes its own; #374)")
    overlay.add_argument("--pid-file", dest="pid_file", metavar="PATH",
                         help="follow only a live game of this session pids.json (play-ai's; #354)")
    overlay.add_argument("--me", metavar="TAG",
                         help="the country the person plays in this session (play-ai passes it); "
                              "with --ai, the panel lists only these countries")
    overlay.add_argument("--ai", action="append", metavar="TAG[,TAG]",
                         help="the session's LLM countries (play-ai passes them); repeatable")
    overlay.add_argument("--linger", type=float, metavar="MIN",
                         help="started by hand: exit when no game window has been there for MIN "
                              "minutes after its game closed (10)")
    overlay.add_argument("--stand-in", dest="stand_in", action="store_true",
                         help="test the panel offline: on a stand-in game window with a sample "
                              "chat in a folder of its own; no game is started")
    overlay.set_defaults(func=cmd_chat_overlay)

    cgui = sub.add_parser("chat-gui", help="open the chat window: talk to the LLM countries "
                                           "(docs/chat.md)")
    cgui.add_argument("--chat", metavar="PATH", help="the chat file (default ~/.hoi4-harness/chat.jsonl)")
    cgui.set_defaults(func=cmd_chat_gui)

    inbox_p = sub.add_parser("inbox", help="the inbox transport: what is posted, and a live probe")
    inbox_p.add_argument("verb", choices=["status", "probe", "clear"])
    inbox_p.add_argument("--inbox-dir", dest="inbox_dir", metavar="PATH",
                         help="the installed llm_bridge mod folder (default: found)")
    inbox_p.add_argument("--log", dest="log", metavar="PATH", help="game.log (default: found)")
    inbox_p.add_argument("--timeout", type=float, default=120.0,
                         help="probe: seconds to wait for the game to acknowledge (default 120)")
    inbox_p.set_defaults(func=cmd_inbox)

    mailbox = sub.add_parser("mailbox", help="answer a --mailbox run's requests (the agent side)")
    mailbox.add_argument("verb", choices=["wait", "show", "system", "answer"])
    mailbox.add_argument("--dir", required=True, help="the run's mailbox folder")
    mailbox.add_argument("--timeout", type=float, default=None, help="wait: seconds before giving up")
    mailbox.add_argument("--file", help="answer: a JSON file {text, calls: [{name, arguments}]}")
    mailbox.add_argument("--json", help="answer: the same JSON inline")
    mailbox.add_argument("--force", action="store_true",
                         help="answer: hand over a --file even if it looks like the previous answer")
    mailbox.set_defaults(func=cmd_mailbox)

    evaluate = sub.add_parser("eval", help="run a scenario and score it")
    common(evaluate)
    evaluate.add_argument("scenario", nargs="?")
    evaluate.add_argument("--strict", action="store_true", help="exit 1 unless every objective passes")
    evaluate.add_argument("--write-baseline", dest="write_baseline", action="store_true",
                          help="record the reflex-only scores as the committed baseline (needs --no-llm)")
    evaluate.add_argument("--seeds", type=int, default=1, metavar="N",
                          help="run each scenario at N seeds and report median and range")
    evaluate.set_defaults(func=cmd_eval)

    compare = sub.add_parser(
        "compare", help="run one scenario across models, score next to spend"
    )
    common(compare)
    compare.add_argument("scenario")
    compare.add_argument(
        "--models", metavar="P:M[,P:M...]",
        help="provider:model entries to race, e.g. anthropic:claude-opus-5,openai:qwen2.5:14b "
             "(default: the configured planner)",
    )
    compare.add_argument("--days", type=int, help="in-game days per turn")
    compare.add_argument("--seeds", type=int, default=1, metavar="N",
                         help="N seeds per model; rows report median and range")
    compare.set_defaults(func=cmd_compare)

    experiment = sub.add_parser(
        "experiment", help="one scenario three ways: model-only, AI-only, hybrid"
    )
    common(experiment)
    experiment.add_argument("scenario")
    experiment.add_argument("--seeds", type=int, default=5, metavar="N",
                            help="seeds per arm (default 5)")
    experiment.add_argument("--markdown", metavar="PATH",
                            help="also write the results as a markdown table to PATH")
    experiment.set_defaults(func=cmd_experiment)

    measure_p = sub.add_parser(
        "measure", help="brief size, wake rate and cache hits, peacetime vs wartime"
    )
    common(measure_p)
    measure_p.add_argument("transcript", nargs="?", metavar="PATH",
                           help="a transcript.jsonl to measure")
    measure_p.add_argument("--campaign", metavar="NAME",
                           help="play a long measurement campaign first, then measure it "
                                "(peacetime_1936_1939, wartime_1939_1941)")
    measure_p.set_defaults(func=cmd_measure)

    from .memory_probe import VARIANTS as PROBE_VARIANTS

    probe_mem = sub.add_parser(
        "memory-probe", help="record hoi4.exe's private bytes every minute and fit GB/hour (#157)")
    probe_mem.add_argument("--save", metavar="NAME", help="the save the game was loaded from (a label)")
    probe_mem.add_argument("--minutes", type=float, default=30.0, help="how long to sample (default 30)")
    probe_mem.add_argument("--variant", choices=list(PROBE_VARIANTS), help="the setup being measured")
    probe_mem.add_argument("--label", help="extra words for the file names, e.g. nomod-nodebug")
    probe_mem.add_argument("--interval", type=float, default=60.0, help="seconds between samples")
    probe_mem.add_argument("--out", default="memory-probe-results", help="folder for the CSV and summary")
    probe_mem.add_argument("--process", default="hoi4.exe", help="process image name")
    probe_mem.add_argument("--log", metavar="PATH", help="game.log, for the in-game date column "
                                                          "(default HOI4_LOG_PATH)")
    probe_mem.add_argument("--steps-only", action="store_true", help="print the setup steps and stop")
    probe_mem.add_argument("--compare", metavar="DIR", help="table of every summary in DIR, then exit")
    probe_mem.set_defaults(func=cmd_memory_probe)

    reconcile_p = sub.add_parser(
        "reconcile", help="compare a run's token log with a provider usage export (#23)")
    reconcile_p.add_argument("transcript", metavar="TRANSCRIPT", help="the run's transcript.jsonl")
    reconcile_p.add_argument("export", metavar="EXPORT",
                             help="usage export: Anthropic usage_report JSON, OpenAI usage JSON, or the CSV "
                                  "documented in eval/reconcile.py")
    reconcile_p.add_argument("--format", choices=["auto", "csv", "json", "anthropic", "openai"],
                             default="auto")
    reconcile_p.add_argument("--tolerance", type=float, default=0.03,
                             help="allowed relative difference, as a fraction of the export (default 0.03)")
    reconcile_p.add_argument("--by", choices=["model", "day"], default="model",
                             help="one block per model (default), or one row per model and UTC day")
    reconcile_p.add_argument("--rate", action="append", metavar="MODEL:input=..,output=..",
                             help="dollars per million tokens for MODEL (or * for all); repeatable. "
                                  "Without it only tokens are compared")
    reconcile_p.set_defaults(func=cmd_reconcile)

    provider_p = sub.add_parser(
        "provider-check", help="run the provider conformance suite against live keys (#22)")
    provider_p.add_argument("--provider", action="append",
                            choices=["anthropic", "openai", "google", "claude-cli"],
                            help="only this provider (repeatable); default: every one with a key")
    provider_p.add_argument("--max-calls", type=int, metavar="N",
                            help="hard cap on live calls (default 12)")
    provider_p.add_argument("--plan", action="store_true",
                            help="print the calls and worst-case cost, send nothing")
    provider_p.set_defaults(func=cmd_provider_check)

    handover = sub.add_parser("handover", help="hand the keyboard to a --handover session"
                                         " (fake game only since the no-input rule, docs/no-input.md)")
    common(handover)
    handover.add_argument("--release", action="store_true",
                          help="take control back; queued actions stay queued")
    handover.set_defaults(func=cmd_handover)

    verify_bridge = sub.add_parser(
        "verify-bridge", help="check the mod's tokens against the install and a game.log"
    )
    common(verify_bridge)
    verify_bridge.add_argument("--log", dest="log_path_arg", metavar="PATH",
                               help="game.log to check (default: HOI4_LOG_PATH or discovery)")
    verify_bridge.set_defaults(func=cmd_verify_bridge)

    save_inspect = sub.add_parser(
        "save-inspect", help="list what a save contains, for mapping it to game state"
    )
    common(save_inspect)
    save_inspect.add_argument("save", nargs="?", metavar="PATH",
                              help="a .hoi4 text save (default: the newest in the save folder)")
    save_inspect.set_defaults(func=cmd_save_inspect)

    mod_actions = sub.add_parser(
        "mod-actions", help="what a country can do in the playset: decisions, focuses, new techs")
    common(mod_actions)
    mod_actions.add_argument("--json", action="store_true", help="the whole surface as JSON")
    mod_actions.add_argument("--all", action="store_true", help="no cap on the lists")
    mod_actions.add_argument("--limit", type=int, default=25, help="rows per list (default 25)")
    mod_actions.add_argument("--offline", action="store_true",
                             help="never fetch a Workshop page: cache and local files only")
    mod_actions.set_defaults(func=cmd_mod_actions)

    mod_atlas = sub.add_parser(
        "mod-atlas", help="every custom window, button, counter, decision and mission of the playset "
                          "as pages the LLM reads, with coverage and static checks")
    common(mod_atlas)
    mod_atlas.add_argument("--out", metavar="DIR", required=True,
                           help="writes atlas.md, atlas.json and checks.md there")
    mod_atlas.add_argument("--probe", dest="probe_tags", action="append", metavar="TAG", default=[],
                           help="also generate and check this country's surface probe (repeatable)")
    mod_atlas.add_argument("--include-vanilla", action="store_true",
                           help="list the base game's windows and decisions too (default: the mods' only)")
    mod_atlas.add_argument("--no-checks", action="store_true", help="skip the static checks")
    mod_atlas.set_defaults(func=cmd_mod_atlas)

    dlc_cmd = sub.add_parser("dlc", help="which DLCs are installed, disabled and active, and what "
                                         "each enables")
    common(dlc_cmd)
    dlc_cmd.set_defaults(func=cmd_dlc)

    index = sub.add_parser("index", help="list the countries and focuses a playset defines")
    common(index)
    # --country (from the common flags) picks the country whose tree is shown.
    index.add_argument("--all", action="store_true", help="with --country: list every focus")
    index.set_defaults(func=cmd_index)

    paths_cmd = sub.add_parser("paths", help="the paths open to a country: its AI behaviour rule "
                                             "options and focus tree branches (#160)")
    common(paths_cmd)
    paths_cmd.add_argument("--json", action="store_true", help="machine-readable output")
    paths_cmd.set_defaults(func=cmd_paths)

    brief_cmd = sub.add_parser("brief-world", help="the briefing agent: a dossier of the world and "
                                                   "the country, and an orientation from the model (#165)")
    common(brief_cmd)
    brief_cmd.add_argument("--save", metavar="PATH",
                           help="the save to read (default: the country's newest)")
    brief_cmd.add_argument("--out", metavar="DIR",
                           help="where briefing.md and briefings/ go (default: the run dir)")
    brief_cmd.add_argument("--web", action="store_true",
                           help="let the model search the web for mods it cannot judge from files "
                                "(anthropic and claude-cli only)")
    brief_cmd.add_argument("--dossier-only", dest="dossier_only", action="store_true",
                           help="print the dossier and call no model")
    brief_cmd.set_defaults(func=cmd_brief_world)

    mapcmd = sub.add_parser("map", help="where a state or province is, in map pixels")
    common(mapcmd)
    mapcmd.add_argument("--state", type=int, help="a state id")
    mapcmd.add_argument("--province", type=int, help="a province id")
    mapcmd.add_argument("--cache-dir", dest="cache_dir", metavar="PATH",
                        help="where the parsed map is cached (default: the user cache folder)")
    mapcmd.add_argument("--no-cache", dest="no_cache", action="store_true",
                        help="read the picture every time")
    mapcmd.set_defaults(func=cmd_map)

    moddir = sub.add_parser(
        "mod-directives", help="regenerate the mod's per-target directive blocks"
    )
    moddir.add_argument("--tags", metavar="GER,ENG,...",
                        help="country tags to generate for (default: the vanilla majors and more)")
    moddir.add_argument("--mod-dir", dest="mod_dir", default="mod/llm_bridge",
                        help="the llm_bridge mod folder (default: mod/llm_bridge)")
    moddir.add_argument("--check", action="store_true",
                        help="exit 1 if the committed files differ from what would be generated")
    moddir.set_defaults(func=cmd_mod_directives)

    probe = sub.add_parser(
        "mod-probe", help="regenerate the mod's focus/research probe from the game install"
    )
    common(probe)
    probe.add_argument("--mod-dir", dest="mod_dir", default="mod/llm_bridge",
                       help="the llm_bridge mod folder (default: mod/llm_bridge)")
    probe.set_defaults(func=cmd_mod_probe)

    check_scripts = sub.add_parser(
        "check-scripts", help="pre-flight the input driver's scripts and calibration"
                         " (fake game only since the no-input rule, docs/no-input.md)"
    )
    common(check_scripts)
    check_scripts.set_defaults(func=cmd_check_scripts)

    tactics = sub.add_parser("tactics", help="run the tactical simulator and its baseline controllers")
    tsub = tactics.add_subparsers(dest="tactics_command", required=True)
    tsub.add_parser("list", help="list the scenarios").set_defaults(func=cmd_tactics)
    for verb, helptext in (("run", "play a scenario over several seeds and summarise"),
                           ("episode", "play one seeded episode and print its metrics")):
        tp = tsub.add_parser(verb, help=helptext)
        tp.add_argument("scenario", help="scenario name, or 'all' (run only)")
        tp.add_argument("--controller", choices=["vanilla", "scripted", "learned", "planner", "planner_full",
                                 "learned_plans", "vanilla_plans", "both", "all"],
                        default="scripted", help="'both' = vanilla + scripted, 'all' adds learned")
        tp.add_argument("--params", help="learned-controller parameters (default: the committed file)")
        tp.add_argument("--opponent", choices=["vanilla", "scripted"], default="vanilla",
                        help="who plays the other side (default: the vanilla-like AI)")
        tp.add_argument("--seeds", type=int, default=20)
        tp.add_argument("--first-seed", dest="first_seed", type=int, default=0)
        tp.add_argument("--seed", type=int, default=0, help="the seed for 'episode'")
        tp.add_argument("--json", action="store_true", help="machine-readable output")
        tp.set_defaults(func=cmd_tactics)

    trp = tsub.add_parser("train", help="train the learned controller (behaviour cloning, then ES)")
    trp.add_argument("scenario", nargs="?", default="all", help="one scenario, or 'all' (default)")
    trp.add_argument("--minutes", type=float, default=12.0, help="wall-clock budget (default 12)")
    trp.add_argument("--seed", type=int, default=0)
    trp.add_argument("--out", help="where to write the parameters (default: the committed file)")
    trp.set_defaults(func=cmd_tactics)

    tpp = tsub.add_parser("train-plans", help="train the learned plan chooser (distillation from the "
                          "full-information planner, then ES)")
    tpp.add_argument("--minutes", type=float, default=18.0, help="wall-clock budget (default 18)")
    tpp.add_argument("--seed", type=int, default=0)
    tpp.add_argument("--out", help="where to write the parameters (default: the committed file)")
    tpp.set_defaults(func=cmd_tactics)

    calibrate = sub.add_parser("calibrate", help="record screen coordinates for the input driver"
                                            " (fake game only since the no-input rule, docs/no-input.md)")
    common(calibrate)
    calibrate.add_argument("targets", nargs="*", metavar="TARGET",
                           help="targets to record (default: " + ", ".join(DEFAULT_TARGETS) + ")")
    calibrate.add_argument("--out", metavar="PATH",
                           help=f"where to write (default: <run-dir>/{DEFAULT_FILENAME})")
    calibrate.set_defaults(func=cmd_calibrate)

    return parser


def _safe_output(streams=None) -> None:
    """Never die printing, and print what the chat says: on Windows a redirected or piped stdout
    (Git Bash, a pipe, a file) is cp1252. One Cyrillic word in a model's chat reply killed the
    chat responder mid-game (12-16), and with errors="replace" alone ``hoi4-harness chat``
    printed "Poznań" as "Pozna?" (12-18, #338; the chat file had it right). A stream that is not a
    console is written as UTF-8; a console (UTF-16 under the hood) keeps its own encoding."""
    for stream in streams if streams is not None else (sys.stdout, sys.stderr):
        try:
            console = stream.isatty()
        except (AttributeError, ValueError, OSError):
            console = False
        try:
            if console:
                stream.reconfigure(errors="replace")
            else:
                stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError, OSError):
            pass


#: Subcommands whose own parser reads every word after the name (#864): argparse never hands a
#: leading flag (``soak --help``, ``soak --rig X plan``) to a REMAINDER positional, so these are
#: passed on before the top-level parser sees them.
_PASSTHROUGH = {"soak": cmd_soak, "bench-live": cmd_bench_live}


def main(argv: list[str] | None = None) -> int:
    _safe_output()
    words = list(sys.argv[1:] if argv is None else argv)
    if words and words[0] in _PASSTHROUGH:
        args = argparse.Namespace(command=words[0], rest=words[1:], func=_PASSTHROUGH[words[0]])
    else:
        args = build_parser().parse_args(words)
    try:
        return args.func(args)
    except ControlError as exc:
        print(f"{args.command}: {exc}", file=sys.stderr)
        return 2
    except SkillError as exc:
        print(f"{args.command}: {exc}", file=sys.stderr)
        return 2
    except PlaysetMismatch as exc:
        # A scenario run against the wrong playset is a usage error, not a crash.
        print(f"{args.command}: {exc}", file=sys.stderr)
        return 2
    except RetiredConfigKey as exc:
        # A profile that still names a setting deleted in #586.
        print(f"{args.command}: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
