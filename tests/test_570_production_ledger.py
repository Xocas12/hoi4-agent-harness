"""The production ledger (prod_ledger.py, #570).

Fixtures:

* ``fixtures/r8_prodledger``: rehearsal 8 (GER, 1939-08 to 1944-09). ``game_log.txt``, cut from game.log,
  keeps GER's
  equip lines of four families (rifles, support, medium tanks, anti-air) on the first and last
  logged day of each month, the steel res line on those days, and every op 21 ack;
  ``deliver.jsonl`` is every production_target row of the session.
* ``fixtures/r9_autosave/ger_1941_11_01.hoi4``: rehearsal 9's 1941-11-01 save, cut to GER's
  production block and designs (#551).
"""

import json
from pathlib import Path

import pytest

from hoi4_harness import alerts as alerts_mod
from hoi4_harness import debrief, industry_save, prod_ledger, tools
from hoi4_harness.prod_ledger import Ledger, family

FIX = Path(__file__).parent / "fixtures"
R8 = FIX / "r8_prodledger"
R9_SAVE = FIX / "r9_autosave" / "ger_1941_11_01.hoi4"


def _line(day: str, body: str, wall: str = "10:00:00") -> str:
    y, m, d = day.split("-")
    return f"[{wall}][{y}.{m}.{d}.01]: LLMB|v5|{body}\n"


def _equip(day, fam, stock, army, need, tag="GER"):
    return _line(day, f"equip|tag={tag}|a={fam}|stock={stock}|army={army}|need={need}")


def _ack(day, a0, a1, ok=1, seq=1):
    return _line(day, f"mb|ack|tag=GER|seq={seq}|op=21|a0={a0}|a1={a1}|a2=0|a3=0|ok={ok}")


def _rows(folder: Path, name: str, rows: list[dict]) -> None:
    with (folder / name).open("a", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row) + "\n")


def _order(equipment, factories=None, clear=False):
    args = {"equipment": equipment}
    if clear:
        args["clear"] = True
    else:
        args["factories"] = factories
    return {"name": "production_target", "arguments": args}


def _sent(folder, ts, item, equipment, factories, a0, rule="kit", why_plan=None):
    """The three rows a delivered production_target leaves in deliver.jsonl (queued, dequeued
    with the op 21 arguments, live), or queued/dequeued/plan when the mod has no such family."""
    order = _order(equipment, factories)
    rows = [{"ts": ts, "tag": "GER", "order": order, "channel": "queued", "ok": True, "item": item,
             "rule": rule}]
    if why_plan:
        rows += [{"ts": ts + 1, "tag": "GER", "order": order, "channel": "dequeued", "ok": True,
                  "item": item, "why": why_plan},
                 {"ts": ts + 1, "tag": "GER", "order": order, "channel": "plan", "ok": True,
                  "why": why_plan}]
    else:
        rows += [{"ts": ts + 1, "tag": "GER", "order": order, "channel": "dequeued", "ok": True,
                  "item": item, "op": 21, "args": [a0, factories, 0, 0, 0, 0, 0, 0]},
                 {"ts": ts + 2, "tag": "GER", "order": order, "channel": "live", "ok": True}]
    _rows(folder, "deliver.jsonl", rows)


class FakeIndustry:
    """industry_save.Industry's shape: a date, a parsed production block, designs."""

    def __init__(self, date, lines, naval=()):
        self.date, self.designs, self.production = date, {}, []
        for n, (kind, requested, active, priority, speed, cost, short) in enumerate(lines, 1):
            self.designs[str(n)] = (kind, "", "GER")
            body = [("id", [("id", str(n)), ("type", "56")]), ("active_factories", str(active)),
                    ("requested_factories", str(requested)), ("priority", str(priority)),
                    ("speed", str(speed)), ("cost", str(cost)),
                    ("equipment_variant_index", [("id", str(n)), ("type", "70")]),
                    ("resources", [(None, [("resource", r), ("amount", "5"), ("need", str(v))])
                                   for r, v in short.items()])]
            self.production.append(("military_lines", body))
        for kind, requested, active in naval:
            ident = str(len(self.designs) + 1)
            self.designs[ident] = (kind, "", "GER")
            self.production.append(("naval_lines", [
                ("active_factories", str(active)), ("requested_factories", str(requested)),
                ("equipment_variant_index", [("id", ident)])]))


