"""The diplomacy window's tick and cross for an AI country, shown as uncertain (#1232).

The window marks each request with the game AI's guess: a tick or a cross, and in the tooltip
"They will accept" or "They will NOT accept" over that AI's reasons. An LLM country answers for
itself, so the guess can be wrong. The installed mod replaces the picture and those two lines:

* ``gfx/interface/accept_decline_icon.dds`` (sprite ``GFX_accept_decline_icon``, three frames: no,
  yes, a human player): the same question mark in every frame. Drawn here, no game art in it.
* ``REPLY_YES`` and ``REPLY_NO``, through ``localisation/<language>/replace/``.

A sprite has no idea which country the window shows, so every AI country gets the question mark,
an ordinary one too. That also keeps the mark from giving an LLM country away, and the line names no
LLM for the same reason. The acceptance itself, the reasons and their numbers are untouched.

The mod loads last (scripts/live_setup.py), so its file is the one used over any other mod's. The
Workshop mods that ship this picture (checked 12-28: Red Flood, Europe in Flames, The New Order and
its Requiem) keep the vanilla size and frames, so they show the question mark too. KaiserreduX ships
its own diplomacy window but uses the game's picture by its name.
"""

from __future__ import annotations

import struct
from pathlib import Path

UNCERTAIN, GAME = "uncertain", "game"
CHOICES = (UNCERTAIN, GAME)

ICON = "gfx/interface/accept_decline_icon.dds"
WIDTH, HEIGHT, FRAMES = 72, 21, 3
#: A question mark, a pixel a character: ``#`` full, ``+`` half (the edge).
_MARK = (
    "..+####+..",
    ".+######+.",
    "+##+..+##+",
    "##+....+##",
    "+#.....+##",
    "......+##+",
    ".....+##+.",
    "....+##+..",
    "....###...",
    "....##+...",
    "....++....",
    "..........",
    "....##....",
    "...+##+...",
    "....++....",
)
_COLOUR = (222, 208, 164)           # the interface's pale gold
_SHADOW = (20, 18, 14)
_ALPHA = {"#": 255, "+": 120}

LANGUAGES = ("english", "braz_por", "french", "german", "japanese", "korean", "polish", "russian",
             "simp_chinese", "spanish")
LINE = "§YThey decide for themselves.§! The reasons listed are only an estimate:"


def icon() -> bytes:
    """The picture as an uncompressed 32-bit DDS (BGRA)."""
    pixels = [[(0, 0, 0, 0)] * WIDTH for _ in range(HEIGHT)]
    step = WIDTH // FRAMES
    left, top = (step - len(_MARK[0])) // 2, (HEIGHT - len(_MARK)) // 2
    # the shadow first, one pixel down and right, then the mark over it
    for (r, g, b), move in ((_SHADOW, 1), (_COLOUR, 0)):
        for frame in range(FRAMES):
            for y, row in enumerate(_MARK):
                for x, char in enumerate(row):
                    alpha = _ALPHA.get(char)
                    if alpha is None:
                        continue
                    at = frame * step + left + x + move
                    if not move and alpha < 255 and pixels[top + y][at][3] == 255:
                        continue                # a soft edge keeps the shadow under it
                    pixels[top + y + move][at] = (b, g, r, alpha)
    header = struct.pack("<4s7I44x", b"DDS ", 124, 0x100F, HEIGHT, WIDTH, WIDTH * 4, 0, 0)
    header += struct.pack("<8I", 32, 0x41, 0, 32, 0x00FF0000, 0x0000FF00, 0x000000FF, 0xFF000000)
    header += struct.pack("<5I", 0x1000, 0, 0, 0, 0)
    return header + b"".join(bytes(p) for row in pixels for p in row)


def text_file(language: str) -> str:
    return f"localisation/{language}/replace/llm_bridge_ticks_l_{language}.yml"


def files() -> dict[str, bytes]:
    out = {ICON: icon()}
    for language in LANGUAGES:          # one line in English beats a wrong yes in the player's own
        text = f'l_{language}:\n REPLY_YES: "{LINE}"\n REPLY_NO: "{LINE}"\n'
        out[text_file(language)] = text.encode("utf-8-sig")
    return out


def install(mod_dir: Path, choice: str = UNCERTAIN) -> str:
    """Put the question marks into the installed mod, or take them out; what a person is told."""
    if choice not in CHOICES:
        raise ValueError(f"answer ticks are {' or '.join(CHOICES)}, not {choice!r}")
    for rel, data in files().items():
        path = Path(mod_dir) / rel
        if choice == GAME:
            path.unlink(missing_ok=True)
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
    if choice == GAME:
        return "The diplomacy window shows the game's own yes and no marks (the AI's guess)."
    return ("The diplomacy window shows a question mark in place of the game's yes and no marks for "
            "AI countries: an LLM country answers for itself.")
