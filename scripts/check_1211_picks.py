"""Live check for #1211 (pick lines only on change, full sets) and #1152 (no foreign advisor).

Reads only: the game's game.log and error.log, one save, and the run's session folder. Starts,
stops and clicks nothing. Prints one line per check, each ending PASS, FAIL, NOT SEEN or (check 2,
#1238's four names only) KNOWN MISMATCH, and exits 1 when any line is FAIL.

    PYTHONPATH=src python scripts/check_1211_picks.py --logs <user>/logs \
        --save "<user>/save games/autosave.hoi4" --session <run>/session/play-... GER ENG ...

1  full sets: at least one full=1 end line per tag, and one per picks_full_asked mark in the
   tag's timeline.jsonl; FAIL otherwise.
2  the reader's picture (game.log replayed through picks.Probe, the responder's own reader) at the
   save's date: held laws, spirits and offices = the save's politics.ideas among the rows the
   probe has; held advisors in the six hire slots and the count per slot = the save's
   appointed_advisors among the probe's rows; FAIL on any difference. The four faction
   intelligence advisors of #1238, read as hired by a probe from before its fix, print KNOWN
   MISMATCH instead (only those four names; never PASS).
3  hires: each advisor change line with s=2 (taken) and how the slot's held count moved.
4  volume: pick + pickend lines per game day (V1-B: 565) and error.log lines naming has_idea or
   "not a valid Idea" (V1-B: about 11,245); FAIL when either is not below a tenth of V1-B's.
5  wakes: every advisor a chat wake said it can take is a character of that country in the save;
   FAIL on any other country's character.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from hoi4_harness import hooks, picks  # noqa: E402
from hoi4_harness import savescan as S  # noqa: E402

LINE = re.compile(r"^\[[^\]]*\]\[(\d+)\.(\d+)\.(\d+)\.\d+\](?:\[[^\]]*\])?: LLMB\|v5\|(pick|pickend)\|(.*)$")
WAKE = re.compile(r"you can (?:now )?take(?: something new)?[^:]*: ([^\"]*)")


def read_log(path: Path, tags: set[str]):
    """Yield (date, kind, row) for the tags' pick and pickend lines."""
    with path.open("r", encoding="utf-8", errors="replace") as handle:
        for raw in handle:
            if "LLMB|v5|pick" not in raw:
                continue
            m = LINE.match(raw.rstrip("\n"))
            if not m:
                continue
            row = dict(f.split("=", 1) for f in m.group(5).split("|") if "=" in f)
            if row.get("tag", "").upper() not in tags:
                continue
            row["_line"] = m.group(4)
            row["_date"] = f"{m.group(1)}.{m.group(2)}.{m.group(3)}"
            yield (int(m.group(1)), int(m.group(2)), int(m.group(3))), m.group(4), row


#: #1238: V1-B's faction intelligence advisors (spymaster, cryptology, operations): they keep their
#: idea, so a probe from before #1238 reads them as hired, but they hold no seat in their slot. A
#: run on such a probe prints these four as KNOWN MISMATCH (never PASS); any other name fails.
KNOWN_1238 = {"eng_alan_turing", "eng_stewart_menzies", "GER_reinhard_heydrich", "GER_wilhelm_canaris"}
HIRE_SLOTS = {"political_advisor", "theorist", "army_chief", "navy_chief", "air_chief", "high_command"}


def owners(scan, slot_of: dict) -> dict[str, str]:
    """Advisor idea token (and character token) -> the character's country, from the save; fills
    ``slot_of`` (idea token -> the role's slot)."""
    chars, out = scan.characters(), {}
    for ident in list(getattr(chars, "_ids", [])):
        char = chars.get(ident) or {}
        for role in S.items((char.get("advisors") or {}).get("advisor")):
            if isinstance(role, dict) and role.get("idea_token"):
                out[str(role["idea_token"])] = str(char.get("country", ""))
                slot_of.setdefault(str(role["idea_token"]), str(role.get("slot", "")))
        if char.get("token"):
            out.setdefault(str(char["token"]), str(char.get("country", "")))
    return out


