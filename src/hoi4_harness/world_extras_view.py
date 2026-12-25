"""Opinions with their reasons, the tension rules and the weather (parity wave 4e): views and pages.

Read-only, from the public world of the newest save (world_public: ``opinions``,
``opinion_modifiers``, ``weather_regions``, ``ground``, the tension log) and the playset
(``common/ideologies``, ``common/ideas``, the strategic regions). Each is a screen the person
playing has:

* ``opinions``: the diplomacy screen's opinion and its tooltip, between you and one other
  country (theirs of you, yours of them). Two other countries' opinions of each other are on no
  screen and are never shown;
* ``tension``: world tension, and the percent each ideology needs to guarantee, join a faction,
  send lend-lease or volunteers and justify a war goal (the action tooltips);
* ``weather``: the weather map mode, region by region, and a province's temperature, mud and snow.

The own country's trains (the ``supply`` view), aces (``air``) and railway guns
(``railway_guns``) are world_full's: they belong to screens that view already draws.
"""

from __future__ import annotations

from . import hooks
from . import savescan as S
from . import world_public as WP


def _public(ctx) -> WP.PublicWorld | None:
    world = getattr(ctx, "world", None)
    return world if isinstance(world, WP.PublicWorld) else None


NO_WORLD = "the public picture of the save has not been read yet (the game autosaves monthly)"


def _label(index):
    def label(modifier: str) -> str:
        return S.name_of(index, modifier, modifier) if index is not None else modifier
    return label


@hooks.view("opinions", "each country's opinion of you and yours of it, with the opinion modifiers "
                        "behind each (the diplomacy screen's tooltip); id=TAG: one country")
def opinions_view(ctx: hooks.ViewContext, ident: str | None) -> dict:
    world = _public(ctx)
    if world is None:
        return {"error": NO_WORLD}
    return WP.opinions_view(world, ctx.tag, ident, _label(ctx.index))


@hooks.view("tension", "world tension and the percent each ideology needs to guarantee, join a "
                       "faction, send lend-lease or volunteers and justify a war goal, yours with "
                       "your spirits and laws; id=ideology: that ideology's")
def tension_view(ctx: hooks.ViewContext, ident: str | None) -> dict:
    world = _public(ctx)
    if world is None:
        return {"error": NO_WORLD}
    rules = S.cached(ctx.index, "ideology_tension", WP.ideology_tension) if ctx.index is not None else {}
    if not rules:
        return {"error": "no common/ideologies in the playset to read the thresholds from"}
    mine = world.countries.get(str(ctx.tag).upper())
    ideas = WP.idea_tension(ctx.index, list(mine.ideas) if mine else [])
    return WP.tension_view(world, ctx.tag, rules, ideas, ident)


def _regions(index) -> dict:
    if index is None:
        return {}

    def build(index):
        from .airsup import region_names
        from .regions import read_regions

        try:
            found = read_regions(index.playset)
        except (AttributeError, OSError, ValueError):
            return {}
        for rid, name in region_names(index).items():
            if rid in found:
                found[rid].name = name
        return found

    return S.cached(index, "weather_regions", build)


@hooks.view("weather", "the weather map mode: each strategic region's weather (rain, snow, blizzard, "
                       "sandstorm) and temperature, provinces in mud or snow; id=region id or name, "
                       "or p<province>")
def weather_view(ctx: hooks.ViewContext, ident: str | None) -> dict:
    world = _public(ctx)
    if world is None:
        return {"error": NO_WORLD}
    return WP.weather_view(world, _regions(ctx.index), ident)


# --- world-tree pages ---------------------------------------------------------------------------


def _page(title: str, view: str, intro: str):
    def render(ctx) -> str:
        from .domain_glue import md, open_view

        out = open_view(ctx, view)
        lines = [f"# {title}", "", intro, ""]
        lines += [md(out, cap=60) if "error" not in out else f"({out['error']})", ""]
        return "\n".join(lines)
    return render


PAGES = {
    "world/opinions.md": _page("Opinions and why", "opinions",
                               "Your opinion of each country and its opinion of you, with the "
                               "modifiers behind them (look view=opinions id=TAG for one)."),
    "world/tension-rules.md": _page("World tension and what it allows", "tension",
                                    "The percent each ideology needs before its countries may take "
                                    "each action, and yours (look view=tension)."),
    "world/weather.md": _page("Weather", "weather",
                              "The weather map mode on the save's date (look view=weather id=<region> "
                              "or id=p<province>)."),
}


def _register() -> None:
    try:
        from . import world_file
    except ImportError:  # pragma: no cover - world_file is on every base
        return
    for path, render in PAGES.items():
        world_file.register_page(path, render)


_register()
