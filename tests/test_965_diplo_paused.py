"""#965: diplomatic actions paused for lack of political power wake the model (the alert strip's
paused_diplomatic_actions, A42): political power from the daily state line, the improve-relations
actions from the newest save."""

from __future__ import annotations

from types import SimpleNamespace

from hoi4_harness.responder import Responder


def _save(tmp_path, entries: str):
    path = tmp_path / "autosave.hoi4"
    path.write_text('HOI4txt\ndate="1942.9.2.12"\ncountries={\n\tDEN={\n\t\tdiplomacy={\n'
                    f"\t\t\tactive_relations={{\n{entries}\t\t\t}}\n\t\t}}\n\t}}\n}}\n", encoding="utf-8")
    return path


def _improve(a: str, b: str) -> str:
    return (f"\t\t\t\t{a}={{\n\t\t\t\t\timprove_relation={{\n\t\t\t\t\t\tfirst=\"{a}\"\n"
            f"\t\t\t\t\t\tsecond=\"{b}\"\n\t\t\t\t\t\tstart_date=\"1942.8.10.2\"\n\t\t\t\t\t}}\n\t\t\t\t}}\n")


def _state(date: str, pp, tag: str = "SWE") -> str:
    return f"[12:00:00][{date}.12]: LLMB|v5|state|date= 12:00, 1 Sep|tag={tag}|pp={pp}|stab=50|ws=40"


def _owner(path, tag="SWE"):
    return SimpleNamespace(tag=tag, _save=lambda: path, _date=lambda: "1942-09-04",
                           interest=lambda: {tag}, _push=lambda *a, **k: None, _log=lambda *a: None)


def _alerts(owner, lines):
    """Through the responder's line detectors, as the live run calls them."""
    return [a for a in Responder.line_alerts(owner, list(lines)) if a.kind == "diplo_paused"]


def test_965_no_political_power_with_actions_running_wakes_once_naming_them(tmp_path):
    path = _save(tmp_path, _improve("SWE", "DEN") + _improve("SWE", "NOR") + _improve("LAT", "IRQ"))
    owner = _owner(path)
    assert _alerts(owner, [_state("1942.9.3", "12.5")]) == []
    (alert,) = _alerts(owner, [_state("1942.9.4", "0")])
    assert alert.severity == 2
    assert alert.text == ("Alert strip: Diplomatic actions can't progress: political power is 0 and you "
                          "are improving relations with DEN, NOR (as the save of 1942-09-02 lists them). "
                          "Cancel them, or they keep holding back your political power gain")
    assert _alerts(owner, [_state("1942.9.5", "0.3")]) == []                 # once
    (cleared,) = _alerts(owner, [_state("1942.9.6", "4")])
    assert cleared.text == "Alert strip cleared: Diplomatic actions can progress again (political power 4)"


def test_965_nothing_without_actions_for_another_country_or_on_an_unexpanded_token(tmp_path):
    path = _save(tmp_path, _improve("LAT", "IRQ"))
    assert _alerts(_owner(path), [_state("1942.9.4", "0")]) == []           # SWE runs none
    path = _save(tmp_path, _improve("SWE", "DEN"))
    owner = _owner(path)
    assert _alerts(owner, [_state("1942.9.4", "0", tag="LAT")]) == []
    assert _alerts(owner, [_state("1942.9.4", "[?llmb_pp]")]) == []
    assert _alerts(_owner(None), [_state("1942.9.4", "0")]) == []           # no save yet
