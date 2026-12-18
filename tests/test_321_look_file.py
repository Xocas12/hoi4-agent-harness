"""#321 item 5: POL's ``look`` with view ``file`` (19 refusals on 12-17, 17 POL + 2 GER). INDEX.md,
which every turn reads, tells the model to open files with {"view": "file", ...}, and only the
world tree's lookup serves that view; the responder wired ``look`` to the sight's live lookup,
which knows only the game screens. ``look`` now goes through the tree (once it exists), and the
tool description and the refusals name the tree's views."""

from __future__ import annotations

from types import SimpleNamespace

from hoi4_harness import tools, world
from hoi4_harness import world_file as WF
from test_baked_chat import World

LIVE_ERROR = {"error": "unknown view 'file': divisions, battles, fronts, state, country, borders"}


class Sight:
    """The live lookup as BakedSight has it (game screens only), and a tree made later."""

    def __init__(self):
        self.tree = None
        self.live = []
        self.watch = SimpleNamespace(news=list)

    def on_log_lines(self, lines):
        return []

    def lookup(self, view, ident):
        self.live.append(view)
        if view == "divisions":
            return {"view": "divisions", "divisions": []}
        return dict(LIVE_ERROR) if view == "file" else {"error": f"unknown view {view!r}: divisions"}


class Tree:
    def __init__(self, sight):
        self.sight = sight

    def lookup(self, view, ident):
        if view == "file":
            return {"view": "file", "id": ident, "text": "# World file: you play Poland"}
        return self.sight.lookup(view, ident)


def test_321_look_file_opens_the_tree_made_after_the_responder(tmp_path, monkeypatch):
    w = World(tmp_path, monkeypatch, llm=("POL", "GER"), person=None)
    sight = Sight()
    pol = w.responder("POL", sight=sight)
    before = pol.chat_host.call("look", {"view": "file", "id": "INDEX.md"})
    assert before.is_error                              # no tree yet: the live lookup answers
    sight.tree = Tree(sight)                            # the first save is read
    for host in (pol.chat_host, pol.plan_host):
        out = host.call("look", {"view": "file", "id": "INDEX.md"})
        assert not out.is_error, out.text
        assert "INDEX.md" in out.text and "you play Poland" in out.text
    out = pol.plan_host.call("look", {"view": "divisions"})
    assert not out.is_error and sight.live[-1] == "divisions"      # the screens still answer


def test_321_the_look_tool_says_how_to_open_a_file():
    spec = next(s for s in tools.order_specs("POL") if s.name == "look")
    assert "view=file id=<path>" in spec.description and "find id=<word>" in spec.description
    assert "not a file in the tree" not in spec.description


def test_321_an_unknown_view_points_at_the_tree(tmp_path):
    tree = WF.WorldFile(tmp_path / "w", "POL", "GER",
                        fallback=lambda view, ident: {"error": f"unknown view {view!r}: divisions"})
    out = tree.lookup("regions", None)
    assert "file id=<path>" in out["error"] and "find id=<word>" in out["error"]
    assert "unknown view 'regions'" in out["error"] and "divisions" in out["error"]


def test_321_the_save_views_refusal_names_the_files():
    err = world.query(SimpleNamespace(), "file", "INDEX.md")["error"]
    assert err.startswith("unknown view 'file': divisions")
    assert "files (INDEX.md names them): Read them" in err
