# Intelligence commands (#1073) and the AI's hold (#1074)

What a player does on the intelligence agency and operations screens (La Resistance), as commands
inside hoi4.exe 1.20.2.1 (PE timestamp 1797266916), read from the executable as a file.

Read from the disassembly and checked against the image by `cmdmap.check_layouts`. A layout is
`confirmed` in `cmd_layouts.json` when a rig run (`scripts/spy_live_check.py`) posted it and a later
save shows the effect; its `evidence` names the run, the save's date and the field. The runs: P8b
(2026-12-30, become spy master), P8, P8R, P8R2, P8ADV and P8ADV2 (2026-12-31, the rest).

Still `static`, and so not posted: the immediate upgrade, and the requests for the
cryptology and counter-intelligence posts. Seen only in part: an operation that asks for a token was
prepared and cancelled, never launched; the rescue of a captive started by itself, and how it ends
was not seen; an advisor put in a post was still there a day later, and nobody looked further.

| Command | What it does | Factory | Size |
| --- | --- | --- | --- |
| `CIntelligenceAgencyCreationCommand` | starts creating the agency | 0x1ac0f20 | 0x30 |
| `CIntelligenceAgencyCancelCreationCommand` | stops the creation | 0x1ac0e70 | 0x30 |
| `CIntelligenceAgencyQueueUpgradeCommand` | queues an upgrade, or takes it out | 0x1ac0f70 | 0x40 |
| `CIntelligenceAgencyUpgradeCommand` | starts an upgrade now | 0x1ac0fd0 | 0x38 |
| `CIntelligenceAgencyCancelUpgradeCommand` | stops the upgrade under way | 0x1ac0ec0 | 0x40 |
| `CRecruitOperativeCommand` | recruits an operative on offer | 0x1ac1030 | 0x38 |
| `CDismissOperativeCommand` | dismisses an operative | 0x1ac0dc0 | 0x38 |
| `CSetOperativeMissionCommand` | gives operatives a mission, or none | 0x1ac1230 | 0x68 |
| `CStartStopDecryptionCommand` | starts or stops decrypting a cipher | 0x1ac1260 | 0x38 |
| `CActivateActiveDecryptionBonuses` | spends a broken cipher | 0x1ac0d20 | 0x30 |
| `CBecomeSpyMasterCommand` | takes the faction's spy master role | 0x1ac0d70 | 0x30 |
| `CCreateOperationCommand` | starts preparing an operation | 0xfb3880 | 0x58 |
| `CReserveOperativeForOperationCommand` | fills or empties an operative slot | 0xfb39c0 | 0x50 |
| `CLaunchOperationCommand` | launches a ready operation | 0xfb3960 | 0x38 |
| `CDeleteOperationCommand` | cancels an operation | 0xfb3900 | 0x38 |
| `CSetOperationAutoCommenceCommand` | launch by itself when ready | 0xfb3a30 | 0x38 |
| `CSetOperationAutoRepeatCommand` | prepare again when done | 0xfb3a90 | 0x38 |
| `CSetCountryOperationsPriorityCommand` | the operations' equipment priority | 0x246870 | 0x30 |

`CHideDecryptionCommand`, `CSetOperationTargetCommand` and the agency's name, logo and codename
commands exist too and are not laid out. The fields, checks and addresses of each are in its
`cmd_layouts.json` entry. All are built through the command's own factory, with the engine's class
tests on, since they carry handles.

An operative, a recruit on offer and a running operation are handles `{type, id}`; the save writes
`id={ id=7372 type=4713 }`. Type 4713 for all three in the saves read.

## The orders (#1075, #1076)

At `intelligence=command` (the commander profile's default) with the command DLL (`spycmd.py`,
`spy_plan.py`):

| Order | Command |
| --- | --- |
| `run_agency` found, cancel_founding, queue_upgrade, unqueue_upgrade, cancel_upgrade, become_spy_master | the creation, upgrade and spy master commands |
| `hire_operative`, `dismiss_operative` | `CRecruitOperativeCommand`, `CDismissOperativeCommand` |
| `set_operative_mission` | `CSetOperativeMissionCommand` |
| `run_decryption` start, stop, use | `CStartStopDecryptionCommand`, `CActivateActiveDecryptionBonuses` |
| `prepare_operation` | `CCreateOperationCommand`, then one `CReserveOperativeForOperationCommand` per operative |
| `crew_operation` | `CReserveOperativeForOperationCommand` |
| `launch_operation`, `cancel_operation` | `CLaunchOperationCommand`, `CDeleteOperationCommand` |
| `change_operation` move, auto_launch, repeat | `CSetOperationTargetCommand`, `CSetOperationAutoCommenceCommand`, `CSetOperationAutoRepeatCommand` |
| `run_agency` operations_priority | `CSetCountryOperationsPriorityCommand` |
| `run_agency` take_faction_post, ask_for_faction_post | `NFactions::CUpdateIntelligenceAdvisorSlotCommand`, `CDiplomaticActionCommand` |
| `run_agency` appoint_post_advisor, leave_faction_post | `NFactions::CUpdateIntelligenceAdvisorSlotCommand`, `NFactions::CRemoveIntelligenceAdvisorFromSlotCommand` |

