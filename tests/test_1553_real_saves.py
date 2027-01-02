"""#1553 (e): on real saves, the desk's readers get from the shared text what they got from their own.

Before #1553 each reader of a save for an order opened the file and decoded it for itself. Now
they take the one text the process has of that version of the file (savegame.opened_text,
savegame.loose_text). That changes two things for what they read, and both are compared here on
whole real saves (59 to 91 MB each), which CI does not have:

* the text: each of the two old readings against the function that replaces it, as strings;
* the way through it: the shared text has the save index (adapters.saveindex), so the readers'
  look-ups go by the index where the same look-ups on a text of their own were scans. Every
  reader that an order's read, the standing passes, the raid warning, the production ledger and
  the requests' outcome hand the text to is run on both, for each of GER, SOV and ENG the save
  has, and what it gives (or raises) is compared as plain data.

Skipped unless a folder of saves is named:

    HOI4_REAL_SAVES     a folder with copies of at least six real saves (*.hoi4, as text)
    HOI4_REAL_COUNTRY   (optional) one country instead of the three

and then run as ``python -m pytest tests/test_1553_real_saves.py -q``: about a minute a save.
"""

from __future__ import annotations

import dataclasses
import os
from pathlib import Path

import pytest

from hoi4_harness import (
    airnavy_cmd,
    decisions,
    deskcmd,
    industry_save,
    person_requests,
    prodcmd,
    projectcmd,
    projects_raids,
    raid_plan,
    researchcmd,
    send_request,
    sent_requests,
    spy_ops,
    spy_plan,
    tech_view,
    templatecmd,
    tradecmd,
)
from hoi4_harness import savescan as S
from hoi4_harness.adapters import savegame as sg
from hoi4_harness.adapters import saveindex
from hoi4_harness.designs import read_own
from hoi4_harness.shared_read import read_shared
from test_637_real_saves import _first_difference

SAVES = os.environ.get("HOI4_REAL_SAVES", "")
MAJORS = ("GER", "SOV", "ENG")
LOTS = {name: {"lot": 8} for name in ("oil", "steel", "rubber", "aluminium", "tungsten", "chromium")}


def _saves() -> list[Path]:
    return sorted(Path(SAVES).glob("*.hoi4")) if SAVES and Path(SAVES).is_dir() else []


pytestmark = pytest.mark.skipif(not _saves(), reason="needs HOI4_REAL_SAVES (see the module's docstring)")

each_save = pytest.mark.parametrize("save", _saves(), ids=lambda p: p.stem)