def _see(led, industry):
    """A save read once the log has reached its day (as in a game: the autosave is written then)."""
    led.feed([_line(prod_ledger.iso(industry.date), "state|tag=GER")])
    return led.observe(industry)


def _save(date, rifles_active, rifles_asked=None, aa=(0, 0), short=None):
    asked = rifles_active if rifles_asked is None else rifles_asked
    return FakeIndustry(date, [("infantry_equipment_2", asked, rifles_active, 0, 10.0 * rifles_active, 0.5,
                                short or {}),
                               ("anti_air_equipment_1", aa[0], aa[1], 5, 7.2, 3.88, {})])


# --- the family a name is ---------------------------------------------------------------------


def test_570_order_words_save_kinds_and_log_archetypes_meet_on_one_family():
    assert family("infantry_equipment_2") == family("infantry_equipment") == "infantry_equipment"
    assert family("medium_tank") == family("medium_tank_chassis_2") == "medium_tank_chassis"
    assert family("medium_tank_destroyer_chassis_2") == "medium_tank_destroyer_chassis"
    assert family("small_plane_airframe_2") == family("fighter") == "fighter"
    assert family("small_plane_cas_airframe_2") == family("CAS_equipment_1") == "cas"
    assert family("convoy_1") == "convoy" and family("ship_hull_submarine_2") == "submarine"


# --- orders, routes and acks ------------------------------------------------------------------


def test_570_each_order_has_its_route_and_the_game_date_of_its_ack(tmp_path):
    _sent(tmp_path, 100.0, "a1", "infantry_equipment", 20, 30)
    _sent(tmp_path, 200.0, "a2", "medium_tank", 15, 0,
          why_plan="'medium_tank' is not in the prod.families table")
    led = Ledger("GER", tmp_path, clock=None)
    led.feed([_line("1941-09-01", "state|tag=GER|pp=5"), _ack("1941-09-03", 30, 20)])
    led.read_orders()
    rifles, tanks = led.judge()
    assert rifles["ack"] == "1941-09-03" and rifles["channel"] == "live"
    assert rifles["source"] == "plan rule kit" and rifles["route"].startswith("mod order")
    assert tanks["ack"] is None and tanks["verdict"] == "not delivered"
    assert "never reached the game" in tanks["reason"] and "prod.families" in tanks["reason"]


def test_570_an_ack_read_before_its_order_row_is_paired_when_the_row_comes(tmp_path):
    led = Ledger("GER", tmp_path, clock=None)
    led.feed([_ack("1941-09-03", 30, 20)])
    assert led.acks
    _sent(tmp_path, 100.0, "a1", "infantry_equipment", 20, 30)
    led.read_orders()
    assert led.orders[0]["ack"] == "1941-09-03" and not led.acks


def test_570_the_command_route_report_of_the_decision_desk_is_the_orders_route(tmp_path):
    _sent(tmp_path, 100.0, "a1", "infantry_equipment", 20, 30, rule=None)
    _sent(tmp_path, 300.0, "a2", "fighter", 12, 40, rule=None)
    _rows(tmp_path, "decisions.jsonl", [
        {"t": 100.0, "date": "1941-09-01", "tag": "GER", "kind": "production", "what": "delivered",
         "order": _order("infantry_equipment", 20), "channel": "live", "ok": True,
         "text": "production_target live; on the lines: line 3 +5 factories"},
        {"t": 300.0, "date": "1941-10-01", "tag": "GER", "kind": "production", "what": "delivered",
         "order": _order("fighter", 12), "channel": "queued", "ok": True,
         "text": "production_target queued (the lines were not edited: the mod's order is still "
                 "waiting for the game; they are edited at the next month's review)"},
        {"t": 400.0, "date": "1941-11-01", "tag": "GER", "kind": "production", "what": "waits",
         "text": "fighter -> 12 waits: the save was not whole when it was read"}])
    led = Ledger("GER", tmp_path, clock=None)
    led.read_orders()
    rifles, planes = led.orders
    assert rifles["source"] == "decision desk" and "command route: line 3 +5 factories" in rifles["route"]
    assert planes["route"].startswith("mod order only") and "still waiting for the game" in planes["route"]
    assert planes["notes"] == [
        "1941-11-01: waits: fighter -> 12 waits: the save was not whole when it was read"]


