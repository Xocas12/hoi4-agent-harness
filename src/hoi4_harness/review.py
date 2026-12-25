"""Self-review (#219, #183 workstream 8): after a campaign, a model reads the run and writes what
went wrong and what to change.

After the 11-22 and 11-27 campaigns the "mistakes and fixes" notes were written by hand from the
transcript and campaign.log. This builds a digest of a run dir and asks a model for the same
notes, so the improvement loop has its input without a person.

The digest keeps, in this order of priority:

* every call that was refused or failed, with its message (the cheapest evidence of a gap);
* the turn timeline from campaign.log (date, wake reason, actions, wars, states held);
* the numbers the brief carries (PP, stability, war support, manpower) per turn;
* each turn's stated reasoning and calls, sampled evenly when the run is too long for the budget
  (the first and last turns and every turn with a failure are always kept).
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path

DEFAULT_BUDGET = 60_000          # characters of digest, about 15k tokens
TEXT_CUT = 600                   # one turn's reasoning
ARGS_CUT = 160                   # one call's arguments
RESULT_CUT = 240                 # one failure's message

REVIEW_SYSTEM = """You review a Hearts of Iron IV campaign that a language model played through a \
harness. The user message is a digest of the run: a timeline, the numbers per turn, the calls that \
were refused or failed, and what the model said and did each turn (sampled when the run is long).

Write markdown with exactly these sections:

## What happened
Five to ten lines: the arc of the campaign, with dates.

