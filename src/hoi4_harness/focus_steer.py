"""The national focus path, chosen by the model and taken by the game's AI (docs/baked-plan.md).

No effect starts a focus, and the console's route for it is a click. The game's AI picks each
next focus by the ``ai_will_do`` weight of the ones it can take, so the mod overrides the
country's focus tree file with a copy where every focus's weight answers to a flag:

* a focus on the model's path, flag ``llmb_focus_<id>`` set: weight plus ``1000 + rank``, so it
  wins over anything else available, earlier focuses of the path first;
* any other focus while a path is set (``llmb_focus_plan``): weight times 0.05, so the AI only
  falls back to it when nothing on the path can be taken.

Without the flags the copy weighs exactly as the original, so the patch changes nothing until
a plan sets them. The copy is the playset's own file, so a mod's tree is kept as that mod has it.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

FLAG_PLAN = "llmb_focus_plan"
FLAG_PREFIX = "llmb_focus_"
WIN = 1000
FALLBACK_FACTOR = 0.05

_WORD = re.compile(r"[A-Za-z0-9_.\-:@]+")


def _skip(text: str, i: int) -> int:
    """Index past a comment or a quoted string at ``i`` (else ``i``)."""
    if text[i] == "#":
        end = text.find("\n", i)
        return len(text) if end == -1 else end
    if text[i] == '"':
        end = text.find('"', i + 1)
        return len(text) if end == -1 else end + 1
    return i


def _close(text: str, open_at: int) -> int:
    """The index of the brace that closes the one at ``open_at``."""
    depth, i = 0, open_at
    while i < len(text):
        j = _skip(text, i)
        if j != i:
            i = j
            continue
        if text[i] == "{":
            depth += 1
        elif text[i] == "}":
            depth -= 1
            if depth == 0:
                return i
        i += 1
    raise ValueError("unbalanced braces")


def _blocks(text: str, start: int, end: int, key: str) -> list[tuple[int, int]]:
    """``key = { ... }`` blocks directly inside ``text[start:end]``: (open brace, close brace)."""
    out, i, depth = [], start, 0
    while i < end:
        j = _skip(text, i)
        if j != i:
            i = j
            continue
        ch = text[i]
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
        elif depth == 0 and text.startswith(key, i) and (i == 0 or not _WORD.match(text[i - 1])):
            k = i + len(key)
            if k < end and _WORD.match(text[k]):
                i = k
                continue
            while k < end and text[k] in " \t\r\n":
                k += 1
            if k < end and text[k] == "=":
                k += 1
                while k < end and text[k] in " \t\r\n":
                    k += 1
                if k < end and text[k] == "{":
                    close = _close(text, k)
                    out.append((k, close))
                    i = close + 1
                    continue
        i += 1
    return out


def _value(text: str, start: int, end: int, key: str) -> str | None:
    match = re.compile(rf"(?<![A-Za-z0-9_]){key}\s*=\s*([A-Za-z0-9_.\-]+)")
    depth, i = 0, start
    while i < end:
        j = _skip(text, i)
        if j != i:
            i = j
            continue
        if text[i] == "{":
            depth += 1
        elif text[i] == "}":
            depth -= 1
        elif depth == 0:
            m = match.match(text, i)
            if m:
                return m.group(1)
        i += 1
    return None


def tree_ids(text: str) -> list[str]:
    return [v for a, b in _blocks(text, 0, len(text), "focus_tree")
            if (v := _value(text, a + 1, b, "id"))]


def patch(text: str, ranks: dict[str, int]) -> tuple[str, int]:
    """``text`` with every focus's ``ai_will_do`` answering to the plan's flags.

    ``ranks``: focus id -> its place in the model's path (0 first). Returns the patched text and
    the number of focuses patched."""
    inserts: list[tuple[int, str]] = []
    count = 0
    for tree_open, tree_close in _blocks(text, 0, len(text), "focus_tree"):
        for f_open, f_close in _blocks(text, tree_open + 1, tree_close, "focus"):
            focus = _value(text, f_open + 1, f_close, "id")
            if not focus:
                continue
            extra = (f" modifier = {{ factor = {FALLBACK_FACTOR} has_country_flag = {FLAG_PLAN} "
                     f"NOT = {{ has_country_flag = {FLAG_PREFIX}{focus} }} }}")
            if focus in ranks:
                extra += (f" modifier = {{ add = {WIN + 10 * (len(ranks) - ranks[focus])} "
                          f"has_country_flag = {FLAG_PREFIX}{focus} }}")
            will = _blocks(text, f_open + 1, f_close, "ai_will_do")
            if will:
                inserts.append((will[0][1], extra + " "))
            else:
                inserts.append((f_close, f"\tai_will_do = {{ base = 1{extra} }}\n\t"))
            count += 1
    out = text
    for at, piece in sorted(inserts, reverse=True):
        out = out[:at] + piece + out[at:]
    return out, count


def tree_files(index, tag: str) -> list[Path]:
    """The playset's focus files that hold ``tag``'s trees (last loaded wins, as in the game)."""
    wanted = {tree.id for tree in index.trees_for(tag)}
    by_name: dict[str, Path] = {}
    for path in index.playset.layered("common/national_focus"):
        by_name[path.name] = path
    from . import gencache

    out = []
    for path in by_name.values():
        try:
            # #823: every focus file of the playset is parsed for its tree ids at each compile
            ids = gencache.of_file("focus_tree_ids", path, lambda path=path: tree_ids(
                path.read_text(encoding="utf-8-sig", errors="replace")))
        except OSError:
            continue
        if wanted & set(ids):
            out.append(path)
    gencache.flush()
    return out


# --- the live path (parity 2b): the focus path as steer_patch wants -------------------------------
#
# steer_patch (docs/steer-patch.md) gates every focus on a country variable,
# ``llmb_w_focus_<row>`` (a focus without ``ai_will_do`` gets one that weighs the game's default,
# #451), and one live op (``steer_patch.want``) sets it. A
# ``set_focus_path`` order delivered live becomes a few wants: ``only`` for every focus of the
# path (x10000: above an older plan path's flags, +1000, which stay set in the game), ``forbid`` for
# the ones the model rejects (``avoid``), and ``clear`` for each focus the previous path wanted
# that the new one does not. The game's AI still picks only a focus a player could pick: the
# gates multiply the weight of a focus the game already offers (prerequisites, mutual exclusions
# and ``available`` are the game's own). Nothing goes through the console.

ORDER = "set_focus_path"
#: The step of the path's first focus, of the rest, and of a rejected focus.
#: The path's focuses all get ``only``: with ``much_more`` (x100) a later focus of a live path
#: lost to a focus of an older plan path, whose flags add 1000 after the x0.05 (review of #439).
STEP_FIRST, STEP_REST, STEP_AVOID = "only", "only", "forbid"
#: The live steer of each country, kept in the run folder so a restarted harness clears what an
#: earlier one asked for.
STATE_FILE = "focus_steer_{tag}.json"

_STATE: dict[str, dict] = {}


class PathError(ValueError):
    """The order names no path that can be taken (an unknown focus, a goal with no route)."""


def path_to(focuses: dict, goal: str, avoid=(), taken=()) -> list[str]:
    """The focuses to take, in order, to reach ``goal``: its prerequisites first (of each
    either-or group the first not in ``avoid`` and not closed by one already chosen or in
    ``taken``), then the goal. ``taken``: focuses already on the path (they meet a prerequisite
    and close what they exclude); not repeated in the result. ``focuses``: id ->
    identifiers.Focus (``index.focuses_for``)."""
    if goal not in focuses:
        raise PathError(f"there is no focus {goal!r} in this country's tree")
    avoid = set(avoid)
    out: list[str] = [f for f in taken if f in focuses]
    closed: set[str] = {x for f in out for x in (getattr(focuses[f], "exclusive", None) or [])}
    if goal in closed:
        raise PathError(f"{goal} is closed by a focus named before it (mutually exclusive)")

    def visit(fid: str, trail: tuple[str, ...]) -> None:
        if fid in out:
            return
        if fid in trail:
            raise PathError(f"the prerequisites of {fid} loop")
        focus = focuses[fid]
        for group in focus.prerequisites or []:
            if any(g in out for g in group):
                continue
            pick = next((g for g in group if g in focuses and g not in avoid and g not in closed),
                        None)
            if pick is None:
                raise PathError(f"{goal} cannot be reached: no prerequisite of {fid} among "
                                f"{', '.join(group)} is open")
            visit(pick, trail + (fid,))
        out.append(fid)
        closed.update(getattr(focus, "exclusive", None) or [])

    visit(goal, ())
    return out[len([f for f in taken if f in focuses]):]


def order_path(arguments: dict, focuses: dict | None) -> tuple[list[str], list[str]]:
    """``(path, avoid)`` of a ``set_focus_path`` order: ``focuses`` (ids in order), or ``goal`` (a
    focus id; the path is its prerequisites then the goal, :func:`path_to`), or both (the goal's
    path after the named focuses); ``avoid``: focuses the AI must not take. ``focuses``: the
    country's focuses (None: ids are not checked and a goal cannot be expanded)."""
    args = arguments or {}
    named = args.get("focuses") or []
    goal = args.get("goal")
    avoid = args.get("avoid") or []
    if not isinstance(named, list) or not isinstance(avoid, list):
        raise PathError(f"{ORDER} takes {{\"focuses\": [ids in order]}} and/or {{\"goal\": id}}, "
                        "with {\"avoid\": [ids]} optional")
    if not named and not goal and not avoid:
        raise PathError(f"{ORDER} takes {{\"focuses\": [focus ids, in order]}} or {{\"goal\": a focus id}}")
    for fid in [*named, *avoid, *([goal] if goal else [])]:
        if not isinstance(fid, str) or not _WORD.fullmatch(fid):
            raise PathError(f"{ORDER}: {fid!r} is not a focus id")
        if focuses is not None and fid not in focuses:
            raise PathError(f"{ORDER}: there is no focus {fid!r} in this country's tree")
    path = list(dict.fromkeys(named))
    if goal:
        if focuses is None:
            raise PathError(f"{ORDER}: a goal needs the country's focus tree, which was not read")
        for fid in path_to(focuses, goal, avoid, taken=path):
            if fid not in path:
                path.append(fid)
    clash = sorted(set(path) & set(avoid))
    if clash:
        raise PathError(f"{ORDER}: {', '.join(clash)} is both on the path and in avoid")
    return path, list(dict.fromkeys(avoid))


