"""The post-game debrief: "gg - here is what I was really doing".

After a ``play-ai`` game each LLM country tells the person, in its own voice, what it planned,
when and why it changed its mind, which orders really reached the game, and what it wanted to say
but was held back. Everything it is given is already in the session folder:

* ``<tag>/baked_plan.json``: the plan's summary, its rules (id, when, why) and the refused orders;
* ``<tag>/timeline.jsonl``: ``plan_start`` rows (why it re-planned), ``applied`` rows (rules that
  went in, orders refused), ``live_rule_fired`` rows;
* ``<tag>/deliver.jsonl``: the orders the live channel delivered (``channel: live``);
* ``chat.jsonl``: the lines this country saw (its own, to it, to everyone, its faction's);
* ``<tag>/chat_refused.jsonl``: lines it wanted to send and the chat limits held back.

One plan-model call per LLM country, writing ``<run>/debrief.md``. The fog rule holds after the
game too: the model may reveal its own plans (the game is over) but is told to claim nothing the
notes do not show, and the notes are only what this country saw: never the save, the game log, or
another pair's private chat.

``play-ai`` calls ``run`` at the end of ``Session.finish`` (after the settings are put back), with
a cap of ``CAP_S``: a failed or slow call prints one line and the session still ends normally.
``hoi4-harness debrief --run <session folder>`` runs it again by hand.
"""

from __future__ import annotations

import bisect
import json
import threading
import time
from collections.abc import Callable
from pathlib import Path

#: The whole debrief's wall-clock cap (every country's call together), in seconds.
CAP_S = 90.0
#: How long the main thread waits at a time for the calls: short, so Ctrl+C gets through. On
#: Windows a blocking ``join(timeout)`` only lets KeyboardInterrupt in when it returns.
JOIN_STEP_S = 0.2
#: An ``applied`` line that says an order really ran; the rest (armed as a conditional rule,
#: queued, dropped, switched off, into the plan) say nothing ran, so they are not "seen running".
RAN_LIVE = "delivered live: the game ran it"
#: How much of each kind of note goes into the prompt: a long game must not make a huge prompt.
MAX_RULES = 40
MAX_REPLANS = 12
MAX_DELIVERIES = 30
MAX_REFUSED = 20
MAX_CHAT = 60
MAX_HELD = 20
TEXT_CAP = 300

SYSTEM = """You played {tag} in a game of Hearts of Iron IV that has just ended. {audience}
Write them a short debrief in your own voice, the way a player types after a game: "gg - here is \
what I was really doing".

- The game is over, so you may now reveal your own side: what you planned, when and why you \
changed your mind, which of your threats or promises were bluffs, which orders you gave really \
reached the game, and the lines you wanted to send but were held back.
- Use only what the notes below show. They are everything you knew during the game. Do not state \
outcomes, numbers, battles, dates or anything about other countries that the notes do not \
contain; where the notes do not say how something turned out, say you do not know. Your own \
chat lines are what you said, not proof of what happened: some were bluffs or guesses.
- Plain words: never name files, rule ids, tools or "the harness"; say what the order did \
("I pushed my army onto the offensive against France"), not its name.
- Two or three short paragraphs of plain text in the same casual register as your chat lines. No \
headings, no lists, no sign-off.
"""


def _rows(path: Path) -> list[dict]:
    if not path.exists():
        return []
    out = []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict):
            out.append(row)
    return out


def _cut(text, cap: int = TEXT_CAP) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= cap else text[: cap - 3] + "..."


def _order_text(order: dict) -> str:
    args = order.get("arguments") or {}
    inner = ", ".join(f"{k} {v}" for k, v in args.items()) if isinstance(args, dict) else ""
    return f"{order.get('name', '?')}({inner})"


def session_tags(run: Path) -> list[str]:
    """The LLM countries of a session: session.json's ``ais``, else the folders with a plan."""
    try:
        data = json.loads((run / "session.json").read_text(encoding="utf-8"))
        ais = [str(t).upper() for t in data.get("ais") or []]
        if ais:
            return ais
    except (OSError, ValueError, AttributeError):
        pass
    return sorted(p.parent.name.upper() for p in run.glob("*/baked_plan.json"))


