"""#403 (parity audit X3, wave 0b): the front pages offered set_sector_posture, which is not a
registered order kind; they now offer set_front_order on states each sector names, and
filter_levers takes out a call-shaped lever that names no order kind."""

from __future__ import annotations

import re
from types import SimpleNamespace

from front_fakes import GridLayer, MarkFog, fs, live, picture, regions, sid
from hoi4_harness import front_model as FM
from hoi4_harness import front_orders as FO
from hoi4_harness import front_page as FP
from hoi4_harness import live_routes, tools

LAYER = GridLayer()
_CALL = re.compile(r"\b([a-z][a-z0-9]*(?:_[a-z0-9]+)+)\(")


def _pages():
    ctx = SimpleNamespace(tag="SOV", player="GER", world=None, layer=LAYER, fog=MarkFog, intel={},
                          live=live(front=[fs(sid(1, 1), "SOV", own=3)]), name_of=lambda s: f"S{s}")
    return FP.render_all(ctx)


def _model():
    pic = picture(own={sid(0, 1): 4, sid(1, 1): 3, sid(2, 1): 2}, foe={sid(0, 2): 2, sid(1, 2): 6})
    return FM.build(FM.FrontInputs(me="SOV", layer=LAYER, regions=regions(), fog=MarkFog, pic=pic))


def test_403_no_front_page_or_lever_text_offers_set_sector_posture():
    kinds = set(tools.kinds(include_refused=True))
    assert "set_sector_posture" not in kinds
    pages = _pages()
    model = _model()
    texts = [*pages.values(), FP.lines_text(model), FP.summary_text(model), FP.HOW,
             *(str(lever.get("how", "")) for lever in FO.LEVERS)]
    for text in texts:
        assert "set_sector_posture" not in text
    called = set(_CALL.findall(FP.HOW))
    assert called and called <= kinds, called - kinds


def test_403_each_sector_row_names_its_states_and_the_suggested_ones():
    model = _model()
    for sec in model.sectors():
        row = FP.sector_row(sec)
        for st in [*sec.own_states, *sec.foe_states][:FP.STATES_SHOWN]:
            assert re.search(rf"\b{st}\b", row.split("|")[1]), (st, row)
        try:
            flagged = FO.sector_states(sec, sec.suggest)
        except ValueError:
            flagged = []
        if flagged:
            assert f"{sec.suggest} on {', '.join(map(str, flagged))}" in row
    sec = FM.Sector("GER:S1", "GER", "Far", None, list(range(1, 10)), [50], suggest="hold", why="x")
    row = FP.sector_row(sec)
    assert "own 1 2 3 4 5 6 +3; enemy 50" in row
    assert "hold on 1, 2, 3, 50" in row
    sec.reserve_state = 77                     # review: the reserve posture's state is named too
    assert "; reserve 77)" in FP.sector_row(sec)


def test_403_filter_levers_drops_a_call_that_is_no_order_kind_channel_on_or_off():
    kinds = set(tools.kinds(include_refused=True))
    page = "Levers: set_sector_posture(sector, posture), set_front_order (state, order)"
    for on in (True, False):
        out = live_routes.filter_levers(page, kinds, live=on)
        assert "set_sector_posture(" not in out and "not an order: set_sector_posture" in out, out
        assert "set_front_order (state, order)" in out
    bullets = "## Levers\n- made_up_order(x): does things\n- steer_air importance {region}"
    off = live_routes.filter_levers(bullets, kinds, live=False)
    assert "made_up_order(" not in off and "not an order: made_up_order" in off
    assert "- steer_air importance {region}" in off          # hidden kinds stay while channel off
    on = live_routes.filter_levers(bullets, kinds, live=True)
    assert "steer_air importance" not in on
    # prose and plain words are untouched
    prose = "Levers: steer_market buy (the AI trades), a word_like thing"
    assert live_routes.filter_levers(prose, kinds, live=False) == prose
    assert live_routes.filter_levers("Lever: take_decision", kinds, live=False) == "Lever: take_decision"


def test_403_the_tree_filters_unknown_calls_while_the_channel_is_off():
    from hoi4_harness import world_file

    src = open(world_file.__file__, encoding="utf-8").read()
    block = src[src.index("#349: a page's"):src.index("folder = path.rsplit")]
    assert "if live_routes.channel_on():" not in block and "live=live" in block
