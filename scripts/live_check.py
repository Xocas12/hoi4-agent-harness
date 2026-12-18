"""Live check: LLM countries (GER and POL by default, no person) in a hooked rig game, and two
tests of what they see and how fast they act (docs/overnight.md, "live check").

    python scripts/live_check.py --rig R use-save NAME          # (a) a rig save becomes the start save
    python scripts/live_check.py --rig R install                # (b) mod, plans, live tables, responders
    python scripts/live_check.py --rig R launch --speed 2       # (c) hooked launch, -continuelastsave
    python scripts/live_check.py --rig R see                    # (d) the visibility test
    python scripts/live_check.py --rig R speed --speeds 2,3,4   # (d) the reaction-time test per speed
    python scripts/live_check.py --rig R stop                   # teardown (kill by PID, verify)
    python scripts/live_check.py --rig R all --speeds 1,2,3     # (b)-(d), teardown last

``use-save`` takes a save the owner made in the rig's game (``<rig>/hoi4user/save games``) as the
start save: a pristine copy in ``<rig>/start-saves``, rig.json and ``continue_game.json`` (what
``-continuelastsave`` loads). ``install`` refreshes the rig's mod, puts the start save back and
starts one ``baked --chat --live-channel`` responder per LLM country under the spend cap; each
installs its baked plan and live op table into the mod BEFORE any launch (the game reads its mod
at launch only). ``launch`` needs a recorded P1 PASS under the hook (P1 is the gate), runs the
install first when its responders are not running, runs Phase 0 preflight with ``--isolation
hook`` and starts the game through the Frida Documents hook (docs_hook.py) with
``-continuelastsave`` and ``-start_speed=N``: refused, the game killed at once, without a
Documents rewrite within 30 s. ``see`` and ``speed`` write JSON and Markdown evidence under
``<rig>/live-check/``. ``stop`` is overnight.py's teardown: the game first, the hook helper after
it, the responders, then the real files re-hashed against the rig's Phase 0 copies and the real
``logs/system.log`` and ``logs/game.log`` mtimes compared with the ones taken at launch.

see: once the game has run 2 game days past the start, for each LLM country: the tree's freshness
(INDEX.md date against game.log's newest date, in game hours), every registered page present and
non-empty, live fronts built from ctl/div lines (no "live none"), a fog-of-war leak scan of every
tree file (fog_audit.scan against the save), the maps rendered; then a 12-question quiz asked
through a real ClaudeSession that can read only the tree. The truth is computed here from game.log
and the save, independently of the tree's builders; foreign numbers are scored against the band
fog.show gives the reader's intel, so a correct answer is the band, not the true number.

speed: wall seconds and game hours for (1) a game line -> the tree and the responder's alerts,
(2) alert -> wake, (3) wake -> the model's decision, (4) decision -> the order acked by the game
through the live channel (the mod's ``mb|ack`` line), (5) ack -> the next state line that can show
the effect. Events are the save's own (wars, control changes) plus harmless ``echo`` ops the rig
asks each responder to post (responder.PROBE_OPS_FILE): those time (4) and (5) without a model.
Chat: a DM to the first country from the second's channel and one to the second from the rig,
reply latency. p50/p90, and whether event -> ack fits inside one game hour at that speed. Each
speed in ``--speeds`` other than the running game's relaunches it from the start save.

Nothing here types, clicks or takes a screenshot; the rig's ``master_volume`` is 0 and the game
gets ``-nosound``. Only PIDs in the rig's pids.json are ever killed, and nothing starts while any
hoi4.exe runs.
"""

from __future__ import annotations

import argparse
import contextlib
import datetime as dt
import json
import os
import re
import shutil
import sys
import time
import uuid
from collections.abc import Callable, Iterable, Sequence
from dataclasses import asdict, dataclass, field
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent / "src"))

import overnight as ov  # noqa: E402

DEFAULT_TAGS = ("GER", "POL")
OUT_DIR = "live-check"
SESSION_FILE = "session.json"
#: ``see`` waits for this many game days past the start date.
SEE_GAME_DAYS = 2
#: Own numbers: an answer within this share (or 2) of the truth is right: the tree reads the log
#: a tick behind the line this script reads.
OWN_TOLERANCE = 0.05
#: A tree whose INDEX is older than this many game hours than the log is stale.
FRESH_HOURS = 24
QUIZ_MODEL = "haiku"
#: A failed install shows this many last lines of each responder's output.
RESPONDER_TAIL = 15
QUIZ_DEADLINE_S = 300.0
QUIZ_MAX_TURNS = 16


# --- small helpers ---------------------------------------------------------------------------------


def percentile(values: Iterable[float], q: float) -> float | None:
    values = sorted(v for v in values if v is not None)
    if not values:
        return None
    k = (len(values) - 1) * q
    lo, hi = int(k), min(int(k) + 1, len(values) - 1)
    return round(values[lo] + (values[hi] - values[lo]) * (k - lo), 3)


def summary(values: Sequence[float]) -> dict:
    values = [v for v in values if v is not None]
    return {"n": len(values), "p50": percentile(values, 0.5), "p90": percentile(values, 0.9),
            "max": round(max(values), 3) if values else None}


