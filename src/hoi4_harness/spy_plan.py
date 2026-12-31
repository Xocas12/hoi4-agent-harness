"""What the intelligence agency screen lets a country do now, read from a text save, and the checks
the screen makes before it offers a choice (#1075).

The commands behind that screen (#1073, docs/intelligence-commands.md) check less than the screen
does: ``CRecruitOperativeCommand`` does not ask for a free slot, and
``CSetOperativeMissionCommand`` does not ask whether the state may hold a network. The screen
asks both before it posts. So the harness asks them here, from a save written for the order, and
refuses what the screen would not offer. What the engine's own check asks (free civilian
factories, an upgrade's conditions, whether a cipher can be worked on) is left to it.

Where the mission rules come from (hoi4.exe 1.20.2.1, the functions that write the screen's
``OPERATIVE_INVALID_MISSION_REASON_*`` texts):

* a mission in a state of another country (network, boost ideology, propaganda): the state's
  controller is not an ally (0x19e9c30), and the state holds a victory point worth
  ``INTEL_NETWORK_MIN_VP_TO_TARGET`` or more, or is the capital of its controller or of a country
  with a core on it (0x19e9870);
* boost ideology and propaganda: a network of ours covers the state (0x19e77a0, 0x19eeae0). The
  game asks for 1% national coverage of that part of the network; the save does not write the
  coverage, so a very small network is only found out by the next save;
* boost ideology: our own ruling ideology, or another with the rule ``can_boost_other_ideologies``
  (0xd81450);
* control trade: not ourselves, not an enemy (0x19eaf80); diplomatic pressure: the same, and not
  a member of a faction we are at war with (0x19edd80); counter intelligence: ourselves or an
  ally (0x19ec2f0);
* root out resistance: a state we control where resistance is active (0x19f0510).

An ally is a faction member, a subject or the overlord (0x749ad0).

Never another country's operative: every id is looked up in the country's own agency.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from . import espionage as E
from . import savescan as S

#: mission -> (number in the command, what it names: a country, or a state)
MISSIONS = {
    "none": (0, ""),
    "build_intel_network": (1, "state"), "quiet_network": (2, "state"),
    "counter_intelligence": (3, "country"), "root_out_resistance": (4, "state"),
    "boost_ideology": (5, "state"), "control_trade": (6, "country"),
    "diplomatic_pressure": (7, "country"), "propaganda": (8, "state"),
}
#: The missions that work through a network of ours in the state (0x1287c00, #1378)
ON_NETWORK = ("build_intel_network", "quiet_network", "boost_ideology", "propaganda")
AGENCY_ACTIONS = ("found", "cancel_founding", "queue_upgrade", "unqueue_upgrade",
                  "cancel_upgrade", "become_spy_master", "ask_for_spy_master",
                  "take_faction_post", "ask_for_faction_post", "operations_priority")
#: #1287: the faction's other intelligence posts, by their place in the save's ``upgrades.slots``
#: (0 is the spy master), and the request that asks an ally for each, as the save and the game name it
POSTS = {"cryptology": 1, "counter_intelligence": 2, "operations": 3}
POST_REQUESTS = {"cryptology": "transfer_cryptology",
                 "counter_intelligence": "transfer_counter_intelligence",
                 "operations": "transfer_operations"}
#: #1288: CSetCountryOperationsPriorityCommand's numbers
PRIORITIES = {"low": 0, "normal": 1, "high": 2}
#: #1300: every post an advisor may sit in, by the number in the save
SEATS = {"spy_master": 0, **POSTS}
ADVISOR_SLOT = "political_advisor"
CIPHER_ACTIONS = ("start", "stop", "use")
#: NOperatives.INTEL_NETWORK_MIN_VP_TO_TARGET and BECOME_SPYMASTER_MIN_UPGRADES
#: (00_defines.lua), when the playset's defines cannot be read.
MIN_VP, SPY_MASTER_UPGRADES = 15.0, 3
#: BECOME_SPYMASTER_FI_COST: the faction initiative the seat costs (political power without that DLC)
SPY_MASTER_INITIATIVE = 1.0
#: ASSUME_FACTION_SPYMASTER_COOLDOWN_DAYS: how long after a change the seat may not change again
SPY_MASTER_COOLDOWN = 180
#: the request the button sends when an ally holds the seat (#1246), as the save and the game name it
HANDOVER = "transfert_spymaster"
OTHER_IDEOLOGIES = "can_boost_other_ideologies"
#: An operative's save ``state`` -> why the screen offers it no mission.
BUSY = {"on_capture": "is captured", "on_cooldown": "is in hiding or hurt and not available yet",
        "on_operation": "is on an operation", "on_disband": "is being dismissed",
        "killed": "is dead"}


class Refused(ValueError):
    """The screen would not offer this choice; the reason is the screen's, in words."""


@dataclass(frozen=True)
class Operative:
    id: int
    type: int
    name: str
    skill: int = 0
    traits: tuple[str, ...] = ()
    status: str = ""
    mission: str = "none"
    target: str = ""
    state: int | None = None
    ideology: str = ""
    operation: int | None = None
    nationalities: tuple[str, ...] = ()

    @property
    def doing(self) -> str:
        if self.status in BUSY:
            return BUSY[self.status].removeprefix("is ")
        if self.mission == "none":
            return "idle"
        where = f" in state {self.state}" if self.state else ""
        return f"{self.mission}{where}" + (f" ({self.target})" if self.target else "")


@dataclass(frozen=True)
class Cipher:
    target: str
    working: bool = False
    #: it has been fully decrypted once; using the bonus halves ``amount`` and leaves this (#1334)
    dated: bool = False
    in_use: bool = False
    amount: float = 0.0
    #: the crypto upgrades of its country's agency, which say how much is needed
    upgrades: tuple[tuple[str, int], ...] = ()

    def need(self, index) -> float | None:
        return E.cipher_need(index, dict(self.upgrades))


