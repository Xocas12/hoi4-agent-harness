"""Tokens and cost per role and per country: the ledger, and the report on a finished run.

Every answered model turn of a responder (and of the debrief, the judge and the plan writer) is
one line of ``<country run folder>/usage.jsonl``::

    {"ts": ..., "tag": "GER", "role": "planner", "model": "sonnet", "model_id": "claude-sonnet-5-6",
     "input": 812, "cache_read": 98112, "cache_write": 6120, "output": 2210, "cli_usd": 0.0612,
     "elapsed_s": 41.2, "timed_out": false, "error": false}

``input`` is the uncached input, ``cache_read`` and ``cache_write`` the cached parts, as the CLI
reports them (the result event's ``usage``, summed over the turn's model calls).

**Subscription, not a bill.** Runs here go through the Claude Code subscription (the ``claude``
CLI with the API key removed, claude_session.clean_env), so no turn is billed per token: tokens
count against the plan's usage limits. The dollars in the report are the *API-equivalent* cost,
what the same tokens would cost on the API: the CLI's own ``total_cost_usd`` when it reported one
(``cli_usd``), else the list prices below. The report prints tokens and that estimate separately
and never calls the estimate spend.

**Runs from before the ledger** (rehearsals 8 and 9, 12-25) have no usage.jsonl: the CLI was run
with ``--no-session-persistence`` and its usage was not kept. ``report`` then counts each role's
turns from the run's own logs (timeline.jsonl, decisions.jsonl, chat.out, chat_refused.jsonl) and
multiplies by an assumed per-turn token profile (``PROFILE``), shown with the result as a range of
half to twice the point figure. Those numbers are estimates of the order of magnitude, marked so.
"""

from __future__ import annotations

import json
import re
import threading
import time
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

USAGE_FILE = "usage.jsonl"

#: API list prices, USD per million tokens: (input, output). Cache reads cost 0.1x input and 5
#: minute cache writes 1.25x input. The aliases resolve to the current models (12-2026): haiku ->
#: Claude Haiku 5.5, sonnet -> Claude Sonnet 5.6, opus -> Claude Opus 5.6, fable -> Claude Fable
#: 5.2. Haiku 5.5's price is for prompts up to 100K tokens ($0.50 / $2.50 above); a turn's usage
#: is a sum over its calls, so the long-prompt tier is not applied.
PRICES: dict[str, tuple[float, float]] = {
    "haiku": (0.10, 0.50),
    "sonnet": (2.00, 10.00),
    "opus": (4.00, 20.00),
    "fable": (8.00, 40.00),
}
CACHE_READ_X = 0.1
CACHE_WRITE_X = 1.25

#: The assumed tokens of one turn per role, for a run with no ledger: (input incl. cached, output,
#: share of the input read from cache, share written to cache). A plan turn reads files over
#: several model calls on a context that the log shows reaching 100k to 220k tokens before a
#: rebuild; chat turns read a few files; quick, decide and fact_guard are one call with no tools.
PROFILE: dict[str, tuple[int, int, float, float]] = {
    "planner": (150_000, 4_000, 0.85, 0.10),
    "goal_review": (150_000, 4_000, 0.85, 0.10),
    "chat": (40_000, 500, 0.80, 0.15),
    "speak": (35_000, 500, 0.80, 0.15),
    "quick": (8_000, 300, 0.50, 0.40),
    "decide": (10_000, 300, 0.60, 0.30),
    "preanswer": (25_000, 800, 0.60, 0.30),
    "fact_guard": (10_000, 300, 0.80, 0.15),
    "debrief": (30_000, 2_500, 0.0, 0.50),
    "judge": (20_000, 3_000, 0.0, 0.50),
}

#: Session role names -> the configured role (role_models.SESSION_ROLE, kept here so the ledger
#: needs nothing else).
_ROLE = {"plan": "planner"}


