"""The live checks rehearsal 9 left, as scenarios a rehearsal runs with no agent input (#571).

Each scenario has three steps, run by ``scripts/r10_scenario.py <name> prepare|post|check``:

``prepare``
    copies the start save into the rig's save folder under ``R10_<name>.hoi4`` (text edits only,
    save_prep.py), works out the orders the scenario posts from that save (a state of the loser
    to leave alone, a decision only the loaded mod has) and writes ``<out>/<name>/plan.md`` with
    the launch command, what the person does by hand, the post and check commands, and
    ``orders.json``.
``post``
    marks the LLM country's responder as stopped on purpose (``responder.stop``, responder_watch)
    and prints, or runs with ``--run-posts``, one ``python -m hoi4_harness.memchannel order``
    per order: the mailbox, so nothing is typed or clicked. The responder must be stopped first
    (the probe is then the only writer to the country's mailbox, docs/live-channel.md).
``check``
    grades the session with rehearsal_grade, only the scenario's clauses, plus the scenario's own
    reading of the saves (who owns the state the aims left alone, after the conference).

Nothing here starts the game, sends input or edits a file outside the rig folder given.
"""

from __future__ import annotations

import json
import re
import shlex
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from . import save_prep
from .rehearsal_grade import save_date, state_owners
from .shared_read import text_shared

DLL_DEFAULT = "C:/dev/hoi4-rehearse/dll/llmb_cmd.dll"


@dataclass
class Scenario:
    name: str
    title: str
    llm: str
    #: the person's seat: the save's player tag (read from the save at prepare)
    clauses: tuple[str, ...]
    start: str
    save_hint: str
    hand: tuple[str, ...]
    ends_when: str
    vanilla: bool = True
    historical: bool | None = None
    env: dict[str, str] = field(default_factory=dict)
    orders: Callable[[str, dict], list[dict]] | None = None
    notes: tuple[str, ...] = ()


def _loser_states(loser: str, keep_capital: bool = True) -> Callable[[str, dict], list[dict]]:
    """peace_aims: leave one of the loser's states alone (not its first, which is usually the
    capital region the AI annexes anyway, so a left state that is still the loser's after the
    conference is a visible effect of the order)."""

    def orders(text: str, ctx: dict) -> list[dict]:
        owned = sorted((sid for sid, tag in state_owners(text).items() if tag == loser), key=int)
        if len(owned) < 2:
            raise save_prep.SaveRefused(f"the save gives {loser} {len(owned)} state(s); the scenario "
                                        "needs two (one to leave alone)")
        leave = owned[-1]
        ctx["leave_state"] = leave
        return [{"name": "peace_aims", "arguments": {"leave_states": [leave]}}]

    return orders


def _directive(directive: str, target: str) -> Callable[[str, dict], list[dict]]:
    def orders(text: str, ctx: dict) -> list[dict]:
        return [{"name": "set_ai_directive", "arguments": {"directive": directive, "target": target}}]

    return orders


def decision_ids(folder: Path) -> set[str]:
    """Decision ids defined in ``<folder>/common/decisions/*.txt`` (depth-2 keys of the
    category blocks; ``categories/`` is left out)."""
    out: set[str] = set()
    base = Path(folder) / "common" / "decisions"
    if not base.is_dir():
        return out
    for path in base.glob("*.txt"):
        text = re.sub(r"#[^\n]*", "", path.read_text(encoding="utf-8-sig", errors="replace"))
        depth = 0
        for m in re.finditer(r"([A-Za-z0-9_.]+)\s*=\s*\{|\{|\}", text):
            if m.group(0) == "}":
                depth -= 1
            else:
                if m.group(1) and depth == 1:
                    out.add(m.group(1))
                depth += 1
    return out


