"""The focus tree as one readable text, for the model to choose its own path before a game (#467).

The reference sheet lists every focus on one line; this groups them as the focus screen does:
one branch per root focus (a focus with no prerequisite), each with its size and the days it
takes end to end, what it commits the country to (ideology, war goals, puppets, factions: from
pathchoice), its exclusive choices, the focuses it ends in, and then each focus with its
prerequisites, days, what it closes and the start of what it gives.

Everything comes from the playset's focus files and localisation (focus_info, pathchoice), so a
mod's tree reads the same way as vanilla's. Nothing here touches the game.
"""

from __future__ import annotations

from collections import deque

from . import focus_info

#: The whole text stays under this many characters (about 28k tokens: GER, 386 focuses, fits
#: with 110-character gists): the reward gists get shorter, then go.
MAX_CHARS = 110000
#: Reward gist lengths tried in turn until the text fits.
GISTS = (110, 60, 30, 0)


def _branches(focuses: dict) -> tuple[list[str], dict[str, str], dict[str, list[str]]]:
    """``(roots, owner, children)``: a focus belongs to the nearest root (the first on a tie)."""
    children: dict[str, list[str]] = {fid: [] for fid in focuses}
    for fid, focus in focuses.items():
        for group in focus.prerequisites:
            for parent in group:
                if parent in children and fid not in children[parent]:
                    children[parent].append(fid)
    roots = [fid for fid, focus in focuses.items() if not focus.prerequisites]
    owner = {r: r for r in roots}
    queue = deque(roots)
    while queue:
        fid = queue.popleft()
        for child in children.get(fid, []):
            if child not in owner:
                owner[child] = owner[fid]
                queue.append(child)
    return roots, owner, children


def _name(index, fid: str) -> str | None:
    try:
        return index.focus_name(fid) if hasattr(index, "focus_name") else None
    except Exception:  # noqa: BLE001 - a name is a help
        return None


def _label(index, fid: str) -> str:
    name = _name(index, fid)
    return f"{fid} ({name})" if name and name != fid else fid


def _commit_text(fid: str, name: str, reward) -> str:
    from .pathchoice import _commits, _grouped

    parts = []
    for *_ids, kinds in _grouped(_commits(fid, name, reward)):
        # "ideology" with no named ideology is popularity for the ruling one (ROOT): no commitment.
        parts += [f"{kind} {' '.join(details)}".strip() for kind, details in kinds.items()
                  if details or kind != "ideology"]
    return "; ".join(parts)


def tree_text(index, tag: str, completed=(), max_chars: int = MAX_CHARS) -> str:
    """The focus tree of ``tag`` as text ('' when the playset has none). ``completed``: focuses
    already taken (a mid-game re-plan), marked as done."""
    if index is None or not hasattr(index, "focuses_for"):
        return ""
    focuses = index.focuses_for(tag.upper())
    if not focuses:
        return ""
    texts = focus_info.raw(index)
    done = set(completed or ())
    roots, owner, children = _branches(focuses)
    out = ""
    for gist_chars in GISTS:
        out = _render(index, tag.upper(), focuses, texts, done, roots, owner, children, gist_chars)
        if len(out) <= max_chars:
            return out
    # Still too long (a huge modded tree): every branch's summary, no focus lines, so no branch
    # is lost to a cut at the end.
    note = "\n(Too many focuses to list each: open the focus view for one.)"
    out = _render(index, tag.upper(), focuses, texts, done, roots, owner, children, 0, lines=False)
    if len(out) + len(note) <= max_chars:
        return out + note
    return out[:max_chars].rsplit("\n", 1)[0] + "\n... (cut: open the focus view for the rest)"


def _render(index, tag, focuses, texts, done, roots, owner, children, gist_chars,
            lines: bool = True) -> str:
    out = [
        f"Focus tree of {tag}: {len(focuses)} focuses in {len(roots)} branches (a branch is "
        "everything that grows from one root focus, a focus with no prerequisite).",
        "Each focus: id (name) <- prerequisites (groups split by ' | ' are all needed; ids "
        "split by '/' are any one of) [days] x the focuses taking it closes for good, (if) "
        "when it has a condition of its own, then the start of what it gives."
        + (" Done: already completed." if done else ""),
    ]
    for n, root in enumerate(roots, 1):
        members = [fid for fid in focuses if owner.get(fid) == root]
        total = sum(focus_info.days(focuses[f], texts.get(f)) or 0 for f in members)
        out.append("")
        out.append(f"Branch {n} of {len(roots)}: {_label(index, root)}, {len(members)} focuses, "
                     f"{total} days if every one is taken in turn")
        commits = []
        for fid in members:
            text = _commit_text(fid, _name(index, fid) or fid, focuses[fid].reward)
            if text:
                commits.append(f"{_label(index, fid)}: {text}")
        if commits:
            out.append("  commits the country: " + " || ".join(commits))
        pairs, seen = [], set()
        for fid in members:
            for other in focuses[fid].exclusive:
                key = tuple(sorted((fid, other)))
                if key not in seen:
                    seen.add(key)
                    pairs.append(f"{_label(index, fid)} x {_label(index, other)}")
        if pairs:
            out.append("  exclusive choices: " + "; ".join(pairs))
        ends = [fid for fid in members if not children.get(fid)]
        if ends:
            out.append("  ends in: " + ", ".join(_label(index, f) for f in ends))
        for fid in members if lines else ():
            focus, info = focuses[fid], texts.get(fid)
            line = focus_info.line(focus, _name(index, fid), info)
            if fid in done:
                line += " Done"
            if gist_chars:
                reward = info.reward if info is not None else (
                    focus_info.script(focus.reward) if focus.reward else "")
                line += ": " + (focus_info.gist(reward, gist_chars) or "(no reward)")
            out.append("  " + line)
    return "\n".join(out)