def family(model: str) -> str | None:
    """``sonnet`` for "sonnet" or "claude-sonnet-5-6"; None for a model with no price here."""
    text = (model or "").lower()
    for name in PRICES:
        if name in text:
            return name
    return None


def api_usd(model: str, input_tokens: int, cache_read: int, cache_write: int, output: int) -> float | None:
    """What these tokens cost at API list prices (None: the model has no price here)."""
    fam = family(model)
    if fam is None:
        return None
    price_in, price_out = PRICES[fam]
    return (input_tokens * price_in + cache_read * price_in * CACHE_READ_X
            + cache_write * price_in * CACHE_WRITE_X + output * price_out) / 1_000_000


class Recorder:
    """``recorder(reply, role)``: one ledger line for an answered turn (ClaudeSession.on_usage).
    One per country run folder; thread-safe within the process (every session of a responder
    writes through the same recorder)."""

    def __init__(self, run_dir: Path, tag: str, clock=time.time):
        self.path = Path(run_dir) / USAGE_FILE
        self.tag = tag.upper()
        self.clock = clock
        self._lock = threading.Lock()

    def __call__(self, reply, role: str, model: str | None = None) -> None:
        tokens = [int(getattr(reply, k, 0) or 0) for k in
                  ("input_tokens", "cache_read_tokens", "cache_write_tokens", "output_tokens")]
        if not any(tokens) and not getattr(reply, "cost_usd", 0.0):
            return                      # nothing reached the model (refused before a turn)
        self.write(role, model or getattr(reply, "model", "") or "", *tokens,
                   model_id=str(getattr(reply, "model_id", "") or ""),
                   cli_usd=float(getattr(reply, "cost_usd", 0.0) or 0.0),
                   elapsed_s=getattr(reply, "elapsed_s", None),
                   timed_out=bool(getattr(reply, "timed_out", False)),
                   error=bool(getattr(reply, "is_error", False)))

    def write(self, role: str, model: str, input_tokens: int, cache_read: int, cache_write: int,
              output: int, *, model_id: str = "", cli_usd: float = 0.0, elapsed_s=None,
              timed_out: bool = False, error: bool = False) -> None:
        row = {"ts": round(self.clock(), 3), "tag": self.tag, "role": _ROLE.get(role, role),
               "model": model, "model_id": model_id, "input": input_tokens,
               "cache_read": cache_read, "cache_write": cache_write, "output": output,
               "cli_usd": round(cli_usd, 6),
               "elapsed_s": round(elapsed_s, 2) if isinstance(elapsed_s, (int, float)) else None,
               "timed_out": timed_out, "error": error}
        line = json.dumps(row, ensure_ascii=False) + "\n"
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a", encoding="utf-8") as handle:
                handle.write(line)


def session_hook(recorder: Recorder | None, model: str):
    """``on_usage`` for a ClaudeSession on ``model``: the alias goes in the row with the id."""
    if recorder is None:
        return None

    def hook(reply, role: str) -> None:
        recorder(reply, role, model=model)

    return hook


def client_hook(recorder: Recorder | None, role: str, model: str):
    """``on_usage`` for a ClaudeCliClient: its Usage and the call's CLI cost."""
    if recorder is None:
        return None

    def hook(usage, cost_usd: float, model_id: str = "") -> None:
        cached = int(getattr(usage, "cached_input_tokens", 0) or 0)
        written = int(getattr(usage, "cache_write_input_tokens", 0) or 0)
        total_in = int(getattr(usage, "input_tokens", 0) or 0)
        recorder.write(role, model, max(0, total_in - cached - written), cached, written,
                       int(getattr(usage, "output_tokens", 0) or 0), model_id=model_id,
                       cli_usd=cost_usd)

    return hook


# --- the report ---------------------------------------------------------------------------------

