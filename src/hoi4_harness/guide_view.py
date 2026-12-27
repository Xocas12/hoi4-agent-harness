"""``look view=guide``: the play guide for the play-ai model (#1032, docs/guidance.md).

The same text ``read_guide`` gives the campaign loop. ``id`` is a level, a section title or part of
one, or ``level:section``; without one the default level's sections are listed. Nothing of it is in
the prompt but the view's own line.
"""

from __future__ import annotations

import os

from . import guidance, hooks
from .guidance.scope import of as scope_of


@hooks.view("guide", "a play guide you may use or ignore: how the game works and, in vanilla, numbers "
                     "checked against its files and players' opinions; "
                     "id=basic|intermediate|advanced|expert lists that level's sections, "
                     "id=<words of a section title> gives its text")
def guide(ctx, ident) -> dict:
    wanted = str(ident or "").strip()
    level, _, section = wanted.partition(":")
    level = level.strip().lower()
    if level not in guidance.LEVELS:
        level, section = "", wanted
    playset = getattr(getattr(ctx, "index", None), "playset", None)
    return guidance.read_guide(
        level or None, section.strip() or None, dlcs=getattr(playset, "dlcs", None),
        default=os.environ.get("HOI4_GUIDE_LEVEL", guidance.DEFAULT_LEVEL).strip().lower(),
        scope=scope_of(playset))