## Mistakes
Each a bullet: the date (or turn), what the model did or failed to do, and the evidence from the \
digest (quote the number, the refusal or the model's own words). Rank by how much each cost.

## Harness gaps
Each a bullet: a tool that failed or was refused for a reason the model could not see, something \
the model needed to know and was not shown, a wake that came too late. With the evidence.

## Fixes: guidance
What the playing model should do differently, phrased as rules it could follow, each tied to a \
mistake above.

## Fixes: harness
Code or prompt changes, each tied to a gap above.

Every claim needs evidence from the digest. Do not recommend anything the digest gives no \
reason for, and say "not in the digest" where you would need data you do not have."""


@dataclass
class Turn:
    date: str = ""
    wake: str = ""
    numbers: str = ""
    text: str = ""
    calls: list[str] = field(default_factory=list)
    failures: list[str] = field(default_factory=list)
    #: Chat and guidance the brief marked NEW: what the person asked this turn.
    heard: list[str] = field(default_factory=list)


def _cut(text: str, n: int) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= n else text[: n - 3] + "..."


def _failed(result: dict) -> str | None:
    """The failure message of one action result, or None when it succeeded."""
    content = result.get("content")
    message = content
    ok = not result.get("is_error")
    try:
        data = json.loads(content) if isinstance(content, str) else content
    except ValueError:
        data = None
    if isinstance(data, dict):
        ok = ok and data.get("ok", True) is not False
        message = data.get("message") or data.get("error") or content
    if ok and not re.search(r"\b(refused|unverified|not verified|failed)\b", str(message), re.I):
        return None
    return f"{result.get('name', '?')}: {_cut(message, RESULT_CUT)}"


_NOW = re.compile(r"^(?:Now: )?(?:PP|political power) [^\n]*", re.M)


def read_turns(transcript: Path) -> list[Turn]:
    turns: list[Turn] = []
    current: Turn | None = None
    for line in transcript.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            row = json.loads(line)
        except ValueError:
            continue
        kind = row.get("kind")
        if kind == "observe":
            current = Turn(date=str(row.get("date", "")), wake=str(row.get("wake_reason", "")))
            m = _NOW.search(str(row.get("brief", "")))
            current.numbers = m.group(0).removeprefix("Now: ") if m else ""
            current.heard = [_cut(x.strip().removeprefix("NEW").strip(), 300)
                             for x in str(row.get("brief", "")).splitlines()
                             if x.strip().startswith("NEW ")]
            turns.append(current)
        elif kind == "llm" and current is not None:
            if row.get("text"):
                current.text = (current.text + " " + str(row["text"])).strip()
            for call in row.get("tool_calls") or []:
                args = json.dumps(call.get("arguments") or {}, ensure_ascii=False)
                current.calls.append(f"{call.get('name')}({_cut(args, ARGS_CUT)})")
        elif kind == "actions" and current is not None:
            for result in row.get("results") or []:
                why = _failed(result)
                if why:
                    current.failures.append(why)
    return turns


def _timeline(log: Path | None) -> list[str]:
    if log is None or not log.exists():
        return []
    # "keep-awake: held" also contains "wake:": a turn line has the date before it.
    keep = re.compile(r"\d{4}-\d\d-\d\d\s+wake:|STOP|WARNING|capitulat|restart|war declared|"
                      r"at war|briefing written|path chosen|chat:", re.I)
    out = []
    for line in log.read_text(encoding="utf-8", errors="replace").splitlines():
        if keep.search(line):
            out.append(_cut(re.sub(r"^\[[^\]]+\]\s*", "", line), 240))
    return out


def _render_turn(i: int, t: Turn) -> str:
    lines = [f"### Turn {i} - {t.date} (woken: {t.wake or '?'})"]
    if t.numbers:
        lines.append(f"Numbers: {t.numbers}")
    for heard in t.heard:
        lines.append(f"Heard (new in the brief): {heard}")
    if t.text:
        lines.append(f"Said: {_cut(t.text, TEXT_CUT)}")
    if t.calls:
        lines.append("Calls: " + "; ".join(t.calls))
    for f in t.failures:
        lines.append(f"FAILED {f}")
    return "\n".join(lines)


def build_digest(run_dir: Path, budget: int = DEFAULT_BUDGET) -> str:
    run_dir = Path(run_dir)
    transcript = run_dir / "transcript.jsonl"
    if not transcript.exists():
        raise FileNotFoundError(f"{transcript} does not exist: review-run needs a campaign run "
                                "directory with a transcript")
    turns = read_turns(transcript)
    timeline = _timeline(run_dir / "campaign.log")
    failures = [(i, t.date, f) for i, t in enumerate(turns) for f in t.failures]
    head = [f"# Digest of {run_dir.name}",
            f"{len(turns)} turns, {sum(len(t.calls) for t in turns)} calls, "
            f"{len(failures)} refused or failed.", ""]
    fail_block = ["## Refused or failed calls (all)"] + (
        [f"- turn {i} ({d}): {f}" for i, d, f in failures] or ["- none"]) + [""]
    numbers = ["## Numbers per turn"] + [f"- {t.date}: {t.numbers}" for t in turns if t.numbers]
    numbers.append("")
    time_block = ["## Timeline (campaign.log)"] + [f"- {x}" for x in timeline] + [""]
    fixed = "\n".join(head + fail_block)
    # The timeline and the numbers can be long too: thin them evenly to a share of the budget.
    for block, share in ((time_block, 0.25), (numbers, 0.15)):
        body = block[1:-1]
        while body and len("\n".join(body)) > budget * share:
            body = body[::2]
        block[1:-1] = body
    fixed += "\n" + "\n".join(time_block) + "\n" + "\n".join(numbers)
    rendered = [_render_turn(i, t) for i, t in enumerate(turns)]
    room = budget - len(fixed) - 200
    must = {0, len(turns) - 1} | {i for i, t in enumerate(turns) if t.failures or t.heard}
    chosen = list(range(len(turns)))
    step = 1
    while chosen and sum(len(rendered[i]) + 1 for i in chosen) > room:
        step += 1
        chosen = sorted({i for i in range(len(turns)) if i % step == 0} | must)
        if step > len(turns):
            chosen = sorted(must)
            break
    note = ("" if len(chosen) == len(turns) else
            f"(sampled: {len(chosen)} of {len(turns)} turns; every turn with a failure kept)")
    body = "\n\n".join(rendered[i] for i in chosen)
    text = fixed + "\n## Turns " + note + "\n\n" + body + "\n"
    return text[:budget] if len(text) > budget else text


def review(client, digest: str, max_tokens: int = 6000) -> str:
    from .agent.llm.base import Msg

    with client.prose(web=False):
        response = client.complete(REVIEW_SYSTEM, [Msg(role="user", text=digest)], tools=None,
                                   max_tokens=max_tokens)
    text = (getattr(response, "text", "") or "").strip()
    if not text:
        raise RuntimeError("the review model returned nothing")
    return text


def review_run(run_dir: Path, client=None, *, digest_only: bool = False,
               budget: int = DEFAULT_BUDGET) -> list[Path]:
    """Write ``review-digest.md`` and, unless ``digest_only``, ``review.md``. Returns the paths."""
    run_dir = Path(run_dir)
    digest = build_digest(run_dir, budget)
    digest_path = run_dir / "review-digest.md"
    digest_path.write_text(digest, encoding="utf-8")
    if digest_only:
        return [digest_path]
    if client is None:
        raise ValueError("no review model: give a client, or use digest_only")
    out = run_dir / "review.md"
    out.write_text(review(client, digest) + "\n", encoding="utf-8")
    return [digest_path, out]