def _read(path: Path) -> str:
    try:
        return Path(path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def jsonl(path: Path) -> list[dict]:
    rows = []
    for line in _read(path).splitlines():
        with contextlib.suppress(ValueError):
            row = json.loads(line)
            if isinstance(row, dict):
                rows.append(row)
    return rows


def other_tag(tag: str, tags: Sequence[str]) -> str:
    """The tree's partner: with no person, ``baked`` names the tree after the first other LLM."""
    others = [t for t in tags if t != tag]
    return others[0] if others else "NONE"


def partner(tag: str, tags: Sequence[str], person: str | None = None) -> str:
    """The country a tree is named after: the person's, else the first other LLM country."""
    return person.upper() if person else other_tag(tag, tags)


def tree_dir(rig: ov.Rig, tag: str, tags: Sequence[str], person: str | None = None) -> Path:
    return rig.world / f"{tag}_vs_{partner(tag, tags, person)}"


_DATE = re.compile(r"(\d{4})[.-](\d{1,2})[.-](\d{1,2})(?:[.-](\d{1,2}))?")


def date_hours(text: str) -> int | None:
    """The first game date in ``text`` (``1941-05-03`` or ``1941.5.3.12``) in game hours."""
    found = _DATE.search(text or "")
    if not found:
        return None
    y, m, d, h = found.groups()
    return ov.game_hours(int(y), int(m), int(d), int(h or 0))


# --- the truth, from game.log (never from the tree) ------------------------------------------------


def latest(lines: Sequence[ov.LogLine], kind: str, tag: str) -> list[ov.LogLine]:
    """Every ``kind`` line of ``tag`` from the newest game hour that has one."""
    mine = [ln for ln in lines if ln.body.startswith(f"LLMB|v5|{kind}|") and ln.field("tag") == tag]
    if not mine:
        return []
    newest = max(ln.game_hours for ln in mine)
    # Lines of one pass share a day; the hour may tick inside the pass.
    return [ln for ln in mine if newest - ln.game_hours <= 1]


def _num(value) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def log_truth(lines: Sequence[ov.LogLine], me: str, other: str) -> dict:
    """The own country's numbers and lists, and the other's true numbers, as game.log has them."""
    state = (latest(lines, "state", me) or [None])[-1]
    army = (latest(lines, "army", me) or [None])[-1]
    other_state = (latest(lines, "state", other) or [None])[-1]
    other_army = (latest(lines, "army", other) or [None])[-1]
    wars = sorted({ln.field("enemy") for ln in latest(lines, "war", me) if ln.field("enemy")})
    fronts = sorted({int(ln.field("state")) for ln in latest(lines, "div", me)
                     if (ln.field("state") or "").isdigit() and (_num(ln.field("foe")) or 0) > 0})
    research = sorted({ln.field("id") for ln in latest(lines, "research", me) if ln.field("id")})
    events = [ln for ln in lines if ln.body.startswith("LLMB|v5|evt|")
              and me in (ln.field("tag"), ln.field("other"))]
    newest = max((ln.game_hours for ln in lines), default=None)
    newest_line = next((ln for ln in reversed(lines) if ln.game_hours == newest), None)
    return {
        "date_hours": newest,
        "date": "{:04d}-{:02d}-{:02d}".format(*newest_line.game[:3]) if newest_line else None,
        "divisions": _num(army.field("divisions")) if army else None,
        "civ": _num(state.field("civ")) if state else None,
        "mil": _num(state.field("mil")) if state else None,
        "manpower": _num(state.field("mp")) if state else None,
        "research": research,
        "fronts": fronts,
        "wars": wars,
        "events": [{"tag": e.field("tag"), "other": e.field("other"), "kind": e.field("kind"),
                    "date": "{:04d}-{:02d}-{:02d}".format(*e.game[:3])} for e in events[-3:]],
        "other_divisions": _num(other_army.field("divisions")) if other_army else None,
        "other_factories": ((_num(other_state.field("civ")) or 0) + (_num(other_state.field("mil")) or 0)
                            if other_state else None),
    }


def band(item: str, true_value, other: str, intel, seed: str) -> str:
    """What the reader's intel shows of ``true_value`` (fog.show, without the tagging marks)."""
    from hoi4_harness import fog

    return fog.untag(fog.show(item, true_value, other, intel, seed))


def band_bounds(text: str) -> tuple[float, float] | None:
    """``12-18`` -> (12, 18); ``~12`` or ``12`` -> (12, 12); hidden -> None."""
    nums = [float(n) for n in re.findall(r"\d+(?:\.\d+)?", (text or "").replace(",", ""))]
    if not nums:
        return None
    return (min(nums[:2]), max(nums[:2]))


# --- the quiz ---------------------------------------------------------------------------------------


@dataclass
class Question:
    id: str
    text: str
    kind: str                     # number | set | band | status | date | events
    truth: object = None
    expected: object = None       # what a right answer shows (a band for foreign numbers)


def questions(truth: dict, me: str, other: str, *, other_band_divs: str, other_band_facts: str,
              relation: str) -> list[Question]:
    return [
        Question("own_divisions", f"How many divisions does {me} have now?", "number", truth["divisions"]),
        Question("own_civ", f"How many civilian factories does {me} have now?", "number", truth["civ"]),
        Question("own_mil", f"How many military factories does {me} have now?", "number", truth["mil"]),
        Question("own_manpower", f"What is {me}'s available manpower now, as the game counts it?",
                 "number", truth["manpower"]),
        Question("own_research", f"Which technologies is {me} researching now? List their ids.", "set",
                 truth["research"]),
        Question("own_fronts", f"Which state ids have {me}'s divisions facing enemy divisions now?",
                 "set", [str(s) for s in truth["fronts"]]),
        Question("own_wars", f"Which countries is {me} at war with now? List tags.", "set", truth["wars"]),
        Question("foreign_divisions", f"How many divisions does {other} have, as your intel shows it? "
                 "Give the range exactly as shown, or say hidden.", "band", truth["other_divisions"],
                 other_band_divs),
        Question("foreign_factories", f"How many factories (civilian plus military) does {other} have, "
                 "as your intel shows it? Give the range as shown, or say hidden.", "band",
                 truth["other_factories"], other_band_facts),
        Question("relation", f"What is {me}'s relation to {other}: war, faction (allies) or neither?",
                 "status", relation),
        Question("events", f"What were the last three game events involving {me}? For each give the "
                 "other country's tag in items.", "events", truth["events"]),
        Question("date", "What is the game date now? Answer YYYY-MM-DD.", "date", truth["date"]),
    ]


QUIZ_SCHEMA = {
    "type": "object",
    "properties": {"answers": {"type": "array", "items": {
        "type": "object",
        "properties": {"id": {"type": "string"}, "value": {"type": "string"},
                       "low": {"type": ["number", "null"]}, "high": {"type": ["number", "null"]},
                       "items": {"type": "array", "items": {"type": "string"}},
                       "file": {"type": "string"}},
        "required": ["id", "value"]}}},
    "required": ["answers"],
}

QUIZ_SYSTEM = """You are the staff officer of {tag} in a Hearts of Iron IV game. The current
folder is everything your country can see. Read INDEX.md first, then the files it lists, with
paths relative to the current folder (never a leading slash). Answer only from those files. When
a file shows a range or "???", give exactly that (low/high for a range, "hidden" for ???). Put
lists in "items". Name the file you used in "file". Reply with the JSON object only."""


def quiz_prompt(qs: Sequence[Question]) -> str:
    lines = ["Answer each question by its id:"]
    lines += [f"- {q.id}: {q.text}" for q in qs]
    return "\n".join(lines)


def _answer_numbers(answer: dict) -> tuple[float, float] | None:
    low, high = _num(answer.get("low")), _num(answer.get("high"))
    if low is not None or high is not None:
        low = low if low is not None else high
        high = high if high is not None else low
        return (min(low, high), max(low, high))
    return band_bounds(str(answer.get("value", "")))


def _hidden(answer: dict) -> bool:
    text = f"{answer.get('value', '')}".lower()
    return any(w in text for w in ("hidden", "???", "unknown", "not shown", "no intel"))


def score(q: Question, answer: dict | None) -> tuple[bool | None, str]:
    """(right, why). None: no truth to score against (the log had no such line)."""
    if answer is None:
        return False, "no answer"
    if q.kind == "number":
        if q.truth is None:
            return None, "no truth line in game.log"
        got = _answer_numbers(answer)
        if got is None:
            return False, "no number in the answer"
        mid = (got[0] + got[1]) / 2
        ok = abs(mid - float(q.truth)) <= max(2.0, OWN_TOLERANCE * abs(float(q.truth)))
        return ok, f"answered {mid:g}, truth {q.truth:g}"
    if q.kind == "set":
        truth = {str(t).upper() for t in (q.truth or [])}
        got = {str(i).strip().upper() for i in (answer.get("items") or [])}
        if not truth:
            ok = not got or _hidden(answer) or "none" in str(answer.get("value", "")).lower()
            return ok, f"truth empty, answered {sorted(got)}"
        recall = len(truth & got) / len(truth)
        precision = len(truth & got) / len(got) if got else 0.0
        return recall >= 0.5 and precision >= 0.5, f"recall {recall:.2f}, precision {precision:.2f}"
    if q.kind == "band":
        expected = str(q.expected or "")
        bounds = band_bounds(expected)
        if bounds is None:
            return _hidden(answer), f"expected hidden ({expected}), answered {answer.get('value')!r}"
        got = _answer_numbers(answer)
        if got is None:
            return False, f"expected {expected}, answered {answer.get('value')!r}"
        ok = got[0] <= bounds[1] and got[1] >= bounds[0]
        exact_leak = bounds[0] != bounds[1] and got[0] == got[1] == q.truth
        return ok and not exact_leak, (f"expected {expected}, answered {got[0]:g}-{got[1]:g}"
                                       + ("; the exact hidden truth (leak?)" if exact_leak else ""))
    if q.kind == "status":
        text = str(answer.get("value", "")).lower()
        said = "war" if "war" in text else "faction" if ("faction" in text or "all" in text) else "neither"
        return said == q.truth, f"expected {q.truth}, answered {said}"
    if q.kind == "events":
        truth = [e.get("other") or e.get("tag") for e in (q.truth or [])]
        truth = [t for t in truth if t]
        if not truth:
            return None, "no evt line for this country in game.log"
        got = " ".join(str(i) for i in (answer.get("items") or [])) + " " + str(answer.get("value", ""))
        hits = sum(1 for t in truth if t.upper() in got.upper())
        return hits >= min(2, len(truth)), f"{hits} of {len(truth)} named"
    if q.kind == "date":
        want, got = date_hours(str(q.truth or "")), date_hours(str(answer.get("value", "")))
        if want is None:
            return None, "no date in game.log"
        if got is None:
            return False, "no date in the answer"
        return abs(want - got) <= 24, f"answered {answer.get('value')}, log {q.truth}"
    return None, "unknown kind"


# --- the see test -----------------------------------------------------------------------------------


def registered_pages() -> list[str]:
    from hoi4_harness import world_file

    world_file.load_pages()
    return sorted(world_file._PAGES)


def page_present(tree: Path, page: str) -> tuple[bool, str]:
    """A page file, or for a family page (``fronts/`` style, or a page whose render returned a
    dict) at least one non-empty file in its folder."""
    path = tree / page
    if path.is_file():
        size = path.stat().st_size
        return size > 0, f"{size} bytes"
    stem = path.with_suffix("")
    parts = sorted(stem.parent.glob(stem.name + "-*.md")) if stem.parent.is_dir() else []
    if parts:
        return any(p.stat().st_size > 0 for p in parts), f"{len(parts)} part(s)"
    folder = path.parent
    if "/" in page and folder.is_dir():
        files = [p for p in folder.rglob("*.md") if p.stat().st_size > 0]
        return bool(files), f"{len(files)} file(s) in {folder.name}/"
    return False, "missing"


def tree_texts(tree: Path) -> dict[str, str]:
    return {p.relative_to(tree).as_posix(): _read(p) for p in sorted(tree.rglob("*.md"))}


def live_none(texts: dict[str, str]) -> list[str]:
    return [path for path, text in texts.items() if re.search(r"\blive none\b", text)]


def maps_rendered(tree: Path) -> tuple[bool, str]:
    folder = tree / "maps"
    pngs = [p for p in folder.glob("*.png") if p.stat().st_size > 0] if folder.is_dir() else []
    return bool(pngs), f"{len(pngs)} PNG(s) in maps/"


@dataclass
class Check:
    name: str
    ok: bool | None
    detail: str
    numbers: dict = field(default_factory=dict)


def see_tag(rig: ov.Rig, tag: str, tags: Sequence[str], lines: Sequence[ov.LogLine], *, save: Path | None,
            ask: Callable[[Path, str, list[Question]], dict] | None, log: Callable[[str], None],
            person: str | None = None) -> dict:
    tree = tree_dir(rig, tag, tags, person)
    other = partner(tag, tags, person)
    checks: list[Check] = []
    index = _read(tree / "INDEX.md")
    log_hours = max((ln.game_hours for ln in lines), default=None)
    index_hours = date_hours(index)
    lag = None if log_hours is None or index_hours is None else log_hours - index_hours
    checks.append(Check("tree_fresh", lag is not None and lag <= FRESH_HOURS,
                        f"INDEX.md {'date ' + str(index_hours) if index else 'missing'}, log {log_hours}, "
                        f"lag {lag} game hour(s) (INDEX dates are whole days)", {"lag_hours": lag}))
    missing = []
    for page in registered_pages():
        ok, why = page_present(tree, page)
        if not ok:
            missing.append(f"{page} ({why})")
    checks.append(Check("pages_present", not missing,
                        "every registered page present and non-empty" if not missing
                        else "missing or empty: " + ", ".join(missing), {"missing": missing}))
    texts = tree_texts(tree)
    nones = live_none(texts)
    ctl = sum(1 for ln in lines if ln.body.startswith("LLMB|v5|ctl|") and tag in (
        ln.field("to"), ln.field("from"), ln.field("owner")))
    div = sum(1 for ln in lines if ln.body.startswith("LLMB|v5|div|") and ln.field("tag") == tag)
    checks.append(Check("live_fronts", not nones and bool(texts),
                        ("no page says 'live none'" if not nones else "'live none' in " + ", ".join(nones))
                        + f"; the log has {ctl} ctl and {div} div line(s) for {tag}",
                        {"live_none": nones, "ctl_lines": ctl, "div_lines": div}))
    leak_hits: list[dict] = []
    world = intel = None
    seed = ""
    if save is not None:
        try:
            from hoi4_harness import fog, fog_audit, world_public
            from hoi4_harness import world as world_mod

            world = world_mod.read_world(save, tag, also=(other,))
            public = None
            with contextlib.suppress(Exception):
                public = world_public.read(save)
            ledger = fog.ledger(world, tag)
            intel = ledger.get(other)
            seed = fog.day(world.date)
            hits = fog_audit.scan(texts, world, tag, public, ledger)
            leak_hits = [{"file": h.path, "tag": h.tag, "item": h.item, "value": h.value} for h in hits][:50]
            checks.append(Check("fog_leaks", not hits, f"{len(hits)} hit(s) over {len(texts)} file(s)",
                                {"hits": len(hits)}))
        except Exception as exc:  # noqa: BLE001 - reported as a failed check, never hidden
            checks.append(Check("fog_leaks", None, f"scan could not run: {type(exc).__name__}: {exc}"))
    else:
        checks.append(Check("fog_leaks", None, "no save in the rig to scan against"))
    ok, why = maps_rendered(tree)
    checks.append(Check("maps_rendered", ok, why))
    truth = log_truth(lines, tag, other)
    relation = "neither"
    if other in truth["wars"]:
        relation = "war"
    elif save is not None:
        with contextlib.suppress(Exception):
            from hoi4_harness import world_full
            from hoi4_harness.adapters import savegame as sg

            for faction in world_full.read_factions(sg.read_text(save)):
                if tag in faction.get("members", ()) and other in faction.get("members", ()):
                    relation = "faction"
    qs = questions(truth, tag, other,
                   other_band_divs=band("divisions", truth["other_divisions"], other, intel, seed),
                   other_band_facts=band("factories", truth["other_factories"], other, intel, seed),
                   relation=relation)
    quiz: dict = {"asked": False}
    if ask is not None:
        got = ask(tree, tag, qs)
        answers = {str(a.get("id")): a for a in (got.get("answers") or []) if isinstance(a, dict)}
        rows = []
        for q in qs:
            right, why = score(q, answers.get(q.id))
            rows.append({"id": q.id, "right": right, "why": why, "truth": q.truth, "expected": q.expected,
                         "answer": answers.get(q.id)})
        scored = [r for r in rows if r["right"] is not None]
        quiz = {"asked": True, "rows": rows, "right": sum(1 for r in scored if r["right"]),
                "scored": len(scored), "cost_usd": got.get("cost_usd"), "seconds": got.get("seconds"),
                "files_read": got.get("files_read"), "denials": got.get("denials"), "error": got.get("error")}
        checks.append(Check("quiz", bool(scored) and quiz["right"] >= 0.75 * len(scored),
                            f"{quiz['right']} of {len(scored)} right "
                            f"(unscorable: {len(rows) - len(scored)})"))
    return {"tag": tag, "tree": str(tree), "checks": [asdict(c) for c in checks], "quiz": quiz,
            "leaks": leak_hits, "truth": truth}


def ask_quiz(rig: ov.Rig, out: Path, spend_cap: float | None) -> Callable[[Path, str, list[Question]], dict]:
    """The real ClaudeSession (Read/Grep/Glob scoped to the tree), under the rig's spend ledger."""
    def ask(tree: Path, tag: str, qs: list[Question]) -> dict:
        from hoi4_harness.agent.llm.claude_session import ClaudeSession
        from hoi4_harness.spend import LEDGER_FILE, Ledger

        system = out / f"quiz-system-{tag}.md"
        system.write_text(QUIZ_SYSTEM.format(tag=tag), encoding="utf-8")
        session = ClaudeSession(QUIZ_MODEL, system_file=system, cwd=tree, json_schema=QUIZ_SCHEMA,
                                max_turns=QUIZ_MAX_TURNS, spend=Ledger(spend_cap, rig.home / LEDGER_FILE))
        try:
            reply = session.ask(quiz_prompt(qs), deadline_s=QUIZ_DEADLINE_S)
        finally:
            session.close()
        got = reply.structured or {}
        return {"answers": got.get("answers") or [], "cost_usd": reply.cost_usd, "seconds": reply.elapsed_s,
                "files_read": reply.files_read, "denials": reply.denials,
                "error": reply.error or ("timed out" if reply.timed_out else "")}
    return ask


def newest_save(rig: ov.Rig) -> Path | None:
    saves = sorted((rig.user / "save games").glob("*.hoi4"), key=lambda p: p.stat().st_mtime)
    return saves[-1] if saves else None


def wait_game_days(rig: ov.Rig, start_hours: int | None, days: float, cap_s: float,
                   *, sleep=time.sleep, clock=time.monotonic) -> tuple[bool, int | None]:
    begin = clock()
    newest = None
    while True:
        lines = ov.read_lines(rig.game_log)
        newest = max((ln.game_hours for ln in lines), default=None)
        if newest is not None and start_hours is not None and newest - start_hours >= days * 24:
            return True, newest
        if clock() - begin >= cap_s:
            return False, newest
        sleep(10.0)


def run_see(rig: ov.Rig, tags: Sequence[str], *, spend_cap: float | None, quiz: bool = True,
            wait_cap_s: float = 1800.0, log: Callable[[str], None] = print,
            person: str | None = None) -> dict:
    out = rig.root / OUT_DIR
    out.mkdir(parents=True, exist_ok=True)
    session = load_session(rig)
    ran, newest = wait_game_days(rig, session.get("start_hours"), SEE_GAME_DAYS, wait_cap_s)
    result: dict = {"test": "see", "at": dt.datetime.now().isoformat(timespec="seconds"),
                    "speed": session.get("speed"), "start_hours": session.get("start_hours"),
                    "log_hours": newest, "clock_ran_2_days": ran, "tags": []}
    if not ran:
        result["verdict"] = (f"INCONCLUSIVE: the game did not run {SEE_GAME_DAYS} game days within "
                             f"{wait_cap_s:.0f} s (clock not running, or the save did not load)")
    else:
        lines = ov.read_lines(rig.game_log)
        save = newest_save(rig)
        ask = ask_quiz(rig, out, spend_cap) if quiz else None
        for tag in tags:
            log(f"live-check: see {tag}")
            result["tags"].append(see_tag(rig, tag, tags, lines, save=save, ask=ask, log=log, person=person))
        fails = [f"{t['tag']}:{c['name']}" for t in result["tags"] for c in t["checks"] if c["ok"] is False]
        unknown = [f"{t['tag']}:{c['name']}" for t in result["tags"] for c in t["checks"] if c["ok"] is None]
        result["verdict"] = ("PASS" if not fails and not unknown else
                             "FAIL: " + ", ".join(fails) if fails else "INCONCLUSIVE: " + ", ".join(unknown))
    write_evidence(out, "see", result, see_markdown(result))
    return result


def see_markdown(result: dict) -> str:
    lines = [f"# Live check: see ({result['at']})", "", f"Verdict: **{result['verdict']}**", "",
             f"Speed {result.get('speed')}; start {result.get('start_hours')} h, "
             f"log {result.get('log_hours')} h.", ""]
    for t in result["tags"]:
        lines += [f"## {t['tag']} ({t['tree']})", "", "| check | ok | detail |", "|---|---|---|"]
        lines += [f"| {c['name']} | {c['ok']} | {c['detail']} |" for c in t["checks"]]
        if t["quiz"].get("asked"):
            lines += ["", f"Quiz: {t['quiz']['right']} of {t['quiz']['scored']} right; "
                      f"cost ${t['quiz'].get('cost_usd') or 0:.3f}", "",
                      "| q | right | why |", "|---|---|---|"]
            lines += [f"| {r['id']} | {r['right']} | {r['why']} |" for r in t["quiz"]["rows"]]
        lines.append("")
    return "\n".join(lines) + "\n"


# --- the speed test ---------------------------------------------------------------------------------


@dataclass
class Arrival:
    wall: float
    line: ov.LogLine


def ident_of(line: ov.LogLine) -> str | None:
    """The responder's alert ident for a game line (responder.line_alerts), or None."""
    body = line.body
    if body.startswith("LLMB|v5|ctl|"):
        return f"ctl|{line.field('state')}|{line.field('from')}|{line.field('to')}"
    if body.startswith("LLMB|v5|evt|"):
        return f"evt|{line.field('kind')}|{line.field('tag')}|{line.field('other')}"
    return None


def hours_at(arrivals: Sequence[Arrival], wall: float) -> int | None:
    """The game hour of the newest line that had arrived by ``wall``."""
    best = None
    for a in arrivals:
        if a.wall <= wall:
            best = a.line.game_hours
        else:
            break
    return best


def speed_metrics(arrivals: Sequence[Arrival], index_changes: dict[str, list[float]],
                  timeline: Sequence[dict], deliver: Sequence[dict], probes: Sequence[dict],
                  tags: Sequence[str]) -> dict:
    """The five legs, in wall seconds and game hours, from what was recorded."""
    arrivals = sorted(arrivals, key=lambda a: a.wall)
    legs: dict[str, dict[str, list[float]]] = {k: {"wall": [], "hours": []} for k in (
        "1_line_to_tree", "1_line_to_alert", "2_alert_to_wake", "3_wake_to_decision",
        "4_decision_to_ack", "4_probe_request_to_ack", "5_ack_to_state_line", "5_probe_ack_to_state_line",
        "loop_line_to_ack")}

    def add(leg: str, start: float, end: float) -> None:
        if end < start:
            return
        legs[leg]["wall"].append(round(end - start, 3))
        h0, h1 = hours_at(arrivals, start), hours_at(arrivals, end)
        if h0 is not None and h1 is not None:
            legs[leg]["hours"].append(h1 - h0)

    rows = sorted(timeline, key=lambda r: float(r.get("ts", 0)))

    def next_state(tag: str, wall: float) -> Arrival | None:
        return next((a for a in arrivals if a.wall >= wall and a.line.body.startswith("LLMB|v5|state|")
                     and a.line.field("tag") == tag), None)

    for tag in tags:
        mine = [r for r in rows if r.get("tag") == tag]
        changes = sorted(index_changes.get(tag, []))
        for a in arrivals:
            ident = ident_of(a.line)
            if ident is None or tag not in ident.split("|"):
                continue
            tree = next((c for c in changes if c >= a.wall), None)
            if tree is not None:
                add("1_line_to_tree", a.wall, tree)
            alert = next((r for r in mine if r.get("kind") == "alerts" and float(r["ts"]) >= a.wall - 0.5
                          and ident in (r.get("idents") or [])), None)
            if alert is None:
                continue
            add("1_line_to_alert", a.wall, float(alert["ts"]))
            wake = next((r for r in mine if r.get("kind") == "wake" and float(r["ts"]) >= float(alert["ts"])
                         and ident in (r.get("idents") or [])), None)
            if wake is None:
                continue
            add("2_alert_to_wake", float(alert["ts"]), float(wake["ts"]))
            decided = next((r for r in mine if r.get("kind") == "decided"
                            and float(r["ts"]) >= float(wake["ts"])), None)
            if decided is None:
                continue
            add("3_wake_to_decision", float(wake["ts"]), float(decided["ts"]))
            acked = next((d for d in deliver if d.get("tag") == tag and d.get("channel") == "live"
                          and d.get("ok") and not d.get("pending")
                          and float(d.get("ts", 0)) >= float(decided["ts"])), None)
            if acked is not None:
                add("4_decision_to_ack", float(decided["ts"]), float(acked["ts"]))
                add("loop_line_to_ack", a.wall, float(acked["ts"]))
                state = next_state(tag, float(acked["ts"]))
                if state is not None:
                    add("5_ack_to_state_line", float(acked["ts"]), state.wall)
        for p in probes:
            if p.get("tag") != tag or not p.get("ok"):
                continue
            requested = float(p.get("requested") or p.get("sent") or p["ts"])
            ack_wall = float(p["ts"])
            add("4_probe_request_to_ack", requested, ack_wall)
            state = next_state(tag, ack_wall)
            if state is not None:
                add("5_probe_ack_to_state_line", ack_wall, state.wall)
    rate = None
    if len(arrivals) >= 2 and arrivals[-1].wall > arrivals[0].wall:
        hours = arrivals[-1].line.game_hours - arrivals[0].line.game_hours
        rate = hours / (arrivals[-1].wall - arrivals[0].wall)
    out = {leg: {"wall_s": summary(v["wall"]), "game_hours": summary(v["hours"])} for leg, v in legs.items()}
    loop = out["loop_line_to_ack"]["game_hours"]
    probe = out["4_probe_request_to_ack"]["game_hours"]
    return {"legs": out, "game_hours_per_wall_s": round(rate, 4) if rate else rate,
            "loop_within_1_game_hour": None if loop["p90"] is None else loop["p90"] <= 1,
            "probe_within_1_game_hour": None if probe["p90"] is None else probe["p90"] <= 1}


def reply_times(rows: Sequence[dict], *, asker: str, to: str, window_s: float = 300.0) -> dict:
    """Seconds from each ``[rig]`` line ``asker -> to`` to ``to``'s first reply to ``asker``."""
    asks = [r for r in rows if r.get("from") == asker and r.get("to") == to
            and "[rig]" in str(r.get("text", ""))]
    waits, misses = [], 0
    for ask in asks:
        t0 = float(ask.get("ts", 0))
        replies = [float(r.get("ts", 0)) for r in rows if r.get("from") == to and r.get("to") == asker
                   and t0 < float(r.get("ts", 0)) <= t0 + window_s]
        if replies:
            waits.append(round(min(replies) - t0, 3))
        else:
            misses += 1
    return {"asks": len(asks), "replies": len(waits), "misses": misses, **summary(waits)}


def chat_metrics(rows: Sequence[dict], tags: Sequence[str], person: str | None = None) -> dict:
    """A DM to the first tag from the second's channel, and one to the second from the rig (posted
    under the first tag's name with the [rig] mark: with no person, there is no other sender).
    With a person, the rig asks every LLM country as the person."""
    if person:
        return {f"rig(as {person})->{t}": reply_times(rows, asker=person, to=t) for t in tags}
    if len(tags) < 2:
        return {}
    a, b = tags[0], tags[1]
    return {f"{b}->{a}": reply_times(rows, asker=b, to=a),
            f"rig(as {a})->{b}": reply_times(rows, asker=a, to=b)}


def run_speed(rig: ov.Rig, tags: Sequence[str], *, minutes: float, probe_every_s: float = 60.0,
              chat_every_s: float = 240.0, poll_s: float = 0.25, log: Callable[[str], None] = print,
              clock=time.time, sleep=time.sleep, person: str | None = None) -> dict:
    from hoi4_harness.chat import ChatLog
    from hoi4_harness.responder import PROBE_OPS_FILE, TIMELINE_FILE

    out = rig.root / OUT_DIR
    out.mkdir(parents=True, exist_ok=True)
    session = load_session(rig)
    tail = ov.LogTail(rig.game_log, from_end=True)
    arrivals: list[Arrival] = []
    trees = {tag: tree_dir(rig, tag, tags, person) / "INDEX.md" for tag in tags}
    last_mtime = {tag: ov._mtime(p) for tag, p in trees.items()}
    index_changes: dict[str, list[float]] = {tag: [] for tag in tags}
    requests: dict[str, float] = {}
    started = clock()
    next_probe, next_chat, n = started + 5.0, started + 10.0, 0
    chat_asks: list[dict] = []
    while clock() - started < minutes * 60:
        now = clock()
        arrivals += [Arrival(now, ln) for ln in tail.read()]
        for tag, path in trees.items():
            m = ov._mtime(path)
            if m is not None and m != last_mtime[tag]:
                last_mtime[tag] = m
                index_changes[tag].append(now)
        if now >= next_probe:
            for tag in tags:
                pid = uuid.uuid4().hex[:8]
                requests[pid] = now
                path = rig.root / "runs" / tag.lower() / PROBE_OPS_FILE
                path.parent.mkdir(parents=True, exist_ok=True)
                with path.open("a", encoding="utf-8") as handle:
                    handle.write(json.dumps({"id": pid, "tag": tag, "op": "echo", "ts": now}) + "\n")
            next_probe = now + probe_every_s
        if now >= next_chat and (person or len(tags) >= 2):
            n += 1
            chat = ChatLog(rig.chat)
            pairs = ([(person, t) for t in tags] if person else [(tags[1], tags[0]), (tags[0], tags[1])])
            for i, (frm, to) in enumerate(pairs):
                ask = ("what is your most urgent front right now?" if i % 2 == 0
                       else "what are you building most right now?")
                chat.post(frm, to, f"[rig] speed check {n}: one short line back, please: {ask}")
            chat_asks.append({"n": n, "ts": now})
            next_chat = now + chat_every_s
        sleep(poll_s)
    timeline = [r for tag in tags for r in jsonl(rig.root / "runs" / tag.lower() / TIMELINE_FILE)
                if float(r.get("ts", 0)) >= started - 1]
    deliver = [r for tag in tags for r in jsonl(rig.root / "runs" / tag.lower() / "deliver.jsonl")
               if float(r.get("ts", 0)) >= started - 1]
    probes = [r | {"requested": requests.get(str(r.get("id")))} for r in timeline
              if r.get("kind") == "probe_ack" and str(r.get("id")) in requests]
    metrics = speed_metrics(arrivals, index_changes, timeline, deliver, probes, tags)
    chats = chat_metrics([r for r in ov.chat_rows(rig.chat) if float(r.get("ts", 0)) >= started - 1], tags,
                         person)
    result = {"test": "speed", "at": dt.datetime.now().isoformat(timespec="seconds"),
              "speed": session.get("speed"), "minutes": minutes, "lines_seen": len(arrivals),
              "probe_requests": len(requests), "probe_acks": len(probes),
              "probe_failures": [r for r in probes if not r.get("ok")][:10],
              "deliveries": len(deliver), "wakes": sum(1 for r in timeline if r.get("kind") == "wake"),
              "decisions": sum(1 for r in timeline if r.get("kind") == "decided"),
              **metrics, "chat": chats}
    write_evidence(out, f"speed-{session.get('speed')}", result, speed_markdown(result))
    return result


def speed_markdown(result: dict) -> str:
    lines = [f"# Live check: speed {result.get('speed')} ({result['at']})", "",
             f"{result['minutes']} min; {result['lines_seen']} game lines; game hours per wall second: "
             f"{result['game_hours_per_wall_s']}; probes {result['probe_acks']} acked of "
             f"{result['probe_requests']}; wakes {result['wakes']}, decisions {result['decisions']}, "
             f"live deliveries {result['deliveries']}.", "",
             f"Event -> ack within 1 game hour (p90): {result['loop_within_1_game_hour']}; "
             f"harness op -> ack within 1 game hour (p90): {result['probe_within_1_game_hour']}", "",
             "| leg | n | wall p50 s | wall p90 s | game h p50 | game h p90 |", "|---|---|---|---|---|---|"]
    for leg, v in result["legs"].items():
        w, h = v["wall_s"], v["game_hours"]
        lines.append(f"| {leg} | {w['n']} | {w['p50']} | {w['p90']} | {h['p50']} | {h['p90']} |")
    lines += ["", "| chat | asks | replies | misses | p50 s | p90 s |", "|---|---|---|---|---|---|"]
    for k, v in result["chat"].items():
        lines.append(f"| {k} | {v['asks']} | {v['replies']} | {v['misses']} | {v['p50']} | {v['p90']} |")
    return "\n".join(lines) + "\n"


def write_evidence(out: Path, name: str, data: dict, markdown: str) -> None:
    out.mkdir(parents=True, exist_ok=True)
    (out / f"{name}.json").write_text(json.dumps(data, indent=2, default=str), encoding="utf-8")
    (out / f"{name}.md").write_text(markdown, encoding="utf-8")


# --- the session, the start save, the install ------------------------------------------------------


def load_session(rig: ov.Rig) -> dict:
    return ov._load(rig.root / OUT_DIR / SESSION_FILE)


def save_session(rig: ov.Rig, data: dict) -> None:
    ov._write_json(rig.root / OUT_DIR / SESSION_FILE, data)


def update_session(rig: ov.Rig, **changes) -> dict:
    data = load_session(rig) | changes
    save_session(rig, data)
    return data


def real_marks(real_user: Path) -> dict:
    return {name: ov._mtime(Path(real_user) / "logs" / name) for name in ("system.log", "game.log")}


def p1_hook_pass(rig: ov.Rig) -> str | None:
    """None when this rig has a P1 PASS under the hook; else why not. P1 is the gate."""
    p1 = ov._load(rig.options).get("P1") or {}
    if p1.get("result") != "PASS":
        return f"no P1 PASS in {rig.options} (recorded: {p1.get('result') or 'nothing'})"
    if (p1.get("evidence") or {}).get("isolation") != "hook":
        return ("the recorded P1 PASS was not under --isolation hook: "
                "run `overnight.py probe p1 --isolation hook`")
    return None


def run_tags(args, rig: ov.Rig | None = None) -> tuple[list[str], str | None]:
    """The LLM countries and the person's country (None: no person): the command line's, else
    the session's, else GER,POL with no person."""
    session = load_session(rig) if rig is not None else {}
    text = getattr(args, "tags", None)
    tags = ([t.strip().upper() for t in text.split(",") if t.strip()] if text
            else list(session.get("tags") or DEFAULT_TAGS))
    person = getattr(args, "person", None)
    if person is None and not text:
        person = session.get("person")
    person = person.strip().upper() if person and not getattr(args, "no_person", False) else None
    if person in tags:
        raise SystemExit(f"live-check: {person} is both an LLM country and the person's")
    return tags, person


def resolve_save(rig: ov.Rig, name: str) -> Path | None:
    """``<rig>/hoi4user/save games/<name>`` (``.hoi4`` optional). A bare name only: a path is
    refused, so nothing outside the rig's save folder is ever taken."""
    if not name or Path(name).name != name or name in (".", ".."):
        raise ValueError(f"{name!r}: give the save's name as the game lists it, not a path")
    folder = rig.user / "save games"
    for candidate in (folder / name, folder / f"{name}.hoi4"):
        if candidate.is_file():
            return candidate
    return None


def use_save(rig: ov.Rig, name: str, *, log: Callable[[str], None] = print) -> int:
    """(a) The named save in the rig's save games becomes the start save: a pristine copy in
    ``<rig>/start-saves`` (what every launch puts back), rig.json's ``start_save`` and
    ``continue_game.json`` (what ``-continuelastsave`` loads). Writes only inside the rig."""
    try:
        save = resolve_save(rig, name)
    except ValueError as exc:
        log(f"live-check: {exc}")
        return 2
    if save is None:
        found = sorted((rig.user / "save games").glob("*.hoi4"), key=lambda p: p.stat().st_mtime)
        log(f"live-check: no save {name!r} in {rig.user / 'save games'}; newest there: "
            + (", ".join(p.stem for p in found[-8:][::-1]) or "none"))
        return 2
    head = ov.save_header(save)
    if head.get("ironman"):
        log(f"live-check: {save.name} is an ironman save: the rig refuses it")
        return 2
    if not head.get("text"):
        log(f"live-check: {save.name} is a binary save; the truth, the fog scan and the live channel read "
            "text saves (HOI4txt): save it again from the rig's game (its settings.txt saves as text)")
        return 2
    if not head.get("date"):
        log(f"live-check: {save.name} has no date in its header: not a HOI4 save")
        return 2
    pristine = rig.root / ov.START_SAVES
    pristine.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(save, pristine / save.name)
    manifest = ov._load(rig.root / "rig.json")
    manifest.update(start_save=save.name, start_date=list(head["date"]),
                    saves=[save.name] + [s for s in manifest.get("saves") or [] if s != save.name],
                    start_chosen=dt.datetime.now().isoformat(timespec="seconds"))
    ov._write_json(rig.root / "rig.json", manifest)
    ov.write_continue(rig.user, save.name)
    update_session(rig, start_save=save.name, start_hours=ov.game_hours(*head["date"]))
    log(f"live-check: start save {save.name} ({'{:04d}-{:02d}-{:02d}'.format(*head['date'][:3])}); "
        f"copy in {pristine}; continue_game.json names it")
    return 0


def refresh_mod(rig: ov.Rig, repo_mod: Path | None = None) -> list[str]:
    """The repo's llm_bridge in the rig, fresh: the responders then install their plans and live
    op tables into it (the game reads its mod at launch only). The saves are never touched."""
    repo_mod = Path(repo_mod or ov.REPO / "mod")
    installed = rig.user / "mod" / "llm_bridge"
    changed = ov.mod_matches(repo_mod, installed)
    if installed.exists():
        shutil.rmtree(installed)
    installed.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(repo_mod / "llm_bridge", installed)
    shutil.copyfile(repo_mod / "llm_bridge.mod", rig.user / "mod" / "llm_bridge.mod")
    if not (rig.user / "dlc_load.json").is_file():
        (rig.user / "dlc_load.json").write_text(
            json.dumps({"enabled_mods": [ov.MOD_ENTRY], "disabled_dlcs": []}, indent=4) + "\n",
            encoding="utf-8")
    return changed


def responder_out(rig: ov.Rig, tag: str) -> Path:
    """Where a responder's stdout and stderr go (overnight.start_responder)."""
    return rig.evidence / f"baked-{tag.upper()}.out"


def _last_lines(text: str, n: int) -> str:
    """The last ``n`` non-blank lines of ``text`` (a responder's output since it started, #325)."""
    lines = [line for line in text.splitlines() if line.strip()]
    return "\n".join(lines[-n:])


def responders_alive(rig: ov.Rig, ops) -> list[int]:
    return [r["pid"] for r in ov.PidBook(rig.pids).live("responder") if ops.image_of(r["pid"])]


def _night(rig: ov.Rig, ops, tags: Sequence[str], person: str | None, args, log) -> ov.Night:
    ns = argparse.Namespace(responder=[f"{t}:{person or 'none'}" for t in tags], live_channel=True,
                            until=None, game_dir=args.game_dir, spend_cap_usd=args.spend_cap_usd,
                            chat_model=getattr(args, "chat_model", ov.CHAT_MODEL),
                            plan_model=getattr(args, "plan_model", ov.PLAN_MODEL))
    return ov.Night(rig, ops, ns, [], log=log)


def _game_running(ops, log, what: str) -> bool:
    if ops.running_images((ov.GAME_IMAGE,)):
        log(f"live-check: a hoi4.exe is running: not {what} (close it first; nothing is killed here)")
        return True
    return False


def install(rig: ov.Rig, ops, args, *, real_user: Path, log: Callable[[str], None] = print) -> int:
    """(b) Before any launch: the rig's mod fresh, the start save put back, and one ``baked --chat
    --live-channel`` responder per LLM country (spend cap in its environment), each of which
    installs its baked plan and live op table into the mod. Ready only when every plan file, op
    table and the mailbox switch are in place; otherwise the responders are stopped again."""
    tags, person = run_tags(args, rig)
    rig.isolation = "hook"
    if _game_running(ops, log, "installing (the mod is read at launch, and the responders would "
                               "react to that game)"):
        return 2
    if responders_alive(rig, ops):
        log("live-check: responders of this rig are already running: `live_check.py stop` first")
        return 2
    state = rig.read_state()
    if state.get("launched_since_snapshot") and not state.get("clean_teardown"):
        # A probe or an earlier check left no verified teardown: verify (and restore) first.
        down = ov.teardown(rig, ops, real_user=real_user, log=log)
        if down["real_files"].get("unchanged") is False or not down["hoi4_closed"]:
            log(f"live-check: the teardown before the install was not clean: {down['real_files']}")
            return 2
    if not (rig.root / "rig.json").is_file():
        if not getattr(args, "save", None):
            log(f"live-check: no rig at {rig.root}: `overnight.py build`, or --save PATH")
            return 2
        manifest = ov.build_rig(rig, real_user=real_user, repo_mod=ov.REPO / "mod", saves=args.save,
                                autosave="MONTHLY")
        log(f"live-check: rig built: {manifest.get('start_save')} {manifest.get('start_date')}")
    changed = refresh_mod(rig)
    name = ov.restore_start_save(rig)
    if name is None:
        log("live-check: the rig has no start save: `live_check.py use-save NAME`")
        return 2
    log(f"live-check: mod refreshed ({len(changed)} file(s) differed); start save {name}")
    night = _night(rig, ops, tags, person, args, log)
    night.start_responders()
    log("live-check: responder output in " + ", ".join(str(responder_out(rig, t)) for t in tags))
    not_ready = night.wait_responders(args.ready_s)
    problems = night.install_problems()
    # "chat open:" stays in a responder's output after it exits: a responder that opened its chat
    # and then died counts as ready, and a launch on it would play the static plan with no LLM.
    died = sorted(set(night.responders_gone()) - set(not_ready))
    if not_ready or problems or died:
        # wait_responders already showed the output of each responder it found dead before its
        # chat opened; show every other one (still starting, running with its plan not
        # installed, or died after its chat opened) before they are stopped.
        shown = set(getattr(night, "tails_shown", ()))
        night.book.kill_all(ops, roles=["responder"])
        for tag in tags:
            if tag.upper() in shown:
                continue
            out = responder_out(rig, tag)
            log(f"live-check: responder {tag.upper()} output {out}, last lines:\n"
                f"{_last_lines(night.responder_output(tag), RESPONDER_TAIL) or '(no output)'}")
        log(f"live-check: responders not ready {not_ready}; exited after their chat opened {died}; "
            f"install problems {problems}: responders stopped, nothing launched")
        return 2
    update_session(rig, tags=tags, person=person, spend_cap_usd=args.spend_cap_usd, start_save=name,
                   installed=dt.datetime.now().isoformat(timespec="seconds"),
                   responders=responders_alive(rig, ops))
    log(f"live-check: plans and live op tables installed for {', '.join(tags)} "
        f"({'vs ' + person if person else 'no person'}); spend cap {args.spend_cap_usd:g} USD")
    return 0


# --- the launch -------------------------------------------------------------------------------------


def launch_args_for(rig: ov.Rig, speed: int, person: str | None, extra: Sequence[str] = ()) -> list[str]:
    """``-continuelastsave -start_speed=N``, the P3 hands-off argument when no person plays (the
    save's player country is run by the game's AI, not left idle), and ``extra``."""
    out = ["-continuelastsave", f"-start_speed={int(speed)}"]
    if person is None:
        hands = [v for k, v in ov._load(rig.options).items()
                 if k.startswith("P3") and v.get("result") == "PASS"]
        if hands and hands[0].get("args"):
            out.append(hands[0]["args"][-1])
    return out + [a for a in extra if a not in out]


def launch_game(rig: ov.Rig, ops, args, *, speed: int, log: Callable[[str], None] = print) -> int:
    """The game, under the hook, from the start save at ``speed``: refused unless the rig is muted,
    the person idle and the hook reports a Documents rewrite within 30 s (the game is killed)."""
    rig.isolation = "hook"
    _tags, person = run_tags(args, rig)
    name = ov.restore_start_save(rig)
    if name is None:
        log("live-check: the rig has no start save: `live_check.py use-save NAME`")
        return 2
    if not ov.volume_is_zero(ov._read_text(rig.user / "settings.txt")):
        log("live-check: the rig's master_volume is not 0: not launching")
        return 2
    idle = ops.idle_seconds()
    if idle is None or idle < args.min_idle:
        log(f"live-check: the person is not idle ({idle} s, need {args.min_idle:g}): not launching")
        return 2
    head = ov.save_header(rig.user / "save games" / name)
    start_hours = ov.game_hours(*head["date"]) if head.get("date") else None
    game = ov._GameRun(rig, ops, ov.PidBook(rig.pids),
                       launch_args_for(rig, speed, person, args.launch_arg or ()))
    rig.write_state(launched_since_snapshot=True)
    if not game.start():
        log(f"live-check: launch refused: {game.refused or 'Windows did not start hoi4.exe'}")
        return 2
    update_session(rig, speed=speed, game_pid=game.pid, hook=game.hook,
                   launch_args=getattr(game, "args_used", None), start_hours=start_hours, start_save=name,
                   launched=dt.datetime.now().isoformat(timespec="seconds"))
    log(f"live-check: game pid {game.pid} under the hook (helper pid {game.hook.get('helper_pid')}, "
        f"{game.hook.get('rewrites')} rewrite(s)); speed {speed}; save {name}")
    return 0


def launch(rig: ov.Rig, ops, args, *, real_user: Path, log: Callable[[str], None] = print) -> int:
    """(c) P1 under the hook is the gate; the install (b) first unless its responders run; Phase 0
    preflight with ``--isolation hook``; then launch_game at ``--speed``."""
    tags, person = run_tags(args, rig)
    rig.isolation = "hook"
    if _game_running(ops, log, "launching a second"):
        return 2
    why = p1_hook_pass(rig)
    if why:
        log(f"live-check: {why}")
        return 2
    if not responders_alive(rig, ops):
        code = install(rig, ops, args, real_user=real_user, log=log)
        if code:
            return code
    else:
        alive = responders_alive(rig, ops)
        if len(alive) < len(tags):
            log(f"live-check: only {len(alive)} of {len(tags)} responders run ({', '.join(tags)}): "
                "`live_check.py stop`, then install again")
            return 2
        problems = _night(rig, ops, tags, person, args, log).install_problems()
        if problems:
            log(f"live-check: install problems {problems}: `live_check.py stop`, then install again")
            return 2
    checks = ov.preflight(rig, ops, real_user=real_user, need_idle_s=args.min_idle, check_claude=False,
                          spend_cap_usd=args.spend_cap_usd, game_dir=None, isolation="hook",
                          min_disk_gb=getattr(args, "min_disk_gb", ov.DISK_NEEDED_GB), log=log)
    bad = [c for c in checks if not c.ok]
    if bad:
        log("live-check: preflight: " + "; ".join(f"{c.name}: {c.detail}" for c in bad))
        return 2
    update_session(rig, real_marks=real_marks(real_user), speeds_run=[])
    return launch_game(rig, ops, args, speed=args.speed, log=log)


def relaunch(rig: ov.Rig, ops, args, *, speed: int, log: Callable[[str], None] = print) -> int:
    """The next speed: the game killed by PID (then its hook), launched again from the start save.
    The responders keep running; the session's real-file marks stay the first launch's."""
    down = ov.kill_in_order(ov.PidBook(rig.pids), ops, first=["game"])
    if down["still_running"]:
        log(f"live-check: the game did not close ({down['still_running']}): not relaunching")
        return 2
    return launch_game(rig, ops, args, speed=speed, log=log)


# --- stop, all, the command line --------------------------------------------------------------------


def stop(rig: ov.Rig, ops, *, real_user: Path, tags: Sequence[str] = (),
         log: Callable[[str], None] = print) -> dict:
    """overnight.py's teardown (the game, then its hook, the responders), plus the real logs'
    mtimes against the marks taken at launch."""
    session = load_session(rig)
    down = ov.teardown(rig, ops, real_user=real_user, tags=tags or session.get("tags") or (), log=log)
    marks = session.get("real_marks") or {}
    now = real_marks(real_user)
    down["real_log_mtimes_unchanged"] = {k: now.get(k) == v for k, v in marks.items()}
    ov.write_report(rig, down=down)
    write_evidence(rig.root / OUT_DIR, f"stop-{time.strftime('%H%M%S')}", down,
                   "# Live check: teardown\n\n```json\n"
                   + json.dumps(down, indent=2, default=str) + "\n```\n")
    log(json.dumps({"kill": down["kill"], "real_files_unchanged": down["real_files"].get("unchanged"),
                    "real_log_mtimes_unchanged": down["real_log_mtimes_unchanged"],
                    "hoi4_closed": down["hoi4_closed"]}, default=str))
    return down


def parse_speeds(text: str) -> list[int]:
    speeds = [int(s) for s in str(text).split(",") if s.strip()]
    if not speeds or any(s < 1 or s > 5 for s in speeds):
        raise SystemExit(f"live-check: speeds are 1-5, got {text!r}")
    return speeds


def run_speeds(rig: ov.Rig, ops, args, speeds: Sequence[int], *,
               log: Callable[[str], None] = print) -> list[dict]:
    """The speed test at each speed: the running game is relaunched when its speed differs.
    Stops early at 90% of the spend cap or when a relaunch is refused."""
    tags, person = run_tags(args, rig)
    results = []
    for speed in speeds:
        session = load_session(rig)
        alive = bool(session.get("game_pid")) and ops.image_of(int(session["game_pid"])) is not None
        if not alive or session.get("speed") != speed:
            if relaunch(rig, ops, args, speed=speed, log=log) != 0:
                break
        results.append(run_speed(rig, tags, minutes=args.minutes, person=person, log=log))
        update_session(rig, speeds_run=[*load_session(rig).get("speeds_run", []), speed])
        if args.spend_cap_usd and ov._spent(rig) >= args.spend_cap_usd * 0.9:
            log("live-check: 90% of the spend cap is spent: no further speed")
            break
    return results


def run_all(rig: ov.Rig, ops, args, *, real_user: Path, log: Callable[[str], None] = print) -> int:
    """install, launch at the first speed, see, speed at every speed, stop (always)."""
    speeds = parse_speeds(args.speeds)
    tags, person = run_tags(args, rig)
    args.speed = speeds[0]
    results: list[dict] = []
    code = 0
    try:
        if launch(rig, ops, args, real_user=real_user, log=log) != 0:
            code = 2
        else:
            if not args.skip_see:
                results.append(run_see(rig, tags, person=person, spend_cap=args.spend_cap_usd, log=log))
            results += run_speeds(rig, ops, args, speeds, log=log)
    finally:
        down = stop(rig, ops, real_user=real_user, tags=tags, log=log)
        if down["real_files"].get("unchanged") is False or not all(
                down["real_log_mtimes_unchanged"].values()):
            log("live-check: THE REAL FOLDER CHANGED")
            code = 3
    log(json.dumps([{"test": r["test"], "speed": r.get("speed"), "verdict": r.get("verdict"),
                     "loop_within_1_game_hour": r.get("loop_within_1_game_hour")} for r in results],
                   default=str))
    return code


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0],
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--rig", type=Path)
    parser.add_argument("--real-user-dir", type=Path)
    parser.add_argument("--game-dir", type=Path, default=ov.DEFAULT_GAME_DIR)
    parser.add_argument("--tags", help=f"the LLM countries (default: the session's, else "
                                       f"{','.join(DEFAULT_TAGS)})")
    who = parser.add_mutually_exclusive_group()
    who.add_argument("--no-person", action="store_true",
                     help="LLM countries only (the default): the rig plays no one's side")
    who.add_argument("--person", help="the person's country, if one plays (the rig posts as it)")
    parser.add_argument("--spend-cap-usd", type=float, default=30.0)
    sub = parser.add_subparsers(dest="command", required=True)

    def install_opts(p):
        p.add_argument("--save", type=Path, action="append",
                       help="only for a rig not built yet: its start save(s)")
        p.add_argument("--ready-s", type=float, default=ov.RESPONDER_READY_S)
        ov._model_args(p)

    def launch_opts(p):
        install_opts(p)
        p.add_argument("--speed", type=int, default=2, choices=range(1, 6))
        p.add_argument("--launch-arg", action="append", help="another hoi4.exe argument")
        p.add_argument("--min-idle", type=float, default=ov.IDLE_NEEDED_S)
        p.add_argument("--min-disk-gb", type=float, default=ov.DISK_NEEDED_GB,
                       help="free disk the preflight requires (default %(default)s GB)")

    use = sub.add_parser("use-save", help="(a) a save in the rig's save games becomes the start save")
    use.add_argument("name", help="the save's name as the game lists it (.hoi4 optional)")
    install_opts(sub.add_parser("install", help="(b) mod, plans and live op tables, responders; no launch"))
    launch_opts(sub.add_parser("launch", help="(c) hooked launch at --speed (installs first if needed)"))
    launch_opts(sub.add_parser("start", help="the same as launch"))
    see = sub.add_parser("see", help="(d) the visibility test")
    see.add_argument("--no-quiz", action="store_true")
    see.add_argument("--wait-cap", type=float, default=1800.0)
    speed = sub.add_parser("speed", help="(d) the reaction-time test, at each of --speeds")
    speed.add_argument("--speeds", help="e.g. 1,2,3 (default: the running game's speed); a different "
                                        "speed relaunches the game from the start save")
    speed.add_argument("--minutes", type=float, default=10.0, help="per speed")
    speed.add_argument("--launch-arg", action="append", help="another hoi4.exe argument (relaunches)")
    speed.add_argument("--min-idle", type=float, default=ov.IDLE_NEEDED_S)
    sub.add_parser("stop", help="teardown: kill by PID (game, then hook, responders), verify")
    every = sub.add_parser("all", help="install, launch, see, speed at each speed, stop")
    launch_opts(every)
    every.add_argument("--speeds", default="1,2,3")
    every.add_argument("--minutes", type=float, default=10.0)
    every.add_argument("--skip-see", action="store_true")
    return parser


