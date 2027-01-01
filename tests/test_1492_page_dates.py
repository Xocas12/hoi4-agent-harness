"""#1492: a page built from a save says that save's date, and its age shows where the model looks.

A registered page's header said "as of" the build's date: the newer of the log's and the save's.
A page built on a log pass 35 game days after its save said "as of" today with that save's data.
"""

from __future__ import annotations

from types import SimpleNamespace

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
    w = WF.WorldFile(tmp_path / "tree", "GER", "HAI")
    w._texts["dlc/mio.md"] = page
    w.today = "1942-05-27"
    got = w.file("dlc/mio.md")
    assert got["text"].startswith("AS OF 1942-04-27") and got["stale"].startswith("AS OF")


def test_1492_the_index_shows_a_pages_save_and_its_age(tmp_path, monkeypatch):
    monkeypatch.setattr(WF, "alerts", lambda src: [])
    w = WF.WorldFile(tmp_path / "tree", "GER", "HAI")
    w.refresh()
    src = SimpleNamespace(name=lambda t: t, save_date="1942-04-27", log_date="1942-05-27",
                          date="1942-05-27", log_date_any="1942-05-27", state=None, alerts=[], notes=[],
                          problems=[], watched=lambda: [], other_label=lambda: "", plain=lambda t: t)
    sec = WF.Section("dlc/mio.md", "MIO", "the MIOs", "page", "1942-05-27", ["body"], save_of="1942-04-27")
    texts = {"dlc/mio.md": sec.text(), WF.CHANGES: "x"}
    index = w._index(src, [sec], texts, {})
    row = next(line for line in index.splitlines() if line.startswith("dlc/mio.md"))
    assert "| page 1942-05-27, save of 1942-04-27 (30 days old) |" in row
    assert '"save of" names the save a page was built from' in index
