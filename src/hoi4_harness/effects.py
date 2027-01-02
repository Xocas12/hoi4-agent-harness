"""Grade a run by what its orders changed, not by whether they were accepted (#1283).

Joins each country's ``deliver.jsonl`` with the run's saves. Every accepted
order ends as effect seen, effect not seen, or can't be judged with a reason;
the last is never counted as a pass.

A save holds no entries from ``common/ai_strategy``, so a directive carried by a
country flag is graded in two parts. Could it work: does the installed mod have
a block reading that flag which allows the country (if not, it certainly did
nothing). Did it change the game: a save cannot show that, so it stays unjudged.
"""

from __future__ import annotations

import argparse
import bisect
import gzip
import json
import re
from collections import Counter
from datetime import datetime
from pathlib import Path

from hoi4_harness import effects_state, mod_coverage
from hoi4_harness.game_calendar import day_number as day
from hoi4_harness.game_calendar import from_number
from hoi4_harness.live_queue import supersede_key
from hoi4_harness.steering import flag as steer_flag
from hoi4_harness.steering import normalise, research_flag

SEEN, NOT_SEEN, UNJUDGED = "seen", "not seen", "can't be judged"
MIN_ORDERS = 3
_SENT = ("live", "plan", "command")
_ACT = re.compile(r"LLMB\|v5\|act\|tag=(\w+)\|item=([^|]+)(?:\|target=[^|]+)?\|ok=0\|fail=")


def _section(country: str, name: str) -> str:
    start = country.find(f"\n\t\t{name}={{")
    if start < 0:
        return ""
    end = country.find("\n\t\t}", start + 1)
    return country[start : end if end >= 0 else len(country)]


def parse_country(text: str) -> dict:
    orgs: set[tuple[str, str]] = set()
    mio = re.search(r"\n(\t+)industrial_organisations=\{", text)
    if mio:  # nested in another block: find its own indentation
        tabs = mio.group(1)
        end = text.find(f"\n{tabs}}}", mio.end())
        body = text[mio.end() : end]
        heads = list(re.finditer(rf"\n{tabs}\t(\w+)=\{{", body))
        for head, nxt in zip(heads, heads[1:] + [None], strict=False):
            org = body[head.end() : nxt.start() if nxt else len(body)]
            for unlocked in re.finditer(r'unlocked=\{\s*trait="?(\w+)', org):
                orgs.add((head.group(1), unlocked.group(1)))
    focus = _section(text, "focus")
    ideas: set[str] = set()
    for block in re.finditer(r"\n\t+ideas=\{\s*\n([^{}]*)\}", text):
        ideas.update(block.group(1).split())
    return {
        "flags": set(re.findall(r"^\t\t\t(llmb_\w+)=", _section(text, "flags"), re.M)),
        "focuses": set(re.findall(r'(?:completed|current|focus)="?(\w+)', focus)),
        "ideas": ideas,
        "mio": orgs,
    }


def parse_save(path: str | Path, tags: list[str]) -> dict:
    """The date and, for the LLM countries, what orders can change."""
    from hoi4_harness.shared_read import read_shared

    raw = read_shared(Path(path))                # a save: never in the game's way (#1554)
    if Path(path).suffix == ".gz":
        raw = gzip.decompress(raw)
    text = raw.decode("utf-8", "replace").replace("\r\n", "\n")
    if not text.startswith("HOI4txt"):
        raise ValueError(f"{path}: not a text save")
    when = re.search(r'^date="?(\d+\.\d+\.\d+)', text[:4000], re.M)
    at = text.index("\ncountries={")
    heads = list(re.finditer(r"\n\t([A-Z0-9]{3})=\{", text[at:]))
    countries = {}
    for head, nxt in zip(heads, heads[1:] + [None], strict=False):
        tag = head.group(1)
        if tag in tags and tag not in countries:
            end = at + nxt.start() if nxt else len(text)
            countries[tag] = parse_country(text[at + head.start() : end])
    for tag, state in effects_state.read(text, list(countries)).items():
        countries[tag].update(state)
    return {"date": day(when.group(1)), "name": Path(path).name, "countries": countries}


