"""How the harness names the country's manpower (#517).

Two numbers go by "manpower" and rehearsal 8 confused them: the person read 261k off the top bar
while the state line said 1,057k and the model told them "over a million".

* The **pool** (the mod's ``mp_k``, the game's ``manpower_k``): the sum of the controlled states'
  ``manpower_pool.available`` (checked against four rehearsal 8 autosaves). The top bar's tooltip
  splits it into free and used.
* The **free** figure (the mod's ``mpf_k``, from ``has_manpower``): what the top bar shows, the
  tooltip's "Free Manpower", what new divisions and reinforcements can draw.

``GameState.manpower_source`` says which one ``GameState.manpower`` holds: ``free`` (the top bar),
``free_over`` (the top bar, over 2,000,000: the mod's variable cannot hold more), ``pool`` (only
the pool was read: an older mod, or a save) or ``""`` (neither: the mock, a test).
"""

from __future__ import annotations

#: What the game calls the top bar's figure.
FREE = "free, as on the top bar"
#: Said of the pool when no free figure was read.
POOL_ONLY = "the top bar shows what garrisons and training leave of it"


def _k(value: float) -> str:
    return f"{value / 1000:,.0f}k"


def phrase(manpower: float | None, source: str = "", pool: float | None = None,
           extra: list[str] | None = None) -> str:
    """``manpower 261k (free, as on the top bar; pool 1,057k)``, or ``manpower pool 1,057k (the
    top bar shows what garrisons and training leave of it)``; ``''`` when nothing was read.
    ``extra``: more to say inside the brackets (the deployment queue, the army)."""
    if manpower is None:
        return ""
    notes = list(extra or [])
    if source in ("free", "free_over"):
        amount = f"over {_k(manpower)}" if source == "free_over" else _k(manpower)
        notes = [FREE] + ([f"pool {_k(pool)}"] if pool is not None else []) + notes
        head = f"manpower {amount}"
    elif source == "pool":
        notes = [POOL_ONLY] + notes
        head = f"manpower pool {_k(manpower)}"
    else:
        head = f"manpower {manpower:,.0f}"
    return head + (f" ({'; '.join(notes)})" if notes else "")


def label(state) -> str:
    """The short name for ``state.manpower`` in a list of numbers: ``manpower (free, as on the
    top bar)``, ``manpower (free, over the 2,000k the mod can read)``, ``manpower pool``."""
    source = getattr(state, "manpower_source", "") or ""
    if source == "free":
        return f"manpower ({FREE})"
    if source == "free_over":
        return f"manpower ({FREE}, past the 2,000k the mod can read)"
    if source == "pool":
        return "manpower pool"
    return "manpower"


def of_state(state, extra: list[str] | None = None) -> str:
    """:func:`phrase` for a GameState (or anything with the same attributes)."""
    return phrase(getattr(state, "manpower", None), getattr(state, "manpower_source", "") or "",
                  getattr(state, "manpower_pool", None), extra)