#: Why a focus of the country's tree has no row in the installed table. Since #451 every focus
#: is gated, one without ``ai_will_do`` too, so what is left is rare: a single-value
#: ``ai_will_do``, a focus file the reader refused, or a playset changed since the install.
NO_ROW = ("no row in the installed weight table: its ai_will_do is a single value, its file "
          "could not be read, or the playset changed since the launch")


def wants(path: list[str], avoid: list[str], rows: dict[str, int],
          previous: dict[str, str]) -> tuple[list[tuple[str, str]], dict[str, str], list[str]]:
    """``(posts, wanted, unsteerable)``: the ``(focus, step)`` wants to post, in order (clears
    of the previous path first, then the rejected focuses, then the path); the steer they leave
    (focus -> step); and the focuses of path and avoid that have no row in the installed table
    (:data:`NO_ROW`), so no variable weighs them. A want already in force is not posted again."""
    wanted: dict[str, str] = {}
    steerable = [f for f in path if f in rows]
    for n, fid in enumerate(steerable):
        wanted[fid] = STEP_FIRST if n == 0 else STEP_REST
    for fid in avoid:
        if fid in rows:
            wanted[fid] = STEP_AVOID
    posts = [(fid, "clear") for fid in previous if fid not in wanted and fid in rows]
    posts += [(fid, step) for fid, step in wanted.items() if fid in avoid and previous.get(fid) != step]
    posts += [(fid, step) for fid, step in wanted.items()
              if fid not in avoid and previous.get(fid) != step]
    unsteerable = [f for f in [*path, *avoid] if f not in rows]
    return posts, wanted, unsteerable


