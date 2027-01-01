"""``hoi4-harness team``: what can be handed to a model, who runs what in a session, taking an area
back or giving one while the game runs, and the story of one order. Read only, but for the chat
line that ``--take`` and ``--give`` write, which the responder reads like one typed in the chat."""

from __future__ import annotations

import json
import sys
from pathlib import Path

from . import seat
from .ledger import Ledger
from .roster import HEAD, PERSON
from .state import FILE, JOURNAL, date_text


def add_parser(sub) -> None:
    p = sub.add_parser("team", help="models that run a country together, or parts of your own: what "
                                    "can be handed over, who runs what, take an area back")
    p.add_argument("--areas", action="store_true", help="every part of a country and whether a model "
                                                        "can run it for you in this game")
    p.add_argument("--no-command-dll", dest="no_command_dll", action="store_true",
                   help="with --areas: as in a game without the command DLL")
    p.add_argument("--control", default=None, help="with --areas: play-ai's --control")
    p.add_argument("--run", metavar="FOLDER", help="the session's folder (default: the newest)")
    p.add_argument("--tag", help="the country (default: yours)")
    p.add_argument("--take", metavar="AREA", help="you run it again from now on: air, navy, all, ...")
    p.add_argument("--give", metavar="AREA", help="a model runs it from now on")
    p.add_argument("--trace", metavar="ORDER", help="everything noted about one order (o12)")


def newest_session(root: Path | None = None) -> Path | None:
    from .. import play_session

    root = Path(root) if root else play_session.default_runs_root()
    found = sorted(root.glob("play-*/session.json"), key=lambda p: p.stat().st_mtime)
    return found[-1].parent if found else None


def _read(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def status(run: Path) -> list[str]:
    """Who runs what, from the notes on disk."""
    data = _read(run / FILE)
    if not data:
        return [f"No team has run in {run}."]
    out = [f"{data.get('tag', run.name.upper())}, {date_text(data.get('hour'))}"]
    owners: dict[str, list[str]] = {}
    for area, row in (data.get("areas") or {}).items():
        owners.setdefault(row.get("acting") or row.get("owner"), []).append(area)
    for who, mine in owners.items():
        goal = (data.get("goals") or {}).get(who)
        goal = goal[-1] if isinstance(goal, list) and goal else goal
        out.append(f"  {'you' if who == PERSON else who}: {', '.join(mine)}"
                   + (f" (goal: {goal['text'][:160]})" if isinstance(goal, dict) else ""))
    open_ = [r for r in Ledger(run).rows() if r["state"] in ("posting", "queued", "unknown")]
    out += [f"  {r['id']} {(r.get('order') or {}).get('name')}: {r['state']}" for r in open_[-10:]]
    return out


def trace(run: Path, ident: str) -> list[str]:
    rows = Ledger(run).story(ident)
    if not rows:
        return [f"There is no order {ident} in {run}."]
    first = {k: v for row in rows for k, v in row.items()}
    order = first.get("order") or {}
    out = [f"{ident}: {order.get('name')} {json.dumps(order.get('arguments') or {})}",
           f"  by {first.get('member')}, turn {first.get('turn') or 'none'}, rule "
           f"{first.get('rule') or 'none'}, goal {first.get('goal') or 'none'}, cost "
           f"{first.get('cost') or 'nothing known'}"]
    out += [f"  {row.get('state')}" + (f": {row['why']}" if row.get("why") else "") for row in rows]
    try:
        lines = (run / JOURNAL).read_text(encoding="utf-8").splitlines()
    except OSError:
        lines = []
    for line in lines:
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if first.get("turn") and row.get("turn") == first["turn"] and row.get("what") == "refused":
            name = (row.get("order") or {}).get("name")
            out.append(f"  the same turn was refused {name}: {row.get('why')}")
    return out


def run(args) -> int:
    if args.areas:
        from .. import control_profile as CP

        profile = seat.profile_for(CP.resolve(args.control, None, None, None))
        for area in seat.areas(profile, not args.no_command_dll):
            print(("  yes  " if area.ok else "  no   ") + area.words())
        return 0
    folder = Path(args.run) if args.run else newest_session()
    if folder is None or not (folder / "session.json").is_file():
        print("team: no session was found (--run FOLDER names one)", file=sys.stderr)
        return 1
    session = _read(folder / "session.json")
    me = str(session.get("me") or "").upper()
    tag = (args.tag or (me if session.get("delegate") else "")
           or next(iter(session.get("teams") or {}), "")).upper()
    if not tag:
        print("team: nobody runs a country together in this session", file=sys.stderr)
        return 1
    if args.take or args.give:
        if tag != me or not session.get("delegate"):
            print("team: only parts of your own country can be taken or given", file=sys.stderr)
            return 1
        from ..chat import ChatLog, staff_id

        words = f"take back {args.take}" if args.take else f"give {args.give}"
        ChatLog(folder / "chat.jsonl").post("person", staff_id(tag, HEAD), words)
        print(f"Said to your chief of staff: {words}. The answer comes in the chat.")
        return 0
    for line in (trace(folder / tag.lower(), args.trace) if args.trace else status(folder / tag.lower())):
        print(line)
    return 0
