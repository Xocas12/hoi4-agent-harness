"""#620: once the tree had built, ``look view=file`` saw only the tree's own in-memory pages, so
the pages other writers put in the tree folder (the production ledger's views/production.md,
#570) answered "no file" for the rest of the session (rehearsal 10 S1, 1940-11)."""

from __future__ import annotations

from hoi4_harness import world_file as WF


def _tree(tmp_path):
    tree = WF.WorldFile(tmp_path / "w", "GER", "HAI")
    out = tmp_path / "w"
    (out / "views").mkdir(parents=True, exist_ok=True)
    (out / "views" / "production.md").write_text("# Production over the war (GER)\nledger page\n",
                                                 encoding="utf-8")
    # What a build leaves in memory (INDEX.md and a page), with a stale copy of one on disk.
    tree._texts = {"INDEX.md": "# Index\n", "you/research.md": "# Research, built\n"}
    (out / "you").mkdir(parents=True, exist_ok=True)
    (out / "you" / "research.md").write_text("# Research, old copy\n", encoding="utf-8")
    return tree


def test_620_a_ledger_page_opens_after_the_tree_built(tmp_path):
    tree = _tree(tmp_path)
    for ident in ("views/production.md", "production.md"):
        out = tree.file(ident)
        assert "error" not in out, out
        assert out["id"] == "views/production.md" and "ledger page" in out["text"]


def test_620_paths_list_both_kinds_once(tmp_path):
    paths = _tree(tmp_path).paths()
    assert "views/production.md" in paths and "INDEX.md" in paths
    assert paths.count("you/research.md") == 1


def test_620_the_built_page_wins_over_its_copy_on_disk(tmp_path):
    out = _tree(tmp_path).file("you/research.md")
    assert "built" in out["text"] and "old copy" not in out["text"]