def clock(run: Path) -> tuple[list[float], list[int]]:
    """Wall time -> game date, from the run's own samples."""
    points = []
    for name in ("rate.jsonl", "watch.jsonl"):
        for row in _rows(run / name):
            when, wall = row.get("date"), row.get("ts") or row.get("wall")
            if when and wall:
                points.append((float(wall), day(str(when))))
    points.sort()
    return [p[0] for p in points], [p[1] for p in points]


def _rows(path: Path):
    if not path.exists():
        return
    with path.open(encoding="utf-8", errors="replace") as handle:
        for line in handle:
            try:
                yield json.loads(line)
            except ValueError:
                continue


def refusals(run: Path) -> set[tuple[str, str]]:
    """``(tag, item)`` whose refusal the game logged with the failed condition (#1296)."""
    found = set()
    for log in run.glob("game*.log"):
        with log.open(encoding="utf-8", errors="replace") as handle:
            for line in handle:
                if "|act|" in line and (m := _ACT.search(line)):
                    found.add((m.group(1), m.group(2)))
    return found


def orders_of(path: Path, times: tuple[list[float], list[int]]) -> list[dict]:
    out = []
    walls, dates = times
    refused: Counter = Counter()
    for row in _rows(path):
        order = row.get("order") or {}
        if row.get("channel") == "dequeued" and (not row.get("ok") or row.get("why")):
            refused[order.get("name")] += 1
        if row.get("channel") not in _SENT or not order.get("name"):
            continue
        ts = row.get("ts")
        if isinstance(ts, str):
            ts = datetime.fromisoformat(ts).timestamp()
        index = bisect.bisect_right(walls, ts or 0) - 1
        out.append(
            {
                "name": order["name"],
                "args": order.get("arguments") or {},
                "date": dates[index] if index >= 0 else (dates[0] if dates else None),
                # a "plan" row is the fallback: the game did not take it live
                "accepted": row["channel"] != "plan" and bool(row.get("ok")),
                "named": row["channel"] == "plan" and "the game refused" in str(row.get("why")),
            }
        )
    for entry in out:
        entry["refused"] = refused.pop(entry["name"], 0)  # counted once, on the first row
    return out


def flag_of(name: str, args: dict) -> str | None:
    """The country flag an order works through, if it works through one."""
    if name == "set_ai_directive" and args.get("directive"):
        return "_".join(str(x) for x in ("llmb", args["directive"], args.get("target")) if x)
    if name == "set_ai_posture" and args.get("posture") not in (None, "balanced"):
        where = args.get("theater") or args.get("target")
        return f"llmb_posture_{args['posture']}_{where}" if where else None
    if name == "steer_research" and args.get("technology"):
        return None if args.get("level") == "clear" else research_flag(args["technology"])
    if name.startswith("steer_") and args.get("level") not in (None, "clear"):
        area, kind = name[6:], args.get("kind")
        ident = normalise(area, kind, args.get("id")) or args.get("id")
        return steer_flag(area, kind, ident, args["level"])
    return None


