# Team play: a country run by several models, or by you with models under you

Status: built after v1, not proven in a live game. Everything below is an option; one model per
country stays the default, and a session without `--team` or `--delegate` runs the code it ran
before. What was [checked offline](#checked-offline), the [live checks](#live-checks) still to be made and
what is [not known](#not-known-without-a-live-game) are at the end.

## The standard setup

One model plans and leads, and three others each run a part of the country:

    hoi4-harness play-ai --me ENG --ai GER --team GER=standard
    hoi4-harness play-ai --me ENG --ai GER --delegate standard

The first is for a country a model plays:

| Who | Runs |
|---|---|
| head | the country's course, the clock, and anything not given out; sets the others' goals and settles what they disagree on |
| war | armies, templates, doctrines, air force, raids, navy, intelligence |
| diplomat | diplomacy, laws and advisors, events, national focus |
| economy | production, construction, research, trade, special projects |

The second is for your own country: models look after the air force, the navy, intelligence and the economy.
You keep the army, politics, diplomacy, the focus tree, raids and nuclear strikes, and the strategy. Write
`take back navy` in the chat and it is yours again, at once.

Good to know:

- **Your helpers start with what works today**, which is intelligence and construction. The air force, the navy,
  production, research, trade and projects wait until their commands are proven in a live game. Until then they
  stay yours, and the start says so. Nothing has to be changed when they open.
- **The diplomat does not write the chat.** What a country says to you and to other countries comes from its chat
  model, as with one model, and a talk that needs a decision goes to the head. The diplomat orders (requests,
  guarantees, laws, focuses) and asks the head when something has to be said. Questions the game puts with a
  deadline (an event, the next focus, an incoming request) are still answered by the decision desk.
- **The models.** The members that decide run on the planning model (`--model`, Sonnet), the chat on the chat model
  (`--chat-model`, Haiku). `--role-model team_economy=haiku` changes one, `--role-model team=haiku` all three.
- **Use it for one country.** In a war a second one brings the model slots to their limit; see
  [what it costs](#what-it-costs). `--team standard` without a country gives every model's country a team: then add
  `--team-turns 2`.
- In the Play window: "Who plays an AI country: Standard team" and "Your country: Standard helpers".

Who is in it stands in one file, `src/hoi4_harness/data/team_standard.json`. Defining roles of your own in such a
file is designed in #1596 and not built; until then a list does it: `--team GER=war=fronts+micro+air,politics`.

Why four and not seven: every member is one more model process, more turns and more tokens, and all countries
share the model slots. Why the whole war in one hand: a landing needs the fleet, the wings and the divisions at the
same time, and asking each other for them costs a turn each way.

## Other setups

Two ways to use it:

- **A model's country as a team.** `play-ai --me ENG --ai GER --team GER=full`: a head sets the
  country's goals; an army, air, navy, intelligence, politics and economy model each run their area.
- **Your country with delegates.** `play-ai --me ENG --ai GER --delegate air,navy`: models run your
  air force and navy, you play the rest, and you can take either back at any moment.

Both run on the same parts, in `src/hoi4_harness/team/`.

## Roles

The [control profile](control-levels.md) already cuts a country into areas, and the harness already
knows for each order which area it belongs to. Team play uses those areas as they are. A member owns
whole areas, and an area has exactly one owner at a time.

| Member | Areas | Why there |
|---|---|---|
| head | `strategy`, `timing`, and any area nobody was given | the country's course and the clock are not a specialist's |
| army | `fronts`, `micro`, `templates`, `doctrines` | one writer for the divisions and what they are |
| air | `air`, `raids` | raids fly |
| navy | `navy` | |
| intelligence | `intelligence` | |
| politics | `politics`, `diplomacy`, `events`, `focus` | all four spend political power on the country's direction |
| economy | `production`, `construction`, `research`, `trade`, `projects` | factories, slots and resources are one budget; splitting them needs an arbiter for every line |

That is `--team GER=full`; the [standard setup](#the-standard-setup) joins them into three.
`--team GER=air,navy` makes only those two; the head keeps the rest, exactly as the single model
does today. `--team GER=war=fronts+micro+air+navy` makes one member of your own. The head **is**
today's planner session with one more tool, so a team with no members is today's game.

`doctrines` is one area though three services want it. It sits with the army; the air and naval
chiefs ask for what they want (see "How they talk"), or it can be given to someone else.

## How the head's goals reach the others

The head writes goals with the `team` tool, one per member: a text, an optional date, an optional
priority. They are the head's own words. The harness does not write goals and does not suggest any.

- A goal is stored with a number and the game date, and wakes that member (not the others).
- Each member's prompt starts with its goal as it stands now, then what it may spend, then requests
  waiting for it, then its alerts, then the shared picture of the world.
- A member may object once per goal (`object`, with its reason). The head answers or the goal stands
  at the deadline.
- Without a goal a member runs its area as it sees fit. No goal is not a reason to wait.

The head overrules a member in one of three ways, all enforced in code:

1. `overrule` with a new goal: the member's turn in progress loses its right to order (its orders are
   refused as "overruled") and it is woken with the new goal.
2. `cancel` of one order or rule: a queued order is taken out of the queue, a standing rule dropped.
3. `take` an area until a date: the head becomes its owner, the member is told, and `give` or the
   date returns it. There is still one writer.

## How they talk

Members do not chat. They send **requests**: from, to, what, why, wanted by which date. A request is
answered `yes`, `no` (with a reason) or with a counter-offer, once. If the asker does not accept a
`no` it may appeal to the head, once. The head's ruling is final and the same request cannot be made
again for 30 game days.

Bounds, all in code (`talk.py`): 3 new requests a turn, 6 open per member, one answer, one appeal,
400 characters each. Every request has a deadline in game days (default 14) **and** in wall time
(10 minutes), so a paused game does not keep one open. At the deadline the default applies and both
sides are told: an unanswered request is `no`; an unanswered appeal leaves the `no`; an unanswered
objection leaves the goal; an unanswered dispute over a reserved resource leaves it with whoever
reserved it first. Nobody ever waits inside a turn for somebody else, so there is nothing to deadlock.

A request to do something in the other's area is carried out by the owner. A `yes` does not order
anything by itself; the asker sees what the owner then ordered and what became of it.

## Shared resources

| Resource | Who spends it | Enforced how |
|---|---|---|
| political power | politics, head, sometimes economy and intelligence | priced orders are checked against stock less what is reserved or already on its way |
| command power | army, air, raids, decisions | same |
| army, navy, air experience | army (doctrines, templates), economy (designs), navy, air | same |
| civilian factories | economy (construction, trade), intelligence (agency) | same for priced orders; the split inside the economy is its owner's |
| fuel | navy, air, army | the head can set a floor: below it, only the members the head names may start missions that burn fuel |
| manpower, equipment | army, air, navy | no order spends them directly, so they are the head's word (a floor works for template changes, which draw both) |
| operatives | intelligence only | one owner |
| wings, fleets, divisions, factories lines | their area's owner | one writer per object: an order on an object someone else changed since the turn's picture is refused |

Rules (`budget.py`):

- **Free pool, first come first served** by default. An order is admitted when stock, less open
  reservations of *others*, less orders already on their way, covers its price.
- A member may **reserve** an amount for a purpose until a date (at most half the stock per member
  unless the head allows more). A reservation that does not fit is a dispute: the head decides, and
  by default the earlier reservation stands.
- The head may set **shares** (percent per member) and **floors** (nobody goes below).
- The check and the note "this order is taking 150" happen under one lock, before the order leaves.
  Two members asking in the same millisecond are served one after the other; the second is told what
  is left and who holds the rest.
- Where the harness does not know a price it says so in the journal and lets the game's own price
  check decide. It never invents one.

The stock is the game's own number: the daily political power line, and the newest save for the
rest. The game still charges the real price at the button; the budget only decides who may press.

## The gate

Every order goes through `baked.Delivery.deliver` or a command route. With a team, both pass
`gate.Gate`, whoever sends it: a model's turn, a standing rule that fires, the decision desk, the
front desk, a re-post. In this order it checks:

1. **Ownership.** The author owns the order's area now. A rule's author is the member who wrote it.
2. **Right to order.** The turn was not overruled, its area not taken back or moved, its member not
   replaced after hanging (each of these raises the area's *epoch*; a turn carries the epochs it began
   with).
3. **Timeline.** No save was loaded since the turn began.
4. **Staleness.** The turn's picture is not older than the area's limit (30 game days for units,
   wings and fleets, 60 for spies, raids and diplomacy, 90 for the rest), and the object was not
   changed by someone else since.
5. **Repeat.** The same order by the same member is not already on its way.
6. **The person.** In a person's country: the object was not just changed by hand.
7. **Budget.**

A refusal never reaches the game; the member reads why, and it is in the journal. An admitted order is
written to the ledger **before** it is sent.

### An order's life

`accepted -> queued -> posting -> posted -> shown`, or `refused`, `failed`, `cancelled`, `superseded`,
`unknown`. `posted` means the game acknowledged it; only a later save makes it `shown`, and members
are told the difference. For kinds without a save check the member is told exactly that.

`posting` is on disk before the write to the game. If the harness dies between the two, the next start
finds `posting`, marks the order `unknown` and does **not** send it again: the member is told it may or
may not have arrived and to look at the next save. Orders still `queued` are sent as usual after a
restart, once, if they still pass the gate.

## Who is woken

An alert goes to the owner of its area at once (`routing.py`, a table from alert kind to area). The
head gets only what is the head's (wars, peace, factions, nukes, anything unknown). Severity 3 also
reaches the owners of the other areas involved: a landing wakes the army and the navy.

- **Urgent**: with the clock held for urgent alerts (`--pause urgent`), the existing urgent lane makes
  the short turn *as the owner* of the alert, and the owner gets the follow-up. Without a hold (a
  person plays), the owner's own turn starts at once, or directly after the one it is in.
- **Ordinary**: a member's news gathers until its last ordinary turn is 14 game days old in war, 30 in
  peace.
- **Asked for** (new goal, request, answer, the person's line): the next turn starts at once.
- A member with nothing does not run. After 90 quiet game days (180 in peace) it gets one look at its
  area.
- A country has a ceiling of ordinary turns per game month (`--team-turns`, default 6). Past it,
  ordinary news waits for the next month; urgent alerts and the person's lines do not count.

All members read the same world folder, prepared once.

## Your country: delegating and taking back

What works for a model's country does not all work for yours. Most `steer` orders change what the
*game's AI* wants, and the game's AI does not run your country, so they would do nothing. A delegate
in your country gets only orders that press the button itself: script effects at the screen's price,
and the command DLL's screen commands. `seat.py` lists every order kind as one or the other, and a test
fails when a new kind is in neither list.

What is open today, as `hoi4-harness team --areas` prints it:

| Area | Can it be delegated? |
|---|---|
| politics | yes: laws, advisors, decisions |
| diplomacy | partly: guarantees, embargoes, recalls, leaving or closing a faction; treaties, requests and wars wait for the DLL's diplomacy commands |
| doctrines, construction | yes, by script at the screen's price |
| intelligence, raids | yes, with the command DLL |
| army (`fronts`, `micro`) | partly, with the command DLL: moving divisions and pulling them back. Starting, stopping and pacing your plans is built and waits for its live check, see [the army](#the-army) |
| focus, events, research, production, templates, trade, navy, air, projects | not yet: their commands have not been proven in a live game. `unproven=` opens one for a test |
| strategy, timing | no: the first is AI steering, and the clock is yours |

An area is open when its commands' layouts are confirmed **and** the project's own list of unproven areas
(`control_profile.UNPROVEN`) no longer names it.

The harness works this out at start from the same gates everything else uses (`postable.py`), so when an
area is proven live it becomes available without a change here.

**An area that is not available is shown as not available, with the reason.** The setup window lists every
area; one that cannot run has its box greyed out and says why beside it, for example "Air force: not
available yet. Its commands have not been proven in a live game." or "The clock: always yours." It is never
hidden and never ticked by itself. The same words come from `hoi4-harness team --areas`, from `give air` in
the chat, and from `--delegate air`. `--delegate` starts with what a member can run and says what stays
yours ("Yours to run: ..."); it refuses to start when nothing of it can be run, or when an area you named
yourself (`x=air+navy`) cannot. If a release ships with an
area's gate still closed, that is what everybody sees until the gate opens. `unproven=air` in the control
profile opens it for a test, and the window then says "being tested" instead of offering it as finished.

**To delegate:** the setup window ("Let a model run part of my country"), `--delegate air,navy`, or in
the chat to your staff: `give navy`.
**To take back:** in the chat to anyone in your staff: `take back air` (or `take air`), or
`hoi4-harness team --take air`. No model reads this line; the harness acts on it within a second:

1. the area's epoch goes up, so every order of a turn in progress is refused from then on;
2. queued orders of that area leave the queue; standing rules, claims that are re-posted and front
   intents are dropped; clock holds end; desk questions of that area are forgotten;
3. an order already written to the game cannot be recalled. You are told which one it was, and which one
   may or may not have arrived.

An order without a model behind it (the front desk's re-posts, the decision desk) is refused in an area of
yours too. What you took back stays yours after a restart, and the new session says so once.

### The army

The game's AI does not run your armies, but your own battle plans do run by themselves: an army with a
front line holds it, and an executed plan advances without anybody's AI. So an army delegate does not need
to imitate the AI. It needs what you do with the plan buttons. What there is, read from the code and
`cmd_layouts.json`:

| What an army chief does | Command | Today |
|---|---|---|
| send divisions to another state by rail | `CStrategicRedeploymentCommand` | works: posted and seen in a save |
| march divisions to the next state | `CMoveCommand` | works: same |
| pull divisions back from a salient | the same two, `front_intent pull_back` | works |
| buy doctrines | script, at the price | works by script, not seen live for a person's country |
| change templates | `set_template` (DLL) | built, unproven |
| start or stop a drawn plan | `COrderExecuteCommand` | **built** (`army_plan`, `plancmd.py`), never posted: waits for its [live check](#live-checks) |
| careful, balanced, rush | `CSetOrderGroupExecutionTypeCommand` | **built**, the same |
| put divisions into an army | `COrderAssignCommand` | layout read, guarded builder exists (`orderassign.py`), never posted |
| make a new army | `COrderGroupCommand` | layout read, guarded builder exists (`ordergroup.py`); an earlier wrong layout crashed the game, the corrected one is not confirmed |
| take divisions off a plan, stop a march, support an attack | `COrderUnassignCommand`, `CCancelMovementCommand`, `CSupportAttackCommand` | layouts read, never posted |
| draw a front line, a fallback line, an offensive arrow, delete a plan | `COrderNewFrontCommand`, `COrderNewFallbackCommand`, `COrderSetPathCommand`, `COrderDeleteCommand` | constructors located, no layouts |
| appoint a general or field marshal | `CSetArmyLeaderCommand` | no layout |
| train and deploy divisions, naval invasions, paradrops | their own families | not read |

`adapters/armies.py` and `adapters/battle_plans.py` do draw plans and assign armies, but by mouse and
keyboard. The harness must never send those, so they cannot be used here.

**An army delegate today** can shift N divisions from one state to another and pull divisions out, and choose
doctrines. That is a reserve manager, not an army commander, and the setup window says so in those words. Two
things differ from a model's country. The steering that normally goes out beside each unit order is left out,
because there is no AI to steer (`FrontDesk(pair=False)`). And a division that is on one of your plans
goes back to it when its march ends, as it does when you move it by hand, so the delegate is told to use
divisions that are on no plan, or that you gave it. Neither has been seen live on a person's country.

**What is missing, in order of worth.** Sizes are compared with work already in the repo.

1. *Run your plans* (execute, stop, pace; #1383). You draw, the delegate decides when and how hard to push.
   **Built**, no DLL change: `army_plan {army, do: start|stop|careful|balanced|rush}`. Reading the executable
   answered what was open: the command names the army, then the plan by its `instance_id` (0: every plan of
   the army), then 1 to start or 0 to stop ([unit-commands.md](unit-commands.md)). The next save shows it: a
   running plan has `can_execute=1`, the army its `execution_type`. An army without a plan is refused, and
   one that a field marshal's plan covers is pointed at that group. Refused until both layouts are
   confirmed, unless the profile says `unproven=fronts`.
2. *Own its divisions* (#1384; assign, unassign, new army, cancel a march). Four commands, two with guarded
   builders. About the size of the intelligence route and one rig session. The crash history makes the rig session the
   risk, not the code. No DLL change expected.
3. *Draw its own plans* (#1385; front, fallback, offensive, delete). Four commands whose constructors take live
   objects and province lists. First an offline reading of each, then layouts. The present recipe carries fifteen
   entries, so a long line may need a larger one, which **would** be a DLL change. About the size of the raid
   route with its planning (`raid_plan.py`, 1164 lines) and two rig sessions.
4. *Generals* (#1386). One command, small, one rig check.
5. *Training, invasions, paradrops.* Not read; each is a piece of its own.

With 1 and 2 a delegate can run a front you drew. With 3 it can run an army alone. 2 to 5 are design only,
and DLL work waits for a decision.

### Talking to them, and acting yourself

**To talk to them:** each delegate has a line in the chat panel ("Air force"), and so has the chief of
staff. Only you see these lines. The chief of staff passes on wishes that touch several areas and
settles disputes; you outrank it. It is a member like the others here: in your country there is no planner.

**When you act in a delegated area yourself**, you win. The harness compares each save with the last:
a wing, fleet, production line, research slot, template or law that changed without an order of the
delegate is *yours* for 60 game days. The delegate is told what changed, and its orders on that object
are refused until then, or until you say `leave it to air`. The harness cannot tell your click from
something the game did, so the note says "changed, not by you", never that you did it. This is noticed
at the next save, not in the same second; until then an order on the same object can still cross yours.

## When a part fails

| What | How it is noticed | What happens | What you read |
|---|---|---|---|
| a member hangs | its turn passes its deadline (90 s) plus 30 s | the turn's right to order is withdrawn, its process ended, a new one started | "The air force stopped answering and was started again." |
| a member crashes or errors | the call returns an error or raises | same; retried after 30 s, 60 s, ... up to 15 min, for as long as the game runs | same, once per spell |
| a member answers rubbish | the answer does not parse or every order in it is refused as malformed | asked once more; then counted as a failure | "... gave no usable answer" |
| two failures in a row | counted per member | the head covers the area: it becomes the acting owner; standing rules keep running; given back after the first good turn | "The head is covering the air force." |
| the head hangs, errors or answers rubbish | the same counters | goals, shares and rules stand; requests end by their defaults; members go on; the deputy (army first) also gets the head's urgent alerts | "The head is not answering. The others go on with the last goals." |
| head and a member are both down | both counters | the area's rules keep running, nobody writes new ones | both lines |
| usage limit, login, outage | `llm_status.Health`, as today | every turn waits; rules, the desk's rules and the live queue go on | today's line |
| the harness stops | next start | team state, ledger and queue are read back; turns in progress are void; `posting` orders become `unknown` | "Back after a restart. One order may or may not have gone out: ..." |
| an earlier save is loaded | the log's date goes back | orders, reservations and requests from after that date are void; the goals and shares in force on that date return; every running turn is void | "An earlier save was loaded (...). The team goes on from its goals of ..." |
| the state file is damaged | it does not parse or its shape is wrong | it is set aside, the last good copy is used; without one the team starts with its first setup | "The team's notes were damaged; ..." |
| another game or country's state | campaign and tag are in the file | not read, set aside | nothing: it is a new game |
| the disk refuses a write | the write raises | the order is **not** sent: an order that cannot be noted could be sent twice | "Cannot write the team's notes: orders wait." |

## What is on disk

In the country's run folder: `team_state.json` (areas and their owners, epochs, goals and their history,
shares, floors, reservations, requests; written to a temporary file and renamed, the previous one kept),
`team_orders.jsonl` (the ledger, one line per change of an order), `team.jsonl` (the journal: who did
what, on which goal, what was refused and why). `hoi4-harness team --tag GER` prints the team, and
`--trace <order>` one order's whole story. `team_process.json` names the process that runs the team, so a
second one does not start beside it.

## Attacking the design

What I tried to break, and what changed because of it.

1. *Two members order at the same moment with power for one.* Check and note are one locked step.
2. *Both want one object* (army asks for wings the air chief is moving). One owner per area, plus the
   changed-since check for the member's own urgent turn running beside its ordinary one.
3. *A member finishes a 60 s turn during which the game ran three weeks.* The picture's age is checked;
   limits are per area, because at speed 5 a strict limit would refuse everything.
4. *A member hangs, is replaced, and then answers.* Turns carry an id and epochs; the old turn's orders
   are refused, whatever they say.
5. *Take-back between "admitted" and "posted".* The gate is asked a second time by the queue right before
   the write. What is already in the game's mailbox is named to the person.
6. *Take-back while a conditional rule waits.* Rules carry their author and epoch; they are dropped, and
   one that fires in the same moment meets the gate.
7. *Crash between the write to the game and the note that it was written.* The note comes first, and an
   unsettled one is never repeated. The old queue would have sent it again.
8. *Crash in the middle of writing the state.* Temporary file and rename; the previous file is kept.
9. *An earlier save is loaded while turns run.* The timeline number is in every turn; everything later than
   the loaded date is void. Who owns what is **not** rolled back: it was decided by a person at a desk,
   not by the game.
10. *An earlier save is loaded and the same order is wanted again.* The repeat check looks only at orders of
    this timeline.
11. *The head is dead and two members argue.* Defaults at the deadline, in game time and wall time.
12. *The game is paused for an hour.* Wall-time deadlines.
13. *The head gives an area to a member that is down.* It stays covered until the member has a good turn.
14. *The head overrules and the member overrules back by asking again.* One appeal, then 30 days' silence.
15. *A member floods the others.* Bounds per turn and open at once; surplus is refused, not queued.
16. *A specialist writes a rule that contains another area's order, or drops another's rule.* Every order
    of a rule is checked against its author; only the owner and the head may drop a rule.
17. *A rule outlives its author's ownership.* It moves with the area: the new owner sees it as its own. When
    the person takes the area it is dropped.
18. *Every specialist decides to use its reserve on the same day.* Reservations are counted against the
    stock when made, not when used.
19. *A reservation nobody uses.* It ends at its date, at most 120 game days on.
20. *The person takes the area back twice, or takes back one that is not delegated.* Says so, changes nothing.
21. *The person changes a wing while the delegate's order for it is in the queue.* If the save shows the change
    first, the queue's second check refuses the order. If not, the later one stands in the game, as with two
    people at one keyboard; the next save makes it the person's.
22. *The team's own restart loop burns the shared limit.* Growing pauses, one retry a turn, and a usage
    limit stops all members through the same switch as today.
23. *Members' orders pile up in the live queue.* The per-country rate limit and queue are the ones in use now.
24. *Two harness processes for one country.* The state file names its process; a second one while the first
    lives refuses to start its team and says so.

## What it costs

Measured on the 1936 to 1943 part of the V1-B game (four single-model countries, 96 game months each, from
`usage.jsonl` and `timeline.jsonl`; dollars are what the CLI reports as list price, nothing is billed):

| | GER | SOV | ENG | FRA |
|---|---|---|---|---|
| planning turns per game month | 3.0 | 2.5 | 3.0 | 2.6 |
| tokens per planning turn: cache read / written / out | 398k / 52k / 3.8k | 298k / 41k / 3.1k | 319k / 44k / 3.1k | 289k / 34k / 2.9k |
| all roles, per game month | $0.91 | $0.63 | $0.78 | $0.57 |

Replaying the same games' alerts through the routing table with the pacing above (measured count, on
alerts a single model caused):

| | GER | SOV | ENG | FRA |
|---|---|---|---|---|
| full team, turns per game month | 4.5 | 2.5 | 3.9 | 2.7 |
| against the single model | x1.5 | x1.0 | x1.3 | x1.0 |

Estimated on top, not measured: goals, requests and quiet looks add 0.5 to 1.5 turns a month. A
specialist's prompt should be smaller (its own tools and rules only); 60 to 80 % of a planner turn is a
guess until real turns are counted. Together that makes a full team roughly **1.2 to 2 times** today's
tokens per game month with every member on Sonnet, and about today's with the four quieter members on
Haiku. `--team-turns` is the hard ceiling. A delegate in your own country costs what its area causes:
0.1 to 0.9 turns a month each in the replay.

**The standard setup** (#1596). `scripts/team_replay.py` sends the alerts of a finished game through a roster's
routing and pacing and lays the turns on the four model slots. Ordinary and urgent turns of the head and the
members are counted; goals, requests and quiet looks are not in it. Average of four countries, turns in a real hour:

| | one model | standard | full |
|---|---|---|---|
| 1936 to May 1942, 9 game months an hour (v1-full-0101, 8.3 hours) | 27 | 31 | 36 |
| war, March to August 1942, 8 game months an hour (U1573B, half an hour) | 30 | 59 | 77 |

Tokens are an estimate: today's planning turn in those games (395k read from the cache, 49k written, 3.7k out; in the
war 472k, 59k, 5.7k), a member's turn at 60 to 80 % of it, which is a guess, and 0.5 to 1.5 more turns a game month
for goals and requests. In millions of tokens an hour for one country, read / written:

| | one model | standard | full |
|---|---|---|---|
| the long game | 10 / 1.3 | 9 to 15 / 1.2 to 1.8 (x0.9 to x1.4) | x1.0 to x1.5 |
| the war | 14 / 1.7 | 21 to 28 / 2.6 to 3.5 (x1.5 to x2.0) | x1.8 to x2.5 |

`full` uses more tokens but its list price is lower, because five of its six members are on Haiku, whose tokens cost
about a tenth; in the standard setup all three are on Sonnet.

How the four slots hold, with four model countries of which some have the standard setup. "Waited" is the part of the
turns that did not start at once, and how long the slowest tenth of all turns waited at least:

| standard for | long game | war, 8 months an hour | war, 18 months an hour (U1459T) |
|---|---|---|---|
| none | 33 % used, 4 % waited | 64 %, 8 % waited | 16 %, none |
| one | 37 %, 8 % waited | 75 %, 14 %, 12 s | 33 %, 16 %, 20 s |
| two | 36 %, 11 %, 3 s | 84 %, 59 %, 98 s | 83 %, 57 %, 141 s |
| three | 36 %, 14 %, 12 s | 101 %, 74 %, 136 s | 111 %, 85 %, 235 s |
| all four | 35 %, 18 %, 23 s | 116 %, 89 %, 224 s | 135 %, 91 %, 288 s |

So one country is safe, two is the limit in a war, and three or four would starve each other there: over 100 %
there is more work than the slots can do. With `--team-turns 2` all four fit (78 % and 70 %), though half the turns
still wait and one in ten for one to two minutes. Urgent turns take no slot and do not wait. The replay gives a member's
turn the length of a planner's, which is probably too long, and the war samples are short: half an hour and an hour.

A turn of these members may take 240 seconds, not 90: in the newest games one planning turn in ten took 100 to 170
seconds, and a member with eight areas that is cut off twice counts as down. Members of any other setup keep the 90.

The model per role is configurable: `--role-model team=haiku`, `--role-model team_air=sonnet`; the head of
a model's country is the `planner` role, your chief of staff `team_head`. By default the head and the army
run on the plan model (Sonnet), the other five on the chat model (Haiku).

## Checked offline

`scripts/team_rehearsal.py` runs the whole responder, as `play-ai` starts it, over a copy of a real save.
Scripted answers stand in for the models and a stand-in takes the orders in place of the game; a real
model call or an attempt to open a running game raises. **It has not run to its end yet.** Two runs on a
1941 save of JAP were cut short. Seen in them: the responder starts with its team of six and a head, the head's
goals wake the two members they are for, and the team takes its stock of political power from the save.
Not seen yet: everything after that, which is the arbitration, the restart, the later save and the
person's country. Those are covered by the tests below only.

The standard setup (`tests/test_1596_standard_team.py`) has been tested in parts and has not been in that rehearsal.

Besides: `tests/test_1381_team_*.py`, `tests/test_1382_*.py` and `tests/test_1383_army_plans.py`. Two of them
(`test_1381_team_random.py`, `test_1382_person_random.py`) mix orders, take-backs, overruling, dead and
hanging members, restarts and earlier saves over many turns with fixed seeds, and check after each step: no
point spent twice, one owner per area, no order after a take-back, no stuck team.

### Left to do offline

Only while no game runs on the PC: a rehearsal needs about 1 GB, and some minutes of CPU for each start.

1. `python scripts/team_rehearsal.py team --save <1941 save> --out <new folder> --game-dir <game>`, then the same
   with `delegate`. Mend what they find, in the script or in the code, and put the result above.
2. Negative controls: switch one protection off, and the tests have to fail. Done: who owns the area (5 tests
   fail), the budget (4), the age of the picture (1), the head's overruling (2), and the person's area for
   orders without an author (10). Left, all in `gate.py`: an area that changed hands during a turn, an earlier
   save loaded during a turn, the repeat of an order, an order in flight at a restart; and for `plancmd.py`
   the refusal of an army without a plan and the check in the next save.

## Live checks

To do after v1, on the rig, by its rules. None of this was run. Each step says what has to be seen; an
acknowledgement is not enough, a later save has to show it. `hoi4-harness team` prints the team and
`--trace o12` one order's story at any moment; keep `team.jsonl`, `team_orders.jsonl`, `usage.jsonl` and the
saves of each run.

**A. A model's country as a team** (#1381). `play-ai --no-person --ai GER,SOV --team GER=full`, from a save in
1939, 6 game months. SOV stays on one model, for comparison.

1. Start: the session says the seven roles and their models; within a game week `team.jsonl` has goals by
   the head and a turn of each member that got one.
2. Every area orders something, or its member says why not. For three orders of different members follow
   `--trace` from the goal to `shown`, and find the same thing in the save.
3. Money: no moment where the save's political power is below zero, and no two orders of one week that
   together cost more than there was. Count `refused` lines with code `budget`, `owner`, `stale`: a few are
   the gate working, one in three orders means the prompts do not tell the members enough.
4. Talk: find a request that was answered and one that ran out; neither held anything up.
5. Alerts: for ten urgent ones compare the time in `timeline.jsonl` from the alert to the owner's first
   order with SOV's. It should not be slower; note the worst case when several arrive together.
6. Failure: end one member's model process by its PID. The others go on; it is back within two minutes, or
   the head covers and says so. Then end GER's responder: play-ai starts it again, the goals are still
   there, and no order is sent twice (compare `live_queue.jsonl` with the save).
7. An earlier save: load one from two game months before. The team says so; orders from after it are
   `void`.
8. Cost: turns, tokens and dollars per game month by role from `usage.jsonl`, GER against SOV. Put the
   numbers beside the estimates above.

**B. Your country with delegates** (#1382). Needs the owner at the screen for steps 3 to 5.
`play-ai --me ENG --ai GER --delegate politics,economy,intelligence`, 1939, 6 game months.

1. Setup window: every part is listed, the unavailable ones grey with their reason. No model orders anything
   outside what was handed over; nobody writes to another country in your name.
2. Each delegate has its own chat line. Ask one a question and the chief of staff another; both answer.
3. Write `take back politics` while an order waits (`hoi4-harness team` shows one `queued`; pausing the
   game keeps it there). The answer comes within a second and names the dropped order. Let the game run a
   month: nothing in the save changed in politics but what you did.
4. `give politics`, then change a law yourself. After the next save the delegate says the law was changed
   and leaves it alone for 60 days. `leave it to politics` ends that.
5. Play a month as usual: count "changed, not by you" notes that are wrong (something the game did by
   itself).
6. Take everything back, quit, start again: it is still yours and the session says so.
7. The areas that wait for their own proof (air, navy, research and so on): when one of their live checks
   passes for a model's country, post one order of it in a person's country with `unproven=<area>` and look
   for it in the save, before the area is opened for everybody.

**C. Starting, stopping and pacing your plans** (#1383). These two commands were never posted, so make a save
first and use a copy of the rig's folder. `play-ai --me GER --ai SOV --delegate army --control
commander,unproven=fronts` with the command DLL, from a save with an army on a front line and an offensive
arrow drawn but not started, one army with no plan, and one field marshal's group with a plan.

1. Pace, which is the harmless one: have the army chief order `careful`, then `rush`, for the first army.
   After each, a new save shows the army's `execution_type` 0, then 2, and the army card shows the same.
2. `start`. The game runs on; the next save has `can_execute=1` in that army's plan, and after a few days
   divisions have crossed the line. `stop`: the line is gone from the save and the advance ends.
3. The army without a plan: refused, with the reason, and nothing posted.
4. The field marshal's group: `start` on the group. Note which plans the save shows as running, the group's
   and those of the armies under it. That is what the last byte (+0x35) should do.
5. Save, load that save, and order once more: still no crash and no lost sync. Keep `error.log`.
6. Only then set both layouts in `data/cmd_layouts.json` to `confirmed`, with the saves as evidence. The setup
   window then offers the plans as part of "Moving divisions".

If the game crashes at any step: keep the dump and the last lines of `cmd-posts.jsonl`, leave both layouts
as they are, and write what was posted into #1383.

**D. The standard setup** (#1596). After A and B.

1. A with `--team GER=standard`: the four roles and their models at the start; all of war's eight areas get orders over
   the six months, and not only the fronts.
2. Time: no more than one in ten of the members' turns passes 240 seconds (`decided` rows with `timed_out`), and none
   is reported as not answering for that reason.
3. Talk: write to GER about a pact. GER answers from the chat, the head sets the diplomat a goal or answers its
   request, and the order follows. Note how long that takes against SOV on one model.
4. Slots: the `model slots` lines of all responders, against the table in [what it costs](#what-it-costs).
5. Tokens of a member's turn from `usage.jsonl` against a planner's: the 60 to 80 % is a guess until then.
6. B with `--delegate standard`: it starts with what is available, names the rest as yours, and `take back
   intelligence` works. In the Play window "Standard helpers" ticks exactly those parts.

## Not known without a live game

- Whether six models that see the same world play better than one. Nothing here measures strength.
- Whether unit orders hold for a division of a person's country, on and off a plan.
- Whether the plan commands do what the executable says. They were read, not posted.
- Whether direct air, naval, intelligence, raid and research commands work for a country a person plays. The
  commands are the screens' own, so they should; their layouts are unproven for any country today.
- How often "changed, not by you" is wrong.
- Real tokens per specialist turn.
- Whether an urgent alert reaches its owner as fast as the single urgent lane when three arrive together.