def _mod_only_decision(text: str, ctx: dict) -> list[dict]:
    mods = [Path(p) for p in ctx.get("mod_folders") or []]
    game = ctx.get("game_dir")
    vanilla = decision_ids(Path(game)) if game else set()
    found = sorted(set().union(*(decision_ids(m) for m in mods)) - vanilla) if mods else []
    ctx["mod_decisions"] = found[:20]
    if not found:
        raise save_prep.SaveRefused("no decision defined only by the loaded mod was found: give "
                                    "--mod-folder for the Workshop mod and --game-dir for vanilla")
    return [{"name": "press", "arguments": {"item": found[0]}}]


SCENARIOS: dict[str, Scenario] = {
    "peace": Scenario(
        name="peace",
        title="A peace conference the LLM country wins, with aims set mid-war (#440 F, #394 F)",
        llm="ITA", start="1936",
        save_hint="a text save of 1 January 1936 (any seat but ITA and ETH), e.g. GER_1936_01_01_12.hoi4",
        clauses=("#440f", "#440g", "#440e", "#396g", "errlog", "dll"),
        hand=("Nothing in the game: the save loads from the command line and the harness owns the clock.",
              "If the clock does not start by itself, run `hoi4-harness clock resume --run <session>` "
              "then `hoi4-harness clock speed 5 --run <session>` (command DLL, no key)."),
        ends_when="game.log has kind=35 for ITA (ETH usually falls in spring 1936), or 1936-09-01",
        orders=_loser_states("ETH"),
        notes=("ITA's war on ETH is under way at the 1936 start and ETH is alone in it, so its "
               "capitulation ends the whole war and opens a conference (a capitulation inside a "
               "bigger war does not: docs/features/peace.md).",
               "The order leaves one ETH state alone. Pass: after kind=35 that state is not ITA's, "
               "and the save after the post holds llmb_pa_ita=2 on it.")),
    "surrender": Scenario(
        name="surrender", title="Conditional Surrender: the AI's acceptance shows the directive (#394 A)",
        llm="GER", start="1939",
        save_hint="a text save of August 1939 with the person's seat on POL (start a 1939 game as POL by "
                  "hand once and save it)",
        clauses=("errlog", "dll"),
        env={"HOI4_SURRENDER_DIRECTIVES": "1"},
        hand=("Play POL. Once POL has surrender progress, the war is 3 months old and GER's war score "
              "against POL is above 50%, open GER on the diplomacy screen and hover Conditional Surrender.",
              "Screenshot the tooltip. Pass: it lists DR_STRATEGY_ACCEPTANCE ('GER has strategic reasons "
              "to accept') with 100.",
              "The control (target peace_proposalX) needs a second run with the edited mod; see "
              "docs/peace-surrender-live-tests.md test A."),
        ends_when="the tooltip is read, or POL capitulates first (then note the day and repeat from a "
                  "later save)",
        orders=_directive("accept_surrender", "POL"),
        notes=("POL usually falls in about five weeks, before the 3-month rule: the person has to hold. "
               "Test B (the AI offers) needs the person winning a 3-month war and is not scheduled.",)),
    "mods": Scenario(
        name="mods", title="A running game with one Workshop mod, llm_bridge last (#435)",
        llm="GER", start="1939", vanilla=False,
        save_hint="a text save made with the mod enabled (a vanilla save may not load under a mod that "
                  "changes the map): enable the mod in the launcher, start a game by hand, save",
        clauses=("#435", "errlog", "dll"),
        hand=("Before: enable exactly one Workshop mod in the rig's launcher playset (the person's own "
              "action), and nothing else.",
              "Then nothing in the game: the save loads from the command line."),
        ends_when="the press order's ack (ok=1 or ok=2) is in memchannel.jsonl, and 30 game days pass",
        orders=_mod_only_decision,
        notes=("prepare reads the rig's dlc_load.json for the mod and picks a decision only that mod "
               "defines; the order presses it. Pass for #435: the ack names the order's op (ok=1 taken, "
               "or ok=2 refused by its guard: either way the mod-only item reached the game).",)),
}


