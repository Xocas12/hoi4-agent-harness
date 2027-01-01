"""#1492: the sections first, the pages after, on a thread of their own.

A build after a new save rendered every registered page before it published anything: 100 to
450 s at war (U1459), and the next save waited behind it. With ``pages="after"`` the build
publishes the sections and the pages already rendered, and a worker renders the pages one at a
time, a page opened while old first. A page is rendered from one build's context and published
only when the save it was built from is still the picture's.
"""

from __future__ import annotations

import threading
import time

import pytest

from hoi4_harness import world_file as WF


@pytest.fixture
def pages(monkeypatch):
    """Registered pages of the test's own: name -> render."""
    table: dict = {}
    monkeypatch.setattr(WF, "load_pages", lambda: {})
    monkeypatch.setattr(WF, "_PAGES", table)
    return table


@pytest.fixture
def trees():
    made = []
    yield made
    for tree in made:
        tree.stop()


def _tree(tmp_path, trees, mode, name="tree"):
    tree = WF.WorldFile(tmp_path / name, "GER", "HAI", pages=mode)
    trees.append(tree)
    return tree


def _wait(cond, timeout=20.0):
    end = time.time() + timeout
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.02)
    return False


def test_1492_the_build_publishes_before_a_slow_page_is_rendered(tmp_path, pages, trees):
    gate = threading.Event()

    def slow(ctx):
        gate.wait(20)
        return "# Slow\nthe slow page\n"

    pages["dlc/slow.md"] = slow
    tree = _tree(tmp_path, trees, "after")
    started = time.time()
    tree.refresh()
    assert time.time() - started < 10                      # did not wait for the page
    assert (tmp_path / "tree" / WF.INDEX).exists()
    assert not (tmp_path / "tree" / "dlc" / "slow.md").exists()
    gate.set()
    assert _wait(lambda: (tmp_path / "tree" / "dlc" / "slow.md").exists())
    assert _wait(lambda: "dlc/slow.md" in (tmp_path / "tree" / WF.INDEX).read_text(encoding="utf-8"))


def test_1492_pages_rendered_after_are_the_pages_rendered_in_the_build(tmp_path, pages, trees):
    pages["dlc/a.md"] = lambda ctx: "# A\nline a\n"
    pages["dlc/b.md"] = lambda ctx: {"dlc/b.md": "# B\nline b\n", "dlc/b_more.md": "# B2\nmore\n"}
    now = _tree(tmp_path, trees, "now", "now")
    after = _tree(tmp_path, trees, "after", "after")
    now.refresh()
    after.refresh()
    names = ("dlc/a.md", "dlc/b.md", "dlc/b_more.md")
    want = {p: (tmp_path / "now" / p).read_text(encoding="utf-8") for p in names}
    assert _wait(lambda: all((tmp_path / "after" / p).exists() for p in want))
    assert {p: (tmp_path / "after" / p).read_text(encoding="utf-8") for p in want} == want


def test_1492_a_page_opened_while_old_is_rendered_next(tmp_path, pages, trees):
    order, gate, inside = [], threading.Event(), threading.Event()

    def page(name, block=False):
        def render(ctx):
            if block:
                inside.set()
                gate.wait(20)
            order.append(name)
            return f"# {name}\n{name}\n"
        return render

    pages["dlc/a.md"] = page("a", block=True)
    pages["dlc/b.md"] = page("b")
    pages["dlc/c.md"] = page("c")
    tree = _tree(tmp_path, trees, "after")
    tree.refresh()
    gate.set()
    assert _wait(lambda: len(order) == 3)
    order.clear()
    gate.clear()
    inside.clear()
    tree.refresh()                                         # a second round: a first again
    assert inside.wait(20)
    tree.want_page("dlc/c.md")                             # opened while a renders
    gate.set()
    assert _wait(lambda: len(order) == 3)
    assert order == ["a", "c", "b"]


def test_1492_a_page_rendered_while_the_save_changed_is_not_published(tmp_path, pages, trees):
    class Observer:
        _key = ("autosave.hoi4", 1.0)

    def moving(ctx):
        Observer._key = ("autosave.hoi4", 2.0)             # the next save came in meanwhile
        return "# Moving\nfrom the first save\n"

    pages["dlc/moving.md"] = moving
    tree = _tree(tmp_path, trees, "after")
    ctx = tree._context(tree.read())                       # read with the tree's own observer
    tree._observer = Observer()
    job = (ctx, set(), Observer._key)
    tree._page_job = job
    assert tree._run_pages(job) is False
    assert not (tmp_path / "tree" / "dlc" / "moving.md").exists()
    assert "dlc/moving.md" not in tree._texts


def test_1492_the_index_lists_the_pages_in_their_order_whatever_order_they_rendered(tmp_path, pages, trees):
    """U1459 1942-05-29: dlc/peace.md rendered last moved its rows to the end of the INDEX, past
    the 6,000-character cut. The rows keep the order a build renders the pages in."""
    for name in ("a", "b", "c"):
        pages[f"dlc/{name}.md"] = (lambda n: lambda ctx: f"# {n}\n{n}\n")(name)
    now = _tree(tmp_path, trees, "now", "now")
    now.refresh()
    after = _tree(tmp_path, trees, "after", "after")
    after.refresh()
    assert _wait(lambda: after._page_job is None)
    for rel in ("dlc/c.md", "dlc/b.md"):                   # c then b rendered first, a last
        after._publish_page(rel, after._page_secs[rel])
    after._publish_page("dlc/a.md", after._page_secs["dlc/a.md"])

    def rows(text):
        return [line.split(" |")[0] for line in text.splitlines() if line.startswith("dlc/")]

    after._write_index()
    assert rows(after.text()) == rows(now.text()) == ["dlc/a.md", "dlc/b.md", "dlc/c.md"]
    after.refresh()                                        # a build with the pages held
    assert rows(after.text()) == ["dlc/a.md", "dlc/b.md", "dlc/c.md"]
