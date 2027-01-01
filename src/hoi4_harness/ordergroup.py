"""``COrderGroupCommand`` behind the class-test guard (#537, #542): a new army in a theatre, made
of divisions that are in that theatre already.

Read from the 1.20.2.1 executable and not posted since the crash (docs/unit-commands.md): the
command makes a NEW army in a theatre out of the listed divisions; the handle at +0x48 is the
theatre's ``{67, id}``, and an army's handle there crashed the game inside the command's own
validity check, which the DLL then called with the engine's class tests off.

Two things keep that from happening again, and this module is where both are asked for:

* **The save says what the handles are.** The theatre and every division come from the text of
  a save of the country (:func:`placement`): the theatre is one of the country's ``theatre``
  blocks with ``type=67``, and each division is a ``member={ unit=... }`` of an ``orders_group``
  nested in that theatre. A division of another theatre is refused here, because for a country
  no human plays the engine's check skips that test (0x749210) and would execute the post.
  There is no argument that takes an army where the theatre goes, and a member whose handle
  has the theatre's type or its own army's is refused; that a member's type is a division's
  is otherwise the save's word.
* **The engine's class tests are on.** :func:`post` asks the DLL first
  (``CommandChannel.class_tests_on``: a state read acked ``check=wrapper``) and posts nothing
  otherwise. The recipe carries ``FLAG_CLASS_TESTS``, so the DLL refuses it by name if the check
  would take the raw path at the moment of the post, and the ack is read back for
  ``check=wrapper``.

The layout is ``static``: :func:`post` builds it only when the caller passes ``unproven=True``.
Rehearsal 10 (#571) is where it is to be posted for the first time (#537's rig steps).
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from . import cmdchannel
from . import industry_save as save

COMMAND = "COrderGroupCommand"
#: A theatre's handle type: a constant of the executable (``f7c9d6: mov dword ptr [rsp+0x40], 0x43``).
THEATRE_TYPE = 67
#: Divisions in one post: an append is two 8-byte entries of the recipe's 120-byte blob, after
#: the three field writes.
MAX_DIVISIONS = 6


class OrderGroupError(ValueError):
    """The post is not made: the save does not show what the command needs, or the guard is off."""


@dataclass(frozen=True)
class Army:
    id: int
    type: int
    name: str
    #: ``(type, id)`` of each division that is a member (requests for reinforcement are not).
    divisions: tuple[tuple[int, int], ...]


@dataclass(frozen=True)
class Theatre:
    id: int
    type: int
    armies: tuple[Army, ...]

    def army_of(self, division: int) -> Army | None:
        for army in self.armies:
            if any(ident == division for _type, ident in army.divisions):
                return army
        return None


def _handle(node) -> tuple[int, int] | None:
    """``{ id=N type=T }`` as ``(type, id)``; None when either is missing or not a number."""
    try:
        return int(save.get(node, "type")), int(save.get(node, "id"))
    except (TypeError, ValueError):
        return None


def country_theatres(text: str, tag: str) -> list:
    """The parsed ``theatre`` blocks of ``tag`` in a text save. OrderGroupError when the save is not
    text or has no such country or no ``theatres`` block."""
    if not text.startswith("HOI4txt"):
        raise OrderGroupError("the save is not a text save")
    countries = re.search(r"(?m)^countries=\{", text)
    # inside the countries block only: the same tag is a key elsewhere in a save
    end = save.close(text, countries.end() - 1) if countries else 0
    own = save.find(text, tag.upper(), 1, countries.end(), end) if countries else None
    if own is None:
        raise OrderGroupError(f"the save has no country {tag.upper()}")
    span = save.find(text, "theatres", 2, own[0], own[1])
    if span is None:
        raise OrderGroupError(f"{tag.upper()} has no theatres in the save")
    return save.every(save.parse(text, span[0] + 1, span[1]), "theatre")


def theatres(text: str, tag: str) -> list[Theatre]:
    """The theatres of ``tag`` in a text save, with their armies and the armies' divisions.
    OrderGroupError as :func:`country_theatres`."""
    out = []
    for body in country_theatres(text, tag):
        ident = _handle(save.get(body, "id")) if isinstance(body, list) else None
        if ident is None:
            continue
        armies = []
        for group in save.every(body, "orders_group"):
            army = _handle(save.get(group, "id")) if isinstance(group, list) else None
            if army is None:
                continue
            units = [_handle(save.get(m, "unit")) for m in save.every(group, "member")
                     if isinstance(m, list) and save.get(m, "unit") is not None]
            armies.append(Army(army[1], army[0], str(save.get(group, "name", "") or ""),
                               tuple(u for u in units if u is not None)))
        out.append(Theatre(ident[1], ident[0], tuple(armies)))
    return out


def placement(text: str, tag: str, theatre: int, divisions: list[int]) -> dict:
    """The values of a ``COrderGroupCommand`` that makes a new army in ``theatre`` out of
    ``divisions`` (their ids), every one of them taken from the save. OrderGroupError when the
    theatre is not one of the country's with type 67, a division is not a member of an army
    nested in that theatre (the engine does not test that for a country no human plays), a
    division is named twice, or there are none or too many for one post."""
    if not divisions:
        raise OrderGroupError("no division named")
    if not all(type(d) is int for d in (theatre, *divisions)):
        raise OrderGroupError("the theatre and the divisions are named by their ids, as whole numbers")
    if len(set(divisions)) != len(divisions):
        raise OrderGroupError("a division is named twice")
    if len(divisions) > MAX_DIVISIONS:
        raise OrderGroupError(f"{len(divisions)} divisions do not fit one post ({MAX_DIVISIONS})")
    found = theatres(text, tag)
    here = [t for t in found if t.id == theatre]
    if len(here) != 1:
        raise OrderGroupError(f"{tag.upper()} has no theatre {theatre} in the save" if not here
                              else f"theatre {theatre} is in the save {len(here)} times")
    if here[0].type != THEATRE_TYPE:
        raise OrderGroupError(f"theatre {theatre} has type {here[0].type} in the save, not "
                              f"{THEATRE_TYPE}")
    units = []
    for division in divisions:
        army = here[0].army_of(division)
        if army is None:
            other = next((t.id for t in found if t.army_of(division) is not None), None)
            raise OrderGroupError(
                f"division {division} is in theatre {other}, not {theatre}" if other is not None
                else f"division {division} is in no army of {tag.upper()} in the save")
        if sum(1 for t in found if t.army_of(division) is not None) != 1 or sum(
                1 for a in here[0].armies for u in a.divisions if u[1] == division) != 1:
            raise OrderGroupError(f"division {division} is in the save more than once")
        unit = next(u for u in army.divisions if u[1] == division)
        if unit[0] in (THEATRE_TYPE, army.type):
            raise OrderGroupError(f"division {division} has type {unit[0]} in the save, which is "
                                  "a theatre's or an army's")
        units.append(unit)
    return {"theatre_type": here[0].type, "theatre_id": here[0].id,
            "unit_type": [u[0] for u in units], "unit_id": [u[1] for u in units]}


def post(channel, text: str, tag: str, theatre: int, divisions: list[int], *,
         unproven: bool = False, layouts: dict | None = None, ack_s: float = 10.0):
    """Post the command for what :func:`placement` reads from the save, and return its ack.
    OrderGroupError, with nothing posted, when the save does not carry it, the layout is not
    confirmed and ``unproven`` was not passed, or the DLL does not answer that its validity check
    goes through the engine's wrapper. An ack that names another check than the wrapper raises
    too: the post was made, and the caller must know it was not guarded. A DLL that does not
    take recipe v4 is ``cmdchannel.NotReady`` from the channel, with nothing sent."""
    values = placement(text, tag, theatre, divisions)
    if not cmdchannel.confirmed(COMMAND, layouts=layouts) and not unproven:
        raise OrderGroupError(f"{COMMAND}'s layout is not confirmed in the rig (#537)")
    if not channel.class_tests_on():
        raise OrderGroupError("the command DLL does not validate through the engine's wrapper "
                              "here (#542): a handle of the wrong class would not be refused")
    try:
        recipe = cmdchannel.recipe_for(COMMAND, layouts=layouts, allow_static=unproven,
                                       class_tests=True, **values)
    except ValueError as exc:
        raise OrderGroupError(str(exc)) from exc
    if not recipe.flags & cmdchannel.FLAG_CLASS_TESTS:
        raise OrderGroupError(f"{COMMAND}'s layout does not ask for the class tests")
    ack = channel.post_wait(recipe, ack_s)
    if not ack:
        # cmdchannel.Pending (#681): sent, no ack yet; the same post again asks for its late ack
        return ack
    if not ack.refused and ack.check != "wrapper":
        raise OrderGroupError(f"the post was not checked through the engine's wrapper: {ack.line}")
    return ack
