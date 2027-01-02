"""#1632: a build writes its sections before the alert detectors run.

The detectors, with the heavy turn handed on between them, kept finished sections from their
reader for up to two minutes in a war. No section holds an alert, so nothing in a file waits for
them. Every build still has its own run of the detectors.
"""

from __future__ import annotations

import collections
from types import SimpleNamespace

import pytest

from hoi4_harness import alerts as A
from hoi4_harness import world as W
from hoi4_harness import world_file as WF
from hoi4_harness.responder import Responder
from test_1492_pages_after import _tree, pages, trees  # noqa: F401 - fixtures


@pytest.fixture
def detectors(monkeypatch):
    """The registered detectors: the test's own and no other."""
    table: list = []
    monkeypatch.setattr(A, "_detectors", table)
    return table


@pytest.mark.parametrize("mode", ["after", "now"])
def test_1632_the_sections_are_on_disk_when_a_detector_runs(tmp_path, pages, trees, detectors, mode):  # noqa: F811
    tree, seen = _tree(tmp_path, trees, mode), []

    def look(prev, ctx):
        index = tmp_path / "tree" / WF.INDEX
        seen.append((index.exists() and f"build {len(seen) + 1} " in index.read_text(encoding="utf-8"),
                     getattr(tree.last, "generation", None)))

    detectors.append(("look", look))
    tree.refresh()
    assert seen == [(True, 1)]


def test_1632_every_build_runs_the_detectors_over_the_last_and_itself(tmp_path, pages, trees, detectors):  # noqa: F811
    tree, pairs = _tree(tmp_path, trees, "after"), []
    detectors.append(("pair", lambda prev, ctx: pairs.append((prev, ctx)) or [
        A.Alert("t", A.WAKE, "GER", f"alert {len(pairs)}", "", f"k{len(pairs)}")]))
    for n in range(1, 4):
        tree.refresh()
        assert [a.text for a in tree.alerts] == [f"alert {n}"]      # out when the build returns
    assert pairs[0][0] is None
    assert [p for p, _ in pairs[1:]] == [c for _, c in pairs[:-1]]
    assert len(tree.alert_runs) == 3


def test_1632_a_build_overtaken_in_its_detectors_leaves_the_newer_pages(tmp_path, pages, trees,  # noqa: F811
                                                                       detectors, monkeypatch):
    tree, queued, runs = _tree(tmp_path, trees, "after"), [], []
    monkeypatch.setattr(tree, "_queue_pages", lambda ctx, base: queued.append(ctx))

    def slow(prev, ctx):
        runs.append(ctx)
        if len(runs) == 1:
            tree.refresh()                      # the turn handed on: another thread's whole build
        return []

    detectors.append(("slow", slow))
    tree.refresh()
    assert len(runs) == 2                       # the older build's detectors and the newer one's
    assert queued == [runs[1]]                  # the newer build's pages, and not the older's after them
    assert len(tree.alert_runs) == 2


def test_1632_the_log_says_when_each_builds_alerts_were_out(tmp_path, pages, trees, detectors):  # noqa: F811
    said: list[str] = []
    tree = SimpleNamespace(last=None, last_pages=None, today="", alert_runs=collections.deque([
        WF.AlertRun(12, "1942-04-05", "1942-03-31", 8.0, 109.4, 61.7),
        WF.AlertRun(13, "1942-04-08", "", 2.0, 0.1)]))
    me = SimpleNamespace(tag="SOV", sight=SimpleNamespace(tree=tree), _log=said.append,
                         _now_date=lambda: "1942-04-08")
    Responder._tree_health(me)
    got = [x for x in said if "alerts of build" in x]
    assert got == [
        "responder SOV: world tree: alerts of build 12 for 1942-04-05 (save of 1942-03-31) out in "
        "117.4 s: build 8.0 s, detectors 109.4 s (heavy turn 61.7 s)",
        "responder SOV: world tree: alerts of build 13 for 1942-04-08 out in 2.1 s: build 2.0 s, "
        "detectors 0.1 s (heavy turn 0.0 s)"]
    Responder._tree_health(me)
    assert [x for x in said if "alerts of build" in x] == got       # each one once


def _shown(tmp_path):
    """The detectors' alerts under INDEX.md's "## Alerts"."""
    text = (tmp_path / "tree" / WF.INDEX).read_text(encoding="utf-8")
    block = text.partition("\n## Alerts\n")[2].partition("\n## ")[0]
    return [line for line in block.splitlines() if "detector says" in line]