def judge(order: dict, later_orders: list[dict], saves: list[dict], tag: str, flags: dict):
    """(verdict, reason) for one accepted order."""
    name, args, when = order["name"], order["args"], order["date"]
    after = [s for s in saves if tag in s["countries"] and (when is None or s["date"] > when)]
    flag = flag_of(name, args)
    if flag and flag in flags:
        allowed = flags[flag]
        if allowed is not None and tag not in allowed:
            return NOT_SEEN, "the installed file does not allow this country (certain)"
        if not after:
            return UNJUDGED, "could work: the file allows it; no save after the order"
        set_ = any(flag in s["countries"][tag]["flags"] for s in after)
        return UNJUDGED, (
            "could work: the file allows it"
            + (" and the flag is in a save" if set_ else "; no save holds the flag")
            + "; a save holds no ai_strategy entries, so its effect cannot be read"
        )
    if not after:
        return UNJUDGED, "no save after the order"
    if name in effects_state.WINDOW and when:
        key = supersede_key({"name": name, "arguments": args})
        replaced = next((o["date"] for o in later_orders if o["date"] and supersede_key(
            {"name": o["name"], "arguments": o["args"]}) == key), None)
        if replaced and replaced <= after[0]["date"]:
            return UNJUDGED, "a later order replaced it before the next save"
        found, why = effects_state.judge(
            name, args, after[0]["countries"][tag], after[0]["date"] - when)
        return (UNJUDGED if found is None else SEEN if found else NOT_SEEN), why
    if name == "pick_focus":
        focus = args.get("focus") or args.get("id")
        if not focus:
            return UNJUDGED, "the order picks no focus (wait)"
        if any(focus in s["countries"][tag]["focuses"] for s in after):
            return SEEN, ""
        switched = any(
            o["name"] == "pick_focus"
            and (o["args"].get("focus") or o["args"].get("id"))
            and o["date"]
            and when
            and o["date"] - when < 70
            for o in later_orders
        )
        if not switched and when and any(s["date"] - when >= 140 for s in after):
            return NOT_SEEN, ""
        return UNJUDGED, "another focus was picked first, or no save late enough"
    if name == "unlock_mio_trait":
        # A preference the MIO's AI spends its next points on, not an immediate unlock.
        key = (args.get("mio"), args.get("trait"))
        held = [sum(m == key[0] for m, _ in s["countries"][tag]["mio"]) for s in after]
        if any(key in s["countries"][tag]["mio"] for s in after):
            return SEEN, ""
        if held[-1] - held[0] >= MIN_ORDERS:
            return NOT_SEEN, "the MIO spent points on other traits since (conditions unmet?)"
        return UNJUDGED, "the MIO has not shown a free point since; or the trait's conditions are unmet"
    if name == "change_law":
        law = args.get("law") or args.get("idea") or args.get("id")
        nxt = next((o["date"] for o in later_orders if o["name"] == name and o["date"]), None)
        window = [s for s in after if nxt is None or s["date"] <= nxt]
        if not law or not window:
            return UNJUDGED, "no save before the next law change"
        return (SEEN if any(law in s["countries"][tag]["ideas"] for s in window) else NOT_SEEN), ""
    if name == "hire_advisor":
        ident = args.get("advisor") or args.get("id") or args.get("idea")
        if any(ident in s["countries"][tag]["ideas"] for s in after):
            return SEEN, ""
        return UNJUDGED, "the save names advisors by idea token, not by the order's id"
    if flag:
        return UNJUDGED, "no ai_strategy block in the recorded mod reads this flag"
    return UNJUDGED, "nothing in a save is known to show this order's effect"


def ledger(sessions: Path, ais: list[str], run: Path, saves: list[dict], flags: dict) -> dict:
    times = clock(run)
    book: dict[tuple[str, str], Counter] = {}
    named = refusals(run)
    for tag in ais:
        orders = orders_of(sessions / tag.lower() / "deliver.jsonl", times)
        for index, order in enumerate(orders):
            row = book.setdefault((tag, order["name"]), Counter())
            row["sent"] += 1
            row["refused"] += order.get("refused", 0)
            if not order["accepted"]:
                item = order["args"].get("item") or order["args"].get("decision_id")
                row["named"] += bool(order.get("named") or (tag, item) in named)
                continue
            row["accepted"] += 1
            verdict, reason = judge(order, orders[index + 1 :], saves, tag, flags)
            row[verdict] += 1
            if reason:
                row["why:" + reason] += 1
    return book


def designs_section(sessions: Path, ais: list[str], run: Path, saves: list[dict]) -> str:
    """One row per accepted production_target: whether the country owned a design for it then."""
    times = clock(run)
    rows = []
    for tag in ais:
        for order in orders_of(sessions / tag.lower() / "deliver.jsonl", times):
            args = order["args"]
            if order["name"] != "production_target" or not order["accepted"] or args.get("clear") \
                    or not order["date"]:
                continue
            family = str(args.get("equipment", ""))
            owned = effects_state.design_owned(family, order["date"], saves, tag)
            rows.append(f"- {from_number(order['date'])} {tag} {family} {args.get('factories')}: "
                        f"own design {owned}")
    if not rows:
        return ""
    return "\n".join(["", "### Production targets: a design of its own at the order", "", *rows]) + "\n"


