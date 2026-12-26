# The DLL channel: the fallback if the memory mailbox fails

Status: superseded. This was the design-time plan for channel (c) of the live-actions plan. The
DLL that was built from it is `mod/command_dll/llmb_cmd.c`, driven from Python by
`src/hoi4_harness/cmdchannel.py` (there is no `dllchannel.py`), and it posts the game's own command
objects rather than console lines ([llm-control-design.md](llm-control-design.md),
[unit-commands.md](unit-commands.md), `src/hoi4_harness/data/cmd_layouts.json`). The rest of this
page is kept as the record of the design and of what the binary showed on 2026-12-17; where it
names `dllchannel.py`, read `cmdchannel.py`.

## What it is

A small native DLL is loaded into the running `hoi4.exe` from a folder outside the install. On
the game's main thread, it calls the console's own command dispatcher with a line such as
`eval_effect SOV = { ... }`. The console window stays closed. Orders arrive within one frame
instead of within one game hour, and no opcode tables are needed: the console channel
(`adapters/console.py`, `ConsoleChannel`, first live run 2026-11-22) already produces those lines.

The Python side keeps the interface `memchannel.Session` has: `ready()`,
`deliver_order(tag, order)` returning an Ack, a Timeout or NotReady, and every action logged to
`<run>/dllchannel.jsonl`. Track 3's `deliver()` does not change.

## What the binary says (1.20.2, read-only, measured 2026-12-17)

`scripts/hoi4_console_map.py <hoi4.exe>` reproduces every number below in 2.4 s. It uses only
the standard library and writes nothing.

| fact | value |
|---|---|
| image | hoi4.exe, 56,600,184 bytes, PE timestamp 1796837088 (the build read on 12-17; the installed exe of the same size now reads 1797266916, the timestamp `unit-commands.md` uses); .text RVA 0x1000 (size 0x278e228), .rdata 0x2790000, .pdata 141,021 functions |
| command table builder | function 0x3760-0x13d7a (one static initialiser fills a descriptor per command: name, help string, flags, handler) |
| `run` handler | RVA 0x296310 (pointer stored at 0xc8c3), prologue `48 89 5c 24 18 48 89 4c 24 08 55 56 57 41 54 41 55 41 56 41 57 48 8d ac` |
| `eval_effect` handler | RVA 0x27b180 (stored at 0xd298), prologue `48 89 5c 24 10 48 89 4c 24 08 55 56 57 41 54 41 55 41 56 41 57 48 8d ac` |
| `effect` handler | RVA 0x296c80 (stored at 0xd1d5), prologue `48 89 4c 24 08 55 53 56 57 41 54 41 55 41 56 41 57 48 8d ac 24 48 fe ff` |
| `help` handler | RVA 0x2797d0 (stored at 0xe61f) |
| dispatcher candidate | function 0x2541c40-0x2542398. It is the only function that references "Unknown command" (at 0x2542217), it has exactly one direct caller (at 0x2541c2f), and its prologue saves rdx and r8 (`48 89 5c 24 18 48 89 54 24 10 55 56 57 41 54 41 55 41 56 41 57 48 8b ec`) |
| graphics | the strings `d3d11.dll`, `dxgi.dll`, `D3D11CreateDevice` and `CreateDXGIFactory` are present, so the renderer is D3D11 and `IDXGISwapChain::Present` is the hook point (not yet confirmed on a running game) |
| SDL | linked statically (321 `SDL_` strings, no SDL2.dll) |

Each handler takes one argument in rcx. It is most likely the parsed argument list, because
all three handlers spill rcx first. The dispatcher's rdx is most likely the command line as an
MSVC `std::string`.

## Steps

1. **Offline, in Ghidra, on a copy of hoi4.exe outside the install.**
   - Confirm the dispatcher's arguments: what rcx is (the console object) and what rdx is
     (`const std::string&` holding the whole line, or a token vector).
   - Follow the single caller at 0x2541c2f back to where the console object lives: a global or
     a field of the game-state singleton. Record a byte signature for each step.
   - If the dispatcher is awkward to call, recover the layout of the argument struct that
     `eval_effect` (0x27b180) reads from rcx, and call that handler directly with a struct the
     DLL builds.