def _data(x):
    """Dataclasses, named tuples, objects and containers as plain data, so that two readings
    compare field by field. A held copy of the save's text is left out (the texts are compared as
    they are), and so are timings."""
    if dataclasses.is_dataclass(x) and not isinstance(x, type):
        return {"<class>": type(x).__name__,
                **{f.name: _data(getattr(x, f.name)) for f in dataclasses.fields(x)
                   if f.name not in ("text", "seconds")}}
    if isinstance(x, tuple) and hasattr(x, "_fields"):
        return {"<class>": type(x).__name__, **{k: _data(getattr(x, k)) for k in x._fields}}
    if isinstance(x, dict):
        return {k if isinstance(k, (str, int, float, bool, tuple, type(None))) else repr(k): _data(v)
                for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [_data(v) for v in x]
    if isinstance(x, (set, frozenset)):
        return sorted((_data(v) for v in x), key=repr)
    if isinstance(x, (str, int, float, bool, bytes, type(None), Path)):
        return x
    if hasattr(x, "__dict__"):
        return {"<class>": type(x).__name__,
                **{k: _data(v) for k, v in vars(x).items() if k not in ("text", "seconds")}}
    return x


def _outcome(call):
    """What a reader gave as plain data, or what it raised."""
    try:
        return ("gave", _data(call()))
    except Exception as exc:                                    # noqa: BLE001 - compared, not hidden
        return ("raised", type(exc).__name__, str(exc)[:200])


#: ``{save: the readers that raised on both texts}``, for the run's last lines
RAISED: dict[str, list[str]] = {}


def _others(tag: str) -> list[str]:
    return [t for t in MAJORS if t != tag]


def _research(text: str, tag: str):
    block = S.SaveScan(text).country(tag, "technology") or {}
    return (tech_view.slots(block, text, researchcmd._country(text, tag)),      # noqa: SLF001
            tech_view._states(block))                                            # noqa: SLF001


def _raids_fed(text: str, tag: str):
    projects_raids.forget_raids()                           # each reading as the first of its process
    try:
        return projects_raids.feed_save(text, tag, None)
    finally:
        projects_raids.forget_raids()


#: ``what the reader is, and the call``: every function a route hands a save's text to.
READERS = {
    # an order's read: events, focus, doctrine (deskcmd)
    "the player": lambda text, tag: deskcmd.player(text),
    "the events that wait": lambda text, tag: deskcmd.pending_events(text),
    "whether it is whole": lambda text, tag: prodcmd.whole(text),
    "the focus tree's state": deskcmd.focus_state,
    "the doctrines' state": deskcmd.doctrine_state,
    # raids, wings and fleets (deskcmd.RaidRoute, AirNavyRoute and its standing pass)
    "the raids' world": raid_plan.world,
    "the wings' and fleets' world": airnavy_cmd.world,
    # production (linecmd, prodcmd, prod_ledger)
    "the industry": industry_save.read,
    # special projects (projectcmd, also its read of the newest save on disk)
    "the special projects": projectcmd.project_state,
    "the projects' day": lambda text, tag: projectcmd._day(tech_view.save_date(text)),    # noqa: SLF001
    # requests (requestcmd, send_request, sent_requests)
    "the requests' day": lambda text, tag: person_requests.save_date(text),
    "the requests that wait": person_requests.incoming,
    "the terms of the first requests": lambda text, tag: [
        person_requests.terms(text, tag, row.id) for row in person_requests.incoming(text, tag)[:5]],
    "what keeps a request back": lambda text, tag: [
        send_request.blocked(text, tag, other, kind)
        for other in _others(tag) for kind in sorted(send_request.KINDS)],
    "what became of a request": lambda text, tag: [
        sent_requests.outcome(text, tag, sent_requests.Sent(other, kind, "1936.01.02", 0.0))
        for other in _others(tag) for kind in ("military_access", "join_faction", "non_aggression_pact")],
    # research (researchcmd)
    "the research slots": _research,
    # spies (spycmd)
    "the spies' world": spy_plan.world,
    "the operations' board": spy_ops.board,
    # division templates (templatecmd)
    "the country's own designs": read_own,
    "the template order paid last": templatecmd.paid_in,
    "the templates in use": templatecmd.in_use,
    # trade (tradecmd)
    "the trade's enemies": tradecmd.enemies,
    "the trade's embargoes": tradecmd.embargoes,
    "the trade's day": lambda text, tag: tradecmd._full_date(text),             # noqa: SLF001
    "a trade's plan": lambda text, tag: [
        _outcome(lambda other=other, name=name: tradecmd.plan(
            {"resource": name, "country": other, "amount": 8}, text, tag, LOTS))
        for other in _others(tag) for name in ("oil", "steel")],
    # the raid warning (deskcmd.RaidRoute._saved)
    "the raids on us, fed": _raids_fed,
    "the raids' day": lambda text, tag: projects_raids.save_date(text),
    "the raids' picture": lambda text, tag: projects_raids.raid_snapshot(text, tag, None),
    "the bombs in stock": projects_raids.bomb_stock,
}


def _tags(text: str) -> list[str]:
    scan = S.SaveScan(text)
    one = os.environ.get("HOI4_REAL_COUNTRY", "").upper()
    return [one] if one else [tag for tag in MAJORS if scan.has_country(tag)]


def _first_other(a: str, b: str) -> str:
    """Where two texts part, without a character of either (a save's head names its player)."""
    if len(a) != len(b):
        return f"{len(a)} characters against {len(b)}"
    low, high = 0, len(a)
    while low < high:                                       # the first index at which they differ
        mid = (low + high) // 2
        if a[:mid + 1] == b[:mid + 1]:
            low = mid + 1
        else:
            high = mid
    return f"they differ from character {low} on"


def test_1553_at_least_six_real_saves_are_compared():
    assert len(_saves()) >= 6, "name a folder with six real saves or more"


@each_save
def test_1553_each_desk_reader_gives_what_it_gave_on_a_text_of_its_own(save, monkeypatch):
    sg.forget()
    # the two old readings: a plain open (the desk, production, projects, the ledger, the focus
    # picture) and the shared handle's bytes decoded for the reader alone (the raid warning, the
    # requests' outcome)
    own = save.read_text(encoding="utf-8", errors="replace")
    reads, decodes = sg.DISK_READS, sg.DECODES
    shared = sg.opened_text(save)
    assert shared == own, f"{save.name}: opened_text: {_first_other(shared, own)}"
    loose = sg.loose_text(save)
    alone = read_shared(save).replace(b"\r\n", b"\n").decode("utf-8", errors="replace")
    assert loose == alone, f"{save.name}: loose_text: {_first_other(loose, alone)}"
    del alone
    # one text for every reader of this version of the file, read and decoded once
    assert loose is shared and sg.read_text(save) is shared, save.name
    assert (sg.DISK_READS - reads, sg.DECODES - decodes) == (1, 1), save.name
    assert saveindex.of(shared) is not None, f"{save.name}: the shared text has no index"
    assert saveindex.of(own) is None, f"{save.name}: a text of the reader's own has an index"

    tags = _tags(shared)
    assert tags, f"{save.name}: none of {MAJORS} is in it"
    before = {(name, tag): _outcome(lambda call=call, tag=tag: call(own, tag))
              for tag in tags for name, call in READERS.items()}
    after = {(name, tag): _outcome(lambda call=call, tag=tag: call(shared, tag))
             for tag in tags for name, call in READERS.items()}
    other = [f"{name} ({tag}): {_first_difference(after[name, tag], before[name, tag]) or 'differs'}"
             for name, tag in before if after[name, tag] != before[name, tag]]
    assert not other, f"{save.name}: " + "; ".join(other)[:1500]
    # a reader that raised on both gave nothing to compare: at most the ones that need the game's
    # own files, and never a whole group
    gave = {name for (name, _tag), got in after.items() if got[0] == "gave"}
    RAISED[save.stem] = [f"{name} ({tag}): {got[1]}: {got[2][:90]}"
                         for (name, tag), got in after.items() if got[0] != "gave"]
    assert len(gave) >= len(READERS) - 3, (
        f"{save.name}: these raised for every country: "
        + "; ".join(f"{name}: {after[name, tags[0]][1:]}" for name in READERS if name not in gave)[:1500])

    # the focus picture reads the file itself (decisions.save_focus)
    def focus(tag: str):
        got = decisions.save_focus(save, tag)
        return None if got is None else (list(got), got.progress, got.saved)

    for tag in tags:
        new = _outcome(lambda tag=tag: focus(tag))
        with monkeypatch.context() as patch:
            patch.setattr(sg, "opened_text", lambda path: Path(path).read_text(encoding="utf-8",
                                                                               errors="replace"))
            old = _outcome(lambda tag=tag: focus(tag))
        assert new == old, f"{save.name}: the focus picture ({tag}): {_first_difference(new, old)}"
        assert new[0] == "gave" and new[1] is not None, f"{save.name}: no focus picture of {tag}: {new}"
    sg.forget()


def test_1553_zz_the_readers_that_raised_on_both_texts_are_said(capsys):
    """Not a comparison: the list of what could not be compared, for the one who runs this."""
    with capsys.disabled():
        for save, rows in RAISED.items():
            print(f"\n{save}: {len(rows)} raised on both texts" + "".join(f"\n  {row}" for row in rows))
