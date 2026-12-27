"""Other countries' party popularity, ruling party and elections, live (coverage row G1).

What a human sees: the diplomacy screen draws any country's political pie chart, its ruling party
and its elections at every intel level (interface/countrydiplomacyview.gui: ``political_pie_chart``
and ``ruling_party_info`` sit in ``diplomacy_tab_top``, not in the intel ledger tab;
``INTEL_TO_SHOW_IDEAS = { 0.0 ... }`` in 00_defines.lua). So the exact shares are right at any
intel: the save's ``view=politics`` already gives them that way (world_full.view_politics), once
a month. This module keeps them current:

* the mod (scripted_effects/llm_bridge_party_watch.txt) logs, once a game day, the pie of each
  major, neighbour, enemy and faction member of a harness country, only when a rounded share or
  the ruling party changed: ``LLMB|v5|pw|tag=GER|of=FRA|maj=1|rul=1|d=52|c=8|f=11|n=29|el=412|name=France``
  (the alerts name the country as the game does, from ``name``);
* the view ``parties`` lists the newest pie of each such country (or one, ``id=TAG``) with its
  game date and the next election;
* :func:`detect` (responder.line_alerts) tells the model of what a human would notice on that
  screen or the map: a government that changed ideology, a party other than the ruling one
  passing half the country, an election held. A major wakes; any other country is a note.

Coups being staged against another country are not shown: a human does not see them either (only
the target sees ``is_target_of_coup``, which country_watch reads for the own country).
"""

from __future__ import annotations

import re
import threading

from . import hooks

IDEOLOGIES = (("d", "democratic"), ("c", "communism"), ("f", "fascism"), ("n", "neutrality"))
RULING = {1: "democratic", 2: "communism", 3: "fascism", 4: "neutrality"}
_LINE = re.compile(r"LLMB\|v5\|pw\|(?P<rest>.*)$")
_DAY = re.compile(r"\]\[(\d{3,4})\.(\d{1,2})\.(\d{1,2})")
_MONTH_DAYS = (31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31)


def _date(line: str) -> str:
    m = _DAY.search(line)
    return f"{int(m[1]):04d}-{int(m[2]):02d}-{int(m[3]):02d}" if m else ""


def _plus_days(date: str, days: int) -> str:
    """The game's calendar (no leap days)."""
    try:
        y, m, d = (int(x) for x in date.split("-"))
    except ValueError:
        return ""
    d += days
    while d > _MONTH_DAYS[m - 1]:
        d -= _MONTH_DAYS[m - 1]
        m += 1
        if m > 12:
            m, y = 1, y + 1
    return f"{y:04d}-{m:02d}-{d:02d}"


def parse(line: str) -> dict | None:
    """A pw line as ``{of, major, ruling, shares{ideology: int}, election_days, date}``; None when
    it is not one or a field did not expand (``[?llmb_x]``)."""
    m = _LINE.search(line.rstrip("\r\n"))
    if not m:
        return None
    f = dict(part.split("=", 1) for part in m["rest"].split("|") if "=" in part)
    of = f.get("of", "").upper()
    if not re.match(r"^[A-Z0-9]{3}$", of):
        return None
    try:
        named = [(k[2:], v) for k, v in f.items() if k.startswith("p_")]
        if named:                    # a playset's own ideologies (#1099): p_<ideology>=, rul its place
            shares = {name: int(round(float(v))) for name, v in named}
            order = {i: name for i, name in enumerate(shares, start=1)}
        else:
            shares = {name: int(round(float(f[key]))) for key, name in IDEOLOGIES}
            order = RULING
        ruling = int(float(f["rul"]))
        election = int(float(f["el"])) if f.get("el") not in (None, "") else None
        major = f.get("maj") == "1"
    except (KeyError, ValueError):
        return None
    name = f.get("name", "").strip()
    if not name or "[" in name:
        name = of                                    # an older line, or the name did not expand
    return {"of": of, "name": name, "major": major, "ruling": order.get(ruling, "another ideology"),
            "shares": shares, "election_days": election, "date": _date(line)}