def test_570_the_launch_plans_targets_are_orders_when_the_mod_logs_the_rule_done(tmp_path):
    led = Ledger("GER", tmp_path, clock=None)
    led.launch({"rules": [{"id": "after_france", "when": {"capitulated": "FRA"},
                           "do": [_order("medium_tank_chassis", 18), {"name": "steer_army"}]}]})
    line = _line("1940-06-25", "plan|tag=GER|rule=after_france|done")
    led.feed([line, line])
    assert [(o["family"], o["factories"], o["ack"], o["source"]) for o in led.orders] == [
        ("medium_tank_chassis", 18, "1940-06-25", "launch plan rule after_france")]


# --- months from the log ----------------------------------------------------------------------


def test_570_a_month_sample_is_the_newest_equip_and_res_lines_when_the_month_begins(tmp_path):
    led = Ledger("GER", tmp_path, clock=None)
    led.feed([_equip("1942-03-02", "infantry_equipment", 4412, 213405, 217480),
              _equip("1942-03-30", "infantry_equipment", -2, 210000, 217480),
              _line("1942-03-30", "res|tag=GER|r=steel|prod=300|cons=320|imp=0|exp=0|net=-20"),
              _equip("1942-04-06", "infantry_equipment", -2, 209256, 217480),
              _equip("1942-04-06", "infantry_equipment", 9, 1, 1, tag="ITA")])
    april = led.months["1942-04"]
    assert april["date"] == "1942-04-06"
    assert april["stock"]["infantry_equipment"] == {"stock": -2.0, "army": 210000.0, "need": 217480.0}
    assert april["res"]["steel"]["net"] == -20.0
    assert "1942-03" not in led.months            # the first month seen has no sample of its own


def test_570_rehearsal_8_the_rifle_stock_is_empty_from_1942_04():
    led = prod_ledger.build(R8, "GER", R8 / "game_log.txt")
    runs = led.runs("infantry_equipment")
    assert ("1942-04", "1944-08") in runs
    section = led.section()
    assert "| infantry equipment (rifles) |" in section and "1942-04 to 1944-08" in section
    april = led.samples()["1942-04"]["infantry_equipment"]
    assert april["stock"] <= prod_ledger.EMPTY and april["army"] < april["need"]


def test_570_rehearsal_8_every_live_production_order_has_its_ack_date():
    led = prod_ledger.build(R8, "GER", R8 / "game_log.txt")
    live = [o for o in led.orders if o["channel"] == "live"]
    assert len(live) == 47
    assert all(o["ack"] for o in live)
    first = live[0]
    assert (first["family"], first["factories"], first["ack"]) == ("anti_tank_equipment", 3, "1940-09-02")


# --- saves ------------------------------------------------------------------------------------


def test_570_a_save_gives_lines_factories_output_and_shortages_per_family():
    text = R9_SAVE.read_text(encoding="utf-8", errors="replace")
    snap = prod_ledger.lines_from(industry_save.read(text, "GER"))
    fams = snap["families"]
    assert fams["anti_air_equipment"]["requested"] == 23 and fams["anti_air_equipment"]["active"] == 1
    assert fams["infantry_equipment"]["active"] == 33
    assert fams["infantry_equipment"]["output"] == pytest.approx(217.30208 / 0.5452, abs=0.01)
    assert fams["fighter"]["requested"] == 28 and fams["convoy"]["active"] == 5
    assert snap["totals"]["military"]["active"] == sum(
        f["active"] for k, f in fams.items() if not prod_ledger._side(k) == "naval")
    short = prod_ledger.lines_from(_save("1942-01-01", 3, short={"chromium": 2.5}))
    assert short["families"]["infantry_equipment"]["short"] == {"chromium": 2.5}


# --- verdicts ---------------------------------------------------------------------------------


def _with_order(tmp_path, factories=20, ack="1941-09-03"):
    _sent(tmp_path, 100.0, "a1", "infantry_equipment", factories, 30)
    led = Ledger("GER", tmp_path, clock=None)
    led.feed([_ack(ack, 30, factories)])
    led.read_orders()
    return led


