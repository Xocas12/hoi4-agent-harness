"""A15 settled against A14 (#1104): the alert "These Balance of Power events or decisions are about to time
out" (``alert_bop_timeout_delayed``, alerts_l_english.yml:40) lists missions of a
balance-of-power decision category, and the 1.20 install has one of them:
``ETH_retake_territory_mission``, in ``ETH_centralization_balance_of_power_category``
(common/bop/ETH.txt names the category). A14's mission list is taken from every decision with
``days_mission_timeout``, whatever its category, so a BoP mission is a mission there and gets
A14's ``mission_due`` wake. The BoP events the strip lists are answered on the event route as
they open.

The decisions file here is synthetic, in the layout of common/decisions/ETH.txt."""

from __future__ import annotations

from hoi4_harness import dlc_page

BOP_DECISIONS = """\
ETH_centralization_balance_of_power_category = {
\tETH_retake_territory_mission = {
\t\tallowed = { tag = ETH }
\t\tdays_mission_timeout = 60
\t\ttimeout_effect = { add_power_balance_value = { id = ETH_centralization_bop value = -0.1 } }
\t}
\tETH_appease_the_ras = {
\t\tcost = 25
\t}
}
"""


def test_a15_a_balance_of_power_mission_is_in_a14s_mission_list(tmp_path):
    path = tmp_path / "ETH.txt"
    path.write_text(BOP_DECISIONS, encoding="utf-8")
    assert dlc_page._file_missions(path) == ["ETH_retake_territory_mission"]


def test_a15_the_mission_running_out_wakes_through_a14():
    before = {"date": "1936-05-01", "missions": {}}
    after = {"date": "1936-06-01", "missions": {"ETH_retake_territory_mission": 5}}
    (alert,) = [a for a in dlc_page.compare(before, after, "ETH") if a.kind == "mission_due"]
    assert alert.text == "mission ETH_retake_territory_mission fails in 5 days"
    assert alert.severity == 3