@dataclass(frozen=True)
class Post:
    """One of the faction's intelligence posts: who holds it, with which advisor, since when."""
    owner: str = ""
    advisor: str = ""
    since: str = ""


@dataclass(frozen=True)
class Advisor:
    """A character of ours with a political advisor role: its idea, its token and its traits."""
    id: str
    name: str = ""
    traits: tuple[str, ...] = ()


@dataclass
class World:
    """One country's side of the intelligence screens, from one text save."""
    tag: str
    founded: bool = False
    founding: bool = False
    operatives: dict[int, Operative] = field(default_factory=dict)
    recruits: dict[int, Operative] = field(default_factory=dict)
    slots: int = 0
    slots_max: int = 0
    upgrades: dict[str, int] = field(default_factory=dict)
    upgrading: str = ""
    queue: tuple[str, ...] = ()
    ciphers: dict[str, Cipher] = field(default_factory=dict)
    #: target -> {state: network strength}, the states above zero
    networks: dict[str, dict[int, float]] = field(default_factory=dict)
    #: target -> the strongest part of the network there, which operations ask for
    strength: dict[str, float] = field(default_factory=dict)
    ideology: str = ""
    ideas: tuple[str, ...] = ()
    other_ideologies: bool = False
    enemies: set[str] = field(default_factory=set)
    faction: set[str] = field(default_factory=set)
    #: who holds the faction's spy master seat ('' empty), and our own faction initiative
    spy_master: str = ""
    seat_since: str = ""
    #: the faction's intelligence posts, the spy master's first
    posts: tuple[Post, ...] = ()
    #: idea -> our characters with a political advisor role, hired or not (#1300)
    advisors: dict[str, Advisor] = field(default_factory=dict)
    #: the tokens of those in a hire slot. One in a faction post is not among them (#1238)
    hired: frozenset[str] = frozenset()
    #: the requests the save lists as made by us, by the save's names
    asked: frozenset[str] = frozenset()
    #: our autonomy level when we are a subject ('' when we are not), for can_be_spymaster
    autonomy: str = ""
    #: the priority of our operations for equipment, None when the save does not say
    priority: int | None = None
    initiative: float = 0.0
    #: our subjects and our overlord
    bound: set[str] = field(default_factory=set)
    #: a member of a faction we fight (it need not be at war with us itself)
    enemy_factions: set[str] = field(default_factory=set)
    #: state -> its controller; and the ones where resistance is active
    controllers: dict[int, str] = field(default_factory=dict)
    owners: dict[int, str] = field(default_factory=dict)
    #: province -> its victory points, and its controller when that is not its state's owner (#1326)
    points: dict[int, float] = field(default_factory=dict)
    held_provinces: dict[int, str] = field(default_factory=dict)
    resisting: set[int] = field(default_factory=set)
    #: province -> victory points; country -> its capital state; country -> its core states
    points: dict[int, float] = field(default_factory=dict)
    capitals: dict[str, int] = field(default_factory=dict)
    cores: dict[str, frozenset[int]] = field(default_factory=dict)
    date: str = ""

    def ally(self, tag: str) -> bool:
        return tag == self.tag or tag in self.faction or tag in self.bound


# --- the save ---------------------------------------------------------------------------------

_STATE_BITS = re.compile(r'\n\t(\d+)=\{|\n\t\t(owner|controller)="([A-Z0-9]{3})"'
                         r"|\n\t\t\t(operational_status)=yes")
_PROVINCE_BITS = re.compile(r'\n\t(\d+)=\{|\n\t\tcontroller="([A-Z0-9]{3})"'
                            r"|\n\t\tvictory_points=([\d.]+)")
_COUNTRY_BITS = re.compile(r"\n\t\tcapital=(\d+)|\n\t\tcores=\{([^}]*)\}")


def _handle(value) -> tuple[int, int] | None:
    if not isinstance(value, dict):
        return None
    try:
        return int(value.get("type")), int(value.get("id"))
    except (TypeError, ValueError):
        return None


def _operative(op) -> Operative | None:
    handle = _handle(op.get("id")) if isinstance(op, dict) else None
    if handle is None:
        return None
    mission, detail = "none", {}
    if isinstance(op.get("mission"), dict):
        for name, body in op["mission"].items():
            mission, detail = str(name), body if isinstance(body, dict) else {}
    state = str(detail.get("state") or "")
    operation = _handle(op.get("operation"))
    return Operative(
        handle[1], handle[0], E._name(op.get("name")), int(E._f(op.get("skill"))),
        tuple(str(t).replace("operative_", "") for t in E._items(op.get("traits"))),
        str(op.get("state") or ""), mission, str(detail.get("target") or ""),
        int(state) if state.isdigit() else None, str(detail.get("ideology") or ""),
        operation[1] if operation else None,
        tuple(str(n) for n in E._items(op.get("nationalities"))))


def _upgrades(scan: S.SaveScan, tag: str) -> tuple[tuple[str, int], ...]:
    ups = (scan.country(str(tag), "intelligence_agency") or {}).get("upgrades")
    return tuple((str(k), int(E._f(v))) for k, v in ups.items()) if isinstance(ups, dict) else ()