@dataclass
class Line:
    tag: str
    role: str
    model: str
    turns: int = 0
    input: int = 0
    cache_read: int = 0
    cache_write: int = 0
    output: int = 0
    cli_usd: float = 0.0
    list_usd: float | None = 0.0
    estimated: bool = False
    #: A ledger line's API-equivalent dollars summed turn by turn (None: not from a ledger).
    usd_sum: float | None = None

    @property
    def tokens(self) -> int:
        return self.input + self.cache_read + self.cache_write + self.output

    @property
    def usd(self) -> float | None:
        """The API-equivalent dollars: per turn, the CLI's figure when it gave one, else the list
        prices; an estimated line, the list prices."""
        if self.usd_sum is not None:
            return self.usd_sum
        return self.list_usd


@dataclass
class Report:
    run: Path
    lines: list[Line] = field(default_factory=list)
    #: Country folders whose figures are estimated from turn counts (no usage.jsonl).
    estimated: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    def total(self, attr: str) -> float:
        return sum(getattr(line, attr) or 0 for line in self.lines)

    def usd(self) -> float:
        return sum(line.usd or 0.0 for line in self.lines)


def _country_dirs(run: Path, depth: int = 2) -> list[Path]:
    """The country folders of a session (``<run>/<tag>/``), or ``run`` itself when it is one; a
    rehearsal folder's ``run/`` is looked into (``depth`` levels down)."""
    run = Path(run)
    marks = ("timeline.jsonl", "chat.out", USAGE_FILE, "baked_plan.json")
    if any((run / m).exists() for m in marks):
        return [run]
    if depth <= 0 or not run.is_dir():
        return []
    found: list[Path] = []
    for child in sorted(p for p in run.iterdir() if p.is_dir()):
        found += _country_dirs(child, depth - 1)
    return found


def _from_ledger(folder: Path) -> list[Line]:
    by: dict[tuple, Line] = {}
    for raw in (folder / USAGE_FILE).read_text(encoding="utf-8").splitlines():
        try:
            row = json.loads(raw)
        except ValueError:
            continue
        key = (str(row.get("tag") or folder.name.upper()), str(row.get("role") or "?"),
               str(row.get("model") or row.get("model_id") or "?"))
        line = by.setdefault(key, Line(*key))
        line.turns += 1
        for k in ("input", "cache_read", "cache_write", "output"):
            setattr(line, k, getattr(line, k) + int(row.get(k) or 0))
        cli = float(row.get("cli_usd") or 0.0)
        line.cli_usd += cli
        # each turn its own figure: the CLI's when it gave one, else the list prices
        listed = api_usd(line.model, *(int(row.get(k) or 0) for k in
                                        ("input", "cache_read", "cache_write", "output")))
        if cli > 0:
            line.usd_sum = (line.usd_sum or 0.0) + cli
        elif listed is not None:
            line.usd_sum = (line.usd_sum or 0.0) + listed
    for line in by.values():
        line.list_usd = api_usd(line.model, line.input, line.cache_read, line.cache_write, line.output)
    return list(by.values())


#: The roles that run during the game; a ledger with none of them is a run from before the ledger.
IN_GAME = frozenset({"planner", "goal_review", "chat", "quick", "speak", "decide", "preanswer",
                     "fact_guard"})

_STARTED = re.compile(r"claude session started \((\w+) (\w+), ([\w.\-]+), pid")


def _jsonl(path: Path) -> list[dict]:
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    out = []
    for raw in text.splitlines():
        try:
            row = json.loads(raw)
        except ValueError:
            continue
        if isinstance(row, dict):
            out.append(row)
    return out


