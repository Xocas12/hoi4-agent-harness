"""#1244: a resource bought from a named country by the trade screen's own command. The layout is read
from the executable and ``static``: nothing here is posted into a game. The game is a fake that takes
each recipe as the DLL would and writes the save when asked."""

import os
import struct
from pathlib import Path
from types import SimpleNamespace

import pytest

from hoi4_harness import cli, cmdchannel, control_profile, designs, live_routes, tools, tradecmd
from hoi4_harness.baked import Delivery
from hoi4_harness.hooks import ViewContext

LAY = cmdchannel.load_layouts()
FACTORY = {n: int(LAY["commands"][n]["factory_rva"], 16) for n in (tradecmd.TRADE, tradecmd.SAVE)}
SPECS = {"oil": {"lot": 8, "convoys": 0.1}, "rubber": {"lot": 8, "convoys": 0.1},
         "steel": {"lot": 8, "convoys": 0.1}}
TAGS = ("GER", "ROM", "SWE", "USA", "SOV", "NOR", "SWI")


def deal(buyer="GER", resource="oil", units=16, civ=2, efficiency=1):
    return (f'\t\t\texport={{\n\t\t\t\tid={{ id=1 type=4713 }}\n\t\t\t\tcountry="{buyer}"\n'
            f'\t\t\t\tefficiency={efficiency}\n\t\t\t\treceiver="{buyer}"\n\t\t\t\tresource={resource}\n'
            f"\t\t\t\tdelivered={units}\n\t\t\t\tstart_date=\"1939.1.1.1\"\n\t\t\t\trequired_cic={civ}\n"
            f"\t\t\t\tlended_cic={civ}\n\t\t\t}}\n")


def seller(to_export="oil=60", exported="oil=0", route=1, exports=""):
    way = f"\t\t\t\t\ttype={route}\n" if route else ""
    return (f'\t\tresources={{\n\t\t\tdelivery_routes={{\n\t\t\t\tGER={{\n{way}\t\t\t\t\tsender="X"\n'
            f"\t\t\t\t}}\n\t\t\t}}\n\t\t\tauto_import_enabled=no\n\t\t\tproduced={{\n\t\t\t\toil=80\n\t\t\t}}\n"
            f"\t\t\tto_export={{\n\t\t\t\t{to_export}\n\t\t\t}}\n\t\t\texported={{\n\t\t\t\t{exported}\n"
            f"\t\t\t}}\n{exports}\t\t}}\n")


def save_text(date="1939.7.2.5", free=5, auto="no", have=10, need=-22, convoys=30, extra="", **sellers):
    """GER lacks 12 oil. ROM sells by land, USA by sea, SWE has none, SOV has no route; GER is at war
    with NOR and SWI has an embargo on it."""
    countries = {"ROM": seller(), "USA": seller(route=2), "SWE": seller("steel=40"),
                 "SOV": seller(route=0), "NOR": seller(), "SWI": seller(), **sellers}
    variables = "" if free is None else f"\t\t\tllmb_avail_civ=0\n\t\t\tllmb_trade_civ={free}\n"
    out = (f'HOI4txt\nplayer="POL"\ndate="{date}"\ncountries={{\n\tGER={{\n\t\tvariables={{\n{variables}'
           f"\t\t\tother=1\n\t\t}}\n\t\tresources={{\n\t\t\tauto_import_enabled={auto}\n\t\t\tproduced={{\n"
           f"\t\t\t\toil=10\n\t\t\t}}\n\t\t\timported={{\n\t\t\t}}\n\t\t\tto_use={{\n\t\t\t\t{{\n\t\t\t\t\toil={have}\n"
           f"\t\t\t\t}}\n {{\n\t\t\t\t}}\n {{\n\t\t\t\t\toil={need}\n\t\t\t\t}}\n \n\t\t\t}}\n\t\t}}\n"
           f"\t\tconvoys={{\n\t\t\tequipment={{\n\t\t\t\tequipment={{\n\t\t\t\t\tid={{ id=46 type=70 }}\n"
           f"\t\t\t\t\tamount={convoys}\n\t\t\t\t}}\n\t\t\t}}\n\t\t}}\n"
           '\t\tdiplomacy={\n\t\t\tactive_relations={\n\t\t\t\tNOR={\n\t\t\t\t\twar_relation={\n'
           '\t\t\t\t\t\tfirst="GER"\n\t\t\t\t\t\tsecond="NOR"\n\t\t\t\t\t\tstart_date="1939.6.1.1"\n'
           "\t\t\t\t\t}\n\t\t\t\t}\n\t\t\t}\n\t\t}\n\t}\n")
    for tag, body in countries.items():
        relation = ('\t\tdiplomacy={\n\t\t\tactive_relations={\n\t\t\t\tGER={\n\t\t\t\t\tembargo={\n'
                    '\t\t\t\t\t\tfirst="SWI"\n\t\t\t\t\t\tsecond="GER"\n\t\t\t\t\t}\n\t\t\t\t}\n\t\t\t}\n'
                    "\t\t}\n" if tag == "SWI" else "")
        out += f"\t{tag}={{\n{body}{relation}\t}}\n"
    return out + extra + '}\nchecksum="abc"'