def installed_rows(mod_dir: Path | None, tag: str) -> dict[str, int] | None:
    """focus id -> row of ``tag``'s focuses in the installed row table (steer_patch.ROWS_FILE),
    None when steer_patch is not installed there. The rows are the installed files' numbers."""
    from . import steer_patch

    if mod_dir is None:
        return None
    path = Path(mod_dir) / steer_patch.ROWS_FILE
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    table = (raw.get("tags") or {}).get(tag.upper())
    if table is None:
        return None
    return {str(row[2]): int(row[1]) for row in table if row and row[0] == "focus"}


def _state_path(run_dir: Path | None, tag: str) -> Path | None:
    return Path(run_dir) / STATE_FILE.format(tag=tag.upper()) if run_dir else None


def _key(tag: str, run_dir: Path | None) -> str:
    return f"{Path(run_dir).resolve() if run_dir else ''}|{tag.upper()}"


def state(tag: str, run_dir: Path | None = None) -> dict:
    """The live steer of ``tag``: ``{"path", "avoid", "wanted": {focus: step}, "unsteerable",
    "stale": [focus]}`` (empty when none was posted)."""
    key = _key(tag, run_dir)
    got = _STATE.get(key)
    if got is None:
        path = _state_path(run_dir, tag)
        try:
            got = json.loads(path.read_text(encoding="utf-8")) if path else {}
        except (OSError, ValueError):
            got = {}
        _STATE[key] = got
    return got