def count_turns(folder: Path) -> tuple[str, dict[str, int], dict[str, str]]:
    """``(tag, {role: turns}, {role: model})`` from a country folder's logs (no ledger)."""
    folder = Path(folder)
    tag = folder.name.upper()
    try:
        out_text = (folder / "chat.out").read_text(encoding="utf-8", errors="replace")
    except OSError:
        out_text = ""
    models: dict[str, str] = {}
    for who, role, model in _STARTED.findall(out_text):
        tag = who.upper()
        models[_ROLE.get(role, role)] = model
    timeline = _jsonl(folder / "timeline.jsonl")
    kinds: dict[str, int] = defaultdict(int)
    paths: dict[str, int] = defaultdict(int)
    for row in timeline:
        kinds[str(row.get("kind"))] += 1
        if row.get("kind") == "chat_reply":
            paths[str(row.get("path") or "chat")] += 1
    turns: dict[str, int] = {}
    reviews = kinds.get("goal_review", 0)
    turns["planner"] = max(0, kinds.get("decided", 0) - reviews)
    turns["goal_review"] = reviews
    # every chat_reply row followed a chat-session turn, whichever path answered (chat, quick,
    # none); a turn that timed out before any row still ran
    turns["chat"] = max(sum(paths.values()), out_text.count("chat turn timed out"))
    # the quick fallback: a row it answered, or a timeout line (usually the same turn)
    turns["quick"] = max(paths.get("quick", 0), out_text.count("quick turn: timed out"))
    turns["speak"] = kinds.get("speak", 0)
    asked = [row for row in _jsonl(folder / "decisions.jsonl")
             if row.get("what") in ("answered", "no answer", "answer refused")]
    turns["decide"] = sum(1 for row in asked if row.get("lane") != "preanswer")
    turns["preanswer"] = sum(1 for row in asked if row.get("lane") == "preanswer")
    # one resend per turn that had a fixable refusal (a line held back for its words, not a limit)
    stamps = {round(float(row.get("ts") or row.get("t") or 0)) for row in
              _jsonl(folder / "chat_refused.jsonl")
              if "limit" not in str(row.get("reason") or "")
              and not str(row.get("reason") or "").startswith("not sent:")}
    turns["fact_guard"] = len(stamps)
    turns["debrief"] = 1 if any((d / "debrief.md").exists()
                                for d in (folder, folder.parent, folder.parent.parent)) else 0
    models.setdefault("goal_review", models.get("planner", "sonnet"))
    models.setdefault("fact_guard", models.get("chat", "haiku"))
    models.setdefault("debrief", models.get("planner", "sonnet"))
    models.setdefault("decide", models.get("planner", "sonnet"))
    models.setdefault("preanswer", models.get("chat", "haiku"))
    return tag, {r: n for r, n in turns.items() if n}, models


def _estimated(folder: Path, scale: float = 1.0) -> list[Line]:
    tag, turns, models = count_turns(folder)
    lines = []
    for role, n in turns.items():
        total_in, out, read_share, write_share = PROFILE.get(role, PROFILE["chat"])
        read = int(n * total_in * read_share * scale)
        write = int(n * total_in * write_share * scale)
        uncached = int(n * total_in * scale) - read - write
        model = models.get(role) or ("sonnet" if role in ("planner", "goal_review", "decide") else "haiku")
        line = Line(tag, role, model, turns=n, input=uncached, cache_read=read, cache_write=write,
                    output=int(n * out * scale), estimated=True)
        line.list_usd = api_usd(model, line.input, line.cache_read, line.cache_write, line.output)
        lines.append(line)
    return lines


def report(run: Path, scale: float = 1.0) -> Report:
    """The cost report of a session folder (or one country's folder, or a rehearsal folder)."""
    run = Path(run)
    rep = Report(run)
    for folder in _country_dirs(run):
        ledger = _from_ledger(folder) if (folder / USAGE_FILE).exists() else []
        if any(line.role in IN_GAME for line in ledger):
            rep.lines += ledger
            continue
        # no ledger, or only post-game turns in it (a debrief or a judge run later on an old
        # run): the game's turns are estimated from the logs, the ledger's rows kept as measured
        kept = {line.role for line in ledger}
        rep.lines += ledger + [line for line in _estimated(folder, scale) if line.role not in kept]
        rep.estimated.append(folder.name.upper())
    if not rep.lines:
        rep.notes.append("no model turns found (no usage.jsonl and no turn in the logs)")
    order = {"planner": 0, "goal_review": 1, "decide": 2, "chat": 3, "quick": 4, "speak": 5,
             "fact_guard": 6, "debrief": 7, "judge": 8, "preanswer": 2.5}
    rep.lines.sort(key=lambda line: (line.tag, order.get(line.role, 99), line.model))
    return rep