def launch_args(sc: Scenario, *, me: str, save_name: str, rig: Path, dll: str) -> list[str]:
    args = ["hoi4-harness", "play-ai", "--me", me, "--ai", sc.llm, "--new", "--start", sc.start,
            "--clock", "harness", "--command-dll", dll, "--continue-save", save_name,
            "--user-dir", str(Path(rig) / "user"), "--hook-docs",
            # named, not play-ai's default (commander,micro=ai): the scenarios ran with commander
            "--control", "commander"]
    if sc.vanilla:
        args.append("--vanilla")
    return args


def session_folder(rig: Path, me: str, llm: str) -> Path:
    return Path(rig) / "user" / "harness-runs" / f"play-{me.lower()}-vs-{llm.lower()}"


def post_commands(orders: list[dict], *, session: Path, rig: Path, tag: str) -> list[list[str]]:
    """One memchannel order stage per order (docs/live-channel.md). ``--pid`` comes from the
    session's pids.json at post time."""
    out = []
    user = Path(rig) / "user"
    for order in orders:
        out.append(["python", "-m", "hoi4_harness.memchannel", "order",
                    "--pid", "<game pid from pids.json>",
                    "--pids", str(session / "pids.json"),
                    "--save", str(user / "save games" / "autosave.hoi4"),
                    "--log", str(user / "logs" / "game.log"), "--mod", str(user / "mod" / "llm_bridge"),
                    "--run", str(session / tag.lower() / "r10-posts"), "--tag", tag,
                    "--order", json.dumps(order)])
    return out


def _cmd(args: list[str]) -> str:
    return " ".join(shlex.quote(a) for a in args)


def prepare(name: str, *, save: Path, rig: Path, out: Path, dll: str = DLL_DEFAULT,
            game_dir: Path | None = None, mod_folders: list[Path] | None = None,
            seed: int | None = None) -> dict:
    sc = SCENARIOS[name]
    text = save_prep.read_text_save(save)
    head = save_prep.header(text[:save_prep.HEAD_SCAN])
    me = head.get("player") or "HAI"
    if me == sc.llm:
        raise save_prep.SaveRefused(f"the save's player is {me}, the scenario's LLM country: the player "
                                    "seat is never run by the AI; use a save with another seat")
    ctx: dict = {"game_dir": game_dir, "mod_folders": mod_folders or []}
    orders = sc.orders(text, ctx) if sc.orders else []
    save_name = f"R10_{name}.hoi4"
    target = Path(rig) / "user" / "save games" / save_name
    save_prep.prepare(save, target, historical=sc.historical, seed=seed)
    folder = Path(out) / name
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "orders.json").write_text(json.dumps(orders, indent=2), encoding="utf-8")
    session = session_folder(rig, me, sc.llm)
    launch = launch_args(sc, me=me, save_name=save_name, rig=rig, dll=dll)
    env = " ".join(f"{k}={v}" for k, v in sc.env.items())
    posts = post_commands(orders, session=session, rig=rig, tag=sc.llm)
    check = ["python", "scripts/r10_scenario.py", name, "check", "--rig", str(rig), "--out", str(out)]
    lines = [f"# Rehearsal 10 scenario: {sc.title}", "",
             f"Start save: `{target}` (from {Path(save).name}, dated {save_date(target)}, seat {me}).", "",
             "## Launch", "", "```", (env + " " if env else "") + _cmd(launch), "```", "",
             "## By hand (the person; no agent sends input)", ""]
    lines += [f"- {h}" for h in sc.hand]
    lines += ["", "## Orders, posted through the mailbox once the channel is ready", "",
              f"First mark the responder stopped on purpose and stop it: `python scripts/r10_scenario.py "
              f"{name} post --rig {rig} --out {out}` writes `{session / sc.llm.lower() / 'responder.stop'}` "
              "and prints these (with the pid filled in); `--run-posts` runs them.", "", "```"]
    lines += [_cmd(p) for p in posts] or ["(none)"]
    lines += ["```", "", "## Ends when", "", sc.ends_when, "", "## Check", "", "```", _cmd(check), "```",
              "", "Clauses: " + ", ".join(sc.clauses), ""]
    lines += [f"- {n}" for n in sc.notes]
    if ctx.get("leave_state"):
        lines += ["", f"State left alone: {ctx['leave_state']}."]
    if ctx.get("mod_decisions"):
        lines += ["", "Mod-only decisions found: " + ", ".join(ctx["mod_decisions"])]
    (folder / "plan.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    state = {"name": name, "me": me, "llm": sc.llm, "save": str(target), "session": str(session),
             "dll": str(dll),
             "orders": orders, "leave_state": ctx.get("leave_state"), "launch": launch, "env": sc.env}
    (folder / "scenario.json").write_text(json.dumps(state, indent=2), encoding="utf-8")
    return state