def test_570_met_when_a_save_after_the_ack_shows_the_factories_active(tmp_path):
    led = _with_order(tmp_path)
    _see(led, _save("1941.9.1.1", 8))
    _see(led, _save("1941.10.1.1", 12))
    _see(led, _save("1941.11.1.1", 22))
    (order,) = led.judge()
    assert order["verdict"] == "met" and order["took"] == 59 and order["took_min"] == 28
    assert "between 28 and 59 days after the ack" in order["reason"]


def test_570_partly_when_more_run_than_before_but_fewer_than_asked(tmp_path):
    led = _with_order(tmp_path)
    _see(led, _save("1941.9.1.1", 8))
    _see(led, _save("1941.10.1.1", 12, rifles_asked=20))
    (order,) = led.judge()
    assert order["verdict"] == "partly" and order["seen"]["active"] == 12
    assert "its lines ask for 20; all the military lines ask for 20 and 12 factories run" in order["reason"]
    assert "up from 8" in order["reason"]


def test_570_not_met_when_nothing_moved_and_not_judged_without_a_save(tmp_path):
    led = _with_order(tmp_path)
    (order,) = led.judge()
    assert order["verdict"] == "not judged" and "no save was read" in order["reason"]
    _see(led, _save("1941.9.1.1", 8))
    _see(led, _save("1941.10.1.1", 8, rifles_asked=8))
    (order,) = led.judge()
    assert order["verdict"] == "not met" and "its lines ask for only 8" in order["reason"]


def test_570_an_order_is_judged_only_until_the_next_order_on_its_family(tmp_path):
    _sent(tmp_path, 100.0, "a1", "infantry_equipment", 20, 30)
    _sent(tmp_path, 200.0, "a2", "infantry_equipment", 40, 30)
    led = Ledger("GER", tmp_path, clock=None)
    led.read_orders()
    led.feed([_ack("1941-09-03", 30, 20), _ack("1941-12-03", 30, 40)])
    _see(led, _save("1942.1.1.1", 25))
    first, second = led.judge()
    assert first["verdict"] == "not judged" and first["until"] == "1941-12-03"
    assert second["verdict"] == "not met" and second["seen"]["active"] == 25


# --- the page and the debrief ---------------------------------------------------------------


def test_570_the_page_is_short_and_has_families_orders_and_shortages(tmp_path):
    led = prod_ledger.build(R8, "GER", R8 / "game_log.txt", tree_dir=tmp_path)
    _see(led, _save("1944.9.1.1", 0, rifles_asked=40, short={"steel": 6}))
    page = led.page()
    assert len(page.splitlines()) < 60
    for head in ("## Families", "## Your orders standing", "## Shortages",
                 "Alerts you set: no production alert"):
        assert head in page
    assert "infantry equipment (rifles) | 0/40 |" in page
    assert "infantry equipment (rifles) lines short of steel by 6" in page
    written = (tmp_path / prod_ledger.VIEW_FILE).read_text(encoding="utf-8")
    assert written.startswith("# Production ledger: GER")


def test_570_the_debrief_has_production_over_the_war_with_a_family_table(tmp_path):
    run = tmp_path / "run"
    folder = run / "ger"
    folder.mkdir(parents=True)
    (run / "session.json").write_text(json.dumps({"tags": ["GER"]}), encoding="utf-8")
    led = Ledger("GER", folder, clock=None)
    led.feed([_equip("1942-03-30", "infantry_equipment", 0, 200, 217),
              _equip("1942-04-06", "infantry_equipment", 0, 200, 217),
              _equip("1942-05-04", "infantry_equipment", 0, 190, 219)])
    led.save()
    text = prod_ledger.section_for(run, "GER")
    assert text.startswith(prod_ledger.SECTION + " (GER)")
    assert "| family | stock (first, min, last) | fill (first, min, last) |" in text
    assert "| infantry equipment (rifles) | 0, 0, 0 | 92%, 87%, 87% | 1942-04 to 1942-05 | - |" in text


def test_570_debrief_md_carries_the_section_even_when_the_model_call_fails(tmp_path, monkeypatch):
    run = tmp_path / "run"
    (run / "ger").mkdir(parents=True)
    monkeypatch.setattr(debrief, "session_tags", lambda _run: ["GER"])
    monkeypatch.setattr(debrief, "collect",
                        lambda _run, tag: {"tag": tag, "dates": ("1942-01-01", "1942-05-01")})
    led = Ledger("GER", run / "ger", clock=None)
    led.feed([_equip("1942-03-30", "infantry_equipment", 0, 200, 217),
              _equip("1942-04-06", "infantry_equipment", 0, 200, 217)])
    led.save()

    class Broken:
        def __call__(self, *a):
            raise RuntimeError("no model")

    path = debrief.run(run, factory=Broken(), out=lambda s: None, cap_s=5)
    assert path is not None and prod_ledger.SECTION in path.read_text(encoding="utf-8")


