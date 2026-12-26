"""#689: a TOML profile loads on every supported Python, or is refused in a sentence.

``tomllib`` is 3.11+, the harness declares 3.10, and docs/customization.md documents
``--profile profiles/unleashed.toml``. No test loaded the shipped .toml profiles, so the 3.10 job
never saw the ModuleNotFoundError.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from hoi4_harness import tomlcompat
from hoi4_harness.cli import _read_control_map
from hoi4_harness.config import HarnessConfig

PROFILES = Path(__file__).resolve().parents[1] / "profiles"
SHIPPED = sorted(PROFILES.glob("*.toml"))


def test_689_there_are_shipped_toml_profiles_to_check():
    assert {p.name for p in SHIPPED} >= {"unleashed.toml", "cheap-local.toml"}


@pytest.mark.parametrize("profile", SHIPPED, ids=lambda p: p.name)
def test_689_each_shipped_toml_profile_loads_on_this_python(profile, monkeypatch):
    for name in ("HOI4_PROFILE", "HOI4_GUIDANCE"):
        monkeypatch.delenv(name, raising=False)
    config = HarnessConfig.from_file(profile)
    assert isinstance(config, HarnessConfig)
    assert tomlcompat.loads(profile.read_text(encoding="utf-8"))          # and it is not empty


def test_689_a_toml_control_map_loads_on_this_python(tmp_path):
    path = tmp_path / "control.toml"
    path.write_text('[control]\nproduction = "llm"\n', encoding="utf-8")
    assert _read_control_map(str(path)) == {"production": "llm"}


def test_689_without_any_toml_parser_the_refusal_says_what_to_do(tmp_path, monkeypatch):
    monkeypatch.setitem(sys.modules, "tomllib", None)       # as on Python 3.10
    monkeypatch.setitem(sys.modules, "tomli", None)         # and no tomli package
    with pytest.raises(tomlcompat.TomlUnavailable, match="Python 3.11 or newer") as caught:
        HarnessConfig.from_file(SHIPPED[0])
    assert "tomli" in str(caught.value) and ".json" in str(caught.value)
    assert isinstance(caught.value, ValueError) and not isinstance(caught.value, ImportError)


def test_689_python_310_reads_toml_through_tomli_when_it_is_installed(monkeypatch):
    pytest.importorskip("tomli")
    monkeypatch.setitem(sys.modules, "tomllib", None)
    assert tomlcompat.loads('a = 1\n[b]\nc = "d"\n') == {"a": 1, "b": {"c": "d"}}