def mark_stopped(session: Path, tag: str) -> Path:
    from .responder_watch import STOP_FILE

    path = Path(session) / tag.lower() / STOP_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("stopped on purpose by r10_scenario post\n", encoding="utf-8")
    return path


def journal_post(journal: Path, *, tag: str, order: dict, rc: int, report: dict) -> None:
    """One row per mailbox post in the shape the grader reads beside deliver.jsonl
    (rehearsal_grade.POSTS_LOG): the order, live, and ok when the order stage passed."""
    journal.parent.mkdir(parents=True, exist_ok=True)
    # The stage's "passed" also wants a click marker line, which not every leaf logs; the ack's own
    # ok is what says the game ran the order (1 taken, 2 refused by its guard: it still arrived).
    m = re.search(r"\bAck\(.*?\bok=(\d+)", str(report.get("result") or ""))
    ack_ok = int(m[1]) if m else None
    row = {"ts": time.time(), "tag": tag, "order": order, "channel": "live",
           "ok": ack_ok in (1, 2), "ack_ok": ack_ok, "passed": bool(report.get("passed")),
           "pending": False, "rc": rc,
           "result": report.get("result") or report.get("reason"), "source": "r10_scenario post"}
    with journal.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(row) + "\n")


def game_pid(session: Path) -> int | None:
    try:
        rows = json.loads((Path(session) / "pids.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    rows = rows if isinstance(rows, list) else rows.get("games") or []
    rows = [r for r in rows if isinstance(r, dict) and isinstance(r.get("pid"), int)]
    alive = [r for r in rows if str(r.get("status", "")).lower() not in ("gone", "exited", "dead")]
    return (alive or rows)[-1]["pid"] if rows else None


def scenario_check(state: dict, saves: list[Path]) -> list[str]:
    """The scenario's own reading of the saves. Peace: in each save, the left-alone state's owner
    and whether the aims reached it (``llmb_pa_<tag>=2`` on that state). FAIL when the LLM country
    owns the state it was told to leave; ``not-exercised`` lines when there is nothing to read."""
    leave = state.get("leave_state")
    if not leave:
        return []
    if not saves:
        return [f"not-exercised: no --saves given to read state {leave}"]
    from .peace import saved_aims

    out = []
    tag = state["llm"]
    for save in saves:
        text = text_shared(Path(save))           # a save: never in the game's way (#1554)
        owner = state_owners(text).get(str(leave))
        aim = saved_aims(text, tag)["states"].get(str(leave))
        where = f"{Path(save).name} ({save_date(save)})"
        if owner is None:
            out.append(f"not-exercised: {where}: state {leave} not found in the save")
        elif owner == tag:
            out.append(f"FAIL: {where}: state {leave}, left alone in the aims, is owned by {tag}")
        else:
            got = "is leave (2)" if str(aim) == "2" else f"= {aim} (the post has not reached this save)"
            out.append(f"ok: {where}: state {leave} owned by {owner}; {tag}'s aim on it {got}")
    return out
