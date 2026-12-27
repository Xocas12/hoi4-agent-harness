"""``world/nuclear.md`` in the world tree and the save-side nuke alert (#818); the logic is in
``nuclear``. A module of its own so that importing ``nuclear`` (perception, world_news) never
imports world_file.

The alert covers a game whose mod logs only the old untargeted line: a state the save shows with
``fallout_atomic`` that the previous build's save did not (on the first build after a restart,
every such state) was struck by a bomb. On the country itself or an ally it is urgent."""

from __future__ import annotations

from . import alerts as A
from . import nuclear, world_file

#: (save path, save date) -> fallout_states of that save: one scan per save.
_MEMO: dict[tuple, dict[int, tuple[str, str]]] = {}


def _fallout(ctx) -> dict[int, tuple[str, str]] | None:
    if ctx is None or getattr(ctx, "world", None) is None:
        return None
    key = (str(getattr(ctx.world, "path", "")), getattr(ctx, "save_date", ""))
    if key not in _MEMO:
        if len(_MEMO) > 8:
            _MEMO.clear()
        _MEMO[key] = nuclear.fallout_states(getattr(ctx, "save_text", "") or "")
    return _MEMO[key]


def detect(prev_ctx, ctx) -> list[A.Alert]:
    now = _fallout(ctx)
    if not now:
        return []
    before = _fallout(prev_ctx) or {}
    me = (getattr(ctx, "tag", "") or "").upper()
    allies = set(getattr(getattr(ctx, "picture", None), "allies", None) or ())
    date = getattr(ctx, "save_date", "") or getattr(ctx, "date", "") or ""
    out = []
    for sid, (owner, ctl) in sorted(now.items()):
        if sid in before:
            continue
        try:
            name = ctx.state_name(sid)
        except Exception:  # noqa: BLE001 - a name is a help, never a stop
            name = ""
        where = f"{name} (state {sid})" if name and not name.startswith("state ") else f"state {sid}"
        ours = me in (owner, ctl)
        ally = bool({owner, ctl} & allies) and not ours
        whose = ("yours" if ours else f"{owner or ctl}'s" if owner == ctl or not ctl
                 else f"owned by {owner}, held by {ctl}")
        text = (f"a nuclear bomb hit {where}, {whose}" + (" (an ally)" if ally else "")
                + f": the save of {date} shows atomic fallout there ({nuclear.EFFECT_SHORT}; "
                "fallout cuts defence, speed, dig-in and repairs there for 180-730 days)")
        out.append(A.Alert("nuke", A.URGENT if ours or ally else A.WAKE, me, text, date,
                           f"nuke|fallout|{sid}", own=ours))
    return out


def nuclear_page(ctx) -> str:
    text = nuclear.nuclear_page(ctx)
    hit = _fallout(ctx)
    if hit:
        rows = []
        for sid, (owner, ctl) in sorted(hit.items()):
            try:
                name = ctx.state_name(sid)
            except Exception:  # noqa: BLE001
                name = ""
            label = f"{name} ({sid})" if name and not name.startswith("state ") else str(sid)
            held = f", held by {ctl}" if ctl and ctl != owner else ""
            rows.append(f"- {label}: owner {owner or '?'}{held}")
        text += ("\n\n## States under atomic fallout in the save of "
                 f"{getattr(ctx, 'save_date', '') or '?'} (struck by a bomb)\n" + "\n".join(rows))
    return text


world_file.register_page("world/nuclear.md", nuclear_page)
A.register_detector(detect, "nuclear_page.detect")