class Game:
    """The DLL's side: writes the save when asked, takes the command."""

    def __init__(self, folder: Path, **save):
        self.autosave, self.save = folder / "autosave.hoi4", save
        self.posted, self.answer = [], cmdchannel.Ack(1, posted=True)
        self.tick, self.stamp = 0.0, 1_700_000_000

    def post_wait(self, recipe, timeout=5.0, **_kw):
        if recipe.ctor_rva == FACTORY[tradecmd.SAVE]:
            self.autosave.write_text(save_text(**self.save), encoding="utf-8")
            self.stamp += 10
            os.utime(self.autosave, (self.stamp, self.stamp))
            return cmdchannel.Ack(1, posted=True)
        assert recipe.ctor_rva == FACTORY[tradecmd.TRADE]
        rows = {o: v for o, _w, v in (struct.unpack_from("<HHi", recipe.blob, i * 8) for i in range(3))}
        self.posted.append((rows[0x28], rows[0x2c], recipe.blob[24:].rstrip(b"\0").decode(), rows[0x38]))
        return self.answer

    def clock(self):
        self.tick += 0.25
        return self.tick


@pytest.fixture(autouse=True)
def _playset(monkeypatch):
    monkeypatch.setattr(tradecmd, "resources", lambda index: SPECS)


def route(game, folder, unproven=True, say=None):
    return tradecmd.TradeRoute("GER", lambda: game, game.autosave,
                               lambda: {t: n for n, t in enumerate(TAGS, 1)}, None, folder,
                               unproven=unproven, clock=game.clock, sleep=lambda s: None, log=say)


def order(resource="oil", country="ROM", amount=16):
    return {"name": "trade_resource",
            "arguments": {"resource": resource, "country": country, "amount": amount}}


# --- the order ------------------------------------------------------------------------------------

def test_1244_a_country_buys_n_units_of_a_named_resource_from_a_named_country(tmp_path):
    game = Game(tmp_path)
    got = route(game, tmp_path)(order())
    assert got.ok and game.posted == [(1, 2, "oil", 16)]            # buyer GER, seller ROM
    assert "16 oil from ROM, 2 civilian factories, by land" in got.text
    assert "balance goes from -12 to about 4" in got.text and "trade review" not in got.text


def test_1244_the_amount_is_rounded_up_to_whole_factories_and_said(tmp_path):
    game = Game(tmp_path)
    got = route(game, tmp_path)(order(amount=12))
    assert got.ok and game.posted[0][3] == 16
    assert "rounded up from 12: a civilian factory buys 8" in got.text


def test_1244_a_purchase_a_lot_above_the_need_names_the_risk(tmp_path):
    game = Game(tmp_path)
    got = route(game, tmp_path)(order(amount=24))
    assert got.ok and "trade review will probably cut it back" in got.text


def test_1244_a_running_deal_is_changed_and_ended(tmp_path):
    rom = seller(exported="oil=16", exports=deal())
    game = Game(tmp_path, ROM=rom, free=1)
    r = route(game, tmp_path)
    got = r(order(amount=24))                       # one factory more, and one is free
    assert got.ok and game.posted == [(1, 2, "oil", 24)] and "(was 16 for 2)" in got.text
    got = r(order(amount=0))
    assert got.ok and game.posted[-1] == (1, 2, "oil", 0) and "2 civilian factories come back" in got.text
    assert not r(order(amount=16)).ok               # the save still shows it: nothing to do
    assert len(game.posted) == 2


def test_1244_a_smaller_deal_needs_no_free_factory(tmp_path):
    game = Game(tmp_path, ROM=seller(exported="oil=16", exports=deal()), free=0)
    assert route(game, tmp_path)(order(amount=8)).ok and game.posted == [(1, 2, "oil", 8)]