def _agency(scan: S.SaveScan, out: World) -> None:
    agency = scan.country(out.tag, "intelligence_agency")
    if not isinstance(agency, dict):
        return
    out.founded = agency.get("is_created") == "yes"
    out.founding = not out.founded and agency.get("in_creation") == "yes"
    for op in E._items(agency.get("operative")):
        one = _operative(op)
        if one is not None:
            out.operatives[one.id] = one
    for op in E.on_offer(agency):
        one = _operative(op)
        if one is not None:
            out.recruits[one.id] = one
    out.slots_max = int(E._f(agency.get("max_operative_count")))
    out.slots = min(int(E._f(agency.get("usable_operative_slots"))), out.slots_max)
    ups = agency.get("upgrades") if isinstance(agency.get("upgrades"), dict) else {}
    out.upgrades = {str(k): int(E._f(v)) for k, v in ups.items() if E._f(v)}
    out.upgrading = agency["upgrade"] if isinstance(agency.get("upgrade"), str) else ""
    out.queue = tuple(str(q) for q in E._items(agency.get("upgrade_queue")) if isinstance(q, str))
    crypto = agency.get("cryptology") if isinstance(agency.get("cryptology"), dict) else {}
    for c in E._items(crypto.get("targets")):
        if isinstance(c, dict) and c.get("target"):
            out.ciphers[str(c["target"])] = Cipher(str(c["target"]), c.get("decryption") == "yes",
                                                   bool(c.get("date")), c.get("active") == "yes",
                                                   E._f(c.get("amount")), _upgrades(scan, c["target"]))


def _networks(scan: S.SaveScan, out: World) -> None:
    order = scan.order()
    top = scan.top("strategic_operatives")
    if out.tag not in order or not isinstance(top, dict):
        return
    mine = (top.get("strategic_operative") or {}).get(str(order.index(out.tag) + 1))
    for net in E._items(mine.get("intel_network")) if isinstance(mine, dict) else []:
        inner = net.get("intel_network") if isinstance(net, dict) else None
        if not isinstance(inner, dict):
            continue
        pairs = zip(E._items(inner.get("state_id")), E._items(inner.get("strength")), strict=False)
        target = str(net.get("target"))
        out.networks[target] = {int(E._f(s)): round(E._f(v), 1) for s, v in pairs if E._f(v) > 0}
        parts = [E._f(p.get("strength")) for p in E._items(net.get("sub_intel_networks"))
                 if isinstance(p, dict)]
        out.strength[target] = round(max(parts, default=0.0), 1)


def _lands(text: str, out: World) -> None:
    # a top-level block ends at the first closing brace in the first column
    at = text.find("\nstates={")
    state, owner = 0, {}
    for m in _STATE_BITS.finditer(text, at, max(at, text.find("\n}", at))) if at >= 0 else ():
        if m.group(1):
            state = int(m.group(1))
        elif m.group(4):
            out.resisting.add(state)
        elif m.group(2) == "owner":
            owner[state] = m.group(3)
        else:
            out.controllers[state] = m.group(3)
    out.owners = owner
    out.controllers = {**owner, **out.controllers}     # no controller written: the owner holds it
    at = text.find("\nprovinces={")
    province = 0
    for m in _PROVINCE_BITS.finditer(text, at, max(at, text.find("\n}", at))) if at >= 0 else ():
        if m.group(1):
            province = int(m.group(1))
        elif m.group(2):
            out.held_provinces[province] = m.group(2)
        else:
            out.points[province] = float(m.group(3))


def _countries(scan: S.SaveScan, out: World) -> None:
    scan._index()                                       # noqa: SLF001 - the scan's own spans
    for tag, span in (scan._spans or {}).items():       # noqa: SLF001
        for m in _COUNTRY_BITS.finditer(scan.text, *span):
            if m.group(1):
                out.capitals[tag] = int(m.group(1))
            else:
                out.cores[tag] = frozenset(int(s) for s in m.group(2).split() if s.isdigit())


def _seat(scan: S.SaveScan, out: World) -> None:
    """The faction's intelligence posts, the spy master's seat first: its ``upgrades.slots``
    (0x149f780 with 0 to 3)."""
    from . import faction_detail

    block = faction_detail._faction_of(scan, out.tag)                      # noqa: SLF001
    upgrades = block.get("upgrades") if block else None
    slots = E._items(upgrades.get("slots")) if isinstance(upgrades, dict) else []
    out.posts = tuple(Post(*(str(s.get(k) or "") for k in ("owner", "advisor", "spymaster_change_date")))
                      if isinstance(s, dict) else Post() for s in slots)
    if out.posts:
        out.spy_master, out.seat_since = out.posts[0].owner, out.posts[0].since
    made = (scan.country(out.tag, "diplomacy") or {}).get("proposed_diplo_action")
    out.asked = frozenset(str(one.get("action")) for one in (made if isinstance(made, list) else [made])
                          if isinstance(one, dict))
    if block:
        ours = faction_detail._members_data(scan).get(out.tag, {})         # noqa: SLF001
        out.initiative = float(ours.get("initiative") or 0.0)


#: a character of the save, its idea and its country, and each of its advisor roles
_CHARACTER = re.compile(r"\n\t\tcharacter=\{\n(.*?)\n\t\t\}", re.S)
_ROLE = re.compile(r"\n\t\t\t\tadvisor=\{\n(.*?)\n\t\t\t\t\}", re.S)


def _advisors(scan: S.SaveScan, out: World) -> None:
    text, at = scan.text, scan.text.find("\ncharacter_manager={")
    block = scan.country(out.tag, "characters")
    if at < 0 or not isinstance(block, dict):
        return

    def who(entry) -> str:
        return str((entry.get("character") or {}).get("id")) if isinstance(entry, dict) else ""
    ours = {who(e) for e in S.items(block.get("character_status"))}
    seated = {who(e) for e in S.items(block.get("appointed_advisors"))
              if isinstance(e, dict) and e.get("slot") == ADVISOR_SLOT}
    hired = set()
    for found in _CHARACTER.finditer(text, at, text.find("\n}", at)):
        body = "\n" + found.group(1) + "\n"
        ident = re.search(r"\n\t\t\tid=\{ id=(\d+)", body)
        if ident is None or ident.group(1) not in ours:
            continue
        name = re.search(r'\n\t\t\ttoken="([^"]+)"', body)
        for role in _ROLE.findall(body):
            idea = re.search(r'\bidea_token="?([^"\s]+)', role)
            traits = re.search(r"\btraits=\{([^}]*)\}", role)
            if idea and f'slot="{ADVISOR_SLOT}"' in role:
                token = name.group(1) if name else idea.group(1)
                if ident.group(1) in seated:
                    hired.add(token)
                out.advisors[idea.group(1)] = Advisor(
                    idea.group(1), token,
                    tuple(re.findall(r'[^\s"]+', traits.group(1))) if traits else ())
    out.hired = frozenset(hired)


