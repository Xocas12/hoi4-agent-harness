"""#428 / #427: the surface layer switched on in the live install.

``press``, ``take_decision`` and ``click_gui_button`` are Live on the ``surface`` op because the
live install (``baked.install_live_for``, run by every LLM country's responder) writes the press
tree and the row table; an alias's old arguments are rewritten as ``item`` before the op is
encoded; ``surface_ops`` is a hooks plugin, so the plan compiles the three through press in any
process; the same install writes the probe's three files; and a responder posts
``surface_probe`` once after a save reload. Runs on the fixture game and the invented surface mod.
"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from hoi4_harness import baked, hooks, live_routes, mb_ops, surface_ops, surface_page
from hoi4_harness.adapters.console import ConsoleChannel, ConsoleConfig
from hoi4_harness.identifiers import IdentifierIndex, Playset
from hoi4_harness.responder import Responder

HERE = Path(__file__).parent
GAME = HERE / "fixtures" / "modctx" / "game"
FIXTURE_MOD = HERE / "fixtures" / "surface_mod"
PROBE_FILES = ("common/scripted_effects/llmb_FIN_surface_probe.txt",
               "common/on_actions/llmb_FIN_surface_on_actions.txt",
               "llmb_FIN_surface_layout.txt")


@pytest.fixture(scope="module")
def channel():
    index = IdentifierIndex.build(Playset.from_paths(GAME, [FIXTURE_MOD]))
    driver = SimpleNamespace(dry_run=True, _sleep=lambda s: None)
    return ConsoleChannel(driver, ConsoleConfig(country="FIN"), index=index, sleep=lambda s: None)


@pytest.fixture(scope="module")
def installed(channel, tmp_path_factory):
    mod_dir = tmp_path_factory.mktemp("mod")
    written = baked.install_live_for(mod_dir, "FIN", channel)
    return mod_dir, written


def test_428_route_table_lists_press_and_its_aliases_live_on_the_surface_op():
    live_routes.refresh()
    for kind in ("press", "take_decision", "click_gui_button"):
        assert live_routes.route(kind) == live_routes.Live(surface_ops.OP_NAME), kind
        assert live_routes.is_live(kind)
    assert surface_ops.ROUTES == surface_ops.LIVE_KINDS == ("press", "take_decision", "click_gui_button")


def test_428_alias_arguments_are_rewritten_as_item_before_the_op():
    norm = mb_ops.normalise_order({"name": "take_decision",
                                   "arguments": {"decision_id": "FIN_hold_a_vote", "times": 2}}, None)
    assert norm["arguments"] == {"item": "FIN_hold_a_vote", "times": 2}
    norm = mb_ops.normalise_order({"name": "click_gui_button",
                                   "arguments": {"gui": "FIN_council_gui", "button": "fin_member_pick_click",
                                                 "row": 4}}, None)
    assert norm["arguments"] == {"item": "FIN_council_gui.fin_member_pick_click", "row": 4}
    name, args = mb_ops.order_to_op(norm)
    assert name == surface_ops.OP_NAME and args["item"] == "FIN_council_gui.fin_member_pick_click"
    # press keeps its item; an order with no item is left for the encode to refuse
    kept = mb_ops.normalise_order({"name": "press", "arguments": {"item": "x"}}, None)
    assert kept["arguments"] == {"item": "x"}
    assert mb_ops.normalise_order({"name": "take_decision", "arguments": {}}, None)["arguments"] == {}


def test_428_surface_ops_is_a_plugin_so_take_decision_always_compiles_through_press():
    assert "surface_ops" in hooks.PLUGINS
    assert {"surface_probe", "surface_page"} <= set(hooks.PLUGINS)
    hooks.load()
    for kind in ("press", "take_decision", "click_gui_button"):
        assert hooks.ORDERS[kind].fn.__module__ == surface_ops.__name__, kind


def test_428_live_install_writes_the_press_tree_and_an_alias_encodes_to_its_row(installed):
    mod_dir, written = installed
    names = {p.relative_to(mod_dir).as_posix() for p in written}
    assert {"common/scripted_effects/llmb_surface_FIN.txt", "llmb_surface_FIN.json",
            "llmb_mb_tables_FIN.json"} <= names
    rows = json.loads((mod_dir / "llmb_surface_FIN.json").read_text(encoding="utf-8"))
    ids = [r["id"] for r in rows["rows"]]
    tables, op_table = mb_ops.load_installed(mod_dir, "FIN")
    assert tables.extra[surface_ops.ITEMS_TABLE] == tuple(ids)
    # the path memchannel.deliver_order takes: normalise, route, encode from the installed tables
    order = mb_ops.normalise_order({"name": "take_decision",
                                    "arguments": {"decision_id": "FIN_hold_a_vote"}}, None)
    name, args = mb_ops.order_to_op(order, op_table)
    number, cells = mb_ops.encode_installed(name, args, tables, op_table)
    assert number == op_table[surface_ops.OP_NAME]["op"]
    assert cells[0] == ids.index("FIN_hold_a_vote") + 1
    order = mb_ops.normalise_order({"name": "click_gui_button", "arguments": {
        "gui": "FIN_council_gui", "button": "fin_member_pick_click", "row": 4}}, None)
    cells = mb_ops.encode_installed(*mb_ops.order_to_op(order, op_table), tables, op_table)[1]
    assert cells[0] == ids.index("FIN_council_gui.fin_member_pick_click") + 1 and cells[3] == 4
    tree = (mod_dir / surface_ops.dispatch_file("FIN")).read_text(encoding="utf-8")
    assert "llmb_sf_press_FIN = {" in tree and "activate_decision = FIN_hold_a_vote" in tree


def test_427_live_install_writes_the_probe_files_for_the_country(installed):
    mod_dir, written = installed
    names = {p.relative_to(mod_dir).as_posix() for p in written}
    assert set(PROBE_FILES) <= names
    for rel in PROBE_FILES:
        assert (mod_dir / rel).is_file() and (mod_dir / rel).stat().st_size > 0
    layout = json.loads((mod_dir / PROBE_FILES[2]).read_text(encoding="utf-8"))
    assert layout["tag"] == "FIN"


def test_427_write_live_files_puts_back_probe_files_a_plan_install_removed(channel, tmp_path):
    for rel in PROBE_FILES:
        assert not (tmp_path / rel).exists()
    written = baked.write_live_files(tmp_path, "FIN", channel.index)
    assert set(PROBE_FILES) <= {p.relative_to(tmp_path).as_posix() for p in written}
    # present: left alone (the probe is not rebuilt on every plan commit)
    again = baked.write_live_files(tmp_path, "FIN", channel.index)
    assert not set(PROBE_FILES) & {p.relative_to(tmp_path).as_posix() for p in again}


def test_428_a_failed_press_install_writes_a_stub_and_refuses_presses_saying_why(
        channel, tmp_path, monkeypatch, capsys):
    def boom(*a, **k):
        raise RuntimeError("no catalog")

    monkeypatch.setattr(surface_ops, "install", boom)
    written = baked.install_live_for(tmp_path, "FIN", channel)
    assert (tmp_path / mb_ops.ops_file("FIN")).is_file()
    assert set(PROBE_FILES) <= {p.relative_to(tmp_path).as_posix() for p in written}
    assert "press tree was not written (RuntimeError: no catalog)" in capsys.readouterr().out
    # the op file's leaf still has its effect: the mod loads
    stub = (tmp_path / surface_ops.dispatch_file("FIN")).read_text(encoding="utf-8")
    assert "llmb_sf_press_FIN = {" in stub and "ok=0" in stub
    tables, op_table = mb_ops.load_installed(tmp_path, "FIN")
    order = mb_ops.normalise_order({"name": "take_decision",
                                    "arguments": {"decision_id": "FIN_hold_a_vote"}}, None)
    with pytest.raises(mb_ops.OpError, match=mb_ops.NOT_LIVE_ITEM):
        mb_ops.encode_installed(*mb_ops.order_to_op(order, op_table), tables, op_table)


def test_428_an_op_leaf_is_never_written_without_its_effect(channel, tmp_path):
    """mb_ops.install_live alone (no baked wrapper) writes the press tree with the op file."""
    import re

    mb_ops.install_live(tmp_path, ["FIN"], channel)
    ops = (tmp_path / mb_ops.ops_file("FIN")).read_text(encoding="utf-8")
    called = set(re.findall(r"\b(llmb_sf_\w+) = yes", ops))
    assert called == {"llmb_sf_press_FIN"}
    defined = "\n".join(p.read_text(encoding="utf-8")
                        for p in (tmp_path / "common" / "scripted_effects").glob("*.txt"))
    for name in called:
        assert re.search(rf"^{name} = \{{", defined, re.M), name


def test_428_rows_with_no_live_leaf_are_refused_before_they_are_posted(installed):
    """A targeted decision whose listed target is not in the tags table (and an AI-steered item
    without the steering patch) has no leaf: the encode refuses them with the reason, and the
    Delivery says it will not happen while this game runs (not "at the next launch")."""
    mod_dir, _ = installed
    raw = json.loads((mod_dir / "llmb_surface_FIN.json").read_text(encoding="utf-8"))
    rows = {r["id"]: r for r in raw["rows"]}
    assert rows["FIN_hold_a_vote"]["live"] is True
    # the live install now installs steer_patch first (#439, parity 2b), so an AI-steered item
    # has its leaf; without the patch it is refused (test_surface_ops)
    steered = rows["FIN_council_continuous"]
    assert steered["live"] is True
    tables, op_table = mb_ops.load_installed(mod_dir, "FIN")
    for item in [i for i, r in rows.items() if not r["live"]]:
        args = mb_ops.order_to_op({"name": "press", "arguments": {"item": item}}, op_table)[1]
        with pytest.raises(mb_ops.OpError, match=mb_ops.NOT_LIVE_ITEM) as err:
            mb_ops.encode_installed(surface_ops.OP_NAME, args, tables, op_table)
        out = baked.Delivery._plan("press", str(err.value))
        assert out.ok is False and "will not happen while this game runs" in out.text


@pytest.mark.parametrize("first", [
    "", "from hoi4_harness import surface_ops", "from hoi4_harness import hooks; hooks.load()",
    "from hoi4_harness import tools", "from hoi4_harness import baked",
    "from hoi4_harness import live_routes; live_routes.routes()",
    "from hoi4_harness.modcontext import catalog", "from hoi4_harness import surface_probe"])
def test_428_all_ops_collects_the_surface_op_whatever_is_imported_first(first):
    import subprocess
    import sys

    code = (f"{first}\nfrom hoi4_harness import mb_ops, live_routes\n"
            "names = [o.name for o in mb_ops.all_ops()]\n"
            "assert 'surface_ops.surface' in names, names\n"
            "assert live_routes.route('take_decision') == live_routes.Live('surface_ops.surface')\n")
    src = str(HERE.parent / "src")
    env = {**__import__("os").environ, "PYTHONPATH": src}
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env=env,
                          cwd=str(HERE.parent), timeout=120)
    assert done.returncode == 0, done.stderr[-2000:]


def _bare_responder(live=True):
    r = Responder.__new__(Responder)
    r.tag, r.live = "FIN", live
    posted = []
    r.delivery = SimpleNamespace(
        probe=lambda op, args, key, rule=None: posted.append((op, args, key)) or object())
    r._log = lambda line: None
    return r, posted


def test_427_after_a_save_reload_the_responder_posts_surface_probe_once():
    surface_page.reset()
    r, posted = _bare_responder()
    state = surface_page.state_for("FIN")
    state.feed(["LLMB|v5|surfbegin|tag=FIN|h=x|date=1937.3.1|full=1", "LLMB|v5|surfend|tag=FIN"])
    assert not r.probe_after_reload() and posted == []
    state.feed(["LLMB|v5|surfbegin|tag=FIN|h=x|date=1936.6.1|full=0"])     # an earlier save
    assert state.rewound
    assert r.probe_after_reload()
    assert posted == [("surface_probe.surface_probe", {}, "surface_probe|1936-06-01")]
    assert not r.probe_after_reload() and len(posted) == 1                # once per reload
    state.feed(["LLMB|v5|surfbegin|tag=FIN|h=x|date=1936.3.1|full=0"])     # reloaded again first
    assert r.probe_after_reload() and len(posted) == 2                    # the flag was lost: again
    state.feed(["LLMB|v5|surfbegin|tag=FIN|h=x|date=1936.3.2|full=1"])     # the full run came
    assert not state.rewound and not r.probe_after_reload()
    state.feed(["LLMB|v5|surfbegin|tag=FIN|h=x|date=1936.1.5|full=0"])     # a second reload
    assert r.probe_after_reload() and len(posted) == 3
    surface_page.reset()


def test_427_no_probe_post_without_the_live_channel():
    surface_page.reset()
    r, posted = _bare_responder(live=False)
    state = surface_page.state_for("FIN")
    state.feed(["LLMB|v5|surfbegin|tag=FIN|h=x|date=1937.3.1|full=1",
                "LLMB|v5|surfbegin|tag=FIN|h=x|date=1936.6.1|full=0"])
    assert state.rewound and not r.probe_after_reload() and posted == []
    surface_page.reset()