Each order asks the game for a save, refuses what the screen would not offer, posts, asks for
another save and answers with what that one shows. An order the next save does not show is reported
as not done. The game charges its own costs: nothing is set by script.

The commands check less than the screen: the recruit command does not ask for a free slot, the
mission command does not ask whether the state is a fit one. The screen's reasons
(`OPERATIVE_INVALID_MISSION_REASON_*`) are written by one function per mission, and `spy_plan.py`
follows those:

| Mission | The screen asks | Read at |
| --- | --- | --- |
| build intel network | the state's controller is no ally; a victory point of 15 or more in it (`INTEL_NETWORK_MIN_VP_TO_TARGET`), or it is the capital of its controller or of a country with a core on it | 0x19e9870, 0x19e9c30 |
| boost ideology, propaganda | the same, and a network of ours there; 1% national coverage of that part of it | 0x19e77a0, 0x19eeae0 |
| boost ideology | our ruling ideology, or the rule `can_boost_other_ideologies` | 0xd81450 |
| counter intelligence | ourselves or an ally | 0x19ec2f0 |
| control trade | not ourselves, not an enemy | 0x19eaf80 |
| diplomatic pressure | the same, and not a member of a faction we fight | 0x19edd80 |
| root out resistance | we control the state and resistance is active there | 0x19f0510 |

The mission command itself (0x1ac6920) asks one thing more of every mission in a state: `target`
must be the country that controls it (0x19e2260), our own for root out resistance. Without it the
game answers "Invalid state target" (rig check P8R).

Checked against real saves: of the 153 missions the game's own AI had running in three rig saves
(1941, 1942, 1944), the reading allows 152. The other is a network in a state with no large city
that is not a capital in that save; why it stands is not known. Not checked before posting, because the save does not write it: the 1%
coverage. Two rules are the harness's own, not read from the
screen's code: the quiet network needs a network of ours in the state, and an operative who is
captured, in hiding, on an operation or being dismissed takes no new mission.

