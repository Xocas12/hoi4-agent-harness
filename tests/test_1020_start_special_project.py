"""#1020: a special project started directly, by the projects screen's own commands
(``CAttachScientistCommand`` then ``CStartProjectCommand``) through the command DLL. The layouts
are read from the executable and ``static``: the game here is a fake that takes each recipe as the
DLL would and writes the save it is asked for."""

import os
from pathlib import Path

import pytest

from hoi4_harness import cmdchannel, hooks, projectcmd, tools
from hoi4_harness import control_profile as CP

LAY = cmdchannel.load_layouts()
FACTORY = {int(LAY["commands"][n]["factory_rva"], 16): n
           for n in (projectcmd.START, projectcmd.ATTACH, "CAutosave")}
SPECS = {"sp_land_flamethrower_tank": {"specialization": "land"},
         "sp_air_jet_engine": {"specialization": "air"},
         "sp_land_done": {"specialization": "land"}}


def _program(pid, province, building, project=None, lead=None, support=()):
    out = f"\t\t\tprogram={{\n\t\t\t\tid={{ id={pid} type=83 }}\n\t\t\t\tcountry=\"GER\"\n"
    out += f"\t\t\t\tprovince={province}\n"
    if project:
        out += f"\t\t\t\tproject={project}\n"
    if support:
        out += "\t\t\t\tsupportive_scientist={\n" + "".join(
            f"\t\t\t\t\t{{\n\t\t\t\t\t\tscientist={{ id={s} type=73 }}\n\t\t\t\t\t}}\n" for s in support)
        out += "\t\t\t\t}\n"
    if lead:
        out += f"\t\t\t\tscientist={{\n\t\t\t\t\tscientist={{ id={lead} type=73 }}\n\t\t\t\t}}\n"
    return out + f'\t\t\t\tbuilding="{building}"\n\t\t\t}}\n'


def _project(name, pid, start=False, done=False):
    return (f"\t\t\t\t\t{name}={{\n\t\t\t\t\t\tid={{ id={pid} type=86 }}\n"
            f"\t\t\t\t\t\tstart={'yes' if start else 'no'}\n"
            f"\t\t\t\t\t\tcompleted={'yes' if done else 'no'}\n\t\t\t\t\t}}\n")


def _save(programs=None, other_scientist=False):
    programs = programs if programs is not None else (
        _program(2, 3499, "land_facility") + _program(7, 9388, "air_facility", "sp_air_jet_engine", 1935))
    pool = (_project("sp_land_flamethrower_tank", 9) + _project("sp_air_jet_engine", 5, start=True)
            + _project("sp_land_done", 11, done=True))
    sci = "".join(f"\t\t\tcharacter_status={{\n\t\t\t\tcharacter={{ id={c} type=73 }}\n"
                  f"\t\t\t\tscientist={s}\n\t\t\t}}\n"
                  for c, s in ((1922, "yes"), (1935, "yes"), (4703, "no")))
    other = ("\tPOL={\n\t\tcharacters={\n\t\t\tcharacter_status={\n\t\t\t\tcharacter={ id=5000 type=73 }\n"
             "\t\t\t\tscientist=yes\n\t\t\t}\n\t\t}\n\t}\n") if other_scientist else ""
    return ('HOI4txt\nplayer="POL"\ndate="1939.1.1.1"\ncountries={\n\tGER={\n'
            "\t\tcharacters={\n" + sci + "\t\t}\n"
            "\t\tprogram_status={\n\t\t\tproject_pool={\n\t\t\t\tproject={\n" + pool
            + "\t\t\t\t}\n\t\t\t}\n" + programs + "\t\t}\n\t}\n" + other + '}\nchecksum="abc"')


def _fields(recipe) -> dict[int, int]:
    out = {}
    for i in range(0, len(recipe.blob), cmdchannel._FIELD.size):
        off, _width, value = cmdchannel._FIELD.unpack_from(recipe.blob, i)
        out[off] = value
    return out