# --- the model's own alerts -----------------------------------------------------------------


def _month_lines(day_from, day_to, army, need):
    return [_equip(day_from, "infantry_equipment", 0, army, need),
            _equip(day_to, "infantry_equipment", 0, army, need)]


def test_570_no_threshold_set_no_production_alert(tmp_path):
    led = _with_order(tmp_path)
    found = led.feed(_month_lines("1941-10-30", "1941-11-02", 50, 100))
    found += _see(led, _save("1942.3.1.1", 0))
    assert found == []


def test_570_a_fill_threshold_the_model_set_alerts_once_a_month_while_under(tmp_path):
    led = Ledger("GER", tmp_path, clock=None)
    ok, text = led.tool({"family": "infantry_equipment", "fill_below": 80})
    assert ok and "under 80%" in text
    assert led.feed(_month_lines("1941-10-30", "1941-11-02", 90, 100)) == []
    found = led.feed(_month_lines("1941-11-30", "1941-12-02", 70, 100))
    assert [a.kind for a in found] == ["production"] and found[0].severity == alerts_mod.WAKE
    assert "infantry equipment (rifles) fill is 70%, under the 80% you set" in found[0].text
    assert led.feed([_equip("1941-12-20", "infantry_equipment", 0, 70, 100)]) == []
    assert len(led.feed(_month_lines("1941-12-30", "1942-01-02", 60, 100))) == 1
    ok, _ = led.tool({"family": "infantry_equipment", "clear": True})
    assert ok and led.feed(_month_lines("1942-01-30", "1942-02-02", 60, 100)) == []


def test_570_an_order_day_limit_alerts_when_a_save_shows_the_order_not_in_effect(tmp_path):
    led = _with_order(tmp_path)
    led.tool({"order_days": 45})
    assert _see(led, _save("1941.10.1.1", 5)) == []           # 28 days: not yet
    found = _see(led, _save("1941.11.1.1", 5))                # 59 days, still 5 of 20
    assert len(found) == 1 and "not in effect 59 days later" in found[0].text
    assert _see(led, _save("1941.12.1.1", 5)) == []           # once per order


def test_570_production_watch_is_a_planner_tool_and_reaches_the_ledger(tmp_path):
    names = [s.name for s in tools.order_specs("GER")]
    assert "production_watch" in names
    host = tools.ToolHost("GER", lambda tag, order: (True, "", {}))
    assert host.call("production_watch", {"order_days": 30}).is_error      # no ledger here
    led = Ledger("GER", tmp_path, clock=None)
    host.production_fn = led.tool
    out = host.call("production_watch", {"family": "support_equipment", "fill_below": 70})
    assert not out.is_error and led.watch["fill_below"] == {"support_equipment": 70}
    assert host.call("production_watch", {"fill_below": 500}).is_error


# --- across the campaign ----------------------------------------------------------------------


def test_570_the_ledger_is_kept_across_a_restart_and_a_reload_drops_later_months(tmp_path):
    led = _with_order(tmp_path)
    led.tool({"order_days": 30})
    led.feed(_month_lines("1941-10-30", "1941-11-02", 90, 100)
             + _month_lines("1941-11-30", "1941-12-02", 90, 100))
    again = Ledger("GER", tmp_path, clock=None)
    assert again.orders[0]["ack"] == "1941-09-03" and again.watch["order_days"] == 30
    assert set(again.months) == {"1941-11", "1941-12"}
    again.feed([_equip("1941-11-10", "infantry_equipment", 0, 90, 100)])     # a save of 11-10 loaded
    assert set(again.months) == {"1941-11"}
    again.read_orders()
    assert len(again.orders) == 1                                            # no row read twice


def test_570_tick_never_raises_and_writes_the_page(tmp_path):
    led = Ledger("GER", tmp_path, tree_dir=tmp_path / "tree", clock=None,
                 save_fn=lambda: (_ for _ in ()).throw(OSError("gone")))
    assert led.tick([_equip("1941-10-30", "infantry_equipment", 0, 90, 100)]) == []
    assert (tmp_path / "tree" / prod_ledger.VIEW_FILE).exists()