def world(text: str, me: str) -> World:
    """The intelligence screens' reading of ``me`` in a text save."""
    from . import mapmodes

    me = me.upper()
    scan = S.SaveScan(text)
    text = scan.text
    out = World(me)
    _agency(scan, out)
    _networks(scan, out)
    _lands(text, out)
    _countries(scan, out)
    _seat(scan, out)
    _advisors(scan, out)
    priority = str((scan.country(me, "operations") or {}).get("priority") or "")
    out.priority = int(priority) if priority.isdigit() else None
    politics = scan.country(me, "politics") or {}
    out.ideology = str(politics.get("ruling_party") or "")
    out.ideas = tuple(str(i) for i in E._items(politics.get("ideas")) if isinstance(i, str))
    out.other_ideologies = OTHER_IDEOLOGIES in str(scan.country(me, "external_rules") or "")
    relations = (scan.country(me, "diplomacy") or {}).get("active_relations")
    for tag, body in relations.items() if isinstance(relations, dict) else ():
        for one in E._items(body):
            if isinstance(one, dict) and isinstance(one.get("puppet"), dict):
                out.bound.add(str(tag))
                if one["puppet"].get("second") == me:
                    out.autonomy = str(one["puppet"].get("autonomy_state") or "")
    try:
        facts = mapmodes.read_save(text)
    except Exception:  # noqa: BLE001 - a save without the map facts has no wars or factions
        facts = None
    if facts is not None:
        out.enemies = set(facts.enemies_of(me))
        found = facts.faction_of(me)
        out.faction = set(found.members) if found else set()
        for enemy in out.enemies:
            theirs = facts.faction_of(enemy)
            out.enemy_factions |= set(theirs.members) if theirs else set()
        out.points = dict(facts.vp)
        out.date = facts.date
    return out


# --- the checks -------------------------------------------------------------------------------


def _days(since: str, now: str) -> int | None:
    """Whole days between two of the save's dates (a year of 365 days, as the game counts)."""
    try:
        (y0, m0, d0), (y1, m1, d1) = ([int(x) for x in t.split(".")[:3]] for t in (since, now))
    except ValueError:
        return None
    ends = (0, 31, 59, 90, 120, 151, 181, 212, 243, 273, 304, 334)
    return (y1 - y0) * 365 + ends[m1 - 1] + d1 - ends[m0 - 1] - d0


def _agency_needed(w: World) -> None:
    if not w.founded:
        raise Refused("your intelligence agency is still being founded" if w.founding
                      else "you have no intelligence agency (run_agency, action found)")


def _roster(w: World) -> str:
    return ", ".join(f"{o.id} {o.name}: {o.doing}" for o in w.operatives.values()) or "none"


def _may_hold(w: World, index, what: str) -> None:
    """What the game asks of a country that wants any of the faction's intelligence posts
    (0x1063fb0): different agency upgrades, and no autonomy level that rules it out."""
    done = sum(1 for level in w.upgrades.values() if level > 0)     # different ones, not levels
    if done < SPY_MASTER_UPGRADES:
        raise Refused(f"{what} needs {SPY_MASTER_UPGRADES} different agency upgrades and "
                      f"you have {done}")
    if w.autonomy and index is not None and w.autonomy in S.cached(index, "no_spymaster", _barred):
        raise Refused(f"a subject at your autonomy level ({w.autonomy}) may not hold it")


def _barred(index) -> set[str]:
    """The autonomy levels with the rule ``can_be_spymaster = no``."""
    out = set()
    for path in S.files(index, "common/autonomous_states"):
        text = re.sub(r"#[^\n]*", "", S.read(path))
        if re.search(r"\bcan_be_spymaster\s*=\s*no\b", text):
            out.update(re.findall(r"\bid\s*=\s*(\w+)", text))
    return out


def _post(asks: bool, name: str, w: World, index) -> tuple[str, dict]:
    """#1287: a free post is taken by the command, one an ally holds is asked for."""
    if name not in POSTS:
        raise Refused(f"post is one of {', '.join(POSTS)}, not {name!r} (the spy master's seat: "
                      "become_spy_master, ask_for_spy_master)")
    if not w.faction:
        raise Refused("you are in no faction")
    at = POSTS[name]
    if at >= len(w.posts):
        raise Refused(f"your faction has no {name} post")
    post = w.posts[at]
    if post.owner == w.tag:                 # posted again, the command would take its advisor out
        raise Refused(f"you hold your faction's {name} post already")
    if asks and not post.owner:
        raise Refused(f"nobody holds your faction's {name} post (take_faction_post)")
    if post.owner and not asks:
        raise Refused(f"{post.owner} holds your faction's {name} post: ask_for_faction_post asks "
                      "for it")
    _may_hold(w, index, f"the {name} post")
    since = _days(post.since, w.date)
    if since is not None and since < SPY_MASTER_COOLDOWN:
        raise Refused(f"the {name} post changed hands {since} days ago, and it cannot change again "
                      f"before {SPY_MASTER_COOLDOWN} days have passed")
    if w.initiative < SPY_MASTER_INITIATIVE:
        raise Refused(f"the {name} post costs {SPY_MASTER_INITIATIVE:g} faction initiative and you "
                      f"have {w.initiative:g}")
    if asks:
        return "CDiplomaticActionCommand", {"action": POST_REQUESTS[name], "to": post.owner}
    return "NFactions::CUpdateIntelligenceAdvisorSlotCommand", {"post": at}


