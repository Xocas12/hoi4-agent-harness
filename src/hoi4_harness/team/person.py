"""The responder of a country a person plays and has handed parts of to models (``--delegate``,
docs/team-play.md, "Your country").

The person is the country: nothing here writes a plan for it, speaks for it, answers a request made
to it or touches the clock. The models given an area (team/lane.py) and the person's chief of staff
are all there is. The game's AI does not run this country either, so the holds that keep that AI
off a model's units and raids are not taken, and nothing is ordered a second time because a later
save shows it otherwise: that was the person.
"""

from __future__ import annotations

from ..responder import Responder
from . import prompts
from .roster import HEAD


class SeatResponder(Responder):
    def __init__(self, *args, **kw):
        # unit orders go out alone: there is no AI to steer the same way
        super().__init__(*args, **{**kw, "front_pair": False, "person": None})
        if self.fronts is not None:
            self.fronts.controller.hold_hours = 0        # no ordering back

    def system_text(self, role: str) -> str:
        return prompts.member_text(self.crew, HEAD)

    # --- what the person does themselves ---------------------------------------------------------

    def chat_turn(self):
        return None

    def start_chat(self):
        return self

    def warm(self) -> None:
        pass

    def _may_speak(self, reserved: bool = False) -> bool:
        return False

    # --- no planner: its work is the chief of staff's --------------------------------------------

    def queue_plan(self, reason: str, reply_to=(), alerts=(), reviews=()) -> None:
        from ..responder import GAME_NEWS

        if alerts:
            self.crew.route(reason, list(alerts), whole=not reason.startswith(GAME_NEWS))
            return
        lane = self.crew.lanes.get(HEAD)
        if lane is not None and reason:
            lane.offer(reason)

    # --- holds against an AI that is not there, and against the person ---------------------------

    def _nothing(self):
        return None

    raid_hold_tick = ai_filter_tick = request_tick = project_hold_tick = standing_tick = _nothing
