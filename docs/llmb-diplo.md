# The `diplo` line: diplomacy the mod reports as it happens (#391, #390)

Rehearsal 5 (12-18) showed the mod reporting almost none of the world's diplomacy: one faction
join line for about 14 Axis joins, no peace conference, and no guarantee, pact, access or
lend-lease at all (1.20 has no on_action for them). #390 adds mod lines for these. The harness
reads them with `world_news.parse` (src/hoi4_harness/world_news.py) and shows them in the World
news section of every prompt (chat, quick, plan, speak) and in the speak turn's news. This page is
the contract between the two: print exactly this and the harness reads it.

## Format

```
LLMB|v5|diplo|k=<kind>|tag=<X>|other=<Y>|on=<0 or 1>
```

- `k`: one of the kinds below. A kind the harness does not know is ignored.
- `tag`: the country that acts (ROOT where an on_action has one). Three characters, upper case.
- `other`: the other country. It can be left out only where the table says so.
- `on`: `1` when the relation starts (or the conference opens, the pocket forms), `0` when it
  ends. Left out, it reads as `1`.
- Optional `for=<TAG>`: when present, only the harness country named reads the line (the
  `declare` line's convention for a mod with several AI countries). Leave it out when every
  harness country should hear it.
- Optional `why=war` on a `guarantee` line with `on=0`: the guaranteed country is at war with
  the guarantor, so the guarantee is void. A guarantee that ends because the guaranteed country
  joined the guarantor's faction prints no line (the `faction_join` line says it; rehearsal 6,
  #396). A bare `on=0` is any other ending.
- Optional `ally=1` on a `nap` line with `on=1`: the two were already in one faction or at war
  together when the pact was seen, so it changes nothing (FRA-POL on 1939.09.03, #396).
- Lines from a watched country's weekly poll carry the poll's date, up to six days after the
  change; the harness country's own relations are polled daily.
- Any other field (`detail=...`) is ignored. A field the game left unexpanded (`[FROM.GetTag]`) is
  treated as missing.
- The engine's own `[HH:MM:SS][Y.M.D.H]: ` stamp in front gives the game day; no `date=` field
  is needed.

## Kinds

| `k` | `tag` / `other` | on=1 reads | on=0 reads |
|---|---|---|---|
| `guarantee` | guarantor / guaranteed | X guaranteed Y's independence | X's guarantee of Y ended |
| `nap` | either / the other | X and Y signed a non-aggression pact | the non-aggression pact of X and Y ended |
| `access` | gets access / gives it | X got military access through Y | X lost its military access through Y |
| `lendlease` | sender / receiver | X is sending lend-lease to Y | X stopped its lend-lease to Y |
| `faction_join` | joiner / faction leader | X joined Y's faction | X left Y's faction |
| `faction_create` | leader / first member (`other` optional) | X created a faction (with Y) | X's faction was dissolved |
| `faction_leave` | leaver / faction leader | X left Y's faction | (same) |
| `peace` | a winner / a loser | peace conference began: X (a winner) and Y (a loser) | peace conference ended: ... |
| `supply_low` | the country (`other` optional) | X's army is short of supply | X's army is supplied again |
| `encircled` | the country whose units are cut off (`other` optional: who did it) | X has units encircled | X's encircled units are free or gone |
| `at_peace` | the country that is at war with nobody now (on_peace; no `other`) | X made peace: at war with nobody now | (same) |
| `war` | the attacker's side / the defender's (on_war_relation_added) | the war ledger's "X and Y at war (X on the attacking side)" | (never printed) |
| `government` | the country (no `other`; fields `party`, `ideology`) | X changed its ruling party: P (I) now governs | (never printed) |

`war` and `government` are world-wide (parity wave 4a; `llm_bridge_world_on_actions.txt`).
`war` prints every war pair that evt kind 21 does not (no harness country on either side or at
war with either), so each pair prints once; the harness reads it as evt 21: the war ledger lists
it among the wars between other countries, or as a country fighting our enemies, and the World
news section leaves it out. `government` prints for every country; its item replaces evt 38's
(which names no party) for the same country and day. Neither makes a speak note.

The same file logs a probe line, not a `diplo` one, from the undocumented
`on_become_faction_member` (parity D9): `LLMB|v5|probe|k=on_become_faction_member|root=X|from=Y`.
Nothing reads it; it is there to learn from a live log whether the hook fires.

The harness's own country reads as "you" in these texts ("you got military access through HUN").

## How the harness ranks them

The World news section shows at most 14 items per prompt, most important first, and gives a count
of the rest by kind. Faction changes and peace conferences come first, then guarantees and pacts
(and access touching the AI country), then access and lend-lease elsewhere. Low supply and
encirclement rank with faction changes when they are about the AI's own country, and low
otherwise. Faction joins, pacts and guarantees are key events: they can wake a turn to speak
first (`initiative._KEY_NOTE`).

Print a line when the relation changes (it starts or ends), not on every check. The harness
keeps one item per `k`, `tag` and `other`: a line in the same state again is not news, and a
line in the other state replaces the item (`supplied again` replaces `short of supply`). So a
weekly `supply_low` check that logs every week costs nothing, but logs no "since when" either.

The war ledger (the State of the war's "Wars between other countries" line) also reads two of
them: `peace` with `on=0` ends the war of its two countries, and `at_peace` (1.20's `on_peace`,
ROOT the country) ends every war between others that country was in. Without them a white peace
between two other countries is not seen, and the war stays listed from when it began.

The same text again within three game days is one item. A line stamped more than a day before
the newest one read means a save was loaded, so items after that day are dropped.

## Examples (the parser's tests use these)

```
[15:12:23][1942.06.04.03]: LLMB|v5|diplo|k=faction_join|tag=HUN|other=GER|on=1
[14:55:10][1940.06.30.01]: LLMB|v5|diplo|k=guarantee|tag=ENG|other=ROM|on=1
[14:58:00][1940.11.20.02]: LLMB|v5|diplo|k=access|tag=GER|other=HUN|on=1
[15:03:00][1941.07.01.12]: LLMB|v5|diplo|k=lendlease|tag=USA|other=ENG|on=1
[14:50:04][1939.10.25.01]: LLMB|v5|diplo|k=peace|tag=GER|other=POL|on=1
[15:05:00][1941.09.30.06]: LLMB|v5|diplo|k=encircled|tag=GER|other=SOV|on=1
```
