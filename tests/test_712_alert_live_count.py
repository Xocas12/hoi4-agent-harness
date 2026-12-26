"""#712: the fair-play guard on front alert text. The old test looped over detect_all's alerts
and asserted inside the loop, but its fixture produced no alert, so nothing was checked. Here the
fixture produces alerts first (own divisions 10 -> 2, enemy seen 3 -> 9), and the live
whole-state enemy count (41, then 77) must not reach any of their texts."""

from __future__ import annotations

import re

from front_fakes import GridLayer, MarkFog, fs, live, picture, regions, sid
from hoi4_harness import front_alerts as FA
from hoi4_harness import front_compat as FC
from hoi4_harness import front_model as FM

LAYER = GridLayer()
OWN, FOE = sid(1, 1), sid(1, 2)                  # one own line state and the enemy state across


def _m(**kw):
    base = dict(me="SOV", layer=LAYER, regions=regions(), fog=MarkFog)
    base.update(kw)
    return FM.build(FM.FrontInputs(**base))


def _looks():
    before = _m(pic=picture(own={OWN: 10}, foe={FOE: 3}),
                live=live(front=[fs(OWN, "SOV", own=10), fs(FOE, "GER", foe=41)]),
                fog=FC._FallbackFog)
    after = _m(pic=picture(own={OWN: 2}, foe={FOE: 9}),
               live=live(front=[fs(OWN, "SOV", own=2), fs(FOE, "GER", foe=77)], seq=2),
               fog=FC._FallbackFog)
    return before, after


def test_712_alerts_are_produced_before_their_text_is_checked():
    before, after = _looks()
    alerts = FA.detect_all(before, after)
    assert alerts, "the fixture must produce alerts, or the text guard checks nothing"
    kinds = {a.kind for a in alerts}
    assert {"sector_collapsing", "enemy_offensive"} <= kinds
    # the enemy count an alert may carry is the one seen across the line
    assert any("3 -> 9 GER divisions seen" in a.text for a in alerts)


def test_712_alert_text_never_carries_the_live_whole_state_count():
    before, after = _looks()
    alerts = FA.detect_all(before, after)
    assert alerts
    for alert in alerts:
        assert not re.search(r"\b(77|41)\b", alert.text), alert.text