def red_flags(book: dict) -> list[str]:
    out = []
    for (tag, kind), row in sorted(book.items()):
        could = sum(n for k, n in row.items() if k.startswith("why:could work"))
        if row[NOT_SEEN] >= MIN_ORDERS and not row[SEEN] and not could:
            out.append(f"NO EFFECT: {tag} {kind}: {row[NOT_SEEN]} accepted orders, none did anything")
        unexplained = row["sent"] - row["named"]
        if unexplained >= MIN_ORDERS and not row["accepted"]:
            out.append(f"NEVER POSTED: {tag} {kind}: {unexplained} orders not taken, no condition named")
    for kind in sorted({k for _, k in book}):
        rows = {t: r for (t, k), r in book.items() if k == kind}
        works = [
            t
            for t, r in sorted(rows.items())
            if r[SEEN] or any(k.startswith("why:could work") for k in r)
        ]
        dead = [t for t, r in sorted(rows.items()) if r[NOT_SEEN] and t not in works]
        if works and dead:
            out.append(f"ONE COUNTRY ONLY: {kind} works for {', '.join(works)} "
                       f"and not for {', '.join(dead)}")
    return out


def render(book: dict, flags: list[str], notes: list[str]) -> str:
    out = ["## Effects of accepted orders", ""] + notes + [""]
    out += [f"- {line}" for line in flags] or ["No red flags."]
    out += [
        "",
        "| country | order | sent | posted (DLL ack) | refused | refused, condition named "
        "| effect seen | not seen | can't judge |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    reasons = []
    for (tag, kind), row in sorted(book.items()):
        out.append(
            f"| {tag} | {kind} | {row['sent']} | {row['accepted']} | {row['refused']} "
            f"| {row['named']} | {row[SEEN]} "
            f"| {row[NOT_SEEN]} | {row[UNJUDGED]} |"
        )
        reasons += [
            f"- {tag} {kind}: {n} {key[4:]}" for key, n in row.items() if key.startswith("why:")
        ]
    return "\n".join(out + ["", "### Why not judged or not seen", ""] + reasons) + "\n"


def grade(run: str | Path, save_paths: list[Path], mod_dir: str | Path | None = None):
    """(report text, red flags) for one finished run folder."""
    run = Path(run)
    found = sorted((run / "session").glob("*/session.json"))
    if not found:
        raise FileNotFoundError(f"{run}: no session/*/session.json")
    sessions = found[-1].parent
    ais = [str(a).upper() for a in json.loads(found[-1].read_text(encoding="utf-8"))["ais"]]
    notes = []
    check = sessions / mod_coverage.CHECK_FILE
    if mod_dir:
        record = mod_coverage.scan(mod_dir)
        notes.append(f"Mod graded against: {mod_dir} (given, not recorded at launch).")
    elif check.exists():
        record = json.loads(check.read_text(encoding="utf-8"))
        notes.append("Mod graded against the run's own record from launch.")
    else:
        record = {"files": {}, "flags": {}}
        notes.append("No record of the run's mod: flag directives cannot be judged.")
    saves = [parse_save(p, ais) for p in save_paths]  # one at a time
    saves.sort(key=lambda s: s["date"])
    notes.append(f"Saves read: {len(saves)} ({', '.join(from_number(s['date']) for s in saves)}).")
    book = ledger(sessions, ais, run, saves, record["flags"])
    flags = mod_coverage.lines(record, ais) + red_flags(book)
    return render(book, flags, notes) + designs_section(sessions, ais, run, saves), flags


def saves_in(run: Path, extra: str | None) -> list[Path]:
    folders = [Path(extra)] if extra else [run, run / "saves"]
    return sorted(p for f in folders if f.is_dir() for p in f.glob("*.hoi4*")
                  if p.suffix in (".hoi4", ".gz"))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="effects", description=__doc__.splitlines()[0])
    parser.add_argument("run")
    parser.add_argument("--saves")
    parser.add_argument("--mod-dir")
    parser.add_argument("--out")
    args = parser.parse_args(argv)
    saves = saves_in(Path(args.run), args.saves)
    text, flags = grade(args.run, saves, args.mod_dir)
    if args.out:
        Path(args.out).write_text(text, encoding="utf-8")
    print(text)
    return 1 if flags else 0


if __name__ == "__main__":
    raise SystemExit(main())