def _k(n: float) -> str:
    return f"{n / 1000:,.1f}k" if n >= 1000 else f"{int(n)}"


def _usd(value: float | None) -> str:
    return "n/a" if value is None else f"${value:,.2f}"


def text(rep: Report, *, markdown: bool = False) -> str:
    """The report as plain text (``hoi4-harness cost``) or a Markdown section (the debrief)."""
    out = []
    head = "## Model use and cost" if markdown else f"Model use and cost: {rep.run}"
    out.append(head)
    out.append("")
    out.append("These runs use the Claude Code subscription: no turn is billed per token, the tokens "
               "count against the plan's usage limits. The dollar column is the API-equivalent "
               "cost, what the same tokens would cost at API list prices; it is not spend.")
    if rep.estimated:
        out.append("")
        out.append(f"ESTIMATED for {', '.join(rep.estimated)}: this run kept no usage ledger of its "
                   "game turns, so they are counted from the logs and multiplied by an assumed "
                   "per-turn token profile (usage_ledger.PROFILE). Read them as an order of "
                   "magnitude: the real figure can be half or twice the point estimate.")
    out.append("")
    cols = ("country", "role", "model", "turns", "input", "cache read", "cache write", "output",
            "API-equiv. $")
    rows = []
    for line in rep.lines:
        rows.append((line.tag, line.role + (" (est.)" if line.estimated else ""), line.model,
                     str(line.turns), _k(line.input), _k(line.cache_read), _k(line.cache_write),
                     _k(line.output), _usd(line.usd)))
    for tag in sorted({line.tag for line in rep.lines}):
        mine = [line for line in rep.lines if line.tag == tag]
        rows.append((tag, "all roles", "", str(sum(x.turns for x in mine)),
                     _k(sum(x.input for x in mine)), _k(sum(x.cache_read for x in mine)),
                     _k(sum(x.cache_write for x in mine)), _k(sum(x.output for x in mine)),
                     _usd(sum(x.usd or 0.0 for x in mine))))
    if len({line.tag for line in rep.lines}) > 1:
        rows.append(("all", "all roles", "", str(int(rep.total("turns"))), _k(rep.total("input")),
                     _k(rep.total("cache_read")), _k(rep.total("cache_write")),
                     _k(rep.total("output")), _usd(rep.usd())))
    if markdown:
        out.append("| " + " | ".join(cols) + " |")
        out.append("|" + "---|" * len(cols))
        out += ["| " + " | ".join(r) + " |" for r in rows]
    else:
        widths = [max(len(c), *(len(r[i]) for r in rows)) if rows else len(c) for i, c in enumerate(cols)]
        out.append("  ".join(c.ljust(w) for c, w in zip(cols, widths, strict=True)))
        out += ["  ".join(v.ljust(w) for v, w in zip(r, widths, strict=True)) for r in rows]
    tokens = rep.total("input") + rep.total("cache_read") + rep.total("cache_write") + rep.total("output")
    out.append("")
    out.append(f"Tokens: {_k(tokens)} in all ({_k(rep.total('input'))} uncached input, "
               f"{_k(rep.total('cache_read'))} cache read, {_k(rep.total('cache_write'))} cache write, "
               f"{_k(rep.total('output'))} output).")
    est = " (estimated: half to twice this)" if rep.estimated else ""
    out.append(f"API-equivalent cost: {_usd(rep.usd())}{est}. Spend on the subscription: $0 per token.")
    if rep.estimated:
        low, high = rep.usd() * 0.5, rep.usd() * 2
        out.append(f"Range: {_usd(low)} to {_usd(high)}.")
    out += rep.notes
    return "\n".join(out)
