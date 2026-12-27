"""One owner sweep per game session, asked for by the harness (#1169).

The mod prints every state's owner and controller (``ownbegin`` / ``own`` / ``ownend``,
llm_bridge_live.txt) when the global flag ``llmb_owner_sweep`` is set: after a peace conference,
an annexation, a civil war's end or a release (llm_bridge_on_actions.txt). Nothing in the game
tells a load apart from a running game, so the sweep after a load came from a flag the save
keeps, ``llmb_owner_swept``, and a save that had been swept once (every prepared start save, e.g.
KX_1936_HAI) was never swept again (livechecks P9: no own lines).

Now the harness asks. Each responder, once its live channel is attached, posts ``owner_sweep``
with a token for the game process (its pid and creation time). The leaf sets the sweep flag only
when the game's ``global.llmb_sweep_token`` differs, and stores the token. So:

* several LLM countries in one game post the same token: the first sets the flag, the rest find
  the token stored and do nothing; one sweep;
* a responder that restarts mid-session posts the same token again: nothing;
* a save from another session (or from before this session's sweep) carries an older token or
  none, which a load restores: the next post sweeps once;
* each responder posts again after it sees a reload (the probe's date going back,
  ``SurfaceState.rewinds``): a save written after this session's sweep keeps this session's
  token, so that reload is not swept again, and the reader keeps the save it loaded with the
  changes since on top (live_front.py).

A sweep is one ``own`` line per state: about 1,081 lines on vanilla 1.20 and 1,371 on
KaiserreduX (history/states), in one tick, the same as the sweep a peace conference already prints.
"""

from __future__ import annotations

import zlib

#: The token's range: a mailbox value cell carries 0..mb_ops.MAX_VALUE; 0 means "none".
TOKEN_MAX = 1_999_999
#: Where the game keeps the token of the last sweep the harness asked for (saved with the game).
TOKEN_VAR = "global.llmb_sweep_token"
#: The installed op's name (mb_ops names a domain op ``<module>.<name>``).
OP = "owner_sweep.owner_sweep"


def token(session) -> int | None:
    """The game process's token, the same for every responder attached to it: None before a
    channel is attached."""
    mem = getattr(session, "mem", None)
    pid = getattr(mem, "pid", None)
    if not pid:
        return None
    created = getattr(mem, "create_time", None)
    return zlib.crc32(f"{int(pid)}-{created}".encode()) % TOKEN_MAX + 1


class _SweepOp:
    """A LiveOp-shaped op: the token rides in its cell (value table), one leaf for all tokens.
    No order kind carries it (the harness posts it)."""

    name = "owner_sweep"
    repeat = None
    order = ""
    cost = None
    tables: tuple = ()
    routes = ()

    @property
    def args_schema(self) -> tuple:
        from .mb_ops import VALUE_TABLE, Arg

        return (Arg("token", VALUE_TABLE, TOKEN_MAX),)

    @staticmethod
    def effect_body(tag: str, args: dict) -> str:
        # check_variable and set_variable (triggers/effects_documentation.md) compare and copy
        # one variable to another; llmb_mb_a0 is the cell the token rides in.
        return (f"if = {{ limit = {{ NOT = {{ check_variable = {{ {TOKEN_VAR} = llmb_mb_a0 }} }} }} "
                f"set_variable = {{ {TOKEN_VAR} = llmb_mb_a0 }} set_global_flag = llmb_owner_sweep }}")


LIVE_OPS = [_SweepOp()]


class Requester:
    """The responder's side: post once per channel attachment and once after each reload it
    sees. What makes it one sweep per session is the game's stored token, not this object, so a
    restarted responder (a new Requester) posting again changes nothing."""

    def __init__(self):
        self.sent: tuple[int, int] | None = None

    def tick(self, delivery, rewinds: int = 0) -> bool:
        """Queue the post when it is due; True when one was queued."""
        session = getattr(delivery, "session", None)
        value = token(session)
        if value is None or self.sent == (value, rewinds):
            return False
        item = delivery.probe(OP, {"token": value}, f"owner_sweep|{value}|{rewinds}")
        if item is None:
            return False
        self.sent = (value, rewinds)
        return True
