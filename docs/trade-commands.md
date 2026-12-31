# Trade by hand (#1244)

`trade_resource` buys a resource from a named country, changes how much, or ends the deal, by posting
`CCreateTradeCommand`, the command the trade screen's button posts. Before it, only the game's AI
traded for an LLM country.

**The layout is `static`**: read from hoi4.exe 1.20.2.1 as a file, checked by
`cmdmap.check_layouts`, and not posted into a game. The order is offered only with
`trade=command,unproven=trade` and the command DLL, until a rig run has read the effect back.

## The order

- `resource`, `country` (the seller), `amount`: the units the deal is to have in all, not a
  difference. 0 ends it.
- An amount that is not whole factories is rounded up to them (a civilian factory buys 1 / `cic` of
  common/resources, 8 units in vanilla), and the answer says so.
- The answer names the civilian factories, land or sea, the least number of convoys, and the balance
  before and after.

The game sets the price: Execute lends the seller the civilian factories, as for a click.

## What is refused before posting

The command's own check (0x16e2d40) asks only that both countries exist and the resource is real.
Everything else the trade screen refuses in the window (0x1d532f0, 0x1d4eb60), so the route checks it
against a save asked for now:

| Refused | Read from |
| --- | --- |
| Automatic Importing is on (`TRADE_AUTO_IMPORT_BLOCKS_PROPOSE`) | own `resources.auto_import_enabled` |
| at war with the seller | every `war_relation` |
| an embargo, either way | every `embargo` |
| no route | the seller's `resources.delivery_routes.<buyer>` (`type` 1 land, 2 sea, none: no route) |
| nothing, or less than asked, on offer | the seller's `to_export` less `exported`, plus the own deal |
| too few free civilian factories | `llmb_trade_civ`, which the mod writes each day |
| by sea with fewer convoys than the units need at the least | own `convoys` |

Three limits:

- **The amount on offer is a minimum.** The screen gives a buyer the larger of what is unsold and its
  influence share of the exports (0xd10f70). The share is not in the save, so only what is unsold is
  offered.
- **Very low trade influence is not checked** (`TRADE_IS_LOW_INFLUANCE`, zero or below): it is not in
  the save. The game removes such a deal itself (0xd833e0), and the follow-up says it is gone.
- **Convoys**: the screen does not block on them, it only shows an estimate. The route refuses only when
  the country has fewer in all than the units need over the shortest way.

`num_of_civilian_factories_available_for_projects` is the number the trade screen compares with: its
function (0x40d060) and the screen (0x1d4eb60) call the same 0xede740. The similarly named
`num_of_available_civilian_factories` (0x40cf30) also takes off the factories construction is using now,
which a trade may take from it.

## The command

Factory 0x16e26f0, size 0x40, vtable 0x2a6c508, constructor with arguments 0x16e2000.

| Offset | What |
| --- | --- |
| +0x28 | the buyer's tag index |
| +0x2c | the seller's tag index |
| +0x30 | the resource object, found as the command's Read (0x16e2f50) finds it: 0xb17d00(0x1f1ae0(), symbol) |
| +0x38 | the units |

Execute (0x16e29f0) calls 0xd19050(seller, buyer, resource, units): a running deal with 0 is removed, a
running deal with another amount is changed and keeps its date, and no deal is made new. No DLL change
was needed: the generic factory recipe posts it.

## The game's AI undoes some trades

The interior minister of a country no human plays (0x139e690) reviews its imports on every second
update (0x139ab50, called at 0x139e91f). With the same command it:

- ends a deal that has no route, whose convoy efficiency is under 0.4
  (`MIN_CONVOY_EFFICIENCY_TO_CANCEL_TRADES`) or that delivers under 0.8 of its units
  (`MIN_DELIVERED_TRADE_FRACTION`);
- trims or ends imports while the balance is one factory's lot or more above zero, by whole lots. For
  oil it allows for the fuel need too.

So a purchase that covers a shortage should stand, and a reserve will not. The order says this, and an
answer whose purchase leaves a lot or more to spare says it again. The route keeps each purchase in
`<run>/<TAG>_trade_orders.json` and compares it with later saves; one that is smaller or gone is told to
the LLM once, with the reason the save shows (war, embargo, no route) or the trade review.

Holding the review off is not built (#1333): it needs a second held call in the DLL.

## Automatic Importing is not offered

Its daily run (0x1a09510) and rebuild (0x1a08050) return at once when no human plays the country
(0x749210). The switch, the budget, the priorities, the accepted shortages and "run now" would store a
setting with no effect for an LLM country. Nothing but that run, the window and the save writer was
found to read the two fuel options. View `auto_importing` shows them and says so.

## What the LLM sees

View `trade`: per resource produced, imported, exported, needed and the balance; the deals running both
ways with their civilian factories and convoys; free civilian factories; and who can sell what is short.
`id=<resource>` lists the sellers of one resource, and who has some but cannot sell it, with the reason.
From the save.

## The rig run that would prove it

Orders go through the LLM country's `order-probe.jsonl`, so no launch script is needed.

1. A country with a shortage of less than one lot that somebody sells, and a free civilian factory. Buy
   one lot. Pass: the next save has the seller's `export` block with the buyer, the resource, and
   `required_cic` 1, and `llmb_trade_civ` is one lower the day after.
2. In the same game buy two lots of a resource with a balance of 0 or more. Pass: posted, and the answer
   names the risk.
3. Change the first deal, then end one with 0. Pass: the save shows each.
4. A save about every two game days for 14 days. Record on which each deal was cut. Pass: the deal of
   step 1 stands, and the cut of step 2 was told to the LLM.
5. Order from a country at war with the buyer. Pass: refused, nothing posted.