@pytest.mark.parametrize("mode", ["after", "now"])
def test_1632_the_index_has_the_builds_alerts_when_the_build_returns(tmp_path, pages, trees,  # noqa: F811
                                                                     detectors, monkeypatch, mode):
    tree, during = _tree(tmp_path, trees, mode), []
    monkeypatch.setattr(tree, "_queue_pages", lambda ctx, base: None)   # (the page worker writes it too)

    def say(prev, ctx):
        during.append(_shown(tmp_path))
        return [A.Alert("t", A.WAKE, "GER", f"detector says {len(during)}", "", f"k{len(during)}")]

    detectors.append(("say", say))
    tree.refresh()
    assert _shown(tmp_path) == ["- ! detector says 1"]
    tree.refresh()
    assert _shown(tmp_path) == ["- ! detector says 2"]
    assert during == [[], ["- ! detector says 1"]]           # the last run's stand until the next


def test_1632_an_overtaken_build_leaves_the_newer_index(tmp_path, pages, trees, detectors, monkeypatch):  # noqa: F811
    tree, runs = _tree(tmp_path, trees, "after"), []
    monkeypatch.setattr(tree, "_queue_pages", lambda ctx, base: None)

    def slow(prev, ctx):
        runs.append(ctx)
        mine = len(runs)
        if mine == 1:
            tree.refresh()                      # the turn handed on: another thread's whole build
        return [A.Alert("t", A.WAKE, "GER", f"detector says {mine}", "", f"k{mine}")]

    detectors.append(("slow", slow))
    tree.refresh()
    assert _shown(tmp_path)[0] == "- ! detector says 2"


@pytest.mark.parametrize("newer", ["has run its detectors", "is still in its detectors"])
def test_1632_what_only_an_overtaken_build_saw_goes_out_once(tmp_path, pages, trees, detectors,  # noqa: F811
                                                             monkeypatch, newer):
    """Build 1 is overtaken by build 2 in its detectors. Something stood in build 1's save alone."""
    tree, runs, prevs, older = _tree(tmp_path, trees, "after"), [], [], []
    monkeypatch.setattr(tree, "_queue_pages", lambda ctx, base: None)
    detect = tree._detect

    def late(ctx, src, report):                 # build 1's run ends while build 2's is under way
        if newer == "is still in its detectors" and not older:
            older.append((ctx, src, report))
            tree.refresh()
            return
        detect(ctx, src, report)

    def brief(prev, ctx):
        runs.append(ctx)
        prevs.append(prev)
        mine = len(runs)
        if newer == "has run its detectors":
            if mine == 1:
                tree.refresh()
            first = mine == 1
        else:
            if mine == 1:
                detect(*older[0])               # (inside build 2's run)
            first = mine == 2
        found = [A.Alert("both", A.WAKE, "GER", f"detector says both, run {mine}", "", "both")]
        return found + [A.Alert("brief", A.WAKE, "GER", "detector says brief", "1942-04-05", "brief")] * first

    monkeypatch.setattr(tree, "_detect", late)
    detectors.append(("brief", brief))
    tree.refresh()
    newest = 2 if newer == "has run its detectors" else 1
    want = [f"detector says both, run {newest}", "detector says brief"]
    assert [a.text for a in tree.alerts] == want
    assert _shown(tmp_path) == [f"- ! {want[0]}", "- ! detector says brief (1942-04-05)"]
    index = (tmp_path / "tree" / WF.INDEX).read_text(encoding="utf-8")
    assert tree.last.index_chars == len(index)              # the report is of the INDEX on disk
    tree.refresh()
    assert [a.text for a in tree.alerts] == ["detector says both, run 3"]       # once, not again
    assert _shown(tmp_path) == ["- ! detector says both, run 3"]
    assert prevs[-1] is runs[newest - 1]        # compared with the newer build, never the overtaken one


def test_1632_another_campaign_does_not_begin_with_the_last_ones_alerts(tmp_path, pages, trees, detectors,  # noqa: F811
                                                                        monkeypatch):
    tree, during = _tree(tmp_path, trees, "after"), []
    monkeypatch.setattr(tree, "_queue_pages", lambda ctx, base: None)

    def say(prev, ctx):
        during.append((prev, _shown(tmp_path)))
        return [A.Alert("t", A.WAKE, "GER", "detector says so", "", "k")]

    detectors.append(("say", say))
    tree.refresh()
    campaign = SimpleNamespace(name="the next one")
    monkeypatch.setattr(W, "CAMPAIGN", campaign)
    monkeypatch.setattr(WF, "begin_tree", lambda out, c=None, **k: SimpleNamespace(
        campaign=c, aside="the old tree", held=False))
    tree.refresh()
    assert during[1] == (None, [])