class Game:
    """The DLL's side: answers the class-test state read, writes the save, takes the commands."""

    def __init__(self, folder: Path, text: str, wrapper: bool = True):
        self.autosave = folder / "autosave.hoi4"
        self.text, self.wrapper = text, wrapper
        self.posted: list[tuple[str, dict]] = []
        self.tick, self.stamp = 0.0, 1_700_000_000
        self.guard = False

    def post_wait(self, recipe, timeout=5.0, **_kw):
        if recipe.flags & cmdchannel.FLAG_STATE:
            return cmdchannel.Ack(1, posted=False, check="wrapper" if self.wrapper else "raw")
        name = FACTORY[recipe.ctor_rva]
        if name == "CAutosave":
            self.autosave.write_text(self.text, encoding="utf-8")
            self.stamp += 10
            os.utime(self.autosave, (self.stamp, self.stamp))
            return cmdchannel.Ack(1, posted=True)
        assert recipe.flags & cmdchannel.FLAG_CLASS_TESTS
        self.posted.append((name, _fields(recipe)))
        return cmdchannel.Ack(1, posted=not self.guard, guard=self.guard, check="wrapper")

    def class_tests_on(self, timeout=5.0, **kw):
        # CommandChannel.class_tests_on: a state read acked check=wrapper
        ack = self.post_wait(cmdchannel.STATE, timeout)
        return bool(ack) and ack.check == "wrapper"

    def clock(self):
        self.tick += 0.25
        return self.tick


def _route(tmp_path, text, unproven=True, **kw):
    game = Game(tmp_path, text, **kw)
    route = projectcmd.ProjectRoute("GER", lambda: game, game.autosave, lambda: {"GER": 1},
                                    lambda: SPECS, unproven=unproven, clock=game.clock,
                                    sleep=lambda s: None, save_wait_s=5.0)
    return route, game


def _order(**args):
    return {"name": projectcmd.ORDER, "arguments": args}


def test_1020_offered_at_projects_command_and_not_below(monkeypatch):
    from hoi4_harness import live_routes

    command = CP.parse("commander")
    assert command.levels["projects"] == CP.COMMAND
    assert "start_special_project" in CP.DOMAINS["projects"].offered(CP.COMMAND)
    assert "start_special_project" not in CP.DOMAINS["projects"].offered(CP.DECIDE)
    # live only once the project route is built (live_routes.carry_by_command, as the raids)
    monkeypatch.setattr(live_routes, "_COMMAND", set())
    assert not live_routes.is_live(projectcmd.ORDER)
    assert projectcmd.ORDER not in {s.name for s in tools.order_specs("GER", live=True, profile=command)}
    live_routes.carry_by_command([projectcmd.ORDER])
    assert live_routes.is_live(projectcmd.ORDER)
    live = tools.order_specs("GER", live=True, profile=command)
    assert projectcmd.ORDER in {s.name for s in live}
    below = tools.order_specs("GER", live=True, profile=CP.parse("commander,projects=decide"))
    assert projectcmd.ORDER not in {s.name for s in below}
    assert CP.ROUTE_WORDS["projects-unproven"] == ("projects", "unproven")
    assert "projects" in command.route_words()
    assert "projects-unproven" in CP.parse("commander,unproven=projects").route_words()