def reset_at_install(run_dir: Path | None, tag: str) -> None:
    """A fresh launch (the live install): the save the game loads may hold other variables than
    the ones posted last, so every focus wanted before becomes ``stale``: the next order clears
    each of them and posts its own wants again, none skipped as already in force."""
    got = state(tag, run_dir)
    stale = sorted({*(got.get("stale") or []), *(got.get("wanted") or {})})
    _save(tag, run_dir, {"stale": stale} if stale else {})


def _save(tag: str, run_dir: Path | None, body: dict) -> None:
    _STATE[_key(tag, run_dir)] = body
    path = _state_path(run_dir, tag)
    if path is None:
        return
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(body, indent=1), encoding="utf-8")
    except OSError:
        pass


def note(tag: str, run_dir: Path | None = None) -> str:
    """What the reply adds to a live ``set_focus_path``: the focuses no variable can weigh."""
    left = state(tag, run_dir).get("unsteerable") or []
    if not left:
        return ""
    return (f"; {', '.join(left)} cannot be weighed live ({NO_ROW}), so the game's AI picks among "
            "those as it would for itself")


def deliver_live(session, tag: str, order: dict, timeout_s: float = 30.0):
    """``set_focus_path`` through the mailbox: the wants of :func:`wants`, one post each. Returns
    the last Ack (ok=1 every want was set), the first result that was not ok, or NotReady
    (non-transient: the order stays a plan order) when steer_patch is not installed or the path
    has no focus a variable weighs."""
    from . import steer_patch
    from .memchannel import Ack, NotReady

    tag = tag.upper()
    run_dir = getattr(session, "run_dir", None)
    rows = installed_rows(getattr(session, "mod_dir", None), tag)
    if rows is None:
        return NotReady("the focus weights (steer_patch.py) are not installed for this country, so "
                        "the path is patched into the focus tree at the next launch", transient=False)
    op_table = (session.tables_for(tag) or (None, None))[1] or {}
    if steer_patch.OP_NAME not in op_table:
        return NotReady(f"no live op {steer_patch.OP_NAME} in {tag}'s install", transient=False)
    index = getattr(session, "index", None)
    focuses = index.focuses_for(tag) if index is not None and hasattr(index, "focuses_for") else None
    try:
        path, avoid = order_path((order or {}).get("arguments") or {}, focuses)
    except PathError as exc:
        return NotReady(str(exc), transient=False)
    before = state(tag, run_dir)
    # a stale focus (wanted before the last launch): cleared unless wanted again, never skipped
    previous = {**{f: "stale" for f in before.get("stale") or []}, **(before.get("wanted") or {})}
    posts, wanted, unsteerable = wants(path, avoid, rows, previous)
    if not any(f in rows for f in [*path, *avoid]):
        # Nothing of this path is weighed live: the earlier live path must not outlast it.
        left = {f: s for f, s in previous.items()}
        for fid, _step in posts:
            args = {"kind": steer_patch.kind_number("focus"), "row": rows[fid],
                    "step": steer_patch.step_number("clear")}
            got = session.post(tag, steer_patch.OP_NAME, args, timeout_s=timeout_s)
            if isinstance(got, Ack) and got.ok == 1:
                left.pop(fid, None)
        kept = {f: s for f, s in left.items() if s != "stale"}
        stale = sorted(f for f, s in left.items() if s == "stale")
        _save(tag, run_dir, {**({"wanted": kept} if kept else {}), **({"stale": stale} if stale else {})})
        return NotReady(f"none of {', '.join([*path, *avoid])} can be weighed live ({NO_ROW}); the "
                        "path goes into the focus tree at the next launch", transient=False)
    result = Ack(0, 0, (), 1, 0.0, None, line=f"{ORDER}: every want already in force")
    done = dict(previous)
    for fid, step in posts:
        args = {"kind": steer_patch.kind_number("focus"), "row": rows[fid],
                "step": steer_patch.step_number(step)}
        result = session.post(tag, steer_patch.OP_NAME, args, timeout_s=timeout_s)
        if not (isinstance(result, Ack) and result.ok == 1):
            break
        if step == "clear":
            done.pop(fid, None)
        else:
            done[fid] = step
    complete = isinstance(result, Ack) and result.ok == 1
    body = {"path": path, "avoid": avoid, "wanted": wanted if complete else
            {f: s for f, s in done.items() if s != "stale"}, "unsteerable": unsteerable}
    if not complete:
        body["stale"] = sorted(f for f, s in done.items() if s == "stale")
        body["incomplete"] = True
    _save(tag, run_dir, body)
    return result


