"""One LLM country in a running game: chat, plan jobs and wakes (Track 3, the integrator).

``hoi4-harness baked --chat`` runs one ``Responder`` per AI country (play_session starts one
process per tag, scripts/overnight.py ``stack`` does the same in the rig). It ties the tracks
together:

* **Chat** (Track 2 + 4): a persistent ``ClaudeSession`` (haiku) per country, ``cwd`` the
  country's world tree (world_file.TREE_ROOT), answering with CHAT_SCHEMA, with the chat tools
  (ToolHost toolset ``chat`` over MCP). Only direct and faction lines wake it
  (``ChatChannel.wakes`` + chat_policy); the prompt names the real sender. The typing indicator is
  set while it drafts; nothing else is sent while it does (#338: no holding line). Replies go
  through ``ChatChannel.send_many`` with the policy and chat_voice (no harness words, no repeats,
  a chat line's length); a refusal comes back to the model in the same loop (one retry), and
  later ones in the next prompt.
* **A bounded reply** (#338): a line from the person is answered within REPLY_BOUND_S. The chat
  session is kept started (``warm``: a month rebuild used to leave it cold, and the CLI took 24 to
  30 s to open with its MCP server against a 25 s deadline, so on 12-18 every chat turn timed out
  and the answer came from a plan job queued behind others, 2 to 12 minutes later). When the
  chat turn runs out of time, errs, or sends the person nothing, a ``quick`` session (no tools,
  no MCP, started with the responder) answers from the prompt alone within QUICK_DEADLINE_S. A
  plan job never answers for the chat turn: it writes to the person only when the person asked
  for it and has not written since its prompt was built, and its lines are marked as the
  country's own, so chat_policy never takes one for the reply (#363).
* **Its own thread** (#361): in a game (``start_chat``) the chat turn runs on ``chat-<TAG>``, not
  in ``tick()``. At speed 5 a tick took 40 to 200 s (a tree pass after each autosave, a plan
  commit waiting on the plan lock, session rebuilds), and the reply waited for it: on 12-18 seven
  of twelve replies took over 60 s with turns of 5 to 26 s. The bound counts from the person's
  line, not from the turn's start, and what the chat turn staged is applied after the reply, off
  the chat thread. The chat and quick sessions are rebuilt for a new game month at most every
  REBUILD_MIN_S, never while a person's line waits.
* **Plan jobs**: ``wants_plan_change`` (or a slow answer, or a wake) queues a background job, one
  at a time with the reasons coalesced: a ``ClaudeSession`` (sonnet) with the plan tools
  (toolset ``plan``) and PLAN_SCHEMA. What it staged is delivered (below) and installed; its
  follow-up line to whoever asked says what really happened, from the tool results.
* **Wakes**: the world tree's alerts (Track 1) and the line detectors of Tracks 8/9 (navy, air,
  spy, DLC) at severity >= 2, debounced, and new ``evt``/``ctl`` lines touching this country,
  the other players or its faction, wake the plan job. The model is told what changed
  (``changes_since``) and may act, speak or ignore it.
* **Speaking first** (#323): a turn to speak first on its own session (haiku, in the background,
  SPEAK_DEADLINE_S) on a key event or the regular diplomacy check, scheduled and budgeted by
  ``initiative.Initiative``. Lines a country starts (from that turn, a plan job, or a reply turn
  to a third party) go through the initiative's message budget and then chat_policy, the same
  path as a reply; a line to the other LLM country wakes it like any direct line.
* **Delivery** (Track 5): an always-rule staged by either job goes through ``baked.Delivery``:
  the live channel when ``--live-channel`` is set and the channel is ready, otherwise the plan
  for the next launch (logged, and the result text says which).

Nothing here launches the game, and nothing touches the playset: the mod dir and the harness
home are the rig's (``-userdir`` and HOI4_HARNESS_HOME).
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import threading
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from . import alerts as alerts_mod
from . import (
    baked,
    chat_facts,
    control_profile,
    goal_review,
    llm_status,
    manpower_words,
    pace,
    person_requests,
    plan_commit,
    plan_readback,
    playset_countries,
    playset_text,
    prelook,
    reflexes,
    rules_diff,
    surrender,
    tools,
    urgent_lane,
    war_ledger,
    world_news,
)
from .agent.prompts import LATITUDE
from .chat import FACTION, AlertFeed, Factions, Typing, log_date, log_hour
from .chat_voice import (
    PLAYER_MAX_CHARS,
    tidy,
)
from .frontreport import HISTORY_FILE as FRONT_HISTORY_FILE
from .initiative import (
    KEY_ALERT_KINDS,
    KEY_MAX_AGE_DAYS,
    NOTE_MAX_AGE_DAYS,
    QUIET_DEFAULT_DAYS,
    QUIET_LIFT,
    QUIET_MIN_WALL_S,
    Initiative,
    about_person,
    asked_quiet,
    asked_wall_s,
    fresh,
    game_day,
    important,
    key_events_dated,
)
from .initiative import talk as talk_preset
from .situation import brief_block, read_brief
from .world_file import NO_PICTURE, poll_tree

#: The chat role's one line on ``quiet_days`` (initiative.set_quiet).
QUIET_HINT = (" If the person asks you to be quiet or to stop talking, set quiet_days (1 to 60 game "
              f"days) and you will not speak first until then, and for at least "
              f"{int(QUIET_MIN_WALL_S // 60)} real minutes unless they write to you again first; "
              "you still answer when written to. Set quiet_days 0 when they say you may talk again.")

#: The quick session's answer shape gets the field too (rehearsal 6: it had none).
QUICK_QUIET_FIELD = ", \"quiet_days\": <0-60, only if they asked for quiet or lifted it>"
QUICK_QUIET = " In your JSON answer that is the quiet_days field; leave it out otherwise."

#: The same swallowed failure this many times and the responder warns once and only counts it
#: from then on, in FAILURES_FILE in its run folder (#1199).
REPEAT_WARN = 3
FAILURES_FILE = "failures.json"
#: A chat answer is due in this many seconds (the person is waiting). Past it the quick session
#: answers (QUICK_DEADLINE_S). Nothing is sent while the model drafts: the typing indicator is
#: what a person sees from another player who is typing (#338).
CHAT_DEADLINE_S = 30.0
#: The quick session's deadline: no tools, the answer from the prompt alone (3 to 8 s measured).
QUICK_DEADLINE_S = 20.0
#: The stated bound on a reply to the person: the chat turn, its interrupt grace (3 s), the
#: quick turn and one tick. scripts/chat_smoke.py and the replay test measure against it.
REPLY_BOUND_S = 60.0
#: The chat thread looks for new lines this often (#361).
CHAT_POLL_S = 0.3
#: Every session (chat, quick, speak and plan) is rebuilt for a new game month at most this
#: often (wall seconds), the chat and quick ones never while a person's line waits or within
#: PERSON_QUIET_S of one (#361). At speed 5 a game month is a real minute: rehearsal 8 rebuilt
#: the plan and speak sessions every month and the chat ones every 10 minutes, and most of the
#: person's lines met a process that had just started. The date is in every prompt, so a new
#: month needs no new process; a long context still rebuilds one (ClaudeSession.max_context_tokens).
REBUILD_MIN_S = 1800.0
#: The longest a line from the person waits for a model answer before the harness answers it
#: (#423): a slow turn on a loaded PC is waited for, not cut at REPLY_BOUND_S and replaced
#: with "not sure". Past REPLY_BOUND_S the person is told once that the answer is coming.
PATIENT_CAP_S = 90.0
#: The world tree's last build may trail the game's date by this many game days before the
#: prompt opens with a banner saying its files are stale (#482).
TREE_LAG_DAYS = 30
#: The harness's own lines (the model did not answer) are marked as the harness's status, not
#: the country speaking (#488: no persona; the harness gives facts, plainly).
HARNESS_MARK = "[harness status]"
#: The line that tells the person, once per wait, that the answer is coming (#423).
THINKING_LINE = HARNESS_MARK + " the model is still working on an answer."
#: How long the chat and quick sessions get to answer an interrupt before the process is
#: killed (ClaudeSession.interrupt_grace_s). A kill leaves the next turn a cold process: on a
#: loaded PC the default 3 s killed the chat and quick processes at almost every timeout.
CHAT_INTERRUPT_GRACE_S = 10.0
PERSON_QUIET_S = 30.0
#: A bare reaction ("?", "lol", "ok wow"): it answers the country's own last line, and the
#: model should clarify or react, not give a status update (#363: "?" got one on 12-18).
_SHORT_REACTION = re.compile(
    r"^\W*(?:(?:lol|lmao|lmfao|haha\w*|ok(?:ay)?|k|what|huh|wdym|wym|why|really|so|and|hm+|wow|"
    r"nice|sure|yeah|yep|yes|no|nah|cool|damn|wait|bruh|rip|oh|ah|ikr|fr|true|same|seriously|"
    r"meaning|explain)\W*){0,3}$", re.I)
#: A chat turn that got no answer at all (the CLI down) leaves the lines unread and tries again
#: after this many seconds, at most REPLY_TRIES times, then logs that it gave up.
RETRY_S = 20.0
REPLY_TRIES = 3
#: After this many tries in a row that sent the person nothing, each owed line gets an honest
#: short answer from the harness instead of another wait (rehearsal 7).
HONEST_AFTER = 2
HONEST = HARNESS_MARK + " no model answer in time. no harness facts on {what}."
#: The honest answer to a line whose facts the previous honest line already gave (#482).
HONEST_SAME = HARNESS_MARK + " no change since the previous status line."
HONEST_PLAIN = HARNESS_MARK + " no model answer in time."
#: The harness's line when the model's answer to the person was dropped because nothing the game
#: showed backs what it said (the fact guard): the claim is not repeated, not even as a rumour.
HONEST_UNSURE = HARNESS_MARK + " not sure right now."
#: A line that asks about the war or the front without naming a country (#423).
_WAR_ASK = re.compile(r"\b(?:war|front|fighting|offensive|push|line|campaign|how'?s it going)\b", re.I)
#: Names for the war facts line when neither the person's words nor the game's names give one.
_WAR_NAMES = {"SOV": "the soviets", "ENG": "britain", "USA": "the us", "FRA": "france", "ITA": "italy",
              "JAP": "japan", "GER": "germany", "CHI": "china", "POL": "poland"}
#: The least time a late line to the person gives the quick session (#361): a little past the
#: bound beats no answer.
QUICK_MIN_S = 10.0
#: The quick session's line that repeats a phrase goes back to it only with this many seconds
#: of its deadline left; with less, the repeating sentence is dropped (#350).
QUICK_FIX_S = 8.0
#: A chat turn's model calls: a file or two, and the structured answer (a call of its own). At 6
#: a turn that opened three files ended in error_max_turns with no answer (12-18 smoke, #338).
CHAT_MAX_TURNS = 8
#: A turn to speak first has nobody waiting and reads more (the news, a file or three): at 8 the
#: 12-18 smoke's speak turn ended in error_max_turns with nothing said.
SPEAK_MAX_TURNS = 14
#: A plan job's deadline: it reads the tree and checks orders, which takes minutes.
PLAN_DEADLINE_S = 600.0
PLAN_MAX_TURNS = 40
#: The same alert (kind and subject) wakes the model at most once in this many real seconds.
DEBOUNCE_SECONDS = 600.0
#: Debounced alert texts kept for the next plan job's reasons.
HELD_BACK_KEPT = 20
#: The chat lines a prompt carries (newest last).
HISTORY_LINES = 20
#: How many distinct lines of what earlier prompts showed a chat line may still lean on: a world
#: event the session saw stays true after it ages out of Lately elsewhere (WORLD_KEPT).
FACTS_SEEN_KEPT = 2000
#: News lines kept for the next speak turn, and key events waiting for one.
NOTES_KEPT = 200
KEY_KEPT = 10
#: A turn to speak first has nobody waiting on it: it runs in the background, on its own
#: session, with a longer deadline. On the 25 s reply deadline 14 speak turns of the 12-17 run
#: timed out while the model read its folder, and the 8 that finished said nothing (#323).
SPEAK_DEADLINE_S = 120.0
#: With a perception fast path (perception.py) the world tree's log pass (about 0.2 s of CPU) runs at
#: most this often; the wakes do not wait for it.
TREE_MIN_S = 1.0
#: And it starts no sooner after the last pass began than this many times what that pass took
#: (#1173). Beside a running game a pass took two seconds, not 0.2, and one for every game day
#: was 29 to 38 % of each responder's time in the V1-B soak. Never later than TREE_MAX_S: the
#: pages are at most that far behind the log, plus a pass.
TREE_SHARE = 4.0
TREE_MAX_S = 10.0
#: The longest a prompt waits for the tree pass of lines that are held back when it is built
#: (``Responder._tree_settle``) before it reads the pages as they are.
TREE_WAIT_S = 3.0
#: The longest the tick waits for the tree pass it has started (#1526). A pass of log lines takes
#: a fraction of a second and the tick has its alerts in the same turn, as it always had. One
#: that takes longer (a new save's sections and every alert detector: seconds alone, and minutes
#: beside the responder's other threads in the war run's repeat, where a stop waited 8.5 minutes
#: for one) goes on in its own thread: the tick's other work does not wait for it, and its
#: alerts come with the tick that the end of the pass brings on.
TREE_TICK_S = 1.0
#: A tree pass that has been on its way this long is said in the log, and again each time this
#: long has passed (#1526): the tick goes on without it, so nothing else would show that the
#: tree's pages are that old until the pass ends, or that it never does.
TREE_LONG_S = 60.0
#: The same for a build whose alerts are not out yet (#1642, world_file.WorldFile.alerts_behind).
ALERTS_LONG_S = 60.0
#: Seconds between two lines of what the heavy turns did (#1553), while any was taken.
TURNS_SAID_S = 60.0
#: Seconds between two ticks of ``baked --chat`` (it was a fixed 2 s sleep; an urgent wake runs
#: the next one at once). The chat lines and the tree's pages are this fresh.
TICK_S = 1.0
#: Seconds between two beats of the leases' own thread (#1458, ``Responder.start_leases``). A
#: keeper posts only when its own interval has passed or its list changed, so this is how late a
#: renewal or a new claim can be, whatever the tick is doing.
LEASE_BEAT_S = 10.0
#: #1502 W1b: how often the raidsweep thread looks at the game's date; it reads the game only when
#: the day has changed (the fastest speed runs a day in about 2.7 s: cmd_layouts.json, speed)
RAID_SWEEP_S = 1.0
#: The longest ``close()`` waits for a list on its way before it gives the units back.
RELEASE_WAIT_S = 2.0
#: The tick and the leases' thread both start the renewals: one of them at a time looks and starts.
_LEASE_START = threading.Lock()
#: The reasons one queued plan job keeps; later ones are counted, and the situation lists them all.
MAX_REASONS = 12
#: ``<run_dir>/timeline.jsonl``: wall-clock marks of the reaction loop (alerts, wake, plan turn
#: start, decision, applied, probe acks), read by scripts/live_check.py's speed test.
TIMELINE_FILE = "timeline.jsonl"
#: The timeline rows that also carry ``hour``, game.log's newest stamp when the row is written
#: (#481). ``date`` is the last tick's, which at speed 5 is days behind: in rehearsal 9 it made
#: plan_start and decided differ in 12 of 19 cycles of a game that stood still between them.
HOUR_MARKS = frozenset({"wake", "clock_hold", "plan_start", "decided", "applied"})


def _hour_day(hour) -> str | None:
    """"1939.09.09.19" as the date "1939-09-09"; None for anything else."""
    parts = str(hour or "").split(".")
    if len(parts) < 3 or not all(p.isdigit() for p in parts[:3]):
        return None
    return f"{int(parts[0]):04d}-{int(parts[1]):02d}-{int(parts[2]):02d}"
#: How long a held plan job waits for game.log to stand still before it reads the hold's hour.
HOLD_HOUR_WAIT_S, HOLD_HOUR_STILL_S = 0.6, 0.15
#: ``<run_dir>/probe-ops.jsonl``: harmless ops (``echo``) the rig asks this responder to post
#: through its live channel, one JSON object per line with an ``id``; answered in the timeline.
PROBE_OPS_FILE = "probe-ops.jsonl"
#: The rig's way to state a front intent in a running session without a model (#540, the
#: pairing check of docs/front-intent.md): one JSON object a line, ``{"id": ..., "front_intent":
#: {<the tool's arguments>}}``. Each row is given to the front desk once, as a tool call would
#: be, and its answer is a row of FRONT_PROBE_OUT. Read only where the desk exists (the live
#: channel is on); how far it was read is kept in FRONT_PROBE_SEEN, so a restart replays nothing.
FRONT_PROBE_FILE = "front-intent-probe.jsonl"
FRONT_PROBE_OUT = "front-intent-probe.out.jsonl"
FRONT_PROBE_SEEN = "front-intent-probe.seen"
#: The rig's way to give this country any one order without a model (#1222): one JSON object a line,
#: ``{"id": ..., "order": {"name": ..., "arguments": {...}}}``, delivered as the LLM's own order is
#: (the desk's route for a decision kind, else the delivery's), its answer a row of
#: ORDER_PROBE_OUT. Read only with ORDER_PROBE_ENV=1, which only a rig run sets; how far it was
#: read is kept in ORDER_PROBE_SEEN.
ORDER_PROBE_ENV = "HOI4_RIG_ORDERS"
ORDER_PROBE_FILE = "order-probe.jsonl"
ORDER_PROBE_OUT = "order-probe.out.jsonl"
ORDER_PROBE_SEEN = "order-probe.seen"
#: The orders the decision desk's own routes carry (decisions.py's table): name -> kind.
DESK_ORDERS = {"pick_focus": "focus", "answer_events": "events", "diplomacy_steer": "diplomacy",
               "production_target": "production", "prefer_prototype_option": "prototypes"}
#: The only ops a probe may ask for: they change nothing in the game.
PROBE_OPS = ("echo", "noop")
#: What the chat is, as a fact (#467: no persona, no tone; it was VOICE, #333/#338). Whether it
#: writes, to whom, what about and how is the model's own call.
CHAT_TEXT = (
    "Chat: you can write {whom}, to your faction or to everyone, whenever you like; whether you "
    "write, what you say and whether you keep your word is up to you.")

_EVT = re.compile(r"LLMB\|v\d+\|evt\|tag=(?P<a>[A-Z0-9]{3})\|other=(?P<b>[A-Z0-9]{3})\|kind=(?P<k>\d+)")
_CTL = re.compile(r"LLMB\|v\d+\|ctl\|state=(?P<state>\d+)\|to=(?P<to>[A-Z0-9]{3})\|from=(?P<frm>[A-Z0-9]{3})"
                  r"(?:\|owner=(?P<owner>[A-Z0-9]{3}))?")
#: evt kinds that are a war or a relations change (baked._WAR_KINDS): a speak-first turn too.
_RELATION_KINDS = frozenset({"1", "2", "21", "23", "24", "25"})


#: How a plan job's reason starts when it is news from the game (fast_wake, tick).
GAME_NEWS = "something happened in the game: "
#: What a planning turn is told of its line to the person that was held back (#1479).
HELD_LINE = "the person did not get what you wrote to them: "
#: The environment variable play-ai's ``--plan-gather`` sets for its responders.
GATHER_ENV = "HOI4_PLAN_GATHER_S"
#: The gather under a paced hold (``--clock-hold urgent``) when nothing sets one (#647 d).
PACED_GATHER_S = 30.0
#: The same for the gather while the country is at war (``--plan-gather-war``, #768), and the
#: share of the gather it is when nothing sets it.
GATHER_WAR_ENV = "HOI4_PLAN_GATHER_WAR_S"
GATHER_WAR_SHARE = 1 / 3
#: How often a gathering job is looked at again (it may have turned urgent).
GATHER_POLL_S = 0.2
#: A planning turn that has not reached its model call this long after it started writes one
#: ``plan_stall`` row saying where its thread stands (#759).
PLAN_STALL_S = 20.0


def _where(thread_id: int | None, depth: int = 8) -> list[str]:
    """The innermost frames of a thread, ``file:line function``, innermost last ([] if gone)."""
    import sys
    import traceback

    frame = sys._current_frames().get(thread_id) if thread_id is not None else None
    if frame is None:
        return []
    return [f"{Path(f.filename).name}:{f.lineno} {f.name}" for f in traceback.extract_stack(frame)[-depth:]]


def _can_wait(job) -> bool:
    """Is a queued plan job only news that can wait (#652): game news, none of it urgent, nobody
    to answer, no goal review due."""
    return bool(job.reasons and not job.reply_to and not job.reviews and not _urgent(job.alerts)
                and not reflexes.answered(job.alerts)      # a reflex fired: the world changed (#760)
                and all(str(r).startswith(GAME_NEWS) for r in job.reasons))


def gather_from_env(environ=None, name: str = GATHER_ENV) -> float | None:
    """``HOI4_PLAN_GATHER_S`` in seconds (0.0 when unset or not a number in range); for
    ``GATHER_WAR_ENV`` None when unset: the war-time gather is then a share of the other."""
    raw = (os.environ if environ is None else environ).get(name, "")
    unset = None if name == GATHER_WAR_ENV else 0.0
    try:
        value = float(raw) if str(raw).strip() else None
    except (TypeError, ValueError):
        return unset
    return value if value is not None and 0.0 <= value <= 3600.0 else unset


def _urgent(alerts) -> bool:
    """Did an urgent alert (severity 3) wake this: what a paced clock hold holds for (#647)."""
    return any(getattr(a, "severity", 0) >= alerts_mod.URGENT for a in alerts or ())


class _TreePass:
    """One tree pass on its way (#1526): the lines it took, and how it ended."""

    __slots__ = ("batch", "wanted", "asked", "began", "done", "found", "error", "left", "thread",
                 "said")

    def __init__(self, batch: list[str], wanted: bool, asked: int, began: float):
        self.batch, self.wanted, self.asked, self.began = batch, wanted, asked, began
        self.said = began                   # when the log last said it is still on its way
        self.done = threading.Event()
        self.found: list = []
        self.error: BaseException | None = None
        self.left = False                   # whoever started it has gone on without it
        self.thread: threading.Thread | None = None


def _build_parts(last, count) -> str:
    """The end of the tree's build line (#1173): what each part of the build took, and the log
    passes since the last line (``count``: passes, their seconds, ticks whose pass was held
    back, passes that were asked for), which it starts again."""
    seconds = getattr(last, "seconds", None) or {}
    out = ""
    if seconds:
        out = ": " + ", ".join(f"{name} {took:.1f} s" for name, took in seconds.items())
    if count and (count[0] or count[2]):
        out += (f"; since the last line {count[0]} log passes in {count[1]:.1f} s, "
                f"{count[2]} ticks held back, {count[3]} asked for")
        count[:] = [0, 0.0, 0, 0]
    return out


def _pass_parts(sight) -> str:
    """The end of the save line (#1173): the wait for the save turn, the parts of the watch's
    pass, the parts of its listeners' share (the tree, the views) and what the save worker's
    child took for the save's two parses. '' for a watch that keeps no parts."""
    watch = getattr(sight, "watch", None)
    parts = getattr(watch, "last_parts", None) or {}
    if not parts:
        return ""
    bits = []
    taken = getattr(watch, "pass_turn", None)   # this pass's own turn (not the watch's last ask)
    if taken is not None:
        bits.append(f"turn {taken.waited:.1f} s ({taken.how})")
    built = getattr(sight, "save_parts", None) or {}
    for name, took in parts.items():
        bit = f"{name} {took:.1f} s"
        if name == "listeners" and built:
            bit += " (" + ", ".join(f"{part} {s:.1f} s" for part, s in built.items()) + ")"
        bits.append(bit)
    out = ": " + ", ".join(bits)
    try:
        from . import save_worker

        stats = save_worker.stats()
        rows = [f"{kind} {row['child']:.1f} s (cpu {row['child_cpu']:.1f} s)"
                for kind, row in (stats.get("last") or {}).items()
                if isinstance(row.get("child"), float) and isinstance(row.get("child_cpu"), float)]
        if rows:
            out += "; save worker: " + ", ".join(rows)
            if stats.get("low"):
                out += f", below normal priority, {stats.get('hurried', 0)} answers lifted to normal"
    except Exception:  # noqa: BLE001 - the line stands without the worker's books
        pass
    return out


@dataclass
class Job:
    """What the plan job is asked to do: the reasons (coalesced) and who to tell after."""

    reasons: list[str] = field(default_factory=list)
    reply_to: list[str] = field(default_factory=list)
    alerts: list = field(default_factory=list)
    #: Reasons past MAX_REASONS, counted (the situation in the prompt lists what they were about).
    more: int = 0
    #: Goal reviews the model scheduled that came due (goal_review, #510).
    reviews: list = field(default_factory=list)
    #: Wall seconds the job waited for more news before its turn (``plan_gather_s``, #652).
    gathered_s: float = 0.0


@dataclass
class TurnResult:
    sent: list = field(default_factory=list)
    refused: list = field(default_factory=list)
    applied: list[str] = field(default_factory=list)
    timed_out: bool = False
    error: str = ""
    queued_plan: bool = False
    #: A speak turn's lines held back because the person is owed an answer (rehearsal 7).
    held: bool = False


#: #371: on 12-18 GER told the person Britain had not joined, Poland was still being mopped up and
#: France was "getting crushed", none of it in its prompt: it filled the gaps from history.
UNSEEN_FACTS_RULE = (
    "State as a fact of this game only what the State of the war, the news, the situation, your "
    "folder or the chat shows. What you know from history is not this game: wars, alliances and "
    "surrenders go differently here. If it is not shown, say you don't know or you'd have to "
    "check; don't pass it on as something you heard. What "
    "you said earlier in the chat may be out of date: check it against the State of the war "
    "before you repeat it. What other countries did to each other (annexations, pacts, wars "
    "between them, faction joins, new governments) you know only from the State of the war (its "
    "Wars between other countries and Lately elsewhere lines) and the World news section, which "
    "every prompt carries; if it is neither there nor counted in its '+N more' line, say you "
    "haven't heard (a counted item you did see: say you'd have to check). A line that states such a "
    "thing with nothing shown behind it comes back to you once.")

#: What a deal can mean in this game (audit features gap 5a). Rehearsal play: the person as POL
#: bargains first ("danzig for no war", later "white peace?"), and nothing told the chat model what
#: the game can carry out, so it could promise a negotiated peace HOI4 does not have.
DEALS = (
    "Deals: what the game can carry out. No war, or not yet: "
    "you hold off with an avoid-war or befriend directive on them (it needs a planning turn, and "
    "you can drop it later). Military access or docking rights: one side asks, the other accepts. "
    "Help: volunteers or lend-lease. What the game cannot do: there is no negotiated or white "
    "peace, and no border or state changes hands by agreement; a war ends only when one side "
    "capitulates and a peace conference splits what it held (or by a Conditional Surrender, "
    "below), so a state cannot be traded. A deal you mean to keep needs a planning turn "
    "(wants_plan_change), or it never happens.")

#: The plan summary is what the country means to do, not what has happened (audit chat-accuracy
#: gap 5): the first speak turn of rehearsal 3 had only the summary and said "france down".
SUMMARY_LABEL = ("Your plan's summary (what you intend; none of it has happened unless the State of "
                 "the war says so)")


def _drop_section(text: str, title: str) -> str:
    """``text`` without the markdown section whose heading starts with ``title`` (up to the next
    heading)."""
    out, skipping = [], False
    for line in text.splitlines():
        if line.startswith("#"):
            skipping = line.startswith(title)
        if not skipping:
            out.append(line)
    return "\n".join(out) + ("\n" if text.endswith("\n") else "")


def _today_line(date: str | None) -> str:
    """The game date for a chat prompt (#350). On 12-18 GER said "been going for weeks" about a
    war days old: every chat line carries its date, so the model can count from them."""
    if not date:
        return "The game date is unknown."
    return (f"Today in the game is {date}. Each chat line starts with the date it was sent: "
            "count from those dates when you say how long ago something was.")


def _old_news_line(date: str | None) -> str:
    """#362: the speak prompt's reasons and news carry their dates; on 12-18 April's mass
    declarations reached an October prompt undated and the model called them current."""
    if not date:
        return ""
    return (f" Each reason and news line below starts with its game date. Today is {date}: "
            "anything dated weeks before today is old news; mention it only as old news, or not "
            "at all.")


def _campaign_key(run_dir: Path) -> str | None:
    """Which campaign a run dir belongs to (#362): the play session's ``session.json`` beside
    it (``started`` and ``backup``). None when there is none (a rig run): no check."""
    path = Path(run_dir).parent / "session.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or not data.get("started"):
        return None
    return f"{data.get('started')}|{data.get('backup') or ''}"


class _Staged:
    """What a chat turn staged, cut loose from its ToolHost so the host can take the next turn
    while ``apply`` runs on the commit thread (#361). ``changes``/``refused``: taken already."""

    def __init__(self, host, changes: dict | None = None, refused: list[str] | None = None):
        self._changes = host.changes() if changes is None else changes
        self.refused = list(host.refused if refused is None else refused)

    def changes(self) -> dict:
        return self._changes


class _Late(Exception):
    """The person's line waited too long for the chat session: straight to the quick one."""


def _is_tag(party: str) -> bool:
    return bool(re.fullmatch(r"[A-Z][A-Z0-9]{2}", party or ""))


#: The views only the world tree knows (world_file.WorldFile.lookup).
TREE_VIEWS = frozenset({"file", "section", "page", "find", "index", "changes", "events"})
_NO_TREE_YET = ("the world tree is not built yet (it is made from the first save the game writes)")


def _early_lookup(folder: Path, view: str, ident, game_lookup) -> dict:
    """``look`` for a tree view before the tree exists: ``find`` and ``file`` over the files
    already in the working folder (the reference, INDEX.md when there is one), an explicit "not
    built yet" for the rest. Not "unknown view": INDEX.md and the reference offer these views."""
    view = str(view or "").lower()
    try:
        files = sorted(p for p in Path(folder).rglob("*.md") if p.is_file())
    except OSError:
        files = []
    rel = {str(p.relative_to(folder)).replace("\\", "/"): p for p in files}
    if view == "find":
        needle = str(ident or "").strip().lower()
        if len(needle) < 2:
            return {"error": "find needs id=<a word or phrase of two letters or more>"}
        hits, total = [], 0
        for name, path in rel.items():
            try:
                text = path.read_text(encoding="utf-8")
            except OSError:
                continue
            for number, line in enumerate(text.splitlines(), 1):
                if needle in line.lower():
                    total += 1
                    if len(hits) < 40:
                        hits.append(f"{name}:{number}: {line.strip()[:300]}")
        return {"view": "find", "id": needle, "matches": total, "lines": hits,
                "note": f"{_NO_TREE_YET}: this searched the reference files only"}
    if view in ("file", "section", "page", "index"):
        want = "INDEX.md" if view == "index" else str(ident or "").partition("#")[0].strip()
        for name, path in rel.items():
            if want and (name == want or name == want + ".md" or name.rsplit("/", 1)[-1] in
                         (want, want + ".md")):
                try:
                    return {"view": "file", "id": name, "text": path.read_text(encoding="utf-8")[:12000]}
                except OSError:
                    break
    error = f"{_NO_TREE_YET}; the game views work now"
    out = game_lookup("?", None)
    if isinstance(out, dict) and str(out.get("error", "")).startswith("unknown view"):
        error += ": " + str(out["error"]).split(":", 1)[-1].strip()
    if rel:
        error += ". Files there now: " + ", ".join(rel)
    return {"error": error}


def _answers_person(message) -> bool:
    """Whether a sent line answers the person: one to them, or a reply to everyone (#627)."""
    return message.to == "person" or (message.to == "global" and message.reply_to is not None)


def _quick_messages(messages, owed: list[str]) -> list[dict]:
    """The quick session's ``messages`` as ``{to, text}`` lines. No schema binds that session: a
    bare string, or "message"/"content" for the text, is a line to the first waiting sender, and
    "recipient" stands in for a missing "to", rather than drop the answer the quick path exists
    for."""
    out = []
    for m in messages or []:
        if isinstance(m, str):
            m = {"to": owed[0], "text": m}
        elif isinstance(m, dict) and not isinstance(m.get("text"), str):
            text = m.get("message") or m.get("content")
            m = {**m, "text": text} if isinstance(text, str) else m
        if isinstance(m, dict):
            if not m.get("to"):
                m = {**m, "to": m.get("recipient") or owed[0]}
            out.append(m)
    return out


def _parse_answer(reply) -> dict | None:
    if reply is None:
        return None
    if isinstance(getattr(reply, "structured", None), dict):
        return reply.structured
    text = getattr(reply, "text", "") or ""
    match = re.search(r"\{.*\}", text, re.S)
    if not match:
        return None
    try:
        data = json.loads(match.group(0))
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


def default_session_factory(chat_model: str = "haiku", plan_model: str = "sonnet", log=None,
                            tag: str = "", role_models: dict | None = None, usage=None):
    """``factory(role, system_file, cwd, schema, mcp_config)`` -> a ClaudeSession. The models go
    by role, never by country: every responder's chat and speak-first turns run on ``chat_model``
    and its plan jobs on ``plan_model``, unless ``role_models`` (role_models.py) names another
    model for the role. ``tag`` names the session in its log lines ("GER chat"); ``usage`` (a
    usage_ledger.Recorder) gets each answered turn's tokens, booked to the role."""
    from . import role_models as RM
    from .usage_ledger import session_hook

    def make(role: str, system_file: Path, cwd: Path, schema: dict, mcp_config: Path | None):
        from .agent.llm.claude_session import READ_TOOLS, ClaudeSession

        model = RM.resolve(role, plan_model, chat_model, role_models)
        chat = role in ("chat", "speak", "quick", "fact_guard")
        # The quick session answers from its prompt alone: no file tools, no MCP, one turn, so it
        # opens in seconds and cannot wander off reading the folder. The chat roles answer
        # without extended thinking: haiku thought 10 to 20 s per call before a one-line reply,
        # and a chat turn makes a call per file it opens (#338).
        quick = role in ("quick", "decide", "preanswer", "fact_guard")
        # An urgent turn (urgent_lane.py, #761) answers from its prompt and the order tools: no
        # file tools, no extended thinking, a few steps.
        urgent = role == urgent_lane.ROLE
        return ClaudeSession(model, system_file, cwd,
                             tools=() if quick or urgent else READ_TOOLS,
                             # --json-schema answers through a tool call, a second turn: the quick
                             # session writes the JSON in its text instead (_parse_answer).
                             json_schema=None if quick else schema,
                             max_turns=(1 if quick else urgent_lane.MAX_TURNS if urgent
                                        else SPEAK_MAX_TURNS if role == "speak"
                                        else CHAT_MAX_TURNS if chat else PLAN_MAX_TURNS),
                             mcp_config=None if quick else mcp_config,
                             effort="low" if chat or urgent else "medium", log=log,
                             label=f"{tag} {role}".strip(), thinking=not (chat or urgent),
                             interrupt_grace_s=CHAT_INTERRUPT_GRACE_S if chat else 3.0,
                             role=RM.SESSION_ROLE.get(role, role),
                             on_usage=session_hook(usage, model))

    return make


def _turn_measures(reply, prompt: str, rules_text: str, starts, session) -> dict:
    """What a plan turn's ``decided`` mark records besides its seconds (#595): round trips, tool
    calls by name, time to the first event, context tokens, whether a process was started for
    it, and the prompt's size."""
    calls: dict[str, int] = {}
    for call in getattr(reply, "tool_calls", None) or []:
        name = str(call[0] if isinstance(call, (tuple, list)) and call else call)
        name = name.rsplit("__", 1)[-1]
        calls[name] = calls.get(name, 0) + 1
    after = getattr(session, "starts", None)
    out = {"turns": getattr(reply, "turns", None), "tools": calls,
           "first_event_s": getattr(reply, "first_event_s", None),
           "context_tokens": getattr(reply, "context_tokens", None),
           "prompt_chars": len(prompt), "rules_chars": len(rules_text)}
    if isinstance(starts, int) and isinstance(after, int):
        out["cold"] = after != starts
    return {k: v for k, v in out.items() if v is not None}


def _tool_times(timings) -> dict:
    """The harness tools' reply times for the ``decided`` mark (#631): their sum, the slowest and
    which it was. The CLI's own Read and Grep are not among them."""
    if not timings:
        return {}
    name, slowest = max(timings, key=lambda t: t[1])
    return {"tool_s": round(sum(s for _n, s in timings), 3), "tool_max_s": round(slowest, 3),
            "tool_max": name}


def _review_only(job) -> bool:
    """A job that only goal reviews woke: reviews, every reason a review's, no alert, nobody
    waiting for an answer (#573). A war alert that picked up a due review stays a plan job."""
    reasons = list(getattr(job, "reasons", ()) or ())
    return (bool(getattr(job, "reviews", None)) and not getattr(job, "alerts", None)
            and not getattr(job, "reply_to", None) and not getattr(job, "more", 0)
            and all(str(r).startswith("the goal review you scheduled") for r in reasons))


def _booked_as(session, role: str) -> dict:
    """``usage_role=role`` for a session whose ``ask`` takes it (a test double may not)."""
    import inspect

    try:
        params = inspect.signature(session.ask).parameters
    except (TypeError, ValueError):
        return {}
    return {"usage_role": role} if "usage_role" in params else {}


class _ReservedCredit:
    """The chat policy, except that the first line it lets through skips the credit check: the
    reserved credit of a speak turn on a key event about the person's country."""

    def __init__(self, policy):
        self._policy, self._left = policy, 1

    def __getattr__(self, name):
        return getattr(self._policy, name)

    def check(self, *args, **kwargs):
        if self._left <= 0:
            return self._policy.check(*args, **kwargs)
        ok, reason = self._policy.check(*args, reserved=True, **kwargs)
        if ok:
            self._left -= 1
        return ok, reason


class Responder:
    """One AI country's chat, plan jobs and wakes. ``tick()`` once every couple of seconds."""

    def __init__(self, tag: str, *, chat, policy, run_dir: Path, tree_dir: Path, plan: dict,
                 channel, mod_dir: Path | None = None, person: str | None = None,
                 llm_tags=(), sight=None, news=None, delivery: baked.Delivery | None = None,
                 session_factory: Callable | None = None, typing: Typing | None = None,
                 feed: AlertFeed | None = None, factions: Factions | None = None,
                 instructions: str | None = None, mcp: bool = True, send_map: bool = False,
                 chat_deadline_s: float = CHAT_DEADLINE_S, quick_deadline_s: float = QUICK_DEADLINE_S,
                 plan_deadline_s: float = PLAN_DEADLINE_S, debounce_s: float = DEBOUNCE_SECONDS,
                 speak_deadline_s: float = SPEAK_DEADLINE_S, initiative: Initiative | None = None,
                 threaded: bool = True, live: bool = False, log: Callable[[str], None] | None = None,
                 clock: Callable[[], float] = time.time, perception=None, talk: str | None = None,
                 clock_hold=None, clock_tool=None, clock_peek=None,
                 front_command: Callable[[dict], object] | None = None,
                 front_pair: bool = True, front_no_route: str | None = None,
                 split_roles=(), slots=None, profile=None, base_ai: str | None = None,
                 command_dll: bool | None = None,
                 urgent_hold=None):
        self.tag = tag.upper()
        #: pace.PacedHold of the urgent lane (#761), on the same budget as ``clock_hold``. With
        #: one, an urgent alert no rule answers gets an urgent turn of its own (urgent_lane.py)
        #: and the plan job holds for nothing. None: urgent alerts wake the plan job, as before.
        self.urgent_hold = urgent_hold
        self.urgent = None
        #: control_profile.Profile (#641): what the LLM runs and what the game's AI runs alone.
        #: None: every order is offered, as before profiles.
        self.profile = profile
        #: Whether this session has the command DLL (#892): the prompt names a command route only
        #: where one is in force. None: not known (every level as the profile writes it).
        self.command_dll = command_dll
        #: What runs underneath ("Expert AI 5.0"), for the prompt; None: the game's AI.
        self.base_ai = base_ai
        #: multi_llm.ModelSlots (#576): the session's model slots, shared by every LLM country's
        #: background turns (plan jobs, speak turns); None: no limit.
        self.slots = slots
        #: clock.ClockHold (#481): the game clock is held while a plan job decides, when the
        #: harness owns the clock and the command DLL is attached. None: the clock is never touched.
        self.clock_hold = clock_hold
        #: News that can wait gathers this many wall seconds after the last planning turn ended
        #: before it gets a turn of its own (#652); 0: a queued job starts at once.
        self.plan_gather_s = 0.0
        #: The gather while the country is at war (#768); None: GATHER_WAR_SHARE of the gather.
        self.plan_gather_war_s: float | None = None
        self._plan_ended = float("-inf")
        self._mono = time.monotonic
        #: clock.ClockTool: the model's game_clock tool, under the same rule.
        self.clock_tool = clock_tool
        #: fresh_save.FreshSave (#1082): asks the game for a save before a decision on an old one.
        self.fresh_save = None
        #: ``clock_sweep() -> bool``: lifts a pause whose holder died (ClockHold.sweep).
        self.clock_sweep = clock_hold.sweep if clock_hold is not None else None
        #: clock.ClockPeek (#545): lets a held game run for the hours a live look needs.
        self.clock_peek = clock_peek
        self._hold_swept = 0.0
        self.person = person.upper() if person else None
        self.llm_tags = [t.upper() for t in llm_tags if t and t.upper() != self.tag]
        self.chat, self.policy = chat, policy
        self.run_dir, self.tree_dir = Path(run_dir), Path(tree_dir)
        self.plan = plan or {"rules": []}
        self.channel, self.mod_dir = channel, Path(mod_dir) if mod_dir else None
        self.sight, self.news = sight, news
        playset_text.use(self._playset())
        self.delivery = delivery or baked.Delivery(self.tag, run_dir=self.run_dir)
        self.delivery.game_log_of = self._game_log  # a refused press names its clause (#1296)
        self.typing = typing or Typing()
        self.feed = feed or AlertFeed()
        self.factions = factions or Factions()
        self.instructions = instructions
        #: The person's brief (play-ai --brief, #467): standing context in every system prompt.
        self.brief = read_brief(self.run_dir)
        self.send_map = send_map
        self.chat_deadline_s, self.quick_deadline_s = chat_deadline_s, quick_deadline_s
        self.plan_deadline_s = plan_deadline_s
        self.speak_deadline_s = speak_deadline_s
        # ``talk``: play-ai --talk (initiative.TALK); the policy's half is set where it is built.
        self.initiative = initiative or Initiative(self.tag, self.run_dir, clock=clock,
                                                   campaign=_campaign_key(self.run_dir),
                                                   **talk_preset(talk)[0])
        self.threaded = threaded
        self.live = live
        self._log = log or (lambda message: None)
        self.clock = clock
        self.debounce = alerts_mod.Debounce(debounce_s, clock=clock)
        self._standing: dict[str, int] = {}
        #: Texts of alerts the debounce held back since the last plan job (oldest first).
        self.held_back: list[str] = []
        self._plan_lock = threading.RLock()
        self._job_lock = threading.Lock()
        self._job: Job | None = None
        self._job_thread: threading.Thread | None = None
        #: Lines the policy refused or the harness could not send, for the next chat prompt.
        self.feedback: list[str] = []
        #: What the plan job did last, for the next chat prompt (never sent to anyone: #338).
        self.plan_news: list[str] = []
        #: #1459: what the standing pass found (a wing or fleet order the game's AI undid, and
        #: what was done about it), numbered, until a planning turn that finished has shown it:
        #: the planning turn gives those orders, and its prompt did not say
        self.standing_news: list[tuple[int, str]] = []
        self._standing_n = self._standing_shown = 0
        self._standing_lock = threading.Lock()
        #: #1223: lines of the waiting launch orders' thread, for the next tick's news.
        self._late_news: list[str] = []
        #: Chat turns that got no answer in a row, and when the next try may run (RETRY_S).
        self._chat_fails = 0
        self._chat_retry_at = float("-inf")
        #: Tries in a row that sent the person nothing, by their oldest owed line's id.
        self._person_tries: dict[int, int] = {}
        self._warm_at = float("-inf")
        #: News since the last speak turn and key events waiting for one, as (game date, text)
        #: pairs (#362): they age out against the log's date.
        self.notes: list[tuple] = []
        #: The reasons of the speak-first turn waiting to run (None: none queued).
        self._speak: list[str] | None = None
        self._speak_notes: list = []
        self.pending_key: list[tuple] = []
        #: The key events about the person's country the queued speak turn spends its reserved
        #: turn on: back to ``pending_key`` when that turn gets no answer.
        self._speak_reserved: list[tuple] = []
        #: Reserved key events a speak turn gave back (``_keep_reserved``, the speak thread); the
        #: tick moves them into ``pending_key`` under ``_speak_lock``.
        self._returned_key: list[tuple] = []
        #: The chat thread (#361), the commit thread that applies what a chat turn staged, and
        #: whether a chat turn is running (no month rebuild of the chat sessions meanwhile).
        self._chat_thread: threading.Thread | None = None
        self._chat_kick = threading.Event()
        self._in_chat = False
        self._commits: list[tuple] = []
        self._commit_lock = threading.Lock()
        self._commit_thread: threading.Thread | None = None
        self._rebuilt_at = {"chat": clock(), "quick": clock(), "speak": clock(), "plan": clock()}
        self._speak_lock = threading.Lock()
        self._speak_thread: threading.Thread | None = None
        self.month: tuple | None = None
        self.turns: list[dict] = []          # a record of every model turn (tests, the log)
        #: The fast path (perception.Perception): it reads game.log every 25 ms and its wakes queue
        #: the plan job from their own thread, whatever the chat turn is doing. None: the tick
        #: reads the evt/ctl lines itself, as before.
        self.perception = perception
        #: What the rest of the world did (world_news.py), for every prompt kind: the fast path's
        #: feed, or one the tick feeds from its own log lines when there is no fast path. Its
        #: event titles come from the news reader's event catalogue.
        self.world_news = (perception.world if perception is not None
                           and isinstance(getattr(perception, "world", None), world_news.WorldNews)
                           else world_news.WorldNews(tag))
        self.world_news.events_fn = lambda: getattr(self.news, "events", None)
        #: Set when a fast wake wants the tick sooner (an urgent alert: the speak-first turn).
        self.kick = threading.Event()
        if hasattr(sight, "alerts_kick"):
            sight.alerts_kick = self.kick.set       # #1642: a new alert of the tree's alert thread
        self._wake_lock = threading.RLock()
        self._urgent: list = []
        self._tree_lines: list[str] = []
        self._tree_last: list = []                  # the last tree pass's alerts (they stand)
        self._tree_seen: dict[str, dict] = {}       # per role: the tree's read point its prompt showed
        self._tree_at = float("-inf")
        self._tree_took = 0.0                       # what the last tree pass with lines took, seconds
        self._tree_began: float | None = None       # when the pass being made now began (monotonic)
        self._tree_carrying = False                 # that pass has lines an earlier tick held back
        #: #1173: the passes asked for (lines were held back: tree_now, _tree_settle) and the
        #: ones the tick has made of them; a prompt that reads the tree waits on the condition.
        self._tree_cv = threading.Condition()
        self._tree_asked = 0
        self._tree_served = 0
        self._tree_lock = threading.RLock()         # one tree pass at a time, whoever makes it
        #: #1526: the tree pass on its way, in a thread of its own; None between two passes.
        #: Set and cleared under _tree_cv, as the lines and the counts beside it are.
        self._tree_flight: _TreePass | None = None
        self._tick_thread: threading.Thread | None = None
        #: Since the last build line: log passes, their seconds, ticks whose pass was held
        #: back, passes that were asked for.
        self._tree_count = [0, 0.0, 0, 0]
        self._consumer: threading.Thread | None = None
        self._tier_sid: dict[str, object] = {}
        #: The plan in force as last sent to the plan process: the changes only to a warm one (#595).
        self._rules_diff = rules_diff.RulesDiff()
        #: The launch files written off the plan turn while the game runs (#595).
        self._committer = plan_commit.Committer(self._write_plan_files, log=self._log,
                                                name=f"plan-commit-{self.tag}")
        #: Per role, the facts its last prompt showed (chat_facts.py checks a line against them),
        #: and the front history read for the progress lines (file mtime, FrontHistory).
        self._facts: dict[str, str] = {}
        #: Every line any prompt showed this session (newest last, FACTS_SEEN_KEPT): the plan
        #: job's reports and world events that have since left the Lately elsewhere line.
        self._facts_seen: dict[str, None] = {}
        self._fronts: tuple | None = None
        self._stopping = threading.Event()
        self._probe_offset = 0
        self._probe_lock = threading.Lock()
        self.tree_dir.mkdir(parents=True, exist_ok=True)
        self.run_dir.mkdir(parents=True, exist_ok=True)
        #: #349: queued orders that settled and rules that fired, applied to the plan by tick()
        #: (the live queue's thread never takes the plan lock).
        self._live_updates: list[tuple] = []
        self._live_lock = threading.Lock()
        self.live_rules = None
        from . import live_routes

        live_routes.set_channel(bool(live))    # the tree's pages offer only live kinds (#349)
        #: the thread that judges the live rules as soon as op 25 answers (not the tick's)
        self._judge_lock = threading.Lock()
        self._judge_thread: threading.Thread | None = None
        self._judge_pending = False
        #: The goal reviews the model scheduled (#510): none unless it schedules them.
        self.reviews = goal_review.Reviews(self.run_dir, log=self._log)
        if live:
            self._wire_live()
        compile_fn = self._compile
        live_fn = self.delivery.live_ready
        look = None
        if sight is not None:
            def look(view, ident):
                # The tree first: INDEX.md, which every turn reads, says to open its files with
                # view=file / find / changes, and only WorldFile.lookup knows those (its fallback
                # is this sight's lookup for the game screens). The tree is made at the first
                # save, after this responder: looked up at each call, not bound now (#321).
                tree = getattr(sight, "tree", None)
                if tree is not None:
                    return tree.lookup(view, ident)
                if str(view or "").lower() in TREE_VIEWS:
                    # Rehearsal 6 (12-19): "unknown view 'find'" before the first save made the
                    # tree, though INDEX.md and the reference already offered it.
                    return _early_lookup(self.tree_dir, view, ident, sight.lookup)
                return sight.lookup(view, ident)
        #: Live sight (#496): look view=now asks the game itself through the mailbox; every chat,
        #: quick and speak turn looks first at what the conversation names (prelook.py).
        self.live_sight = None
        self._turn_looks = threading.local()
        #: Live answers kept while the game stands at their hour (#816), for the next turn's looks.
        self._look_memo = prelook.LookMemo(self._log_hour)
        if live:
            from . import world_sight

            index = getattr(self.delivery, "index", None) or getattr(channel, "index", None)
            self.live_sight = world_sight.for_responder(self.tag, self.delivery, index=index)
            if clock_peek is not None:                                   # #545
                self.live_sight.peek = clock_peek
                if clock_peek.mark_fn is None:
                    clock_peek.mark_fn = self.mark
        #: The watch list (#496): subjects the planner keeps fresh, looked at live on a cadence
        #: by a side thread, answers in views/watch.md; the list in <run_dir>/watch.json.
        self.watch = None
        self._watch_thread: threading.Thread | None = None
        self._watch_hour: int | None = None
        if self.live_sight is not None:
            from . import watch as watch_mod

            self.watch = watch_mod.WatchList(self.run_dir, resolve=self.live_sight.resolve)
        #: The production ledger (#570): each production order, whether the lines took it, stock
        #: and fill by month; views/production.md and the model's own production_watch alerts.
        from . import prod_ledger

        self.production = prod_ledger.Ledger(
            self.tag, self.run_dir, tree_dir=self.tree_dir, log=self._log,
            save_fn=lambda: prod_ledger.newest_save(self.sight, self._date()),
            # the save the sight's watch has read is not read a second time here (#973)
            held_fn=lambda: prod_ledger.watched(self.sight, self.tag))
        self.production.launch(self.plan)
        #: The front intents (#530): the model's hold / attack / pull back / reserve / move, kept
        #: in <run_dir>/front_intents.json. ``front_command`` is the command route of the
        #: ``fronts`` kind (micro/tactical.command_route); without it the intents steer the
        #: game's AI through set_front_order only. ``front_pair`` False posts the unit orders
        #: without that steering: the control arm of the pairing check, never a session's default.
        self.fronts = None
        self._fronts_thread: threading.Thread | None = None
        if live:
            from . import front_intent

            self.fronts = front_intent.FrontDesk(
                self.tag, self.run_dir, deliver=self.delivery.deliver, command=front_command,
                divisions=self._own_divisions, layer=self._map_layer,
                standing=self._front_standing, now=self._front_now, log=self._log,
                pair=front_pair, no_route=front_no_route)
            # #639: an intent whose steering is only queued waits for the queue's answer
            listeners = getattr(self.delivery, "listeners", None)
            if isinstance(listeners, list):
                listeners.append(self.fronts.on_settled)
        if look is not None or self.live_sight is not None:
            screens = look

            def look(view, ident, facets=None):
                if str(view or "").lower() in ("now", "live"):
                    if self.live_sight is None:
                        return {"view": "now", "live": False,
                                "why": "this session has no live channel (play-ai without "
                                       "--live-channel): the screens are as of the newest save",
                                "hint": "look view=state id=<state> or view=country id=<TAG>"}
                    # the model's own look: under a clock hold the game runs for it (#545)
                    from . import world_sight

                    began = time.monotonic()
                    world_sight.spent_asking(reset=True)
                    out = self.live_sight.look(ident, fallback=self._bounded_screen_lookup,
                                               facets=facets, peek=True)
                    took = time.monotonic() - began
                    if took >= tools.SLOW_TOOL_S:       # #1572: where a slow look's seconds went
                        self._log(f"look now: {took:.2f} s for the live answer, "
                                  f"{world_sight.spent_asking():.2f} s of them waiting for the game")
                    if not facets:
                        self._look_memo.take(out)      # whole rows only (#816)
                    self._mark_tool_look(ident, out)
                    return out
                return screens(view, ident) if screens is not None else {"error": "no screens yet"}
        check = self.live_rules.check if self.live_rules is not None else None
        self.chat_host = tools.ToolHost(self.tag, compile_fn, plan_fn=lambda: self.plan, look_fn=look,
                                        say_fn=self._check_say, live=live_fn, log=self._log,
                                        channel_on=live, rule_check=check,
                                        review_fn=self._review_tool)
        self.plan_host = tools.ToolHost(self.tag, compile_fn, plan_fn=lambda: self.plan, look_fn=look,
                                        say_fn=self._check_say, live=live_fn, log=self._log,
                                        channel_on=live, rule_check=check,
                                        review_fn=self._review_tool, watch=self.watch)
        self.chat_host.controls_fn = self.plan_host.controls_fn = self._controls     # #516
        self.chat_host.profile = self.plan_host.profile = self.profile               # #641
        self.plan_host.production_fn = self.production.tool                         # #570
        if self.clock_tool is not None:                                              # #481
            self.chat_host.clock_fn = self.plan_host.clock_fn = self.clock_tool.call
        self.plan_host.fronts = self.fronts
        #: The urgent lane's own tool host (#761): its turn runs beside a planning turn, and two
        #: turns cannot stage in one host.
        self.urgent_host = None
        if urgent_hold is not None:
            self.urgent_host = tools.ToolHost(self.tag, compile_fn, plan_fn=lambda: self.plan,
                                              look_fn=look, say_fn=self._check_say, live=live_fn,
                                              log=self._log, channel_on=live, rule_check=check)
            self.urgent_host.controls_fn, self.urgent_host.profile = self._controls, self.profile
            self.urgent_host.fronts = self.fronts
        self.servers: list = []
        configs: dict[str, Path | None] = {"chat": None, "plan": None, urgent_lane.ROLE: None}
        if mcp:
            for role, host in (("chat", self.chat_host), ("plan", self.plan_host)):
                server = tools.ToolServer(host, toolset=role)
                self.servers.append(server)
                configs[role] = tools.make_mcp_config(self.run_dir, self.tag, server, toolset=role)
            if self.urgent_host is not None:
                server = tools.ToolServer(self.urgent_host, toolset="plan")
                self.servers.append(server)
                configs[urgent_lane.ROLE] = tools.make_mcp_config(self.run_dir, self.tag, server,
                                                                  name=urgent_lane.ROLE)
        try:
            tools.write_reference(self.tree_dir, self.tag, live=bool(live))
        except Exception as exc:  # noqa: BLE001 - the reference is a help, never a blocker
            self._log(f"responder {self.tag}: reference files: {exc}")
        factory = session_factory or default_session_factory(log=self._log, tag=self.tag)
        self.chat_session = factory("chat", self._write_system("chat"), self.tree_dir,
                                    tools.CHAT_SCHEMA, configs["chat"])
        self.plan_session = factory("plan", self._write_system("plan"), self.tree_dir,
                                    tools.PLAN_SCHEMA, configs["plan"])
        # Its own session, so a reply to the person never waits behind it; no order tools (a
        # plan job stages orders), so it shares no ToolHost with the chat turn's thread.
        self.speak_session = factory("speak", self._write_system("speak"), self.tree_dir,
                                     tools.SPEAK_SCHEMA, None)
        # The fallback that keeps a reply to the person inside REPLY_BOUND_S (#338).
        self.quick_session = factory("quick", self._write_system("quick"), self.tree_dir,
                                     tools.SPEAK_SCHEMA, None)
        # Roles with a model of their own (role_models.py): a goal review's plan job, and the
        # resend of a line the fact guard held back. Without one they ride on the plan session
        # and on the session that wrote the line, as before.
        split = {str(r) for r in split_roles or ()}
        self.review_session = (factory("goal_review", self._write_system("plan"), self.tree_dir,
                                       tools.PLAN_SCHEMA, configs["plan"])
                               if "goal_review" in split else None)
        self.fact_guard_session = (factory("fact_guard", self._write_system("quick"), self.tree_dir,
                                           tools.SPEAK_SCHEMA, None)
                                   if "fact_guard" in split else None)
        self.urgent_session = None
        if urgent_hold is not None:
            self.urgent_session = factory(urgent_lane.ROLE, self._write_system(urgent_lane.ROLE),
                                          self.tree_dir, tools.PLAN_SCHEMA, configs[urgent_lane.ROLE])
            self.urgent = urgent_lane.Lane(self, self.urgent_session, self.urgent_host, urgent_hold)
        self._wire_llm_health()

    # --- is the LLM online (#1271) -------------------------------------------------------------

    def _wire_llm_health(self) -> None:
        """Every model call of this country goes through llm_status.Health: while the LLM is
        offline (a usage limit, a failed login, an outage) the call is not made, except a probe
        now and then, the person is told once, and the game is held when the harness may pause."""
        base = self.clock_hold if self.clock_hold is not None else self.urgent_hold
        self.llm_health = llm_status.Health(
            self.tag, self.run_dir.parent, tags=[self.tag, *self.llm_tags], push=self._llm_notice,
            mark=self.mark, log=self._log, pausing=base is not None, on_change=self._llm_changed)
        self._llm_hold = None
        self._llm_probe: threading.Thread | None = None
        for name in ("chat_session", "plan_session", "speak_session", "quick_session",
                     "review_session", "fact_guard_session", "urgent_session"):
            session = getattr(self, name, None)
            if session is not None:
                self._gate_session(session)

    def _gate_session(self, session) -> None:
        ask = session.ask
        health = self.llm_health

        def gated(*args, **kwargs):
            why = health.gate()
            if why is not None:
                from .agent.llm.claude_session import Reply

                return Reply(is_error=True, error=why)
            reply = ask(*args, **kwargs)
            health.result(reply)
            return reply

        session.ask = gated

    def _llm_notice(self, text: str, state: str) -> None:
        self.feed.push("", "info", text, severity="urgent" if state == "offline" else "info",
                       date=self._date(), audience="person", key=f"llm-{state}")

    def _llm_changed(self, state: str, row: dict) -> None:
        """Hold the game while offline, when the harness may pause it (its own hold, kept as
        long as the outage should last: the plan hold's watchdog would let it go in 15 min);
        let it go when the LLM answers again. A person can unpause it all the same."""
        self._units_to_ai(state, row)
        base = self.clock_hold if self.clock_hold is not None else self.urgent_hold
        if state == "offline" and base is not None and self._llm_hold is None \
                and not llm_status.unpaused(self.llm_health.folder):
            try:
                from . import clock as game_clock

                hold = game_clock.ClockHold(base.clock, f"{self.tag.lower()}-llm-offline",
                                            base.folder, max_s=self.llm_health.hold_s(),
                                            log=self._log, mark=self.mark)
                if hold.begin(f"the LLM is offline: {row.get('kind')}"):
                    self._llm_hold = hold
            except Exception as exc:  # noqa: BLE001 - the clock is a help, never a blocker
                self._log(f"responder {self.tag}: LLM offline hold: {type(exc).__name__}: {exc}")
        elif state == "online" and self._llm_hold is not None:
            hold, self._llm_hold = self._llm_hold, None
            try:
                hold.end()
            except Exception as exc:  # noqa: BLE001
                self._log(f"responder {self.tag}: LLM offline hold end: {type(exc).__name__}: {exc}")

    def _units_to_ai(self, state: str, row: dict) -> None:
        """#1459: while the LLM is offline nobody orders its wings and fleets, so the filter
        gives them back to the game's AI (the next list holds none, sent now); they are its own
        again when it answers. Whether the game is held meanwhile changes nothing here."""
        from . import airnavy_cmd

        tell = getattr(airnavy_cmd.BOOKS.get(self.tag.upper()), "llm", None)
        if tell is None:
            return
        try:
            said = tell(str(row.get("kind") or "offline") if state == "offline" else "")
            if said:
                self._log(f"responder {self.tag}: {said}")
                self.ai_filter_tick()
        except Exception as exc:  # noqa: BLE001 - the lease gives them back within 180 s anyway
            self._log(f"responder {self.tag}: units to the game's AI: {type(exc).__name__}: {exc}")

    #: Seconds between two looks at the clock while this country's offline hold stands.
    LLM_HOLD_LOOK_S = 15.0

    def _llm_hold_tick(self) -> bool:
        """While the offline hold stands: a game seen running means a person unpaused it (no
        hold lets it run while one is in its ``think`` phase, except a hold delivering orders or
        a live look, which are left alone). Then every country's offline hold is given up, with
        no command to the game and the record of our pause cleared, and none is taken again in
        this outage: the LLM coming back must not resume a game the person paused, and one
        country's hold must not keep a game paused that the person runs. True: given up."""
        hold = getattr(self, "_llm_hold", None)
        if hold is None or self._mono() - getattr(self, "_llm_hold_looked", float("-inf")) \
                < self.LLM_HOLD_LOOK_S:
            return False
        self._llm_hold_looked = self._mono()
        from . import clock as game_clock

        try:
            if not hold._file().exists():
                # another country gave every offline hold up: let ours go, the record is not ours
                self._llm_hold = None
                hold.abandon(clear=False)
                return True
            others = game_clock.live_holds(hold.folder, skip=hold._file())
            if any(o.get("phase") in ("apply", "peek") for o in others):
                return False
            if hold.clock.state().paused:
                return False
        except Exception as exc:  # noqa: BLE001 - the clock is a help, never a blocker
            self._log(f"responder {self.tag}: LLM offline hold look: {type(exc).__name__}: {exc}")
            return False
        llm_status.mark_unpaused(self.llm_health.folder)
        for path in hold.folder.glob("*-llm-offline.hold"):
            path.unlink(missing_ok=True)
        self._llm_hold = None
        hold.abandon()
        self._log(f"responder {self.tag}: the game runs while the LLM is offline (a person "
                  "unpaused it): every offline hold is given up for this outage")
        self.mark("llm_hold_given_up")
        return True

    def _llm_probe_tick(self) -> threading.Thread | None:
        """While offline, one small call when a probe is due, on a side thread: a held game makes
        no news, so no turn would ever find out that the LLM is back."""
        health = getattr(self, "llm_health", None)
        if health is None or not health.probe_due() or getattr(self, "quick_session", None) is None:
            return None
        if self._llm_probe is not None and self._llm_probe.is_alive():
            return None

        def run() -> None:
            try:
                self.quick_session.ask("Reply with the word OK.", deadline_s=60.0)
            except Exception as exc:  # noqa: BLE001 - a probe is a note
                self._log(f"responder {self.tag}: LLM probe: {type(exc).__name__}: {exc}")

        thread = threading.Thread(target=run, daemon=True, name=f"llm-probe-{self.tag}")
        self._llm_probe = thread
        thread.start()
        return thread

    # --- the system prompts ------------------------------------------------------------------

    def _who(self, tag: str) -> str:
        """``Russian Republic (RUS)``: the name the game shows (the save's, else the playset's
        start), else the tag alone; never the base game's name for a tag a mod reuses."""
        from .playset_names import label

        try:
            name = self._tag_names().get(tag)
        except Exception:  # noqa: BLE001 - a name is a help, never a blocker
            name = None
        return label(name or baked.PLAYSET["names"].get(tag), tag)

    def _playset(self):
        """The game's playset, from the channel's index or the news's; None when neither has one."""
        for index in (getattr(self.channel, "index", None),
                      getattr(getattr(self.news, "events", None), "index", None)):
            if getattr(index, "playset", None) is not None:
                return index.playset
        return None

    def _game_text(self) -> str:
        """``Hearts of Iron IV 1.20``, and the mod when the playset has one."""
        mod = baked.PLAYSET.get("mod")
        if mod is None:
            from .playset_names import mod_name

            index = getattr(getattr(self.news, "events", None), "index", None)
            mod = mod_name(getattr(index, "playset", None))
        return "Hearts of Iron IV 1.20" + (f" with the mod {mod}" if mod else "")

    def _parties(self) -> str:
        who = []
        if self.person:
            who.append(f"a person plays {self._who(self.person)} and reads the chat as \"person\"")
        else:
            who.append("no person plays in this game (only LLM countries)")
        if self.llm_tags:
            who.append("the other LLM-played countries are "
                       + ", ".join(self._who(t) for t in self.llm_tags))
        return "; ".join(who)

    def _answers_requests(self) -> bool:
        """Whether answer_request is carried in this game (#1028): diplomacy at command, the DLL
        in the session and its layouts allowed. Not known counts as no: the chat promises less."""
        profile, dll = getattr(self, "profile", None), getattr(self, "command_dll", None)
        return (profile is not None and dll is True and not profile.route_gap("diplomacy", dll)
                and profile.level("diplomacy") == control_profile.COMMAND)

    def _timing_text(self) -> str:
        """When a staged rule takes effect, as the system prompt says it (#349): with the live
        channel on, an always-rule goes out within a second or two and a rule with a condition is
        judged live by the harness; without it, everything waits for the next launch."""
        if self.live:
            return ("the live channel carries it into the running game: an always-rule goes out "
                    "within a second or two of wall time (a few game hours at high speed), and a "
                    "rule with a condition or a repeat is judged live by the harness, which fires "
                    "it once the condition holds; there is no relaunch. An order kind the live "
                    "channel cannot carry is not offered. The harness tells you what happened.")
        return ("it takes effect at the next launch, when the game reads the plan; the harness "
                "tells you what happened.")

    def system_text(self, role: str) -> str:
        if self.person:
            whom = f"to the person (they play {self._who(self.person)}), to any other country"
        else:
            whom = "to any other country"
        common = (
            f"You are {self._who(self.tag)} in {self._game_text()}. You are in full control of {self.tag} "
            f"and do as you please. {self._parties()[0].upper()}{self._parties()[1:]}.\n\n"
            + LATITUDE + "\n\n"
            "Your working folder is your country's view of the world, kept up to date by the "
            "harness and limited to what your country can know: INDEX.md first, then the files it "
            "names, the reference/ folder (orders.md, conditions.md, cannot_do.md), views/ and "
            "maps/. Read them with paths relative to this folder (INDEX.md, reference/orders.md), "
            "never with a leading slash or an absolute path.\n\n"
            "You steer the country with rules: when a condition holds, orders run. Use the tools "
            "(mcp__hoi4__*): check_order and the order tools check an order, add_rule stages a rule, "
            "drop_rule takes one out, plan shows the plan in force"
            + ((", game_clock pauses the game or sets its speed"
                if getattr(self.clock_tool, "allow", "full") == "full"
                else ", game_clock sets the game's speed (pausing is not yours in this game)")
               if getattr(self, "clock_tool", None) is not None else "")
            + ". A staged rule is not done: "
            + self._timing_text()
            + " An order is done when you are told it ran. " + baked.REPLAN_TEXT + "\n\n"
            + CHAT_TEXT.replace("{whom}", whom)
            + "\n\nWhat your country can see is your folder, the prompt and the chat: other "
            "countries' numbers you have not seen are not known to you.\n"
            + UNSEEN_FACTS_RULE + "\n"
            + DEALS + "\n"
            + (person_requests.deals_text(self._answers_requests()) + "\n" if self.person else "")
            + surrender.system_text() + "\n"
            f"Chat: a message goes to {'person, ' if self.person else ''}global (everyone reads it), "
            "a country tag (a private line) or faction:<id> (your faction's members), at most "
            f"{PLAYER_MAX_CHARS} characters. Talk binds nothing, what you do counts; others may bluff "
            "as you may. The harness caps how much you say on your own (a few lines per game month) "
            "and how long two LLM countries go back and forth before one of them has to act"
            f"{' (replies to the person are free)' if self.person else ''}; a line over a cap, or one "
            "that states as a fact what nothing shown backs, comes back to you as not sent.")
        if role in ("chat", "quick"):
            body = (
                "\n\nYou are woken when someone writes to you directly or to your faction. This "
                "turn's answer is the one they get: nothing follows a line that says you will "
                "answer later. ")
            if role == "chat":
                body += (
                    "Answer from what this prompt shows; open a file only for one fact the question "
                    "needs and the prompt lacks, at most one or two (they are waiting). If a third "
                    "country ought to hear about it, write to it too. For a real look at the war or "
                    "a bigger change of plan, set wants_plan_change: a planning turn follows in the "
                    "background and you need not mention it. Reply with the JSON object the schema "
                    "asks for: messages ([] only if there is really nothing to say), "
                    "wants_plan_change, and optionally rules/drop for a small change you are sure of.")
                if self.person:
                    body += QUIET_HINT
            else:
                body += (
                    "You have no files and no tools in this turn: answer from the prompt alone, "
                    "now. If you don't know a number, don't invent one. Reply with only this JSON "
                    "object: "
                    "{\"messages\": [{\"to\": \"person\", \"text\": \"...\"}], "
                    "\"wants_plan_change\": false}.")
                if self.person:
                    # Rehearsal 6 (12-19): the quick session answered "keep it quiet, dont ping
                    # me" with "got it, radio silence" and had no quiet_days to set.
                    body += QUIET_HINT + QUICK_QUIET
        elif role == "speak":
            body = (
                "\n\nNobody wrote to you this turn: the harness is giving you a moment to write "
                "first, either because something big just happened or because it is time for a "
                "regular look at your neighbours and rivals. Write to whoever you like (one "
                "country privately, your faction, or everyone), or send messages []. You give no "
                "orders in "
                "this turn: set wants_plan_change to get a planning turn. Answer from what the "
                "prompt shows; open a file only when you need a fact it does not give, two or three "
                "at most (a turn that reads the whole folder runs out of turns and says nothing). "
                "Reply with "
                "the JSON object the schema asks for: messages and wants_plan_change.")
        elif role == urgent_lane.ROLE:
            body = urgent_lane.SYSTEM
        else:
            body = (
                "\n\nThis is a planning turn: read what you need, check orders, and stage the rules "
                "you want (add_rule) or put them in the answer's rules; drop what no longer serves. "
                "A play guide (levels, checked numbers, players' opinions) is at look view=guide, "
                "yours to use or ignore. "
                "Reply with the JSON object the schema asks for: rules (added or changed only), "
                "drop, summary (your whole plan in a few sentences), goals (only when you change "
                "them) and messages: whatever you want to write to anyone alongside the plan, or [].")
        extra = f"\n\nBefore the game the person told you:\n{self.instructions}" if self.instructions else ""
        profile = getattr(self, "profile", None)
        if profile is not None:
            who = profile.prompt_text(getattr(self, "base_ai", None), getattr(self, "command_dll", None))
            extra = f"\n\n{who}" + extra
        brief = brief_block(self.brief)
        extra += f"\n\n{brief}" if brief else ""
        return playset_text.fit(common + body) + extra       # the person's own words stay as they are

    def _write_system(self, role: str) -> Path:
        path = self.run_dir / f"system_{self.tag}_{role}.md"
        path.write_text(self.system_text(role), encoding="utf-8")
        return path

    # --- compiling -----------------------------------------------------------------------------

    def _compile(self, tag: str, order: dict) -> dict:
        return baked.compile_order(tag, order, self.channel)

    def _watch(self) -> tuple[str, ...]:
        return (self.person,) if self.person else ()

    def _check_say(self, tag: str, say: dict) -> dict:
        refused: list[str] = []
        tags = getattr(getattr(self.channel, "index", None), "tags", None)
        baked._compile_says({"says": [say]}, tag, tags, self._watch(), refused, [])
        return {"refused": True, "reason": "; ".join(refused)} if refused else {"accepted": True}

    # --- the live channel's routes (#349) -------------------------------------------------------

    def _wire_live(self) -> None:
        """The live queue's results and the live rules: rules with a condition or a repeat that
        the model adds while the game runs are judged here and their orders sent live."""
        from . import live_rules, mb_ops

        items = None
        if self.mod_dir is not None:
            try:
                tables, _ops = mb_ops.load_installed(self.mod_dir, self.tag)
                items = tables.extra.get("cond.items")
            except (OSError, ValueError):
                items = None
        self.live_rules = live_rules.LiveRules(
            self.tag, self.run_dir, fire=self._fire_rule, probe=self._probe_cond,
            plan_off=self._plan_off, items=items, log=self._log)
        from . import picks

        self.live_rules.seat_free = lambda slot, tag=self.tag: picks.seat_free(tag, slot)
        self.delivery.listeners.append(self._on_live_result)
        self.delivery.probe_listeners.append(self._on_probe)
        if self.perception is not None:
            self.perception.listeners.append(self.live_rules.on_batch)
        # a new game day on the lines judges the rules on the judge thread, not only in the
        # tick, which a chat turn or a model call can hold up for minutes (#906)
        self.live_rules.on_day = self._judge_soon

    def _fire_rule(self, rule: dict) -> None:
        rid = str(rule.get("id"))
        if rule.get("goal_review"):
            # A goal review's condition held (#510): it wakes the model, it sends no order.
            with self.reviews._lock:
                review = self.reviews.fired(str(rule["goal_review"]), self._now_date())
                if getattr(self, "live_rules", None) is not None:
                    self.live_rules.drop(rid)   # it ran once: the judge holds it no longer
            if review is not None:
                self._review_due(review, f"its condition {json.dumps(review.get('when'))} holds")
            return
        results = [self.delivery.deliver(order, rid) for order in rule.get("do") or []]
        self.mark("live_rule_fired", rule=rid, results=[r.channel for r in results])
        with self._live_lock:
            self._live_updates.append(("fired", rid, rule, results))

    def _probe_cond(self, item: str, rid: str) -> None:
        self.delivery.probe("cond", {"item": item}, f"cond|{item}", rid)
        self.mark("live_rule_probe", rule=rid, item=item)

    def _plan_off(self, rid: str):
        return self.delivery.probe("plan_off", {"rule": rid}, f"plan_off|{rid}", rid)

    def ask_picks_full(self) -> bool:
        """#1211: the pick probe prints changes only, so ask for one full set once the live
        channel is attached (this responder's picture starts empty) and after each reload it sees
        (the game's changes are then counted from the save's states), and after a run the reader
        rejected for a lost line. True when queued."""
        if not self.live:
            return False
        requester = self.__dict__.setdefault("_picks_full", None)
        if requester is None:
            from .picks import FullRequester

            requester = self._picks_full = FullRequester()
        try:
            from . import surface_page

            rewinds = int(getattr(surface_page.state_for(self.tag), "rewinds", 0) or 0)
        except Exception:  # noqa: BLE001 - no surface layer: the attachment alone
            rewinds = 0
        try:
            from .picks import probe_for

            gaps = int(getattr(probe_for(self.tag), "gaps", 0) or 0)
        except Exception:  # noqa: BLE001 - no reader yet: no gap
            gaps = 0
        try:
            queued = requester.tick(self.delivery, rewinds, gaps)
        except Exception as exc:  # noqa: BLE001 - a request never stops the tick
            self._log(f"responder {self.tag}: picks full set request: {type(exc).__name__}: {exc}")
            return False
        if queued:
            try:
                self.mark("picks_full_asked", rewinds=rewinds, gaps=gaps)
            except AttributeError:      # a responder built without its timeline (tests)
                pass
        return queued

    def ask_owner_sweep(self) -> bool:
        """#1169: ask the game for one owner sweep per session (owner_sweep.py): once the live
        channel is attached, and again after each reload this responder sees. The game's stored
        token makes it one sweep however many responders, or restarts, ask. True when queued."""
        if not self.live:
            return False
        requester = self.__dict__.setdefault("_owner_sweep", None)
        if requester is None:
            from .owner_sweep import Requester

            requester = self._owner_sweep = Requester()
        rewinds = 0
        try:
            from . import surface_page

            rewinds = int(getattr(surface_page.state_for(self.tag), "rewinds", 0) or 0)
        except Exception:  # noqa: BLE001 - no surface layer: the attachment alone
            rewinds = 0
        try:
            queued = requester.tick(self.delivery, rewinds)
        except Exception as exc:  # noqa: BLE001 - a sweep request never stops the tick
            self._log(f"responder {self.tag}: owner sweep request: {type(exc).__name__}: {exc}")
            return False
        if queued:
            try:
                self.mark("owner_sweep_asked", token=requester.sent[0], rewinds=rewinds)
            except AttributeError:      # a responder built without its timeline (tests)
                pass
        return queued

    def probe_after_reload(self) -> bool:
        """#427: an earlier save was loaded (the probe's ``surfbegin`` date went back, so
        ``SurfaceState.rewound``): the probe's numbers belong to a timeline that is gone and a
        weekly run logs only what changed, so post ``surface_probe``; the next day logs a full
        run, which clears ``rewound``. Once per reload (``SurfaceState.rewinds``): a second
        reload before that full run, which loses the flag the first post set, posts again.
        True when it was queued."""
        if not self.live:
            return False
        try:
            from . import surface_page

            state = surface_page.state_for(self.tag)
        except Exception:  # noqa: BLE001 - no surface layer: nothing to probe
            return False
        if not state.rewound or getattr(self, "_surface_reprobed", None) == state.rewinds:
            return False
        try:
            from .surface_probe import OP

            item = self.delivery.probe(OP, {}, f"surface_probe|{state.date}")
        except Exception as exc:  # noqa: BLE001 - a probe never stops the tick
            self._log(f"responder {self.tag}: surface probe after a reload: {type(exc).__name__}: {exc}")
            return False
        if item is None:
            return False
        self._surface_reprobed = state.rewinds
        try:
            self.mark("surface_probe_after_reload", date=state.date)
        except AttributeError:      # a responder built without its timeline (tests)
            pass
        return True

    def _on_probe(self, item, result) -> None:
        ok = getattr(result, "ok", None)
        if item.op == "cond" and self.live_rules is not None and ok is not None:
            self.live_rules.answer(str(item.args.get("item")), int(ok))
            # #357: judge the answer now, on a thread of its own: never on the delivery's ack
            # thread (sending the rule's orders from here would deadlock on it), and not only in
            # the tick, which a model call can hold up for seconds while the game runs on.
            self._judge_soon()
            self.kick.set()
        self.mark("live_probe_ack", op=item.op, args=item.args, rule=item.rule, ok=ok,
                  result=type(result).__name__)

    def _judge_soon(self) -> None:
        """Run live_rules.tick() on the judge thread (one at a time; an answer that comes in
        while it runs gets one more pass)."""
        lock = getattr(self, "_judge_lock", None)
        if lock is None or self.live_rules is None:
            return
        with lock:
            self._judge_pending = True
            thread = self._judge_thread
            if thread is not None and thread.is_alive():
                return
            self._judge_thread = threading.Thread(target=self._run_judge, daemon=True,
                                                  name=f"live-rules-{self.tag}")
            self._judge_thread.start()

    def _run_judge(self) -> None:
        while True:
            with self._judge_lock:
                if not self._judge_pending:
                    self._judge_thread = None
                    return
                self._judge_pending = False
            try:
                self.live_rules.tick()
            except Exception as exc:  # noqa: BLE001 - a rule's check must never end the thread
                self._log(f"responder {self.tag}: live rules: {type(exc).__name__}: {exc}")

    def _on_live_result(self, item, out) -> None:
        with self._live_lock:
            self._live_updates.append(("settled", item.id, item.rule, out))

    def apply_live_updates(self) -> list[str]:
        """Apply the queue's results and the fired rules to the plan (from tick()): a queued
        order that went live leaves the plan (its rule is marked ``delivered: live`` when nothing
        is left), one that was refused stays a plan order, and the model is told."""
        if not hasattr(self, "_live_lock"):
            return []
        with self._live_lock:
            updates, self._live_updates = self._live_updates, []
        if not updates:
            return []
        facts: list[str] = []
        # #361: a plan job's apply holds the plan lock for a minute or more; the tick does not
        # wait for it (on 12-18 it did, 58 s, and the reply waited behind the tick). The updates
        # go back and the next tick tries again.
        if not self._plan_lock.acquire(blocking=False):
            with self._live_lock:
                self._live_updates[:0] = updates
            return []
        try:
            rules = [dict(r) for r in self.plan.get("rules") or [] if isinstance(r, dict)]
            changed = False
            date = self._order_date()
            for update in updates:
                if update[0] == "settled":
                    _kind, item_id, rid, out = update
                    for rule in rules:
                        do = rule.get("do") or []
                        hit = [o for o in do if isinstance(o, dict) and o.get("queued") == item_id]
                        if not hit:
                            continue
                        changed = True
                        if out.channel in ("live", "superseded"):
                            # #516: what went live leaves ``do`` (a relaunch must not run it
                            # again) and is kept, with the date and the ack, in ``done``.
                            plan_readback.record(rule, hit, [out] * len(hit), date)
                            if out.channel == "live" and out.ok and not out.guard:
                                for o in hit:
                                    plan_readback.clear_refused(rule, o)
                            rest = [o for o in do if o not in hit]
                            if rest:
                                rule["do"] = rest
                            else:
                                rule["delivered"] = "live"
                                rule.pop("queued", None)
                        else:
                            rule["do"] = [{k: v for k, v in o.items() if k != "queued"} if o in hit
                                          else o for o in do]
                            if not any(o.get("queued") for o in rule["do"] if isinstance(o, dict)):
                                rule.pop("queued", None)
                            if out.guard:
                                plain = [{k: v for k, v in o.items() if k != "queued"} for o in hit]
                                retry = self._refused(rule, rid, plain, out.text, date, facts)
                                if retry and not rule.get("every_weeks"):
                                    self._rearm(rid, retry)
                        facts.append(f"rule {rule.get('id')}: {out.text}")
                elif update[0] == "fired":
                    _kind, rid, rule_, results = update
                    facts.append(f"rule {rid} fired (live): "
                                 + "; ".join(r.text for r in results))
                    if rule_.get("every_weeks"):
                        # a repeating rule keeps its orders; what went live is recorded (#516)
                        for rule in rules:
                            if str(rule.get("id")) != rid:
                                continue
                            orders = list(rule_.get("do") or [])
                            if plan_readback.record(rule, orders, results, date):
                                changed = True
                            for order, result in zip(orders, results, strict=False):
                                if getattr(result, "guard", False):
                                    self._refused(rule, rid, [order], result.text, date, facts)
                                    changed = True
                                elif getattr(result, "channel", None) == "live" and result.ok:
                                    plan_readback.clear_refused(rule, order)
                    if not rule_.get("every_weeks"):
                        orders = list(rule_.get("do") or [])
                        # Only what went live leaves the plan: an order queued is settled later
                        # (its marker), one refused stays a plan order for the next launch, and
                        # one the game's guard refused also fires again here (#349 review).
                        left, guard = [], []
                        for order, result in zip(orders, results, strict=False):
                            if result.channel == "queued":
                                left.append({**order, "queued": result.item})
                            elif result.channel not in ("live", "superseded"):
                                left.append(order)
                                if result.guard:
                                    guard.append(order)
                        for rule in rules:
                            if str(rule.get("id")) == rid:
                                changed = True
                                plan_readback.record(rule, orders, results, date)
                                for order, result in zip(orders, results, strict=False):
                                    if result.channel == "live" and result.ok and not result.guard:
                                        plan_readback.clear_refused(rule, order)
                                if left:
                                    rule["do"] = left
                                    rule.pop("delivered", None)
                                    if any(o.get("queued") for o in left):
                                        rule["queued"] = True
                                else:
                                    rule["delivered"] = "live"
                        if guard:
                            for rule in rules:
                                if str(rule.get("id")) == rid:
                                    guard = [o for o, r in zip(orders, results, strict=False)
                                             if o in guard and o in self._refused(
                                                 rule, rid, [o], r.text, date, facts)]
                            if guard:
                                self._rearm(rid, guard)
            if changed:
                self._commit_plan({**self.plan, "rules": rules})
        finally:
            self._plan_lock.release()
        for fact in facts:
            self.plan_news.append(fact)
            self._push(f"{self.tag}: {fact}"[:400], "plan", audience="spectate")
        return facts

    def _refused(self, rule: dict, rid: str, orders: list[dict], why: str, date: str | None,
                 facts: list[str]) -> list[dict]:
        """#1172: the game's guard refused ``orders`` of ``rule``. Each refusal is recorded on the
        rule (the planning turn reads it); an order refused twice in a row for the same reason is
        held (out of the rule and the live copy, no longer posted) and the model is told. Returns
        the orders still to be tried."""
        from .picks import seat_of

        retry = []
        for order in orders:
            slot = seat_of(why) if order.get("name") == "hire_advisor" else None
            if slot:
                # #1261: a full slot is not a reason that two tries settle. The rule waits for a
                # seat (live_rules.wait_seat) and the model hears once who holds the slot.
                waits = f"waits for a free seat in {slot}, not sent until one frees up"
                plan_readback.note_refused(rule, order, why, date, waits=waits)
                live_rules = getattr(self, "live_rules", None)
                if live_rules is not None:
                    live_rules.wait_seat(str(rid), slot)
                args = ", ".join(f"{k}={v}" for k, v in (order.get("arguments") or {}).items())
                facts.append(f"rule {rid}: {order.get('name')}({args}) was refused: {why}; it "
                             f"{waits}, or until you change the rule")
                retry.append(order)
                continue
            if plan_readback.note_refused(rule, order, why, date):
                live_rules = getattr(self, "live_rules", None)
                if live_rules is not None:
                    live_rules.hold(str(rid), order)
                args = ", ".join(f"{k}={v}" for k, v in (order.get("arguments") or {}).items())
                facts.append(f"rule {rid}: {order.get('name')}({args}) was refused by the game "
                             f"{plan_readback.REFUSALS_HELD} times in a row ({why}); it is held "
                             "and will not be sent again unless you give it again")
                try:
                    self.mark("live_rule_order_held", rule=rid, order=order.get("name"))
                except AttributeError:      # a responder built without its timeline (tests)
                    pass
            else:
                retry.append(order)
        return retry

    def _rearm(self, rid: str, orders: list[dict]) -> None:
        live_rules = getattr(self, "live_rules", None)
        if live_rules is not None and live_rules.rearm(str(rid), orders):
            try:
                self.mark("live_rule_rearmed", rule=rid, orders=[o.get("name") for o in orders])
            except AttributeError:      # a responder built without its timeline (tests)
                pass

    def _commit_plan(self, plan: dict) -> list[str]:
        """Compile, install (the files the next launch reads) and save ``plan``. Only the plan
        files: the live op tables are never reinstalled mid-run (#349: a changed table would
        change what every op number means). While the game runs those files wait for the next
        launch, so they are written in the background (plan_commit, #595: 13 to 40 s a turn) and
        what the compile left out reaches the next plan prompt; this returns at once."""
        # #516: an order a later one replaced, from any rule, is no longer in force
        plan = {**plan, "rules": plan_readback.dedupe([dict(r) if isinstance(r, dict) else r
                                                       for r in plan.get("rules") or []])}
        self.plan = plan
        committer = getattr(self, "_committer", None)
        if self.live and committer is not None:
            committer.submit(json.loads(json.dumps(plan)))
            return []
        return self._write_plan_files(plan)

    def _write_plan_files(self, plan: dict) -> list[str]:
        compiled = baked.compile_plan(plan, self.tag, self.channel, self._watch())
        if self.mod_dir is not None:
            baked.install(compiled, self.mod_dir, self.tag)
            if self.live:
                baked.write_live_files(self.mod_dir, self.tag,
                                       getattr(self.channel, "index", None), plan)
        baked.save(self.run_dir, plan, compiled)
        return compiled.refused

    # --- the plan: deliver, install, save ------------------------------------------------------

    def apply(self, host: tools.ToolHost, why: str = "") -> list[str]:
        """Deliver and install what ``host`` staged this turn. Returns one line per thing that
        happened (delivered live, queued, held as a live rule, into the plan, refused), the
        follow-up's facts. It never waits for an ack longer than baked.QUICK_ACK_S (#349)."""
        changes = host.changes()
        report = [f"refused: {r}" for r in host.refused]
        if not (changes["rules"] or changes["drop"] or changes["say"]):
            return report
        from . import live_routes

        live_rules = getattr(self, "live_rules", None)
        with self._plan_lock:
            rules: list[dict] = []
            for rule in changes["rules"]:
                rid = str(rule.get("id"))
                if live_rules is not None and live_rules.held(rid):
                    live_rules.drop(rid)       # replaced: the new version is judged below
                if baked.live_eligible(rule) and rule.get("do"):
                    if live_rules is not None and live_rules.is_launched(rid):
                        # the mod still runs the launched version of this id (a `when` or a
                        # repeat): switch it off (op 26), or it fires later over this one
                        live_rules.drop(rid)
                        report.append(f"rule {rid}: the launch plan's version is switched off "
                                      "(live)")
                    # Through Delivery even when the channel is not ready: its fallback to the
                    # plan is then logged (deliver.jsonl and the console) like any other.
                    kept, results = baked.deliver_rule(self.delivery, rule)
                    report += [f"rule {rid}: {r.text}" for r in results]
                    if isinstance(kept, dict):
                        plan_readback.record(kept, rule.get("do") or [], results, self._order_date())
                    rules.append(kept)
                elif live_rules is not None:
                    hidden = [o.get("name") for o in rule.get("do") or []
                              if not isinstance(live_routes.route_order(
                                  str(o.get("name")), o.get("arguments")), live_routes.Live)]
                    why_not = (f"{', '.join(hidden)} cannot go live" if hidden
                               else live_rules.check(rule))
                    if why_not:
                        report.append(f"rule {rid}: refused while the game runs: {why_not}")
                        continue
                    if live_rules.is_launched(rid):
                        # the mod runs the launched version: switch it off (op 26), then judge
                        # the new one here
                        live_rules.drop(rid)
                        report.append(f"rule {rid}: the launch plan's version is switched off "
                                      "(live)")
                    live_rules.add(rule)
                    report.append(f"rule {rid}: {live_routes.CONDITIONAL_TEXT}")
                    rules.append({**rule, "live": True})
                else:
                    report.append(f"rule {rid}: goes into the plan; it takes effect at the "
                                  "next launch (it has a condition or repeats, so the game checks "
                                  "it every hour)")
                    rules.append(rule)
            for rid in changes["drop"]:
                if live_rules is not None:
                    gone = live_rules.drop(str(rid))
                    report.append(f"rule {rid}: dropped now (live); what it already did stays"
                                  if gone != "unknown" else
                                  f"rule {rid}: dropped from the plan (it was not running)")
                else:
                    report.append(f"rule {rid}: dropped from the plan (from the next launch)")
            says = {str(s.get("id")): s for s in self.plan.get("says") or [] if isinstance(s, dict)}
            for say in changes["say"]:
                says[str(say.get("id"))] = say
                report.append(f"say {say.get('id')}: staged into the plan (next launch"
                              + ("; not available while the game runs: localisation is read at "
                                 "launch)" if self.live else ")"))
            plan = {**self.plan,
                    "rules": baked.merge_rules(self.plan.get("rules") or [], rules, changes["drop"]),
                    "says": list(says.values())}
            report += [f"left out of the plan: {r}" for r in self._commit_plan(plan)]
        self.policy.record_act(self.tag, why or "plan revised", self._date())
        self._push(f"{self.tag}: " + "; ".join(report)[:400], "plan", audience="spectate")
        return report

    # --- the front intents (#530) ---------------------------------------------------------------

    #: A save older than this many game hours does not say where the divisions stand now
    #: (micro/assist.py FRESH_DAYS, the same hazard): no unit orders from it.
    FRONT_SAVE_HOURS = 240

    def _own_divisions(self) -> list | None:
        """The own divisions of the newest save the sight has read; None before the first, and
        when that save is more than FRONT_SAVE_HOURS behind the game. None too while a save is
        still being read after ``tools.LOOK_BOUND_S`` (#631: front_intent asks from the tool
        server); the read goes on and a later call takes it."""
        from . import watch as watch_mod

        own = getattr(self.sight, "own", None) if getattr(self, "sight", None) is not None else None
        observer = getattr(own, "observer", None)
        if observer is None:
            return None
        pic = self._picture_bounded(own, observer)
        if pic is None:
            return None
        saved, now = watch_mod.game_hour(pic.date), self._front_now()[1]
        if saved is None or now is None or now - saved > self.FRONT_SAVE_HOURS:
            return None
        return list(pic.own)

    def _picture_bounded(self, own, observer):
        """``observer.picture``, which reads a new save first, waited for at most
        ``tools.LOOK_BOUND_S``; None while it runs."""
        pending = getattr(self, "_pending_picture", None)
        if pending is None or not pending[0].is_alive():
            box: dict = {}

            def run() -> None:
                try:
                    box["pic"] = observer.picture(own._state())
                except Exception as exc:  # noqa: BLE001 - raised in the caller's thread
                    box["error"] = exc

            pending = (threading.Thread(target=run, daemon=True, name=f"picture-{self.tag}"), box)
            pending[0].start()
        thread, box = pending
        thread.join(tools.LOOK_BOUND_S)
        if thread.is_alive():
            self._pending_picture = pending
            return None
        self._pending_picture = None
        if "error" in box:
            raise box["error"]
        return box.get("pic")

    def _map_layer(self):
        own = getattr(self.sight, "own", None) if getattr(self, "sight", None) is not None else None
        return getattr(own, "layer", None)

    def _front_standing(self) -> dict[str, str]:
        """The plan's front orders, state -> order (the intents' own are the desk's to know)."""
        out: dict[str, str] = {}
        for rule in (getattr(self, "plan", None) or {}).get("rules") or []:
            for order in (rule.get("do") or []) if isinstance(rule, dict) else []:
                args = order.get("arguments") if isinstance(order, dict) else None
                if (isinstance(args, dict) and order.get("name") == "set_front_order"
                        and str(args.get("state", "")).isdigit()):
                    out[str(args["state"])] = str(args.get("order"))
        return {k: v for k, v in out.items() if v != "clear"}

    def _front_now(self) -> tuple[str | None, int | None]:
        """``(date, hour)``: the hour from game.log's newest stamp. With a log and no stamp in
        its tail the hour is not known (None), never the day's midnight: the controller's caps
        are counted per hour."""
        from . import watch as watch_mod

        log = self._game_log()
        date = self._order_date()
        if log:
            return date, watch_mod.log_hour(log)
        return date, watch_mod.game_hour(date)

    def _probe_rows(self, name: str, mark: str) -> list:
        """The rows added to a probe file since ``mark``: each line's JSON (None when it is not)."""
        path, seen = self.run_dir / name, self.run_dir / mark
        try:
            offset = int(seen.read_text(encoding="utf-8").strip() or 0)
        except (OSError, ValueError):
            offset = 0
        try:
            with path.open("rb") as handle:
                if offset > handle.seek(0, 2):
                    offset = 0              # a new file under the old mark: read it from its start
                handle.seek(offset)
                data = handle.read()
        except OSError:
            return []
        end = data.rfind(b"\n")
        if end < 0:
            return []
        # the mark first: a crash mid-call must not state the same intent again at the restart
        seen.write_text(str(offset + end + 1), encoding="utf-8")
        rows = []
        for line in data[:end].decode("utf-8", "replace").splitlines():
            if not line.strip():
                continue
            try:
                rows.append(json.loads(line))
            except ValueError:
                rows.append(None)
        return rows

    def order_probe(self) -> threading.Thread | None:
        """New rows of ORDER_PROBE_FILE, given in order on one side thread (a command route may
        wait for a save). While one batch runs, later rows wait in the file."""
        if os.environ.get(ORDER_PROBE_ENV) != "1":
            return None
        last = getattr(self, "_order_probe_thread", None)
        if last is not None and last.is_alive():
            return last
        rows = self._probe_rows(ORDER_PROBE_FILE, ORDER_PROBE_SEEN)
        if not rows:
            return None
        self._order_probe_thread = threading.Thread(
            target=lambda: [self._probe_order(row) for row in rows], daemon=True,
            name=f"order-probe-{self.tag}")
        self._order_probe_thread.start()
        return self._order_probe_thread

    def _probe_order(self, row) -> None:
        order = row.get("order") if isinstance(row, dict) else None
        answer = {"id": row.get("id") if isinstance(row, dict) else None, "tag": self.tag,
                  "order": order, "ok": False, "date": self._now_date()}
        if not isinstance(order, dict) or not order.get("name"):
            answer["text"] = "not an order row"
        else:
            route = (getattr(self, "desk_routes", None) or {}).get(DESK_ORDERS.get(order["name"]))
            try:
                got = route(order) if route is not None else self.delivery.deliver(order)
                answer.update(ok=bool(got.ok), channel=got.channel, guard=bool(got.guard),
                              pending=bool(got.pending), text=got.text)
            except Exception as exc:  # noqa: BLE001 - the answer says what failed
                answer["text"] = f"{type(exc).__name__}: {exc}"
        self._log(f"responder {self.tag}: order probe {answer['id']}: "
                  f"{'ok' if answer['ok'] else 'not ok'}: {answer['text']}")
        with (self.run_dir / ORDER_PROBE_OUT).open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(answer, sort_keys=True, default=str) + "\n")

    def front_probe(self) -> list[dict]:
        """New rows of FRONT_PROBE_FILE, each given to the front desk as one ``front_intent``
        call; the answers, appended to FRONT_PROBE_OUT. Nothing without the desk. A row that is
        not a front intent call is answered as refused, never run as anything else."""
        fronts = getattr(self, "fronts", None)
        if fronts is None:
            return []
        answers = []
        for row in self._probe_rows(FRONT_PROBE_FILE, FRONT_PROBE_SEEN):
            args = row.get("front_intent") if isinstance(row, dict) else None
            if not isinstance(args, dict):
                ok, text = False, "not a front_intent row"
            elif str(row.get("tag", self.tag)).upper() != self.tag:
                continue
            else:
                ok, text = fronts.call(args)
            answer = {"id": row.get("id") if isinstance(row, dict) else None, "tag": self.tag,
                      "ok": bool(ok), "text": text}
            answers.append(answer)
            self._log(f"responder {self.tag}: front intent probe: "
                      f"{'ok' if ok else 'refused'}: {text.splitlines()[0] if text else ''}")
            with (self.run_dir / FRONT_PROBE_OUT).open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(answer, sort_keys=True) + "\n")
        return answers

    def fronts_tick(self) -> threading.Thread | None:
        """The tactical controller's pass, on a side thread (it may read a new save): one at a
        time, and only while an intent has unit orders owed or is in its hold."""
        fronts = getattr(self, "fronts", None)
        last = getattr(self, "_fronts_thread", None)
        if last is not None and last.is_alive():
            return last         # asked first: the pass has the desk's lock while it posts (#1521)
        if fronts is None or not fronts.controller.available() \
                or not (fronts.owed() or fronts.holding()):
            return None

        def run() -> None:
            try:
                rows = fronts.tick()
                posted = sum(1 for r in rows if str(r.get("what", "")).startswith("posted"))
                if posted:
                    self._log(f"responder {self.tag}: front intents: {posted} unit order(s) posted")
                back = sum(1 for r in rows if r.get("what") == "re-ordered")
                if back:
                    self._log(f"responder {self.tag}: front intents: {back} division(s) ordered "
                              "back to their destination (hold)")
            except Exception as exc:  # noqa: BLE001 - the controller must never kill its thread
                self._log(f"responder {self.tag}: front intents: {type(exc).__name__}: {exc}")

        thread = threading.Thread(target=run, daemon=True, name=f"fronts-{self.tag}")
        self._fronts_thread = thread
        thread.start()
        return thread

    def standing_tick(self) -> threading.Thread | None:
        """The air and navy standing orders' pass (#1084, airnavy_cmd.keep), on a side thread
        (it may ask for a save): one at a time, only for a tag whose route has claims."""
        from . import airnavy_cmd

        route = airnavy_cmd.BOOKS.get(self.tag.upper())
        if route is None:
            return None
        # #1557: an order waiting for its read-back and a deploy waiting for its wing (#1503)
        # bring the pass on too, not only a claim
        wants = getattr(route, "wants_pass", None)
        if not (wants() if callable(wants) else getattr(getattr(route, "book", None), "claims", None)):
            return None
        last = getattr(self, "_standing_thread", None)
        if last is not None and last.is_alive():
            return last

        def run() -> None:
            try:
                for line in airnavy_cmd.keep(self.tag):
                    self._log(f"responder {self.tag}: standing orders: {line}")
                # #1459: what the game's AI undid, and what was done, goes to the LLM in plain
                # words (its next prompt), not only into the view it may not open
                for line in getattr(route, "take_news", list)():
                    self.plan_news.append(f"standing orders: {line}")
                    self._standing_note(line)
            except Exception as exc:  # noqa: BLE001 - the pass must never kill its thread
                self._log(f"responder {self.tag}: standing orders: {type(exc).__name__}: {exc}")

        thread = threading.Thread(target=run, daemon=True, name=f"standing-{self.tag}")
        self._standing_thread = thread
        thread.start()
        return thread

    #: How many of the standing pass's lines a planning prompt carries (the newest).
    STANDING_NEWS_MAX = 12
    # (what a responder put together without __init__, as some tests do, starts from)
    standing_news: list[tuple[int, str]] | tuple = ()
    _standing_n = _standing_shown = 0
    _standing_lock = threading.Lock()

    def _standing_note(self, line: str) -> None:
        with self._standing_lock:
            self._standing_n += 1
            self.standing_news = [*self.standing_news,
                                  (self._standing_n, line)][-self.STANDING_NEWS_MAX:]

    def _standing_news_text(self, told) -> str:
        """What the standing pass found that no finished planning turn has shown yet (#1459);
        '' for nothing."""
        if not told:
            return ""
        lost = told[0][0] - self._standing_shown - 1
        return ("\nYour wing and fleet orders since your last planning turn"
                + (f" ({lost} earlier ones left out)" if lost > 0 else "") + ": "
                + "; ".join(line for _n, line in told))

    def raid_hold_tick(self) -> threading.Thread | None:
        """#1120: renew the command DLL's hold on this country's raid AI, on a side thread (the
        post waits for its ack). The DLL lets the country go by itself when renewals stop."""
        from . import deskcmd

        keep = deskcmd.RAID_HOLDS.get(self.tag.upper())
        if keep is None:
            return None
        last = getattr(self, "_raid_hold_thread", None)
        if last is not None and last.is_alive():
            return last

        def run() -> None:
            try:
                said = keep()
                if said:
                    self._log(f"responder {self.tag}: {said}")
            except Exception as exc:  # noqa: BLE001 - the hold must never kill its thread
                self._log(f"responder {self.tag}: raid AI hold: {type(exc).__name__}: {exc}")

        return _one_at_a_time(self, "_raid_hold_thread", f"raidhold-{self.tag}", run)

    def raid_warn_tick(self) -> threading.Thread | None:
        """#1502: on a side thread, the newest save's raids on this country (deskcmd.RAID_WARNS),
        and wake the LLM with each new one as the game's "Incoming Raids Detected" alert does a
        person. The game's daily read is the raidsweep thread's (raid_sweep_once); without that
        thread this side thread does it too."""
        from . import deskcmd

        warn = deskcmd.RAID_WARNS.get(self.tag.upper())
        if warn is None:
            return None
        last = getattr(self, "_raid_warn_thread", None)
        if last is not None and last.is_alive():
            return last
        date = self._now_date()

        sweep = deskcmd.RAID_SWEEPS.get(self.tag.upper())
        swept = getattr(self, "_raid_sweep_thread", None)
        if sweep is not None and swept is not None and swept.is_alive():
            sweep = None                        # the raidsweep thread reads the game (W1b)

        def run() -> None:
            try:
                alerts, note = warn(date)
                if sweep is not None:           # no raidsweep thread: the tick's read, as before
                    more, more_note = sweep(date, now=lambda: log_date(self._game_log())
                                            if self._game_log() else None)   # #1616
                    alerts = list(alerts) + list(more)
                    note = "; ".join(n for n in (note, more_note) if n)
                if note:
                    self._log(f"responder {self.tag}: {note}")
                if alerts:
                    self.fast_wake(alerts)
            except Exception as exc:  # noqa: BLE001 - the read must never kill its thread
                self._log(f"responder {self.tag}: incoming raids: {type(exc).__name__}: {exc}")

        thread = threading.Thread(target=run, daemon=True, name=f"raidwarn-{self.tag}")
        self._raid_warn_thread = thread
        thread.start()
        return thread

    def raid_sweep_once(self) -> list:
        """#1502 W1b: the game's daily read of the raids on this country (deskcmd.RAID_SWEEPS),
        with the wake it brings, then the save read on its own side thread (raid_warn_tick).
        Run by the raidsweep thread, so a plan job or a long tree read in the tick does not hold
        it: in W1b the tick ran it, and SPR went 7.10 to 7.12 without a read while it planned."""
        from . import deskcmd

        sweep = deskcmd.RAID_SWEEPS.get(self.tag.upper())
        if sweep is None:
            return []
        # game.log's date only: the tree's stands still while it builds, and before the first
        # game day is logged there is nothing to read for (W1b read one "1936-01-01")
        date = (log_date(self._game_log()) if self._game_log() else None) \
            or getattr(self, "_log_date_seen", None)
        route = getattr(sweep, "__self__", sweep)      # the RaidRoute the read is a method of
        before = getattr(route, "_warned_day", None)
        began = time.monotonic()
        # #1616: and again once the game has answered, which dates the answer if the day turned
        alerts, note = sweep(date, now=lambda: log_date(self._game_log())
                             if self._game_log() else None)
        took = time.monotonic() - began
        if note:
            self._log(f"responder {self.tag}: {note}")
        gap = self._raid_gap(before, getattr(route, "_warned_day", None), began, took,
                             getattr(route, "post_s", None))
        if gap:
            self._log(f"responder {self.tag}: {gap}")
        woke = self.fast_wake(alerts) if alerts else []
        warn = time.monotonic()
        self.raid_warn_tick()
        self._raid_last = (began, took, time.monotonic() - warn)
        return woke

    def _raid_gap(self, before: str | None, after: str | None, began: float, took: float,
                  post_s: float | None) -> str:
        """#1610: U1599A missed the daily read of the raids on 2 or 3 game days per seat in the
        opening weeks (270 game days an hour, 13 s a day, while tree builds took up to 117 s),
        and the log could not say why. When a read follows the last one by more than a game day,
        the line says which days went unread and where the time went: since the last read began,
        what that one took (the game's answer within it, and the save read after it), and how
        late this thread woke from its RAID_SWEEP_S wait (a thread that wakes late did not get to
        run: the process was busy elsewhere)."""
        if not before or not after or after <= before:
            return ""
        from . import game_calendar

        try:
            days = game_calendar.days_between(before, after) - 1
        except (TypeError, ValueError):
            return ""
        if days < 1:
            return ""
        first, last = game_calendar.add_days(before, 1), game_calendar.add_days(after, -1)
        missed = first if days == 1 else f"{first} to {last}"
        prev = getattr(self, "_raid_last", None)
        since = f"{began - prev[0]:.1f} s" if prev else "?"
        then = (f"it took {prev[1]:.1f} s, and the save read after it {prev[2]:.1f} s"
                if prev else "no read before it in this process")
        late = getattr(self, "_raid_woke_late", None)
        return (f"incoming raids: {days} game day(s) not read ({missed}): the last read began "
                f"{since} before this one ({then}); this one took {took:.1f} s"
                + (f", the game's answer {post_s:.1f} s of it" if post_s is not None else "")
                + (f"; this thread woke {late:.1f} s late from its {RAID_SWEEP_S:.0f} s wait"
                   if late is not None else ""))

    def start_raid_sweep(self) -> Responder:
        """#1502 W1b: the raidsweep thread (``raidsweep-<TAG>``): every RAID_SWEEP_S, the game's
        date, and on a new day one read (a post, a wait for the ack, a line to parse), until
        ``close()``. Started with the leases."""
        from . import deskcmd

        last = getattr(self, "_raid_sweep_thread", None)
        if (last is not None and last.is_alive()) or self.tag.upper() not in deskcmd.RAID_SWEEPS:
            return self

        def run() -> None:
            while True:
                slept = time.monotonic()
                if self._stopping.wait(RAID_SWEEP_S):
                    break
                self._raid_woke_late = max(0.0, time.monotonic() - slept - RAID_SWEEP_S)
                try:
                    self.raid_sweep_once()
                except Exception as exc:  # noqa: BLE001 - the read must never kill its thread
                    self._log(f"responder {self.tag}: incoming raids: {type(exc).__name__}: {exc}")

        self._raid_sweep_thread = threading.Thread(target=run, daemon=True,
                                                   name=f"raidsweep-{self.tag}")
        self._raid_sweep_thread.start()
        return self

    def ai_filter_tick(self) -> threading.Thread | None:
        """#1275: send or renew the command DLL's AI filter list (the fleets and wings the LLM
        holds), on a side thread (the post waits for its ack). The DLL gives the units back to the
        game's AI by itself when renewals stop."""
        from . import deskcmd

        route = deskcmd.AI_FILTERS.get(self.tag.upper())
        if route is None:
            return None
        last = getattr(self, "_ai_filter_thread", None)
        if last is not None and last.is_alive():
            return last

        def run() -> None:
            try:
                said = route.keep_filter()
                if said and said != getattr(self, "_ai_filter_said", ""):     # tried again in 5 s (#1477)
                    self._log(f"responder {self.tag}: {said}")
                    self._ai_filter_said = said
            except Exception as exc:  # noqa: BLE001 - the filter must never kill its thread
                self._log(f"responder {self.tag}: AI filter: {type(exc).__name__}: {exc}")

        return _one_at_a_time(self, "_ai_filter_thread", f"aifilter-{self.tag}", run)

    def lease_beat(self) -> None:
        """#1458: start what keeps the command DLL's leases: the raid AI hold, the filter list,
        the watch of the requests that list holds (the hold is given up when the watch has not
        come round for requestcmd.WATCH_S) and the project hold. Each posts only when it is due."""
        for what, renew in (("raid AI hold", self.raid_hold_tick), ("AI filter", self.ai_filter_tick),
                            ("the person's requests", self.request_tick),
                            ("project hold", self.project_hold_tick)):
            if self._stopping.is_set():
                return
            try:
                renew()
            except Exception as exc:  # noqa: BLE001 - one lease must never stop the others
                self._log(f"responder {self.tag}: {what}: {type(exc).__name__}: {exc}")

    def start_leases(self) -> Responder:
        """#1458: keep the DLL's leases from a thread of their own (``leases-<TAG>``), until
        ``close()``. The tick starts the renewals at its end, and a tick that applies a batch of
        wing orders takes minutes where a lease lasts 180 s: in the game of 2027-01-01 the raid AI
        hold was out for 7 to 23% of the time and the hold on requests for 10 to 29%."""
        last = getattr(self, "_lease_thread", None)
        if last is not None and last.is_alive():
            return self

        def run() -> None:
            while not self._stopping.wait(LEASE_BEAT_S):
                self.lease_beat()

        self._lease_thread = threading.Thread(target=run, daemon=True, name=f"leases-{self.tag}")
        self._lease_thread.start()
        return self.start_raid_sweep()

    def launch_sends(self):
        """The requests of the launch plan's rules (launch_sends.py, #1474), or None when no
        command route of this game sends requests."""
        from . import deskcmd
        from .launch_sends import LaunchSends

        routes = getattr(getattr(self, "delivery", None), "command_routes", None) or {}
        if deskcmd.STEER_ORDER not in routes:
            return None
        sends = self.__dict__.get("_launch_sends")
        if sends is None:
            sends = self._launch_sends = LaunchSends(
                self.tag, self.delivery.deliver, lambda: list(self.plan.get("rules") or []))
        return sends

    def launch_sends_tick(self, lines=()) -> threading.Thread | None:
        """Take the launch rules that ``lines`` say have fired, and send what is due, on a side
        thread: each waits for an ack, and some for a save."""
        sends, last = self.launch_sends(), self.__dict__.get("_launch_sends_thread")
        if sends is not None:
            sends.see(lines)
        if last is not None and last.is_alive():
            return last
        if sends is None or not sends.due():
            return None

        def run() -> None:
            try:
                for said in sends.tick():
                    self._log(f"responder {self.tag}: {said}")
                    self._late_news.append(said)
            except Exception as exc:  # noqa: BLE001 - a request must never kill its thread
                self._log(f"responder {self.tag}: launch plan requests: {type(exc).__name__}: {exc}")

        thread = threading.Thread(target=run, daemon=True, name=f"launch-sends-{self.tag}")
        self._launch_sends_thread = thread
        thread.start()
        return thread

    def sent_requests_tick(self) -> threading.Thread | None:
        """#1475: what became of the requests this country sent, on a side thread (it reads a save)."""
        from . import sent_requests

        sent, last = sent_requests.SENT.get(self.tag.upper()), self.__dict__.get("_sent_thread")
        if sent is None or (last is not None and last.is_alive()):
            return last

        def run() -> None:
            try:
                for said in sent.tick(str(self._now_date() or self._date() or "")):
                    self._log(f"responder {self.tag}: {said}")
                    self._late_news.append(said)
            except Exception as exc:  # noqa: BLE001 - a request must never kill its thread
                self._log(f"responder {self.tag}: requests sent: {type(exc).__name__}: {exc}")

        thread = threading.Thread(target=run, daemon=True, name=f"sent-requests-{self.tag}")
        self._sent_thread = thread
        thread.start()
        return thread

    def request_tick(self) -> threading.Thread | None:
        """#1294, #1329: take in the requests held for this country, on a side thread (an answer
        waits for its ack, and some terms for a save), and wake the LLM for those it must answer."""
        from . import deskcmd

        route = deskcmd.REQUEST_HOLDS.get(self.tag.upper())
        if route is None:
            return None
        last = getattr(self, "_request_thread", None)
        if last is not None and last.is_alive():
            return last

        def run() -> None:
            try:
                today = str(self._now_date() or self._date() or "")
                for news in route.watch(today):
                    self._log(f"responder {self.tag}: {news.text}")
                    if news.wake:
                        self.fast_wake([alerts_mod.Alert("person_request", alerts_mod.URGENT if news.urgent
                                                         else alerts_mod.WAKE, self.tag,
                                                         news.text, today, news.key)])
                    else:
                        self._late_news.append(news.text)
            except Exception as exc:  # noqa: BLE001 - a request must never kill its thread
                self._log(f"responder {self.tag}: the person's requests: {type(exc).__name__}: {exc}")

        return _one_at_a_time(self, "_request_thread", f"requests-{self.tag}", run)

    def project_hold_tick(self) -> threading.Thread | None:
        """#1293: while the LLM changes a special project facility, keep the game's AI off it, on a
        side thread; what ended or started wakes the LLM."""
        from . import projectcmd

        route = projectcmd.ROUTES.get(self.tag.upper())
        if route is None or not (route.changes or route.held):
            return None
        last = getattr(self, "_project_hold_thread", None)
        if last is not None and last.is_alive():
            return last

        def run() -> None:
            try:
                for said in route.keep_hold(self._date()):
                    self._log(f"responder {self.tag}: {said}")
                    self.queue_plan(GAME_NEWS + said)
            except Exception as exc:  # noqa: BLE001 - the hold must never kill its thread
                self._log(f"responder {self.tag}: project hold: {type(exc).__name__}: {exc}")

        return _one_at_a_time(self, "_project_hold_thread", f"projecthold-{self.tag}", run)

    def template_tick(self) -> threading.Thread | None:
        """#1233: collect what a division template's price still wants, and look at a newer save for
        the templates ordered, on a side thread (a save may have to be asked for)."""
        from . import templatecmd

        if templatecmd.ROUTES.get(self.tag.upper()) is None:
            return None
        last = getattr(self, "_template_thread", None)
        if last is not None and last.is_alive():
            return last

        def run() -> None:
            try:
                templatecmd.tick(self.tag)
            except Exception as exc:  # noqa: BLE001 - the tick must never kill its thread
                self._log(f"responder {self.tag}: division templates: {type(exc).__name__}: {exc}")

        thread = threading.Thread(target=run, daemon=True, name=f"templates-{self.tag}")
        self._template_thread = thread
        thread.start()
        return thread

    def trade_tick(self) -> threading.Thread | None:
        """#1244: the purchases ordered against a newer save, on a side thread. One the game cut is
        told with the next news."""
        from . import tradecmd

        if tradecmd.ROUTES.get(self.tag.upper()) is None:
            return None
        last = getattr(self, "_trade_thread", None)
        if last is not None and last.is_alive():
            return last

        def run() -> None:
            try:
                self._late_news.extend(tradecmd.tick(self.tag))
            except Exception as exc:  # noqa: BLE001 - tried again at the next save
                self._log(f"responder {self.tag}: trade: {type(exc).__name__}: {exc}")

        thread = threading.Thread(target=run, daemon=True, name=f"trade-{self.tag}")
        self._trade_thread = thread
        thread.start()
        return thread

    def waiting_tick(self) -> threading.Thread | None:
        """#1223: launch orders that needed a save, once one has been read, on a side thread (they
        may go out live). What came of them is told with the next news."""
        from . import plan_waiting

        last = getattr(self, "_waiting_thread", None)
        if last is not None and last.is_alive():
            return last
        if self.run_dir is None or not (Path(self.run_dir) / plan_waiting.FILE).exists():
            return None

        def run() -> None:
            try:
                for line in plan_waiting.settle(self):
                    self._log(f"responder {self.tag}: {line}")
                    self._late_news.append(line)
            except Exception as exc:  # noqa: BLE001 - tried again at the next tick
                self._log(f"responder {self.tag}: launch orders that wait for a save: "
                          f"{type(exc).__name__}: {exc}")

        thread = threading.Thread(target=run, daemon=True, name=f"waiting-{self.tag}")
        self._waiting_thread = thread
        thread.start()
        return thread

    # --- the watch list (#496) ------------------------------------------------------------------

    def watch_tick(self, wait: bool = False) -> threading.Thread | None:
        """Start the due watches (at most watch.PER_TICK) on a side thread, so a slow or absent
        channel never holds the tick; none while the last batch still runs."""
        if self.watch is None:
            return None
        last = self._watch_thread
        if last is not None and last.is_alive():
            return None
        from . import watch as watch_mod

        # The newest game.log hour; when the tail cannot be read, the last one read (never the
        # tick's day-old date: an hour that runs back reads as a reload and makes all due).
        hour = watch_mod.log_hour(self._game_log()) if self._game_log() else None
        if hour is None:
            hour = self._watch_hour
            if hour is None:
                hour = watch_mod.game_hour(self._date())
        elif self._watch_hour is not None and hour < self._watch_hour \
                and self._watch_hour - hour < 24:
            hour = self._watch_hour              # a stale tail, not a reload
        self._watch_hour = hour
        due = self.watch.due(hour)
        if not due:
            return None
        thread = threading.Thread(target=self._run_watches, args=(due, hour), daemon=True,
                                  name=f"watch-{self.tag}")
        self._watch_thread = thread
        thread.start()
        if wait:
            thread.join()
        return thread

    def _run_watches(self, due, hour: int) -> None:
        for entry in due:
            started = self.clock()
            try:
                answer = self.live_sight.look(entry.subject, facets=entry.facets or None)
            except Exception as exc:  # noqa: BLE001 - a watch must never kill its thread
                answer = {"error": f"{type(exc).__name__}: {exc}"}
            took = self.clock() - started
            if not isinstance(answer, dict):
                answer = {"error": str(answer)}
            ok = "error" not in answer and answer.get("live") is not False
            try:
                if ok:
                    self.watch.record(entry, hour, answer)
                else:
                    self.watch.miss(entry, hour, answer)
            except OSError as exc:              # watch.json not written; the next entry still runs
                self._log(f"responder {self.tag}: watch {entry.id}: list not saved: {exc}")
            self._log(f"responder {self.tag}: watch {entry.id} ({entry.subject}): "
                      f"{'live' if ok else 'not live'} in {took:.2f} s"
                      + (f", as of {answer.get('as_of')}" if ok
                         else f": {answer.get('error') or answer.get('why')}"))
        try:
            from . import watch as watch_mod

            path = self.tree_dir / watch_mod.VIEW_FILE
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(self.watch.page(), encoding="utf-8")
        except OSError as exc:
            self._log(f"responder {self.tag}: watch page not written: {exc}")

    # --- helpers -------------------------------------------------------------------------------

    def _date(self) -> str | None:
        return getattr(self.news, "date", None)

    def _fresh(self, *, demand: bool) -> bool:
        """Ask for a fresh save when one is due (#1082): never raises, never waits."""
        fresh = getattr(self, "fresh_save", None)
        if fresh is None or fresh.effective == "off" or (not demand and fresh.effective != "weekly"):
            return False
        try:
            now = self._now_date() or self._date() or ""
            if not demand:
                if not now or now[:10] == getattr(self, "_fresh_day", ""):
                    return False                     # weekly: looked at once a game day
                self._fresh_day = now[:10]
            # the newest save in the saves folder, whatever wrote it (#1199: this called a
            # LiveLink method the Responder does not have, and failed every time)
            return fresh.maybe(fresh.newest_date(), now, demand=demand)
        except Exception as exc:  # noqa: BLE001 - a save not asked for leaves the old one
            self._swallowed("fresh save", exc)
            return False

    def _swallowed(self, where: str, exc: BaseException) -> None:
        """Log an exception a helper swallows. The same one (where, type, text) is logged its first
        ``REPEAT_WARN - 1`` times, then one WARNING says it keeps failing and it is only counted:
        in ``failures.json`` in the run folder, which runhealth reports (#1199: one failed 636
        times in V1-B and nobody saw it)."""
        text = f"{where}: {type(exc).__name__}: {exc}"
        counts = self.__dict__.setdefault("_failures", {})
        row = counts.setdefault(text, {"where": where, "error": f"{type(exc).__name__}: {exc}",
                                       "count": 0, "first": time.time()})
        row["count"] += 1
        row["last"] = time.time()
        row["date"] = getattr(self, "_log_date_seen", None) or self._date()
        if row["count"] < REPEAT_WARN:
            self._log(f"responder {self.tag}: {text}")
        elif row["count"] == REPEAT_WARN:
            self._log(f"responder {self.tag}: WARNING: {text} has now failed {REPEAT_WARN} times "
                      f"the same way; it is not logged again, only counted in failures.json "
                      f"(scripts/runhealth.py shows it)")
        try:
            path = Path(self.run_dir) / FAILURES_FILE
            tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
            tmp.write_text(json.dumps(sorted(counts.values(), key=lambda r: -r["count"]), indent=1),
                           encoding="utf-8")
            os.replace(tmp, path)
        except (OSError, TypeError, AttributeError):
            pass

    def _order_date(self) -> str | None:
        """The game date an order went live (#516): the log's newest stamp, else the tick's."""
        try:
            return self._now_date()
        except Exception:  # noqa: BLE001 - a responder built without its log or chat (tests)
            return getattr(getattr(self, "news", None), "date", None)

    def _controls(self, state: int) -> bool | None:
        """Whether the country holds ``state`` now, from the perception path's control lines:
        False when it held it and lost it, None when no line said (#516)."""
        perception = getattr(self, "perception", None)
        fn = getattr(perception, "controls", None)
        return fn(state) if callable(fn) else None

    def _game_log(self):
        return getattr(self.news, "path", None)

    def _now_date(self) -> str | None:
        """The game date at this moment (#350): game.log's newest stamp, not the date of the last
        tick, which stands still for the 30-60 s a chat turn takes. Written to game_date.json
        too, so a line the person posts meanwhile gets it."""
        date = log_date(self._game_log()) if self._game_log() else None
        if date:
            self._log_date_seen = date
        else:
            # A read that failed (the game holding the file, a half-written tail) keeps the last
            # date read from the log rather than fall back to the tick's, which can be weeks
            # behind at speed 5: the initiative reads a date before ``checked`` as a reload and
            # starts its budget over (#362).
            date = getattr(self, "_log_date_seen", None) or self._date()
        self._write_game_date(date)
        return date

    def _write_game_date(self, date: str | None, fallback: bool = True) -> bool:
        """game_date.json: the perception thread writes it once it has read a stamp (#368); the
        tick and ``_now_date`` (``fallback``) only until then, or with no perception at all.
        False when the write did not happen, so the perception thread tries again later."""
        perception = self.perception
        if fallback and perception is not None and getattr(perception, "dating", False):
            return True
        try:
            return self.chat.log.set_game_date(date, game_log=self._game_log()) is not False
        except (AttributeError, OSError):
            return False

    def _log_hour(self) -> str | None:
        """game.log's newest hour stamp now ("1939.09.09.19"); None without a log."""
        try:
            path = self._game_log()
            return log_hour(path) if path else None
        except Exception:  # noqa: BLE001 - a stamp is a note
            return None

    def _hold_hour(self) -> str | None:
        """The game hour a held plan job decides on. The game stands, but its log trails it by
        some hundred milliseconds: wait (at most HOLD_HOUR_WAIT_S) until the newest stamp has
        not moved for HOLD_HOUR_STILL_S. Without a hold in force: the newest stamp as it is."""
        hold = self.clock_hold
        hour = self._log_hour()
        if hold is None or not getattr(hold, "holding", False) or getattr(hold, "mode", "") != "pause":
            return hour
        deadline = time.monotonic() + HOLD_HOUR_WAIT_S
        still = time.monotonic()
        while time.monotonic() < deadline and time.monotonic() - still < HOLD_HOUR_STILL_S:
            time.sleep(0.03)
            now = self._log_hour()
            if now != hour:
                hour, still = now, time.monotonic()
        return hour

    def _holds_for(self, alerts) -> bool:
        """Whether these alerts hold the clock early (pace.urgent_for): under ``pause=own`` only an
        urgent alert about this country does (#854); the urgent lane still gets the others."""
        hold = self.urgent_hold if self.urgent is not None else self.clock_hold
        return pace.urgent_for(hold, alerts)

    def _hold_early(self, why: str, urgent: bool = False) -> str | None:
        """The reason for a plan job was just seen: hold the clock now (#481), not when the job's
        thread gets to it. The job's own begin takes this hold over. Returns game.log's newest
        hour as it was before the pause was posted: the wake row's ``hour``, which a row written
        after the game stood would give the hold's hour instead of the trigger's."""
        # an urgent alert with an urgent lane is held by the lane's hold (#761)
        hold = self.urgent_hold if urgent and self.urgent is not None else self.clock_hold
        seen = self._log_hour()
        if hold is None:
            return seen
        if hold.mark_fn is None:
            hold.mark_fn = self.mark
        try:
            # ``urgent`` goes to a paced hold only (pace.PacedHold, #647): it holds for nothing else
            pace.begin(hold, why[:160], early=True, urgent=urgent)
        except Exception as exc:  # noqa: BLE001 - the wake goes on without the hold
            self._log(f"responder {self.tag}: early clock hold: {type(exc).__name__}: {exc}")
        return seen

    def mark(self, kind: str, **fields) -> None:
        """One wall-clock mark in ``<run_dir>/timeline.jsonl`` (never raises)."""
        row = {"ts": round(time.time(), 3), "tag": self.tag, "kind": kind, "date": self._date(), **fields}
        if kind in HOUR_MARKS and "hour" not in row:
            row["hour"] = self._log_hour()
        if kind in HOUR_MARKS and "date" not in fields:
            # The row's date is the game's date now, from the hour stamp, not the last tick's,
            # which stands days behind at speed 5 (#481b); the tick's goes on as ``tick_date``.
            day = _hour_day(row.get("hour"))
            if day and day != row["date"]:
                row["tick_date"], row["date"] = row["date"], day
        try:
            with self._probe_lock, (self.run_dir / TIMELINE_FILE).open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(row, default=str) + "\n")
        except (OSError, ValueError, TypeError):
            pass

    def probe_ops(self) -> list[dict]:
        """New rows of ``probe-ops.jsonl``: each is posted (in a thread) through the live channel
        and its ack, or why not, marked as ``probe_ack``. Only PROBE_OPS are ever posted."""
        path = self.run_dir / PROBE_OPS_FILE
        try:
            with path.open("rb") as handle:
                handle.seek(self._probe_offset)
                data = handle.read()
        except OSError:
            return []
        end = data.rfind(b"\n")
        if end < 0:
            return []
        self._probe_offset += end + 1
        rows = []
        for line in data[:end].decode("utf-8", "replace").splitlines():
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if isinstance(row, dict) and str(row.get("tag", self.tag)).upper() == self.tag:
                rows.append(row)
        for row in rows:
            self.mark("probe_seen", id=row.get("id"), op=row.get("op"))
            if self.threaded:
                threading.Thread(target=self._post_probe, args=(row,), daemon=True,
                                 name=f"probe-op-{self.tag}").start()
            else:
                self._post_probe(row)
        return rows

    def _post_probe(self, row: dict) -> None:
        op = str(row.get("op") or "echo")
        if op not in PROBE_OPS:
            self.mark("probe_ack", id=row.get("id"), op=op, ok=False, why=f"{op} is not a probe op")
            return
        why = self.delivery.why_not_live()
        if why is not None:
            self.mark("probe_ack", id=row.get("id"), op=op, ok=False, why=why)
            return
        sent = time.time()
        try:
            got = self.delivery.session.post(self.tag, op, {}, timeout_s=self.delivery.timeout_s)
        except Exception as exc:  # noqa: BLE001 - a probe never stops the responder
            self.mark("probe_ack", id=row.get("id"), op=op, ok=False, sent=sent,
                      why=f"{type(exc).__name__}: {exc}")
            return
        self.mark("probe_ack", id=row.get("id"), op=op, sent=round(sent, 3), result=type(got).__name__,
                  ok=getattr(got, "ok", None) == 1, wall_s=getattr(got, "wall_s", None),
                  game_hours=getattr(got, "game_hours", None), seq=getattr(got, "seq", None))

    def _push(self, text: str, kind: str, severity: str = "info", audience: str = "spectate") -> None:
        try:
            self.feed.push(self.tag, kind, text, severity=severity, date=self._date(),
                           audience=audience)
        except (OSError, ValueError, TimeoutError):
            pass

    def _faction_list(self) -> dict[str, dict]:
        """The newest save's factions (chat.Factions: ``{"faction:<id>": {"name", "members"}}``),
        {} when none can be read: the faction check then passes every line."""
        try:
            got = self.factions.all()
        except Exception:  # noqa: BLE001 - a check that cannot read its list checks nothing
            return {}
        return {k: v for k, v in got.items() if isinstance(v, dict)}

    def _faction_members(self) -> dict[str, list[str]]:
        got = {c: list(row.get("members") or []) for c, row in self.factions.all().items()
               if isinstance(row, dict)}
        return got or self._start_factions()

    def _start_factions(self) -> dict[str, list[str]]:
        """The factions of the save this session was loaded from, while no save of this session
        has been read (the factions file is then another session's and is not read). Rehearsal
        10, leg 2: the save watch had not finished a pass in an hour, and GER's line asking ROM,
        HUN and ITA to keep pressure on the Soviets was refused ("faction:axis: no faction by that
        id") though the save it was loaded from had the Axis with all three in it."""
        from . import world as W
        from .adapters.savegame import save_bytes, save_date, save_files
        from .chat import _norm, save_factions

        campaign = getattr(W, "CAMPAIGN", None)
        day = campaign.loaded() if campaign is not None else None
        watch = getattr(getattr(self, "sight", None), "watch", None)
        save_dir = getattr(watch, "save_dir", None)
        if not day or save_dir is None:
            return {}
        cached = getattr(self, "_start_factions_got", None)
        if cached is not None and cached[0] == day:
            return cached[1]
        out: dict[str, list[str]] = {}
        try:
            slack = campaign.start_slack()
            for path, _mtime in W.start_first(save_files(Path(save_dir)), campaign):
                head = W._head(path)
                m = re.search(r'\bdate="?([\d.]+)', head) if head and head.startswith("HOI4txt") else None
                if not m or not W.started_from(save_date(m.group(1)), day, slack):
                    continue
                found = save_factions(save_bytes(path))
                out = {_norm(FACTION + ident): row["members"] for ident, row in found.items()}
                if out:
                    self._log(f"responder {self.tag}: factions from {path.name} (no save of this "
                              "session read yet)")
                break
        except Exception as exc:  # noqa: BLE001 - without it the lines are checked as before
            self._log(f"responder {self.tag}: start save factions: {exc}")
            return {}
        self._start_factions_got = (day, out)
        return out

    def _faction_route(self, messages, members: dict[str, list[str]]) -> list:
        """Lines to a faction channel the world picture does not have go to ours. Rehearsal 7
        (12-24): at 1939-08-28 no save had been read, the model wrote to "faction:axis" to welcome
        Hungary, and the line was refused ("no faction by that id"). Our one channel takes it;
        with none yet, the faction the log shows us leading (World news joins) is used, under
        the id the model gave."""
        from .chat import _norm

        mine = [c for c, tags in members.items() if self.tag in tags]
        out = []
        for item in messages:
            to = _norm(str(item.get("to") or "")) if isinstance(item, dict) else ""
            if to.startswith(FACTION) and to not in members:
                if len(mine) == 1:
                    item = {**item, "to": mine[0]}
                elif not mine:
                    led = self._led_members()
                    if led:
                        members[to] = led
                        self._log(f"responder {self.tag}: {to}: no faction in the world picture yet; "
                                  f"sent to the members the log shows ({', '.join(led)})")
            out.append(item)
        return out

    def _led_members(self) -> list[str]:
        """Us and the countries the World news shows joining our faction ([] when none)."""
        news = getattr(self, "world_news", None)
        try:
            with news._lock:
                tags = sorted(t for t, lead in news._leader.items() if lead == self.tag and t != self.tag)
        except (AttributeError, TypeError):
            return []
        return [self.tag, *tags] if tags else []

    def _history(self) -> list[str]:
        return [m.line() for m in self.chat.log.visible_to(self.tag)][-HISTORY_LINES:]

    def _tree_text(self, role: str) -> str:
        if hasattr(self, "_tree_settle"):       # (a stand-in self in the tests has none)
            self._tree_settle()
        tree = getattr(self.sight, "tree", None) if self.sight is not None else None
        parts = []
        self._tier_sid.pop(role, None)
        war = ""
        shown: list[str] = []
        if self.perception is not None:
            situation = self.perception.situation_text(role)
            if situation:
                parts.append(situation)
                shown.append(situation)
            # Built now, in this thread, from the perception thread's ledger (#371): a stalled tick
            # froze the INDEX for 40-60 game days on 12-18, and GER filled the gap from history.
            war = self.perception.war_text()
            # the plan brief has the report
            if war and role not in ("plan", "goal_review") and hasattr(self, "_fronts"):
                war = war_ledger.with_fronts(war, self._front_lines())
            if war:                       # the army cards of the armies fighting now (#838)
                from . import army_cards

                war = war_ledger.with_fronts(war, army_cards.ledger_lines(self.tag))
            shown.append(war)
        # The World news (world_news.py): every prompt kind, not only the speak turn's (rehearsal
        # 5: GER's 6 speak turns in 3 years were the only ones that heard of other countries).
        world = self._world_text()
        # A chat or quick answer also gets every kept item about the countries the lines it
        # answers name (rehearsal 6: "is bulgaria with you?" while BUL's item was counted, not
        # listed): world_news.WorldNews.asked_about.
        asked = getattr(self, "_asked", "") if role in ("chat", "quick") else ""
        if asked:
            world = "\n".join(t for t in (world, asked) if t)
        if world:
            war = "\n\n".join(t for t in (war, world) if t)
        # Every tag with the game's name at its first mention (rehearsal 7: "rng", "sikkim").
        tag_names = getattr(self, "_tag_names", None)
        names = tag_names() if tag_names is not None else {}
        if war and names:
            war = world_news.label_tags(war, names, self.tag) + "\n" + world_news.NAMES_RULE
        if world:
            shown.append(war)
        fronts = getattr(self, "fronts", None)
        if fronts is not None and role in ("plan", "goal_review") and fronts.book.standing():
            parts.append(fronts.listing())        # the intents in force (#530), so none is re-given
        if tree is not None:
            try:
                self._tree_seen[role] = tree.read_point()
            except AttributeError:
                self._tree_seen.pop(role, None)
            index = tree.index_text(role)
            shown.append(index)
            # (a stand-in self in the tests of #376 has neither)
            lag = self._tree_lag(tree) if hasattr(self, "_tree_lag") else ""
            if lag:
                parts.insert(0, lag)              # the top of the tree text: read first (#482)
            if hasattr(self, "_live_now"):
                index = self._live_now(index)
            changed = tree.changes_since(role)
            if changed:
                parts.append("Changed since you last looked:\n" + changed)
                shown.append(changed)
            if war:
                index = _drop_section(index, war_ledger.SECTION)       # the live block replaces the tree's
                index = _drop_section(index, world_news.SECTION)
            if index or war:
                text = "\n\n".join(t for t in (war, index) if t)
                if self.perception is not None:
                    text = self.perception.tier.push(role, text, self._session_id(role))
                parts.append(text)
            if not index:
                parts.append(NO_PICTURE)
        else:
            if war:
                parts.append(self.perception.tier.push(role, war, self._session_id(role))
                             if self.perception is not None else war)
            # A tree held aside until the load date is known comes back first when it is this
            # game's (#376); the folder holds no other campaign's INDEX.md.
            poll_tree(self.tree_dir)
            index = self.tree_dir / "INDEX.md"
            if index.exists():
                parts.append("Read INDEX.md first (it is in your working folder).")
                try:
                    shown.append(index.read_text(encoding="utf-8"))
                except OSError:
                    pass
            else:
                parts.append(NO_PICTURE)
        # What this turn was shown in full (a tier A diff sends less, but the session saw the rest
        # before): what a line's world claims are checked against (chat_facts.py).
        facts = getattr(self, "_facts", None)
        if facts is not None:
            if self.perception is None and tree is None:
                facts.pop(role, None)       # the model reads its folder: what it saw is not known
            else:
                facts[role] = "\n".join(t for t in shown if t)
                self._seen(*shown)
        return "\n\n".join(parts)

    def _asked_text(self, waking) -> str:
        """World news items about the countries the waking lines name; '' for none (or an error)."""
        text = " ".join(str(getattr(m, "text", "") or "") for m in waking or ()
                        if getattr(m, "frm", "") != self.tag)
        if not text.strip():
            return ""
        try:
            ledger = getattr(self.perception, "ledger", None) if self.perception is not None else None
            days = [world_news.iso_day(d) for d in (getattr(ledger, "day", ""), self.world_news.day,
                                                     self._now_date())]
            asked = self.world_news.asked_about(text, max(days) or None)
            return "\n".join(t for t in (playset_countries.several(text), asked) if t)
        except Exception as exc:  # noqa: BLE001 - the news is a help, never a blocker
            self._log(f"responder {self.tag}: asked about: {type(exc).__name__}: {exc}")
            return ""

    def _tag_names(self) -> dict[str, str]:
        """Tag -> the name the game shows ({} when the game files cannot be read): the latest
        save's world when the tree has one, else the localisation with the history's ruling
        party (world_news.tag_names). Rebuilt when the save changes."""
        tree = getattr(self.sight, "tree", None) if self.sight is not None else None
        public = getattr(tree, "_public", None)
        cached = getattr(self, "_names_cache", None)
        if cached is not None and cached[0] is public:
            return cached[1]
        try:
            game_dir = getattr(tree, "game_dir", None)
            if game_dir is None:
                index = getattr(getattr(self.news, "events", None), "index", None)
                game_dir = getattr(getattr(index, "playset", None), "game_dir", None)
            raw = getattr(tree, "_names", None)
            if raw is None and game_dir is not None:
                from .world import country_names

                raw = country_names(getattr(getattr(self.news, "events", None), "index", None)) or None
            if raw is None and game_dir is not None:
                from .world_public import country_names as read_names

                raw = read_names(game_dir)
            parties = getattr(self, "_history_parties", None)
            if parties is None:
                playset = playset_text.current().playset
                if getattr(playset, "mods", None):
                    from .playset_names import start_parties

                    parties = start_parties(playset)
                else:
                    parties = world_news.history_parties(game_dir)
                if game_dir is not None:
                    self._history_parties = parties
            names = world_news.tag_names(raw or {}, parties, public)
        except Exception as exc:  # noqa: BLE001 - a name is a help, never a blocker
            self._log(f"responder {self.tag}: country names: {type(exc).__name__}: {exc}")
            names = {}
        self._names_cache = (public, names)
        return names

    def _world_text(self) -> str:
        """The World news section for a prompt; '' when there is none (or on any error)."""
        try:
            ledger = getattr(self.perception, "ledger", None) if self.perception is not None else None
            # The newest day either reader saw: the tick's date can stand still (#362).
            days = [world_news.iso_day(d) for d in (getattr(ledger, "day", ""), self.world_news.day,
                                                     self._now_date())]
            return self.world_news.text(max(days) or None)
        except Exception as exc:  # noqa: BLE001 - the news is a help, never a blocker
            self._log(f"responder {self.tag}: world news: {type(exc).__name__}: {exc}")
            return ""

    def _front_lines(self) -> list[str]:
        """How the fronts with the enemies we fight moved, from the front history in the run dir
        (war_ledger.front_lines). [] without one or on any error: it is a help, never a blocker."""
        ledger = getattr(self.perception, "ledger", None)
        path = self.run_dir / FRONT_HISTORY_FILE
        try:
            mtime = path.stat().st_mtime
        except OSError:
            return []
        try:
            if self._fronts is None or self._fronts[0] != mtime:
                from .frontreport import FrontHistory

                history = FrontHistory(path)
                history._vet()               # a file from before this campaign is not read (#376)
                self._fronts = (mtime, history)
            today = getattr(ledger, "day", "") or self._now_date() or ""
            return war_ledger.front_lines(self._fronts[1], ledger.fighting(), today)
        except Exception as exc:  # noqa: BLE001
            self._log(f"responder {self.tag}: front lines: {type(exc).__name__}: {exc}")
            return []

    def _slot(self, role: str):
        """A session-wide model slot for a background turn (multi_llm.ModelSlots), or nothing."""
        slots = getattr(self, "slots", None)
        return slots.hold(role) if slots is not None else contextlib.nullcontext()

    def _session_for(self, role: str):
        return {"chat": self.chat_session, "speak": self.speak_session,
                "quick": self.quick_session,
                "goal_review": getattr(self, "review_session", None) or self.plan_session,
                urgent_lane.ROLE: getattr(self, "urgent_session", None) or self.plan_session,
                }.get(role, self.plan_session)

    def _sessions(self) -> list[tuple[str, object]]:
        """Every model session of this responder, by role (the extra ones only when made)."""
        out = [("chat", self.chat_session), ("plan", self.plan_session),
               ("speak", self.speak_session), ("quick", self.quick_session)]
        for role, attr in (("goal_review", "review_session"), ("fact_guard", "fact_guard_session"),
                           (urgent_lane.ROLE, "urgent_session")):
            session = getattr(self, attr, None)
            if session is not None:
                out.append((role, session))
        return out

    def _turn_lock(self, role: str):
        """The session's ``turn()`` (held across building the prompt and ``ask``, so the process
        the tier A diff is keyed to is the one that gets it), or a no-op for a session without."""
        session = self._session_for(role)
        turn = getattr(type(session), "turn", None)
        if turn is None:
            return contextlib.nullcontext()
        return session.turn()

    def _session_id(self, role: str):
        """Which model process a prompt goes to: tier A is sent as a diff only to the same live
        process that had the whole of it (None: not known to be alive, send it whole)."""
        session = self._session_for(role)
        if getattr(session, "alive", False) is not True:
            return None
        # A session that rebuilds at the start of its next ask (a month change that waited for a
        # running turn, a full context) would hand the diff to a process that never saw the rest.
        if getattr(session, "_month_stale", None):
            return None
        try:
            if session.needs_rebuild() is True:
                return None
        except AttributeError:
            pass
        sid = (id(session), getattr(session, "starts", 0))
        self._tier_sid[role] = sid
        return sid

    def _rules_after(self, role: str, used, reply) -> None:
        """The plan in force as sent this turn: keyed on the process that answered, or sent whole
        next time (rules_diff.RulesDiff.after)."""
        session = self._session_for(role)
        alive = getattr(session, "alive", False) is True
        now = (id(session), getattr(session, "starts", 0)) if alive else None
        failed = bool(getattr(reply, "timed_out", False) or getattr(reply, "is_error", False))
        self._rules_diff.after(role, used, now, failed)

    @staticmethod
    def _late_refused_text(refused) -> str:
        """What the background write of the launch files left out and no finished plan turn has
        shown yet (#595); '' for nothing."""
        if not refused:
            return ""
        return ("\nLeft out of the plan files for the next launch (written after your last turn): "
                + "; ".join(refused[:12]))

    def _tier_after(self, role: str, reply, failed: bool = False) -> None:
        """After a turn: a diff that reached another process than the one it was cut for, or a
        turn that failed, sends tier A whole next time; a whole text that started the process is
        keyed on it, so the next prompt to it is a diff."""
        if self.perception is None:
            return
        used = self._tier_sid.pop(role, None)
        session = self._session_for(role)
        alive = getattr(session, "alive", False) is True
        now = (id(session), getattr(session, "starts", 0)) if alive else None
        failed = failed or bool(getattr(reply, "timed_out", False) or getattr(reply, "is_error", False))
        if failed or now is None or (used is not None and used != now):
            self.perception.tier.forget(role)
        elif used is None:
            self.perception.tier.rekey(role, now)

    def _mark_read(self, role: str) -> None:
        if self.perception is not None:
            self.perception.mark(role)
        tree = getattr(self.sight, "tree", None) if self.sight is not None else None
        if tree is not None:
            seen = self._tree_seen.pop(role, None)
            try:
                if seen is not None:
                    tree.mark_read(role, at=seen)
                else:
                    tree.mark_read(role)
            except Exception:  # noqa: BLE001
                pass

    def _images(self) -> list[Path]:
        if not self.send_map:
            return []
        maps = self.tree_dir / "maps"
        out = []
        for pattern in ("*control*.png", "*momentum*.png"):
            out += sorted(maps.glob(pattern))[:1]
        return out

    def _label(self, party: str) -> str:
        if party == "person":
            return f"the person (playing {self.person})" if self.person else "the person"
        if party in self.llm_tags:
            return f"{party} (an LLM-played country)"
        if party.startswith(FACTION):
            return f"your faction channel {party}"
        return party

    def _feedback_text(self) -> str:
        lines = []
        if self.feedback:
            lines.append("Not sent last time (fix or drop): " + "; ".join(self.feedback[-6:]))
        if self.plan_news:
            lines.append("Your planning turn reported: " + "; ".join(self.plan_news[-8:]))
            self._seen(*self.plan_news[-8:])
        return "\n".join(lines)

    def _seen(self, *texts: str) -> None:
        """Remember the lines a prompt showed (chat_facts.py): a later line may repeat them."""
        seen = getattr(self, "_facts_seen", None)
        if seen is None:
            return
        for text in texts:
            for line in str(text or "").splitlines():
                if line.strip():
                    seen.pop(line, None)
                    seen[line] = None
        while len(seen) > FACTS_SEEN_KEPT:
            del seen[next(iter(seen))]

    def _send(self, messages, date: str | None = None, replies: dict | None = None,
              reserved: bool = False) -> tuple[list, list]:
        policy = _ReservedCredit(self.policy) if reserved and self.policy is not None else self.policy
        members = self._faction_members()
        messages = self._faction_route(messages or [], members)
        results = self.chat.send_many(self.tag, messages, policy, date or self._date(),
                                      members, replies=replies)
        sent = [r for r in results if r.ok]
        refused = [r for r in results if not r.ok]
        return sent, refused

    # --- the chat turn ---------------------------------------------------------------------------

    def chat_turn(self) -> TurnResult | None:
        """Answer the lines that wake this country. None when nothing woke it (or a turn that got
        no answer at all waits RETRY_S before the next try)."""
        if self.clock() < self._chat_retry_at:
            return None
        waking = self.chat.wakes(policy=self.policy)
        if not waking:
            return None
        if any(m.frm == "person" for m in waking):
            # #1173: the lines the tree's pace holds back are asked for now, passed by the tick
            # while this turn takes its looks, and waited for where the prompt reads the tree
            self.tree_now()
        visible = self.chat.log.visible_to(self.tag)
        self.chat.shown = visible[-1].id if visible else self.chat.seen
        senders = []
        for m in waking:
            party = m.to if m.to.startswith(FACTION) else m.frm
            if party not in senders:
                senders.append(party)
        today = self._now_date()
        lines = [f"- {f'[{m.date}] ' if m.date else ''}{self._label(m.frm)} wrote to "
                 f"{'you' if m.to == self.tag else self._label(m.to)}: {m.text}" for m in waking]
        looks_began = time.time()
        looked = self._look_first("chat", [m.text for m in visible[-prelook.THREAD_LINES:]]
                                  + [m.text for m in waking])
        looks_s = time.time() - looks_began
        if "person" not in senders and self._person_came():
            # #816: a turn answering only other LLM countries gives way, before its model call, to
            # a line from the person that came in during its looks: those lines stay unread and
            # the next turn (a poll later) answers the person and them together.
            self._turn_looks.now = None
            self._log(f"responder {self.tag}: a line from the person came in; the turn for "
                      f"{', '.join(senders)} waits for the next one")
            self.mark("chat_yield", to=senders, looks_s=round(looks_s, 2))
            return None
        stamps = [m.ts for m in waking if getattr(m, "ts", 0)]
        self._turn_looks.stages = {
            "pickup_s": round(max(0.0, looks_began - min(stamps)), 2) if stamps else None,
            "looks_s": round(looks_s, 2)}
        head = (
            f"New messages for {self.tag}. {_today_line(today)}\n" + "\n".join(lines)
            + (f"\n\n{looked}" if looked else "")
            + "\n\nThe chat you can see (newest last):\n" + "\n".join(self._history())
            + ("\n\n" + self._feedback_text() if self._feedback_text() else "")
            + f"\n\n{SUMMARY_LABEL}: {self.plan.get('summary', '(none)')}"
            + ("\n" + baked.goals_line(self.plan).rstrip() if baked.goals_line(self.plan) else "")
            + self._plan_done_line(today))
        focus = self._answer_first(waking)
        tail = (f"\n\nAnswer the messages (to the sender's tag, {'person, ' if self.person else ''}or "
                "the faction channel they used), as you see fit. Reply with the JSON object." + focus)
        self._in_chat, self._chat_senders = True, tuple(senders)
        try:
            return self._turn(head, tail, senders, kind="reply", waking=waking, focus=focus)
        finally:
            self._in_chat, self._chat_senders = False, ()
            self._turn_looks.now = None        # a later plan job's lines are not this turn's
            self._turn_looks.stages = None

    def _mark_tool_look(self, ident, out) -> None:
        """A ``tool_look`` timeline row for the model's own ``look view=now`` (#816): which
        states and country it asked for, whether the answer was live, and its as-of. The
        grader counts these with the turn's own looks (#565); chat.out is not always the log
        (a restarted responder's console goes elsewhere)."""
        try:
            kind, target, _error = self.live_sight.resolve(ident)
        except Exception:  # noqa: BLE001 - a mark is a note
            kind, target = None, None
        states = [int(x) for x in target] if kind == "states" and isinstance(target, list) else []
        if kind == "list" and isinstance(target, dict):
            states = [int(x) for x in target.get("states") or ()]
        country = target if kind == "country" and isinstance(target, str) else None
        out = out if isinstance(out, dict) else {}
        try:
            self.mark("tool_look", ident=str(ident)[:120], states=states[:40], country=country,
                      live=out.get("live") is not False and "error" not in out,
                      as_of=str(out.get("as_of") or out.get("error") or "")[:120])
        except Exception:  # noqa: BLE001 - a mark is a note
            pass

    def _person_came(self) -> bool:
        """A line from the person waits unread now (#816)."""
        try:
            return any(m.frm == "person" for m in self.chat.wakes(policy=self.policy))
        except (AttributeError, OSError, TypeError):
            return False

    def _answer_first(self, waking) -> str:
        """The end of a chat or quick prompt (#363): the line to answer, quoted last, so the
        model answers it rather than give the news. A bare reaction ("?", "lol") is read against
        the country's own last line to that party. On 12-18 "?" got a status update."""
        waking = list(waking or ())
        if not waking:
            return ""
        person = [m for m in waking if m.frm == "person"]
        last = (person or waking)[-1]
        party = last.to if last.to.startswith(FACTION) else last.frm
        asked = self._questions(person)
        if len(asked) > 1:
            # Rehearsal 7 (12-24): "whats italy up to lately?" timed out twice, "what happened to
            # finland and the soviets?" came in meanwhile, and the retry answered only Finland.
            # Every line still owed is named, and each gets its own answer.
            text = (f"\n\nThe person wrote {len(asked)} lines you have not answered yet, oldest "
                    "first:\n" + "\n".join(f"{i}. \"{m.text}\"" for i, m in enumerate(asked, 1))
                    + "\nAnswer every one of them, one message each, in that order: none may be "
                    "skipped. If you don't know, say so in a few words.")
        else:
            text = (f"\n\nThe latest line to answer, from {self._label(last.frm)}: \"{last.text}\". "
                    "Answer that line first.")
        if _SHORT_REACTION.match(last.text or ""):
            mine = [m for m in self.chat.log.visible_to(self.tag)
                    if m.frm == self.tag and m.to == party and m.id < last.id]
            if mine:
                text += (f" It is a short reaction to your own last line to them, "
                         f"\"{mine[-1].text}\": clarify what you meant or react to it. Don't "
                         "give a status update.")
        return text + " Don't repeat news you already gave in the chat above."

    @staticmethod
    def _questions(person) -> list:
        """The person's lines a turn owes an answer to: all but a bare reaction ("ok", "lol")
        that follows another of theirs."""
        out = []
        for m in person or ():
            if out and _SHORT_REACTION.match(m.text or "") and "?" not in (m.text or ""):
                continue
            out.append(m)
        return out

    def _missed(self, waking, sent) -> list:
        """The person's lines (``_questions``) that the lines ``sent`` to the person leave
        unanswered: a line that names a country no sent line names (all of them when nothing was
        sent). [] when nothing is owed."""
        asked = self._questions([m for m in waking or () if m.frm == "person"])
        texts = [s.message.text for s in sent or () if _answers_person(s.message)]
        if not asked:
            return []
        if not texts:
            return asked
        said = " ".join(texts)
        named = set(chat_facts.named_tags(said, self.tag))
        if re.search(r"\b(?:us|u\.s\.?|states)\b", said, re.I):
            named |= set(chat_facts.named_tags("america", self.tag))
        # Only a line that names a country can be told apart: "hey" or "you there?" beside a
        # question is answered by the answer to it (PR #411 review).
        # A line to everyone names the countries it asks, not only its subject (#627).
        llms = set(getattr(self.policy, "llm_tags", None) or ())
        return [m for m in asked
                if (tags := set(chat_facts.named_tags(m.text or "", self.tag))
                    - (llms if m.to == "global" else set()))
                and not named & tags]

    def _honest(self, line, n: int = 0, unsure: bool = False) -> str:
        """The harness's status line for a line the model could not answer in time (#488: the
        harness speaking, marked as such, plain facts, no persona). A line about a war this
        country fights gets the game's facts on it (#423); any other gets the country's own
        figures, and names what it asked about when the harness has nothing on it. ``n`` is
        kept for the callers. ``unsure``: the model's answer was dropped by the fact guard, so the
        line says the harness is not sure, not that no answer came."""
        del n
        text = getattr(line, "text", "") or ""
        facts = self._war_facts(text)
        tags = chat_facts.named_tags(text, self.tag)
        names = [w for w, ts in chat_facts.mentions(text) if any(t in tags for t in ts)]
        if unsure:
            what = " and ".join(dict.fromkeys(x.lower() for x in names[:2]))
            head = HONEST_UNSURE[:-1] + (f" about {what}." if what else ".")
            own = facts or self._own_facts(self._live_state())
            return head + (f" {own}" if own else "")
        if facts:
            return f"{HARNESS_MARK} no model answer in time. {facts}"
        own = self._own_facts(self._live_state())
        head = (HONEST.format(what=" and ".join(dict.fromkeys(x.lower() for x in names[:2])))
                if names else HONEST_PLAIN)
        return head + (f" {own}" if own else "")

    def _own_facts(self, state) -> str:
        """The country's own figures from the game's lines ('' with none): date, states,
        divisions, manpower, wars."""
        if state is None:
            return ""
        bits = []
        camp = getattr(state, "campaign", None)
        if camp is not None and getattr(camp, "controlled_states", 0):
            bits.append(f"{camp.controlled_states} states controlled")
        if camp is not None and getattr(camp, "divisions", 0):
            bits.append(f"{camp.divisions} divisions")
        if getattr(state, "manpower", 0):
            bits.append(manpower_words.of_state(state))     # #517: the top bar's figure
        wars = [w.against for w in getattr(state, "wars", None) or () if getattr(w, "against", None)]
        if wars:
            bits.append("at war with " + ", ".join(wars[:4]))
        date = getattr(state, "date", "") or ""
        if not bits:
            return ""
        return f"{self.tag}" + (f" on {date[:10]}" if date else "") + ": " + ", ".join(bits) + "."

    def _live_state(self):
        """The game state the log reader last read (no new read), or None."""
        live = getattr(self.sight, "live", None) if self.sight is not None else None
        state = getattr(getattr(live, "adapter", None), "_state", None)
        return state if getattr(state, "wars", None) is not None else None

    def _war_facts(self, text: str) -> str:
        """What the game's lines say about the wars ``text`` asks about ('' when it asks about
        none): the wars with the countries it names, or, naming none, the war on the biggest
        front when it asks about the war or the front. Dates, surrender progress, the enemy's
        divisions by our intel, and our own states and divisions: no guess, no plan."""
        state = self._live_state()
        if state is None:
            return ""
        wars = [w for w in state.wars or () if getattr(w, "against", None)]
        if not wars:
            return ""
        tags = chat_facts.named_tags(text, self.tag)
        hit = [w for w in wars if w.against in tags]
        if not hit and not tags and _WAR_ASK.search(text):
            fronts = [w for w in wars if w.borders] or wars
            hit = sorted(fronts, key=lambda w: -(w.enemy_divisions or 0))[:1]
        if not hit:
            return ""
        # a word for several countries is no name for one of them (#1161)
        names = {t: w for w, ts in chat_facts.mentions(text) for t in ts
                 if len(ts) == 1 or not playset_text.current().conversion}
        try:
            game_names = self._tag_names() if callable(getattr(self, "_tag_names", None)) else {}
            game_names = game_names if isinstance(game_names, dict) else {}
        except Exception:  # noqa: BLE001 - the names are a help
            game_names = {}
        parts = []
        for w in hit[:2]:
            name = (names.get(w.against) or game_names.get(w.against)
                    or (not playset_text.current().conversion and _WAR_NAMES.get(w.against))
                    or w.against).lower()
            bits = [f"at war with {name}" + (f" since {w.since[:7]}" if w.since else "")]
            if w.enemy_divisions:
                bits.append(f"{w.enemy_divisions} enemy divisions known to {self.tag} intel")
            if w.surrender_progress is not None:
                bits.append(f"enemy surrender progress {round(w.surrender_progress * 100)}%")
            parts.append(", ".join(bits))
        camp = getattr(state, "campaign", None)
        mine = []
        if camp is not None and camp.controlled_states:
            mine.append(f"{camp.controlled_states} states controlled")
        if camp is not None and camp.divisions:
            mine.append(f"{camp.divisions} divisions")
        if getattr(state, "manpower", 0):
            mine.append(manpower_words.of_state(state))
        line = f"{self.tag}: " + "; ".join(parts) + "."
        return line + (f" {self.tag} has " + ", ".join(mine) + "." if mine else "")

    @staticmethod
    def _reply_ids(waking) -> dict[str, int]:
        """Who this turn answers, with the id of the newest line of theirs it answers (#363).
        ``global``: the person's line to everyone, which may be answered there (#627)."""
        ids: dict[str, int] = {}
        for m in waking or ():
            party = m.to if m.to.startswith(FACTION) else m.frm
            ids[party] = max(ids.get(party, 0), m.id)
            if m.frm == "person" and m.to == "global":
                ids["global"] = max(ids.get("global", 0), m.id)
        return ids

    # --- speaking first (#323) -------------------------------------------------------------------

    def queue_speak(self, reasons: list[str], notes=(), reserved=()) -> None:
        """Offer a turn to speak first, in the background (``threaded``) or at the next
        ``run_pending_speak``. ``notes``: the news since the last one, for its prompt. Reasons
        that arrive while one is queued join it. ``reserved``: the key events about the person's
        country it is for (their line skips the budgets, see ``speak_turn``)."""
        with self._speak_lock:
            if self._speak is None:
                self._speak = []
            self._speak += [r for r in reasons if r not in self._speak]
            self._speak_notes += list(notes)
            self._speak_reserved += [k for k in reserved if k not in self._speak_reserved]
            running = self._speak_thread is not None and self._speak_thread.is_alive()
        if not self.threaded or running:
            return
        self._speak_thread = threading.Thread(target=self._run_speaks, daemon=True,
                                              name=f"speak-{self.tag}")
        self._speak_thread.start()

    def _take_speak(self) -> tuple[list[str] | None, list[str], list[tuple]]:
        with self._speak_lock:
            reasons, self._speak = self._speak, None
            notes, self._speak_notes = self._speak_notes, []
            reserved, self._speak_reserved = self._speak_reserved, []
            return reasons, notes, reserved

    def _run_speaks(self) -> None:
        while True:
            reasons, notes, reserved = self._take_speak()
            if reasons is None:
                return
            try:
                self.speak_turn(reasons, notes, reserved)
            except Exception as exc:  # noqa: BLE001 - a failed turn must not end the responder
                self._log(f"responder {self.tag}: speak turn failed: {type(exc).__name__}: {exc}")

    def run_pending_speak(self) -> TurnResult | None:
        """Run the queued speak-first turn in this thread (threaded=False, the tests)."""
        reasons, notes, reserved = self._take_speak()
        return self.speak_turn(reasons, notes, reserved) if reasons is not None else None

    def speak_prompt(self, reasons: list[str], notes=(), tree: str = "") -> str:
        visible = self.chat.log.visible_to(self.tag)
        today = self._now_date()
        news = baked.since_you_looked(list(notes), today)
        return (
            f"Nobody wrote to you, but it is a moment to speak first. {_today_line(today)}"
            f"{_old_news_line(today)}\n"
            "Why now:\n- " + "\n- ".join(reasons[:20])
            + (f"\n\n{news}" if news else "")
            + ("\n\nThe chat you can see (newest last):\n" + "\n".join(self._history()) if visible
               else "\n\nNobody has said anything in the chat yet. Someone has to go first.")
            + ("\n\n" + self._feedback_text() if self._feedback_text() else "")
            + f"\n\n{SUMMARY_LABEL}: {self.plan.get('summary', '(none)')}"
            + ("\n" + baked.goals_line(self.plan).rstrip() if baked.goals_line(self.plan) else "")
            + self._plan_done_line(today)
            + ("\n\n" + tree if tree else "")
            + "\n\nWrite to whoever you like: "
              f"{self._audience()}; or send messages []. "
              + self._after_quiet_line(today)
              + "Reply with the JSON object.")

    def _person_relation(self) -> tuple[bool | None, str]:
        """Whether we are at war with the person's country, and since when ('' unknown), from the
        live ledger; (False, 'capitulated on <day>') once it gave in. (None, '') without a person
        or a ledger, or before the ledger knows."""
        ledger = getattr(self.perception, "ledger", None) if self.perception is not None else None
        if not self.person or ledger is None:
            return None, ""
        try:
            if self.person in ledger.capitulated:
                return False, f"capitulated on {ledger.capitulated[self.person]}"
            at_war = ledger.at_war_with(self.person)
            since = ledger.since.get(self.person, "") if at_war else ""
        except (AttributeError, TypeError):
            return None, ""
        return at_war, since

    def _after_quiet_line(self, today) -> str:
        """After a quiet the person asked for and has not lifted (rehearsal 5: "yeah ok i'm back"
        was GER's first line after "got it, keeping quiet.")."""
        asked = self.initiative.after_quiet(today)
        if not asked:
            return ""
        return (f"On {asked} the person asked you to stay quiet and has not written to you since: "
                "write to them only for something big. ")

    def _plan_done_line(self, today) -> str:
        """The steps of the plan the State of the war shows already under way or done, with
        their age: the wars it names that began, the countries it names that capitulated. The
        plan's summary is intent, and rehearsal 5 voiced it as future after the fact ("the east
        is coming into focus", two days after the declaration on the USSR). '' when none."""
        ledger = getattr(self.perception, "ledger", None) if self.perception is not None else None
        if ledger is None:
            return ""
        rules = " ".join(str(r.get("id") or "").replace("_", " ")
                         for r in self.plan.get("rules") or [] if isinstance(r, dict))
        text = f"{self.plan.get('summary') or ''} {rules}"
        named = chat_facts.named_tags(text, self.tag)
        try:
            since, beaten = dict(ledger.since), dict(ledger.capitulated)
        except (AttributeError, TypeError):
            return ""
        done = []
        for tag in named:
            if tag in beaten:
                done.append(f"{tag} capitulated {war_ledger.with_age(beaten[tag], today)}")
            elif tag in since:
                done.append(f"at war with {tag} since {war_ledger.with_age(since[tag], today)}")
        if not done:
            return ""
        return ("\nSteps of that plan already under way or done (never speak of them as still to "
                "come): " + "; ".join(done) + ".")

    def _plan_talk(self, text: str, today=None) -> tuple[str, list[str]]:
        """``(reason, sentences)`` for a line that calls a war already under way, or a country
        already beaten, still to come (chat_facts.plan_talk, kind "stale"): a factual error.
        ('', []) when none. Naming its next operation is the model's own choice (#467)."""
        ledger = getattr(self.perception, "ledger", None) if self.perception is not None else None
        if ledger is None:
            return "", []
        try:
            fighting, beaten, since = ledger.fighting(), dict(ledger.capitulated), dict(ledger.since)
        except (AttributeError, TypeError):
            return "", []
        found = chat_facts.plan_talk(text, self.tag, set(fighting) | set(beaten))
        stale = [(s, tags) for s, kind, tags in found if kind == "stale"]
        if not stale:
            return "", []
        what = ", ".join(dict.fromkeys(
            f"{t} capitulated {war_ledger.with_age(beaten[t], today)}" if t in beaten
            else f"at war with {t} since {war_ledger.with_age(since.get(t, ''), today)}"
            for _s, tags in stale for t in tags))
        return (f'you spoke of "{stale[0][0]}" as still to come, but the State of the war shows '
                f"it under way or done ({what}): say it as what is happening, or drop it",
                [s for s, _t in stale])

    def _audience(self) -> str:
        who = []
        if self.person:
            at_war, since = self._person_relation()
            rel = ("" if at_war is None else f", at war with you since {since}" if at_war and since
                   else ", at war with you" if at_war else f", {since}" if since
                   else ", not at war with you")
            who.append(f"person (they play {self.person}{rel})")
        who += [f"{t} (another LLM-played country)" for t in self.llm_tags]
        who += [f"{c} (your faction)" for c in self.factions.of(self.tag)]
        who += ["any other country by its tag", "global (everyone)"]
        return ", ".join(who)

    def _screen_lookup(self, view, ident):
        """The save-backed screen a live look falls back to (the game screens, not the tree)."""
        sight = self.sight
        if sight is None or not hasattr(sight, "lookup"):
            return {"error": "no screens yet (the first save has not been read)"}
        return sight.lookup(view, ident)

    def _bounded_screen_lookup(self, view, ident):
        """``_screen_lookup`` for a live look the model asked for: the live query has its own
        caps, but the screen it falls back to may read the save, so that wait is bounded (#631)."""
        done, out = self.plan_host._bounded(("fallback", str(view), str(ident)),
                                            lambda: self._screen_lookup(view, ident))
        if done:
            return out
        return {"error": f"the save's screen is not ready after {self.plan_host.look_bound_s:g} s "
                         "(the harness is still reading the save)"}

    def _look_first(self, role: str, texts) -> str:
        """Look at what ``texts`` name before the turn (#496): the live answers for the prompt.
        The turn's lines are checked against these looks before they go out (_send_own); this
        thread keeps them until its next turn. Logged with the seconds it added."""
        looks = prelook.TurnLooks(self.live_sight, self.tag,
                                  index=getattr(self.live_sight, "index", None),
                                  fallback=self._screen_lookup,
                                  memo=getattr(self, "_look_memo", None))
        self._turn_looks.now = looks
        if self.live_sight is None:
            return ""
        try:
            looks.before([t for t in texts if t])
        except Exception as exc:  # noqa: BLE001 - a look never stops a turn
            self._log(f"responder {self.tag}: {role} looks failed: {type(exc).__name__}: {exc}")
            self.mark("looks", role=role, looks=[], failed=f"{type(exc).__name__}: {exc}"[:160])
            # never silent (#545): the turn is told that nothing was looked at, and whatever
            # looks were made before the failure still go in
            return (looks.prompt() + "\n" if looks.looks else "") + (
                "The looks for this turn failed before they were through "
                f"({type(exc).__name__}): for anything not shown above you have no reading of the "
                "game as it is now. Say so, and say what your last save or note is as of.")
        self._log(f"responder {self.tag}: {role} {looks.log_line()}")
        self.mark("looks", role=role, seconds=looks.seconds,
                  looks=[{"what": lk.what, "live": lk.live, "s": round(lk.seconds, 3), "as_of": lk.as_of}
                         for lk in looks.looks], missed=looks.misses)
        return looks.prompt()

    def speak_turn(self, reasons: list[str], notes=(), reserved=()) -> TurnResult | None:
        try:
            return self._speak_turn(reasons, notes, reserved)
        finally:
            self._turn_looks.now = None        # a later plan job's lines are not this turn's

    def _speak_turn(self, reasons: list[str], notes=(), reserved=()) -> TurnResult | None:
        """Nobody wrote: the model may speak first, ask for a planning turn, or stay quiet. Runs
        on the speak session; never marks the chat read (a line that arrived meanwhile still wakes
        the chat turn). None when the initiative's message budget is spent.

        The date is the log's now, not the last tick's (#362: the tick's date stood still while
        the tick blocked, and ``checked`` recorded 1940-07-26 for a turn on 1940-10-14).

        ``reserved``: the key events about the person's country this turn is for. Its lines get
        the reserved credit (one line past the month budget, the gap and chat_policy's credits),
        and a turn that got no answer puts them back to wait for the next one."""
        date = self._now_date()
        reserved = list(reserved or ())
        if not reserved and self.initiative.month_left(date) <= 0:
            return None
        self.initiative.mark_turn(date)
        self.mark("speak", reasons=[str(r)[:160] for r in reasons[:12]], now=date)
        result = TurnResult()
        images = self._images()
        try:
            # Tier A is built under the speak session's turn lock (once: a second build would
            # already be a diff), so the process it is keyed to is the one that answers.
            looked = self._look_first("speak", [str(r) for r in reasons] + [str(n) for n in notes]
                                      + self._heard()[-prelook.THREAD_LINES:])
            with self._turn_lock("speak"):
                prompt = self.speak_prompt(reasons, notes, self._tree_text("speak"))
                if looked:
                    prompt = looked + "\n\n" + prompt
                with self._slot("speak"):
                    reply = self.speak_session.ask(prompt, images, deadline_s=self.speak_deadline_s)
        except BaseException:
            self._tier_after("speak", None, failed=True)
            self._keep_reserved(reserved)
            raise
        self._tier_after("speak", reply)
        self.turns.append({"role": "speak", "kind": "speak", "prompt": prompt, "senders": [],
                           "timed_out": getattr(reply, "timed_out", False)})
        if getattr(reply, "timed_out", False) or getattr(reply, "is_error", False):
            self._keep_reserved(reserved)
            result.timed_out = bool(getattr(reply, "timed_out", False))
            result.error = getattr(reply, "error", "") or ("timed out" if result.timed_out else "error")
            self._log(f"responder {self.tag}: speak turn: {result.error}")
            return result
        self._mark_read("speak")
        answer = _parse_answer(reply) or {"messages": [], "wants_plan_change": False}
        if answer.get("messages") and self._person_owed():
            # Rehearsal 7 (12-24): a speak turn that began two seconds before "whats italy up to
            # lately?" posted "did a quick check on who's at war with who..." to the person while
            # the question went unanswered, and another went to global while "what happened
            # with yugoslavia?" waited. An own line never goes out ahead of an owed answer; the
            # key events it was for wait for the next turn.
            for item in answer["messages"]:
                if isinstance(item, dict):
                    self._log(f"responder {self.tag}: speak line held (the person's line is owed an "
                              f"answer first): to {item.get('to')}: {str(item.get('text') or '')[:120]}")
            self._keep_reserved(reserved)
            result.held = True
            return result
        # What the turn showed: the tree's facts, the reasons and the news (chat_facts.py).
        facts = self._facts.get("speak")
        if facts is not None:
            facts = "\n".join([facts, *(str(r) for r in reasons), baked.since_you_looked(list(notes))])
            self._seen(facts)
        result.sent, result.refused = self._send_own(answer.get("messages"), (), reply_ids={},
                                                     facts=facts, reserved=bool(reserved))
        self._fix_once(self.speak_session, result, (), lambda: self.speak_deadline_s, reply_ids={},
                       facts=facts)
        if answer.get("wants_plan_change"):
            self.queue_plan("you asked for a planning turn when you took stock: "
                            + "; ".join(reasons[:4]))
            result.queued_plan = True
        for sent in result.sent:
            self._log(f"{self.tag} -> {sent.message.to} (unprompted): {sent.message.text}")
        if not answer.get("messages"):
            self._log(f"responder {self.tag}: speak turn: chose to say nothing")
        return result

    def _economy(self):
        """The numbers and map a line's economy and ground claims are checked against
        (chat_facts.Economy, #495): the live front's top bar and state control (the save's, moved
        on by the ctl, div and own lines), the log's resource lines, and the save's production
        lines. None when nothing can be read: the check then passes every line."""
        sight = self.sight
        if sight is None:
            return None
        try:
            from . import world as W

            eco = chat_facts.Economy(me=self.tag)
            own = getattr(sight, "own", None)
            index = getattr(own, "index", None)
            snap = getattr(sight, "_front_snapshot", None)
            front = snap() if callable(snap) else None
            numbers = getattr(front, "numbers", None)
            if numbers is not None:
                if numbers.fuel_k is not None and numbers.max_fuel_k:
                    eco.fuel, eco.max_fuel = numbers.fuel_k * 1000, numbers.max_fuel_k * 1000
                eco.civ = int(numbers.civ) if numbers.civ is not None else None
                eco.mil = int(numbers.mil) if numbers.mil is not None else None
            if front is not None and index is not None:
                for sid, held in (getattr(front, "control", None) or {}).items():
                    name = W._state_name(index, sid)
                    if not name.startswith("state ") and getattr(held, "controller", None):
                        eco.control.setdefault(name.lower(), held.controller.upper())
            live = getattr(sight, "live", None)
            state = live.state() if live is not None else None
            if state is not None:
                observed = getattr(state, "observed", None)
                for res, got in (getattr(observed, "resources", None) or {}).items():
                    if isinstance(got, dict) and got.get("net") is not None:
                        eco.net[res] = float(got["net"])
                if eco.mil is None and state.known("military_factories"):
                    eco.civ, eco.mil = state.civilian_factories, state.military_factories
                eco.dock = state.dockyards if state.known("dockyards") else None
            memo = getattr(getattr(own, "observer", None), "_pic_memo", None)
            pic = memo[1] if memo else None
            if pic is not None and pic.production:
                military = [p for p in pic.production if p.kind == "military"]
                eco.running = sum(getattr(p, "active", 0) or 0 for p in military)
                eco.air_running = sum(getattr(p, "active", 0) or 0 for p in military
                                      if re.search(r"plane|airframe|fighter|bomber|aircraft", p.equipment))
                for p in pic.production:
                    for res, need in (getattr(p, "short", None) or {}).items():
                        eco.short[res] = eco.short.get(res, 0.0) + need
                eco.lines_read = any(hasattr(p, "short") for p in pic.production)
            return eco
        except Exception:  # noqa: BLE001 - a check that cannot read its numbers checks nothing
            return None

    def _heard(self) -> list[str]:
        """The latest chat lines others wrote that this country can see (the chat prompt shows
        the same HISTORY_LINES)."""
        return [m.text for m in self.chat.log.visible_to(self.tag)[-HISTORY_LINES:]
                if m.frm != self.tag]

    def _keep_reserved(self, reserved) -> None:
        """A speak turn for key events about the person got no answer: they wait for the next.
        Runs on the speak thread: it hands them to the tick (``_returned_key``, under the speak
        lock), which alone writes ``pending_key``, so neither side's update is lost."""
        if not reserved:
            return
        with self._speak_lock:
            self._returned_key += [k for k in reserved if k not in self._returned_key]

    def _about_person(self, text) -> bool:
        return about_person(text, self.person)

    def _send_own(self, messages, replies_to, final: bool = False,
                  reply_ids: dict | None = None, facts: str | None = None,
                  reserved: bool = False) -> tuple[list, list]:
        """Send ``messages`` through the initiative's budget (a line to a party in ``replies_to``
        is a reply and passes) and the chat policy. What was held back goes to the feedback the
        next prompt carries.

        A line that repeats a phrase of 5+ words from this country's last 5 lines (#350) is
        refused back to the model to say another way; with ``final`` (the model had its one
        chance, or there is no time to ask) the repeating sentences are dropped instead, and a
        line left with nothing is not sent.

        ``reply_ids`` (#363): given, the chat log marks each line: a line to a party in
        ``replies_to`` is a reply (to that party's line id, from ``reply_ids``), any other line is
        the country's own. A speak turn and a plan job pass ``{}``: all their lines are its own,
        so none of them ever counts as the answer the person is owed.

        ``facts`` (a chat, quick or speak turn: what its prompt showed): a line that says a
        country fell, annexed or joined a war with nothing in ``facts`` behind it (chat_facts.py)
        is sent back once like a repeat; with ``final`` its sentences are dropped, and a line left
        with nothing is not sent: false information is never passed on, not even as a rumour.
        A chat turn whose every answer to the person was dropped so sends the harness's line
        (``HONEST_UNSURE``) instead.

        ``reserved``: a speak turn on a key event about the person's country: one own line passes
        the initiative's gap and month budget and chat_policy's credits."""
        from .chat import Refused

        date = self._now_date()
        if facts is not None:
            # What others told us may be repeated, but only what they stated:
            # a question or a denial backs nothing. Our own earlier lines are not evidence
            # (rehearsal 2's Baltic claim came back in rehearsal 3). What earlier prompts showed
            # is (the session saw it): the plan job's reports, events gone from Lately elsewhere.
            facts = "\n".join([facts, *getattr(self, "_facts_seen", {}),
                                *(chat_facts.asserted(t) for t in self._heard())])
        # A line goes out as the model wrote it (#467: no tone or persona filter), tidied only
        # (whitespace, a sentence said twice in the same line, cut at a sentence end at the chat's
        # length). What is checked is truth: the fact guards below.
        from .chat import _norm

        # A line to everyone answers the person's line to everyone (#627): always when a direct
        # line of theirs is owed too, else unless this batch answers them privately.
        public = (reply_ids or {}).get("global")
        if public and (public != reply_ids.get("person") or not any(
                isinstance(m, dict) and _norm(str(m.get("to") or "")) == "person"
                for m in messages or [])):
            replies_to = [*(replies_to or ()), "global"]
        replies = {_norm(str(p)) for p in replies_to or ()}
        clean, voiced = [], []
        # The numbers and map a line's economy and ground claims are checked against (#495).
        eco = self._economy() if facts is not None else None
        for item in messages or []:
            if isinstance(item, dict) and isinstance(item.get("text"), str):
                text = tidy(item["text"])
                to = str(item.get("to") or "")
                own = _norm(to) not in replies
                looks = getattr(self._turn_looks, "now", None)
                if looks is not None:
                    try:
                        new, wrong = looks.check(text)
                    except Exception as exc:  # noqa: BLE001 - a look never stops a turn
                        self._log(f"responder {self.tag}: line check failed: {type(exc).__name__}: {exc}")
                        new, wrong = [], []
                    if (new or wrong) and not final:
                        voiced.append(Refused(to, text, prelook.note(new, wrong)))
                        self._log(f"responder {self.tag}: sent back (looked: {len(new)} new, "
                                  f"{len(wrong)} contradicted): {text[:160]}")
                        continue
                    if wrong:
                        text = prelook.drop_wrong(text, wrong)
                        self._log(f"responder {self.tag}: dropped what the game contradicts: {wrong}")
                        if not text:
                            self._note_dropped(to)
                            continue
                    if facts is not None:
                        extra = [line for line in looks.facts().splitlines() if line not in facts]
                        facts = "\n".join([facts, *extra])
                claims = chat_facts.unsupported(text, facts, self.tag) if facts is not None else []
                # A yes to a question whose claim nothing shown backs (rehearsal 6, 12-19: "did
                # the soviets just go into poland too?" - "yeah looks like it").
                asked = ""
                if not own and facts is not None and reply_ids:
                    qid = next((v for p, v in reply_ids.items() if _norm(str(p)) == _norm(to)), None)
                    asked = self._person_line(qid) if qid is not None else ""
                premise = chat_facts.agreed_premise(text, asked, facts, self.tag) if asked else []
                if premise and not final:
                    voiced.append(Refused(to, text, chat_facts.premise_note(premise, asked)))
                    self._log(f"responder {self.tag}: sent back (agreed with {premise}): {text[:160]}")
                    continue
                if premise:
                    text = chat_facts.unconfirm(text)
                    self._log(f"responder {self.tag}: a yes nothing shown backs {premise}: unconfirmed")
                if claims and not final:
                    voiced.append(Refused(str(item.get("to") or ""), text, chat_facts.note(claims)))
                    self._log(f"responder {self.tag}: sent back (claims {claims}): {text[:160]}")
                    continue
                if claims:
                    # The sentences with the claim go; a line left with nothing is not sent, not
                    # sent as a rumour either ("not sure but i heard ..." still passed the claim
                    # on). A question it leaves unanswered gets the harness's line (_turn).
                    text = chat_facts.drop_unsupported(text, facts, self.tag)
                    if not text:
                        self._log(f"responder {self.tag}: dropped a line nothing shown backs {claims}")
                        self._note_dropped(to)
                        continue
                    self._log(f"responder {self.tag}: cut what nothing shown backs {claims}")
                # Faction membership and a faction's existence against the newest save's faction
                # list and the log's joins (#550: "Britain's faction has been dissolved" went out
                # with the Allies intact).
                factions = self._faction_list() if facts is not None else {}
                fwrong = chat_facts.faction_claims(text, factions, facts, self.tag) if factions else []
                if fwrong and not final:
                    voiced.append(Refused(to, text, chat_facts.faction_note(fwrong)))
                    self._log(f"responder {self.tag}: sent back (factions {[w[:2] for w in fwrong]}): "
                              f"{text[:160]}")
                    continue
                if fwrong:
                    text = chat_facts.drop_factions(text, factions, facts, self.tag)
                    self._log(f"responder {self.tag}: cut what the faction list contradicts "
                              f"{[w[:2] for w in fwrong]}")
                    if not text:
                        self._note_dropped(to)
                        continue
                # Economy, fuel and state-control claims against the numbers and the map (#495):
                # "my factories are doing nothing", "hessen's gone" with Hessen ours.
                wrong = chat_facts.economy_claims(text, eco, asked)
                agreed = chat_facts.agreed_numbers(text, asked, eco) if asked else []
                wrong += [c for c in agreed if c not in wrong]
                if wrong and not final:
                    voiced.append(Refused(to, text, chat_facts.economy_note(wrong)))
                    self._log(f"responder {self.tag}: sent back (numbers/map {[w[:2] for w in wrong]}): "
                              f"{text[:160]}")
                    continue
                if wrong:
                    numbers = tuple(re.match(r"\d+", w).group(0) for w, _k, _y in agreed)
                    text = chat_facts.drop_economy(text, eco, asked, numbers)
                    self._log(f"responder {self.tag}: cut what the numbers and map contradict "
                              f"{[w[:2] for w in wrong]}")
                    if not text:
                        self._note_dropped(to)
                        continue
                # A relative date that no longer fits the event's day (#493): said as the real gap.
                if facts is not None:
                    fixed = chat_facts.fix_dates(text, facts, date, self.tag)
                    if fixed != text:
                        self._log(f"responder {self.tag}: relative date fixed: {text[:120]} -> {fixed[:120]}")
                        text = fixed
                why, said = self._plan_talk(text, date)
                if why and not final:
                    voiced.append(Refused(to, text, why))
                    self._log(f"responder {self.tag}: sent back (plan talk): {text[:160]}")
                    continue
                if why:
                    # The second answer still calls it to come: the stale sentences go.
                    dropped, text = text, chat_facts.drop_sentences(text, said)
                    self._log(f"responder {self.tag}: dropped what speaks of a war under way as to come")
                    if not text:
                        # Nothing left: say so, so the line is not lost without a word (#389 review).
                        voiced.append(Refused(to, dropped, why))
                        continue
                item = {**item, "text": text}
            clean.append(item)
        messages = clean
        if reserved:
            # The reserved credit goes to the first line the policy lets through, and admit's room
            # to the first own lines: the line to the person goes first, so a line to global ahead
            # of it does not spend the credit and leave the person's line to the normal check
            # (PR #382 review).
            def to_person(item) -> bool:
                to = _norm(str(item.get("to") or "")) if isinstance(item, dict) else ""
                return to == "person" or (self.person is not None and to == self.person)

            messages = ([m for m in messages if to_person(m)]
                        + [m for m in messages if not to_person(m)])
        # One lock across admit, send and record: the speak, plan-job and chat threads all send
        # through here, and only a line the channel really sent uses up the budget.
        with self.initiative.lock:
            kept, held = self.initiative.admit(messages or [], date, replies_to,
                                               **({"reserved": True} if reserved else {}),
                                               **({"person": self.person} if self.person else {}))
            # Only a party ``reply_ids`` names is answered: a plan job passes its ``reply_to``
            # for the budget but ``{}`` here, so its line to the person is still its own.
            marks = None if reply_ids is None else {p: reply_ids[p] for p in replies_to
                                                    if p in reply_ids}
            sent, refused = self._send(kept, date, marks, reserved=reserved)
            self.initiative.record([s.message.to for s in sent], date, replies_to)
        refused += [Refused(to, text, reason) for to, text, reason in held] + voiced
        self.feedback += [f"to {r.to}: {r.reason}" for r in refused]
        return sent, refused

    def _turn(self, head: str, tail: str, senders: list[str], kind: str, waking=(),
              focus: str = "") -> TurnResult:
        """One chat turn: ``head`` + tier A + ``tail``. Tier A is built under the session's turn
        lock, so the process it is keyed to is the one that answers.

        Within REPLY_BOUND_S of its start (#338): the chat session's answer; when that ran out of
        time, failed, or sent nothing to the person who wrote, the quick session's. Nothing is
        sent while it drafts (the typing indicator is up). A turn that got no answer at all
        leaves the lines unread and tries again after RETRY_S (REPLY_TRIES times), and so does
        one whose answer to the person was refused with nothing sent to them (#363).

        The bound counts from the person's line, not from the turn's start (#361): a line that
        already waited (a busy machine, a stall upstream) gets the quick session at once when
        the chat session no longer has time."""
        result = TurnResult()
        began = time.monotonic()
        start = began
        self._asked = self._asked_text(waking)
        # Who a line the fact guards dropped whole was to, this turn (``_note_dropped``). Per
        # thread: a speak turn's drop on its own thread is not this chat turn's.
        self._turn_looks.dropped = []
        stamps = [m.ts for m in waking or () if m.frm == "person" and getattr(m, "ts", 0)]
        if stamps:
            start = began - min(REPLY_BOUND_S, max(0.0, time.time() - min(stamps)))
        reply_ids = self._reply_ids(waking)

        def left() -> float:
            return REPLY_BOUND_S - 4.0 - (time.monotonic() - start)

        def patience() -> float:
            # PATIENT_CAP_S from the person's oldest line (#423): what a late quick turn may take
            waited = self._waited([m for m in waking or () if m.frm == "person"])
            return PATIENT_CAP_S - 2.0 - (waited if waited is not None else time.monotonic() - began)

        late = "person" in senders and left() < self.quick_deadline_s + 5.0
        stages = getattr(self._turn_looks, "stages", None)

        def stage(name: str, seconds) -> None:
            # #816: where the turn's time went, for the chat_reply row
            if stages is not None and isinstance(seconds, (int, float)):
                stages[name] = round(stages.get(name, 0.0) + float(seconds), 2)

        to = senders[0] if senders else "global"
        if senders:
            try:
                self.typing.set(self.tag, to)
            except (OSError, TimeoutError):
                pass
        answer = None
        prompt = head + tail
        try:
            images = self._images()
            try:
                if late:
                    raise _Late()
                with self._turn_lock("chat"):
                    tree = self._tree_text("chat")
                    prompt = head + ("\n\n" + tree if tree else "") + tail
                    stage("prompt_s", time.monotonic() - began)
                    reply = self.chat_session.ask(
                        prompt, images, deadline_s=min(self.chat_deadline_s,
                                                       max(5.0, left() - self.quick_deadline_s)))
                    stage("model_s", getattr(reply, "elapsed_s", None))
                self._tier_after("chat", reply)
            except _Late:
                reply = None
            except BaseException:
                self._tier_after("chat", None, failed=True)
                raise
            if reply is not None:
                self.turns.append({"role": "chat", "kind": kind, "prompt": prompt, "senders": senders,
                                   "timed_out": getattr(reply, "timed_out", False)})
            self.feedback = []
            if reply is None:
                result.timed_out = True
                self._log(f"responder {self.tag}: the person's line waited {self._waited(waking)} s "
                          "before the turn; the quick session answers")
            elif getattr(reply, "timed_out", False):
                result.timed_out = True
                self._log(f"responder {self.tag}: chat turn timed out after "
                          f"{getattr(reply, 'elapsed_s', 0) or 0:.0f} s; the quick session answers")
            elif getattr(reply, "is_error", False):
                result.error = getattr(reply, "error", "") or "error"
                self._log(f"responder {self.tag}: chat turn failed: {result.error}")
            else:
                answer = _parse_answer(reply) or {"messages": [], "wants_plan_change": False}
            if answer is not None:
                self.chat_host.stage(answer)
                # A line to whoever wrote is a reply; one to anybody else is the country speaking
                # first, and goes through the initiative's budget like a speak turn's (#323).
                # No time to send a line back to the model: a repeat is cut down instead (#350).
                can_fix = left() > self.quick_deadline_s + 5.0
                if can_fix and "person" not in senders and self._person_came():
                    # #816: no second model round for another LLM country while the person waits
                    can_fix = False
                facts = self._facts.get("chat")
                result.sent, result.refused = self._send_own(answer.get("messages"), senders,
                                                             final=not can_fix, reply_ids=reply_ids,
                                                             facts=facts)
                if can_fix:
                    self._fix_once(self.chat_session, result, senders,
                                   lambda: min(self.chat_deadline_s, left() - self.quick_deadline_s),
                                   reply_ids=reply_ids, facts=facts)
            owed = [p for p in senders if p == "person"
                    and not any(_answers_person(s.message) for s in result.sent)]
            if answer is None:
                owed = [p for p in senders if not any(s.message.to == p for s in result.sent)]
            # A late line to the person still gets the quick session, with a short deadline: an
            # answer a little past the bound beats none.
            if owed and (left() > 5.0 or "person" in owed):
                # Past the bound a quick turn still gets its whole deadline while the person's
                # wait is under PATIENT_CAP_S (#423): 10 s on a loaded PC timed out every time.
                quick_s = max(QUICK_MIN_S, min(self.quick_deadline_s, max(left(), patience())))
                quick_began = time.monotonic()
                sent, refused = self._quick_turn(head, owed, quick_s, focus=focus,
                                                 reply_ids=reply_ids)
                stage("quick_s", time.monotonic() - quick_began)
                result.sent += sent
                result.refused += refused
            self._answer_missed(head, waking, result, reply_ids, left)
            if "person" in (getattr(self._turn_looks, "dropped", None) or ()):
                # An answer to the person said only what the game does not back and was dropped,
                # and the quick turns did not answer in its place: each line still owed (all of
                # them when nothing went to the person, else the ones no sent line names) gets the
                # harness's "not sure", with the game's own facts and never the claim.
                owed_lines = self._missed(waking, result.sent)
                if owed_lines:
                    result.sent += self._send_honest(owed_lines, reply_ids, unsure=True)
        finally:
            self._turn_looks.dropped = None
            try:
                self.typing.clear(self.tag)
            except (OSError, TimeoutError):
                pass
        self.feedback = [f"to {r.to}: {r.reason}" for r in result.refused]
        # #363: an answer to the person that the harness refused, with nothing else sent to
        # them, is not an answer: the line stays unread and the turn tries again (on 12-18 the
        # France question was marked read after both answers were refused).
        refused_person = ("person" in senders
                          and not any(_answers_person(s.message) for s in result.sent)
                          and any(r.to == "person" or (r.to == "global" and "global" in reply_ids)
                                  for r in result.refused))
        owed_id = min((m.id for m in waking or () if m.frm == "person"), default=None)
        tries = self._person_tries.get(owed_id, 0) + 1 if owed_id is not None else 0
        if ((answer is None and not result.sent) or refused_person) and owed_id is not None \
                and tries >= HONEST_AFTER and (patience() <= 0 or tries >= REPLY_TRIES
                                               or self._chat_fails + 1 >= REPLY_TRIES):
            # Rehearsal 7 (12-24): two questions were never answered after a chat and a quick
            # timeout each. The second try that gets nothing answers each owed line honestly.
            result.sent += self._send_honest(self._questions(
                [m for m in waking or () if m.frm == "person"]), reply_ids)
            refused_person = False
        if (answer is None and not result.sent) or refused_person:
            if owed_id is not None:
                # Counted per person line, not shared with other senders' failures (PR #411 review).
                self._person_tries = {owed_id: self._person_tries.get(owed_id, 0) + 1}
            self._chat_fails += 1
            what = "answer refused" if refused_person else "no answer"
            if self._chat_fails < REPLY_TRIES:
                self._chat_retry_at = self.clock() + RETRY_S
                if "person" in senders and owed_id is not None:
                    self._tell_thinking(owed_id)
                self._log(f"responder {self.tag}: {what} to {', '.join(senders)}; "
                          f"trying again in {RETRY_S:.0f} s")
                if answer is not None:
                    self._after_reply(answer, senders, kind, result)
                self.mark("chat_reply", to=senders, path="none", waited_s=self._waited(waking),
                          refused=len(result.refused))
                return result
            self._log(f"responder {self.tag}: {what} to {', '.join(senders)} after "
                      f"{REPLY_TRIES} tries; marked read")
        self._chat_fails = 0
        self._chat_retry_at = float("-inf")
        self._person_tries = {}
        self.chat.mark_seen()
        waited, turn_s = self._waited(waking), round(time.monotonic() - began, 1)
        for sent in result.sent:
            self._log(f"{self.tag} -> {sent.message.to}: {sent.message.text}")
        self.mark("chat_reply", to=senders, path="quick" if result.timed_out or answer is None else "chat",
                  waited_s=waited, turn_s=turn_s, sent=len(result.sent),
                  **({"stages": self._stages_row(stages, turn_s, waking, result)}
                     if stages is not None else {}))
        if answer is not None:
            self._after_reply(answer, senders, kind, result)
        return result

    @staticmethod
    def _stages_row(stages: dict, turn_s: float, waking, result: TurnResult) -> dict:
        """The chat_reply row's ``stages`` (#816): pickup (the oldest waking line to the looks'
        start), looks, prompt (the turn's start to the chat model's call), model (the chat
        model's call), quick (a quick turn, its model included), checks (the rest of the turn:
        the line checks and send-backs, the post) and first_line_s (the oldest waking line to
        the turn's first line out)."""
        row = dict(stages)
        spent = sum(row.get(k) or 0.0 for k in ("prompt_s", "model_s", "quick_s"))
        row["checks_s"] = round(max(0.0, turn_s - spent), 2)
        stamps = [m.ts for m in waking or () if getattr(m, "ts", 0)]
        posted = [getattr(s.message, "ts", None) for s in result.sent]
        posted = [t for t in posted if isinstance(t, (int, float))]
        if stamps and posted:
            row["first_line_s"] = round(min(posted) - min(stamps), 2)
        return row

    def _answer_missed(self, head: str, waking, result: TurnResult, reply_ids, left) -> None:
        """With two or more of the person's lines owed, the ones the turn's lines left unanswered
        (``_missed``) get a quick turn of their own, then an honest line each (rehearsal 7: the
        retry answered "what happened to finland?" and never "whats italy up to lately?")."""
        if len(self._questions([m for m in waking or () if m.frm == "person"])) < 2:
            return
        if not any(_answers_person(s.message) for s in result.sent):
            return
        missed = self._missed(waking, result.sent)
        if not missed:
            return
        self._log(f"responder {self.tag}: {len(missed)} of the person's lines not answered yet: "
                  + "; ".join(f'"{m.text[:60]}"' for m in missed))
        focus = self._answer_first(missed) + " You already answered their other lines."
        sent, refused = self._quick_turn(head, ["person"], max(QUICK_MIN_S, min(self.quick_deadline_s,
                                                                                  left())),
                                         focus=focus, reply_ids=reply_ids)
        result.sent += sent
        result.refused += refused

    def _note_dropped(self, to: str) -> None:
        """A fact guard dropped a whole line to ``to`` (inside a chat turn: ``_turn``)."""
        from .chat import _norm

        dropped = getattr(self._turn_looks, "dropped", None)
        if dropped is not None:
            dropped.append(_norm(to))

    def _send_honest(self, lines, reply_ids=None, unsure: bool = False) -> list:
        """An honest short line to the person for each of ``lines`` (``_honest``), each one
        marked as the reply to its own line (rehearsal 8: both carried the newest owed line's id,
        so the answer to #5 pointed at #6). ``reply_ids`` is not used for the marks. ``unsure``:
        the model did answer, but the fact guard dropped it (``HONEST_UNSURE``)."""
        del reply_ids
        out = []
        for i, m in enumerate(lines or ()):
            text = self._honest(m, i, unsure=unsure)
            sent, _refused = self._send_own([{"to": "person", "text": text}], ["person"], final=True,
                                            reply_ids={"person": m.id})
            if not sent:
                # The repeat filter can empty a line the harness wrote (the same war facts asked
                # twice): the owed line still gets one, as is (PR #483 review).
                sent, _refused = self._send([{"to": "person", "text": text}], self._now_date(),
                                            {"person": m.id})
            if not sent:
                # nearly the same as the line just sent (chat_policy's repeat check): say so
                sent, _refused = self._send([{"to": "person", "text": HONEST_SAME}],
                                            self._now_date(), {"person": m.id})
            why = "the model's answer was dropped" if unsure else "no model answer in time"
            for item in sent:
                self._log(f"responder {self.tag}: answered honestly ({why}): {item.message.text}")
            out += sent
        return out

    def _tell_thinking(self, owed_id: int) -> None:
        """Tell the person once per owed line that the answer is coming (#423), when it has
        waited past REPLY_BOUND_S: the turn is retried, not given up. The line is the
        country's own (no reply mark), so it never counts as the answer."""
        told = getattr(self, "_thinking_told", None)
        if told is None:
            told = self._thinking_told = set()
        if owed_id in told:
            return
        waited = self._waited([m for m in self.chat.log.messages() if m.id == owed_id])
        if waited is None or waited < REPLY_BOUND_S:
            return
        try:
            sent, _refused = self._send([{"to": "person", "text": THINKING_LINE}], self._now_date())
        except Exception as exc:  # noqa: BLE001 - a notice must never cost the retry
            self._log(f"responder {self.tag}: could not say it is thinking: {exc}")
            return
        if sent:
            told.add(owed_id)
            self._log(f"responder {self.tag}: told the person the answer is coming "
                      f"(waited {waited:.0f} s)")

    def _after_reply(self, answer: dict, senders: list[str], kind: str, result: TurnResult) -> None:
        """What the chat turn staged, delivered and installed after the reply went out. With the
        chat thread running (#361) it goes to the commit thread: ``apply`` takes the plan lock,
        which a plan job holds for a minute or more, and the next line must not wait for it."""
        if self._chat_threaded():
            staged = _Staged(self.chat_host)
            self.chat_host.reset()
            self._queue_commit(staged, f"chat {kind}")
        else:
            result.applied = self.apply(self.chat_host, f"chat {kind}")
            self.chat_host.reset()
        self.plan_news = []
        self._mark_read("chat")
        self._take_quiet(answer, senders)
        if answer.get("wants_plan_change"):
            asked = "; ".join(f"{self._label(s)}" for s in senders) or "the game"
            self.queue_plan(f"you asked for a planning turn after talking with {asked}",
                            reply_to=senders)
            result.queued_plan = True

    def _person_line(self, line_id: int | None = None) -> str:
        """The text of chat line ``line_id``, or of the person's newest line to us ('' when none)."""
        from .chat_policy import asked_by_person

        try:
            llms = getattr(self.policy, "llm_tags", None)
            for m in reversed(self.chat.log.messages()):
                if (m.id == line_id) if line_id is not None else (
                        m.frm == "person" and asked_by_person(m, self.tag, llms)):
                    return str(m.text or "")
        except (AttributeError, OSError, TypeError):
            pass
        return ""

    def _take_quiet(self, answer: dict, senders) -> None:
        """The person asked for quiet (``quiet_days`` in an answer to them): no speak turn and no
        own line until then, and for at least initiative.QUIET_MIN_WALL_S real seconds unless the
        person writes again first; replies still go out. ``quiet_days`` 0 lifts it."""
        if "person" not in senders:
            return
        days, source = answer.get("quiet_days"), "model"
        said = " ".join(str(m.get("text") or "") for m in answer.get("messages") or []
                        if isinstance(m, dict) and str(m.get("to") or "").lower() in
                        ("person", "player", str(self.person or "").lower()))
        line = self._person_line()
        asked = asked_quiet(line, said)
        wall = asked_wall_s(line) if asked or (isinstance(days, int) and days > 0) else None
        if wall and isinstance(days, int) and days > 0:
            # game days and real minutes both asked for: whichever ends later
            until = self.initiative.set_quiet(self._now_date(), days, wall_s=wall)
            self.mark("quiet", days=days, until=until, source=source, wall_s=round(wall))
            self._log(f"responder {self.tag}: quiet for {days} game days "
                      f"(and at least {wall / 60:.0f} real minutes, asked for)")
            return
        if wall:
            # Real minutes asked for hold for those minutes (#423): "hold off messaging me for 5
            # minutes" came back as quiet_days 0, which lifted the quiet instead of setting it.
            held = self.initiative.set_quiet_wall(self._now_date(), wall)
            self.mark("quiet", days=0, until=None, source="harness" if days is None else source,
                      wall_s=round(held))
            self._log(f"responder {self.tag}: quiet for {held / 60:.0f} real minutes (asked for)")
            return
        if days == 0 and asked:
            days = None                 # a 0 to a line that asks for quiet is not a lift
        elif days == 0 and not self.initiative.quiet_left(self._now_date()) \
                and not self.initiative.quiet_wall_left():
            self.initiative.person_spoke(self._now_date())
            return                      # nothing to lift: no quiet was held
        if days is None:
            # Rehearsal 6 (12-19): the quick session answered "keep it quiet, dont ping me" with
            # "got it, radio silence" and no quiet_days; nothing held the next own lines. The
            # person's own words (or our yes to them) are enough.
            if asked:
                days, source = QUIET_DEFAULT_DAYS, "harness"
            elif QUIET_LIFT.search(line) and self.initiative.quiet_left(self._now_date()):
                # "ok no need to keep it quiet anymore": the person asks us to talk again (PR #401
                # review); the model said nothing about it, so the harness lifts the quiet.
                days, source = 0, "harness"
            else:
                self.initiative.person_spoke(self._now_date())
                return
        until = self.initiative.set_quiet(self._now_date(), days)
        answer = {**answer, "quiet_days": days}
        self.mark("quiet", days=days, until=until, source=source,
                  wall_s=round(self.initiative.quiet_wall_left()))
        self._log(f"responder {self.tag}: quiet for {answer.get('quiet_days')} game days "
                  f"(and at least {round(self.initiative.quiet_wall_left() / 60)} real minutes)")

    def _fix_once(self, session, result: TurnResult, senders, deadline, shape=None,
                  reply_ids: dict | None = None, facts: str | None = None) -> None:
        """Send the lines that can be fixed (a bot's words, a repeated phrase) back to ``session``
        once; its second answer goes out with what still repeats dropped (#350). ``deadline``:
        the seconds the ask may take, read when it is needed; ``shape``: what turns the second
        answer's messages into ``{to, text}`` lines (the quick session answers in loose shapes)."""
        fixable = [r for r in result.refused if "limit" not in r.reason
                   and not r.reason.startswith("not sent:")]
        if not fixable:
            return
        guard = getattr(self, "fact_guard_session", None)
        if guard is not None:
            # The fact_guard role has a model of its own (role_models.py): that session never saw
            # the turn, so the lines themselves go with the reasons.
            again = guard.ask(
                f"You play {self.tag}. These chat messages you wrote were not sent:\n- "
                + "\n- ".join(f"to {r.to or '?'}: {getattr(r, 'text', '')!r} ({r.reason})"
                               for r in fixable)
                + "\nReply with a JSON object {\"messages\": [{\"to\": ..., \"text\": ...}]}: "
                  "the messages fixed, or [] to drop them.",
                deadline_s=deadline())
        else:
            again = session.ask(
                "These messages were not sent:\n- " + "\n- ".join(
                    f"to {r.to or '?'}: {r.reason}" for r in fixable)
                + "\nReply with the JSON object again: the messages fixed, or [] to drop them.",
                deadline_s=deadline(), **_booked_as(session, "fact_guard"))
        fixed = _parse_answer(again)
        if fixed:
            messages = fixed.get("messages")
            sent2, refused2 = self._send_own(shape(messages) if shape else messages, senders,
                                             final=True, reply_ids=reply_ids, facts=facts)
            result.sent += sent2
            result.refused = [r for r in result.refused if r not in fixable] + refused2

    def _waited(self, waking) -> float | None:
        """Wall seconds from the oldest waking line to now: the reply latency the sender feels."""
        stamps = [m.ts for m in waking or () if getattr(m, "ts", 0)]
        return round(time.time() - min(stamps), 1) if stamps else None

    def _quick_turn(self, head: str, owed: list[str], deadline_s: float, focus: str = "",
                    reply_ids: dict | None = None) -> tuple[list, list]:
        """The quick session's answer to ``owed`` (no tools, the prompt alone): the reply that keeps
        the person's wait inside REPLY_BOUND_S when the chat turn could not give one."""
        who = ", ".join(owed)
        began = time.monotonic()
        try:
            with self._turn_lock("quick"):
                tree = self._tree_text("quick")
                prompt = (head + ("\n\n" + tree if tree else "")
                          + f"\n\n{who} wrote to you and is waiting for this turn's answer: a line "
                            "for each of their lines you have not answered, or none. "
                            "Reply with the JSON object: {\"messages\": [{\"to\": \"<who>\", "
                            "\"text\": \"...\"}], \"wants_plan_change\": false"
                          + (QUICK_QUIET_FIELD if self.person and "person" in owed else "")
                          + "}." + focus)
                reply = self.quick_session.ask(prompt, deadline_s=deadline_s)
            self._tier_after("quick", reply)
        except BaseException:
            self._tier_after("quick", None, failed=True)
            raise
        self.turns.append({"role": "quick", "kind": "reply", "prompt": prompt, "senders": owed,
                           "timed_out": getattr(reply, "timed_out", False)})
        if getattr(reply, "timed_out", False) or getattr(reply, "is_error", False):
            self._log(f"responder {self.tag}: quick turn: "
                      f"{getattr(reply, 'error', '') or 'timed out'}")
            return [], []
        answer = _parse_answer(reply) or {"messages": []}
        messages = _quick_messages(answer.get("messages"), owed)
        self._take_quiet(answer, owed)
        if answer.get("wants_plan_change"):
            self.queue_plan(f"you asked for a planning turn after talking with {who}", reply_to=owed)
        result = TurnResult()
        left = deadline_s - (time.monotonic() - began)
        ids = {} if reply_ids is None else reply_ids
        facts = self._facts.get("quick")
        result.sent, result.refused = self._send_own(messages, owed, final=left < QUICK_FIX_S,
                                                     reply_ids=ids, facts=facts)
        if left >= QUICK_FIX_S:
            self._fix_once(self.quick_session, result, owed,
                           lambda: max(3.0, deadline_s - (time.monotonic() - began)),
                           shape=lambda ms: _quick_messages(ms, owed), reply_ids=ids, facts=facts)
        return result.sent, result.refused

    # --- the plan job --------------------------------------------------------------------------

    def _tell_held(self, texts: list[str], job: Job) -> None:
        """Tell the LLM at once that its lines to the person were held back, and what still waits for
        its answer (#1479): it may have asked them something, and nobody will answer. When the turn
        was itself about a held line, the next turn that comes is told instead: no chain of turns."""
        from . import deskcmd

        quoted = "; ".join(f'"{" ".join(t.split())[:300]}"' for t in texts)
        reason = (f"{HELD_LINE}{quoted}. No answer will come: do not wait for one. If you asked them "
                  "something, decide it yourself now, within what you were told before")
        route = deskcmd.REQUEST_HOLDS.get(self.tag.upper())
        if waits := (route.unanswered() if route is not None else ""):
            reason += f". Requests that wait for your answer (answer_request): {waits}"
        if any(str(r).startswith(HELD_LINE) for r in job.reasons):
            self._held_lines = reason
        else:
            self.queue_plan(reason)

    def queue_plan(self, reason: str, reply_to=(), alerts=(), reviews=()) -> None:
        with self._job_lock:
            if self._job is None:
                self._job = Job()
            if held := self.__dict__.pop("_held_lines", ""):
                self._job.reasons.insert(0, held)
            known = {r.get("id") for r in self._job.reviews}
            self._job.reviews += [r for r in reviews if r.get("id") not in known]
            if reason not in self._job.reasons:
                if len(self._job.reasons) < MAX_REASONS:
                    self._job.reasons.append(reason)
                else:
                    self._job.more += 1
            for party in reply_to:
                if party not in self._job.reply_to:
                    self._job.reply_to.append(party)
            # The 40 most severe, oldest first among equals: a burst cannot push a war out.
            self._job.alerts = sorted(self._job.alerts + list(alerts), key=lambda a: -a.severity)[:40]
            running = self._job_thread is not None and self._job_thread.is_alive()
        if not self.threaded:
            return
        if not running:
            self._job_thread = threading.Thread(target=self._run_jobs, daemon=True,
                                                name=f"plan-job-{self.tag}")
            self._job_thread.start()

    def _take_job(self) -> Job | None:
        with self._job_lock:
            job, self._job = self._job, None
            return job

    def _run_jobs(self) -> None:
        while True:
            gathered = self._gather()
            job = self._take_job()
            if job is None:
                return
            job.gathered_s = gathered
            try:
                self.plan_job(job)
            except Exception as exc:  # noqa: BLE001 - a failed job must not end the responder
                self._log(f"responder {self.tag}: plan job failed: {type(exc).__name__}: {exc}")
                self._review_unanswered(job, f"{type(exc).__name__}: {exc}")
            finally:
                self._plan_ended = self._mono()

    def _gather(self) -> float:
        """Let news that can wait gather (#652): the queued job is left where more reasons join it
        until ``plan_gather_s`` wall seconds have passed since the last planning turn ended. It
        starts at once when it is urgent, owes someone an answer, has a goal review due, or was
        asked for (``_can_wait``), when the clock is held for it, and when the responder stops.
        Returns the seconds waited."""
        if self.plan_gather_s <= 0:
            return 0.0
        began = self._mono()
        while not self._stopping.is_set():
            with self._job_lock:
                job = self._job
                waits = job is not None and _can_wait(job)
            if not waits or getattr(self.clock_hold, "holding", False):
                break
            left = self.gather_s() - (self._mono() - self._plan_ended)
            if left <= 0:
                break
            self._gather_wait(min(left, GATHER_POLL_S))
        return max(0.0, self._mono() - began)

    def at_war(self) -> bool:
        """Is the country fighting anyone now, by its war ledger (False when there is none)?"""
        ledger = getattr(getattr(self, "perception", None), "ledger", None)
        try:
            return bool(ledger.fighting()) if ledger is not None else False
        except Exception:  # noqa: BLE001 - unknown is peace: the longer gather
            return False

    def gather_s(self) -> float:
        """The gather in force (#768): ``plan_gather_war_s`` (a third of the gather when not set)
        while the country is at war, when news that can wait is about its own fronts; the whole
        gather in peace."""
        if self.plan_gather_s <= 0 or not self.at_war():
            return self.plan_gather_s
        if self.plan_gather_war_s is not None:
            return self.plan_gather_war_s
        return self.plan_gather_s * GATHER_WAR_SHARE

    def _gather_wait(self, seconds: float) -> None:
        self._stopping.wait(seconds)

    def run_pending_job(self) -> TurnResult | None:
        """Run the queued plan job in this thread (threaded=False, the tests)."""
        job = self._take_job()
        return self.plan_job(job) if job is not None else None

    def plan_job(self, job: Job) -> TurnResult:
        """One planning turn. The game clock is held from here until its orders are applied
        (#481), when this session may hold it (``clock_hold``)."""
        hold = self.clock_hold
        # the model slot (#576) first: a country queued behind others waits with the game running
        with self._slot("plan"):
            if hold is None:
                return self._plan_job(job)
            if hold.mark_fn is None:
                hold.mark_fn = self.mark
            pace.begin(hold, "; ".join(job.reasons[:2])[:160],
                       urgent=pace.urgent_for(hold, getattr(job, "alerts", ())))
            try:
                return self._plan_job(job)
            finally:
                hold.end()

    def _plan_job(self, job: Job) -> TurnResult:
        result = TurnResult()
        # A job only goal reviews woke goes to the goal_review session when that role has a model
        # of its own (role_models.py); its tree marks and tier A diffs are keyed to that session.
        role = ("goal_review" if self.review_session is not None and _review_only(job) else "plan")
        with self._wake_lock:
            held, self.held_back = list(self.held_back), []
        if held:
            job.reasons.append("also seen since the last wake (not woken for again): "
                               + "; ".join(held))
        if job.more:
            job.reasons.append(f"and {job.more} more wakes while this turn was queued (see the situation)")
        rules = plan_readback.prompt_rules(self.plan.get("rules") or [])
        committer = getattr(self, "_committer", None)
        late = committer.refused() if committer is not None else []
        with self._standing_lock:
            told = list(self.standing_news) if role == "plan" else []
        # The newest chat line this prompt shows: a person's line after it was not seen (#363).
        known = self.chat.log.messages()
        shown_id = known[-1].id if known else 0
        # The game date the prompt is written on: its lines go out after apply(), which took 200
        # to 470 s in rehearsal 6 (12-19), four to nine game months at that speed.
        # The hour the game stands at under the hold (#481); the tick's date is days behind it.
        hold_hour = self._hold_hour()
        job_date = self._now_date()
        head = (
            f"Planning turn for {self.tag} ({job_date or self._date() or 'date unknown'}). Why now:\n- "
            + "\n- ".join(job.reasons)
            + (("\n\nAlerts (most severe first):\n- " + "\n- ".join(a.line() for a in job.alerts[:20]))
               if job.alerts else "")
            + "\n\nThe chat (newest last):\n" + ("\n".join(self._history()) or "(empty)")
            + "\n\n")
        head_rest = (f"\nSummary: {self.plan.get('summary', '')}"
            + ("\n" + baked.goals_line(self.plan).rstrip() if baked.goals_line(self.plan) else "")
            + self._plan_done_line(self._now_date())
            + self._late_refused_text(late)
            + self._standing_news_text(told)
            + plan_readback.held_text(self.plan.get("rules") or [])
            + self._reflex_text())
        self._fresh(demand=True)                                       # #1082
        images = self._images()
        self.mark("plan_start", reasons=[r[:160] for r in job.reasons[:4]],
                  alerts=[getattr(a, "ident", "") for a in job.alerts[:12]], hour=hold_hour,
                  urgent=_urgent(job.alerts),
                  **({"gathered_s": round(job.gathered_s, 1)} if job.gathered_s else {}))
        began = time.monotonic()
        stall = self._stall_watch(threading.get_ident())
        wait_s = None
        try:
            # Tier A is cut for the process that answers: a month change between building it and
            # ask would otherwise start a fresh process and hand it only the diff.
            with self._turn_lock(role):
                tree = self._tree_text(role)
                rules_sid = self._session_id(role)
                rules_text = self._rules_diff.push(role, rules, rules_sid)
                starts = getattr(self._session_for(role), "starts", None)
                prompt = (head + rules_text + head_rest + ("\n\n" + tree if tree else "")
                          + ("\n\n" + self._review_text(job.reviews) if job.reviews else "")
                          + "\n\nRead what you need, check and stage your rules, and reply with the "
                            "JSON object. " + baked.REPLAN_TEXT + "Put in messages whatever you want "
                            "to write now; [] if nothing. They are for "
                            "other countries and your faction"
                          + (": your chat turn answers the person, not this one."
                             if self.person and "person" not in job.reply_to else
                             "; a line to the person only answers what they asked for this turn."
                             if self.person else "."))
                self.plan_host.take_timings()          # this turn's calls only (#631)
                stall.cancel()
                wait_s = round(time.monotonic() - began, 3)
                reply = self._session_for(role).ask(prompt, images, deadline_s=self.plan_deadline_s)
        except BaseException:
            stall.cancel()
            self._tier_after(role, None, failed=True)
            self._rules_diff.forget(role)
            raise
        self._tier_after(role, reply)
        self._rules_after(role, rules_sid, reply)
        # At the deadline, what the answered calls staged stands (#631).
        kept = None
        if getattr(reply, "timed_out", False):
            changes, refused = self.plan_host.settled_changes()
            if changes["rules"] or changes["drop"] or changes["say"]:
                kept = _Staged(self.plan_host, changes, refused)
        partial = {}
        if kept is not None:
            partial["kept"] = ([str(r.get("id")) for r in changes["rules"]]
                               + [f"drop {r}" for r in changes["drop"]]
                               + [f"say {s.get('id')}" for s in changes["say"]])[:12]
        self.mark("decided", timed_out=bool(getattr(reply, "timed_out", False)),
                  error=bool(getattr(reply, "is_error", False)), seconds=getattr(reply, "elapsed_s", None),
                  wait_s=wait_s,
                  **_turn_measures(reply, prompt, rules_text, starts, self._session_for(role)),
                  **_tool_times(self.plan_host.take_timings()), **partial)
        self.turns.append({"role": "plan", "prompt": prompt, "reasons": list(job.reasons),
                           "timed_out": getattr(reply, "timed_out", False)})
        if getattr(reply, "timed_out", False) or getattr(reply, "is_error", False):
            result.timed_out = bool(getattr(reply, "timed_out", False))
            result.error = getattr(reply, "error", "") or ("timed out" if result.timed_out else "error")
            self._log(f"responder {self.tag}: plan job: {result.error}")
            if kept is None:
                self.plan_host.reset()
                self._report(job, ["the planning turn did not finish; nothing changed"])
            else:
                self._apply_partial(job, kept, result)
            self._review_unanswered(job, result.error)
            return result
        if late and committer is not None:
            committer.shown(late)            # a turn that finished saw them (#595)
        if told:
            with self._standing_lock:        # and the standing pass's lines (#1459)
                self._standing_shown = told[-1][0]
                self.standing_news = [p for p in self.standing_news if p[0] > self._standing_shown]
        answer = _parse_answer(reply) or {"rules": [], "summary": ""}
        self.plan_host.stage(answer)
        calls = [f"{name}: {'refused' if out.is_error else 'ok'}" for name, _a, out in self.plan_host.calls
                 if name not in ("plan", "look")]
        if self.clock_hold is not None:
            # the mod reads its orders on the game's hourly tick: they need the clock to run
            self.clock_hold.applying()
        started = time.monotonic()
        result.applied = self.apply(self.plan_host, "plan job")
        self.mark("applied", applied=[str(a)[:160] for a in (result.applied or [])][:12],
                  apply_s=round(time.monotonic() - started, 3))
        if answer.get("summary"):
            with self._plan_lock:
                self.plan = {**self.plan, "summary": str(answer["summary"])}
        self._take_goals(answer, job)
        self.plan_host.reset()
        self._mark_read(role)
        # The plan job may speak first too (#323): through the initiative's budget, except a
        # line to whoever asked for the job. Its lines are the country's own (reply_ids={}):
        # none of them is ever taken for the answer the person is owed (#363).
        messages = self._plan_lines_to_person(answer.get("messages"), job, shown_id)
        messages = self._plan_lines_fresh(messages, job, job_date)
        # What the job's prompt showed backs its lines, as a speak turn's does (rehearsal 6: its
        # lines skipped the fact check).
        facts = self._facts.get(role)
        if facts is not None:
            facts = "\n".join([facts, *(str(r) for r in job.reasons),
                               *(a.line() for a in job.alerts[:20])])
        result.sent, result.refused = self._send_own(messages, job.reply_to, reply_ids={},
                                                     facts=facts)
        for sent in result.sent:
            self._log(f"{self.tag} -> {sent.message.to} (plan job): {sent.message.text}")
        facts = result.applied or (["checked orders, changed nothing"] if calls else
                                   ["no change to the plan"])
        self.plan_news = facts
        self._report(job, facts)
        return result

    def _stall_watch(self, thread_id: int) -> threading.Timer:
        """A timer that writes one ``plan_stall`` row if the planning turn of ``thread_id`` has
        not reached its model call after PLAN_STALL_S (#759): where the thread stands, so a
        turn that waits (283 s in the first live soak) says on what. Cancel it at the call."""
        def late() -> None:
            self.mark("plan_stall", seconds=PLAN_STALL_S, where=_where(thread_id))
            self._log(f"responder {self.tag}: the planning turn has not reached its model call "
                      f"after {PLAN_STALL_S:g} s: " + " < ".join(reversed(_where(thread_id, 4))))

        timer = threading.Timer(PLAN_STALL_S, late)
        timer.daemon = True
        timer.name = f"plan-stall-{self.tag}"
        timer.start()
        return timer

    def _reflex_text(self) -> str:
        """The reflexes section of a planning prompt under a paced hold (#760); '' otherwise."""
        if not self._paced():
            return ""
        hold = self.urgent_hold if self.urgent_hold is not None else self.clock_hold
        cap = getattr(getattr(hold, "pace", None), "cap_s", pace.CAP_S)
        try:
            return "\n\n" + reflexes.coverage(self.plan.get("rules") or [], self.tag, cap,
                                              self._fired_rules())
        except Exception as exc:  # noqa: BLE001 - the section is a help, the turn still runs
            self._log(f"responder {self.tag}: reflexes: {type(exc).__name__}: {exc}")
            return ""

    def _plan_lines_fresh(self, messages, job: Job, job_date) -> list:
        """A plan job's own lines, unless the game moved on more than KEY_MAX_AGE_DAYS since its
        prompt was written. Rehearsal 6 (12-19): "whole commonwealth jumping in on day one" went
        to global on 1940-07-24 from a job begun 1939-12-18, and "norway's about to join them" on
        1941-04-02, after Norway had capitulated (1940-09-19)."""
        from .chat import _norm

        if not isinstance(messages, list) or not messages:
            return messages
        start, now = game_day(job_date), game_day(self._now_date())
        if start is None or now is None or now - start <= KEY_MAX_AGE_DAYS:
            return messages
        replies = {_norm(str(p)) for p in job.reply_to}
        kept = []
        for item in messages:
            if isinstance(item, dict) and _norm(str(item.get("to") or "")) not in replies:
                self._log(f"responder {self.tag}: plan job line dropped: {now - start} game days "
                          f"old: {str(item.get('text') or '')[:160]}")
                continue
            kept.append(item)
        return kept

    def _plan_lines_to_person(self, messages, job: Job, shown_id: int) -> list:
        """A plan job's messages without its lines to the person, unless the person asked for this
        job and has written nothing since its prompt was built (#363). The job's prompt is minutes
        old when it sends: on 12-18 three of its lines reached the person, each written from a
        chat that missed 2 to 7 of their lines, and one was taken for the answer to a question it
        never saw."""
        from .chat import _norm
        from .chat_policy import asked_by_person

        if not isinstance(messages, list):
            return messages
        asked = "person" in [_norm(str(p)) for p in job.reply_to]
        llms = getattr(self.policy, "llm_tags", None)
        since = [m for m in self.chat.log.messages()
                 if m.id > shown_id and asked_by_person(m, self.tag, llms)] if asked else []
        kept, held = [], []
        for item in messages:
            if isinstance(item, dict) and _norm(str(item.get("to") or "")) == "person" and (
                    not asked or since):
                why = ("the person wrote since this turn began" if asked
                       else "the person did not ask for this planning turn")
                self._log(f"responder {self.tag}: plan job line to the person held back ({why}): "
                          f"{str(item.get('text') or '')[:160]}")
                if not asked:       # else their new line starts a turn of its own
                    held.append(str(item.get("text") or ""))
                continue
            kept.append(item)
        if held:
            self._tell_held(held, job)
        return kept

    def _apply_partial(self, job: Job, staged: _Staged, result: TurnResult) -> None:
        """A planning turn that reached its deadline after staging (#631): each staged rule was
        checked whole and its call answered "staged", so it is applied, not asked for again at
        the cost of another turn. No answer came: no summary, goals or lines."""
        if self.clock_hold is not None:
            self.clock_hold.applying()
        started = time.monotonic()
        try:
            result.applied = self.apply(staged, "plan job (partial)")
        finally:
            self.plan_host.reset()
        self.mark("applied", applied=[str(a)[:160] for a in (result.applied or [])][:12],
                  apply_s=round(time.monotonic() - started, 3), partial=True)
        facts = ["the planning turn did not finish; what it had staged was applied (partial)",
                 *result.applied]
        self.plan_news = facts
        with self._wake_lock:                # the next planning turn is told it was cut short
            self.held_back.append("your last planning turn reached its deadline; only what it had "
                                  "staged by then was applied")
        self._report(job, facts)

    def _report(self, job: Job, facts: list[str]) -> None:
        """What the plan job really did (the tool and delivery results), for the harness log and
        the spectators' feed. Never to the chat: on 12-18 "Update on my orders: ..." lines and a
        2,000-character rule dump reached the person as chat (#338). The model reads the same
        facts in its next chat prompt (plan_news) and may say what it likes about them."""
        who = f" (asked by {', '.join(job.reply_to)})" if job.reply_to else ""
        self._log(f"responder {self.tag}: plan job{who}: " + "; ".join(dict.fromkeys(facts)))

    # --- the model's goal reviews (#510) ------------------------------------------------------------

    def _review_check_when(self, when) -> str | None:
        """Why a review's condition cannot be judged, or None: the add_rule vocabulary, judged by
        the live-rule judge, so only while the live channel is on."""
        try:
            tools._baked_condition(when)
        except ValueError as exc:
            return str(exc)
        if getattr(self, "live_rules", None) is None:
            return ("a condition is judged only while the live channel is on; use after or "
                    "every_months")
        return self.live_rules.check({"when": when})

    def _review_tool(self, name: str, args: dict) -> tuple[bool, str]:
        """The goal review tools (goal_review.SPECS): ``(ok, text)``."""
        today = self._now_date()
        if name == "drop_goal_review":
            review = self.reviews.drop(str(args.get("id")))
            if review is None:
                ids = ", ".join(sorted(self.reviews.scheduled)) or "(none)"
                return False, f"there is no goal review {args.get('id')!r}; scheduled: {ids}"
            if review.get("trigger") == "when" and getattr(self, "live_rules", None) is not None:
                self.live_rules.drop(goal_review.RULE_PREFIX + review["id"])
            self.mark("goal_review_dropped", review=review["id"])
            goal_review.record(self.run_dir, self.tag, today, f"review {review['id']} dropped")
            return True, f"goal review {review['id']} dropped."
        before = self.reviews.scheduled.get(str(args.get("id")))
        ok, text, review = self.reviews.schedule(args, today, self._review_check_when)
        if not ok:
            return False, text
        if (before is not None and before.get("trigger") == "when" and review["trigger"] != "when"
                and getattr(self, "live_rules", None) is not None):
            # replaced by another trigger: the judge stops holding the old condition
            self.live_rules.drop(goal_review.RULE_PREFIX + review["id"])
        self.mark("goal_review_set", review=review["id"], trigger=review.get("trigger"),
                  due=review.get("due"), when=review.get("when"), note=review.get("note"))
        goal_review.record(self.run_dir, self.tag, today,
                           f"review {review['id']} set: {goal_review.Reviews.describe(review)}",
                           note=review.get("note"))
        if review["trigger"] == "now":
            self._review_due({**review, "due_on": review.get("set_on")}, "you started it")
        elif review["trigger"] == "when":
            self._hold_review(review)
        return True, text

    def _hold_review(self, review: dict) -> None:
        """Have the live-rule judge hold a conditional review (a rule with no orders that fires
        once; _fire_rule turns it into the review)."""
        live = getattr(self, "live_rules", None)
        if live is None:
            return
        live.add({"id": goal_review.RULE_PREFIX + review["id"], "when": review.get("when"),
                  "do": [], "goal_review": review["id"]})

    def _reviews_tick(self) -> None:
        """Date reviews that came due, and conditional ones the judge does not hold yet (a fresh
        launch resets what it holds). Nothing here when the model scheduled nothing."""
        reviews = getattr(self, "reviews", None)
        if reviews is None or not reviews.scheduled:
            return
        live = getattr(self, "live_rules", None)
        if live is not None:
            with reviews._lock:         # _fire_rule takes it too: no re-hold of a review just run
                for review in reviews.conditional():
                    if review.get("id") and not live.held(goal_review.RULE_PREFIX + review["id"]):
                        self._hold_review(review)
        for review in reviews.due(self._now_date()):
            why = (f"the game date passed {review.get('after')}" if review.get("trigger") == "after"
                   else f"every {review.get('every_months')} game month(s)")
            self._review_due(review, why)

    def _review_due(self, review: dict, why: str) -> None:
        """Wake a planning turn for ``review``: what the model asked to be woken for, nothing more."""
        review = {**review, "why_due": why}
        self.mark("goal_review_due", review=review.get("id"), trigger=review.get("trigger"),
                  why=why)
        goal_review.record(self.run_dir, self.tag, self._now_date(),
                           f"review {review.get('id')} due: {why}", note=review.get("note"))
        self.queue_plan(f"the goal review you scheduled: {review.get('id')} ({why})",
                        reviews=[review])

    def _review_unanswered(self, job: Job, why: str) -> None:
        """A review whose planning turn did not finish: recorded, shown at the next review, and an
        after or when review put back once (an every_months one comes round again anyway)."""
        for review in job.reviews:
            back = review.get("trigger") in ("after", "when") and not review.get("retried")
            self.reviews.add_outcome({"date": self._now_date(), "source": f"review {review.get('id')}",
                                      "decision": "not answered", "goals": list(self.plan.get("goals") or []),
                                      "why": f"the planning turn did not finish ({why})"})
            if back:
                self.reviews.restore({k: v for k, v in review.items() if k not in ("due_on", "why_due")}
                                     | {"retried": True})
            self.mark("goal_review", reviews=[review.get("id")], decision="not answered", why=why,
                      put_back=back)
            goal_review.record(self.run_dir, self.tag, self._now_date(),
                               f"review {review.get('id')}: not answered ({why})"
                               + ("; put back once" if back else ""))

    def _review_text(self, reviews: list[dict]) -> str:
        """The goal review section of a planning turn: the model's note, its goals, its reasoning
        then and since, and its focus tree."""
        from . import focus_tree

        lines = ["Goal review. You asked to be woken for:"]
        for r in reviews:
            lines.append(f"- {goal_review.Reviews.describe(r)}, due {r.get('due_on') or '?'} because "
                         f"{r.get('why_due') or '?'}. Your note: {r.get('note') or '(none)'}")
        goals = [str(g) for g in self.plan.get("goals") or []]
        lines += ["", "Your goals now:", *([f"- {g}" for g in goals] or ["(none)"])]
        if self.plan.get("analysis"):
            lines += ["", f"Your reasoning when you set them before the game: {self.plan['analysis']}"]
        lines += ["", "Your earlier goal reviews and changes (newest last):", self.reviews.history_text(),
                  "", "Your goal reviews still scheduled:", self.reviews.scheduled_text()]
        index = getattr(self.channel, "index", None)
        tree = ""
        if index is not None:
            try:
                tree = focus_tree.tree_text(index, self.tag, completed=self._focuses_done())
            except Exception as exc:  # noqa: BLE001 - the tree is a help, the review still runs
                self._log(f"responder {self.tag}: focus tree not read: {type(exc).__name__}: {exc}")
        lines += ["", "Your focus tree:", tree or "(not read: open the focus view)"]
        lines += ["", "Keep, change or drop your goals; schedule_goal_review sets when you look "
                      "again (nothing is scheduled unless you do). Answer with goals_decision (keep, "
                      "change or drop), goals (the new list, when you change them) and goals_why."]
        return "\n".join(lines)

    def _focuses_done(self) -> list[str]:
        watch = getattr(self.sight, "watch", None) if self.sight is not None else None
        state = getattr(watch, "focus_state", None)
        if state is None:
            return []
        try:
            got = state()
            return list(got[0] or []) if got else []
        except Exception:  # noqa: BLE001 - no focus state: nothing marked done
            return []

    def _take_goals(self, answer: dict, job: Job) -> None:
        """The goals a planning turn answered with (#467), and a goal review's outcome (#510):
        kept with the plan, saved, and written to the timeline and decisions.jsonl."""
        decision = answer.get("goals_decision")
        decision = decision if decision in goal_review.DECISIONS else None
        new = ([str(g) for g in answer["goals"] if str(g).strip()]
               if isinstance(answer.get("goals"), list) else [])
        before = [str(g) for g in self.plan.get("goals") or []]
        if decision == "drop":
            goals = []
        elif new and decision != "keep":
            goals = new
        else:
            goals = before            # an empty list, or keep, changes nothing (#467)
        if decision is None or (decision == "change" and goals == before):
            decision = "change" if goals != before else "keep"
        changed = goals != before
        if changed:
            # Its own goals, changed when it likes (#467): kept with the plan and saved now (apply
            # saved before they changed, or not at all when no rule changed).
            with self._plan_lock:
                self.plan = {**self.plan, "goals": goals}
                committer = getattr(self, "_committer", None)
                try:
                    if self.live and committer is not None:
                        # after the rules' write this turn submitted: the newest plan wins (#595)
                        committer.submit(json.loads(json.dumps(self.plan)))
                    else:
                        baked.save(self.run_dir, self.plan,
                                   baked.compile_plan(self.plan, self.tag, self.channel,
                                                      self._watch()))
                except Exception as exc:  # noqa: BLE001 - the goals stay in memory either way
                    self._log(f"responder {self.tag}: new goals not saved: {type(exc).__name__}: {exc}")
        if not job.reviews and not changed:
            return
        date = self._now_date()
        why = str(answer.get("goals_why") or "")
        ids = [r.get("id") for r in job.reviews]
        source = f"review {', '.join(map(str, ids))}" if ids else "planning turn"
        self.reviews.add_outcome({"date": date, "source": source, "decision": decision,
                                  "goals": goals, "before": before, "why": why})
        self.mark("goal_review" if ids else "goals_changed", reviews=ids, decision=decision,
                  goals=goals, before=before, why=why[:600],
                  scheduled=sorted(self.reviews.scheduled))
        goal_review.record(self.run_dir, self.tag, date, f"{source}: {decision}", goals=goals,
                           before=before, why=why, scheduled=sorted(self.reviews.scheduled))

    # --- wakes from the game ---------------------------------------------------------------------

    def interest(self) -> set[str]:
        tags = {self.tag, *self.llm_tags}
        if self.person:
            tags.add(self.person)
        for channel in self.factions.of(self.tag):
            tags |= set(self.factions.members(channel))
        return tags

    def line_alerts(self, lines: list[str]) -> list:
        """The Tracks 8/9 line detectors, the say lines and the evt/ctl lines touching us."""
        out = []
        date = self._date() or ""
        try:
            from . import air_page, dlc_page, navy_page, spy_page, topbar_alerts

            # small hourly plane losses are summed, not a wake each (rehearsal 10)
            tally = self.__dict__.setdefault("_air_losses", air_page.LossTally())
            for line in lines:
                out += navy_page.alerts_from_line(line, self.tag, date)
                out += air_page.alerts_from_line(line, self.tag, date, tally=tally)
            out += spy_page.detect_lines(lines, self.tag)
            out += dlc_page.detect_lines(lines, self.tag)
            out += topbar_alerts.detect(self, lines, date)      # the alert strip (#832)
            from . import country_watch

            out += country_watch.detect(self, lines, date)     # energy, invasions, trains (#935)
            from . import facility_watch

            out += facility_watch.detect_lines(lines, self.tag, date)  # facility captured (B34)
            # gap rows
            from . import focus_external

            out += focus_external.detect(self, lines, date)    # a focus completed for us (B33)
            from . import wargoal_ready

            out += wargoal_ready.detect_lines(lines, self.tag, date)  # a war goal available (A21)
            from . import doctrine_watch

            out += doctrine_watch.detect(self, lines, date)    # mastery rewards, milestones (B32)
            # partial rows (#1051)
            from . import autonomy_watch

            out += autonomy_watch.detect(self, lines)     # autonomy level changed, named (A47, #1052)
            from . import picks

            out += picks.detect(self, lines, date)          # something new to take wakes (A20, A53)
            from . import wing_watch

            out += wing_watch.detect(self, lines)          # planes delivered (B16)
            from . import construction_watch

            out += construction_watch.detect(self, lines)  # the state a building finished in (B15)
            from . import party_watch

            out += party_watch.detect(self, lines)             # other countries' pies (G1)
            from . import generals_watch

            out += generals_watch.detect(self, lines, date)    # generals wounded, ill, captured (B31)
            from . import idle_research

            out += idle_research.detect(self, lines)           # an idle research slot, live (#946)
            from . import diplo_paused, focus_stall

            out += focus_stall.detect(self, lines)             # a focus not progressing (#964)
            out += diplo_paused.detect(self, lines)            # relations paused, no PP (#965)
            from . import event_lines

            out += event_lines.detect_lines(
                lines, self.tag, date, tally=self.__dict__.setdefault("_battles", event_lines.BattleTally()),
                interest=self.interest())
            # Our states bombed (#829): a wake when a state's damage rose.
            from . import bomb_alerts

            bombs = self.__dict__.setdefault("_bombs", bomb_alerts.BombWatch(self.tag))
            out += bombs.lines(lines, getattr(getattr(self, "perception", None), "state_name", None), date)
        except Exception as exc:  # noqa: BLE001 - a detector must never stop the responder
            self._log(f"responder {self.tag}: line detectors: {exc}")
        ledger = getattr(self, "production", None)
        if ledger is not None:
            out += ledger.tick(lines)                   # never raises (#570)
        from . import say_rules

        interest = self.interest()
        # With the fast path the evt/ctl lines are its own (coalesced, in lanes): not twice.
        fast = getattr(self, "perception", None) is not None
        for line in lines:
            fired = say_rules.fired(line)
            if fired and fired.get("tag") == self.tag:
                self._push(f"{self.tag} said by event to {fired.get('to')}: rule {fired.get('id')}",
                           "say", audience="person" if fired.get("to") == self.person else "spectate")
            if fast:
                continue
            if m := _EVT.search(line):
                if m["a"] in interest or m["b"] in interest:
                    kind = m["k"]
                    text = (baked._WAR_KINDS.get(kind, "{a} and {b}: event kind " + kind)
                            .format(a=m["a"], b=m["b"]))
                    sev = alerts_mod.URGENT if kind == "1" and self.tag in (m["a"], m["b"]) else (
                        alerts_mod.WAKE if kind in _RELATION_KINDS else alerts_mod.NOTE)
                    out.append(alerts_mod.Alert("evt" if kind not in _RELATION_KINDS else "relations",
                                                sev, self.tag, text, date, f"evt|{kind}|{m['a']}|{m['b']}"))
            elif m := _CTL.search(line):
                touched = {m["to"], m["frm"], m["owner"] or ""} & interest
                if touched:
                    lost = m["frm"] == self.tag or m["owner"] == self.tag
                    out.append(alerts_mod.Alert(
                        "control", alerts_mod.WAKE, self.tag,
                        f"state {m['state']} went from {m['frm']} to {m['to']}"
                        + (" (yours)" if lost else ""), date,
                        # Per state: a second state lost to the same enemy minutes later is
                        # news of its own, not a repeat of the first (12-17 review).
                        f"ctl|{m['state']}|{m['frm']}|{m['to']}"))
        return out

    def _hold_back(self, held: list) -> None:
        """Alerts the debounce held back (their key woke the model lately): not a wake of their
        own, but the next plan job reads their text, so nothing seen is lost."""
        known = set(self.held_back)
        for a in held:
            if a.text not in known:
                self.held_back.append(a.text)
                known.add(a.text)
        del self.held_back[:-HELD_BACK_KEPT]

    def _new_standing(self, tree_alerts: list) -> list:
        """The tree's alerts hold while their condition holds (a silent log, a pocket): one wakes
        the model when it appears or its severity rises, not again every DEBOUNCE_SECONDS while
        it stands."""
        now = {a.ident: a.severity for a in tree_alerts}
        fresh = [a for a in tree_alerts if a.severity > self._standing.get(a.ident, 0)]
        self._standing = now
        return fresh

    # --- the fast path -------------------------------------------------------------------------

    def start_perception(self) -> Responder:
        """Start the fast path's reader and the thread that takes its lanes (no-op without one)."""
        if self.perception is None or (self._consumer is not None and self._consumer.is_alive()):
            return self
        self.perception.set_interest(self.interest)
        if getattr(self.perception, "date_sink", False) is None:
            self.perception.date_sink = lambda date: self._write_game_date(date, fallback=False)
        self.perception.start()
        self._consumer = threading.Thread(target=self._consume, daemon=True, name=f"wakes-{self.tag}")
        self._consumer.start()
        return self

    def _consume(self) -> None:
        while not self._stopping.is_set():
            if not self.perception.wakeup.wait(0.5):
                continue
            try:
                self.fast_wake(self.perception.take(alerts_mod.WAKE))
            except Exception as exc:  # noqa: BLE001 - a failed wake must not end the fast path
                self._log(f"responder {self.tag}: fast wake: {type(exc).__name__}: {exc}")

    def _paced(self) -> bool:
        """Is the clock held the speed-5 way (pace.PacedHold: only for an urgent wake)?"""
        return bool(getattr(self.clock_hold, "paced", False) or getattr(self.urgent_hold, "paced", False))

    def _fired_rules(self) -> list[str]:
        """Ids of the rules the live judge knows have fired (they answer nothing again)."""
        state = getattr(getattr(self, "live_rules", None), "state", None)
        if not isinstance(state, dict):
            return []
        return [str(rid) for rid, st in state.items() if isinstance(st, dict) and st.get("fired")]

    def _reflexed(self, woke: list) -> list:
        """``woke`` with the urgent alerts a rule of the plan answers marked as answered (#760):
        under a paced hold they hold nothing and get no urgent turn; so do the kinds no stop
        can help (#780), which stay plain news. A plain hold holds for
        every turn anyway: the alerts stay as they are."""
        if not woke or not self._paced():
            return list(woke)
        try:
            return reflexes.mark(reflexes.calm(woke), self.plan.get("rules") or [], self.tag,
                                 self._fired_rules())
        except Exception as exc:  # noqa: BLE001 - the wake goes on as it came
            self._log(f"responder {self.tag}: reflexes: {type(exc).__name__}: {exc}")
            return list(woke)

    def _mark_wake(self, woke: list, routed: list, hour, **fields) -> None:
        """The ``wake`` row: whether it is urgent (#759), and a ``reflex`` row for each urgent
        alert a rule answered (#760)."""
        self.mark("wake", idents=[a.ident for a in woke][:20], hour=hour, urgent=_urgent(routed),
                  **fields)
        for a in reflexes.answered(routed):
            self.mark("reflex", ident=a.ident, rules=list(a.rules), text=a.text[:200], hour=hour)

    def _queue_wake(self, routed: list) -> None:
        """Queue what a wake needs: an urgent turn when there is an urgent lane and an alert no
        rule answers (#761), else the plan job."""
        reason = GAME_NEWS + "; ".join(a.text for a in routed[:6])
        if self.urgent is not None and _urgent(routed):
            self.urgent.offer(reason, routed)
        else:
            self.queue_plan(reason, alerts=routed)

    def fast_wake(self, alerts: list) -> list:
        """Alerts from the fast path's lanes: debounce, tell the spectators, queue the plan job
        now; an urgent one also asks the tick for a speak-first turn (``kick``)."""
        notes = [a for a in alerts if a.severity < alerts_mod.WAKE]
        with self._wake_lock:
            woke = self.debounce.wake(alerts, alerts_mod.WAKE)
            self._hold_back([a for a in alerts if a.severity >= alerts_mod.WAKE
                             and not any(a is w for w in woke)])
            # An urgent alert or a key event (#323) asks the tick for a turn to speak first.
            urgent = [a for a in woke if a.severity >= alerts_mod.URGENT or a.kind in KEY_ALERT_KINDS]
            self._urgent += urgent
        if urgent:
            # #1173: before any turn this wake starts reads the tree, the pass the tick holds back
            self.tree_now()
        seen_hour = None
        routed = self._reflexed(woke)
        if woke:
            # The pause is posted here, where the trigger is first seen, before a mark is
            # written or the job's thread starts (#481).
            seen_hour = self._hold_early("something happened in the game: "
                                         + "; ".join(a.text for a in woke[:2]),
                                         urgent=self._holds_for(routed))
        if alerts:
            self.mark("alerts", idents=[a.ident for a in alerts][:20], fast=True)
        for a in notes:
            self._push(f"{self.tag}: {a.text}", a.kind, "info", "spectate")
        if woke:
            self._mark_wake(woke, routed, seen_hour, fast=True)
            for a in woke:
                self._push(f"{self.tag}: {a.text}", a.kind,
                           "urgent" if a.severity >= alerts_mod.URGENT else "warn", "spectate")
            self._queue_wake(routed)
        if urgent:
            self.kick.set()
        return woke

    def _tree_health(self) -> None:
        """Tell the tree the game's date (its pages are judged stale against it, #423), and log
        a build error once when it changes: GameSight kept them in ``tree_error``, read by
        nothing, so a tree that stopped building said nothing."""
        # (through the class: the lines are said for whatever stands in for a responder)
        Responder._tree_long(self)
        Responder._turns_said(self)
        tree = getattr(self.sight, "tree", None) if self.sight is not None else None
        if tree is not None:
            try:
                tree.today = self._now_date() or ""
            except Exception:  # noqa: BLE001 - a date hint is a help
                pass
        last = getattr(tree, "last", None)
        gen = getattr(last, "generation", None)
        if gen is not None and gen != getattr(self, "_tree_gen_said", None):
            self._tree_gen_said = gen
            took = sum((getattr(last, "seconds", None) or {}).values())
            save = getattr(last, "save_date", "")
            with getattr(self, "_tree_cv", None) or contextlib.nullcontext():
                # (a pass ends in its own thread and counts itself under this condition, #1526)
                parts = _build_parts(last, getattr(self, "_tree_count", None))
            self._log(f"responder {self.tag}: world tree: build {gen} for {getattr(last, 'date', '?')} "
                      + (f"(save of {save}) " if save else "") +
                      f"in {took:.1f} s ({getattr(last, 'written', 0)} files written)" + parts)
            try:
                from .baked import picture_age_line

                old = picture_age_line(last, self._now_date() or "")
            except Exception:  # noqa: BLE001 - a line, nothing the build depends on
                old = ""
            save = getattr(last, "save_date", "")
            if old and save != getattr(self, "_old_picture_said", None):
                # #1517: once per save a build keeps while the game moves on
                self._old_picture_said = save
                self._log(f"responder {self.tag}: world tree: {old}")
        runs = getattr(tree, "alert_runs", None)
        while runs:
            # #1632: the detectors run after the build's files, so its seconds do not hold them
            ran = runs.popleft()
            self._log(f"responder {self.tag}: world tree: alerts of build {ran.generation} for "
                      f"{ran.date or '?'} " + (f"(save of {ran.save_date}) " if ran.save_date else "")
                      + f"out in {ran.build_s + ran.seconds:.1f} s: build {ran.build_s:.1f} s, "
                      f"detectors {ran.seconds:.1f} s (heavy turn {ran.turn_s:.1f} s)" + ran.parts())
        behind = getattr(tree, "alerts_behind", None)
        if behind is not None:
            # #1642: runs on their own thread that fall behind, or one that does not end
            count, old = behind()
            now = time.monotonic()
            if old >= ALERTS_LONG_S and now - getattr(self, "_alerts_long_said", -1e9) >= ALERTS_LONG_S:
                self._alerts_long_said = now
                self._log(f"responder {self.tag}: world tree: the alerts of a build have been on their way "
                          f"for {old:.0f} s ({count} builds' runs waiting or under way)")
        pages = getattr(tree, "last_pages", None)
        if pages is not None and pages != getattr(self, "_tree_pages_said", None):
            self._tree_pages_said = pages
            self._log(f"responder {self.tag}: world tree: pages from the save of {pages[0] or '?'} "
                      f"rendered in {pages[1]:.1f} s ({pages[2]} pages; slowest {pages[3]} "
                      f"{pages[4]:.1f} s)")
        watch = getattr(self.sight, "watch", None) if self.sight is not None else None
        done = getattr(watch, "last_pass", None)
        if done is not None and done != getattr(self, "_watch_pass_said", None):
            self._watch_pass_said = done
            self._log(f"responder {self.tag}: world tree: save of {done[0]} read and built "
                      f"by the watch in {done[1]:.1f} s" + _pass_parts(self.sight))
        screens = getattr(watch, "prewarm_seconds", None)
        if screens is not None and screens != getattr(self, "_watch_screens_said", None):
            # #1173: the screens the watch renders after a save, still inside its save turn
            self._watch_screens_said = screens
            self._log(f"responder {self.tag}: world tree: the save's usual screens rendered by the "
                      f"watch in {screens:.1f} s ({len(getattr(watch, 'prewarmed', ()) or ())} screens)")
        caught = getattr(self.sight, "caught_up", None)
        if isinstance(caught, str) and caught != getattr(self, "_catch_up_said", None):
            # #1173: a read made outside the save turns (baked.GameSight._read_newer)
            self._catch_up_said = caught
            self._log(f"responder {self.tag}: world tree: {caught}")
        errors = [getattr(self.sight, "tree_error", None), getattr(tree, "error", None)]
        for label, name in (("save watch", "error"), ("save listener", "listener_error")):
            found = getattr(watch, name, None)
            if found:
                errors.append(f"{label}: {found}")
        text = "; ".join(str(e) for e in errors if e)
        if text != getattr(self, "_tree_error_said", ""):
            self._tree_error_said = text
            if text:
                self._log(f"responder {self.tag}: world tree: {text[:300]}")

    def _live_now(self, index: str) -> str:
        """The INDEX with its "Now" and "Alerts" sections replaced by the log reader's live state
        when that is newer (#482: the tree stopped building at 1942-12-11 and every chat turn
        for seven game months got December's PP 6, fuel under 25% and rifles 0)."""
        from .world_file import iso

        found = re.search(r"^## Now \(log (\d{4}-\d{2}-\d{2})\)", index or "", re.M)
        state = self._live_state()
        live = iso(getattr(state, "date", "") or "") if state is not None else ""
        if not found or not live or live <= found.group(1):
            return index
        try:
            from .observation.render import render_full

            lines = [ln for ln in render_full(state, max_events=0).splitlines()[1:9]
                     if ln.strip() and not ln.startswith(("Since last turn", "AT WAR ", "  "))]
        except Exception:  # noqa: BLE001 - without it the stale block goes, marked
            lines = []
        index = _drop_section(_drop_section(index, "## Now"), "## Alerts")
        block = [f"## Now (live, log {live}; the tree's Now of {found.group(1)} is replaced)"] + lines
        head, sep, rest = index.partition("\n## ")
        return head.rstrip("\n") + "\n\n" + "\n".join(block) + ("\n\n## " + rest if sep else "\n")

    def _tree_lag(self, tree) -> str:
        """A banner for the top of the prompt when the tree was last built more than
        TREE_LAG_DAYS game days before today (a restart serves the last run's tree until its
        first save is read; a build that fails keeps the old pages), '' otherwise."""
        from .world_file import days_between

        try:
            built = str(tree.read_point().get("date") or "")
        except Exception:  # noqa: BLE001
            return ""
        today = self._now_date() or ""
        age = days_between(built[:10], today[:10]) if built and today else None
        if age is None or age <= TREE_LAG_DAYS:
            return ""
        return (f"STALE WORLD TREE: its files were last built for {built[:10]}, {age} game days before "
                f"today ({today[:10]}): their numbers and lists are stale. Trust the live blocks "
                "here over them, and hedge what you take from a file.")

    def _tree_gap(self) -> float:
        """Seconds from the start of one tree pass to the start of the next, at the least: four
        times what the last one took, within TREE_MIN_S and TREE_MAX_S (#1173)."""
        return min(TREE_MAX_S, max(TREE_MIN_S, TREE_SHARE * self._tree_took))

    def _tree_pass(self, lines: list[str], wait: float | None = None) -> list:
        """The world tree's log pass; with the fast path at most every ``_tree_gap()`` seconds
        (its lines wait, none is skipped), and at once when the lines held back were asked for
        (``tree_now``, ``_tree_settle``).

        #1526: a pass with lines is made in a thread of its own and waited for here at most
        ``wait`` seconds (TREE_TICK_S, the tick's, when none is given). One that takes longer
        goes on without its caller, who has the alerts that stand. The lines read meanwhile
        wait for the next pass, in the order they came, and the end of the pass brings the
        tick on, so its alerts are not a poll late. One pass at a time, whoever asked for it."""
        if self.sight is None:
            return []
        wait = TREE_TICK_S if wait is None else wait
        with self._tree_cv:
            held = bool(self._tree_lines)           # lines an earlier tick held back
            self._tree_lines += lines
            if self._tree_flight is not None:
                # A pass is on its way and has outlasted whoever started it: these lines
                # wait for the next one, and the alerts are those that stand.
                self._tree_count[2] += int(bool(lines))
                return self._tree_standing()
            asked = self._tree_asked
            wanted = asked != self._tree_served
            now = time.monotonic()
            if (self.perception is not None and self._tree_lines and not wanted
                    and now - self._tree_at < self._tree_gap()):
                # Throttled: the tree's alerts are those that stand. [] here would read as
                # "every condition ended" and re-wake each one on the next pass.
                self._tree_count[2] += 1
                return self._tree_standing()
            # Said before the lines are taken: a prompt that looks at this moment finds them
            # held back or carried, never neither (_tree_settle).
            self._tree_carrying, self._tree_began = held, now
            batch, self._tree_lines = self._tree_lines, []
            if batch:
                self._tree_at = now
            flight = self._tree_flight = _TreePass(batch, wanted, asked, now)
        if not batch:
            self._tree_fly(flight)                  # no line to pass: the sight's alerts, read here
        else:
            flight.thread = threading.Thread(target=self._tree_fly, args=(flight,), daemon=True,
                                             name=f"tree-pass-{self.tag}")
            flight.thread.start()
            flight.done.wait(wait)
            with self._tree_cv:
                if not flight.done.is_set():
                    flight.left = True              # it goes on; its end brings the tick on
                    return self._tree_standing()
        if flight.error is not None:
            raise flight.error
        return list(flight.found)

    def _tree_fly(self, flight: _TreePass) -> None:
        """Make the pass ``flight``: in its own thread, or the caller's for a pass of no lines.
        What it found, what it took and whom it served are written down under the tree's
        condition, which every prompt that waits for a pass is told through."""
        try:
            with self._tree_lock:
                flight.found = list(self.sight.on_log_lines(flight.batch))
        except BaseException as exc:  # noqa: BLE001 - raised where the pass was asked for, or logged
            flight.error = exc
        took = time.monotonic() - flight.began
        with self._tree_cv:
            if flight.batch:
                self._tree_took = took
                self._tree_count[0] += 1
                self._tree_count[1] += took
                self._tree_count[3] += int(flight.wanted)
            self._tree_began, self._tree_carrying = None, False
            if flight.wanted:
                self._tree_served = max(self._tree_served, flight.asked)
            if flight.error is None:
                self._tree_last = flight.found
            self._tree_flight = None
            flight.done.set()
            left = flight.left
            self._tree_cv.notify_all()
        if left:
            if flight.error is not None:
                self._log(f"responder {self.tag}: world tree: the log pass failed after {took:.1f} s: "
                          f"{type(flight.error).__name__}: {flight.error}")
            self.kick.set()                         # its alerts, and the lines held back meanwhile

    def _tree_long(self) -> None:
        """Say when the pass on its way has been so for TREE_LONG_S, once each TREE_LONG_S
        (#1526). The tick no longer stands still for a pass, so a pass that takes minutes, or
        never ends, would leave the pages old and the log silent."""
        cv = getattr(self, "_tree_cv", None)
        if cv is None:
            return
        with cv:
            flight, now = self._tree_flight, time.monotonic()
            if flight is None or not flight.batch or now - flight.said < TREE_LONG_S:
                return
            flight.said = now
            on, passed, waiting = now - flight.began, len(flight.batch), len(self._tree_lines)
        self._log(f"responder {self.tag}: world tree: a log pass has been on its way for {on:.0f} s "
                  f"({passed} lines in it, {waiting} more waiting for the next): the tree's pages "
                  "are as old as that")

    def _turns_said(self) -> None:
        """#1553: what this process's heavy turns did, in the log. A wait that ended without
        the turn is said when it happens (a read for an order that went ahead after its two
        seconds, a job that kept the turn so long it is not waited for, a thread that ended
        with it); the counts once each TURNS_SAID_S in which a job waited for another or
        handed its turn on, so the next run shows how long the jobs waited for one another."""
        from . import heavy

        try:
            for note in heavy.TURNS.notes():
                self._log(f"responder {self.tag}: heavy turns: {note}")
            now = time.monotonic()
            if now - getattr(self, "_turns_at", 0.0) < TURNS_SAID_S:
                return
            self._turns_at = now
            counts = heavy.TURNS.stats()
            if any(counts.get(key) for key in ("waited", "handed", "ahead", "stuck", "dead")):
                self._log(f"responder {self.tag}: {heavy.stats_line(counts)}")
                self._log(f"responder {self.tag}: {heavy.cpu_line()}")
        except Exception as exc:  # noqa: BLE001 - lines for the log; the tick goes on
            if not getattr(self, "_turns_failed", False):
                self._turns_failed = True
                self._log(f"responder {self.tag}: heavy turns: the log lines failed: {exc!r}")

    def _tree_standing(self) -> list:
        """The tree's alerts as they stand, for a tick whose pass is held back: the sight's own
        list (a new save's build moves it too), else the last pass's."""
        found = getattr(self.sight, "tree_alerts", None)
        return list(found) if isinstance(found, list) else list(self._tree_last)

    def tree_now(self) -> None:
        """A line from the person, or an urgent wake (#1173): the lines the tree's pace holds
        back are asked for now, so the tick, which this brings on, passes them while the turn
        this starts is still getting under way, and its prompt finds them passed. (A prompt
        asks for what is held back when it is built in any case: ``_tree_settle``.) With no
        line held back nothing is asked for. Without the fast path every tick passes its lines
        and none is ever held back."""
        cv = getattr(self, "_tree_cv", None)
        if cv is None or getattr(self, "sight", None) is None or getattr(self, "perception", None) is None:
            return
        with cv:
            if not self._tree_lines:
                return
            if self._tree_served >= self._tree_asked:
                self._tree_asked += 1
        self.kick.set()

    def _tree_settle(self) -> None:
        """Before a prompt reads the tree: the lines the pace holds back are passed first, so
        the prompt of any turn has every line the tick has read, as it had before there was a
        pace. Lines held back now are asked for here (a line from the person and an urgent
        wake asked sooner: ``tree_now``), and a pass that is carrying held-back lines is
        waited for. The tick has the pass made; this waits for it, at most TREE_WAIT_S, then
        the prompt reads the pages as they are and the log says so. With no line held back
        there is nothing to wait for and this returns at once. A pass that has been on its way
        for TREE_WAIT_S already (a save's build) is not waited for at all, nor is one of a
        responder that is closing. In the tick's own thread, and where no tick runs, the pass
        is asked for here, within the same bound (#1526: the tick never sits in a pass). A chat
        turn's row says what this took (``tree_wait_s``, in its stages)."""
        cv = getattr(self, "_tree_cv", None)
        if cv is None:
            return
        at = time.monotonic()
        tick = self._tick_thread
        # In the tick's own thread, and where no tick runs, nobody else starts the pass.
        own = tick is None or tick is threading.current_thread() or not tick.is_alive()
        try:
            with cv:
                if self._tree_lines and self._tree_served >= self._tree_asked:
                    self._tree_asked += 1           # held back: wanted now
                asked = self._tree_asked
                behind = self._tree_served < asked
                carried = self._tree_carrying
                # The pass a tick went on without has the lines that tick read. Its own prompt
                # had them passed before #1526 (the tick sat in the pass), and waits for them
                # here, within the bound. A prompt on another thread never waited for a pass of
                # lines that were not held back.
                flown = self._tree_flight if own else None
                if flown is not None and not flown.batch:
                    flown = None
                if not behind and not carried and flown is None:
                    return                          # no line is held back: nothing to wait for
            if behind and not own:
                self.kick.set()                     # the tick's next turn is now
            began = self._tree_began
            if began is not None and at - began >= TREE_WAIT_S:
                self._log(f"responder {self.tag}: world tree: a pass has been on its way for "
                          f"{at - began:.0f} s; this prompt does not wait for the lines held "
                          "back and reads the pages as they are")
                return
            stopping = getattr(self, "_stopping", None)
            deadline = at + TREE_WAIT_S

            def waiting() -> bool:
                return (self._tree_served < asked or (carried and self._tree_carrying)
                        or (flown is not None and self._tree_flight is flown))

            def closing() -> bool:
                return stopping is not None and stopping.is_set()

            asked_here = False

            def mine() -> bool:
                # the pass of the lines held back is this thread's to ask for, once the pass
                # that is on its way (if one is) has ended
                return (own and not asked_here and self._tree_flight is None
                        and self._tree_served < asked)

            while True:
                with cv:
                    while waiting() and not closing() and not mine():
                        left = deadline - time.monotonic()
                        if left <= 0:
                            break
                        cv.wait(min(left, 0.25))
                    late = waiting() and not closing()
                    start = late and mine()
                left = deadline - time.monotonic()
                if not start or left <= 0:
                    break
                asked_here = True
                try:
                    self._tree_pass([], wait=left)
                except Exception as exc:  # noqa: BLE001 - the prompt reads the pages as they are
                    self._log(f"responder {self.tag}: world tree: the pass asked for failed: "
                              f"{type(exc).__name__}: {exc}")
                    return
            if late:
                self._log(f"responder {self.tag}: world tree: the lines held back were not "
                          f"passed within {time.monotonic() - at:.1f} s; this prompt reads the "
                          "pages as they are")
        finally:
            stages = getattr(getattr(self, "_turn_looks", None), "stages", None)
            if isinstance(stages, dict):
                stages["tree_wait_s"] = round(stages.get("tree_wait_s", 0.0)
                                              + time.monotonic() - at, 2)

    def tick(self) -> dict:
        """One pass: the log tail (tree, detectors, wakes), the chat, the turn to speak first."""
        out: dict = {"chat": None, "woke": [], "speak": None}
        self._tick_thread = threading.current_thread()
        self.kick.clear()
        self._llm_hold_tick()
        self._llm_probe_tick()
        if self.clock_sweep is not None and time.monotonic() - self._hold_swept >= 30.0:
            # a pause whose holder died (a responder killed mid-decision) is lifted here (#481)
            self._hold_swept = time.monotonic()
            try:
                if self.clock_sweep():
                    self._log(f"responder {self.tag}: lifted a clock hold its process left behind")
            except Exception as exc:  # noqa: BLE001 - the clock is a help, never a blocker
                self._log(f"responder {self.tag}: clock sweep: {type(exc).__name__}: {exc}")
        # on the judge thread: a fired rule's orders may wait for the post limit (#1521)
        self._judge_soon()
        self.apply_live_updates()
        try:
            self._reviews_tick()
        except Exception as exc:  # noqa: BLE001 - a bad review entry must never stop the tick
            self._log(f"responder {self.tag}: goal reviews: {type(exc).__name__}: {exc}")
        lines: list[str] = []
        news: list[tuple] = []          # (game date, text): the news lines of this pass (#362)
        if self.news is not None:
            read_dated = getattr(self.news, "read_dated", None)
            news += (read_dated() if read_dated is not None
                     else [(self._date(), n) for n in self.news.read()])
            lines = list(getattr(self.news, "lines", []) or [])
            from .mb_ops import dropped_notes

            news += [(self._date(), text) for text in dropped_notes(lines, self.tag)]    # #1206
            if self.news.month and self.news.month != self.month:
                self.month = self.news.month
                label = f"{self.month[0]}-{self.month[1]:02d}"
                for role, session in self._sessions():
                    if not self._may_rebuild(role):
                        continue
                    try:
                        if session.new_month(label) and role in self._rebuilt_at:
                            self._rebuilt_at[role] = self.clock()
                    except Exception:  # noqa: BLE001
                        pass
        while self._late_news:
            news.append((self._date(), self._late_news.pop(0)))
        self.probe_after_reload()
        self.ask_owner_sweep()
        self.ask_picks_full()
        # Every chat line is stamped with the game date at sending, the person's too (#338).
        self._write_game_date(self._date())
        self.warm()
        if self.sight is not None:
            news += [(self._date(), n) for n in
                     (self.sight.watch.news() if hasattr(self.sight, "watch") else [])]
        self.notes = (self.notes + news)[-NOTES_KEPT:]
        if self.perception is None:
            for line in lines:
                self.world_news.line(line)
        for date, text in news:
            self.world_news.note(date, text)
        standing = self._tree_pass(lines)
        found = self._new_standing(standing) if self.sight is not None else []
        read = getattr(self.sight, "alerts_read", None)
        if read is not None:
            read(standing)                      # #1642: these need not stand for the next tick
        self._tree_health()
        found += self.line_alerts(lines)
        self._fresh(demand=False)                                      # #1082: weekly
        numbers = getattr(self, "country_numbers", None)
        if numbers is not None:
            numbers.tick()                                             # #1206: a launch's first save
        with self._wake_lock:
            woke = self.debounce.wake(found, alerts_mod.WAKE)
            self._hold_back([a for a in found if a.severity >= alerts_mod.WAKE
                             and not any(a is w for w in woke)])
            fast_urgent, self._urgent = self._urgent, []
        out["woke"] = woke
        if any(a.severity >= alerts_mod.URGENT or a.kind in KEY_ALERT_KINDS for a in woke):
            # #1173: an urgent wake found by this tick. Lines its tree pass is holding back
            # are passed by the next tick, which is now, and the turn this wake starts waits
            # for that
            self.tree_now()
        seen_hour = None
        routed = self._reflexed(woke)
        if woke:
            seen_hour = self._hold_early("something happened in the game: "
                                         + "; ".join(a.text for a in woke[:2]),
                                         urgent=self._holds_for(routed))
        if found:
            self.mark("alerts", idents=[a.ident for a in found][:20])
        if woke:
            self._mark_wake(woke, routed, seen_hour)
        self.probe_ops()
        try:
            self.front_probe()
        except Exception as exc:  # noqa: BLE001 - a rig file must never stop the tick
            self._log(f"responder {self.tag}: front intent probe: {type(exc).__name__}: {exc}")
        try:
            self.order_probe()
        except Exception as exc:  # noqa: BLE001 - as above
            self._log(f"responder {self.tag}: order probe: {type(exc).__name__}: {exc}")
        try:
            self.watch_tick()
        except Exception as exc:  # noqa: BLE001 - the watch list must never stop the tick
            self._log(f"responder {self.tag}: watch: {type(exc).__name__}: {exc}")
        try:
            self.fronts_tick()
        except Exception as exc:  # noqa: BLE001 - the front intents must never stop the tick
            self._log(f"responder {self.tag}: front intents: {type(exc).__name__}: {exc}")
        try:
            self.standing_tick()
        except Exception as exc:  # noqa: BLE001 - standing orders must never stop the tick
            self._log(f"responder {self.tag}: standing orders: {type(exc).__name__}: {exc}")
        try:
            self.raid_hold_tick()
        except Exception as exc:  # noqa: BLE001 - the raid AI hold must never stop the tick
            self._log(f"responder {self.tag}: raid AI hold: {type(exc).__name__}: {exc}")
        try:
            self.raid_warn_tick()
        except Exception as exc:  # noqa: BLE001 - the raid warning must never stop the tick
            self._log(f"responder {self.tag}: incoming raids: {type(exc).__name__}: {exc}")
        try:
            self.ai_filter_tick()
        except Exception as exc:  # noqa: BLE001 - the AI filter must never stop the tick
            self._log(f"responder {self.tag}: AI filter: {type(exc).__name__}: {exc}")
        try:
            self.launch_sends_tick(lines)
        except Exception as exc:  # noqa: BLE001 - nor may the launch plan's requests
            self._log(f"responder {self.tag}: launch plan requests: {type(exc).__name__}: {exc}")
        try:
            self.sent_requests_tick()
        except Exception as exc:  # noqa: BLE001 - nor may the requests this country sent
            self._log(f"responder {self.tag}: requests sent: {type(exc).__name__}: {exc}")
        try:
            self.request_tick()
        except Exception as exc:  # noqa: BLE001 - nor may the person's requests
            self._log(f"responder {self.tag}: the person's requests: {type(exc).__name__}: {exc}")
        try:
            self.project_hold_tick()
        except Exception as exc:  # noqa: BLE001 - nor may the project hold
            self._log(f"responder {self.tag}: project hold: {type(exc).__name__}: {exc}")
        try:
            self.template_tick()
        except Exception as exc:  # noqa: BLE001 - the templates must never stop the tick
            self._log(f"responder {self.tag}: division templates: {type(exc).__name__}: {exc}")
        try:
            self.trade_tick()
        except Exception as exc:  # noqa: BLE001 - the purchases must never stop the tick
            self._log(f"responder {self.tag}: trade: {type(exc).__name__}: {exc}")
        self.waiting_tick()
        if woke:
            for a in woke:
                self._push(f"{self.tag}: {a.text}", a.kind,
                           "urgent" if a.severity >= alerts_mod.URGENT else "warn", "spectate")
            self._queue_wake(routed)
        if not self._chat_threaded():
            out["chat"] = self.chat_turn()
        # Speaking first (#323): on a key event (a war, a capitulation, a faction change, a peace
        # conference, a big battle) or on the regular diplomacy check, within the initiative's
        # budgets. A key event that comes while the budget is shut waits for the next turn, but
        # not for ever (#362): it ages out after KEY_MAX_AGE_DAYS, the news after
        # NOTE_MAX_AGE_DAYS, counted from the log's date now, and a mass declaration is one line.
        # An urgent alert (from the fast path or this pass) counts as one too, as it did before.
        urgent = [a for a in fast_urgent + woke if a.severity >= alerts_mod.URGENT]
        with self._speak_lock:
            back, self._returned_key = self._returned_key, []
        if back:
            known = {text for _d, text in self.pending_key}
            self.pending_key = [k for k in back if k[1] not in known] + self.pending_key
        known = {text for _d, text in self.pending_key}
        for item in key_events_dated(fast_urgent + woke, news, self._date()) + [
                (a.game_date or self._date(), a.text) for a in urgent]:
            if item[1] not in known:
                known.add(item[1])
                self.pending_key.append(item)
        # A key event about the person's country (a war declared by or on it, or its capitulation;
        # not the front alerts of that war, which come every few days) does not age out until a
        # speak turn has used it, and that turn skips the credits and the month budget (rehearsal
        # 3, 12-18: GER said nothing at the war on its neighbour nor at its capitulation). While
        # the person asked for quiet too: "dont ping me unless its important" (rehearsal 6), and
        # such an event is; Initiative.due lets one line to them through.
        today = self._now_date()
        keep = self._about_person
        self.pending_key = baked.collapse_wars(
            fresh(self.pending_key, today, KEY_MAX_AGE_DAYS, keep=keep))[-KEY_KEPT:]
        # A key event among the news (a war between others, a faction join) stays until a speak
        # turn reads it; the rest ages out (#362). Every prompt has the World news meanwhile.
        self.notes = fresh(self.notes, today, NOTE_MAX_AGE_DAYS, keep=important)
        reserved = [k for k in self.pending_key if self._about_person(k[1])]
        reasons = (self.initiative.due(today, [baked.dated_text(k, today) for k in self.pending_key],
                                       **({"reserved": True} if reserved else {}))
                   if self._may_speak(reserved=bool(reserved)) else None)
        if reasons:
            self.pending_key = []
            notes, self.notes = self.notes, []
            self.queue_speak(reasons, notes, reserved)
            if not self.threaded:
                out["speak"] = self.run_pending_speak()
        return out

    def warm(self) -> None:
        """Keep the chat and quick sessions' processes started, so a line from the person never
        waits for the CLI to open (24 to 30 s with the MCP server; 12-18 #338). A session busy in
        a turn, or one with no ``warm`` (a test double), is left alone. A new process gets tier A
        whole: its session id is new (perception.TierDiff).

        Only with a person in the game: a new month restarts both processes, and with no person
        waiting (LLM against LLM) that churn buys nothing; the first line starts them as before."""
        if self.clock() < self._warm_at:
            return
        # the urgent session (#761) is kept started with or without a person: its turn has a
        # clock hold of seconds to fit in
        sessions = ([self.chat_session, self.quick_session] if self.person is not None else []) + (
            [self.urgent_session] if getattr(self, "urgent_session", None) is not None else [])
        for session in sessions:
            warm = getattr(session, "warm", None)
            if warm is None:
                continue
            try:
                warm()
            except Exception as exc:  # noqa: BLE001 - warming is a help, never a blocker
                # Not again every tick: a missing CLI would log this once a second.
                self._warm_at = self.clock() + RETRY_S
                self._log(f"responder {self.tag}: could not start a session: {exc}")

    # --- the chat thread (#361) -------------------------------------------------------------------

    def start_chat(self) -> Responder:
        """Run the chat turn on its own thread (``chat-<TAG>``), not in ``tick()``: a line from
        the person is answered within a turn's time whatever the tick is doing."""
        if self._chat_threaded():
            return self
        self._chat_thread = threading.Thread(target=self._chat_loop, daemon=True,
                                             name=f"chat-{self.tag}")
        self._chat_thread.start()
        return self

    def _chat_threaded(self) -> bool:
        thread = getattr(self, "_chat_thread", None)
        return thread is not None and thread.is_alive()

    def _chat_loop(self) -> None:
        while not self._stopping.is_set():
            try:
                # Warmed here too, not only in tick (#423): a tick that runs a tree pass or a
                # save read takes tens of seconds, and a process killed by a timeout stayed
                # down until then, so the retry 20 s later started a cold one.
                self.warm()
            except Exception:  # noqa: BLE001 - warming is a help, never a blocker
                pass
            try:
                self.chat_turn()
            except Exception as exc:  # noqa: BLE001 - a failed turn must not end the chat
                self._log(f"responder {self.tag}: chat turn failed: {type(exc).__name__}: {exc}")
                self._stopping.wait(5.0)
            self._chat_kick.wait(CHAT_POLL_S)
            self._chat_kick.clear()

    def _queue_commit(self, staged: _Staged, why: str) -> None:
        """Apply a chat turn's staged changes on the commit thread, in order."""
        with self._commit_lock:
            self._commits.append((staged, why))
            running = self._commit_thread is not None and self._commit_thread.is_alive()
            if not running:
                self._commit_thread = threading.Thread(target=self._run_commits, daemon=True,
                                                       name=f"commit-{self.tag}")
                self._commit_thread.start()

    def _run_commits(self) -> None:
        while True:
            with self._commit_lock:
                if not self._commits:
                    self._commit_thread = None
                    return
                staged, why = self._commits.pop(0)
            try:
                self.apply(staged, why)
            except Exception as exc:  # noqa: BLE001 - a failed commit must not end the responder
                self._log(f"responder {self.tag}: applying a chat turn's changes failed: "
                          f"{type(exc).__name__}: {exc}")

    def _person_waiting(self) -> bool:
        """A line from the person that is unanswered, or came in the last PERSON_QUIET_S."""
        from .chat_policy import asked_by_person

        try:
            if any(m.frm == "person" for m in self.chat.wakes(policy=self.policy)):
                return True
            now = time.time()
            llms = getattr(self.policy, "llm_tags", None)
            return any(asked_by_person(m, self.tag, llms) and now - m.ts < PERSON_QUIET_S
                       for m in self.chat.log.messages()[-50:])
        except (AttributeError, OSError, TypeError):
            return False

    def _person_owed(self) -> bool:
        """The person has a line to us that is not answered yet: one waiting unread, or one the
        chat turn under way is answering."""
        if getattr(self, "_in_chat", False) and "person" in (getattr(self, "_chat_senders", ()) or ()):
            return True
        try:
            return any(m.frm == "person" for m in self.chat.wakes(policy=self.policy))
        except (AttributeError, OSError, TypeError):
            return False

    def _person_unanswered(self) -> bool:
        """A chat turn is under way, or a line from the person waits unread."""
        if getattr(self, "_in_chat", False):
            return True
        try:
            return any(m.frm == "person" for m in self.chat.wakes(policy=self.policy))
        except (AttributeError, OSError, TypeError):
            return False

    def _may_rebuild(self, role: str) -> bool:
        """Whether a session may be rebuilt for a new game month now (#361, #423): at most every
        REBUILD_MIN_S; the chat and quick ones not during a chat turn, nor while the person
        waits."""
        if self.clock() - self._rebuilt_at.get(role, float("-inf")) < REBUILD_MIN_S:
            return False
        if role not in ("chat", "quick"):
            return True
        return not self._in_chat and not self._person_waiting()

    def _may_speak(self, reserved: bool = False) -> bool:
        """Not while a turn to speak first is queued or running, nor when the chat policy would
        refuse every line anyway (its credits are spent): the call would buy nothing. Nor, with a
        perception, before it has read a stamp of this game (audit chat-accuracy gap 5; it reads
        from the end of the log, so any stamp it has is this game's):
        rehearsal 3's first speak ran 1 s after launch with no war block and no date, and told
        everyone "france down". With ``reserved`` (a key event about the person's country) the
        credits are not asked: that turn's line has a credit of its own."""
        p = self.perception
        if p is not None and not getattr(p, "dating", True) \
                and getattr(getattr(p, "situation", None), "stamp", None) is None:
            return False
        with self._speak_lock:
            busy = self._speak is not None or (self._speak_thread is not None
                                               and self._speak_thread.is_alive())
        if busy:
            return False
        if self._person_unanswered():
            # Rehearsal 6 (12-19): a speak turn began 17 s after "keep it quiet, dont ping me",
            # while that line was still being answered, and posted to global. The line may be
            # the very ask for quiet: no speak turn until it is answered.
            return False
        if reserved:
            return True
        try:
            return self.policy.day_count(self.tag, self._date()) < self.policy.daily_credits
        except (AttributeError, TypeError, OSError):
            return True

    def _release_ai_filter(self) -> None:
        """#1275: the fleets and wings go back to the game's AI when this responder stops."""
        from . import deskcmd

        # #1458: the leases' thread starts no list after the stop, and a list on its way is sent
        # before the release, not after it
        for thread in (getattr(self, "_lease_thread", None), getattr(self, "_ai_filter_thread", None)):
            if thread is not None and thread.is_alive() and thread is not threading.current_thread():
                thread.join(RELEASE_WAIT_S)
        route = deskcmd.AI_FILTERS.get(self.tag.upper())
        try:
            said = route.release_filter() if route is not None else ""
        except Exception as exc:  # noqa: BLE001 - the lease lets go all the same
            said = f"AI filter not released: {type(exc).__name__}: {exc}"
        if said:
            self._log(f"responder {self.tag}: {said}")

    #: multi_llm.CommandGate of this process, when several LLM countries share the game.
    command_gate = None
    #: pacer.Pacer (#1567): this country's part in the pace of an unattended game.
    pacer = None

    def hand_back(self) -> None:
        """#1585: stop giving orders and give the fleets and wings back to the game's AI now. The
        first thing a stop does (the tick loop's watch of the quit file, then ``close``): in
        U1573B ENG's came 35 s after play-ai's ask, behind the parts of the closing that wait
        for a save pass, a tree build or the channel. Once only; ``close`` does the rest."""
        self._stopping.set()
        if self.command_gate is not None:
            self.command_gate.stop()        # no order waits on, nor follows what is given back here
        with self._hand_back_lock:
            if self._handed_back:
                return
            self._handed_back = True
        self._release_ai_filter()

    _handed_back = False
    _hand_back_lock = threading.Lock()

    def close(self) -> None:
        self.hand_back()
        self._chat_kick.set()
        committer = getattr(self, "_committer", None)
        if committer is not None and not committer.close():
            self._log(f"responder {self.tag}: the plan files were still being written at close")
        # the pacer last: the holds put back their speed first
        for clock_part in (self.clock_peek, self.clock_hold, self.urgent_hold, self.clock_tool,
                           self.pacer):
            try:
                if clock_part is not None:
                    clock_part.close()       # a game this process paused is not left paused
            except Exception:  # noqa: BLE001
                pass
        if self.perception is not None:
            self.perception.stop()
        # The wake consumer sees _stopping within its 0.5 s poll; a chat turn's commit in flight
        # finishes before the delivery it sends through closes. Both waits are bounded.
        # The commit thread is read under its lock: _queue_commit assigns it and starts it under
        # that lock, and a thread read in between raised "cannot join thread before it is
        # started" (a CI flake of test_361_reply_not_blocked_by_slow_tree_pass).
        with self._commit_lock:
            commit_thread = self._commit_thread
        for thread in (getattr(self, "_consumer", None), commit_thread):
            if thread is not None and thread is not threading.current_thread():
                thread.join(1.0)
        try:
            self.delivery.close()
        except Exception:  # noqa: BLE001
            pass
        for _role, session in self._sessions():
            try:
                session.close()
            except Exception:  # noqa: BLE001
                pass
        for server in self.servers:
            try:
                server.close()
            except Exception:  # noqa: BLE001
                pass
        try:
            self.typing.clear(self.tag)
        except (OSError, TimeoutError):
            pass
        if self.command_gate is not None:
            self.command_gate.close()