def test_1020_the_cli_wires_the_project_route(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from hoi4_harness import cli, live_routes
    from hoi4_harness.baked import Delivery

    monkeypatch.setattr(live_routes, "_COMMAND", set())
    said = []
    delivery = Delivery("GER", None, enabled=False, queue=False)
    link = SimpleNamespace(channel=lambda: None, dll=Path("x.dll"))
    monkeypatch.setattr(cli, "_command_link", lambda args, run_dir, user, say: link)
    args = SimpleNamespace(command_route="projects-unproven", game_dir=str(tmp_path))
    got = cli._command_routes(args, "GER", delivery, None, tmp_path, tmp_path, said.append)
    route = delivery.command_routes[projectcmd.ORDER]
    assert isinstance(route, projectcmd.ProjectRoute) and route.unproven is True
    assert "projects" not in got and live_routes.is_live(projectcmd.ORDER)
    assert any("start_special_project goes through" in s for s in said)
    # without the DLL: no route, and the order stays hidden
    monkeypatch.setattr(live_routes, "_COMMAND", set())
    monkeypatch.setattr(cli, "_command_link", lambda args, run_dir, user, say: None)
    delivery = Delivery("GER", None, enabled=False, queue=False)
    cli._command_routes(args, "GER", delivery, None, tmp_path, tmp_path, said.append)
    assert projectcmd.ORDER not in delivery.command_routes
    assert not live_routes.is_live(projectcmd.ORDER)


def test_1020_attaches_the_scientist_then_starts_the_project(tmp_path):
    route, game = _route(tmp_path, _save())
    got = route(_order(project="sp_land_flamethrower_tank", scientist=1922))
    assert got.ok, got.text
    assert [n for n, _ in game.posted] == [projectcmd.ATTACH, projectcmd.START]
    attach, start = (f for _, f in game.posted)
    assert attach == {0x28: 83, 0x2c: 2, 0x30: 1, 0x34: 73, 0x38: 1922}
    assert start == {0x28: 83, 0x2c: 2, 0x30: 86, 0x34: 9}


def test_1020_a_facility_with_a_lead_needs_no_attach(tmp_path):
    text = _save(_program(2, 3499, "land_facility", lead=1922))
    route, game = _route(tmp_path, text)
    assert route(_order(project="sp_land_flamethrower_tank")).ok
    assert [n for n, _ in game.posted] == [projectcmd.START]


@pytest.mark.parametrize(("args", "programs", "why"), [
    ({"project": "sp_nope", "scientist": 1922}, None, "not in your project pool"),
    ({"project": "sp_air_jet_engine", "scientist": 1922}, None, "already under way"),
    ({"project": "sp_land_done", "scientist": 1922}, None, "is completed"),
    ({"project": "sp_land_flamethrower_tank", "scientist": 1922},
     _program(7, 9388, "air_facility"), "you have no land_facility"),
    ({"project": "sp_land_flamethrower_tank", "scientist": 1922},
     _program(2, 3499, "land_facility", "sp_land_other", 1935), "no free land_facility"),
    ({"project": "sp_land_flamethrower_tank", "scientist": 1922, "facility": 1},
     None, "no land_facility in province 1"),
    ({"project": "sp_land_flamethrower_tank", "scientist": 4703}, None, "not one of your scientists"),
    ({"project": "sp_land_flamethrower_tank", "scientist": 5000}, None, "not one of your scientists"),
    ({"project": "sp_land_flamethrower_tank", "scientist": 1935}, None, "works in another facility"),
    ({"project": "sp_land_flamethrower_tank"}, None, "has no scientist"),
])
def test_1020_refused_with_the_reason_and_nothing_posted(tmp_path, args, programs, why):
    route, game = _route(tmp_path, _save(programs, other_scientist=True))
    got = route(_order(**args))
    assert not got.ok and why in got.text, got.text
    assert game.posted == []


def test_1020_a_static_layout_posts_nothing_without_unproven(tmp_path):
    route, game = _route(tmp_path, _save(), unproven=False)
    # another build of the game: the layout is only read from its executable
    route.layouts = {**LAY, "commands": {**LAY["commands"], projectcmd.START: {
        **LAY["commands"][projectcmd.START], "status": "static"}}}
    got = route(_order(project="sp_land_flamethrower_tank", scientist=1922))
    assert not got.ok and "switched off in this setup" in got.text
    assert game.posted == []


def test_1020_nothing_posted_without_the_engines_class_tests(tmp_path):
    route, game = _route(tmp_path, _save(), wrapper=False)
    got = route(_order(project="sp_land_flamethrower_tank", scientist=1922))
    assert not got.ok and "wrapper" in got.text
    assert game.posted == []


def test_1020_the_engine_refusing_the_start_is_reported(tmp_path):
    route, game = _route(tmp_path, _save(_program(2, 3499, "land_facility", lead=1922)))
    game.guard = True
    got = route(_order(project="sp_land_flamethrower_tank"))
    assert not got.ok and got.guard and "game's own check" in got.text


def test_1020_without_the_command_route_the_order_is_refused_not_steered():
    hooks.load()
    order = hooks.ORDERS[projectcmd.ORDER]
    with pytest.raises(hooks.OrderError, match="projects screen's own command"):
        order.fn({"project": "sp_land_flamethrower_tank"}, "GER", None)


def test_1020_layouts_are_the_screens_commands_and_confirmed():
    for name in (projectcmd.START, projectcmd.ATTACH):
        lay = LAY["commands"][name]
        assert lay["mode"] == "factory" and lay["status"] == "confirmed"
        assert lay["needs"] == "class_tests" and lay["posted_by"] == ["session"]