@pytest.mark.parametrize("args, save, why", [
    ({"country": "NOR"}, {}, "you are at war with NOR"),
    ({"country": "SWI"}, {}, "SWI has an embargo on GER"),
    ({"country": "SOV"}, {}, "no land or sea route from SOV"),
    ({"country": "SWE"}, {}, "SWE has no oil left to sell"),
    ({"amount": 64}, {}, "ROM has 60 oil for you"),
    ({"amount": 48}, {}, "it takes 6 more civilian factories and 5 are free"),
    ({}, {"free": None}, "does not say yet how many civilian factories"),
    ({}, {"auto": "yes"}, "Automatic Importing is on"),
    ({"country": "USA"}, {"convoys": 1}, "at least 2 convoys; you have 1"),
    ({"amount": 0}, {}, "you buy no oil from ROM"),
    ({"amount": -8}, {}, "whole number of units"),
    ({"resource": "gold"}, {}, "there is no resource 'gold'"),
    ({"country": "GER"}, {}, "cannot buy from itself"),
    ({"country": "XXX"}, {}, "there is no country 'XXX'"),
])
def test_1244_what_the_trade_screen_would_not_take_is_refused_before_posting(tmp_path, args, save, why):
    game = Game(tmp_path, **save)
    got = route(game, tmp_path)(order(**args))
    assert not got.ok and why in got.text and game.posted == []


def test_1244_other_buyers_units_are_not_offered(tmp_path):
    rom = seller(exported="oil=48", exports=deal("SWE", units=32, civ=4) + deal(units=16))
    text = save_text(ROM=rom)
    with pytest.raises(tradecmd.Refused, match="ROM has 28 oil for you, your own deal counted in"):
        tradecmd.plan(order(amount=32)["arguments"], text, "GER", SPECS)


def test_1244_a_deal_partly_undelivered_counts_as_ordered():
    # exported counts 16 ordered, 9 arrive: the 7 are this buyer's when nobody else is short
    res = tradecmd.block(tradecmd.S.SaveScan(save_text(
        ROM=seller(exported="oil=16", exports=deal(units=9, efficiency=0.56)))), "ROM")
    assert tradecmd.offer(res, "GER", "oil", 8) == {"units": 60, "mine": 16.0, "factories": 2,
                                                    "delivered": 9.0, "running": True}


def test_1244_orders_of_one_day_share_the_free_factories_counted_that_day(tmp_path):
    game = Game(tmp_path, free=3)
    r = route(game, tmp_path)
    assert r(order(amount=16)).ok
    got = r(order(country="USA", amount=16))
    assert not got.ok and "2 more civilian factories and 3 are free, 2 of them taken" in got.text
    game.save["date"] = "1939.7.3.5"                # the mod has counted again
    assert r(order(country="USA", amount=16)).ok


# --- what became of it ------------------------------------------------------------------------------

def _follow(r, text, monkeypatch):
    monkeypatch.setattr(designs, "own_save", lambda tag, ctx=None: SimpleNamespace(text=text))
    return r.kept()


def test_1244_a_purchase_the_game_cut_or_ended_is_told_once(tmp_path, monkeypatch):
    r = route(Game(tmp_path), tmp_path)
    assert r(order(amount=24)).ok
    assert _follow(r, save_text(), monkeypatch) == []               # the save read before posting
    full = seller(exported="oil=24", exports=deal(units=24, civ=3))
    assert _follow(r, save_text("1939.7.4.5", ROM=full), monkeypatch) == []
    r = route(Game(tmp_path), tmp_path)                             # kept over a restart
    cut = seller(exported="oil=16", exports=deal())
    news = _follow(r, save_text("1939.7.6.5", ROM=cut), monkeypatch)
    assert len(news) == 1 and "24 oil from ROM" in news[0] and "2 civilian factories" in news[0]
    assert "trims imports above the need" in news[0]
    assert _follow(r, save_text("1939.7.7.5", ROM=cut), monkeypatch) == []
    news = _follow(r, save_text("1939.7.8.5"), monkeypatch)
    assert len(news) == 1 and "gone" in news[0]
    assert _follow(r, save_text("1939.7.9.5"), monkeypatch) == []


def test_1244_a_deal_ended_by_a_lost_route_says_so_and_one_you_ended_says_nothing(tmp_path, monkeypatch):
    r = route(Game(tmp_path), tmp_path)
    assert r(order()).ok
    news = _follow(r, save_text("1939.7.6.5", ROM=seller(route=0)), monkeypatch)
    assert "no land or sea route" in news[0] and "review" not in news[0]
    game = Game(tmp_path, ROM=seller(exported="oil=16", exports=deal()))
    r = route(game, tmp_path)
    assert r(order(amount=0)).ok and _follow(r, save_text("1939.7.6.5"), monkeypatch) == []


