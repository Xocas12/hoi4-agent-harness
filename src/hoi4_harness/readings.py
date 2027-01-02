"""What a detector read from a save's text, kept until the save after it has been compared.

The world tree's detectors compare two saves (``alerts.run(prev_ctx, ctx)``), and each reads its
facts from both texts. The old text was the new one of the build before, where the same facts
were read from it already. Nothing kept them, so the first build from a new save read the save
before once more, and a build from the log, where both sides are one save, read that save twice.

``kept(text, name, make, *values, objects=())`` is ``make()``'s answer for ``text``, read once.
It is kept under what the text says (its length and its hash), never under where the text lies in
memory: a text freed and another put in its place cannot answer for it, and the same save read
into another text is still that save. With it go the reading's ``name``, the ``values`` it was
read with (the tag, the sides of a war: compared by value) and the ``objects`` (the game's index:
the very same object, held here). ``make`` must answer from those alone.

Every answer is handed out as a copy and a copy is what is kept, so a caller that changes its
answer changes nobody else's. The readings of TEXTS_KEPT texts stay (the two a build
compares, and the next save's). After a save pass those of every text that nothing reads any
more go (hooks.settle_texts), which leaves one save's readings; a reading holds no text.
``HOI4_DETECTOR_READINGS=0`` turns the keeping off: every reading is then read from its text
each time, as before.
"""

from __future__ import annotations

import copy
import os
import threading

from . import hooks

#: The texts whose readings stay: the two a build compares, and the next save's, whose readings
#: the save worker may send before the comparison on the alert thread is over (#1642).
TEXTS_KEPT = 3
_LOCK = threading.Lock()


class _Of:
    """One text's readings. ``ident`` is ``id()`` of the text they were last read from (what
    hooks.settle_texts lets go by); ``facts`` are the answers by (name, values), each with the
    objects it was read with."""

    __slots__ = ("ident", "facts", "worker")

    def __init__(self, ident: int):
        self.ident = ident
        self.worker = False         # the save worker's readings are among them
        self.facts: dict[tuple, tuple[tuple, object]] = {}


#: (length, hash) of a text -> its readings, the text asked about first before the others.
_KEPT: dict[tuple, _Of] = {}
#: Answers given from what was kept, and answers read from a text (the tests and timings).
COUNTS = {"kept": 0, "read": 0}


def on() -> bool:
    """Whether readings are kept (``HOI4_DETECTOR_READINGS``, on unless 0, off, no or false)."""
    return os.environ.get("HOI4_DETECTOR_READINGS", "1").strip().lower() not in ("0", "off", "no", "false")


def mark(text: str) -> tuple:
    """What names a text: its length and its hash. A str keeps its hash, so each text is hashed
    once (about 0.1 s for a save of 1942), and the raid detector hashes both texts already."""
    return (len(text), hash(text))


def kept(text: str, name: str, make, *values, objects: tuple = ()):
    """``make()``'s answer for the save ``text``: read once for ``(name, values, objects)`` and
    handed out as a copy from then on. Anything ``make`` raises passes through and is not kept."""
    if not text or not on():
        return make()
    key = (name, values)
    try:
        hash(key)
    except TypeError:            # a value that cannot be compared: read it each time
        return make()
    at = mark(text)
    with _LOCK:
        of = _KEPT.get(at)
        held = of.facts.get(key) if of is not None else None
    if (held is not None and len(held[0]) == len(objects)
            and all(mine is theirs for mine, theirs in zip(held[0], objects, strict=True))):
        COUNTS["kept"] += 1
        of.ident = id(text)          # the text it is asked of lives: _keep goes by it
        return copy.deepcopy(held[1])
    answer = make()
    COUNTS["read"] += 1
    try:
        mine = copy.deepcopy(answer)
    except Exception:  # noqa: BLE001 - an answer that cannot be copied is read each time
        return answer
    with _LOCK:
        of = _KEPT.get(at)
        if of is None:
            while len(_KEPT) >= TEXTS_KEPT:
                _KEPT.pop(next(iter(_KEPT)), None)
            of = _KEPT[at] = _Of(id(text))
        of.ident = id(text)
        of.facts[key] = (tuple(objects), mine)
    return answer