2. **The DLL** (C++, MinHook, about 400 lines).
   - At load, check the PE timestamp, the image size and each target's signature (the prologue
     bytes above). On any mismatch, do nothing except write the reason to its own log file.
   - Hook `IDXGISwapChain::Present`, chaining with any other hook already there (the Steam
     overlay hooks it too). On each frame, drain at most N lines from a named pipe
     `\\.\pipe\llmb-<pid>` and pass each to the dispatcher, on the thread that renders.
   - Every line it runs is `eval_effect <TAG> = { <body> log = "LLMB|v5|dll|ack|seq=<n>" }`,
     so the receipt comes through game.log exactly as the mailbox's ack does, and the existing
     verifier markers work unchanged.
3. **Injection.**
   - `CreateRemoteThread(LoadLibraryW)` with the DLL under `<run>/dll/`. Nothing goes into the
     install, and proxy DLLs (VERSION, WINMM, XINPUT1_3) are not used because they would have to
     sit in the install folder.
   - The PID must be a live `game` row in pids.json, the same rule as `memchannel.open_game`.
   - Ironman and binary saves are refused, also as in memchannel.
4. **Python** (`dllchannel.py`, about 200 lines).
   - It injects the DLL, opens the pipe, and writes lines from the console planner
     (`ConsoleChannel.plan(...)`).
   - It waits for the ack line, then returns `Ack`, `Timeout` or `NotReady`.

## Overnight checks, when it exists (throwaway non-ironman save, unattended, muted)

- D1: injection succeeds, and the DLL's log says all signatures matched. FAIL if any mismatched.
- D2: 200 `eval_effect <TAG> = { log = "LLMB|v5|dll|ack|seq=<n>" }` lines all appear in
  game.log in order, p99 under 1 s wall time, with no crash and no new crash folder.
- D3: a `screen.capture_window` of the game during D2 shows no console. FAIL if the console
  or an error counter appears.
- D4: one order of each kind (law, research, construction, front) is verified by its marker
  line. The save reloads cleanly afterwards.
- D5: the game exits normally, and the DLL is unloaded or ends with the process. No file
  appears in the install.

## Risks

| risk | mitigation |
|---|---|
| A patch moves every function | Signatures are checked at load and the DLL does nothing on a mismatch. `hoi4_console_map.py` finds the new addresses in seconds |
| The console echoes the command on screen | The console UI stays closed, and D3 is checked from a screenshot. If it echoes, call the handler, not the dispatcher |
| Native code inside the main loop can crash the game | Throwaway save, the flag off by default, one line per frame, no allocation in the hook |
| Antivirus heuristics against `CreateRemoteThread` | Unattended night only; if blocked, report it and use the relaunch fallback |
| Another Present hook (overlay, recorder) | Chain through MinHook's trampoline, never overwrite |

## Effort

About two working days in total:

- one day of Ghidra work on the dispatcher arguments and the console object;
- one day for the DLL and the Python side.

It is not started. It is only needed if S8.1 fails.

## The command DLL that exists, and its guard (#479, #542)

The channel that was built is not this console line: it is `mod/command_dll/llmb_cmd.c`, which
builds the game's own `CCommand` objects and posts them through the session
(`docs/llm-control-design.md`, `mod/command_dll/README.md`). Nothing below changes the plan above.

Its guard, since #542: before a post the DLL asks the command whether it is valid **through the
engine's own wrapper** (0x22e2ef0 in 1.20.2.1, found by its shape), which turns the class tests
of the command's handles on for the call. A handle that resolves to nothing and a handle of the
wrong class are both refused and acked `posted=0|guard=1`. It takes the wrapper only on the
engine's main thread, which it asks the engine (0x2561120) at each post, because the wrapper
saves and restores a plain global byte and the engine's own callers are on that thread. On any
other thread, or for an image where the wrapper's shape was not found, it calls the validity slot
directly: that guard refuses only a handle that resolves to nothing, and a handle of the wrong
class can crash the game inside the check (#537). Each ack says which it was
(`check=wrapper|lax=1` or `check=raw`), as does a state read, which posts nothing. The DLL's log
has one `llmb_cmd validation wrapper` or `raw` line per game, which says only what was compiled
in. The threads and the reading are in
[unit-commands.md](unit-commands.md#the-dlls-guard-542). Built and tested offline; the live check
belongs to rehearsal 10 (#571).
