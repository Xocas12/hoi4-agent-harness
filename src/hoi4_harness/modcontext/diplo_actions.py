"""Scripted diplomatic actions (``common/scripted_diplomatic_actions``): buttons a mod adds to
the diplomacy screen.

Vanilla 1.20 ships only the commented template; mods use the folder. An action is sent by ROOT
to the target country (``THIS``): ``allowed`` says whether it exists for the pair, ``visible``
whether the button is drawn, ``selectable`` / ``can_be_sent`` whether it can be pressed. When
``requires_acceptance`` is on, the target answers (``can_be_accepted``, ``ai_acceptance``).

No effect sends a diplomatic request (install report, docs/surface-catalog.md), so a press
cannot be run as script: the game's AI sends it through ``ai_desire`` and answers through
``ai_acceptance``, which the harness steers with a variable-gated patch (steer_patch.py).
"""

from __future__ import annotations

from dataclasses import dataclass, field

from . import script as S

#: Trigger blocks, in the order the screen applies them.
GUARD_KEYS = ("allowed", "visible", "selectable", "can_be_sent")


@dataclass
class DiploAction:
    id: str
    source: str
    file: str = ""
    allowed: list = field(default_factory=list, repr=False)
    visible: list = field(default_factory=list, repr=False)
    selectable: list = field(default_factory=list, repr=False)
    can_be_sent: list = field(default_factory=list, repr=False)
    can_be_accepted: list = field(default_factory=list, repr=False)
    requires_acceptance: bool = False
    #: Political power and command power the send costs.
    cost: float | None = None
    command_power: float | None = None
    #: A cost written as a script value or variable (not a plain number).
    cost_raw: str | None = None
    cost_string: str | None = None
    on_sent_effect: list = field(default_factory=list, repr=False)
    complete_effect: list = field(default_factory=list, repr=False)
    reject_effect: list = field(default_factory=list, repr=False)
    ai_desire: list | None = field(default=None, repr=False)
    ai_acceptance: list | None = field(default=None, repr=False)
    send_scripted_gui: str | None = None
    receive_scripted_gui: str | None = None


def _num(body: list, key: str) -> tuple[float | None, str | None]:
    raw = S.text(body, key)
    if raw is None:
        return None, None
    value = S.number(raw)
    return (value, None) if value is not None else (None, raw)


def parse_action(key: str, body: list, source: str, file: str = "") -> DiploAction:
    cost, cost_raw = _num(body, "cost")
    cp, cp_raw = _num(body, "command_power")
    return DiploAction(
        id=key, source=source, file=file,
        **{k: S.block(body, k) or [] for k in (*GUARD_KEYS, "can_be_accepted", "on_sent_effect",
                                                "complete_effect", "reject_effect")},
        requires_acceptance=S.text(body, "requires_acceptance") == "yes",
        cost=cost, command_power=cp, cost_raw=cost_raw or cp_raw,
        cost_string=S.text(body, "cost_string"),
        ai_desire=S.block(body, "ai_desire"), ai_acceptance=S.block(body, "ai_acceptance"),
        send_scripted_gui=S.text(body, "send_scripted_gui"),
        receive_scripted_gui=S.text(body, "receive_scripted_gui"))


def parse_actions(nodes: list, source: str, file: str = "") -> dict[str, DiploAction]:
    """Every action in one file (``scripted_diplomatic_actions = { key = { ... } }``)."""
    out: dict[str, DiploAction] = {}
    for top, _op, body in nodes:
        if top != "scripted_diplomatic_actions" or not isinstance(body, list):
            continue
        for key, _o, spec in body:
            if key and isinstance(spec, list):
                out[key] = parse_action(key, spec, source, file)
    return out
