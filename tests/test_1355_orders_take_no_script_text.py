"""#1355: no order or condition argument may carry effect or trigger script.

The inbox holds only lines the harness builds from checked values. One check at the compile
entry refuses a string holding script characters before any order code runs, for every order
family (hooks orders, baked_effects orders, the catalog's actions), conditions, set_focus_path
and answer_events."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from hoi4_harness import baked, baked_effects, hooks, tools
from hoi4_harness.actions import catalog

PAYLOADS = [
    "x } add_nuclear_bombs = 1 {",
    "x\nGER = { add_political_power = 1000 }",
    'x" add_nuclear_bombs = 1 #',
    "x\r\nset_country_flag = y",
    "has_war = yes",
    "num_of_nukes > 0",
]


def _string_params(parameters: dict) -> list[str]:
    props = (parameters or {}).get("properties") or {}
    return [k for k, v in props.items()
            if isinstance(v, dict) and v.get("type") in (None, "string") and "enum" not in v]


def _all_orders() -> list[tuple[str, str]]:
    hooks.load()
    cases = []
    for name, order in hooks.ORDERS.items():
        cases += [(name, k) for k in _string_params(order.parameters) or ["target"]]
    for name, order in baked_effects.ORDERS.items():
        cases += [(name, k) for k in _string_params(order.parameters) or ["target"]]
    for name in baked.ACTIONS:
        spec = catalog.get(name)
        params = _string_params(spec.parameters) if spec else []
        cases += [(name, k) for k in params or ["target"]]
    return sorted(set(cases))


class _Ran(Exception):
    pass


@pytest.fixture
def no_order_code(monkeypatch):
    """Every order body raises _Ran if reached: the check must refuse first."""
    hooks.load()

    def ran(*_a, **_k):
        raise _Ran

    for name, order in list(hooks.ORDERS.items()):
        monkeypatch.setitem(hooks.ORDERS, name, hooks.PlanOrder(
            order.name, order.description, order.parameters, ran))
    monkeypatch.setattr(baked_effects, "compile_order", ran)
    return SimpleNamespace(index=None, plan=ran, config=SimpleNamespace(effect_command="e"))


ORDER_CASES = _all_orders()


def test_1355_every_family_is_covered():
    names = {n for n, _ in ORDER_CASES}
    hooks.load()
    assert set(hooks.ORDERS) <= names
    assert set(baked_effects.ORDERS) <= names
    assert set(baked.ACTIONS) <= names
    assert len(ORDER_CASES) > 60


@pytest.mark.parametrize("name,param", ORDER_CASES)
def test_1355_every_order_refuses_script_in_each_string_parameter(no_order_code, name, param):
    compile_fn = tools.compile_with_channel(no_order_code)
    for payload in PAYLOADS:
        got = compile_fn("GER", {"name": name, "arguments": {param: payload}})
        assert got.get("refused"), (name, param, payload, got)
        assert "never script" in got["reason"], (name, param, payload, got)


@pytest.mark.parametrize("arguments", [
    {"targets": ["ENG", "x } add_nuclear_bombs = 1 {"]},
    {"options": {"x = y": 1}},
    {"options": {"a": {"b": ["c\nd"]}}},
])
def test_1355_script_is_refused_at_any_depth_and_in_keys(no_order_code, arguments):
    hooks.load()
    for name in (sorted(hooks.ORDERS)[0], sorted(baked_effects.ORDERS)[0], baked.ACTIONS[0]):
        got = tools.compile_with_channel(no_order_code)("GER", {"name": name,
                                                                "arguments": arguments})
        assert got.get("refused") and "never script" in got["reason"], (name, got)


@pytest.mark.parametrize("cond", [
    {"at_war_with": "ENG } add_nuclear_bombs = 1 {"},
    {"not": {"at_war_with": "ENG\nGER = { add_political_power = 1000 }"}},
    [{"always": True}, {"has_country_flag": 'x" #'}],
    {"all": [{"after": "1938.6.1"}, {"before": "1939.1.1 > 0"}]},
])
def test_1355_a_condition_refuses_script(cond):
    with pytest.raises(baked.PlanError, match="never script"):
        baked.trigger(cond, {"GER", "ENG"})


def test_1355_focus_path_and_event_answers_refuse_script(no_order_code):
    compile_fn = tools.compile_with_channel(no_order_code)
    for order in (
        {"name": baked.FOCUS_ORDER, "arguments": {"focuses": ["GER_x } add_nuclear_bombs = 1 {"]}},
        {"name": baked.FOCUS_ORDER, "arguments": {"goal": "GER_x\nset_country_flag = y"}},
        {"name": baked.EVENT_ORDER, "arguments": {"events": {"x = y": 1}}},
        {"name": baked.EVENT_ORDER, "arguments": {"events": {"germany.1": 'a" #'}}},
    ):
        got = compile_fn("GER", order)
        assert got.get("refused") and "never script" in got["reason"], (order, got)


@pytest.mark.parametrize("value", ["Infantry Division", "germany.1.a", "Panzer-Division (1939)",
                                   "1938.6.1", "GER", 64, 1.5, True, None, ["ENG", "FRA"],
                                   {"name": "Fallschirmjager", "count": 3}])
def test_1355_ordinary_names_pass(value):
    baked.refuse_script_text(value, "x")


def test_1355_ordinary_conditions_still_compile():
    assert baked.trigger({"after": "1938.6.1"}) == "date > 1938.6.1"
    assert baked.trigger({"at_war": True}) == "has_war = yes"