def of_text(text: str, me: str) -> dict:
    """``{(name, values): answer}`` of the readings that need a save's text and the country's tag
    and nothing else: what the detectors ask ``kept`` or ``sent`` for, made by the save worker's
    child for its responder (#1591). One that raises is left out; the detector meets the error."""
    from . import (
        air_idle_alert,
        air_navy,
        armies_view,
        dlc_page,
        espionage,
        outdated_alert,
        projects_raids,
    )

    out = {}
    for name, read in (("air_idle_alert.reserve_planes", air_idle_alert.reserve_planes),
                       ("air_idle_alert.idle_wings", air_idle_alert.idle_wings),
                       ("outdated_alert.outdated_lines", outdated_alert.outdated_lines),
                       ("projects_raids.bomb_stock", projects_raids.bomb_stock),
                       ("dlc_page.facts", dlc_page.facts),
                       ("espionage.picture", espionage.picture_to_send),
                       ("armies_view.empty_plans", armies_view.empty_plans_of)):
        try:
            out[(name, (me,))] = read(text, me)
        except Exception:  # noqa: BLE001
            continue
    try:                                 # one for all: the pages and the detectors share it
        out[("air_navy.picture", ())] = air_navy.picture_to_send(text, me)
    except Exception:  # noqa: BLE001
        pass
    return out


def sent(text: str, name: str, *values):
    """The save worker's answer ``name`` for ``text`` (of_text), or None when there is none: a
    detector then reads the text. It is the kept object itself, for a reading that adds what
    the worker does not have (the game's files, the sides of a war): it must not be changed."""
    if not text or not on():
        return None
    with _LOCK:
        of = _KEPT.get(mark(text))
        held = of.facts.get((name, values)) if of is not None else None
    return held[1] if held is not None else None


def let_go() -> None:
    """In the save worker's child, after of_text: nothing read of the text stays."""
    from . import air_navy, dlc_page, domain_glue

    hooks.settle_texts()
    air_navy._BLOCKS.clear()
    domain_glue._BLOCKS.clear()
    dlc_page._PER_SAVE.update(key=None, v={})


#: The newest saves whose text was decoded here, and the newest the save worker sent readings
#: of, each by the watch's mark of it: whichever comes second brings the two together. Two of
#: each: a catch-up read is a save ahead of the watch, and the two come in any order.
_NEWEST = 2
_TEXT_IS: dict[tuple, tuple] = {}                # mark of the save -> ((length, hash), id)
_SENT: dict[tuple, dict] = {}                    # mark of the save -> of_text's answer


def text_is(save: tuple, text: str) -> None:
    """The detectors' text of the save the watch marks ``save``. They read it with the line ends
    the game wrote, so the worker's readings are of that form too (save_worker._op_readings)."""
    if not text or not on():
        return
    at = mark(text)
    with _LOCK:
        _put(_TEXT_IS, save, (at, id(text)))
        found = _SENT.get(save)
    if found is not None:
        _take(at, id(text), found)


def take(save: tuple, found: dict) -> None:
    """Keep ``found`` (of_text, made in another process) for the save marked ``save`` as if it
    were read here."""
    with _LOCK:
        _put(_SENT, save, found)
        named = _TEXT_IS.get(save)
    if named is not None:
        _take(*named, found)


def _put(newest: dict, save: tuple, what) -> None:
    newest.pop(save, None)
    newest[save] = what
    while len(newest) > _NEWEST:
        newest.pop(next(iter(newest)))


def _take(at: tuple, ident: int, found: dict) -> None:
    if not on():
        return
    with _LOCK:
        of = _KEPT.get(at)
        if of is None:
            while len(_KEPT) >= TEXTS_KEPT:
                _KEPT.pop(next(iter(_KEPT)), None)
            of = _KEPT[at] = _Of(ident)
        for key, answer in found.items():
            of.facts.setdefault(key, ((), answer))
        of.worker = True


def from_worker(text: str) -> bool:
    """Whether the save worker's readings of ``text`` are here (the log of an alert run)."""
    with _LOCK:
        of = _KEPT.get(mark(text)) if text else None
    return of is not None and of.worker


def texts_kept() -> int:
    """How many texts have readings here now."""
    with _LOCK:
        return len(_KEPT)


def forget() -> None:
    """Let every reading go (a test starts from nothing)."""
    with _LOCK:
        _KEPT.clear()
        _TEXT_IS.clear()
        _SENT.clear()


@hooks.by_text
def _keep(texts) -> None:
    """The readings of any text that is none of ``texts`` go (hooks.settle_texts, after a save
    pass): the save before has been compared, and nothing reads it again. A text is told by
    identity here, as that call gives it; readings wrongly let go are read once more."""
    live = {(id(text), len(text)) for text in texts if text}
    with _LOCK:
        for at, of in list(_KEPT.items()):
            if (of.ident, at[0]) not in live:
                _KEPT.pop(at, None)