def pie(reading: dict) -> str:
    return ", ".join(f"{name} {share}%" for name, share in reading["shares"].items())


# --- the view -------------------------------------------------------------------------------

_LOCK = threading.Lock()
_STORE: dict[str, dict] = {}


@hooks.news
def news(line: str, tag: str) -> str | None:
    """Keep the newest pie of each country for the view; says nothing (detect() does)."""
    if "|pw|" not in line:
        return None
    reading = parse(line)
    if reading is not None:
        with _LOCK:
            _STORE[reading["of"]] = reading
    return None


def _entry(r: dict) -> dict:
    out = {"country": r["of"], "name": r.get("name", r["of"]), "as_of": r["date"],
           "ruling_party": r["ruling"], "popularity_percent": dict(r["shares"]), "major": r["major"]}
    days = r.get("election_days")
    if days is not None and days >= 0:
        out["next_election"] = _plus_days(r["date"], days) or f"in {days} days"
    elif days is not None:
        out["next_election"] = "none (no elections)"
    return out


@hooks.view("parties", "other countries' party popularity, ruling party and next election, live "
                       "for the majors, your neighbours, enemies and faction (id=TAG for one)")
def parties(ctx: hooks.ViewContext, ident: str | None) -> dict:
    with _LOCK:
        store = dict(_STORE)
    note = ("the diplomacy screen's pie chart, as of the date given; a line comes the day a share "
            "moves a whole point or the government changes. Other countries: view=politics id=TAG "
            "(from the save)")
    if ident and ident.strip():
        tag = ident.strip().upper()
        r = store.get(tag)
        if r is None:
            return {"view": "parties", "country": tag,
                    "note": "no live reading for this country (not a major, neighbour, enemy or "
                            "faction member, or none has arrived yet): view=politics id=" + tag}
        return {"view": "parties", **_entry(r), "note": note}
    rows = [_entry(r) for _tag, r in sorted(store.items())]
    return {"view": "parties", "countries": rows, "note": note}


# --- what the model is told -----------------------------------------------------------------

class Watch:
    """The pies a responder has read, and what changed between two of a country's lines."""

    def __init__(self, tag: str):
        self.tag = (tag or "").upper()
        self.last: dict[str, dict] = {}

    def feed(self, lines) -> list:
        from . import alerts as A

        out = []
        for line in lines:
            if "|pw|" not in line:
                continue
            now = parse(line)
            if now is None or now["of"] == self.tag:
                continue
            before = self.last.get(now["of"])
            self.last[now["of"]] = now
            if before is None:
                continue                             # the first pie read: nothing has changed yet
            sev = A.WAKE if now["major"] else A.NOTE
            tag, who, date = now["of"], now.get("name") or now["of"], now["date"]
            if now["ruling"] != before["ruling"]:
                out.append(A.Alert("parties", sev, tag,
                                   f"{who}'s government changed: the {now['ruling']} party now rules "
                                   f"(was {before['ruling']}); support: {pie(now)}",
                                   date, f"pw|rul|{tag}|{now['ruling']}", own=False))
                continue
            for name in now["shares"]:
                if (name != now["ruling"] and now["shares"][name] > 50
                        and before["shares"].get(name, 0) <= 50):
                    out.append(A.Alert("parties", sev, tag,
                                       f"In {who} the {name} party now has {now['shares'][name]}% "
                                       f"support while the {now['ruling']} party rules; support: "
                                       f"{pie(now)}", date, f"pw|half|{tag}|{name}", own=False))
            was, days = before.get("election_days"), now.get("election_days")
            if was is not None and days is not None and was >= 0 and days > was:
                out.append(A.Alert("parties", A.NOTE, tag,
                                   f"{who} held elections: the {now['ruling']} party rules; support: "
                                   f"{pie(now)}", date, f"pw|el|{tag}|{date}", own=False))
        return out


