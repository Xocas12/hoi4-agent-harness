# Unit, order and front commands (#480, #528)

What a player's orders to divisions and armies are inside hoi4.exe 1.20.2.1, read from the
executable as a file: the command classes, their object layouts, their constructors' arguments,
and where the ids they need come from. It is the map the front controller (#480) posts through.

**Two rows are proven in the rig, one crashed it, the rest are `static`.** `static` means read
from the disassembly, checked against the image by `cmdmap.check_layouts` (constructor, factory
and object size), and not more. A row becomes `confirmed` in `cmd_layouts.json` when the rig has
posted it and a later save shows the effect (#528 clause 6); the production commands went the
same way (#479, #502). A row whose post crashed the game is `unsafe`, and `recipe_for` refuses it
whatever flag is passed; the one that did is `static` again now that its cause is read and the
DLL has the guard it lacked ([below](#behind-the-guard-ordergrouppy)). The rig's results are in [What the rig showed](#what-the-rig-showed-2026-12-25).

| Command | Status |
| --- | --- |
| `CStrategicRedeploymentCommand` | confirmed: posted, the division arrived; refused by the game's own check for every target on the front in rehearsal 10 ([why](#why-the-redeployment-was-refused-660)) |
| `CMoveCommand` | confirmed: posted, the save shows the path as a player order |
| `COrderGroupCommand` | static, needs the class tests: it crashed the game inside its own validity check; cause read offline, corrected layout not posted, built only by `ordergroup.py` behind the #542 guard ([below](#the-crash-read-offline-537)) |
| `COrderAssignCommand` | static, needs the class tests: the drop of divisions on an army card, read offline for #869, not posted, built only by `orderassign.py` behind the #542 guard ([below](#divisions-into-an-existing-army-869)) |
| the other six | static: not posted |

How it was read: `scripts/hoi4_command_map.py` lists the classes and the functions that build
each one; `llvm-objdump` (from the llvm-mingw toolchain the DLL is built with) disassembles them.
RVAs are for PE timestamp 1797266916.

## Handles: where the ids come from

Every object a command names is a `{type, id}` pair of two 32-bit numbers, the **type first** in
memory. The text save writes the same pair as `id={ id=N type=M }`, the id first. Nothing is read
from the game's memory: the harness takes the pair from the save, and the engine resolves it (the
lookup at 0x228e830 takes the type from the first half: a type below 100 has its own table, the
others share two more).

| Object | Class | Handle in the object | In a text save |
|---|---|---|---|
| division | `CArmy` (a `CUnit`) | +0x18 | `units={ division={ id={ id=256 type=51 } location=2493 ... } }` in the country block. Types 51 and 4713 both occur in the 1944 rig save |
| army | `COrdersGroup` | +8 | `theatres={ theatre={ orders_group={ id={ id=42 type=53 } name="Army 2" member={ unit={ id=306 type=51 } } ... } } }` |
| plan | `COrderInstance` | +8 | `order_instance={ type=5 instance_id=3590 scheduled_member={ id=306 type=51 } ... }` inside the army. Only `instance_id` is written; the type half of the handle is **not settled** |

A division's army is the `orders_group` whose `member` lists it; its plan is the
`order_instance` whose `scheduled_member` lists it. `armies.py` reads both blocks already.

The unit commands' constructors take a pointer to the division object and read nothing of it but
the handle at +0x18 (and, when the game's assertions are on, look the handle up). A recipe
therefore passes a 32-byte blob with the pair at +0x18 (`"<24xII"`), as a production order passes
a line. The army and plan commands that fit a constructor recipe read the handle at +8
(`"<8xII"`).

A handle that no longer resolves (the division was destroyed since the save) is refused by the
command's own validity check, which starts by resolving it (`0x580ec0`; the support-attack
check's text is "unit was null"). That is the engine's refusal the DLL reports as `guard=1`. It
is read off the code, not yet seen in the rig.

## Division orders

| Command | Size | Posted by | Constructor (after `this`) | Fields | Recipe |
|---|---|---|---|---|---|
| `CStrategicRedeploymentCommand` | 0x50 | AI (the map); the UI's right-click builds it too, 0x15739d7 | 0x1400760: unit, province, replace (bool), kind (int, 2 at every site) | +0x28 a `CUnitStrategicMoveAction` (id 0x364a): handle +0x38, province +0x40, replace +0x44, kind +0x48 | v2: four arguments |
| `CMoveCommand` | 0x88 | AI, UI | 0x13ff3a0: unit, province, replace, kind (2), then five flags | +0x28 a `CUnitMoveAction` (id 0x3648): handle +0x38, path array +0x40, replace +0x78, flags +0x79..+0x7d, kind +0x80, flag +0x84 | **v3**: nine arguments |
| `CSupportAttackCommand` | 0x38 | UI | 0x14007c0: unit, province of the battle | handle +0x28, province +0x30 | v2 |
| `CCancelMovementCommand` | 0x48 | AI, UI | 0x13fea10: unit, flag (0) | handle array +0x28, flag +0x40 | v2 |
| `CMassMoveCommand` | 0x60 | AI | 0x13fee00: array of unit pointers, array of provinces, kind (3 at its one site) | path array +0x28, handle array +0x40, kind +0x58 | v3 factory, with appends |

`CMoveCommand`'s defaults in `cmd_layouts.json` are the call the game's AI makes (0x1ae8a7c):
replace 1, kind 2, every flag 0. The UI's right-click (0x1573a33) passes replace = not shift,
kind 2, +0x84 = 1 and two flags it computes from the unit and the target. The LLM country is an
AI country to the engine, so the AI's form is the one used. What `kind` and the flags mean is not
settled; the validity check (0x12c9c50) reads +0x78, +0x79 and +0x7c and asks the unit's own
can-move-there check for each province of the path, with the reason text the UI shows.

A division on a plan goes back to its plan when a manual move ends, as it does for a player. To
move a division for good it has to change army or plan; see the next table.

## Army and plan orders

| Command | Size | Posted by | Constructor (after `this`) | Fields | Recipe |
|---|---|---|---|---|---|
| `COrderGroupCommand` | 0x60 | AI, UI | 0x18d1260: array of unit pointers, theatre, theatre group (0) | mode +0x28 (0), unit handles +0x30, theatre +0x48, theatre group +0x50 (null when the argument is 0), army group +0x58 (null); the three as read from the executable after the crash, not posted | v3 factory 0x18d8430: fields and one append per division |
| `CSetOrderGroupExecutionTypeCommand` | 0x38 | AI, UI | 0x18d4050: army, execution (0 careful, 1 balanced, 2 rush) | army +0x28, execution +0x30 | v2 |
| `COrderUnassignCommand` | 0x50 | AI, UI | 0x18d36a0: unit, plan, flag (1), flag (0) | unit handles +0x28, plan +0x40, flags +0x48, +0x49 | v2 |
| `COrderAssignCommand` | 0x50 | AI, UI | 0x18cf8e0: pointer to a unit handle, the live plan object, int; three more forms (0x18cfb50, 0x18cfe10, 0x18d00e0) take an array of units and a flag | unit handles +0x28, plan +0x40, int +0x48, flag +0x4c | v3 factory 0x18d8000 |
| `COrderExecuteCommand` | 0x38 | AI, UI | 0x18d0f40: plan, int (0), flag, flag | plan +0x28, int +0x30, flags +0x34, +0x35 | v2 |
| `COrderNewFrontCommand` | 0x70 | AI, UI | 0x18d1b30: seven arguments, live army and province arrays | two handles +0x28, +0x30, arrays +0x38, +0x50, int +0x68, flags +0x6c..+0x6e | not laid out |
| `COrderNewFallbackCommand` | 0x60 | AI, UI | 0x18d1920: the live army, then arrays of units and provinces (not read further) | handle +0x28, arrays +0x30, +0x48 | not laid out |
| `COrderSetPathCommand` | 0x58 | AI, UI | 0x18d3120 | handle +0x28, int +0x30, array +0x38, flag +0x50 | not laid out |
| `COrderDeleteCommand` | 0x38 | AI, UI | 0x18d0cc0 | handle +0x28, int +0x30 | not laid out |

As read from the executable, and not posted since: `COrderGroupCommand` makes a **new army** in a
theatre out of the listed divisions; it does not put a division into an army that exists. This
file used to say the opposite, with the army's
handle at +0x48, and a post built that way crashed the game (#537). What the executable says is in
[The crash, read offline](#the-crash-read-offline-537): +0x48 is the theatre's handle, and the
layout in `cmd_layouts.json` now carries it under that name. It is `static` and `needs` the
class tests: nothing has been posted since the crash, and the one thing that builds it is
`ordergroup.py` ([Behind the guard](#behind-the-guard-ordergrouppy)).

The plan commands need the plan's handle, which is the open point above. The army commands do
not: an army's `{type, id}` is in the save. Reading the checks for #537 suggests the plan commands
may not need one either: `COrderAssignCommand`, `COrderUnassignCommand` and `COrderExecuteCommand`
each cast their handle to `COrdersGroup`, the army, and find the plan inside it by an int (0xc44050),
which would be the save's `instance_id`. That is read, not posted.

**`COrderExecuteCommand`, read further (#1383), not posted.** +0x28 is the army's handle (check
0x18e72a0: cast to `COrdersGroup`, and the army has an order). The execute (0x18de790) finds one
plan by the int at +0x30 or, with 0, goes over every order of the army (0x18ee040), and writes the
byte at +0x34 to the plan's +0x248 and to its children's (0x10d3300, 0x10d35a0): 1 starts, 0 stops.
The save writer puts that byte out as `can_execute=1` and leaves it out while it is 0 (0x10d77f1,
token 0x30b2), so a save shows whether a plan runs. +0x35 repeats it for the armies under a field
marshal (+0x39 of the army, the array at +0x230). `plancmd.py` builds both commands from a save.

Drawing a front or a fallback line (`COrderNewFrontCommand`, `COrderNewFallbackCommand`,
`COrderSetPathCommand`) takes province arrays and live objects in the constructor. Their fields
are listed for the record; no layout is in `cmd_layouts.json`, and the controller does not draw
plans. It moves divisions between the armies and fronts the game's AI has already drawn.

## Recipe v3

Recipe v2 (128 bytes) calls a constructor with up to four arguments, or a factory with up to
eight field writes. Two things here do not fit: `CMoveCommand`'s nine arguments, and the arrays
of handles and provinces. Recipe v3 (256 bytes, magic `LLM3`) carries:

- up to **twelve constructor arguments**, the fifth onward on the stack where a Microsoft x64
  constructor reads them (the caller owns that space, so passing more than the constructor reads
  is safe), and a 120-byte blob;
- in factory mode, up to fifteen entries, which besides the field writes may be **appends**: one
  element (4 bytes for a province, 8 for a handle) added to the game array whose header sits at
  an offset in the object. The array is the engine's own: data pointer, capacity, count,
  allocator, 24 bytes. The DLL grows it through the array's allocator (vtable +8 allocate, +0x10
  free), which is what the game's inlined code does, and refuses a header with no allocator.

`cmdchannel` sends v2 whenever the recipe fits it, byte for byte as before, so a DLL built before
v3 keeps taking everything it took. It must never be sent a v3 message: it reads 128 bytes, and a
longer message ends its pipe session with no ack. The v3 DLL therefore logs `llmb_cmd recipe v3`
before its ready line, and `CommandChannel.post` and `scripts/cmdpost.py` refuse a v3 recipe for
a game whose DLL did not. The DLL tells the two apart by the message's length and
magic; anything else is refused as malformed. `tests/test_528_unit_commands.py` compiles the
DLL's own decode and append code into a small program (when the toolchain is there) and runs it
against the messages `cmdchannel` packs.

## What the rig showed (2026-12-25)

One session in the rehearsal rig: hoi4.exe 1.20.2.1, pid 25476, an observer game as HAI at
1945.03.01, the DLL built from main at adaab0e (recipe v3), injected once, seven minutes after the
process started. Every post went through the idle gate and the command's own check.

1. `CStrategicRedeploymentCommand`: **works.** HAI's division `{51, 3482}` (in province 4641) to
   province 1594 was acked `posted=1`, and the save 16 game days later has it in 1594. A division
   of a country the game's AI runs (ENG `{4713, 17237}` to 6103) was acked `posted=1` too, but
   that save has it in 9458 on a front order: the ack is all there is for it.
2. `CMoveCommand` (recipe v3): **works.** Three ENG divisions (`{51, 276}`, `{51, 285}`,
   `{4713, 182787}`) to province 9989 were acked `posted=1`; the save 1.5 game days later has all
   three with a `path` ending in 9989 and `move_priority=player_order`. One more (ENG
   `{4713, 45434}` to 3353) was acked `posted=1` with no save read for it.
3. A handle that does not exist: **refused, no crash.** Both commands acked `posted=0|guard=1`. So
   did a redeployment with no land route (Gibraltar, state 118, to state 126).
4. `COrderGroupCommand`: **crashed the game.** Group `{53, 15318}` with unit `{51, 276}` gave an
   access violation at `0xc0c5ef` (in `0xc0c530`, called from `0xc0b990`, called from the
   command's validity check, return address `0x18e73fc`). The check loops the unit handles at
   +0x30, resolves the group handle at +0x48 through `0x228e830`, calls `0xf7b240` on the object,
   then `0xc0b990` on object+0x48, which indexes the table at `[0x1433ee030]+0x340` by a dword it
   reads there. The minidump has that index as `0xad7a88a0`: garbage. So the object that
   `{53, 15318}` resolved to is not what the check expects at +0x48. Candidates, none tested: the
   army's handle type is not the save's 53 here, the handle wants the theatre or army group
   rather than the army, or the fields the factory leaves at zero (+0x50, +0x58) are read. The
   entry was marked `unsafe` and left unposted until one of them was shown offline (#537). Two of the
   candidates are about the group handle, which `CSetOrderGroupExecutionTypeCommand` carries
   too, and the other army and plan layouts are as unproven: post none of them with
   `--allow-static` before #537 has an answer. Read since, and not posted: the handle at +0x48
   is a theatre's, not an army's ([below](#the-crash-read-offline-537)); the check of
   `CSetOrderGroupExecutionTypeCommand` (0x18e6650) does cast its handle to `COrdersGroup`.
5. The plan's handle (`COrderExecuteCommand`): **not run**, the session ended at the crash.

What the save showed beyond the layouts: **an order to a division of an AI-run country holds
only until the allocator's next pass.** Fifteen ENG divisions moved from state 452 to 447 by the
controller (ten in one game hour, five in the next) were all acked `posted=1`; there is no save
between, so the acks are the evidence that they were taken. 16 game days later 1 was in state
447, 3 were elsewhere (two on a path to province 7244, one standing in 9947, none with a player
order) and 11 were in state 452, sent back or never left: the save cannot tell which. Three moved
from state 126 to 130: 0 there, 2 elsewhere on other paths, 1 at the source. A unit order has to come with the mod-route steering for the
same front (`thin` at the source, `reinforce` at the destination), which that probe did not
deliver, and that pairing is still to be measured.

## Why the redeployment was refused (#660)

In rehearsal 10's micro arm (GER, 1942-07-19 to 09-01, at war with SOV and losing Poland) the
DLL acked every one of 95 `CStrategicRedeploymentCommand` posts `posted=0|guard=1|check=wrapper`,
for 33 divisions and three targets (province 6558 in state 86, Poznan, for intents from states 91
and 79; 9496 in state 64, Brandenburg, from state 46). In the same session three
`CMoveCommand` posts of other GER divisions to 6558 were acked `posted=1`, and the S2 check of the
same day had a redeployment taken through the wrapper (G4, `posted=1|check=wrapper`).

Read from the executable (not posted):

- The command's slot 9 (`0x140aa40`) only forwards to the action at +0x28,
  `CUnitStrategicMoveAction` (vtable `0x2a2c938`), slot 10, `0x12ca140`.
- `0x12ca140` checks, in order: the handle at action+0x10 (command +0x38) resolves and, with the
  class tests on (the wrapper), casts to `CArmy`; the province at +0x18 (command +0x40) is in the
  province table; then `0x12c8ec0(action, province, replace, 1)`.
- `0x12c8ec0` starts from where the division stands (`[unit+0x1f0]`; with `replace` 0 and orders
  standing it starts from the end of them instead) and calls the path search `0xe9e5e0` (a thin
  wrapper of `0xe9f690`, mode 2) for a route to the province. In check mode it returns whether a
  route was found. `kind` (+0x48) is not read by the check at all.

So the refusal is not the handle (the same handles took `CMoveCommand`; the wrong-class test is
passed, as G4 shows), not `kind`, and not `replace`: it is the strategic path search finding no
route. `CMoveCommand`'s check (0x12c9c50) asks only the unit's can-move test of the province, and
leaves the path to the execution.

**The rule, from a rig probe (#731, 2026-12-26).** The same save (R10_S4e_1942, 1942-07-19), GER
run by the plain game AI, paused, 15 posts through the engine's wrapper, one division each
(`C:/dev/hoi4-rehearse/micro/probe/redeploy-probe.txt`):

| destination | land battle in it | posts | taken |
|---|---|---|---|
| rear GER provinces 6521, 241 | no | 5 (3 of them from front provinces, 1 from a province in battle) | 5 |
| enemy-owned, GER-controlled rear provinces 549 (FRA), 417 (POL) | no | 2 | 2 |
| second line 3434 | no | 1 | 1 |
| GER provinces next to SOV provinces and SOV divisions, 3414 and 3485 | no | 2 | 2 |
| 6558, 9570, 11260, 3483 | yes | 5 | 0 |

**A strategic redeployment is refused when its destination province has a land battle in it.**
The start does not matter (from the front and from a province in battle were both taken), nor
ownership, nor being next to the enemy. The targets refused in rehearsal 10 were battle provinces:
the controller sent each division to "where most own divisions stand" in the state, which on a
front is the province being fought over.

What the controller does about it (micro/tactical.py): `target_of` sends a redeployment to a
province of the destination state with no land battle in the save the divisions came from (the
units-only read takes the battles too: 0.15 s on a 78 MB save, against 0.08 s for the units
alone), and as a `CMoveCommand` when every province has one. A battle can start between the save
and the post (the save can be up to 72 game hours old). Since #810 a redeployment the game's check
refuses marks its province (`Intent.refused_at`): the orders of the same pass aimed there are not
posted (an `aimed away` row), and the next hour the intent's redeployments, and its hold
re-orders, go to another province of the state, avoiding refused provinces the way they avoid the
battles of the save. After `RETARGETS` (2) refused provinces the intent falls back to #660: its
orders go as `CMoveCommand` marches, a `posted` row with `instead_of`, and `retry: true` for a
division that was refused before. Each refusal counts as one of the division's `MAX_TRIES`, and
the caps are unchanged. Why: in the live bench runs (#734, #798) the game took 405 of 489
redeployments (83%) and 131 of 194 of the marches #660 sent instead (68%).

## Why marches are refused live (#805, open)

In the live bench runs (#734, #798), the game's own check refused 38 to 48 `CMoveCommand`
marches a run, a third to a half of those posted. None of the refused divisions was retreating
or on the rails in the save the controller read (#775). The refusals follow the division, not the
province: over 8 runs, 170 of 293 refused marches had another division's order to the same
province taken in the same hour, and when the refused division was asked again, 132 of 210
retries were refused again.

A rig probe on 2026-12-27 posted 21 marches from the bench's start save (MICRO_PROBE1,
1942.7.19.9, GER run by the plain AI; `C:/dev/hoi4-rehearse/micro/probe/march-probe.txt`):

| case | posts | taken |
|---|---|---|
| not in battle, adjacent / 3-5 / 13-19 / 25-36 provinces away | 12 | 12 |
| not in battle, into a province with a land battle | 2 | 2 |
| in a battle, to an adjacent province / 15 away | 4 | 4 |
| in a battle, 17 provinces away (state 228) | 1 | 0 |
| the two marches the live run had refused (state 91 to province 552) | 2 | 2 |

Distance, a battle where the division stands and a battle at the destination are not the rule.
The marches the live run had refused were taken from the save that run started on, so what
refuses them changes during play. Not yet tested: the order the AI gave the division that hour,
who controls the destination by then, and whether it can still be reached over land.


**The same-hour probe (#833).** Set `HOI4_PROBE_805` to a folder for a rig run. Then a march the game
refuses asks for an autosave (`CAutosave`) and keeps a copy, `refusal-<hour>-<division>.hoi4`, with a
JSON sidecar naming the refused division and the divisions taken in the same pass. It takes at most
4 copies a run, 24 game hours apart. `python -m hoi4_harness.micro.probe805 <folder> GER` compares
refused and taken divisions in each copy: the fields of the division block, a few of their values
(`move_priority`, supply, movement, organisation), the army and the plan types the division is
scheduled in, and the side it is on in a land battle. Nothing of the save's header is printed. In
the bench's start save, 115 of 127 GER divisions read `move_priority=front_order` and one
`ai_player_order`, so the value at the moment of a refusal is the first thing to look at.

**The same-hour copies, read (2026-12-27).** The micro_v2 bench runs kept 8 copies
(`C:/dev/hoi4-rehearse/micro/probe805/`). Five were written within 4 game hours of their refusal;
the other three 12 to 108 hours later, which is too late to read the division's state then.
Of the five:

| copy | division | what the save shows |
|---|---|---|
| refusal-57609 | 34:51 | `retreat=yes`, 30 days out of supply, organisation 1.5 |
| refusal-57685 | 78:51 | `retreat=yes`; the destination, 388, is held by SOV |
| refusal-57771 | 45:51 | no `move_priority`, organisation 11.7: most likely just out of a retreat |
| refusal-58417 | 104:51 | defending in a land battle, `player_order` |
| refusal-58470 | 20918:4713 | the destination, 552 (state 66), is held by SOV and cannot be reached over land GER or its allies hold |

A player sees both of the clear causes: a retreating division takes no orders, and a march does
not go into an enemy-held province beyond the line. The controller now leaves retreating
divisions out until a save shows them standing, instead of ordering them last. It also sends no
order into a province the save shows another country controlling (`own_units.others_of`,
`tactical.target_of`). When every province of the destination state is held by another country,
the intent gets no march, and the reason given is that an attack intent can take the state back.
The model's intent listing counts the orders the game refused. The controller reads a save up to
72 game hours old (`own_units.FRESH_HOURS`), so a division that started retreating after that
save is still refused. Five copies are a small sample: the rule is not settled, and the issue
stays open.

## The crash, read offline (#537)

From the minidump of the 2026-12-25 session and the executable on disk. Nothing in this section
has been posted into a game: it is the reading that the next rig session has to test, and the
layout is not `confirmed` until it has.

**What the check expects.** `COrderGroupCommand`'s validity check (0x18e7340, vtable 0x2a917e0
slot 9) opens with three typed handle tests:

```
18e735e: add  rcx, 0x48
18e7362: call 0x1410f7270      ; +0x48, cast target .?AVCTheatre@@
18e736f: lea  rcx, [rdi + 0x50]
18e737c: call 0x1418e61d0      ; +0x50 when not null, cast target .?AVCTheaterGroup@@
...
18e73d2: lea  rcx, [rdi + 0x48]
18e73d6: call 0x14228e830      ; resolve the handle
18e73db: mov  r15, rax
18e73e1: call 0x140f7b240      ; mov eax, [0x1433f0b1c]: 1000 in the minidump
18e73e6: cmp  dword ptr [r15 + 0x8c], eax   ; the count of the theatre's array at +0x80
18e73f3: lea  rcx, [r15 + 0x48]
18e73f7: call 0x140c0b990      ; the country of the tag at theatre+0x48
...
18e7550: call 0x1410f7150      ; +0x58 when not null, cast target .?AVCArmyGroup@@
18e7573: cmp  qword ptr [rax + 0x40], r15   ; the army group's theatre is this theatre
```

Read from the executable and not posted: +0x48 is a `CTheatre`, +0x50 a `CTheaterGroup` and +0x58
a `CArmyGroup`. The second
constructor (0x18d1040) agrees: it takes the units and one `CArmyGroup` and fills +0x48 from the
army group's +0x40, +0x50 from 0xc49350 of it and +0x58 from its own handle. The execute function
(0x18de850) calls 0xf755b0 on the theatre when there are no units, and otherwise 0xc45550 with the
theatre group, the theatre, the units and the mode, then hands the result to the army group
(0xc44150): it builds an army, and the three handles say where it goes.

**Why an army got through.** Each typed test is this shape (0x10f7270):

```
10f7279: call 0x142352c40      ; movzx eax, byte ptr [0x143146920]
10f7280: test al, al
10f7282: je   0x1410f72af      ; byte 0: resolve and dynamic-cast to the class
10f729e: call 0x14228e830      ; byte 1: resolve, and test for null only
10f72a3: test rax, rax
10f72a6: setne al
```

The byte at 0x143146920 is 1 in the minidump, and 1 in the executable's `.data` on disk. With it
set, the test is "the handle resolves to something", not "to a theatre". The unit test (0x580ec0,
`CUnit`) and the army test (0xbbefe0, `COrdersGroup`) have the same shape.

The engine does not leave it set when it validates a command it is about to execute (0x22ce817).
Its wrapper clears the byte around the call and puts it back:

```
22e2f05: call 0x142352b90      ; save the byte, write 0
22e2f14: call qword ptr [rax + 0x48]   ; slot 9, the validity check, class tests on
22e2f1f: call 0x142352bf0      ; restore
```

0x22e2ef0 has 24 callers; the one that validates and then executes is at 0x22ce817
(`call 0x1422e2ef0; test al, al; je ...; call qword ptr [rax + 0x50]`). The AI's wrapper calls the
slot directly (`2b6b8c: xor edx, edx; ...; call qword ptr [rax + 0x48]`), and so does our DLL, which
copied it (`mod/command_dll/llmb_cmd.c`, `valid(obj, 0)`). The frame above the check on the dump's
stack is `llmb_cmd.dll+0x2484`, not 0x22e2f17. **So the crash was in the DLL's own check before the
post, made with the class tests off; the weak guard is ours, not the engine's.** Through
0x22e2ef0 the cast at 0x10f72af would have failed for the army and the check would have returned
false. As the DLL calls it today, its guard refuses a handle that resolves to nothing, as the rig
saw, and does not refuse a handle of the wrong class, for any command. That was the DLL at the
time of the crash; it now validates through the wrapper ([The DLL's guard](#the-dlls-guard-542)).

**What the dump holds.** `r15`, the object `{53, 15318}` resolved to, is 0x28501784f50:

```
+000: f0b309c4f67f0000 35000000d63b0000    vtable hoi4+0x29db3f0 (COrdersGroup), id {53, 15318}
+040: 00b277fa84020000 a0887aad84020000    +0x48: a pointer, 0x284ad7a88a0
```

As read, not posted: a theatre keeps its country's tag at +0x48 (the theatre's own code reads it
there, `f755e2: lea rdx, [rbp + 0x48]`, and the execute path compares a unit's tag with it,
`c4567e: mov edx, dword ptr [rdx + 0x48]`); an army keeps a pointer there. 0xc0c530 took the low
dword of that pointer, 0xad7a88a0, as the tag (`rdx` = 0xffffffffad7a88a0 after the sign
extension), and read `[0x28474b70c00 + 4*rdx]` = 0x2832aa12e80, the address the dump's
exception record gives for the read. The posted bytes are on the stack of the dump as well:
factory 0x18d8430, `(0x48, 4, 0x35)`, `(0x4c, 4, 0x3bd6)`, one append `{0x33, 0x114}`.

**The three candidates of the issue.** The handle type: yes, in the sense that 53 is an army and
the field wants a theatre. The army of the crash sits under `theatre={ id={ id=2 type=67 }` in
that session's save, and 67 is a constant in the executable (`f7c9d6: mov dword ptr [rsp + 0x40],
0x43`, beside the id counter).
A wrong field offset: no, +0x28, +0x30 and +0x48 are where the constructor and the check read
them. The fields the factory leaves at zero: no, the check takes a null +0x50 and +0x58 and the
crash is before +0x58 is looked at. The three constructors that had not been read (0x18d1040,
0x18d1400, 0x18d16b0) write the same three fields; 0x18d16b0 sets mode 1 and takes no units.

**The proposed layout** (in `cmd_layouts.json`, `static`): mode 0 at +0x28, one unit handle per
division appended at +0x30, the theatre's `{type, id}` at +0x48, +0x50 and +0x58 left null. The
check fails when the theatre's count at +0x8c is not below the limit (1000 in the minidump).

Mode 0 has per-unit tests: every unit in that theatre already (0xc52e90 of the unit equal to the
theatre), and at least one passing 0xc54b70. **They are skipped when 0x749210 is true of the
theatre's country** (`18e740f: jne 0x1418e7540`). 0x749210 asks 0x1f8860 whether the country's tag
is absent from a list of 0xa0-byte entries at the game state's +0xf8, which reads as the list of
human players: true for a country no human plays. For an AI-run country, then, the check does not
test that the divisions are in the theatre, and a post naming divisions of another theatre would
likely be taken and executed. "U is in T" has to be enforced on our side, from the save.

**What this means for the controller.** As read, not posted, this is the "new army from the
selection" command. The UI function that posts it (0x10f5cc0) posts `COrderAssignCommand` instead
(0x10f6039, constructor 0x18cfb50, int 0, flag 1) when the drop has a target (`10f5d6d: je
0x1410f60d1` picks between the two), and that command's check
casts its handle at +0x40 to `COrdersGroup`. So the command that moves a division into an existing
army is probably `COrderAssignCommand` with the army's handle at +0x40. That is the next thing to
read and test, after this one.

### Divisions into an existing army (#869)

Read from the executable, not posted. The UI's drop of a selection on an army card posts
`COrderAssignCommand` with the army's handle `{53, id}` at +0x40, the int at +0x48 at 0 and the
flag at +0x4c at 1 (0x10f6039, constructor 0x18cfb50).

- **Check** (0x18e6c60): refuses an empty unit list ("no units specified"), an invalid unit
  handle, and a unit whose army is in a border war; then passes when +0x40 is a `COrdersGroup`
  (0xbbefe0). That cast is a null test when the class byte is set (0x142352c40), the raw path of
  the #537 crash, so the layout needs the class tests like `COrderGroupCommand`.
- **Execute** (0x18dc510): resolves +0x40 without a cast; looks a plan up by the int at +0x48
  (0xc44050), and with 0 falls back to the army's first live order; for each unit of the army's
  country (others are skipped: unit+0x1d8 against army+0x3c), takes it out of its old army
  (0xc493e0) and, with the flag set, puts it on the army's order holding the fewest divisions.

`orderassign.py` builds it from a text save: the army is one of the country's `orders_group`
blocks, each division a member of another army of the country, at most 5 a post. It posts only
with `unproven=True` and behind the class-test guard.

**The rig test of #869 (2026-12-27, run twice from the same save, the same result).** GER on the
plain game AI, the ger_1942 bench save. Divisions 27 and 55 of Army 3 were assigned into Army 4
(acked `posted=1|guard=0|check=wrapper`); 50 and 89 of the same army and state were only marched
to a province of Army 4's main state. The next save had 27 and 55 in Army 4: the command does what
was read. By day 1.5 the AI had moved 27 into Army 9; 55 stayed in Army 4 to day 7 but never left
its state. Both marched divisions were in Army 4's state by day 7. So on an AI-run country an
assignment changes the army, not where the division goes, and the AI may take it out again. The
layout stays `static`: the command works, but it does not keep divisions at a destination. The
script and saves are in the rig's `micro/probe869` folder.

**The rig test** is in #537: a save first, the game paused, a handle that resolves to nothing,
a save again, then one division into a new army in its own theatre. No division of another
theatre is posted on purpose: the engine's check skips that test for an AI-run country. A
wrong-class handle is posted on purpose only in the #542 check below, on a `confirmed` command
and only after a state read and a valid post have both been acked `check=wrapper`.

### Behind the guard: `ordergroup.py`

The entry was `unsafe` while the DLL could not refuse a handle of the wrong class. It can now
([The DLL's guard](#the-dlls-guard-542)), so the entry is `static` with `"needs": "class_tests"`,
and three things stand between it and a post. None of them has been run against a game.

1. **`recipe_for` refuses it** unless the caller passes `class_tests=True`, which means "the DLL
   answered a state read with `check=wrapper`" (`CommandChannel.class_tests_on`).
   `--allow-static` alone builds nothing, so `scripts/cmdpost.py` cannot post it.
2. **The recipe carries `FLAG_CLASS_TESTS` (32).** The DLL does not build a flagged command when
   its validity check would take the raw path at that moment, and says
   `refused|class tests are off on this thread`. A flagged recipe is sent as recipe v4
   (v3's bytes under the magic `LLM4`), which a DLL from before the flag refuses as malformed
   where it would have ignored the flag; `ordergroup.post` reads the ack's `check=` back as well.
3. **`ordergroup.placement` takes every handle from a save.** The theatre is one of the country's
   `theatre` blocks with `type=67`; each division is a `member={ unit=... }` of an
   `orders_group` nested in that theatre. A division of another theatre is refused there,
   because the engine does not test it for a country no human plays (0x749210, above). There is
   no argument that could name an army where the theatre goes; a member whose handle has the
   theatre's type or its army's is refused, and beyond that a member's type is the save's word.

`ordergroup.post(channel, save_text, tag, theatre, divisions, unproven=True)` is the whole
interface; without `unproven=True` it refuses a layout that is not `confirmed`. The rig steps
of #537 are to go into rehearsal 10 (#571) in the order the guard needs: first a state read and
a valid post acked `check=wrapper`, then the handles that resolve to nothing, then the real post.

## The DLL's guard (#542)

Built and tested offline; not yet posted into a game. The live check belongs to rehearsal 10
(#571) and is written out on #542.

**What the DLL does now.** Before it posts a command it asks the command whether it is valid
through the engine's wrapper, 0x22e2ef0, not through the vtable slot. The wrapper saves the byte
at 0x143146920, writes 0, calls slot 9 and restores the byte, so the typed handle tests inside
the check cast the object to the class they name. A handle of the wrong class is then refused
like one that resolves to nothing: destroyed, not posted, `posted=0|guard=1`. Every ack names the
path it took and the byte after it: `check=wrapper|lax=1`, or `check=raw` when the slot was called
directly. A state read (which posts nothing) names the path a post would take now;
`CommandChannel.class_tests_on()` asks it. The DLL also logs `llmb_cmd validation wrapper (pid N)`
(or `raw`) once, before its ready line, and `cmdchannel.validation(transport)` reads it, but that
line only says the wrapper is compiled in. **The gate for anything that leans on the class tests
is an ack with `check=wrapper`, never the log line.** If the wrapper is compiled in and either of
its two signatures does not match at load, the DLL does nothing at all, as for its other
addresses.

**The threads, as read from the executable.**

- The byte has three accessors and no other reference in `.text`: 0x2352b90 (save and write 0),
  0x2352bf0 (restore) and 0x2352c40 (read; 313 call sites, the typed tests). The two writers are
  called from the wrapper and from one other function, 0x2402fc0, which is `CNetworkServer`'s
  vtable slot 20: multiplayer hosting, not reached in a single-player game.
- The wrapper has 24 call sites. Five are in the session's command code: 0x22ce817 (validate,
  then execute, in 0x22ce760), two in 0x22d0460, which calls 0x22ce760, and two in 0x22ceee0.
  0x22d0460 is called from 0xe158e0, which is called from vtable slot 4 of `CInGameIdler`
  (0xe46a70) and of `CFrontEndIdler` (0xb92710): the idler's per-frame function. Its other
  callers are two console handlers (reached from the command table at 0x3760), `CLargefileHandler`
  slot 11 and `CProxyServer` slot 2 (multiplayer transfer), and 0x1e74680, reached from the
  front-end idler's slot 4 through 0xbb86d0. 0x22ceee0 is entered by a jump from 0x22cec60,
  whose own caller was not found (no direct call, no vtable).
- The other nineteen sites are in interface code. The owners that resolve by vtable or by a
  bound lambda's type: `CRepairOrderWindow`, `CCountryConstructionsView`, `CAgencyUpgradesWindow`,
  `CAutoImportPriorityWindow` and `CCountryTradeView`, `CEquipmentUpgradeDesignerWindow`,
  `CNaviesView` and `CLeaderGroupPortrait`, the industrial organisation's `CTraitTreeItem`. One
  site's function (0x209a450, called from 0x209d4b5) has no owner found; it sits between the
  trait tree's functions.
- The engine has its own "is this the main thread": 0x2561120 reads a thread-local flag that
  0x2561140 sets, from two call sites, both on the start-up path (0x128680 and 0x210e6d0, which
  only 0x128680 calls). The functions that hand
  out a new object id (0x228e8b0 and its neighbours, beside the handle lookup at 0x228e830)
  assert it, with the text `ThreadIsMainThread() && "You are probably not allowed to do this here"`.
  A command's execute makes objects with new ids, and the pump calls execute straight after the
  wrapper (0x22ce82d), so the pump is on the main thread. That the interface code is on it too
  is taken from what it is (window and widget classes, drawn and clicked from the idler), not
  from an assertion read at each site.

**Why the save and restore cannot interleave.** The hazard is two writers on two threads: one
saves 1 and writes 0, the other saves that 0, the first restores 1, the second restores 0, and
the byte is left at 0. In a single-player game every engine writer whose caller was found is on
the main thread, as above. The DLL posts from its `Present` hook and cannot tell from the file which thread that is,
so it asks the engine at each post: it takes the wrapper only when 0x2561120 says this thread is
the main one. Then the DLL's call and the engine's calls are on one thread and each window (save,
check, restore) is closed before the next opens; `Present` is not called from inside a validity
check. On any other thread the DLL calls the slot directly and the ack says `check=raw`: the
guard it had before, which refuses only a handle that resolves to nothing.

What is left is a reader on another thread (a worker running a typed test) seeing 0 during the
DLL's window. It then casts instead of only resolving: a handle of the right class still passes,
and only a wrong-class handle changes outcome, from being read as the wrong class to being
refused. Assumed, not read: that the engine's own wrapper calls from the interface and the pump
already expose a worker to the same thing, so that the DLL adds windows and not a new condition.
Whether workers run during those windows, or at `Present`, was not established.

Not shown from the file: that the main thread is the one `Present` runs on. If it is not, the
state read and every ack say `check=raw`, the rehearsal check stops at its first step (a state
read, before anything is posted), and the class check has to be done on our side from the save.
On the raw path `lax` is read off the main thread and can catch the engine's own window, so
`lax=1` is only an invariant beside `check=wrapper`.

Single-player only. `CNetworkServer`'s writer and the transfer classes were not followed to a
thread, and the DLL does not check that the game is single-player: when the game hosts, the
one-thread argument is unproven.

**How it is found.** `cmdmap.validity_guard` finds the wrapper by its shape (the two calls
around `call [rax+0x48]`), checks that both callees name one byte, that the byte is 1 in the
file, that the slot is the one the AI's post wrapper calls, and finds the predicate as the
function the `ThreadIsMainThread()` assertions call. If any of it is missing it returns nothing,
`gen_signatures.py` leaves the wrapper out of `signatures.h`, and the DLL keeps the raw call and
says so. With it, the DLL checks the first 24 bytes of both functions at load like its other
addresses. `tests/test_542_validity_wrapper.py` compiles the DLL's validation path against a
stand-in engine: a wrong-class handle is acked `guard=1` through the wrapper, and the same
program built without the wrapper fails that check.

## The diplomatic action's arguments (#709)

`CDiplomaticActionCommand` is built in two stages (`build_action` in `llmb_cmd.c`, layout in
`cmd_layouts.json`): the action by its own constructor (`CNonAggressionPactAction` 0x1188110,
`COfferMilitaryAccessAction` 0x1188290, `COfferJoinFactionAction` 0x16a1620), then the command
0x1187440 that owns it. The action constructor takes three arguments by reference: the actor's
country index, the target's, and a "when" (two pointers into the image and today's date read
from the game state).

**Whether the constructor copies them is unproven.** Nobody has read the three constructors'
bodies for it, and the one live post on record (the NAP send of rehearsal 10, D1) cannot tell a
copy from a kept reference that happened to still hold the right bytes when the game read it.
The stand-in constructor in `tests/data/llmb_cmd_desk.c` copies; that is the test's
assumption, not evidence about the game.

So the DLL does not depend on it. Until #709 the three were locals on the render thread's stack,
valid only for the call. Now they are one 32-byte block (`action_args_t`) from the game's own
`operator_new`, filled before the constructor is called, so a constructor that keeps the
pointers still reads the right values after `build_action` returns
(`tests/test_709_dll_hardening.py`, a stand-in constructor that keeps them).

The DLL never frees that block. Freeing it after the constructor returns would be safe only if
the constructor copies, which is the unproven part, and the DLL has no `operator delete` of the
game's to free it with. The cost is a bounded leak: 32 bytes per action built (posted, or
refused by the engine's own check), one per diplomatic send. If the constructors are read and
found to copy, the block can go back to being a stack local; record the disassembly here when
that is done.

`build_event` and `build_named` pass the country by reference too, and since #709 follow the
same rule: a 4-byte block from `operator_new`, null-checked and never freed (one per event
answer or focus or doctrine pick built), in place of the stack `int32_t` tag they used to
pass. The hosts in `tests/data/llmb_cmd_desk.c` and `tests/data/llmb_cmd_named.c` check the
constructor is handed that block. Every unit command still reads its `{type, id}` struct from
the recipe's blob, which lives only for the post. CPauseGame
is the one constructor read to copy its argument (the user name, into +0x28).
