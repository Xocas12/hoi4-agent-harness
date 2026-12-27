"""Who may pause the game: one setting, ``pause`` (#854).

Two things can stop a game the harness plays in: the harness's own clock holds while an LLM
country decides (clock.ClockHold, pace.PacedHold), and the LLM's ``game_clock`` tool. In the
owner's game of 12-27 every nuke paused a person's game several times: one urgent turn per LLM
country. So both answer to one setting, said in the control profile (``--control ...,pause=own``,
``HOI4_CONTROL``, the control file's ``"pause"`` key) or on the command line (``--pause``;
``--clock-hold`` is the older name of the same flag):

    auto    the default. With a person in the game (a person tag), nobody pauses it: the harness
            never holds the clock and the LLM gets no game_clock tool. Without one (an unattended
            run) it is ``urgent``.
    off     the harness never holds the clock; the LLM may not pause either (with timing=steer or
            command it may still set the speed).
    urgent  the harness holds the clock only for an urgent alert, capped and on a budget
            (pace.PacedHold, docs/speed5.md); every other turn runs with the game going.
    own     as urgent, but only for an urgent alert about the country itself (a war on it, a bomb
            on its own state, a landing in it, its core lost, its capitulation). An ally's or a
            third country's emergency still gets its urgent turn, with the game running.
    all     every planning turn and desk question holds the clock (the old ``--clock-hold pause``);
            ``slow`` is the same at speed 1.

What the LLM may do with the clock is the ``timing`` domain of the profile: ``ai`` no tool,
``steer`` status and set_speed, ``command`` pause and resume too. ``pause`` caps it as above.
Neither ever touches a clock a person owns (``--clock player``, the default when a person plays):
there no object that could touch it is made (clock.Clock refuses by itself).
"""

from __future__ import annotations

AUTO, OFF, URGENT, OWN, ALL, SLOW = "auto", "off", "urgent", "own", "all", "slow"
#: The words of the setting, in the order the docs give them.
MODES: tuple[str, ...] = (AUTO, OFF, URGENT, OWN, ALL, SLOW)
#: Older and looser words for the same modes (``--clock-hold pause`` is ``all``).
_WORDS = {"pause": ALL, "every": ALL, "always": ALL, "none": OFF, "no": OFF, "never": OFF,
          "false": OFF, "own_country": OWN, "own-country": OWN, "self": OWN, "default": AUTO}
#: Every word the command line takes.
CHOICES: tuple[str, ...] = MODES + ("pause",)

#: What the LLM's game_clock may do.
TOOL_NONE, TOOL_SPEED, TOOL_FULL = "none", "speed", "full"


def word(value) -> str:
    """The mode a word names; ValueError for one that names none."""
    w = str(value if value is not None else AUTO).strip().lower()
    w = _WORDS.get(w, w)
    if w not in MODES:
        raise ValueError(f"pause={value!r}: the pause setting is one of {', '.join(MODES)}")
    return w


def setting(args=None, profile=None) -> str:
    """The session's setting: ``--pause``, then ``--clock-hold``, then the profile's ``pause``,
    then ``auto``."""
    for value in (getattr(args, "pause", None), getattr(args, "clock_hold", None),
                  getattr(profile, "pause", None)):
        if value:
            return word(value)
    return AUTO


def hold_mode(mode: str, person: bool) -> str:
    """The harness's hold for a responder: ``off``, ``urgent``, ``own``, ``pause`` or ``slow``
    (the words clock.ClockHold and pace.PacedHold are made with)."""
    m = word(mode)
    if m == AUTO:
        return OFF if person else URGENT
    return "pause" if m == ALL else m


def tool(mode: str, person: bool, timing: str | None = "command") -> str:
    """What the LLM's game_clock may do: ``none`` (not offered), ``speed`` (status and set_speed)
    or ``full`` (pause and resume too)."""
    m = word(mode)
    if m == AUTO and person:
        return TOOL_NONE
    level = (timing or "command").lower()
    if level == "ai":
        return TOOL_NONE
    if level == "steer" or m == OFF:
        return TOOL_SPEED
    return TOOL_FULL


def holds_for(mode: str) -> str:
    """One line: what the harness holds the clock for under a resolved hold word."""
    return {OFF: "never holds the clock",
            URGENT: "holds the clock only for an urgent alert (capped, docs/speed5.md)",
            OWN: "holds the clock only for an urgent alert about the country itself",
            "pause": "holds the clock for every planning turn and desk question",
            SLOW: "runs the game at speed 1 for every planning turn and desk question"}[mode]


def tool_text(allow: str) -> str:
    return {TOOL_NONE: "the LLM has no game_clock tool",
            TOOL_SPEED: "the LLM may read the clock and set the speed, not pause",
            TOOL_FULL: "the LLM may pause, resume and set the speed (game_clock)"}[allow]


def describe(mode: str, timing: str | None = "command", person: bool | None = None) -> list[str]:
    """Lines for ``hoi4-harness control`` and the start log. ``person`` None: both cases."""
    m = word(mode)
    cases = [(False, "no person in the game"), (True, "a person playing")] if person is None \
        else [(bool(person), "a person playing" if person else "no person in the game")]
    out = [f"pause={m}" + (" (the default)" if m == AUTO else "")]
    for who, label in cases:
        hold = hold_mode(m, who)
        out.append(f"  {label}: the harness {holds_for(hold)}; {tool_text(tool(m, who, timing))}")
    return out
