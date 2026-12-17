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
