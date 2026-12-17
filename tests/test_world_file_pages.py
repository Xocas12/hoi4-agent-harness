"""Registered pages (world_file.register_page) and PageContext.save_text: review of
prog/t1-fog-tree findings 6 and 7."""

from __future__ import annotations

import importlib
import threading
from types import SimpleNamespace

import pytest

from hoi4_harness import world_file as WF


@pytest.fixture
def pages():
    before = dict(WF._PAGES)
    loaded = {"done": WF._PAGES_LOADED["done"], "errors": dict(WF._PAGES_LOADED["errors"])}
    WF._PAGES.clear()
    WF._PAGES_LOADED["done"] = True
    yield WF._PAGES
    WF._PAGES.clear()
    WF._PAGES.update(before)
    WF._PAGES_LOADED.update(loaded)


def test_a_folderless_page_cannot_overwrite_core_pages(pages):
    WF.register_page("navy.md", lambda ctx: {"navy.md": "# Navy\nships", "INDEX.md": "# hijack",
                                             "you/brief.md": "# hijack"})
    WF.register_page("fronts/", lambda ctx: {"fronts/GER.md": "# GER\nfront",
                                             "fronts/../INDEX.md": "# hijack", "events.md": "# x"})
    got = {s.path: s for s in WF.page_sections(SimpleNamespace(date="1941-05-12"),
                                              reserved={"you/brief.md"})}
    assert "navy.md" in got and "fronts/GER.md" in got
    assert not {"INDEX.md", "you/brief.md", "events.md", "fronts/../INDEX.md"} & set(got)
    refused = [s for p, s in got.items() if p.startswith("errors/")]
    assert len(refused) == 2 and all(not s.ok for s in refused)
    assert "INDEX.md" in " ".join(refused[0].lines + refused[1].lines)


def test_a_page_may_not_take_a_built_in_path_even_inside_its_folder(pages):
    WF.register_page("you/extra.md", lambda ctx: {"you/brief.md": "# hijack", "you/extra.md": "# ok"})
    got = {s.path for s in WF.page_sections(SimpleNamespace(date=""), reserved={"you/brief.md"})}
    assert "you/extra.md" in got and "you/brief.md" not in got


def test_only_the_page_module_missing_is_not_installed(monkeypatch):
    real = importlib.import_module

    def fake(name, *a, **k):
        if name.endswith(".absent_page"):
            raise ModuleNotFoundError(f"No module named {name!r}", name=name)
        if name.endswith(".buggy_page"):
            raise ModuleNotFoundError("No module named 'shapelyy'", name="shapelyy")
        return real(name, *a, **k)

    monkeypatch.setattr(importlib, "import_module", fake)
    monkeypatch.setattr(WF, "PAGE_MODULES", ("absent_page", "buggy_page"))
    monkeypatch.setitem(WF._PAGES_LOADED, "done", False)
    monkeypatch.setitem(WF._PAGES_LOADED, "errors", {})
    errors = WF.load_pages()
    assert errors["absent_page"] == "not installed (absent_page)"
    assert "not installed" not in errors["buggy_page"] and "shapelyy" in errors["buggy_page"]


def test_save_text_is_read_once_per_save_through_savegame_and_counted(tmp_path):
    save = tmp_path / "autosave.hoi4"
    save.write_bytes("HOI4txt\nname=\"Divisi\xf3n\"\n".encode("cp1252"))   # not valid UTF-8
    holder = SimpleNamespace(_lock=threading.RLock(), _save_text=None, save_reads=0)
    read = WF.WorldFile._save_text_for.__get__(holder)
    src = SimpleNamespace(me="SWE", player="GER", world=SimpleNamespace(path=save), pic=None,
                          public=None, state=None, ledger={}, date="", save_date="", log_date="",
                          log_date_any="", problems=[])
    for _ in range(3):                                     # three builds, three contexts
        ctx = WF.PageContext(src, text_source=read)
        assert "Divisi\xf3n" in ctx.save_text and "\ufffd" not in ctx.save_text
    assert holder.save_reads == 1
    save.write_bytes(b"HOI4txt\nname=\"x\"\n")             # the next autosave
    assert WF.PageContext(src, text_source=read).save_text.endswith('name="x"\n')
    assert holder.save_reads == 2


def test_a_registered_page_over_the_page_size_is_split_like_a_built_in_one(pages):
    """dlc/peace.md came to 15,500 characters on the real 1941 save: one Read must stay one look."""
    body = "\n".join(f"- line {i:04d} " + "x" * 80 for i in range(200))
    WF.register_page("dlc/peace.md", lambda ctx: "# Peace\n" + body)
    got = {s.path: s for s in WF.page_sections(SimpleNamespace(date="1941-05-12"))}
    assert set(got) == {"dlc/peace.md", "dlc/peace-2.md"}
    assert all(len(s.text()) <= WF.PAGE_CHARS for s in got.values())
    assert "(continued in dlc/peace-2.md)" in got["dlc/peace.md"].lines[-1]
    assert sum(len(s.lines) for s in got.values()) == 201          # every line kept, + the pointer


def test_a_countrys_wars_are_named_once_with_the_day_each_began():
    facts = ["Canada (CAN) at war with Mexico (MEX) (since 1941.1.9)",
             "Mexico (MEX) at war with Brittany (BRI) (since 1941.1.10)",
             "Peru (PRU) at war with Mexico (MEX) (since 1941.1.9)",
             "Mexico (MEX) embargoes United States (USA)",
             "Peru (PRU) at war with Chile (CHL) (since 1940.2.1)"]
    days, rest = WF._war_days("MEX", facts)
    assert days == {"CAN": "1941.1.9", "BRI": "1941.1.10", "PRU": "1941.1.9"}
    assert rest == [facts[3], facts[4]]                       # other facts as they were
    c = SimpleNamespace(name=lambda t: {"CAN": "Canada (CAN)", "BRI": "Brittany (BRI)"}.get(t, t))
    assert WF._war_list(c, ["CAN", "BRI", "PRU", "XXX"], days, named=2) == (
        "Canada (CAN) since 1941.1.9, Brittany (BRI) since 1941.1.10, "
        "and 2 more: PRU since 1941.1.9, XXX")
    assert WF._war_list(c, [], {}) == "nobody"
    faction = ("faction comintern (communism), led by Mexico (MEX): Mexico (MEX), Peru (PRU), "
               "Nation Française (D08, fascism; broke from FRA)")
    assert WF._war_days("MEX", [faction])[1] == [
        "faction comintern (communism), led by Mexico (MEX), 3 members (world/factions.md lists them)"]


def test_where_a_page_is_cut_does_not_depend_on_how_wide_its_numbers_came_out():
    """A Tier B page is cut at its budget; if a wider fogged range pushed the last line out, the
    line's presence would tell something of the true value (the real-save leak scan, SIK)."""
    head = ["x" * 60] * 21 + ["y" * 35]           # 1,317 characters: the cut falls next
    narrow = WF._fit([*head, "divisions: ~2 | factories: 1-2/0-1/~0", "short page: look"], 1500, "SIK")
    wide = WF._fit([*head, "divisions: 120-340 | factories: 118-125/111-116/~20", "short page: look"],
                   1500, "SIK")
    assert len(narrow) == len(wide)
    assert [ln.startswith("(page cut") for ln in narrow] == [ln.startswith("(page cut") for ln in wide]
