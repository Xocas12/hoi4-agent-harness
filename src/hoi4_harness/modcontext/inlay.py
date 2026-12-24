"""Focus inlay windows (``common/focus_inlay_windows``): the buttons drawn inside a focus tree.

An inlay window is a small panel placed on a focus tree (``focus_tree = { inlay_window = { id = X } }``).
Each of its ``scripted_buttons`` has an ``available`` trigger and a ``click_effect`` run in the
country's scope; there is no AI hook, so the game's AI never presses one (JAP imperial influence,
CZE Skoda, AST right-vs-left campaign in vanilla 1.20). ``scripted_progressbars`` fill from a
variable, which is what the window shows.

Read here, nothing is evaluated: the triggers are kept as the script the game would run.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from . import script as S


@dataclass
class InlayButton:
    name: str
    available: list = field(default_factory=list, repr=False)
    click_effect: list = field(default_factory=list, repr=False)


@dataclass
class InlayWindow:
    id: str
    source: str
    #: The ``.gui`` container the window draws (``window_name``).
    window: str | None = None
    #: Shown only to the country whose tree it is on (``internal = yes``).
    internal: bool = False
    visible: list = field(default_factory=list, repr=False)
    buttons: dict[str, InlayButton] = field(default_factory=dict)
    #: progress bar element -> the variable that fills it.
    progressbars: dict[str, str] = field(default_factory=dict)
    #: image element -> the gfx names it switches between.
    images: dict[str, list[str]] = field(default_factory=dict)
    #: The focus trees the window is placed on (filled by ``tree_inlays``).
    trees: list[str] = field(default_factory=list)
    file: str = ""


def parse_inlay(key: str, body: list, source: str, file: str = "") -> InlayWindow:
    window = InlayWindow(id=key, source=source, window=S.text(body, "window_name"),
                         internal=S.text(body, "internal") == "yes",
                         visible=S.block(body, "visible") or [], file=file)
    for name, _op, spec in S.block(body, "scripted_buttons") or []:
        if name and isinstance(spec, list):
            window.buttons[name] = InlayButton(name, S.block(spec, "available") or [],
                                               S.block(spec, "click_effect") or [])
    for name, _op, spec in S.block(body, "scripted_progressbars") or []:
        if name and isinstance(spec, list):
            var = S.text(spec, "progress")
            if var:
                window.progressbars[name] = var
    for name, _op, spec in S.block(body, "scripted_images") or []:
        if name and isinstance(spec, list):
            window.images[name] = [k for k, _o, _v in spec if k]
    return window


def parse_inlays(nodes: list, source: str, file: str = "") -> dict[str, InlayWindow]:
    return {key: parse_inlay(key, body, source, file) for key, _op, body in nodes
            if key and isinstance(body, list)}


def tree_inlays(nodes: list) -> dict[str, list[str]]:
    """focus tree id -> the inlay window ids it places, from one ``national_focus`` file."""
    out: dict[str, list[str]] = {}
    for key, _op, body in nodes:
        if key != "focus_tree" or not isinstance(body, list):
            continue
        tree = S.text(body, "id")
        if not tree:
            continue
        for spec in S.blocks(body, "inlay_window"):
            ident = S.text(spec, "id")
            if ident:
                out.setdefault(tree, []).append(ident)
    return out