def _post_traits(index) -> frozenset[str]:
    """NFactions.FACTION_INTELLIGENCE_ALLOWED_ADVISOR_TRAIT: the last definition stands."""
    out: frozenset[str] = frozenset()
    if index is None or not hasattr(index, "playset"):
        return out
    for path in index.playset.layered("common/defines", "*.lua"):
        text = re.sub(r"--[^\n]*", "", S.read(path))
        for body in re.findall(r"\bFACTION_INTELLIGENCE_ALLOWED_ADVISOR_TRAIT\s*=\s*\{([^}]*)\}", text):
            out = frozenset(re.findall(r"[\"'](\w+)[\"']", body))
    return out


def post_advisors(w: World, index) -> dict[str, Advisor]:
    """Our advisors the pick list of a post may show, as far as the save tells: with a trait it
    asks for, not hired and in no post. Their own conditions are the game's to judge."""
    fit = S.cached(index, "post_traits", _post_traits) if index is not None else frozenset()
    busy = {p.advisor for p in w.posts} | w.hired        # the save names both by the character
    return {k: a for k, a in w.advisors.items() if a.name not in busy and fit & set(a.traits)}


def _leave_post(name: str, w: World) -> tuple[str, dict]:
    """#1300: the post itself is given up, not only its advisor (P8ADV). The command does not ask
    whose post it is. What it does to the spy master's seat no run has shown, so not that one."""
    if name not in POSTS:
        raise Refused(f"post is one of {', '.join(POSTS)}, not {name!r}")
    at = POSTS[name]
    if not w.faction or at >= len(w.posts):
        raise Refused("you are in no faction" if not w.faction else f"your faction has no {name} post")
    if w.posts[at].owner != w.tag:
        raise Refused(f"{w.posts[at].owner or 'nobody'} holds your faction's {name} post, not you")
    return "NFactions::CRemoveIntelligenceAdvisorFromSlotCommand", {"post": at}


def _post_advisor(name: str, args: dict, w: World, index) -> tuple[str, dict]:
    """#1300: an advisor put in a post we hold. The command does not ask who the advisor is, so
    that is asked here."""
    if name not in SEATS:
        raise Refused(f"post is one of {', '.join(SEATS)}, not {name!r}")
    at = SEATS[name]
    if not w.faction or at >= len(w.posts):
        raise Refused("you are in no faction" if not w.faction else f"your faction has no {name} post")
    post = w.posts[at]
    if post.owner != w.tag:
        raise Refused(f"{post.owner or 'nobody'} holds your faction's {name} post: "
                      "only its holder names its advisor")
    asked = str(args.get("advisor") or "")
    one = w.advisors.get(asked) or next((a for a in w.advisors.values() if a.name == asked), None)
    free = post_advisors(w, index)
    who = ", ".join(sorted(free)) or "none"
    if one is None:
        raise Refused(f"{asked!r} is not a political advisor of yours; those who may take a post: {who}")
    seat = next((k for k, i in SEATS.items() if i < len(w.posts) and w.posts[i].advisor == one.name), None)
    if seat:
        raise Refused(f"{one.id} is in the {seat} post already")
    if one.name in w.hired:
        raise Refused(f"{one.id} is one of your hired advisors (fire_advisor first)")
    if one.id not in free:
        raise Refused(f"{one.id} has no trait for an intelligence post; those who may take one: {who}")
    return "NFactions::CUpdateIntelligenceAdvisorSlotCommand", {"post": at, "advisor": one.id}


