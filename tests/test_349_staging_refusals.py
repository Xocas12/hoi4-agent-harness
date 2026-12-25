"""#349 clause 1, orders refused or lost at staging in the rehearsals (audit of 12-18, live-orders
gaps 3, 4, 5, 7 and 10): a region by name, the MCP tool prefix on a kind, a province outside the
live table, the latency the model is promised, and kinds offered by the tree that the live
channel refuses."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from hoi4_harness import air_navy, baked, live_routes, mb_ops, tools, world_file

INSTALL = Path("C:/Program Files (x86)/Steam/steamapps/common/Hearts of Iron IV")
needs_game = pytest.mark.skipif(not INSTALL.exists(), reason="needs the HOI4 install (read only)")

PROVINCES = {900: 9, 901: 9, 902: 7, 950: 12, 960: 40}
NAMES = {9: "Gulf of Finland", 7: "Baltic Sea", 12: "North Sea", 33: "Karelia",
         40: "Southern England"}
SEA = {9, 7, 12}


@pytest.fixture
def regions(monkeypatch):
    monkeypatch.setattr(air_navy, "region_map", lambda index: (PROVINCES, NAMES, SEA))


def _order(name, **args):
    return baked._order(None, "GER", {"name": name, "arguments": args})


# --- gap 3: a region by name ----------------------------------------------------------------------


def test_349_air_mission_with_a_region_name_stages_as_its_id(regions):
    """Rehearsal 3: air_mission over "Southern England" was refused at staging (4 times)."""
    by_id, _ = _order("air_mission", mission="air_superiority", region="40", level="much_more")
    for name in ("Southern England", "southern england ", "SOUTHERN ENGLAND"):
        by_name, _ = _order("air_mission", mission="air_superiority", region=name, level="much_more")
        assert by_name == by_id
    assert "|name=air_mission|id=40|" in by_id[0]


def test_349_a_named_region_still_gets_the_sea_check(regions):
    lines, _ = _order("naval_invasion_priority", level="more", region="Baltic Sea")
    assert "llmb_navy_invregion_7_more" in lines[0]
    with pytest.raises(baked.PlanError, match="region 33 is not a sea region"):
        _order("naval_invasion_priority", level="more", region="Karelia")
    with pytest.raises(baked.PlanError, match="is a sea region"):
        _order("air_mission", mission="cas", region="North Sea")
    with pytest.raises(baked.PlanError, match="is land"):
        _order("air_mission", mission="naval_strike", region="Southern England")
    lines, _ = _order("navy_reflex", kind="watch", region="Gulf of Finland")
    assert "llmb_navy_reflex_watch_9" in lines[0]
    # a name that is no region is still refused, and says a name would do
    with pytest.raises(baked.PlanError, match="not a strategic region id .*or the exact name"):
        _order("air_mission", mission="cas", region="Narnia")


# --- gap 4: the MCP tool prefix on an order kind --------------------------------------------------


def compile_ok(tag, order):
    return {"accepted": True, "pp_cost": 0.0, "lines": [f"x = {order['name']}"]}


def test_349_an_order_kind_with_the_mcp_prefix_is_read_without_it():
    """Rehearsal 1 (POL vs GER), 1942-04-24: mcp__hoi4__production_target refused 9 times."""
    assert tools.strip_tool_prefix("mcp__hoi4__production_target") == "production_target"
    assert tools.strip_tool_prefix("production_target") == "production_target"
    assert tools.validate("mcp__hoi4__change_law", {"law": "war_economy"}) == []
    assert tools.order_schema("mcp__hoi4__change_law") == tools.order_schema("change_law")
    for channel_on in (False, True):
        host = tools.ToolHost("GER", compile_ok, live=True, channel_on=channel_on)
        out = host.call("add_rule", {"id": "prod", "do": [
            {"name": "mcp__hoi4__production_target",
             "arguments": {"equipment": "infantry_equipment", "factories": 10}}]})
        assert not out.is_error, out.text
        assert host.staged["prod"]["do"][0]["name"] == "production_target"
        checked = host.call("check_order", {"name": "mcp__hoi4__set_ai_posture",
                                            "arguments": {"posture": "offensive"}})
        assert not checked.is_error, checked.text
        # the tool's own name with the prefix reaches its handler
        named = host.call("mcp__hoi4__add_rule", {"id": "p2", "do": [
            {"name": "set_ai_posture", "arguments": {"posture": "offensive"}}]})
        assert not named.is_error and "p2" in host.staged, named.text
    # a hidden kind with the prefix is still refused with its reason while live
    live = tools.ToolHost("GER", compile_ok, live=True, channel_on=True)
    out = live.call("check_order", {"name": "mcp__hoi4__edit_template", "arguments": {}})
    assert out.is_error and "not available while the game runs" in out.text


# --- gap 5: provinces outside the live table ------------------------------------------------------


def _index(states):
    return SimpleNamespace(states={i: SimpleNamespace(owner=o, owner_changes=(), provinces=p)
                                   for i, (o, p) in enumerate(states, 1)})


def test_349_the_province_domain_takes_the_person_then_neighbours_within_the_cap(monkeypatch):
    # GER 1-3 in region 1; POL 10-12 elsewhere (the person); CZE 20-21 and ITA 30-35 share region 1
    prov_region = {1: 1, 2: 1, 3: 1, 10: 2, 11: 2, 12: 2, 20: 1, 21: 1, 30: 1, 31: 1, 32: 3,
                   33: 3, 34: 3, 35: 3, 40: 4}
    monkeypatch.setattr(air_navy, "region_map", lambda index: (prov_region, {}, set()))
    idx = _index([("GER", [1, 2, 3]), ("POL", [10, 11, 12]), ("CZE", [20, 21]),
                  ("ITA", [30, 31, 32, 33, 34, 35]), ("NOR", [40])])
    assert mb_ops.province_domain(idx, "GER") == {1, 2, 3, 20, 21, 30, 31, 32, 33, 34, 35}
    with_pol = mb_ops.province_domain(idx, "GER", person="pol")
    assert {10, 11, 12} <= with_pol
    monkeypatch.setattr(mb_ops, "EXTRA_PROVINCES", 5)
    # POL first (3), then CZE (2) fits, ITA (6) does not; NOR is no neighbour
    assert mb_ops.province_domain(idx, "GER", person="POL") == {1, 2, 3, 10, 11, 12, 20, 21}
    # a tag a directive names comes before the neighbours
    plan = {"rules": [{"id": "a", "do": [{"name": "set_ai_directive",
                                          "arguments": {"directive": "prepare_war", "target": "nor"}}]}]}
    assert 40 in mb_ops.province_domain(idx, "GER", person="POL", plan=plan)


def test_349_a_province_outside_the_live_table_is_not_reported_as_a_plan_fallback_ok():
    """Rehearsal 1: supply hubs in 9204 and 11078 (Norway, taken after launch) went to the plan
    with ok=true, and play-ai never relaunches during a match."""
    tables = mb_ops.Tables(provinces=(1, 2, 3))
    with pytest.raises(mb_ops.OpError) as err:
        tables.number("province", 9204)
    why = str(err.value)
    assert mb_ops.NOT_LIVE_PROVINCE in why and "9204" in why
    out = baked.Delivery._plan("queue_province_building", why)
    assert out.ok is False and out.channel == "plan"
    assert "is not live" in out.text and "will not happen while this game runs" in out.text
    assert "takes effect at the next launch" not in out.text
    other = baked.Delivery._plan("set_front_order", "the live channel is off")
    assert other.ok is True and "next launch" in other.text


@needs_game
def test_349_a_polish_province_is_in_gers_live_domain():
    channel = baked.offline_channel(INSTALL, "GER")
    index = channel.index
    polish = mb_ops._own_provinces(index, "POL") - mb_ops._own_provinces(index, "GER")
    assert polish
    tables, domains = mb_ops.live_tables(index, "GER", person="POL")
    assert polish <= set(domains["province"]) and polish <= set(tables.provinces)
    for province in sorted(polish)[:3]:
        assert tables.number("province", province) == province
    extra = set(domains["province"]) - mb_ops._own_provinces(index, "GER")
    assert len(extra) <= mb_ops.EXTRA_PROVINCES
    # without the person the table is the old one plus neighbours: no Polish guarantee needed,
    # but the person's country must be what puts it there when it is far
    assert mb_ops.province_domain(index, "POL", person="GER") >= mb_ops._own_provinces(index, "POL")


# --- gap 7: what the model is promised ------------------------------------------------------------


def test_349_the_live_texts_match_the_measured_latency():
    for text in (live_routes.LIVE_TEXT, live_routes.CONDITIONAL_TEXT):
        assert "one game hour" not in text and "about a game hour" not in text
        assert "second or two" in text and "few game hours at high speed" in text
    assert "judged live" in live_routes.CONDITIONAL_TEXT
    doc = (Path(__file__).resolve().parents[1] / "docs" / "live-channel.md").read_text(encoding="utf-8")
    assert "Delivery latency (post to ack)" in doc and "| R3 | 35 | 0.25 s |" in doc
    assert "2-4\nminutes from the first mailbox line to ready" in doc
    assert "ready in under 60 s" not in doc


# --- gap 10: kinds the live channel refuses are not offered ---------------------------------------


def test_349_lever_lines_drop_the_kinds_with_no_live_route():
    # peace_aims went live in #440; edit_template stays hidden (its arguments are lists)
    page = ("# Templates: GER\n\nsome text\n\nLevers: edit_template\n")
    out = live_routes.filter_levers(page)
    assert "Levers: none while the game runs (edit_template: no live route)" in out
    assert "some text" in out
    # set_occupation_law went live in #416: a kind that is never live stands in for it
    mixed = ("Levers: design_division_template, steer_production garrison, spy_mission "
             "root_out_resistance, spy_operation operation_collaboration_government, take_decision "
             "(collaboration governments).")
    got = live_routes.filter_levers(mixed)
    # spy_mission/spy_operation (#413) and take_decision (#428, the surface op) are live;
    # set_occupation_law went live in #416, so a never-live kind stands in for the refused one
    assert got.startswith("Levers: steer_production garrison, spy_mission root_out_resistance, "
                          "spy_operation operation_collaboration_government, take_decision "
                          "(collaboration governments).")
    assert "not while the game runs: design_division_template;" in got
    kept = "Levers: diplomacy_act, set_ai_directive prepare_war"
    assert live_routes.filter_levers(kept) == kept
    # a lever text with parentheses holding commas stays one item
    lend = ("Levers: set_ai_directive volunteers|lend_lease (the AI sends them at the game's "
            "conditions); proposals view for what waits.")
    assert live_routes.filter_levers(lend) == lend


def test_349_tree_pages_filter_levers_only_while_the_channel_is_on():
    world_file.load_pages()
    world_file.register_page("test349/peace.md", lambda ctx: "# Peace\n\nLevers: edit_template\n")
    try:
        ctx = SimpleNamespace(date="1939.09.01")

        def body():
            secs = [s for s in world_file.page_sections(ctx) if s.path == "test349/peace.md"]
            return "\n".join(secs[0].lines)

        live_routes.set_channel(False)
        assert "Levers: edit_template" in body()
        live_routes.set_channel(True)
        assert "edit_template: no live route" in body() and "Levers: edit_template\n" not in body()
    finally:
        live_routes.set_channel(False)
        world_file.unregister_page("test349/peace.md")


def test_349_every_dlc_lever_line_offers_only_live_kinds_when_filtered():
    import re

    from hoi4_harness import dlc_page

    source = Path(dlc_page.__file__).read_text(encoding="utf-8")
    assert "peace_aims" in source
    known = set(tools.kinds(include_refused=True))
    for lever in ("peace_aims", "hire_advisor, fire_advisor",
                  "unlock_mio_trait (its next point), prefer_mio_trait (the way to a trait)",
                  "raid_priority"):
        out = live_routes.filter_levers(f"Levers: {lever}")
        offered = re.sub(r"\(.*?\)", "", out.split(": ", 1)[1])
        assert not [w for w in re.findall(r"[a-z_]+", offered) if w in known and not
                    live_routes.is_live(w)], out


def test_349_reference_orders_lists_only_live_kinds_when_live(tmp_path):
    tools.write_reference(tmp_path, "GER", live=True)
    text = (tmp_path / "reference" / "orders.md").read_text(encoding="utf-8")
    headings = {line[3:] for line in text.splitlines() if line.startswith("## ")}
    assert "edit_template" not in headings and "air_mission" in headings and "peace_aims" in headings
    assert "- edit_template: " in text and "## Not available while the game runs" in text
    tools.write_reference(tmp_path, "GER")
    off = (tmp_path / "reference" / "orders.md").read_text(encoding="utf-8")
    assert "## edit_template" in off and "Not available while the game runs" not in off


def test_349_the_prompts_say_conditional_rules_are_judged_live(tmp_path, monkeypatch):
    from test_baked_chat import World

    w = World(tmp_path, monkeypatch)
    r = w.responder("GER")
    r.live = True
    text = r.system_text("plan")
    assert "judged live by the harness" in text and "there is no relaunch" in text
    assert "takes effect at the next launch" not in text
    r.live = False
    assert "takes effect at the next launch" in r.system_text("plan")
    assert "next time the game is launched" not in baked.REVISION_TEXT[True]
    assert "next time the game is launched" in baked.REVISION_TEXT[False]


def test_349_chat_once_does_not_promise_a_relaunch_when_the_channel_is_on(tmp_path):
    from hoi4_harness.chat import ChatChannel, ChatLog
    from test_baked_plan import Client, FakeChannel

    log = ChatLog(tmp_path / "chat.jsonl")
    chat = ChatChannel(log, "GER", seen_path=tmp_path / "seen.json")
    client = Client({"reply": "ok"}, {"reply": "ok"})
    log.post("person", "GER", "what now")
    baked.chat_once(client, FakeChannel(), chat, "GER", "POL", {"rules": []}, None,
                    channel_on=True)
    assert "next time the game is launched" not in client.asked[-1]
    assert "live channel" in client.asked[-1]
    log.post("person", "GER", "and now")
    baked.chat_once(client, FakeChannel(), chat, "GER", "POL", {"rules": []}, None)
    assert "next time the game is launched" in client.asked[-1]


# --- review of #383: what the rendered pages offer, and provinces only occupied -------------------


def _offered(page: str) -> set[str]:
    """The hidden kinds a filtered page still offers: a word of a lever line or a ``## Levers``
    bullet, outside the notes the filter adds."""
    import re

    known = set(tools.kinds(include_refused=True))
    offered, section = set(), False
    for line in page.split("\n"):
        if line.lstrip().startswith("#"):
            section = line.lstrip("# ").startswith("Lever")
            continue
        if not ((section and line.lstrip().startswith("- ")) or re.search(r"\bLevers?: ", line)):
            continue
        line = re.sub(r"\(not while the game runs: [^)]*\)|not while the game runs: [a-z_, ]+"
                      r"|none while the game runs \([^)]*\)", "", line)
        offered |= {w for w in re.findall(r"[a-z_]+", line) if w in known and not live_routes.is_live(w)}
    return offered


def _rendered_pages(monkeypatch) -> dict[str, str]:
    import test_t9a_navy_air as t9a
    import test_t9b_spy_dlc as t9b
    from hoi4_harness import air_page, dlc_page, navy_page, spy_page

    monkeypatch.setattr(air_navy, "region_map", lambda index: (t9a.PROVINCES, t9a.NAMES, t9a.SEA))
    air_navy._PICTURE.clear()
    pages = {"espionage": spy_page.render(t9b._ctx(t9b.SPY_SAVE)),
             "decisions": dlc_page.decisions_page(t9b._ctx(t9b.DLC_SAVE, tag="TST")),
             "air": air_page.render(t9a.ctx()), "navy": navy_page.render(t9a.ctx())}
    for name, page in pages.items():
        assert "Lever" in page, name
    return pages


def test_349_rendered_pages_offer_no_hidden_kind_when_filtered(monkeypatch):
    """Review of #383: the spy page's ``## Levers`` bullets (spy_mission, spy_operation,
    take_decision), the air page's (steer_air) and the decisions page's mid-line "Lever:
    take_decision" reached the model unfiltered."""
    pages = _rendered_pages(monkeypatch)
    raw = {name: _offered(page) for name, page in pages.items()}
    # spy_mission/spy_operation (#413) and take_decision (#428) are live: none is filtered; the
    # air page's steer_air line is gone (#412)
    assert not {"spy_mission", "spy_operation", "take_decision"} & raw["espionage"]
    assert "take_decision" not in raw["decisions"] and raw["air"] == set()
    for name, page in pages.items():
        out = live_routes.filter_levers(page)
        assert _offered(out) == set(), (name, _offered(out))
    spy = live_routes.filter_levers(pages["espionage"])
    assert "- spy_mission (build_intel_network" in spy                  # live since #413
    assert "not while the game runs: take_decision" not in spy                # live since #428
    assert "- recruit_operative: recruit as soon as" in spy
    air = live_routes.filter_levers(pages["air"])
    assert "- set_region_order air_superiority {region}: the standing order" in air     # #412
    assert "- air_mission {mission, region, level more|much_more|avoid|clear}: raises" in air
    navy = live_routes.filter_levers(pages["navy"])
    assert "- coast_defense {region, level} (not while the game runs: naval_blockade" in navy
    dec = live_routes.filter_levers(pages["decisions"])
    assert "Decisions taken so far: " in dec and "take_decision" in dec
    assert "Lever: none while the game runs (take_decision" not in dec


