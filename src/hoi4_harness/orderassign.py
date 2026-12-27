"""``COrderAssignCommand`` behind the class-test guard (#869): divisions into an existing army,
as a player drops a selection on an army card.

Read from the 1.20.2.1 executable and not posted (docs/unit-commands.md): the UI's drop on an army
card (0x10f6039) posts this command with the army's handle at +0x40, the int at +0x48 at 0 and
the flag at +0x4c at 1. As read, the execute takes each unit of the army's country out of its old
army and puts it on the army's front order with the fewest divisions. The command's validity
check casts +0x40 to ``COrdersGroup`` only when the engine's class tests are on, the same raw path
that crashed the game for ``COrderGroupCommand`` (#537), so this module asks for the same two
things :mod:`ordergroup` does:

* **The save says what the handles are.** The army and every division come from a text save of
  the country (:func:`placement`): the army is an ``orders_group`` nested in one of the country's
  theatres, and each division is a ``member={ unit=... }`` of another army of the country.
* **The engine's class tests are on.** :func:`post` asks the DLL first and posts nothing
  otherwise; the recipe carries ``FLAG_CLASS_TESTS`` and the ack is read back for
  ``check=wrapper``.

The layout is ``static``: :func:`post` builds it only when the caller passes ``unproven=True``.
The rig test of #869 is what can confirm it.
"""

from __future__ import annotations

from . import cmdchannel
from .ordergroup import THEATRE_TYPE, OrderGroupError, theatres

COMMAND = "COrderAssignCommand"
#: The army card drop's int and flag (0x10f6039): no plan named, and the divisions join the
#: army's front order with the fewest of them.
VALUE = 0
FLAG = 1
#: Divisions in one post: four field writes and two entries per division in the recipe's
#: fifteen 8-byte entries.
MAX_DIVISIONS = 5


class OrderAssignError(OrderGroupError):
    """The post is not made: the save does not show what the command needs, or the guard is off."""


def placement(text: str, tag: str, army: int, divisions: list[int]) -> dict:
    """The values of a ``COrderAssignCommand`` that moves ``divisions`` (their ids) into the
    country's army ``army`` (its id), every one of them taken from the save. OrderAssignError when
    the army is not one of the country's, a division is in no army of the country or in that army
    already, a division is named twice, or there are none or too many for one post."""
    if not divisions:
        raise OrderAssignError("no division named")
    if not all(type(d) is int for d in (army, *divisions)):
        raise OrderAssignError("the army and the divisions are named by their ids, as whole numbers")
    if len(set(divisions)) != len(divisions):
        raise OrderAssignError("a division is named twice")
    if len(divisions) > MAX_DIVISIONS:
        raise OrderAssignError(f"{len(divisions)} divisions do not fit one post ({MAX_DIVISIONS})")
    try:
        found = theatres(text, tag)
    except OrderGroupError as exc:
        raise OrderAssignError(str(exc)) from exc
    armies = [a for t in found for a in t.armies]
    here = [a for a in armies if a.id == army]
    if len(here) != 1:
        raise OrderAssignError(f"{tag.upper()} has no army {army} in the save" if not here
                               else f"army {army} is in the save {len(here)} times")
    target = here[0]
    if target.type == THEATRE_TYPE:
        raise OrderAssignError(f"army {army} has type {target.type} in the save, a theatre's")
    units = []
    for division in divisions:
        holding = [a for a in armies for u in a.divisions if u[1] == division]
        if not holding:
            raise OrderAssignError(f"division {division} is in no army of {tag.upper()} in the save")
        if len(holding) != 1:
            raise OrderAssignError(f"division {division} is in the save more than once")
        if holding[0] is target:
            raise OrderAssignError(f"division {division} is in army {army} already")
        unit = next(u for u in holding[0].divisions if u[1] == division)
        if unit[0] in (THEATRE_TYPE, target.type, holding[0].type):
            raise OrderAssignError(f"division {division} has type {unit[0]} in the save, which is "
                                   "a theatre's or an army's")
        units.append(unit)
    return {"order_type": target.type, "order_id": target.id, "value": VALUE, "flag_4c": FLAG,
            "unit_type": [u[0] for u in units], "unit_id": [u[1] for u in units]}


def post(channel, text: str, tag: str, army: int, divisions: list[int], *,
         unproven: bool = False, layouts: dict | None = None, ack_s: float = 10.0):
    """Post the command for what :func:`placement` reads from the save, and return its ack.
    OrderAssignError, with nothing posted, when the save does not carry it, the layout is not
    confirmed and ``unproven`` was not passed, or the DLL does not answer that its validity check
    goes through the engine's wrapper. An ack that names another check than the wrapper raises
    too: the post was made, and the caller must know it was not guarded."""
    values = placement(text, tag, army, divisions)
    if not cmdchannel.confirmed(COMMAND, layouts=layouts) and not unproven:
        raise OrderAssignError(f"{COMMAND}'s layout is not confirmed in the rig (#869)")
    if not channel.class_tests_on():
        raise OrderAssignError("the command DLL does not validate through the engine's wrapper "
                               "here (#542): a handle of the wrong class would not be refused")
    try:
        recipe = cmdchannel.recipe_for(COMMAND, layouts=layouts, allow_static=unproven,
                                       class_tests=True, **values)
    except ValueError as exc:
        raise OrderAssignError(str(exc)) from exc
    if not recipe.flags & cmdchannel.FLAG_CLASS_TESTS:
        raise OrderAssignError(f"{COMMAND}'s layout does not ask for the class tests")
    ack = channel.post_wait(recipe, ack_s)
    if not ack:
        return ack
    if not ack.refused and ack.check != "wrapper":
        raise OrderAssignError(f"the post was not checked through the engine's wrapper: {ack.line}")
    return ack
