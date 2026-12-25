"""Localisation markup out of text a person reads: one place for every page.

The game's text carries formatting codes: ``§Y`` .. ``§!`` (colour), ``£icon`` and
``£icon|frame£`` (an inline icon), ``$KEY$`` (another key or a variable) and ``[Root.GetName]``
(scripted localisation). In the localisation files ``§`` and ``£`` are ordinary characters, but
the game writes them as control bytes wherever it writes text out: ``§`` is ``\\x11`` and ``£``
is ``\\x13`` in ``game.log`` (a ``surfw`` getter: ``\\x11YAlfred Rosenberg\\x11!``) and in a save
(the tension log's ``label="Guaranteeing Independence of \\x11YDenmark\\x11!"``, an added
modifier's ``name="\\x13operative_mission_icons_small|1\\x13Enemy Intel Network"``). Read as
text, the control byte is invisible and only its letter is left: "YAlfred Rosenberg!" (rehearsal
8). A UTF-8 ``§`` read as cp1252 is ``Â§``; that form is folded too.
"""

from __future__ import annotations

import re

#: The control bytes the game writes for its markup characters, and the cp1252 mojibake of each.
_FOLD = (("\x11", "§"), ("\x13", "£"), ("Â§", "§"), ("Â£", "£"))
_COLOUR = re.compile(r"§.?")
#: ``£name``, ``£name|3`` and the closed ``£name|3£`` / ``£name£`` forms.
_ICON = re.compile(r"£[\w.\-]*(?:\|\d+)?£?")
_SCRIPTED = re.compile(r"\[[^\]\n]*\]")
_KEY = re.compile(r"\$[^$\s]*\$")


def fold(text: str) -> str:
    """``text`` with the game's control bytes written back as ``§`` and ``£``."""
    for raw, char in _FOLD:
        if raw in text:
            text = text.replace(raw, char)
    return text


def strip_codes(text: str | None) -> str:
    """Colour and icon codes out (``§Y``, ``§!``, ``£icon``), in every encoding the game writes
    them; ``$KEY$`` and ``[...]`` are left for the caller (some pages show them as ``...``)."""
    text = fold(text or "")
    return _ICON.sub("", _COLOUR.sub("", text))


def clean(text: str | None, placeholder: str = "") -> str:
    """The text as a person reads it: codes out, ``[...]`` and ``$KEY$`` replaced by
    ``placeholder``, line breaks and runs of spaces folded to one space."""
    text = strip_codes(text)
    text = _KEY.sub(placeholder, _SCRIPTED.sub(placeholder, text))
    text = text.replace("\\n", " ").replace("\\t", " ")
    return " ".join(text.split())