class _Index:
    def __init__(self, owners):
        self.states = {str(i): SimpleNamespace(owner=tag, provinces=[str(p) for p in provs],
                                               owner_changes=())
                       for i, (tag, provs) in enumerate(owners, 1)}


def test_349_an_occupied_province_the_game_refuses_is_not_promised_for_a_relaunch():
    """Review of #383: the domain now holds POL's provinces, but the compiled leaf builds only
    ``if is_owned_by = GER``. An occupied Polish province encodes, the game acks ok=2, and the
    model must not hear "goes into the plan: it takes effect at the next launch"."""
    from hoi4_harness import memchannel

    order = {"name": "queue_province_building",
             "arguments": {"province": 11, "building": "supply_hub", "count": 1}}
    delivery = baked.Delivery("GER", index=_Index([("GER", [1, 2]), ("POL", [10, 11])]))
    refused = memchannel.Ack(seq=1, op=mb_ops.OP_PROVINCE_BUILDING, args=(11, 1, 1), ok=2,
                             wall_s=0.3, game_hours=4)
    out, why, final = delivery._outcome("queue_province_building", refused, order)
    assert final and out.ok is False and out.guard is True
    assert "takes effect at the next launch" not in out.text and "goes into the plan" not in out.text
    assert "owns" in out.text and "peace" in out.text and "not GER's at launch" in out.text
    own = {**order, "arguments": {**order["arguments"], "province": 2}}
    out_own, _why, _ = delivery._outcome("queue_province_building", refused, own)
    assert out_own.ok is False and "no free slot" in out_own.text
    assert "takes effect at the next launch" not in out_own.text
    # other kinds keep the plan wording
    other, _w, _f = delivery._outcome("set_front_order", refused, {"name": "set_front_order"})
    assert other.ok is True and other.guard is True


@needs_game
def test_349_a_polish_province_leaf_is_guarded_by_ownership():
    """The premise of the test above, on the real compile: a leaf for a Polish province in GER's
    table builds only if GER owns it, so occupation alone gets ok=2."""
    channel = baked.offline_channel(INSTALL, "GER")
    polish = sorted(mb_ops._own_provinces(channel.index, "POL")
                    - mb_ops._own_provinces(channel.index, "GER"))[0]
    got = baked.compile_order("GER", {"name": "queue_province_building", "arguments": {
        "province": polish, "building": "supply_hub", "count": 1}}, channel)
    assert got.get("accepted"), got
    assert "is_owned_by = GER" in "\n".join(got.get("lines") or [])