**A quiet network sends the others home (#1378).** After a mission set in a state the game goes over
our operatives on that network (0x1287c00): a quiet network takes off the active ones (0x104b6b0),
any other mission the quiet ones (0x104b680), and each gets its default mission, counter-intelligence
at home (0xc80800). The screen's own order goes through the same code. Both ways were
seen in the rig run P8QUIET (2026-12-31), where propaganda beside three who were building moved
nobody. So such an order is refused
with the names until it says `others_go_home`, and the answer names whoever is at home in the save
after it. The harness moves nobody by itself.

**Operations (#1076, `spy_ops.py`).** The order of things is the screen's: preparing starts the
civilian factory work and collects the equipment; operatives can be assigned from then on; launch
when all is there; one that has started cannot be cancelled. `prepare_operation` creates the
operation, finds its id in the next save and then fills its slots, so it takes three saves. The
reserve command says nothing when it fails: an operative the last save does not show in its slot is
reported as not assigned, and `crew_operation` tries again.

| Checked in the save before posting | The game asks it too, at |
| --- | --- |
| the operation is one of the country's and may aim at the target (`allowed`, `visible`) | 0x1231870, 0xad39f0 |
| the strongest connected part of the network on the target (`sub_intel_networks` `strength`) reaches the operation's `network_strength`; a network with no operative of ours on it counts as 0 | 0xad3820, 0x1268c40 |
| enough operatives: at most one more than the country employs | 0xad3820 |
| the tokens (`required_tokens`), and a target state with active resistance where the operation asks for one | the operation's file |
| for a launch: the factory work done, every slot filled, the operatives free, the network still strong enough | 0x1ac4be0 |

An operation's script conditions (`available`, `requirements`) and its equipment at launch are left
to the game's own check, whose no is passed on. Against real saves: both operations GER had in the
1941 rig save pass these checks.

**Changing an operation (#1288).** `change_operation` posts one of three commands, each left out of
the tool until its own layout is confirmed. `move` aims an operation at another state of the same
country: the command takes a plain province id and refuses only an operation that is not ours or has
started, so the state is checked here as for a new operation (its controller, active resistance
where the operation asks for it). `auto_launch` is refused once it has started, `repeat` is not. The
save has them as the operation's `target_provinces`, `auto_commence` and `repeat`.

The operation keeps the province it is given and reads only its state from it (0x14a5aa0, 0x14a87f0,
0x14a894d), so any province of the state aims it. The harness names the state's most valuable one the
target holds, as the game's AI does: 19 of its 22 picks in the rig's saves are that one (#1326).

A cipher is fully decrypted when its `amount` reaches 12000 plus 4250 for every point of
`crypto_strength` its country's agency upgrades give (0x149ce10). Its `date` stays after the bonus is
used, which halves the amount (#1334). An operative without a mission is put on counter-intelligence
at home by the agency's update (0x10688c0), so that is what a save shows after `none` (#1339).
`run_agency operations_priority` sets the save's `operations` `priority` (0 low, 1 normal, 2 high).

**The view (#1077, `spy_view.py`).** A country with this route sees more in `intelligence_agency`:
its operations with their crew, id and what they still lack; the upgrades it can queue now; and with
`id=TAG` the network by state, the states where a first network can start, the states with active
resistance, and every operation split into those it can prepare against that country now (operatives,
network, days, equipment, risk and bonus chance) and those it cannot yet, with the reason. The
split is made by the checks the orders make. The chances are the operation file's own numbers, and the view calls them base figures;
traits and upgrades change them on the screen, and the save does not write the result.

## Fields that point at game objects

Some fields hold a pointer: the state of a mission, the province of an operation, an agency
upgrade, an ideology group; and an operation is named by its interned symbol. The command's Read
slot looks them up when a command comes from the network. The DLL does the same
(`FLAG_OBJECTS`, 1024, recipe v4, `build_objects`): a layout's `objects` say how each is found, up
to three per command, and one that finds nothing is refused by name before the factory is called.

| kind | how | checked against the image |
| --- | --- | --- |
| `state` | `game+0x2c8[id]`, below `game+0x2d4` | a state lookup in the code reads those offsets |
| `province` | the province getter at game+8 | the class's Read slot calls the same one of its two slots |
| `found` | getter, then `find(db, symbol)`; "none" is an object whose byte +0x10 is 0 | the class's Read slot calls both |
| `mapped` | a map keyed by symbol held by a global | the function in `read_by` loads the global and probes at those offsets |
| `symbol` | the name's symbol (0x246f60, which adds nothing) | the address is code |

## What the game's AI does to a country's spies

An LLM country is an AI country to the engine. Four modules of its AI (built per country at
0x2c4d10) run its spies, each through vtable slots 14 (daily) and 15 (weekly):

| Module | Daily | Weekly |
| --- | --- | --- |
| `COperativesAi` | recruits `recruitable_operatives[0]` when a slot is free; scores missions and operations for every operative that is idle **or on a mission**, and posts new missions, operations and reservations (0x1164a90) | nothing |
| `COperationsAI` | launches every operation that is ready (0x13b0a50) | **deletes** an operation that can no longer run or that it scores at or below `OPERATION_AI_MINIMUM_SCORE`; sets the equipment priority (0x13b0570, 0x13b0b60) |
| `CIntelligenceAgencyAI` | metrics only | creates the agency and queues upgrades (0x138a0a0) |
| `CCryptologyAI` | starts and stops decryption (0x137e020) | the same, and the active bonuses (0x137f4c0) |

So the AI does move operatives the LLM placed and does cancel operations the LLM is preparing.

A script cannot switch this off for one country. Read from the code: an untargeted
`operative_mission` strategy with a large negative value turns a mission off unless some targeted
strategy (the game's `generic_operation_strats.txt`, national files) names it; a candidate with a
negative score is still assigned when an operative is free (0x1164c40 filters on targets and
operatives, not on score); and recruiting asks no strategy at all.

## Becoming spy master (#1237)

Each spy master order goes by its own layout: `CBecomeSpyMasterCommand` for `become_spy_master`
(P8b), and the status of `actions.transfert_spymaster` for `ask_for_spy_master` (P8R). An order whose
layout is not confirmed is left out of the tool the LLM sees, and refused if it names one. A
confirmed `CDiplomaticActionCommand` does not turn a request on.

`run_agency become_spy_master` posts the command the button posts while the faction's seat is empty
(0x1ab3b80). The game's check (0x1ac4050, 0x1063fb0) wants an agency with three different upgrades, a
faction, an empty seat and one faction initiative; the save has the seat as the first of the
faction's `upgrades.slots` and the initiative in `faction_system`. It is done when a later save names
the country there. When an ally holds the seat, the same button opens the diplomacy screen with
the request `transfert_spymaster`, and `run_agency ask_for_spy_master` sends that request (#1246).

It is `CTransferSpyMasterAction` (constructor 0x1189670), carried by `CDiplomaticActionCommand` like
the desk's own sends. Its constructor takes a fifth argument, the action's id, so its recipe has
eight arguments; every other action keeps seven. It has its own `status` in `cmd_layouts.json`:
the command being confirmed with another action does not confirm this one, and this one confirmed is
posted while the command itself is `static`, which then stands for the other actions only. The sender needs what the
empty seat needs, and 180 days since the seat last changed; the faction initiative is paid when the
ally accepts (0x1197090). The answer says what the save shows: the seat is ours, or the request is
listed as made, or neither ("sent, not confirmed"). How a refusal looks in a save is not known yet;
`scripts/spy_live_check.py --plan handover` keeps both sides' diplomacy to find out.

## The faction's other intelligence posts (#1287)

A faction has four posts, in the order of the save's `upgrades.slots`: 0 spy master, 1 cryptology,
2 counter-intelligence, 3 operations. `take_faction_post` takes one of the last three while nobody
holds it, with the command the faction screen's button posts (0x1ca2d10): no advisor, so the pointer
stays null. The game's check (0x1c44130) refuses a post another country holds and one it cannot pay
for (one faction initiative). It allows a post we already hold, and would then take its advisor
out, so the harness refuses that. The screen asks for more (0x1063fb0): three different upgrades, 180
days since the post last changed, and, for a subject, an autonomy level without
`can_be_spymaster = no`; those are checked here too.

`ask_for_faction_post` asks the ally who holds it, with the requests `transfer_cryptology`,
`transfer_counter_intelligence` and `transfer_operations` (constructors 0x11894d0, 0x1189400,
0x11895a0, the usual seven arguments: each sets its own id). Each has its own status.

An AI ally always says yes: `0x11a4bb0`, the answer to all four requests, is a flat 100 when the
country asked is not run by a person.

### Its advisor (#1300)

`appoint_post_advisor` puts one of our advisors in a post we hold (the spy master's included), in
place of the one there, and costs nothing. `leave_faction_post` posts the "remove advisor" command,
which gives up the post itself (P8ADV: no owner, no advisor and no date afterwards, one operative slot
less, no initiative back); the game has shown no way to empty a post and keep it. It does not ask
whose post it is, so the harness does, and it is not offered for the spy master's seat, where no run
has shown it. The first command does not ask who the advisor is, so the harness asks what the pick list does (0x1cc0bf0, 0x1cc3550): a political advisor of ours, with a trait of
`NFactions.FACTION_INTELLIGENCE_ALLOWED_ADVISOR_TRAIT`, not hired and in no post. The save lists the
hired in `characters.appointed_advisors` and those in a post in the faction's `upgrades.slots`; one
in a post takes no hire slot, as `politics_live` counts them (#1238).

The advisor goes as a pointer, which the DLL finds (`OBJ_ADVISOR`, 6): the acting country's own list
(country +0xff0, +0x40, at most 1024), the idea's symbol and the slot `political_advisor`. None or
two that match is a refusal. It then asks the game's own question, 0x1178040(politics, advisor, 0,
1, 0), so an advisor whose `visible` or `available` does not hold, or who repeats a hired one's
trait, is refused too. Nothing is written before that. The field has its own status, apart from the
command's: a post seen taken without an advisor does not prove it. P8ADV2 does (ENG, cryptology).

## The hold

`FLAG_HOLD` (2048) posts nothing. It names a country, a number of seconds and the module slots
(`ai_modules` in `cmd_layouts.json`, `cmdchannel.hold`). The DLL swaps those vtable slots for its
own function, as it does for Present: while the module's country is held it returns at once,
otherwise it calls the game's own function. Every other country, and every other part of the held
country's AI (production, fronts, diplomacy, the rest), runs as before.

- A hold ends by itself when it is not renewed, so a harness that dies gives the spies back to
  the AI. `cmdchannel.hold(..., 0)` gives them back at once.
- The ack says how many slots are held and how many module calls were held back so far
  (`hold=8|skipped=N`): `skipped` growing while the game runs is the live sign that it works.
- `check_layouts` compares each class's vtable, each slot's function and the way the module finds
  its country with the image.

What the hold does not stop: the game's own rules. Operatives can still be caught, killed or
freed; an operation is still removed after `NUM_DAYS_BEFORE_REMOVING_PREPARED_OPERATIONS` (60
days) ready and not launched; events and decisions still act. Becoming spy master is not in these
four modules.

**Who keeps it.** `spycmd.Holder` asks for 300 seconds and again every 60 while the harness runs.
While it stands, `steer_intelligence`, `spy_mission`, `spy_operation`, `agency_upgrade`,
`decrypt_cipher` and `recruit_operative` are not offered, since the AI they steer does not run;
when it is lost they come back, and an order's answer says that the AI may change what it did.

A rig run settled what the file does not show: held for a month, GER's missions, ciphers, queue and
operations stood (144 calls held back), and the AI gave a free operative work after the release (P8).
