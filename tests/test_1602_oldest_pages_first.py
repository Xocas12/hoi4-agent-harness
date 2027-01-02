"""#1602: a page round begins with the page rendered from the oldest save.

A round ends when the picture moves on to another save, and the next round always began with the
first page again. In run U1599A one page of SOV's tree stood for 42 game days that way.
"""

from __future__ import annotations

from test_1492_pages_after import _tree, pages, trees  # noqa: F401 - fixtures

NAMES = [f"dlc/{c}.md" for c in "abcdef"]


class Rounds:
    """A tree whose picture moves on once ``room`` pages of a round are rendered."""

    def __init__(self, tree, table, room):
        self.tree, self.room, self.at, self.day, self.order = tree, room, {}, 0, []
        self.key = None
        tree._observer = self
        for name in NAMES:
            table[name] = self._page(name)

    @property
    def _key(self):
        return self.key

    def _page(self, name):
        def render(ctx):
            self.order.append(name)
            if len(self.order) > self.room:
                self.key = "the next save"                  # this page is dropped
            return f"# {name}\nfrom {ctx.save_date}\n"
        return render

    def round(self):
        self.day += 1
        self.key, self.order = ("autosave.hoi4", self.day), []
        ctx = self.ctx
        ctx.save_date = f"1942-04-{self.day:02d}"
        job = (ctx, set(), self.key)
        self.tree._page_job = job
        self.tree._run_pages(job)
        for name in self.order[:self.room]:
            self.at[name] = self.day


def _rounds(tmp_path, trees, pages, room):  # noqa: F811
    tree = _tree(tmp_path, trees, "after")
    ctx = tree._context(tree.read())
    r = Rounds(tree, pages, room)
    r.ctx = ctx
    return r


def test_1602_no_page_is_passed_over_when_every_round_is_cut_short(tmp_path, pages, trees):  # noqa: F811
    r = _rounds(tmp_path, trees, pages, 2)                  # each save leaves room for 2 of 6 pages
    for n in range(1, 13):
        r.round()
        if n >= 3:
            assert set(r.at) == set(NAMES)
            assert n - min(r.at.values()) <= 2              # was: c to f never rendered
    text = (tmp_path / "tree" / "dlc" / "f.md").read_text(encoding="utf-8")
    assert "from 1942-04-12" in text


def test_1602_a_page_asked_for_is_still_first_and_a_full_round_keeps_the_order(tmp_path, pages, trees):  # noqa: F811
    r = _rounds(tmp_path, trees, pages, 99)
    r.round()
    assert r.order == NAMES
    r.round()
    assert r.order == NAMES
    r.room = 2
    r.round()                                               # a and b are newer than the others
    r.tree._page_of["dlc/b.md"] = "dlc/b.md"
    r.tree.want_page("dlc/b.md")
    r.room = 99
    r.round()
    assert r.order == ["dlc/b.md", "dlc/c.md", "dlc/d.md", "dlc/e.md", "dlc/f.md", "dlc/a.md"]


def test_1602_an_earlier_save_loaded_starts_the_order_anew(tmp_path, pages, trees, monkeypatch):  # noqa: F811
    r = _rounds(tmp_path, trees, pages, 99)
    r.round()
    assert r.tree._page_save
    r.tree._observer = None
    r.tree.pages = "now"
    monkeypatch.setattr(r.tree, "_rewound", lambda src: True)
    r.tree.build(r.tree.read())
    assert r.tree._page_save == {}