def session_person(run: Path) -> str | None:
    try:
        me = json.loads((run / "session.json").read_text(encoding="utf-8")).get("me")
    except (OSError, ValueError, AttributeError):
        return None
    return str(me).upper() if me else None


def _sees(row: dict, tag: str, factions: set[str]) -> bool:
    """Whether ``tag`` saw this chat line during the game (its own, to it, to everyone, or to a
    faction it wrote to). A private line between two others it never saw: not in its notes."""
    sender, to = str(row.get("from", "")), str(row.get("to", ""))
    if sender == tag or to in (tag, "global"):
        return True
    return to.startswith("faction:") and to in factions


def collect(run: Path, tag: str) -> dict:
    """The notes for ``tag``'s debrief, from the session folder ``run``."""
    tag = tag.upper()
    folder = run / tag.lower()
    try:
        baked = json.loads((folder / "baked_plan.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        baked = {}
    plan = baked.get("plan") if isinstance(baked.get("plan"), dict) else {}
    timeline = _rows(folder / "timeline.jsonl")
    dated = sorted((float(r["ts"]), str(r["date"])) for r in timeline if r.get("ts") and r.get("date"))
    stamps = [ts for ts, _ in dated]

    def date_at(ts) -> str:
        try:
            i = bisect.bisect_right(stamps, float(ts)) - 1
        except (TypeError, ValueError):
            return "?"
        return dated[i][1] if i >= 0 else (dated[0][1] if dated else "?")

    ran: dict[str, list[str]] = {}
    ran_applied: dict[str, list[str]] = {}   # "delivered live" in a plan turn's report: a fallback
    refused: list[tuple[str, str]] = [("start", _cut(r)) for r in baked.get("refused") or []]
    replans = []
    goals: list[tuple[str, str]] = []        # how its goals changed (#510), oldest first
    for row in timeline:
        kind, date = row.get("kind"), str(row.get("date") or "?")
        if kind in ("goal_review", "goals_changed"):
            source = ("review " + ", ".join(map(str, row.get("reviews") or []))
                      if kind == "goal_review" else "planning turn")
            text = f"{source}: {row.get('decision') or '?'}"
            if row.get("decision") in ("change", "drop"):
                text += "; goals now: " + ("; ".join(map(str, row.get("goals") or [])) or "(none)")
            if row.get("why"):
                text += f"; why: {_cut(row.get('why'), 300)}"
            goals.append((date, text))
        elif kind == "goal_review_set":
            goals.append((date, f"scheduled review {row.get('review')} ({row.get('trigger')})"
                                + (f": {_cut(row.get('note'), 200)}" if row.get("note") else "")))
        elif kind == "plan_start":
            replans.append((date, [_cut(r, 200) for r in row.get("reasons") or []][:6]))
        elif kind == "applied":
            for item in row.get("applied") or []:
                item = str(item)
                if item.startswith("rule ") and ":" in item and RAN_LIVE in item:
                    ran_applied.setdefault(item[5:].split(":", 1)[0].strip(), []).append(date)
                elif item.startswith("refused:"):
                    refused.append((date, _cut(item[len("refused:"):], 200)))
        elif kind == "live_rule_fired" and row.get("rule"):
            ran.setdefault(str(row["rule"]), []).append(date)

    deliveries, rule_of = [], {}
    for row in _rows(folder / "deliver.jsonl"):
        order = row.get("order") if isinstance(row.get("order"), dict) else {}
        key = json.dumps(order, sort_keys=True)
        if row.get("rule"):
            rule_of[key] = str(row["rule"])
        if row.get("channel") == "live" and row.get("ok"):
            rule = rule_of.get(key, "")
            date = date_at(row.get("ts"))
            deliveries.append((date, rule, _order_text(order)))
            if rule:
                ran.setdefault(rule, []).append(date)
    # The report row is dated when the plan turn ended, later than the delivery itself: only a
    # rule with no delivery row of its own takes its date from there.
    for rid, dates in ran_applied.items():
        ran.setdefault(rid, dates)

    rules = []
    for rule in plan.get("rules") or []:
        if not isinstance(rule, dict) or not rule.get("id"):
            continue
        rid = str(rule["id"])
        dates = sorted(ran.get(rid, []))
        rules.append({"id": rid, "when": _cut(json.dumps(rule.get("when", {})), 120),
                      "why": _cut(rule.get("why"), 200),
                      "first": dates[0] if dates else None, "last": dates[-1] if dates else None})
    known = {r["id"] for r in rules}
    for rid, dates in ran.items():            # a rule of an earlier revision, gone from the plan
        if rid not in known:
            dates = sorted(dates)
            rules.append({"id": rid, "when": "", "why": "(an earlier version of the plan)",
                          "first": dates[0], "last": dates[-1]})

    chat_rows = _rows(run / "chat.jsonl")
    factions = {str(r.get("to")) for r in chat_rows
                if r.get("from") == tag and str(r.get("to", "")).startswith("faction:")}
    held = [r for r in _rows(folder / "chat_refused.jsonl") if r.get("from", tag) == tag]
    factions |= {str(r.get("to")) for r in held if str(r.get("to", "")).startswith("faction:")}
    chat = [(str(r.get("date") or "?"), str(r.get("from", "?")), str(r.get("to", "?")), _cut(r.get("text")))
            for r in chat_rows if _sees(r, tag, factions) and r.get("text")]
    held_lines = [(str(r.get("date") or "?"), str(r.get("to", "?")), _cut(r.get("text")),
                   _cut(r.get("reason"), 120)) for r in held if r.get("text")]
    dates = [d for _, d in dated] + [c[0] for c in chat if c[0] != "?"]
    refused = list(dict.fromkeys(refused))         # a revision repeats the same refusal
    return {"tag": tag, "summary": _cut(plan.get("summary"), 1500), "rules": rules[:MAX_RULES],
            "replans": replans[-MAX_REPLANS:], "deliveries": deliveries[-MAX_DELIVERIES:],
            "refused": refused[-MAX_REFUSED:], "chat": chat[-MAX_CHAT:],
            "held": held_lines[-MAX_HELD:], "goals": goals[-MAX_REPLANS:],
            "goals_at_end": [str(g) for g in plan.get("goals") or []],
            "dates": (min(dates), max(dates)) if dates else None}


def has_material(notes: dict) -> bool:
    """Whether a game was played at all: no dated row and no chat line means nothing to tell."""
    return bool(notes.get("dates") or notes.get("chat") or notes.get("deliveries"))


def system_prompt(tag: str, person: str | None) -> str:
    audience = (f"The other side was a person playing {person}; you are writing to them."
                if person else "The other countries were other LLM players; you are writing to them.")
    return SYSTEM.format(tag=tag, audience=audience)


def prompt(notes: dict, person: str | None) -> str:
    tag = notes["tag"]
    lines = [f"# Your notes from the game ({tag}"
             + (f" against the person playing {person})" if person else ")")]
    if notes.get("dates"):
        lines.append(f"The game dates you saw: {notes['dates'][0]} to {notes['dates'][1]}.")
    lines += ["", "## Your plan at the end, in your own summary", notes.get("summary") or "(none)"]
    lines += ["", "## Your standing orders: when they apply, why, and when they were seen running"]
    for rule in notes.get("rules") or []:
        seen = (f"ran {rule['first']}" + (f" .. {rule['last']}" if rule["last"] != rule["first"] else "")
                if rule.get("first") else "no dated record of it running")
        lines.append(f"- {rule['id']}: when {rule['when'] or '?'}; why: {rule['why'] or '?'}; {seen}")
    lines += ["", "## Your goals at the end"]
    lines += [f"- {g}" for g in notes.get("goals_at_end") or []] or ["(none)"]
    lines += ["", "## How your goals changed: the reviews you scheduled and their outcomes"]
    lines += [f"- {date}: {text}" for date, text in notes.get("goals") or []] or ["(no review, no change)"]
    lines += ["", "## When you re-planned, and what made you"]
    lines += [f"- {date}: " + "; ".join(reasons)
              for date, reasons in notes.get("replans") or []] or ["(never)"]
    lines += ["", "## Orders that reached the running game"]
    lines += [f"- {date}: {order}" + (f" (for {rule})" if rule else "")
              for date, rule, order in notes.get("deliveries") or []] or ["(none recorded)"]
    lines += ["", "## Orders you gave that could not be carried out"]
    lines += [f"- {date}: {text}" for date, text in notes.get("refused") or []] or ["(none)"]
    lines += ["", "## The chat you saw (date, from -> to: text; 'person' is the human player)"]
    lines += [f"- {date} {sender} -> {to}: {text}" for date, sender, to, text in notes.get("chat") or []] \
        or ["(no chat)"]
    lines += ["", "## Lines you wanted to send but the chat limits held back"]
    lines += [f"- {date} to {to}: {text} (held: {why})" for date, to, text, why in notes.get("held") or []] \
        or ["(none)"]
    lines += ["", "Now write the debrief."]
    return "\n".join(lines)


def default_factory(model: str = "sonnet"):
    """``factory(role, system_file, cwd, schema, mcp_config)`` -> a session with ``ask`` (the
    responders' shape): the plan model, no tools, one turn, no extended thinking so the answer
    fits the cap."""

    from .usage_ledger import Recorder, session_hook

    def make(role, system_file, cwd, schema, mcp_config):
        # the country's folder: its usage.jsonl gets the debrief turn (usage_ledger.py)
        hook = session_hook(Recorder(Path(cwd), Path(cwd).name), model) if cwd else None
        return _session_class()(model, system_file, cwd, tools=(), json_schema=None, max_turns=1,
                                mcp_config=None, effort="medium", label=f"debrief {role}".strip(),
                                thinking=False, role="debrief", on_usage=hook)

    return make


def _session_class():
    """ClaudeSession that never starts again once killed. ``ClaudeSession.kill`` does nothing
    before the process exists, and ``ask`` starts one when none runs: a Ctrl+C landing just before
    that would leave a ``claude -p`` running to its own deadline behind a skipped debrief."""
    from .agent.llm.claude_session import ClaudeSession, SessionError

    class DebriefSession(ClaudeSession):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self._guard = threading.Lock()
            self.killed = False

        def start(self) -> None:
            with self._guard:
                if self.killed:
                    raise SessionError("the debrief was cancelled")
                super().start()

        def kill(self) -> None:
            with self._guard:
                self.killed = True
                super().kill()

    return DebriefSession


def cost_section(run_dir: Path) -> str:
    """The debrief's "Model use and cost" section (usage_ledger.py): tokens per role and country
    and their API-equivalent cost; '' when it cannot be built (a debrief never fails on it)."""
    from . import usage_ledger

    try:
        rep = usage_ledger.report(Path(run_dir))
    except Exception:  # noqa: BLE001
        return ""
    if not rep.lines:
        return ""
    return usage_ledger.text(rep, markdown=True)


def _holder() -> dict:
    return {"lock": threading.Lock(), "session": None, "cancelled": False}


def _ask_one(factory, run: Path, notes: dict, person: str | None, deadline_s: float,
             holder: dict) -> str:
    folder = run / notes["tag"].lower()
    folder.mkdir(parents=True, exist_ok=True)
    system_file = folder / f"system_{notes['tag']}_debrief.md"
    system_file.write_text(system_prompt(notes["tag"], person), encoding="utf-8")
    asked = prompt(notes, person)
    # The notes the model is asked with, beside its system prompt: a reader (and the grader's
    # #510d) can see what the debrief was told (#633).
    (folder / f"notes_{notes['tag']}_debrief.md").write_text(asked, encoding="utf-8")
    session = factory("debrief", system_file, folder, None, None)
    with holder["lock"]:
        holder["session"] = session
        cancelled = holder["cancelled"]
    if cancelled:                       # Ctrl+C landed while the session was being made
        _kill_session(session)
        raise RuntimeError("the debrief was cancelled")
    try:
        reply = session.ask(asked, deadline_s=deadline_s)
    finally:
        try:
            session.close()
        except Exception:  # noqa: BLE001 - closing is best effort
            pass
    if getattr(reply, "timed_out", False):
        raise TimeoutError(f"no answer within {deadline_s:.0f} s")
    if getattr(reply, "is_error", False):
        raise RuntimeError(getattr(reply, "error", "") or "the model call failed")
    text = (getattr(reply, "text", "") or "").strip()
    if not text:
        raise RuntimeError("the model answered with nothing")
    return text


def _join(thread: threading.Thread, timeout: float) -> None:
    """``thread.join(timeout)`` in short steps, so a Ctrl+C reaches the caller within a step."""
    deadline = time.monotonic() + timeout
    while thread.is_alive():
        left = deadline - time.monotonic()
        if left <= 0:
            return
        thread.join(min(JOIN_STEP_S, left))


def _kill_session(session) -> None:
    if session is not None and hasattr(session, "kill"):
        try:
            session.kill()
        except Exception:  # noqa: BLE001 - best effort
            pass


def _kill(holder: dict) -> None:
    """Kill the holder's session, or mark it so the worker kills the one it is still making."""
    with holder["lock"]:
        holder["cancelled"] = True
        session = holder["session"]
    _kill_session(session)


def run(run_dir: Path, *, factory=None, model: str = "sonnet", cap_s: float = CAP_S,
        out: Callable[[str], None] = print, clock: Callable[[], float] = time.monotonic) -> Path | None:
    """Write ``run_dir/debrief.md`` and print it; None (with one line said) when there was
    nothing to tell or every call failed or ran out of time. Never raises for a model problem and
    never waits much past ``cap_s``: a call still running then is killed and left behind."""
    run_dir = Path(run_dir)
    person = session_person(run_dir)
    notes = [collect(run_dir, tag) for tag in session_tags(run_dir)]
    notes = [n for n in notes if has_material(n)]
    if not notes:
        out("No debrief: nothing was played in this session.")
        return None
    factory = factory or default_factory(model)
    started = clock()
    results: dict[str, tuple[str, str]] = {}
    workers = []
    for one in notes:
        holder = _holder()

        def work(one=one, holder=holder):
            try:
                results[one["tag"]] = ("ok", _ask_one(factory, run_dir, one, person, cap_s, holder))
            except Exception as exc:  # noqa: BLE001 - a debrief never breaks the session's end
                results[one["tag"]] = ("error", str(exc) or type(exc).__name__)

        thread = threading.Thread(target=work, name=f"debrief-{one['tag']}", daemon=True)
        thread.start()
        workers.append((one["tag"], thread, holder))
    try:
        for tag, thread, holder in workers:
            _join(thread, max(0.0, cap_s + 5.0 - (clock() - started)))
            if thread.is_alive():
                results.setdefault(tag, ("error", f"no answer within {cap_s:.0f} s"))
                _kill(holder)
    except KeyboardInterrupt:              # Ctrl+C skips it: no model process is left running
        for _, _, holder in workers:
            _kill(holder)
        raise
    written = [(tag, results[tag][1]) for tag, _, _ in workers if results.get(tag, ("",))[0] == "ok"]
    for tag, _, _ in workers:
        status, text = results.get(tag, ("error", "no answer"))
        if status != "ok":
            out(f"No debrief from {tag}: {text}")
    # The production ledger's own section (#570): numbers from the game, not the model's voice,
    # so it is written even when no country's call answered.
    from .prod_ledger import section_for

    sections = []
    for tag in session_tags(run_dir):
        try:
            sections.append(section_for(run_dir, tag))
        except Exception as exc:  # noqa: BLE001 - the model's debrief is kept whatever the ledger does
            out(f"No production section for {tag}: {type(exc).__name__}: {exc}")
    sections = [s for s in sections if s]
    if not written and not sections:
        return None
    cost = cost_section(run_dir)
    body = ["# Debrief" + (f": {person} vs " if person else ": ")
            + ", ".join(t for t, _ in written or [(n["tag"], "") for n in notes]), ""]
    for tag, text in written:
        body += [f"## {tag}", "", text, ""]
    body += sections
    if cost:
        body += [cost, ""]
    path = run_dir / "debrief.md"
    path.write_text("\n".join(body), encoding="utf-8")
    out("")
    for tag, text in written:
        out(f"{tag}, after the game:")
        out(text)
        out("")
    out(f"Debrief written to {path}")
    return path