def detect(owner, lines) -> list:
    """The responder's call (``responder.line_alerts``); the watch lives on ``owner``."""
    watch = owner.__dict__.get("_party_watch")
    if watch is None or watch.tag != (owner.tag or "").upper():
        watch = owner.__dict__["_party_watch"] = Watch(owner.tag)
    return watch.feed(lines)


# --- the mod file for a playset (#1099) -------------------------------------------------------

#: The committed effect (mod/llm_bridge), written for vanilla's four ideologies.
EFFECT_FILE = "common/scripted_effects/llm_bridge_party_watch.txt"


def mod_text(ideologies, committed: str) -> str:
    """The party watch effect for a playset's ideologies. Vanilla's four (in any order) keep the
    committed file as it is; any other list (a conversion mod: KaiserreduX has ten, and none of
    vanilla's) gets one ``p_<ideology>=`` field per ideology, in the playset's order, and ``rul``
    its 1-based place there (parse reads both)."""
    names = [str(i) for i in ideologies if re.match(r"^[a-z_][a-z0-9_]*$", str(i))]
    if not names or set(names) == {n for _k, n in IDEOLOGIES}:
        return committed
    head = committed.split("llm_bridge_emit_party_watch = {", 1)[0].rstrip("\n").splitlines()
    head = [h.replace(" The four vanilla ideologies only: a mod's own ideology reads 0.", "")
            for h in head]
    head += [f"# Generated for this playset's ideologies (#1099): {', '.join(names)}.",
             "# Each is logged as p_<ideology>=<share>; rul is its place in that list (0: none).", ""]
    body = ["llm_bridge_emit_party_watch = {", "\tevery_other_country = {", "\t\tlimit = {",
            "\t\t\tOR = {", "\t\t\t\tis_major = yes", "\t\t\t\tis_neighbor_of = ROOT",
            "\t\t\t\thas_war_with = ROOT", "\t\t\t\tis_in_faction_with = ROOT", "\t\t\t}", "\t\t}"]
    for k, name in enumerate(names, start=1):
        body += [f"\t\tset_temp_variable = {{ llmb_pw_i{k} = party_popularity_100@{name} }}",
                 f"\t\tround_temp_variable = llmb_pw_i{k}"]
    body.append("\t\tset_temp_variable = { llmb_pw_r = 0 }")
    body += [f"\t\tif = {{ limit = {{ has_government = {name} }} set_temp_variable = {{ llmb_pw_r = {k} }} }}"
             for k, name in enumerate(names, start=1)]
    body += ["\t\tset_temp_variable = { llmb_pw_maj = 0 }",
             "\t\tif = { limit = { is_major = yes } set_temp_variable = { llmb_pw_maj = 1 } }",
             "\t\tset_temp_variable = { llmb_pw_el = days_until_next_election }",
             "\t\tif = {", "\t\t\tlimit = {", "\t\t\t\tOR = {",
             "\t\t\t\t\tNOT = { has_variable = llmb_pw_last_r }"]
    body += [f"\t\t\t\t\tNOT = {{ check_variable = {{ llmb_pw_i{k} = llmb_pw_last_i{k} }} }}"
             for k in range(1, len(names) + 1)]
    body += ["\t\t\t\t\tNOT = { check_variable = { llmb_pw_r = llmb_pw_last_r } }", "\t\t\t\t}",
             "\t\t\t}"]
    body += [f"\t\t\tset_variable = {{ llmb_pw_last_i{k} = llmb_pw_i{k} }}"
             for k in range(1, len(names) + 1)]
    fields = "|".join(f"p_{name}=[?llmb_pw_i{k}]" for k, name in enumerate(names, start=1))
    body += ["\t\t\tset_variable = { llmb_pw_last_r = llmb_pw_r }",
             f'\t\t\tlog = "LLMB|v5|pw|tag=[ROOT.GetTag]|of=[THIS.GetTag]|maj=[?llmb_pw_maj]|'
             f'rul=[?llmb_pw_r]|{fields}|el=[?llmb_pw_el]|name=[THIS.GetName]"',
             "\t\t}", "\t}", "}", ""]
    return "\n".join(head + body)
