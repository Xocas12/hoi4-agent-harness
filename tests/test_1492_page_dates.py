"""#1492: a page built from a save says that save's date, and its age shows where the model looks.

A registered page's header said "as of" the build's date: the newer of the log's and the save's.
A page built on a log pass 35 game days after its save said "as of" today with that save's data.
"""

from __future__ import annotations

import re
from types import SimpleNamespace

import pytest

from hoi4_harness import world_file as WF


def test_1492_a_section_from_an_older_save_names_that_save_in_its_header():
    sec = WF.Section("dlc/mio.md", "MIO", "what", "page", "1942-05-27", ["line"], save_of="1942-04-27")
    head = sec.text().splitlines()[1]
    assert head == "source: page | as of 1942-05-27 | save of 1942-04-27 | file: dlc/mio.md"
    same = WF.Section("dlc/mio.md", "MIO", "what", "page", "1942-05-27", ["line"], save_of="1942-05-27")
    assert "save of" not in same.text()
    assert "save of" not in WF.Section("a.md", "A", "w", "log", "1942-05-27", []).text()


def test_1492_a_registered_page_carries_the_date_of_the_save_it_was_built_from(monkeypatch):
    monkeypatch.setattr(WF, "load_pages", lambda: None)
    monkeypatch.setattr(WF, "_PAGES", {"dlc/test.md": lambda ctx: "# Test\nbody\n"})
    ctx = SimpleNamespace(date="1942-05-27", save_date="1942-04-27")
    (sec,) = WF.page_sections(ctx)
    assert sec.save_of == "1942-04-27" and "| save of 1942-04-27 |" in sec.text()
    fresh = SimpleNamespace(date="1942-05-27", save_date="1942-05-27")
    # a page module imported while the first call rendered registers its pages: start again
    monkeypatch.setattr(WF, "_PAGES", {"dlc/test.md": lambda ctx: "# Test\nbody\n"})
    (sec,) = WF.page_sections(fresh)
    assert sec.save_of == "" and "save of" not in sec.text()


def test_1492_a_long_page_keeps_its_save_date_in_every_part():
    sec = WF.Section("dlc/mio.md", "MIO", "w", "page", "1942-05-27", ["x" * 200] * 200,
                     save_of="1942-04-27")
    parts = WF.split_long(sec)
    assert len(parts) > 1 and all(p.save_of == "1942-04-27" for p in parts)


def test_1492_the_age_is_the_saves_and_look_shows_it_above_the_text(tmp_path):
    page = "# MIO\nsource: page | as of 1942-05-27 | save of 1942-04-27 | file: dlc/mio.md\n\nbody\n"
    assert WF.page_asof(page) == "1942-04-27"
    assert WF.age_note(page, "1942-04-29") == ""                        # within OLD_DAYS
    note = WF.age_note(page, "1942-05-27")
    assert note.startswith("AS OF 1942-04-27: built from the save of 1942-04-27, 30 game days")
    assert WF.age_note(page, "1942-07-27").startswith("STALE PAGE: as of 1942-04-27")
    plain = "# MIO\nsource: save | as of 1942-04-27 | file: you/mio.md\n\nbody\n"
    assert WF.age_note(plain, "1942-05-27") == ""                       # its "as of" says it
    w = WF.WorldFile(tmp_path / "tree", "GER", "HAI")
    w._texts["dlc/mio.md"] = page
    w.today = "1942-05-27"
    got = w.file("dlc/mio.md")
    assert got["text"].startswith("AS OF 1942-04-27") and got["stale"].startswith("AS OF")


def test_1492_the_index_shows_a_pages_save_and_its_age(tmp_path, monkeypatch):
    monkeypatch.setattr(WF, "alerts", lambda src: [])
    w = WF.WorldFile(tmp_path / "tree", "GER", "HAI")
    w.refresh()
    src = SimpleNamespace(name=lambda t: t, save_date="1942-05-20", log_date="1942-05-27",
                          date="1942-05-27", log_date_any="1942-05-27", state=None, alerts=[], notes=[],
                          problems=[], watched=lambda: [], other_label=lambda: "", plain=lambda t: t)
    sec = WF.Section("dlc/mio.md", "MIO", "the MIOs", "page", "1942-05-27", ["body"], save_of="1942-04-27")
    texts = {"dlc/mio.md": sec.text(), WF.CHANGES: "x"}
    index = w._index(src, [sec], texts, {})
    row = next(line for line in index.splitlines() if line.startswith("dlc/mio.md"))
    assert "| page 1942-05-27, save of 1942-04-27 (30 days old) |" in row
    assert '"save of" names the older save a page was built from' in index
    # a page from the SAVE sections' own save: the Freshness line says its date, the row does not
    same = WF.Section("dlc/mio.md", "MIO", "the MIOs", "page", "1942-05-27", ["body"], save_of="1942-05-20")
    index = w._index(src, [same], {"dlc/mio.md": same.text(), WF.CHANGES: "x"}, {})
    row = next(line for line in index.splitlines() if line.startswith("dlc/mio.md"))
    assert "save of" not in row and "days old" not in row


