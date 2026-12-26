"""#722 item 8: how a war ends, checked against the 1.20 install.

* A faction leader's capitulation does not end the war: 00_defines.lua
  GIE_EXILE_TRANSFER_ON_LEADER_CAPITULATION_MANPOWER_FACTOR ("when a faction leader capitulates
  and the hosted exiles are transfered") only makes sense with the war going on. No define or
  localisation line opens a conference when a side's majors are out.
* Scripted endings exist: the effect ``start_peace_conference`` ("Starts a limited peace
  conference", effects_documentation.md) is used by ITA_forced_italo_ethiopian_peace_deal
  (common/scripted_effects/ITA_scripted_effects.txt), and events call ``white_peace``.
The model's text says both."""

from __future__ import annotations

from hoi4_harness import surrender


def test_722_system_text_keeps_the_war_going_after_a_leader_capitulates():
    assert "a faction leader's capitulation included" in surrender.SYSTEM_TEXT
    assert "nothing is split until one" in surrender.SYSTEM_TEXT


def test_722_system_text_names_the_scripted_war_endings():
    text = surrender.SYSTEM_TEXT
    assert "white peace" in text and "limited peace conference" in text
    assert "The one shortcut open to any war is a Conditional Surrender" in text


def test_722_peace_text_names_every_way_a_war_ends():
    """peace.py and docs/features/peace.md said a conference opens only when a whole side is
    out or a Conditional Surrender is accepted; scripted endings end a war too."""
    from pathlib import Path

    from hoi4_harness import peace

    root = Path(__file__).resolve().parents[1]
    sources = {
        "peace.py": Path(peace.__file__).read_text(encoding="utf-8"),
        "peace.md": (root / "docs" / "features" / "peace.md").read_text(encoding="utf-8"),
    }
    for name, text in sources.items():
        flat = " ".join(text.split())
        assert "opens only when a whole side is out or" not in flat, name
        assert "opens only when one whole side is out or" not in flat, name
        assert "white peace" in flat or "white_peace" in flat, name
        assert "limited" in flat and "conference" in flat, name
