# llmb_cmd.dll — the command channel (#479)

The Python side of the command route (docs/llm-control-design.md). A small native DLL loaded into a
**running** hoi4.exe from a folder **outside** the game install. It builds a `CCommand` from a baked
recipe and hands it to the game's session post function, the one the UI posts through (step 3; the
generic AI wrapper is not used). It is the same command object the UI and the game's AI build, so
the order is charged and validated by the engine, with no console, click or keypress. The person is playing another country; single-player only.

## Build (offline, no MSVC)

```
python mod/command_dll/build.py \
    --exe "C:/Program Files (x86)/Steam/steamapps/common/Hearts of Iron IV/hoi4.exe" \
    --out <a build dir outside the install> \
    --cc <path to clang>        # or set LLMB_CC, or put clang on PATH
```

The toolchain is llvm-mingw (clang + lld + mingw-w64, self-contained, no MSVC). `build.py` first
runs `gen_signatures.py` to read the executable (read-only) and write `signatures.h` — the PE
timestamp and the first bytes of the session-post / operator-new / local-user functions (and of
the validity wrapper and the main-thread predicate, #542), plus the command-sink singleton and the
vtable offsets of the sink getter and the command's validity check — then
compiles `llmb_cmd.c`. `signatures.h` and the built `.dll` are generated per game build; only the
shipped ones below are committed.

The build line has `-Wall -Wextra` (`build.WARNINGS`). The Windows CI job (#685) installs a pinned
llvm-mingw, builds the file with that line plus `-Werror` against stand-in `signatures.h` files
(`tests/test_709_dll_hardening.py`), and runs every test that compiles it; under CI a missing
compiler fails those tests rather than skipping them (`tests/llmb_cc.py`).

## The ready-made DLL (#1053)

Players have no compiler, so `src/hoi4_harness/data/command_dll/<game version>/` ships the DLL, the
`signatures.h` it was compiled with and `manifest.json` (the hoi4.exe it was built for, the hashes
of the DLL and of every source it came from, the compiler). After a change to `llmb_cmd.c`,
`gen_signatures.py`, `build.py` or `cmdmap.py`, or a game patch:

```
python scripts/ship_command_dll.py --cc <the pinned llvm-mingw clang of ci.yml>
```

It is used only when the installed hoi4.exe has the manifest's size and SHA-256, the DLL's own
bytes match and the sources beside the package are unchanged (`shipped_dll.py`); it is copied under
the sessions folder before loading. A stale one is refused at start and fails CI, which also
rebuilds it from the committed `signatures.h` and compares the bytes.

## The AI command log (#1625)

Once the filter's classes are installed, the harness asks the DLL (filter op 6) to log each AI
command of the naval classes that reaches the filter: `LLMB|v5|dll|aicmd|vt=<class vtable RVA>|
verdict=passed/dropped/dropped_mixed/cut|n=<units>|units=<type:id,... first six>|at28=<type:id>|
ms=<tick>`. The AI's thread only fills a slot of a lock-free ring; the main thread writes the
lines once a frame, at most 600 a minute, and once a minute how many it left out or lost.
`cmdchannel.ai_command_line` reads a line and names the class. The log is for people; nothing
reads it back to the harness or the LLM. A DLL from before refuses the op and the filter works as
it did.

## Safety

- Never writes to the game install. The DLL and its log live in the `--out` folder.
- At load it checks `signatures.h` against the running image; on any mismatch it logs the reason and
  does nothing. `python scripts/cmdprobe.py` confirms the match from outside, read-only, first.
- Injection and posting run only when explicitly enabled, into a `game` PID from a rig `pids.json`,
  with the save text and non-ironman (the `memchannel` gate). Default is off.

## How a command is built and posted

The UI's way, read off the executable and confirmed in the rig (P2, 1.20.2.1):

1. **Construct.** `operator new(size)`, then the constructor with up to four register arguments. A
   recipe marks each argument: an immediate, `USER` (the local user's name, an MSVC `std::string`
   that game-level commands such as `CPauseGame` take as their sender; the DLL reads it the way the
   UI does, `local_user(*game) + 0x40`), or `Blob(offset)` (a pointer into the recipe's 64-byte blob,
   for a struct the constructor reads by reference, e.g. a production line whose `{type, id}` sits
   at +8). **Factory mode** (`Recipe.from_factory`): the command's zero-argument factory, the one the
   network layer uses, then up to eight field writes past the CCommand base, for commands whose
   constructor takes more than four arguments or live objects.
   **Recipe v3** (#528, 256 bytes): up to twelve constructor arguments (the fifth onward on the
   stack; `CMoveCommand` takes nine), and factory entries that append to the command's own arrays
   (the divisions of an order, the provinces of a path) through the array's allocator. A recipe
   that fits v2 is still sent as v2, so an older DLL keeps working. `docs/unit-commands.md` has
   the unit and order layouts.
2. **Ask the command.** "Is this order valid now" (for a production order: the line exists and
   the amount is >= -1). No means the engine refused; the DLL destroys it and acks
   `posted=0|guard=1`. It asks through the engine's own validity wrapper (#542), which turns the
   class tests of the command's handles on for the call, so a handle of the wrong class is
   refused too. The wrapper saves and restores a global byte and its engine callers are on the
   main thread, so the DLL takes it only when the engine says the posting thread is the main one;
   otherwise, and for an image where the wrapper was not found, it calls the vtable slot the AI
   wrapper calls (`+0x48`), which refuses only a handle that resolves to nothing.
   `docs/unit-commands.md` has the reading.
3. **Post.** `session_post(sink, command, forced)`, sink = `(*singleton)->vtbl[0x88/8]()`, forced = 0
   as the UI posts (flag bit 0 sets it, as the AI does). The generic AI wrapper is not used: it
   dereferences a posting-country reference the DLL does not have.
4. **Ack.** `LLMB|v5|dll|ack|seq=<n>|ctor=0x..|posted=0/1|guard=0/1|check=wrapper/raw|lax=0/1|us=<µs>`
   in `llmb_cmd.log` beside the DLL (`check`: how step 2 asked; `lax`: the engine's class-test
   byte after it, 1 at rest); a malformed recipe is `LLMB|v5|dll|refused|...`. The ack says the session took the
   command; the effect is read back from the next save, as for the mod route.

### The clock in every ack (#481)

Each ack ends `|paused=0/1|speed=0..4`: the clock just before the post, read the way the game does
(`idler->vtbl[0x2f0]()` and the game state's speed field; `gen_signatures.py` finds both from the
shape of `CPauseGame`'s and `CSetGameSpeedCommand`'s Execute, and leaves them out, so `-1`, when
the shape is not there). The recipe flags past the first two:

| flag | meaning |
|---|---|
| 4 (`FLAG_IF_PAUSED`) | post only if the game is paused; otherwise ack `posted=0|skip=1` |
| 8 (`FLAG_IF_RUNNING`) | post only if the game is running; otherwise the same |
| 16 (`FLAG_STATE`) | post nothing; ack `state=1` with the clock, and `check=` the validation path a post would take now (#542) |
| 32 (`FLAG_CLASS_TESTS`) | build and post only when the validity check goes through the engine's wrapper; otherwise `refused\|class tests are off on this thread` and nothing is built (#537) |
| 64 (`FLAG_EVENT`) | build `CSelectEventOptionCommand` from the game's own pending-event record (#502): eight plain arguments (pending id, country, option, the lookup's RVA, four offsets); refused by name when there is no such record, it is another country's, its event has no handle or it has no scope, and `not on the game's main thread` when the record cannot be read safely |
| 128 (`FLAG_ACTION`) | build `CDiplomaticActionCommand` in two stages (#502): seven plain arguments (the action's constructor and size, actor, target, the two `when` pointers, the date's offset in the game state) |
| 256 (`FLAG_NAMED`) | build a command whose constructor takes game objects found by name (#725): nine plain arguments (country, shape, track, then how/a/b for each of two names) and the names, NUL-terminated, in the blob. `how` 1 is a finder (`a` returns the database, `b(db, name)` finds in it: focuses), 2 a symbol table (`a` interns the name without adding it, `b` is the global holding the database, whose robin-hood map is probed: doctrines). Shape 0 is `ctor(obj, &tag, object)` (`CSetNationalFocusCommand`, `CUnlockGrandDoctrineCommand`), shape 1 `ctor(obj, &tag, track, folder, subdoctrine)` (`CUnlockSubDoctrineCommand`). Main thread only (`not on the game's main thread` otherwise); a name the game does not know is refused by name (`the first name finds nothing in the game`) and nothing is built |
| 512 (`FLAG_RAID`) | build `CCreateRaidCommand` (#1022): twelve plain arguments (the country; the target and source kinds, risk level, auto launch and the source's tag packed in one; the target id, the source province, a ship, army, air wing and leader handle; the RVAs of the symbol lookup, the raid type table and lookup, the building descriptor's constructor and resolver; the state array's offsets and the province getter's slots) and three names in the blob (the raid type, the target and source building templates). Main thread only; a name or object the game does not have is refused by name, as is an air base, rocket site or naval base with no province (the engine's source check reads it with no null test). [docs/raid-commands.md](../../docs/raid-commands.md) |
| 131072 (`FLAG_ANSWER`) | only with `FLAG_ACTION`, and no command (#1475): whether the other country would agree to that request and why, as the send window of the diplomacy screen shows it. The request is built, never posted, and destroyed. The blob holds the RVAs of the engine's sum, list clear and is-it-the-AI functions with their first eight bytes, the list allocator and the needed total, and three offsets (`cmdchannel.likely_answer`). The ack ends `\|answer=1\|...\|can=1\|human=0\|yes=\|total=\|need=\|n=\|r0=+12 <text>`, `can=0\|reason=` for a request the game would not let go, or `human=1` for a country a person plays. Main thread only |

A recipe with a flag past 16 is sent as recipe v4: v3's 256 bytes under the magic `LLM4`. A DLL
built before the flag does not know that magic and refuses the message as malformed, where it
would have ignored the flag under `LLM3`. The DLL logs `llmb_cmd recipe v4 (pid N)` after its
v3 line, and `cmdchannel` sends v4 only to a DLL that did. A flag bit the DLL does not know is
malformed under any magic.

A DLL that knows `FLAG_NAMED` also logs `llmb_cmd named objects (pid N)`; an older one refuses
the flag as an unknown bit, so a named recipe sent to it posts nothing. One that knows
`FLAG_RAID` logs `llmb_cmd raids (pid N)` the same way.

The check and the post happen in one frame on the render thread. The session runs a command a
few frames after it takes it (rig: a pause shows 139 to 154 ms after the post, a resume 30 to
49 ms), and the pause getter changes only then, so `clock.Clock` reads the state back until it
shows the new value before it lets the next conditional post go.

The sink getter and the pause getter are virtual calls on "the current idler". That object is the
in-game idler only while a game is on screen (in the menus it is the front-end idler, where the
same slots are other functions), so the DLL compares its vtable with `CInGameIdler`'s
(`LLMB_INGAME_IDLER_VTABLE_RVA`) first: no game on screen means `no game yet` for a post and
`paused=-1|speed=-1` for the clock.

Argument layouts live in `src/hoi4_harness/data/cmd_layouts.json`; `cmdchannel.recipe_for(name,
...)` builds a recipe from a layout and refuses one the rig has not confirmed.

## What is verified where

The compile is checked by running `build.py` against the installed executable (CI is Linux-only
today; a Windows runner that builds the DLL would come with #472). The runtime is proven only in the
rehearsal rig (never on the user's real game); the rig results are on #479 and #502.