def _one_at_a_time(owner, attr: str, name: str, run: Callable[[], None]) -> threading.Thread:
    """Start ``run`` on a side thread named ``name``, unless the last one kept in ``owner.attr``
    is still at it. The tick and the leases' thread (#1458) both ask, so the look and the start
    are one step: two lists sent at once would share a generation number."""
    with _LEASE_START:
        last = getattr(owner, attr, None)
        if last is not None and last.is_alive():
            return last
        thread = threading.Thread(target=run, daemon=True, name=name)
        setattr(owner, attr, thread)
        thread.start()
        return thread


# --- the live channel, attached once the game runs --------------------------------------------


def _session_alive(session) -> bool:
    alive = getattr(session, "alive", None)
    try:
        return True if alive is None else bool(alive())
    except Exception:  # noqa: BLE001
        return False


def _close_session(session) -> None:
    close = getattr(session, "close", None)
    if close is not None:
        try:
            close()
        except Exception:  # noqa: BLE001 - best effort
            pass


class LiveLink:
    """Attach memchannel.Session to the game the rig started (its ``game`` row in pids.json),
    then keep polling it in a thread so ``ready()`` comes true. ``session`` is None until then.

    The cells are found once per game, not once per responder (#324): the session's locate runs
    in its own thread, holds ``memcells-<pid>.lock`` next to the pid file, and writes
    ``memcells-<pid>-<create time>.json`` there; every other responder on the same game (and a
    restarted one) loads that file, checks the cells and is attached in about a millisecond."""

    def __init__(self, tag: str, *, pid_files, save_dir: Path, game_log: Path, mod_dir: Path,
                 run_dir: Path, save: Path | None = None, poll_s: float = 0.05,
                 starter=None, log: Callable[[str], None] | None = None,
                 quiet_s: float = 60.0, clock: Callable[[], float] = time.monotonic,
                 peers: Sequence[str] = ()):
        self.tag = tag.upper()
        #: The session's other LLM countries (#1145): the locate looks for their slots too, so
        #: one pass per game serves every responder through the shared cache.
        self.peers = [p.upper() for p in peers if p and p.upper() != self.tag]
        self.pid_files = [Path(p) for p in pid_files]
        self.save_dir, self.game_log = Path(save_dir), Path(game_log)
        self.mod_dir, self.run_dir = Path(mod_dir), Path(run_dir)
        self.save = Path(save) if save else None
        self.poll_s = poll_s
        #: How long to wait after an attach finds no live game before reading pids.json again.
        #: An attribute so a test can shorten it: a relaunch the rig writes just after a failed
        #: attach used to wait the full 5 s, which is as long as the test waited for it.
        self.retry_s = 5.0
        self._starter = starter
        self._log = log or (lambda message: None)
        self.session = None
        self.error: str | None = None
        self._pid: int | None = None
        self._checked = 0.0
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        #: With no live game row for ``quiet_s``, one line says so (#354): a session whose pid file
        #: never names the game used to wait without a word. Once per wait.
        self.quiet_s, self._clock = quiet_s, clock
        self._waiting_since: float | None = None
        self._said_waiting = False

    def _save(self) -> Path | None:
        if self.save is not None:
            return self.save
        from .fresh_save import newest_save

        return newest_save(self.save_dir)        # never the file being written (#1467)

    def _say_status(self) -> None:
        """One output line per state change (locating, ending discovery, ready, backing off...)."""
        ch = getattr(self.session, "channels", {}).get(self.tag)
        state = getattr(ch, "state", None)
        if state is not None and state != getattr(self, "_said", None):
            self._said = state
            self._log(f"live channel {self.tag}: {self.status()}")

    def cache_dir(self) -> Path:
        """Where every responder of this rig shares the found cells: the pid file's folder."""
        return self.pid_files[0].parent if self.pid_files else self.run_dir

    def status(self) -> str:
        """The channel's state for people: "not attached: ..." or the session's own status."""
        if self.session is None:
            return f"not attached: {self.error or 'starting'}"
        try:
            return self.session.status(self.tag)
        except Exception as exc:  # noqa: BLE001
            return f"status failed: {type(exc).__name__}: {exc}"

    def attach(self) -> bool:
        from . import memchannel

        pids = sorted(memchannel.allowed_pids(self.pid_files))
        if not pids:
            self.error = "no live game in the pid files yet"
            now = self._clock()
            if self._waiting_since is None:
                self._waiting_since = now
            elif not self._said_waiting and now - self._waiting_since >= self.quiet_s:
                self._said_waiting = True
                files = ", ".join(str(p) for p in self.pid_files) or "(no pid file)"
                self._log(f"live channel {self.tag}: waiting for the game's process "
                          f"(no live game row in {files})")
            return False
        self._waiting_since, self._said_waiting = None, False
        starter = self._starter or memchannel.Session.start
        extra = {} if self._starter else {"cache_dir": self.cache_dir()}
        if self.peers:
            extra["peers"] = list(self.peers)
        # newest PID first; a row still marked live for a game that has exited is skipped
        for pid in reversed(pids):
            try:
                session = starter(pid=pid, pid_files=self.pid_files, save=self._save(),
                                  game_log=self.game_log, tags=[self.tag], mod_dir=self.mod_dir,
                                  run_dir=self.run_dir, **extra)
            except Exception as exc:  # noqa: BLE001 - refused or failed: the plan path stays
                self.error = f"{type(exc).__name__}: {exc}"
                continue
            if not _session_alive(session):
                self.error = f"PID {pid} has exited"
                _close_session(session)
                continue
            self.session, self._pid, self._checked = session, pid, time.monotonic()
            self._gate_save = self._save()
            self.error = None
            self._log(f"live channel {self.tag}: attached to PID {pid}")
            return True
        self._log(f"live channel {self.tag}: not attached: {self.error}")
        return False

    def _detach(self, why: str) -> None:
        self.error = why
        self._log(f"live channel {self.tag}: detaching: {why}")
        _close_session(self.session)
        self.session = None
        self._said = None

    def _game_gone(self) -> str | None:
        """Why the attached game is no longer the one to talk to: the process exited (a dead
        game reads as empty memory, so the channel alone would back off against it forever),
        or, checked every 5 s, pids.json no longer lists it as the live game (a relaunch)."""
        from . import memchannel

        if not _session_alive(self.session):
            return f"the game (PID {self._pid}) has exited"
        if time.monotonic() - self._checked >= 5.0:
            self._checked = time.monotonic()
            if self._pid is not None and self._pid not in memchannel.allowed_pids(self.pid_files):
                return f"PID {self._pid} is no longer the live game in pids.json"
            # #680: the ironman gate again once the game has written another save
            from .cmdchannel import save_changed_refusal

            try:
                now = self._save()
            except OSError:
                now = None
            refused = save_changed_refusal(getattr(self, "_gate_save", None), now)
            if refused is not None:
                return refused
            if now is not None:
                self._gate_save = now
        return None

    def run(self) -> None:
        while not self._stop.is_set():
            if self.session is None:
                if not self.attach():
                    self._stop.wait(self.retry_s)
                    continue
            try:
                gone = self._game_gone()
                if gone is not None:
                    self._detach(gone)
                    continue
                self.session.poll()
                self._say_status()
            except Exception as exc:  # noqa: BLE001 - a dead game: attach again
                self._detach(f"poll failed: {type(exc).__name__}: {exc}")
            self._stop.wait(self.poll_s)

    def start(self) -> LiveLink:
        self._thread = threading.Thread(target=self.run, daemon=True, name=f"live-link-{self.tag}")
        self._thread.start()
        return self

    def stop(self) -> None:
        self._stop.set()