def agency(args: dict, w: World, index) -> tuple[str, dict]:
    """``run_agency``: ``(command, values)`` without the country, or Refused."""
    action = str(args.get("action") or "")
    if action == "found":
        if w.founded or w.founding:
            raise Refused("your agency exists already" if w.founded
                          else "your agency is being founded already")
        return "CIntelligenceAgencyCreationCommand", {}
    if action == "cancel_founding":
        if not w.founding:
            raise Refused("no agency is being founded")
        return "CIntelligenceAgencyCancelCreationCommand", {}
    _agency_needed(w)
    if action in ("become_spy_master", "ask_for_spy_master"):
        asks = action == "ask_for_spy_master"
        if not w.faction:
            raise Refused("you are in no faction")
        if asks and not w.spy_master:
            raise Refused("your faction has no spy master to ask: the seat is empty "
                          "(become_spy_master)")
        if w.spy_master and (not asks or w.spy_master == w.tag):
            raise Refused("you are your faction's spy master already" if w.spy_master == w.tag else
                          f"{w.spy_master} is your faction's spy master, and the seat can be taken by "
                          "this order only while it is empty")
        _may_hold(w, index, "a spy master")
        if 0 < w.initiative < SPY_MASTER_INITIATIVE:        # 0: perhaps a game without the DLC
            raise Refused(f"the seat costs {SPY_MASTER_INITIATIVE:g} faction initiative and you have "
                          f"{w.initiative:g}")
        if not asks:
            return "CBecomeSpyMasterCommand", {}
        since = _days(w.seat_since, w.date)
        if since is not None and since < SPY_MASTER_COOLDOWN:
            raise Refused(f"{w.spy_master} took the seat {since} days ago, and it cannot change "
                          f"hands again before {SPY_MASTER_COOLDOWN} days have passed")
        return "CDiplomaticActionCommand", {"action": HANDOVER, "to": w.spy_master}
    if action in ("take_faction_post", "ask_for_faction_post"):
        return _post(action == "ask_for_faction_post", str(args.get("post") or ""), w, index)
    if action == "leave_faction_post":
        return _leave_post(str(args.get("post") or ""), w)
    if action == "appoint_post_advisor":
        return _post_advisor(str(args.get("post") or ""), args, w, index)
    if action == "operations_priority":
        want = str(args.get("priority") or "")
        if want not in PRIORITIES:
            raise Refused(f"priority is one of {', '.join(PRIORITIES)}, not {want!r}")
        if w.priority == PRIORITIES[want]:
            raise Refused(f"your operations' equipment priority is {want} already")
        return "CSetCountryOperationsPriorityCommand", {"priority": PRIORITIES[want]}
    upgrade = str(args.get("upgrade") or "")
    if action == "cancel_upgrade":
        if not w.upgrading or upgrade not in ("", w.upgrading):
            raise Refused(f"{upgrade or 'no upgrade'} is not under way"
                          + (f"; {w.upgrading} is" if w.upgrading else ""))
        return "CIntelligenceAgencyCancelUpgradeCommand", {"upgrade": w.upgrading}
    if action == "unqueue_upgrade":
        if upgrade not in w.queue:
            raise Refused(f"{upgrade} is not queued (queued: {', '.join(w.queue) or 'none'})")
        return "CIntelligenceAgencyQueueUpgradeCommand", {"upgrade": upgrade, "action": 1}
    if action != "queue_upgrade":
        raise Refused(f"action is one of {', '.join(AGENCY_ACTIONS)}, not {action!r}")
    known = E.catalog(index).upgrades if index is not None else {}
    if known and upgrade not in known:
        raise Refused(f"there is no agency upgrade {upgrade!r} (intelligence_agency view, "
                      "id=upgrades)")
    if upgrade in known:
        planned = w.queue.count(upgrade) + (w.upgrading == upgrade)
        if w.upgrades.get(upgrade, 0) + planned >= known[upgrade].levels:
            raise Refused(f"{upgrade} is at its last level ({known[upgrade].levels}) already, "
                          "counting what is under way and queued")
    return "CIntelligenceAgencyQueueUpgradeCommand", {"upgrade": upgrade, "action": 0}


def hire(args: dict, w: World) -> tuple[str, dict, Operative]:
    _agency_needed(w)
    used = len(w.operatives)
    if used >= w.slots:
        raise Refused(f"no operative slot is free ({used} operatives, {w.slots} usable slots of "
                      f"{w.slots_max})")
    ident = int(E._f(args.get("operative")))
    one = w.recruits.get(ident)
    if one is None:
        offer = ", ".join(f"{o.id} {o.name}" for o in w.recruits.values()) or "none"
        raise Refused(f"{ident} is not on offer (on offer: {offer})")
    return "CRecruitOperativeCommand", {"operative_type": one.type, "operative_id": one.id}, one


def dismiss(args: dict, w: World) -> tuple[str, dict, Operative]:
    ident = int(E._f(args.get("operative")))
    one = w.operatives.get(ident)
    if one is None:
        raise Refused(f"{ident} is not an operative of yours (yours: {_roster(w)})")
    if one.status in ("on_capture", "on_operation", "on_disband", "killed"):
        raise Refused(f"{one.name} {BUSY[one.status]}")
    return "CDismissOperativeCommand", {"operative_type": one.type, "operative_id": one.id}, one


def _open_state(w: World, state: int, points: float, index) -> None:
    """The screen's rule for a mission in a state of another country."""
    holder = w.controllers.get(state, "")
    if w.ally(holder):
        raise Refused(f"state {state} is held by {holder}, "
                      + ("which is you" if holder == w.tag else "an ally")
                      + ": the mission is for other countries")
    if state in w.networks.get(holder, {}) and points <= 0:
        return
    if w.capitals.get(holder) == state:
        return
    if any(home == state and state in w.cores.get(tag, ()) for tag, home in w.capitals.items()):
        return
    info = (getattr(index, "states", None) or {}).get(str(state)) if index is not None else None
    provinces = [int(p) for p in getattr(info, "provinces", ()) if str(p).isdigit()]
    if not provinces:
        return                              # the map is not known: the next save tells
    best = max((w.points.get(p, 0.0) for p in provinces), default=0.0)
    if best < points:
        raise Refused(f"state {state} is not a suitable state to start the mission: it holds no "
                      f"victory point worth {points:g} or more (its best is {best:g}) and is no "
                      "capital")


def _ideology(args: dict, w: World, index) -> str:
    ideology = str(args.get("ideology") or w.ideology)
    if ideology != w.ideology and not w.other_ideologies:
        granting = S.cached(index, "boost_other_ideas", _granting) if index is not None else set()
        if not granting & set(w.ideas):
            raise Refused(f"you can boost only your own ideology ({w.ideology}): nothing gives "
                          f"your country {OTHER_IDEOLOGIES}")
    return ideology


def _granting(index) -> set[str]:
    """The ideas whose body gives ``can_boost_other_ideologies``."""
    out = set()
    for path in S.files(index, "common/ideas"):
        text = re.sub(r"#[^\n]*", "", S.read(path))
        at = text.find(OTHER_IDEOLOGIES)
        while at >= 0:
            # the idea is the third block out: ideas = { <category> = { <idea> = {
            depth, names = 0, []
            for m in reversed(list(re.finditer(r"([\w.]+)\s*=\s*\{|\{|\}", text[:at]))):
                depth += 1 if m.group(0) == "}" else -1
                if depth < 0:
                    names.append(m.group(1) or "")
                    depth = 0
            if len(names) >= 3:
                out.add(names[-3])
            at = text.find(OTHER_IDEOLOGIES, at + 1)
    return out