def test_570_the_responder_keeps_a_ledger_offers_the_tool_and_raises_its_alerts(tmp_path, monkeypatch):
    from test_baked_chat import News, World

    w = World(tmp_path, monkeypatch, person="HAI", llm=())
    r = w.responder("GER", lambda *a, **k: {"messages": []}, news=News())
    assert isinstance(r.production, Ledger) and r.production.run_dir == r.run_dir
    assert r.plan_host.production_fn == r.production.tool
    ok, _ = r.plan_host.production_fn({"family": "infantry_equipment", "fill_below": 80})
    assert ok
    r.line_alerts([_equip("1941-10-30", "infantry_equipment", 0, 90, 100)])
    found = r.line_alerts([_equip("1941-11-02", "infantry_equipment", 0, 50, 100),
                           _equip("1941-11-30", "infantry_equipment", 0, 50, 100)])
    assert not [a for a in found if a.kind == "production"]       # 90% when November began
    found = r.line_alerts([_equip("1941-12-02", "infantry_equipment", 0, 50, 100)])
    assert [a.text for a in found if a.kind == "production"] == [
        "infantry equipment (rifles) fill is 50%, under the 80% you set (50 in the army of 100 "
        "needed, empty)"]
    assert (r.tree_dir / prod_ledger.VIEW_FILE).exists()


def test_570_an_ack_far_from_the_orders_post_is_not_its_own(tmp_path):
    """Rehearsal 8 has op 21 acks with no row behind them: one must not be taken by a later
    order of the same shape (its window would start two years early)."""
    led = Ledger("GER", tmp_path, clock=None)
    led.feed([_line("1940-01-05", "state|tag=GER"), _ack("1940-01-05", 30, 20)])
    _rows(tmp_path, "decisions.jsonl", [{"t": 100.0, "date": "1942-03-01", "tag": "GER", "kind": "x"}])
    _sent(tmp_path, 100.0, "a1", "infantry_equipment", 20, 30)
    led.read_orders()
    assert led.orders[0]["ack"] is None
    led.feed([_ack("1942-03-04", 30, 20)])
    assert led.orders[0]["ack"] == "1942-03-04"


def test_570_partly_needs_a_save_from_before_the_order(tmp_path):
    led = _with_order(tmp_path)
    _see(led, _save("1941.10.1.1", 12, rifles_asked=20))
    (order,) = led.judge()
    assert order["verdict"] == "not met" and "no save from before the order" in order["reason"]


def test_570_capital_ship_and_carrier_orders_meet_their_hulls(tmp_path):
    assert family("ship_hull_heavy_2") == family("battleship") == "capital_ship"
    assert family("ship_hull_carrier_1") == "carrier"
    snap = prod_ledger.lines_from(FakeIndustry("1941.11.1.1", [], naval=[("ship_hull_cruiser_2", 1, 1)]))
    led = Ledger("GER", tmp_path, clock=None)
    led.months["1941-11"] = {"date": "1941-11-01", "save": {"date": "1941-11-01", **snap}}
    order = {"factories": 2, "family": "capital_ship", "ack": "1941-10-01", "start": "1941-10-01"}
    got = led._verdict(order, led._saves())
    assert "no naval line of this family" in got["reason"]
    assert "ship_hull_cruiser lines are not counted" in got["reason"]


def test_570_a_closing_row_closes_the_order_dequeued_last(tmp_path):
    _sent(tmp_path, 100.0, "a1", "anti_tank_equipment", 4, 7)
    led = Ledger("GER", tmp_path, clock=None)
    led.read_orders()
    led.orders[0]["channel"] = "dequeued"          # an old one left open
    order = _order("anti_tank_equipment", 4)
    _rows(tmp_path, "deliver.jsonl", [
        {"ts": 500.0, "order": order, "channel": "queued", "ok": True, "item": "b2"},
        {"ts": 501.0, "order": order, "channel": "dequeued", "ok": True, "item": "b2", "op": 21,
         "args": [7, 4]},
        {"ts": 502.0, "order": order, "channel": "live", "ok": True}])
    led.read_orders()
    assert [o["channel"] for o in led.orders] == ["dequeued", "live"]
