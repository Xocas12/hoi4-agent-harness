"""#246 item 23: an invade order says what a naval invasion needs (days, division cap, convoys,
superiority) and refuses the idea of a state with no coast."""

from __future__ import annotations

from types import SimpleNamespace

from hoi4_harness.env import HOI4Env
from hoi4_harness.types import GameState


def _env(coastal: bool):
    layer = SimpleNamespace(states={7: SimpleNamespace(provinces=[1, 2])},
                            provinces={1: SimpleNamespace(coastal=coastal),
                                       2: SimpleNamespace(coastal=False)})
    env = SimpleNamespace(adapter=SimpleNamespace(read_state=lambda: GameState(convoys=40)),
                          world=SimpleNamespace(layer=layer), index=None)
    env._state_id = lambda ident: HOI4Env._state_id(env, ident)
    return env


def test_a_coastal_state_gets_the_requirements():
    text = HOI4Env._invasion_preflight(_env(True), "7")
    assert text.startswith("Naval invasion: about 60 days to prepare, at most 4 divisions")
    assert "You have 40 convoys." in text


def test_a_landlocked_state_is_called_out():
    text = HOI4Env._invasion_preflight(_env(False), "7")
    assert text.startswith("State 7 has no coastal province: it cannot be invaded from the sea.")


def test_names_resolve_through_the_index():
    env = _env(True)
    env.index = SimpleNamespace(states={"7": SimpleNamespace(name="Kent")})
    assert HOI4Env._state_id(env, "kent") == 7
    assert HOI4Env._state_id(env, "Nowhere") is None