def _country(args: dict, w: World, default: str = "") -> str:
    target = str(args.get("target") or default).upper()
    if not E._TAG.match(target):
        raise Refused("the mission needs target, a country tag")
    if w.capitals and target not in w.capitals and target != w.tag:
        raise Refused(f"{target} does not exist now")
    return target


def sent_home(w: World, who: list[Operative], name: str, holder: str) -> list[Operative]:
    """#1378: our others that the game takes off the network in ``holder`` when ``who`` get mission
    ``name`` there (0x1287c00): the active ones for a quiet network, the quiet ones for any other.
    The game follows the network from the state; every one in the country is named here, since the
    save does not say which states hang together."""
    if name not in ON_NETWORK:
        return []
    ids = {o.id for o in who}
    return [o for o in w.operatives.values() if o.id not in ids and o.status not in BUSY
            and o.mission in ON_NETWORK and o.target == holder
            and (o.mission == "quiet_network") != (name == "quiet_network")]


def mission(args: dict, w: World, index, number) -> tuple[str, dict, list[Operative]]:
    """``set_operative_mission``: ``(command, values, operatives)``, or Refused with the screen's
    reason. ``number(tag)`` is a country's tag index."""
    _agency_needed(w)
    name = str(args.get("mission") or "")
    if name not in MISSIONS:
        raise Refused(f"{name!r} is not a mission; one of {', '.join(MISSIONS)}")
    ids = args.get("operatives")
    ids = ids if isinstance(ids, list) else [ids]
    who = []
    for ident in dict.fromkeys(int(E._f(i)) for i in ids):
        one = w.operatives.get(ident)
        if one is None:
            raise Refused(f"{ident} is not an operative of yours (yours: {_roster(w)})")
        if one.status in BUSY:
            raise Refused(f"{one.name} {BUSY[one.status]}")
        who.append(one)
    code, kind = MISSIONS[name]
    values: dict = {"mission": code, "target": 0,
                    "operative_type": [o.type for o in who], "operative_id": [o.id for o in who]}
    if kind == "state":
        state = int(E._f(args.get("state")))
        holder = w.controllers.get(state, "")
        if not holder:
            raise Refused(f"{name} needs state, a state id of the map" if not state
                          else f"there is no state {state}")
        asked = str(args.get("target") or "").upper()
        if name == "root_out_resistance":
            if holder != w.tag:
                raise Refused(f"you do not control state {state} ({holder} does)")
            if state not in w.resisting:
                raise Refused(f"state {state} is not subject to resistance activity")
            # the command takes a state with the country that controls it, ours too (0x19e2260)
            values["target"] = number(holder)
        else:
            if asked and asked != holder:
                raise Refused(f"state {state} is controlled by {holder}, not {asked}")
            covered = state in w.networks.get(holder, {})
            if name == "quiet_network" and not covered:
                raise Refused(f"you have no intel network in state {state}")
            if name in ("boost_ideology", "propaganda") and not covered:
                raise Refused(f"an intel network of yours in state {state} is required ("
                              + (f"yours on {holder} does not reach it" if w.networks.get(holder)
                                 else f"you have none on {holder}") + ")")
            _open_state(w, state, MIN_VP if name != "quiet_network" else 0.0, index)
            others = sent_home(w, who, name, holder)
            if others and args.get("others_go_home") is not True:
                raise Refused(
                    ("a quiet network goes to sleep as a whole, and the game sends home"
                     if name == "quiet_network" else
                     "the network there is kept quiet, and an active mission is expected to send home")
                    + " your others on it: "
                    + ", ".join(f"{o.id} {o.name} ({o.doing})" for o in others)
                    + ". Nothing was sent; to do it all the same, order it with others_go_home: true")
            values["target"] = number(holder)
        if name == "boost_ideology":
            values["ideology"] = _ideology(args, w, index)
        values["state"] = state
    elif kind == "country":
        if name == "counter_intelligence":
            target = _country(args, w, w.tag)
            if not w.ally(target):
                raise Refused(f"{target} is not an ally: counter intelligence is for your own "
                              "country or an ally's")
        else:
            target = _country(args, w)
            if target == w.tag:
                raise Refused(f"{name} cannot target your own country")
            if target in w.enemies:
                raise Refused(f"{name} cannot target an enemy ({target})")
            if name == "diplomatic_pressure" and target in w.enemy_factions:
                raise Refused(f"{target} is a member of a faction you are at war with")
        values["target"] = number(target)
    return "CSetOperativeMissionCommand", values, who


def cipher(args: dict, w: World, number, index=None) -> tuple[str, dict]:
    """``run_decryption``. Without the game's files nobody knows how much a cipher needs, and the
    game's own check is left to say it."""
    _agency_needed(w)
    action, target = str(args.get("action") or "start"), _country(args, w)
    if target == w.tag:
        raise Refused("the cipher is your own")
    held = w.ciphers.get(target, Cipher(target))
    need = held.need(index)
    if action in ("use", "start") and held.in_use:
        raise Refused(f"the bonus from {target}'s cipher is active already")
    if action == "use":
        if not held.dated:
            raise Refused(f"{target}'s cipher is not fully decrypted yet")
        if need is not None and held.amount < need:
            raise Refused(f"{target}'s cipher is not fully decrypted yet: {held.amount:g} of {need:g} "
                          "since its bonus was used or its agency got better (action start goes on)")
        return "CActivateActiveDecryptionBonuses", {"target": number(target)}
    if action not in CIPHER_ACTIONS:
        raise Refused(f"action is one of {', '.join(CIPHER_ACTIONS)}, not {action!r}")
    if action == "start" and need is not None and held.amount >= need:
        raise Refused(f"{target}'s cipher is fully decrypted already (action use spends it)")
    if held.working == (action == "start"):
        raise Refused(f"you are {'already' if held.working else 'not'} decrypting {target}'s cipher")
    return ("CStartStopDecryptionCommand",
            {"target": number(target), "start": int(action == "start")})


