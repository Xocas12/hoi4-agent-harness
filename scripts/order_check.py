"""What a save shows of one country's direct orders: the proof the live checks of special projects
(#1020), requests (#1028, #1042) and research (#1089) are read from. Reads the file only.

    python scripts/order_check.py <save.hoi4> --tag ITA --with SWE,HUN [--project sp_land_...]

Run it on a save from before the orders and on one from after: the lines that changed are the
effect. The orders are given through a responder's order file (responder.ORDER_PROBE_FILE).
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

#: Relations between two countries that a request makes, besides the access rights.
PACTS = ("non_aggression_pact",)


def projects(text: str, tag: str, also: str | None = None) -> dict:
    """``tag``'s facilities, its breakthrough points, and the progress of every project under way
    (and of ``also``)."""
    from hoi4_harness import industry_save as save
    from hoi4_harness import projectcmd
    from hoi4_harness.deskcmd import _country

    state = projectcmd.project_state(text, tag)
    if state is None:
        return {}
    own = _country(text, tag)
    span = save.find(text, "program_status", 2, *own)
    node = save.parse(text, span[0] + 1, span[1])
    pool = dict(save.get(save.get(node, "project_pool"), "project") or [])
    shown = sorted({p.project for p in state.programs if p.project} | ({also} if also else set()))
    progress = {}
    for name in shown:
        body = pool.get(name)
        if not isinstance(body, list):
            progress[name] = "not in the pool"
            continue
        now = save.get(save.get(body, "progress"), "prototype_state") or []
        progress[name] = {"start": save.get(body, "start"), "completed": save.get(body, "completed"),
                          **{k: save.num(save.get(now, k))
                             for k in ("project_progress", "iterations", "phase_progress")}}
    return {
        "facilities": [{"program": p.handle.id, "province": p.province, "building": p.building,
                        "project": p.project, "lead": p.lead.id if p.lead else None}
                       for p in state.programs],
        "points": {k.removeprefix("specialization_"): round(save.num(v) / 10000, 4)
                   for k, v in save.get(node, "breakthrough") or []},
        "progress": progress}


def relations(text: str, tag: str, others) -> dict:
    """``{other: what a request between it and tag made, or is waiting}``."""
    from hoi4_harness import diplomacy_claims
    from hoi4_harness import industry_save as save
    from hoi4_harness.deskcmd import _country

    d = diplomacy_claims.parse(text)

    def pacts(first: str, second: str) -> list[str]:
        own = _country(text, first)
        span = save.find(text, "diplomacy", 2, *own) if own else None
        if span is None:
            return []
        active = save.get(save.parse(text, span[0] + 1, span[1]), "active_relations") or []
        return [k for k in PACTS if isinstance(save.get(save.get(active, second), k), list)]

    out = {}
    for other in others:
        pair = {tag, other}
        out[other] = {
            "pacts": sorted({*pacts(tag, other), *pacts(other, tag)}),
            "access": [f"{a.kind}: {a.first} in {a.second} since {a.since}" for a in d.access
                       if {a.first, a.second} == pair],
            "waiting": [f"{r.action}: {r.actor} to {r.recipient}, {r.date}" for r in d.requests
                        if {r.actor, r.recipient} == pair]}
    return out


def research(text: str, tag: str) -> list:
    from hoi4_harness import savescan, tech_view
    from hoi4_harness.deskcmd import _country

    return tech_view.slots(savescan.SaveScan(text).country(tag, "technology") or {}, text,
                           _country(text, tag))


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("save", type=Path)
    ap.add_argument("--tag", required=True)
    ap.add_argument("--with", dest="others", default="", help="countries, comma separated")
    ap.add_argument("--project", help="a project to show even when it is not under way")
    a = ap.parse_args(argv)
    from hoi4_harness import tech_view

    text = a.save.read_text(encoding="utf-8", errors="replace")
    tag = a.tag.upper()
    others = [t.strip().upper() for t in a.others.split(",") if t.strip()]
    print(json.dumps({"save": a.save.name, "date": tech_view.save_date(text), "tag": tag,
                      "projects": projects(text, tag, a.project), "research": research(text, tag),
                      "relations": relations(text, tag, others)}, indent=1, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
