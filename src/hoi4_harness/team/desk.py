"""What a member's tool host knows of the team: what is not its own, and the ``team`` tool.

``tools.ToolHost.team`` holds one of these (None: no team, nothing here runs). A tool call comes in
on the tool server's thread, so it is run as the turn it was made in (:meth:`Desk.scope`).
"""

from __future__ import annotations

from .roster import HEAD, PERSON
from .tool import NAME, spec

#: Tools that act at once and are not an order kind -> the area they belong to.
ACTING_TOOLS = {"front_intent": "fronts", "game_clock": "timing"}


class Desk:
    def __init__(self, crew, member: str):
        self.crew, self.member = crew, member
        #: gate.Turn of the turn being made with this host.
        self.turn = None

    def _turn(self):
        """The turn a call belongs to; one made outside any (the chat's) is the member's own."""
        return self.turn if self.turn is not None else self.crew.gate.begin(self.member)

    def scope(self):
        return self.crew.gate.acting(self._turn())

    def _areas(self) -> set[str]:
        who = (self.turn.member, *self.turn.also) if self.turn is not None else (self.member,)
        return {a for name in who for a in self.crew.state.areas_of(name)}

    def refusal(self, kind: str, args: dict | None) -> str | None:
        """Why this member may not give this order (asked before it is compiled)."""
        turn, order = self._turn(), {"name": kind, "arguments": args}
        verdict = self.crew.gate.check(order, None, turn, dry=True, priced=False)
        if verdict.ok or verdict.code in ("stale", "changed"):
            return None
        self.crew.state.journal("refused", member=turn.member, order=order, turn=turn.id,
                                code=verdict.code, why=verdict.why, at="draft")
        return verdict.why

    def tool_refusal(self, name: str) -> str | None:
        area = ACTING_TOOLS.get(name)
        if area is None or area in self._areas():
            return None
        owner = self.crew.state.owner(area)
        return (f"{area} is the person's own" if owner == PERSON
                else f"{area} is run by {owner}, not by you; ask them (team do=ask to={owner})")

    def rule_refusal(self, rid: str) -> str | None:
        """Why this member may not replace or drop the rule ``rid``."""
        author, areas = self.crew.rule_author(rid)
        if author is None or author == self.member or self.member == HEAD \
                or set(areas) & self._areas():
            return None
        return f"rule {rid} is {author}'s; ask them (team do=ask to={author})"

    def tool(self, args: dict) -> tuple[bool, str]:
        return self.crew.act(self.member, args, self.turn)

    def spec(self):
        return spec(self.member, self.crew.roster.seat)

    def view(self, profile):
        """The control profile as this member is offered it: its own areas' orders. The head is
        offered every order (it may have to cover for anyone)."""
        return profile if self.member == HEAD and self.crew.roster.seat != PERSON \
            else MemberView(self, profile)


class MemberView:
    """A control_profile.Profile stand-in for the tool list: another member's kinds are out."""

    def __init__(self, desk: Desk, profile):
        self._desk, self._profile = desk, profile
        self._own = frozenset(desk.crew.offered_areas(desk.member))

    @property
    def levels(self):
        return self._profile.levels if self._profile is not None else {}

    def refusal(self, kind: str, args=None) -> str | None:
        if not set(self._desk.crew.areas_of_kind(kind, args)) & self._own:
            return "not yours"
        if self._desk.crew.seat_refusal(kind, args):
            return "not in a person's country"
        return self._profile.refusal(kind, args) if self._profile is not None else None

    def tool_offered(self, tool: str) -> bool:
        area = ACTING_TOOLS.get(tool)
        if area is not None and area not in self._own:
            return False
        return self._profile.tool_offered(tool) if self._profile is not None else True


__all__ = ["ACTING_TOOLS", "NAME", "Desk", "MemberView"]
