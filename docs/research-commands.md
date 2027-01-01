# Direct research (#1089)

`set_research` puts a technology in one of the country's research slots by posting
`CSetResearchCommand`, the command a click in the research screen posts. Before it, an LLM country
could only name a technology for the game's AI to take when a slot freed (`steer_research`).

**The layout is `confirmed`**: read from hoi4.exe 1.20.2.1, checked by `cmdmap.check_layouts`, and marked so
for the live check. Seen live on 2026-12-30: a technology changed in its slot and gaining points in three later saves, and one the screen would not offer refused by the game ([live-order-checks.md](live-order-checks.md)). The order is offered with
`research=command` (the default profile) and the command DLL.

## The order

- `technology`; `slot` from 1 (view `research_slots` lists them in order), or the first empty one;
  `use_bonus`, true by default.
- Naming a busy slot changes it. With no slot named and none empty, it is refused with what runs in
  each.
- Refused from a save asked for now, before anything is posted: a technology the playset does not
  have, one researched, under way, locked or excluded, and a slot the country does not have. The
  engine's own check decides the rest.
- The answer says the slot, what it replaced, the points needed today and the bonuses that apply.

Not carried: emptying a slot, paying experience for a technology (`use_experience` is always 0,
`CUnlockResearchCommand` is not laid out), assigning a design team (row X7), and taking an
exclusive alternative over one under way (`CSetXORResearchCommand`, row R2).

## The command

`ctor(obj, &country, technology, slot, use_experience, limited_use_bonus, quiet)`, 0x11d7ee0, a leaf;
factory 0x11e06a0, size 0x40, vtable 0x2a1df68. The names are the tokens its own Read (0x1200f00) and
Write (0x1204970) use.

| Offset | Token | What |
| --- | --- | --- |
| +0x28 | `country` | the tag index |
| +0x30 | `technology` | the `CTechnology` object |
| +0x38 | `research_slot` | the slot, from 0 |
| +0x3c | `use_experience` | pay the technology's experience cost, where it has one |
| +0x3d | `limited_use_bonus` | take the research bonuses that apply; the factory's default is 1 |
| +0x3e | `skip_research_view_auto_open` | the interface only |

**The object.** Read calls 0xb22720(0x33bf40(), name) with the name as an MSVC `std::string`. An
unknown name gives the database's null technology (the byte at +0x40 is 0), and Execute with that
one empties the slot. The DLL finds the object the same way and refuses the null one, so a wrong
name can never clear a slot.

**Validity** (0x11fa450): the slot exists, the country exists, the game's can-research test 0xf5ac40
passes, and the experience is there when `use_experience` is set. A busy slot is allowed.

**Execute** (0x11ed750): 0xf65490 sets the slot, moves the days the slot had saved to the new
technology, and takes the bonuses.

## Does the game's AI replace the pick?

No. The AI's research minister (0x13a59a0) walks the country's slots and skips each one that has a
technology in it (`[slot+0x18] != 0`, 0x13a5bac). It posts only for the empty ones, with this same
command (0x2c34d0 -> 0x2b6be0). So a pick stands until it is researched, and research is not taken
from the AI as a whole: it fills a slot the moment it empties. What comes after a pick is therefore
`steer_research` (named ahead), or `set_research` on the busy slot after the AI has filled it.

## The ahead-of-time cost

The engine counts by days, not whole years (0xb23d60, 0xb24490):

    points = research_cost x 110 x (1 + 2 x days until 1 January of its year / 365)

less the years a bonus takes off (`ahead_reduction`), and the need falls as the date approaches. View
`tech` id=technology shows it as the screen does (`years_ahead`, `ahead_penalty`,
`points_needed_today`), and the days left in `research_slots` count it. Both used whole years, or
nothing, before. The save's `points_factor` is the points a day with bonuses, without this penalty.

## The rig run that would prove it

`scripts/researchprobe.py` posts through the same route as the LLM's order and prints the slots
from a save. No click is needed.

1. A start with an AI-run country that has at least two slots. `show`, then `set` an open technology
   in a busy slot, then `show`. Pass: that slot, and no other, holds the technology.
2. `set` a technology ahead of its time that a bonus applies to. Pass: the bonus shows `claim` in the
   save, and the points a day in `show` are higher than without it.
3. Run the game 40 days with the AI running the country. Pass: the picks of steps 1 and 2 are still
   in their slots (or researched).
4. `set` a researched and a locked technology. Pass: refused, the slots unchanged.
5. Compare the screen's days for the technology of step 2, if a person is looking, with
   `days_left`.