# --- what the next save shows -------------------------------------------------------------------


def at_home(one: Operative, tag: str) -> bool:
    """Free: no mission, or the counter-intelligence at home that the agency's update gives one
    without (0x10688c0, 0xc80800); the save after shows the second (#1339). One on an operation,
    captured or in hiding has no mission in the save either, and is not free."""
    return one.status not in BUSY and (
        one.mission == "none" or (one.mission == "counter_intelligence"
                                  and one.target in ("", tag)))


def shown(name: str, args: dict, before: World, after: World) -> tuple[bool, str]:
    """``(whether the save after the order shows it, what that save shows)``."""
    if name == "run_agency":
        action, up = str(args.get("action")), str(args.get("upgrade") or "")
        if action == "found":
            return after.founding or after.founded, ("the agency is being founded" if after.founding
                                                     else "the agency is founded" if after.founded
                                                     else "no agency is being founded")
        if action == "cancel_founding":
            return not after.founding, ("the agency is still being founded" if after.founding
                                        else "no agency is being founded")
        if action == "become_spy_master":
            return after.spy_master == after.tag, (
                f"your faction's spy master is {after.spy_master or 'nobody'}; {after.slots_max} "
                f"operative slots (they were {before.slots_max})")
        if action == "ask_for_spy_master":
            if after.spy_master == after.tag:
                return True, f"{before.spy_master} gave you the seat: you are your faction's spy master"
            # what the save proves and no more: a request listed, and who holds the seat
            listed = HANDOVER in after.asked
            return listed and HANDOVER not in before.asked, (
                f"{after.spy_master or 'nobody'} holds the seat"
                + ("; your request is listed as made, and no answer shows" if listed else ""))
        if action in ("take_faction_post", "ask_for_faction_post"):
            name = str(args.get("post"))
            was, now = (w.posts[POSTS[name]] if len(w.posts) > POSTS[name] else Post()
                        for w in (before, after))
            says = (f"your faction's {name} post is held by {now.owner or 'nobody'}; your faction "
                    f"initiative is {after.initiative:g} (it was {before.initiative:g})")
            if now.owner == after.tag:
                return True, (f"{was.owner} gave you the post: " if was.owner else "") + says
            listed = POST_REQUESTS[name] in after.asked
            return action == "ask_for_faction_post" and listed and (
                POST_REQUESTS[name] not in before.asked), says + (
                "; your request is listed as made, and no answer shows" if listed else "")
        if action == "leave_faction_post":
            at = POSTS[str(args.get("post"))]
            now = after.posts[at] if at < len(after.posts) else Post()
            return now.owner != after.tag, (
                f"your faction's {args.get('post')} post is held by {now.owner or 'nobody'}; you have "
                f"{after.slots} operative slots (it was {before.slots})")
        if action == "appoint_post_advisor":
            at = SEATS[str(args.get("post"))]
            now = after.posts[at] if at < len(after.posts) else Post()
            was, asked = before.posts[at].advisor, str(args.get("advisor"))
            named = before.advisors.get(asked)
            want = named.name if named else asked
            ok = now.owner == after.tag and now.advisor == want
            return ok, (f"your faction's {args.get('post')} post is held by {now.owner or 'nobody'} "
                        + (f"with {now.advisor}" if now.advisor else "with no advisor")
                        + (f" (it was {was})" if was and was != now.advisor else ""))
        if action == "operations_priority":
            named = {v: k for k, v in PRIORITIES.items()}.get(after.priority, "not in the save")
            return after.priority == PRIORITIES[str(args.get("priority"))], (
                f"your operations' equipment priority is {named}")
        says = (f"{after.upgrading or 'no upgrade'} is under way, "
                f"queued: {', '.join(after.queue) or 'none'}")
        count = [w.upgrades.get(up, 0) + w.queue.count(up) + (w.upgrading == up)
                 for w in (before, after)]
        if action == "queue_upgrade":
            return count[1] > count[0], says
        if action == "unqueue_upgrade":
            return after.queue.count(up) < before.queue.count(up), says
        return after.upgrading != before.upgrading, says
    if name == "hire_operative":
        one = after.operatives.get(int(E._f(args.get("operative"))))
        return one is not None, (f"{one.name} is one of your {len(after.operatives)} operatives"
                                 if one else "the operative is not on your roster")
    if name == "dismiss_operative":
        one = after.operatives.get(int(E._f(args.get("operative"))))
        gone = one is None or one.status == "on_disband"
        return gone, "the operative is gone" if gone else f"{one.name} is still yours"
    if name == "set_operative_mission":
        ids = args.get("operatives")
        found = [after.operatives.get(int(E._f(i))) for i in (ids if isinstance(ids, list) else [ids])]
        want, state = str(args.get("mission")), int(E._f(args.get("state")))
        ok = all(o is not None and (at_home(o, after.tag) if want == "none" else
                                    o.mission == want and (not o.state or o.state == state))
                 for o in found)
        named = {o.id for o in found if o is not None}
        home = [o for i, o in before.operatives.items() if i not in named
                and o.status not in BUSY and not at_home(o, before.tag)
                and i in after.operatives and at_home(after.operatives[i], after.tag)]
        return ok, "; ".join(f"{o.name}: {o.doing}" if o else "gone" for o in found) + (
            "; now at home as well: " + ", ".join(f"{o.id} {o.name} (was {o.doing})" for o in home)
            if home else "")
    target = str(args.get("target") or "").upper()
    now = after.ciphers.get(target, Cipher(target))
    says = (f"{target}'s cipher is " + ("in use" if now.in_use else "being decrypted" if now.working
                                        else "not being decrypted"))
    action = str(args.get("action") or "start")
    return (now.in_use if action == "use" else now.working == (action == "start")), says