def intel_slots(text: str) -> dict[str, list[str]]:
    """The faction intelligence slots' holders by owner: ``upgrades.slots`` entries of a faction,
    ``owner="GER" advisor=GER_wilhelm_canaris``."""
    out: dict[str, list[str]] = defaultdict(list)
    for m in re.finditer(r'owner="(\w+)"\s+advisor=(\w+)', text):
        out[m.group(1)].append(m.group(2))
    return dict(out)


def save_facts(scan, tag: str):
    politics = scan.country(tag, "politics") or {}
    ideas = {str(i) for i in S.items(politics.get("ideas")) if isinstance(i, str)}
    held: dict[str, str] = {}             # advisor idea token -> slot
    for entry in S.items((scan.country(tag, "characters") or {}).get("appointed_advisors")):
        if not isinstance(entry, dict):
            continue
        slot = str(entry.get("slot", ""))
        char = scan.characters().get(S.ident(entry.get("character"))) or {}
        role = next((r for r in S.items((char.get("advisors") or {}).get("advisor"))
                     if isinstance(r, dict) and str(r.get("slot")) == slot), {})
        held[str(role.get("idea_token") or char.get("token") or char.get("name") or "")] = slot
    return ideas, held


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="#1211/#1152 live check (read only)")
    ap.add_argument("--logs", type=Path, required=True, help="the user folder's logs/")
    ap.add_argument("--save", type=Path, help="a save of this run (2: the picture at its date)")
    ap.add_argument("--session", type=Path, help="the run's session folder (1: asks, 5: wakes)")
    ap.add_argument("tags", nargs="+")
    a = ap.parse_args(argv)
    tags = {t.upper() for t in a.tags}
    failed = False

    def say(n, tag, text, verdict):
        nonlocal failed
        failed |= verdict == "FAIL"
        print(f"{n} {tag:3} {text} {verdict}", flush=True)

    save_date, facts, owner, slot_of, intel = None, {}, {}, {}, {}
    if a.save:
        text = hooks.save_text(a.save)
        intel = intel_slots(text)
        m = re.search(r'date="?(\d+)\.(\d+)\.(\d+)', text[:400])
        save_date = tuple(int(x) for x in m.groups()) if m else None
        scan = S.SaveScan(text)
        owner = owners(scan, slot_of)
        for t in tags:
            facts[t] = save_facts(scan, t)
            slot_of.update(facts[t][1])     # the appointed slot wins

    probes = {t: picks.Probe(t) for t in tags}
    days, lines = set(), 0
    fulls: dict[str, list] = defaultdict(list)
    moves: dict[str, Counter] = {t: Counter() for t in tags}
    hires: dict[str, list] = defaultdict(list)
    rows_seen: dict[str, set] = defaultdict(set)
    pictures: dict[str, dict] = {}
    for date, kind, row in read_log(a.logs / "game.log", tags):
        tag = row["tag"].upper()
        lines += 1
        days.add(date)
        probe = probes[tag]
        if save_date and date > save_date and tag not in pictures:
            pictures[tag] = dict(probe.state)
        if kind == "pick":
            rows_seen[tag].add((row.get("k"), row.get("id")))
            if row.get("k") == "a" and row.get("s", "").startswith("2") and probe.full_runs:
                hires[tag].append((row["_date"], row.get("id")))
        before = dict(probe.state)
        if probe.feed(row) and kind == "pickend":
            if row.get("full", "1").startswith("1"):
                fulls[tag].append(row["_date"])
            for key in set(before) | set(probe.state):
                was, now = before.get(key) == 2, probe.state.get(key) == 2
                if key[0] == "a" and was != now:
                    moves[tag][slot_of.get(key[1], "?")] += 1 if now else -1
    for t in tags:
        pictures.setdefault(t, dict(probes[t].state))

    # 1: full sets, one per ask (the first run's own full set is extra)
    asks: Counter = Counter()
    if a.session:
        for f in a.session.rglob("timeline.jsonl"):
            for raw in f.read_text(encoding="utf-8", errors="replace").splitlines():
                if "picks_full_asked" not in raw:
                    continue
                try:
                    rec = json.loads(raw)
                except ValueError:
                    continue
                asks[str(rec.get("tag") or f.parent.name).upper()] += 1
    for t in sorted(tags):
        n_full = len(fulls[t])
        detail = (f"{asks[t]} asks, {n_full} full sets {fulls[t][:4]}, reader full runs "
                  f"{probes[t].full_runs}, rejected runs {probes[t].gaps}")
        say(1, t, detail, "PASS" if n_full > 0 and n_full >= asks[t] else "FAIL")

    # 2: the reader's picture at the save's date against the save
    for t in sorted(tags):
        if t not in facts:
            say(2, t, "no --save given", "NOT SEEN")
            continue
        ideas, held = facts[t]
        pic = pictures[t]
        probed = {i for k, i in rows_seen[t] if k in ("l", "s", "i")}
        r_ideas = {i for (k, i), s in pic.items() if k in ("l", "s", "i") and s == 2}
        s_ideas = ideas & probed
        # advisors in the hire slots the save lists (appointed_advisors), among the rows the probe
        # has: a row the probe left out (#851's "Left out") is not this check's
        adv_rows = {i for k, i in rows_seen[t] if k == "a"}
        r_adv = {i for (k, i), s in pic.items() if k == "a" and s == 2 and slot_of.get(i) in HIRE_SLOTS}
        held = {i: slot for i, slot in held.items() if i in adv_rows}
        per_r = Counter(slot_of.get(i, "?") for i in r_adv)
        per_s = Counter(held.values())
        text = (f"held laws/spirits/offices {len(r_ideas)} reader, {len(s_ideas)} save; advisors "
                f"{len(r_adv)} reader, {len(held)} save; per slot reader {dict(per_r)} save {dict(per_s)}")
        bad_i, bad_a = sorted(r_ideas ^ s_ideas), sorted(r_adv ^ set(held))
        # #1238: only these four names, only held by the reader and not appointed in the save
        known = [i for i in bad_a if i in KNOWN_1238 and i in r_adv and i not in held]
        bad_a = [i for i in bad_a if i not in known]
        for i in known:
            per_r[slot_of.get(i, "?")] -= 1
        per_r = +per_r
        if known:
            text += (f"; #1238 faction intelligence advisors the reader counts as hired: {known} "
                     f"(the save's faction slots: {intel.get(t, [])})")
        if bad_i or bad_a or per_r != per_s:
            say(2, t, f"{text}; differ: ideas {bad_i[:6]} advisors {bad_a[:6]}", "FAIL")
        else:
            say(2, t, text, "KNOWN MISMATCH" if known else "PASS")

    # 3: hires as change lines, and the slot count
    for t in sorted(tags):
        if hires[t]:
            say(3, t, f"advisor taken lines {hires[t][:5]}; slot count moves {dict(moves[t])}", "PASS")
        else:
            say(3, t, "no advisor taken in this run", "NOT SEEN")

    # 4: volume
    per_day = lines / max(len(days), 1)
    bad = 0
    err = a.logs / "error.log"
    if err.exists():
        with err.open("r", encoding="utf-8", errors="replace") as handle:
            bad = sum(1 for raw in handle if "has_idea" in raw or "not a valid Idea" in raw)
    say(4, "all", f"{lines} pick lines over {len(days)} game days, {per_day:.1f} a day (V1-B 565)",
        "PASS" if per_day < 56.5 else "FAIL")
    say(4, "all", f"{bad} error.log lines naming has_idea or 'not a valid Idea' (V1-B about 11,245)",
        "PASS" if bad < 1124 else "FAIL")

    # 5: wakes naming another country's character
    if not a.session:
        say(5, "all", "no --session given", "NOT SEEN")
        return 1 if failed else 0
    foreign, named = [], 0
    for f in a.session.rglob("*.jsonl"):
        for raw in f.read_text(encoding="utf-8", errors="replace").splitlines():
            if "take something new" not in raw and "can now take" not in raw:
                continue
            m = re.search(r'"tag": "(\w+)"', raw)
            tag = (m.group(1) if m else "").upper()
            if tag not in tags:
                continue
            for w in WAKE.finditer(raw):
                for ident in re.findall(r"advisor (\w+)", w.group(1)):
                    named += 1
                    if owner and owner.get(ident, tag) != tag:
                        foreign.append((tag, ident, owner.get(ident)))
    verdict = "FAIL" if foreign else ("PASS" if named and owner else "NOT SEEN")
    say(5, "all", f"{named} advisor wakes; other countries' characters {sorted(set(foreign))[:8]}", verdict)
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