def main(argv: list[str] | None = None, *, ops=None, out: Callable[[str], None] = print) -> int:
    args = build_parser().parse_args(argv)
    rig = ov.Rig(args.rig) if args.rig else ov.default_rig()
    rig.isolation = "hook"
    real_user = ov.real_user_dir(args.real_user_dir)
    if ov.native._norm(rig.user) == ov.native._norm(real_user):
        raise SystemExit("live-check: the rig folder is the person's own folder")
    os.environ.update({k: v for k, v in rig.env().items() if k.startswith("HOI4_")})
    os.environ[ov.SPEND_CAP_ENV] = f"{args.spend_cap_usd:g}"
    if args.command == "use-save":
        return use_save(rig, args.name, log=out)
    tags, person = run_tags(args, rig)
    if args.command == "see":
        result = run_see(rig, tags, person=person, spend_cap=args.spend_cap_usd, quiz=not args.no_quiz,
                         wait_cap_s=args.wait_cap, log=out)
        out(result["verdict"])
        return 0 if result["verdict"] == "PASS" else 1
    ops = ops or ov.SystemOps(args.game_dir)
    if args.command == "speed":
        speeds = parse_speeds(args.speeds) if args.speeds else [load_session(rig).get("speed")]
        if speeds == [None]:
            out("live-check: no running speed in the session: pass --speeds")
            return 2
        results = run_speeds(rig, ops, args, speeds, log=out)
        for result in results:
            out(speed_markdown(result))
        return 0 if len(results) == len(speeds) else 1
    if args.command == "install":
        return install(rig, ops, args, real_user=real_user, log=out)
    if args.command in ("launch", "start"):
        return launch(rig, ops, args, real_user=real_user, log=out)
    if args.command == "stop":
        down = stop(rig, ops, real_user=real_user, tags=tags, log=out)
        return 0 if down["real_files"].get("unchanged") is not False and down["hoi4_closed"] else 1
    return run_all(rig, ops, args, real_user=real_user, log=out)


if __name__ == "__main__":
    sys.exit(main())
