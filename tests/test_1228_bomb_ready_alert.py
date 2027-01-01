"""#1228: the LLM is woken when its own bomb stock rises (sp_nuclear_bomb completed, a kept test
bomb, a reactor's production). Save text shaped as the game writes ``countries.<TAG>.nukes``."""

from __future__ import annotations

from types import SimpleNamespace

from hoi4_harness import projects_raids
from hoi4_harness.alerts import WAKE


def _save(date: str, stocks: dict[str, tuple[int, int]]) -> str:
    """``stocks``: tag -> (fission bombs, production progress). #1332: ``amount`` is 1000 x bombs +
    progress, and the bridge's ``llmb_nukes`` (num_of_nukes) agrees."""
    body = "".join(
        f"\t{tag}={{\n\t\tnukes={{\n\t\t\t{{\n\t\t\t\tamount={1000 * a + p}\n"
        f"\t\t\t\tnukes_ready=0\n\t\t\t}}\n"
        f"\t\t\t{{\n\t\t\t\tamount=0\n\t\t\t\tnukes_ready=0\n\t\t\t}}\n\t\t}}\n"
        f"\t\tvariables={{\n\t\t\tllmb_nukes={a}\n\t\t}}\n\t}}\n"
        for tag, (a, p) in stocks.items())
    return f'HOI4txt\ndate="{date}"\ncountries={{\n{body}}}\n'


def _ctx(text: str, tag: str = "USA"):
    return SimpleNamespace(tag=tag, save_text=text)


BEFORE = _save("1944.3.1.12", {"USA": (0, 0), "SOV": (0, 0)})
AFTER = _save("1944.3.2.12", {"USA": (1, 0), "SOV": (2, 0)})


def test_1228_the_stock_is_read_per_country():
    assert projects_raids.bomb_stock(AFTER, "USA") == {"nuclear_bomb": 1, "thermonuclear_bomb": 0}  # #1448
    assert projects_raids.bomb_stock(AFTER, "SOV")["nuclear_bomb"] == 2


def test_1228_a_new_bomb_wakes_the_holder_with_the_order_that_uses_it():
    got = projects_raids.detect_bombs(_ctx(BEFORE), _ctx(AFTER))
    assert len(got) == 1
    a = got[0]
    assert a.kind == "bomb_ready" and a.severity == WAKE
    assert "you now hold 1 nuclear bomb (was 0)" in a.text
    assert "plan_raid type=nuclear_strike" in a.text and "war" in a.text
    assert "SOV" not in a.text                                    # never another's stock


def test_1228_thermonuclear_has_no_confirmed_count_so_no_alert():
    # #1265: no trigger counts thermonuclear bombs, so none is claimed (fails closed)
    after = _save("1947.1.2.12", {"USA": (3, 2000)})
    assert projects_raids.detect_bombs(_ctx(_save("1947.1.1.12", {"USA": (3, 0)})), _ctx(after)) == []


def test_1228_no_alert_on_the_first_save_an_unchanged_stock_or_a_fall():
    assert projects_raids.detect_bombs(None, _ctx(AFTER)) == []
    assert projects_raids.detect_bombs(_ctx(AFTER), _ctx(AFTER)) == []
    later = _save("1944.4.1.12", {"USA": (1, 0)})
    assert projects_raids.detect_bombs(_ctx(AFTER), _ctx(later)) == []
    dropped = _save("1944.5.1.12", {"USA": (0, 0)})
    assert projects_raids.detect_bombs(_ctx(later), _ctx(dropped)) == []


def test_1228_the_detector_is_registered():
    from hoi4_harness import domain_glue

    assert projects_raids.detect_bombs in domain_glue.LOCAL_DETECTORS