def test_1244_an_earlier_save_loaded_is_not_a_cut(tmp_path, monkeypatch):
    r = route(Game(tmp_path), tmp_path)
    tradecmd.ROUTES["GER"] = r
    try:
        assert r(order()).ok
        tradecmd.new_timeline("GER")
        assert _follow(r, save_text("1939.5.1.5"), monkeypatch) == []
        assert _follow(r, save_text("1939.8.1.5"), monkeypatch) == [] == tradecmd.tick("GER")
    finally:
        tradecmd.ROUTES.pop("GER", None)


# --- what is seen ---------------------------------------------------------------------------------

def _look(text, ident=None):
    ctx = ViewContext(tag="GER")
    ctx._text = text
    return tradecmd.trade(ctx, ident)


def test_1244_the_view_shows_balances_deals_and_who_sells_what_is_short():
    got = _look(save_text(ROM=seller(exported="oil=16", exports=deal())))
    assert got["resources"]["oil"] == {"produced": 10.0, "imported": 0.0, "exported": 0.0,
                                       "needed": 22.0, "balance": -12.0}
    assert got["free_civilian_factories"] == 5 and got["convoys_in_all"] == 30
    assert got["you_buy"] == [{"country": "ROM", "resource": "oil", "delivered": 16.0,
                               "civilian_factories": 2, "since": "1939.1.1"}]
    assert [(r["country"], r["units_at_least"], r["by"]) for r in got["who_sells_what_you_lack"]["oil"]] \
        == [("ROM", 60, "land"), ("USA", 60, "sea")]
    one = _look(save_text(), "oil")
    assert one["sellers"][0] == {"country": "ROM", "units_at_least": 60, "civilian_factories_for_all": 8,
                                 "by": "land"}
    assert one["cannot_sell_to_you"] == [
        "SOV: there is no land or sea route from SOV to you", "NOR: you are at war with NOR",
        "SWI: SWI has an embargo on GER"]
    assert "no resource 'gold'" in _look(save_text(), "gold")["error"]


# --- the layout, the wiring and the docs -------------------------------------------------------------

def test_1244_the_layout_is_static_and_posts_only_opted_in(tmp_path):
    assert LAY["commands"][tradecmd.TRADE]["status"] == "static"
    game = Game(tmp_path)
    r = route(game, tmp_path, unproven=False)
    assert not r.usable() and not r(order()).ok and game.posted == []


@pytest.mark.parametrize("spec, offered", [
    ("standard,trade=command,unproven=trade", True), ("standard,trade=command", False)])
def test_1244_trade_command_puts_the_order_on_the_route(tmp_path, monkeypatch, spec, offered):
    monkeypatch.setattr(live_routes, "_COMMAND", set())
    monkeypatch.setattr(live_routes, "_REPLACED", {})
    monkeypatch.setattr(cli, "_command_link",
                        lambda *a, **k: SimpleNamespace(channel=lambda: None, dll=Path("x.dll")))
    delivery = Delivery("GER", None, enabled=False, queue=False)
    profile = control_profile.parse(spec)
    args = SimpleNamespace(command_route=",".join(profile.route_words()), game_dir=str(tmp_path))
    said = []
    try:
        cli._command_routes(args, "GER", delivery, None, tmp_path, tmp_path, said.append)
        assert (tradecmd.ORDER in delivery.command_routes) is offered
        assert (tradecmd.ORDER in live_routes._COMMAND) is offered
        assert ("GER" in tradecmd.ROUTES) is offered
    finally:
        tradecmd.ROUTES.pop("GER", None)
    assert any("trade" in s for s in said)


def test_1244_the_order_says_the_risk_and_offers_no_automatic_importing():
    text = tradecmd.hooks.ORDERS[tradecmd.ORDER].description
    assert "trims what is above the need" in text and "0 ends it" in text
    assert not [k for k in tools.kinds(include_refused=True) if "auto_import" in k]
    assert not [c for c in LAY["commands"] if "AutoImport" in c]


def test_1244_the_mod_keeps_the_free_factories_in_the_save():
    text = (Path(__file__).resolve().parents[1] / "mod" / "llm_bridge" / "common" / "scripted_effects"
            / "llm_bridge_telemetry.txt").read_text(encoding="utf-8")
    assert f"set_variable = {{ {tradecmd.FREE} = num_of_civilian_factories_available_for_projects }}" in text
