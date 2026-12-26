"""State lookups by an unaccented or a country-specific name (#609)."""

import pytest

from hoi4_harness.identifiers import IdentifierIndex, Playset
from hoi4_harness.types import ActionCall

NAMES = """l_english:
 STATE_10:0 "Warsaw"
 POL_STATE_10:0 "Warszawa"
 STATE_86:0 "Poznań"
 GER_STATE_86:0 "Posen"
 STATE_87:0 "Breslau"
 POL_STATE_87:0 "Warsaw"
 GER_STATE_87:0 "Grenzland"
 GER_STATE_10:0 "Grenzland"
"""


@pytest.fixture(scope="module")
def index(tmp_path_factory) -> IdentifierIndex:
    root = tmp_path_factory.mktemp("game")
    files = {"common/country_tags/00_tags.txt": 'GER = "countries/GER.txt"\n',
             "localisation/english/state_names_l_english.yml": NAMES}
    for sid in ("10", "86", "87"):
        files[f"history/states/{sid}.txt"] = f'state = {{ id = {sid} name = "STATE_{sid}" }}\n'
    for rel, text in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return IdentifierIndex.build(Playset.from_paths(root))


def _id(index, value):
    state = index.resolve_state(value)
    return state.id if state else None


@pytest.mark.parametrize("value", ["Poznan", "Poznań", "POZNAN", "Poznan\u0301"])
def test_609_poznan_with_or_without_accent_resolves(index, value):
    assert _id(index, value) == "86"


@pytest.mark.parametrize("value, sid", [("Warszawa", "10"), ("Posen", "86"), ("posen", "86")])
def test_609_cosmetic_name_resolves(index, value, sid):
    assert _id(index, value) == sid


@pytest.mark.parametrize("value, sid", [("10", "10"), ("86", "86"), ("STATE_86", "86")])
def test_609_id_and_key_still_work(index, value, sid):
    assert _id(index, value) == sid


def test_609_exact_name_beats_alias(index):
    assert _id(index, "Warsaw") == "10"          # POL_STATE_87 also says "Warsaw"


def test_609_alias_for_two_states_is_refused(index):
    assert _id(index, "Grenzland") is None


def test_609_construction_check_accepts_both_spellings(index):
    for state in ("Poznan", "Warszawa"):
        assert index.check(ActionCall("queue_construction", {"state": state}), "GER") is None