@pytest.mark.parametrize("save_of, mark", [("1942-04-27", "(30 days old)"),
                                            ("1942-04-01", "(STALE: 56 days old)")])
def test_1492_the_date_notes_do_not_cut_the_index_short(tmp_path, monkeypatch, save_of, mark):
    """U1459 1942-04-05: the index sat just under 6,000 characters, and the longer Files heading
    cut its last paragraph ("How to look") off. The date notes do not count against the cap."""
    monkeypatch.setattr(WF, "alerts", lambda src: [])
    w = WF.WorldFile(tmp_path / "tree", "GER", "HAI")
    w.refresh()
    src = SimpleNamespace(name=lambda t: t, save_date="1942-05-20", log_date="1942-05-27",
                          date="1942-05-27", log_date_any="1942-05-27", state=None, alerts=[], notes=[],
                          problems=[], watched=lambda: [], other_label=lambda: "", plain=lambda t: t)

    def index(secs):
        texts = {s.path: s.text() for s in secs} | {WF.CHANGES: "x"}
        return w._index(src, secs, texts, {})

    mio = WF.Section("dlc/mio.md", "MIO", "m", "page", "1942-05-27", ["body"])
    rows = []
    while len(index(rows + [mio])) < WF.INDEX_CHARS - 200 and len(rows) < 200:
        rows.append(WF.Section(f"you/s{len(rows):02d}.md", "S", "w" * 30, "save", "1942-04-27", ["body"]))
    for fill in range(1, 400):       # under the cap, the heading's note aside
        if len(index(rows + [mio])) - len(WF.DATES_NOTE) >= WF.INDEX_CHARS - 8:
            break
        rows[0] = WF.Section("you/s00.md", "S", "w" * (30 + fill), "save", "1942-04-27", ["body"])
    plain = index(rows + [mio])
    assert "## How to look" in plain and "index cut" not in plain
    mio.save_of = save_of
    dated = index(rows + [mio])
    assert f"save of {save_of} {mark}" in dated and len(dated) > WF.INDEX_CHARS
    assert "## How to look" in dated and "index cut" not in dated
    # the same index but for the note and the MIO row (its header, so its ~tokens, grew too)
    def rest(text):
        return re.sub(r"^dlc/mio\.md .*$", "", text.replace(WF.DATES_NOTE, ""), flags=re.M)
    assert rest(dated) == rest(plain)


def test_1492_a_date_note_past_the_cut_does_not_move_the_cut(tmp_path, monkeypatch):
    """U1459 1942-05-29 ENG: a row past the cut grew a STALE mark by its save's date, and the
    room it was given let one more row in than the index had without the notes."""
    monkeypatch.setattr(WF, "alerts", lambda src: [])
    w = WF.WorldFile(tmp_path / "tree", "GER", "HAI")
    w.refresh()
    src = SimpleNamespace(name=lambda t: t, save_date="1942-05-20", log_date="1942-05-27",
                          date="1942-05-27", log_date_any="1942-05-27", state=None, alerts=[], notes=[],
                          problems=[], watched=lambda: [], other_label=lambda: "", plain=lambda t: t)
    rows = [WF.Section(f"you/s{i:03d}.md", "S", "w" * 30, "save", "1942-04-27", ["body"]) for i in range(150)]
    late = [WF.Section(f"dlc/p{i}.md", "P", "p", "page", "1942-05-27", ["body"]) for i in range(5)]

    def lines(secs):
        texts = {s.path: s.text() for s in secs} | {WF.CHANGES: "x"}
        return [line.split(" |")[0] for line in w._index(src, secs, texts, {}).splitlines()]

    plain = lines(rows + late)
    assert "(index cut at 6,000 characters)" in plain and not any(p.startswith("dlc/p") for p in plain)
    for sec in late:
        sec.save_of = "1942-04-01"                         # STALE by its save, past the cut
    assert lines(rows + late) == plain
