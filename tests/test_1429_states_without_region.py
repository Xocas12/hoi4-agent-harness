"""#1429: a front state with no strategic region is named by its STATE. The front model took the
page context's ``name_of``, which names countries, so a state id went into a country lookup and
both fronts pages and the front alerts were lost."""

from __future__ import annotations

from types import SimpleNamespace

from test_1418_old_saves_let_go import Session, own_globals  # noqa: F401 - the autouse fixture


def test_1429_a_front_state_with_no_region_is_named_by_its_state(tmp_path):
    session = Session(tmp_path)
    del session.observer._regions                          # no region files
    session.observer.index = SimpleNamespace(
        states={str(i): SimpleNamespace(name=f"Province{i}") for i in (10, 11, 12)})
    session.save(1)
    pages = session.pages()
    assert not [p for p in session.out.rglob("page-fronts*")]
    for page in ("fronts/summary.md", "fronts/lines.md"):
        assert "GER:S12 Province12" in pages[page]
    cut = [a for a in session.sight.tree.alerts if a.kind == "pocket_forming"]
    assert any("Province12 (GER:S12)" in a.text for a in cut)
