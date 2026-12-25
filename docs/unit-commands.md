# Unit, order and front commands (#480, #528)

What a player's orders to divisions and armies are inside hoi4.exe 1.20.2.1, read from the
executable as a file: the command classes, their object layouts, their constructors' arguments,
and where the ids they need come from. It is the map the front controller (#480) posts through.

**Two rows are proven in the rig, one crashed it, the rest are `static`.** `static` means read
from the disassembly, checked against the image by `cmdmap.check_layouts` (constructor, factory
and object size), and not more. A row becomes `confirmed` in `cmd_layouts.json` when the rig has
posted it and a later save shows the effect (#528 clause 6); the production commands went the
same way (#479, #502). A row whose post crashed the game is `unsafe`, and `recipe_for` refuses it
whatever flag is passed. The rig's results are in [What the rig showed](#what-the-rig-showed-2026-12-25).

| Command | Status |
| --- | --- |
| `CStrategicRedeploymentCommand` | confirmed: posted, the division arrived |
| `CMoveCommand` | confirmed: posted, the save shows the path as a player order |
| `COrderGroupCommand` | unsafe: crashed the game inside its own validity check |
| the other seven | static: not posted |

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
| `COrderGroupCommand` | 0x60 | AI, UI | 0x18d1260: array of unit pointers, army, parent (0) | mode +0x28 (0), unit handles +0x30, army +0x48, parent +0x50 (null when the argument is 0), a null handle +0x58 | v3 factory 0x18d8430: fields and one append per division |
| `CSetOrderGroupExecutionTypeCommand` | 0x38 | AI, UI | 0x18d4050: army, execution (0 careful, 1 balanced, 2 rush) | army +0x28, execution +0x30 | v2 |
| `COrderUnassignCommand` | 0x50 | AI, UI | 0x18d36a0: unit, plan, flag (1), flag (0) | unit handles +0x28, plan +0x40, flags +0x48, +0x49 | v2 |
| `COrderAssignCommand` | 0x50 | AI, UI | 0x18cf8e0: pointer to a unit handle, the live plan object, int; three more forms (0x18cfb50, 0x18cfe10, 0x18d00e0) take an array of units and a flag | unit handles +0x28, plan +0x40, int +0x48, flag +0x4c | v3 factory 0x18d8000 |
| `COrderExecuteCommand` | 0x38 | AI, UI | 0x18d0f40: plan, int (0), flag, flag | plan +0x28, int +0x30, flags +0x34, +0x35 | v2 |
| `COrderNewFrontCommand` | 0x70 | AI, UI | 0x18d1b30: seven arguments, live army and province arrays | two handles +0x28, +0x30, arrays +0x38, +0x50, int +0x68, flags +0x6c..+0x6e | not laid out |
| `COrderNewFallbackCommand` | 0x60 | AI, UI | 0x18d1920: the live army, then arrays of units and provinces (not read further) | handle +0x28, arrays +0x30, +0x48 | not laid out |
| `COrderSetPathCommand` | 0x58 | AI, UI | 0x18d3120 | handle +0x28, int +0x30, array +0x38, flag +0x50 | not laid out |
| `COrderDeleteCommand` | 0x38 | AI, UI | 0x18d0cc0 | handle +0x28, int +0x30 | not laid out |

`COrderGroupCommand` is how a division changes army, and so front: the UI builds it when
divisions are dropped on another army. Its constructor walks an array of live unit objects and
keeps the handle of each one that passes the unit's own check (0x18e8b00), so the finished object
holds handles only. The class has three more constructors (0x18d1040, 0x18d1400, 0x18d16b0;
the last sets mode 1) that were not read; the layout is the form of the one call site at
0x10f611a, mode 0 with no parent. The factory recipe writes those handles directly; the checks the constructor
ran are then the engine's to make when it executes the command. The rig's answer was a crash inside
the command's validity check (below, #537), so the layout is `unsafe` and is not built.

The plan commands need the plan's handle, which is the open point above. The army commands do
not: an army's `{type, id}` is in the save.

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
   entry is `unsafe` and stays unposted until one of them is shown offline (#537). Two of the
   candidates are about the group handle, which `CSetOrderGroupExecutionTypeCommand` carries
   too, and the other army and plan layouts are as unproven: post none of them with
   `--allow-static` before #537 has an answer.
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