def deliver_pick(session, tag: str, order: dict, timeout_s: float = 30.0):
    """``pick_focus`` through the mailbox (#477): one post of ``steer_patch.want_pick``. With
    ``focus`` the game's AI may start that focus and no other (the hold); with ``wait: true`` the
    hold goes on with no pick, so no focus starts until one is picked; with ``release: true`` (or
    neither) the hold goes off and the game's AI chooses again. NotReady (non-transient)
    when the pick gate is not installed or the focus has no row in this country's table."""
    from . import steer_patch
    from .memchannel import NotReady

    tag = tag.upper()
    rows = installed_rows(getattr(session, "mod_dir", None), tag)
    if rows is None:
        return NotReady("the focus weights (steer_patch.py) are not installed for this country",
                        transient=False)
    op_table = (session.tables_for(tag) or (None, None))[1] or {}
    if steer_patch.PICK_OP_NAME not in op_table:
        return NotReady(f"no live op {steer_patch.PICK_OP_NAME} in {tag}'s install", transient=False)
    args = (order or {}).get("arguments") or {}
    focus = str(args.get("focus") or "").strip()
    yes = (True, "yes", "true", 1)
    wait = args.get("wait") in yes and not focus
    release = args.get("release") in yes or (not focus and not wait)
    number = steer_patch.kind_number("focus")
    if wait and not release:
        post = {"kind": number, "row": 0, "hold": 1}
    elif release:
        post = {"kind": number, "row": 0, "hold": 0}
    else:
        if focus not in rows:
            return NotReady(f"focus {focus} has no row in {tag}'s installed weight table ({NO_ROW})",
                            transient=False)
        post = {"kind": number, "row": rows[focus], "hold": 1}
    return session.post(tag, steer_patch.PICK_OP_NAME, post, timeout_s=timeout_s)


def summary(tag: str, run_dir: Path | None = None) -> dict:
    """The focus view's ``steer`` entry: the path the game's AI is steered to now."""
    got = state(tag, run_dir)
    wanted = got.get("wanted") or {}
    if not wanted:
        return {"live": None, "how": f"no live focus path: the game's AI picks (a {ORDER} order "
                                     "steers it within seconds)"}
    out = {"path": got.get("path") or [],
           "weights": {fid: step for fid, step in wanted.items()},
           "how": f"{STEP_FIRST}: weight x10000, {STEP_AVOID}: never; the AI still takes only a "
                  "focus whose prerequisites and conditions hold"}
    if got.get("incomplete"):
        out["incomplete"] = "the last order was not fully set in the game; send it again"
    if got.get("avoid"):
        out["avoid"] = got["avoid"]
    if got.get("unsteerable"):
        out["not_weighed"] = got["unsteerable"]
    return out


# --- one copy of a focus file: the plan's flags and steer_patch's gates ---------------------------


def gate_rows(index, rel: str) -> dict[str, int]:
    """focus id -> steer_patch row of the steerable focuses in the playset file ``rel``; empty
    when the catalog cannot be built (a fake index)."""
    from . import steer_patch

    try:
        catalog = steer_patch.build(index)
    except Exception:  # noqa: BLE001 - no catalog: the copy carries the flags only
        return {}
    return {i.id: i.row for i in catalog.for_kind("focus") if i.file == rel and i.steerable}


def gated(text: str) -> bool:
    """``text`` already carries steer_patch's focus gates."""
    from . import steer_patch

    return f"{steer_patch.VAR_PREFIX}focus_" in text


def compose(text: str, rows: dict[str, int], ranks: dict[str, int] | None = None) -> tuple[str, int]:
    """One copy for both patchers: :func:`patch` (the plan's flags, when ``ranks`` is given),
    then ``steer_patch.patch_text("focus", ...)`` over the result for ``rows``. A text that
    already has the gates gets no second set. Returns the text and the focuses patched."""
    from . import steer_patch

    count = 0
    if ranks is not None:
        text, count = patch(text, ranks)
    if rows and not gated(text):
        text, gates = steer_patch.patch_text("focus", text, rows)
        count = max(count, gates)
    return text, count
