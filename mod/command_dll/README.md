# llmb_cmd.dll — the command channel (#479)

The Python side of the command route (docs/llm-control-design.md). A small native DLL loaded into a
**running** hoi4.exe from a folder **outside** the game install. It builds a `CCommand` from a baked
recipe and hands it to the game's own generic post function — the same object and path the UI and the
game's AI use — so the order is charged and validated by the engine, with no console, click or
keypress. The person is playing another country; single-player only.

## Build (offline, no MSVC)

```
python mod/command_dll/build.py \
    --exe "C:/Program Files (x86)/Steam/steamapps/common/Hearts of Iron IV/hoi4.exe" \
    --out <a build dir outside the install> \
    --cc <path to clang>        # or set LLMB_CC, or put clang on PATH
```

The toolchain is llvm-mingw (clang + lld + mingw-w64, self-contained, no MSVC). `build.py` first
runs `gen_signatures.py` to read the executable (read-only) and write `signatures.h` — the PE
timestamp and the first bytes of the generic-post / session-post / operator-new functions — then
compiles `llmb_cmd.c`. `signatures.h` and the built `.dll` are generated per game build and are not
committed.

## Safety

- Never writes to the game install. The DLL and its log live in the `--out` folder.
- At load it checks `signatures.h` against the running image; on any mismatch it logs the reason and
  does nothing. `python scripts/cmdprobe.py` confirms the match from outside, read-only, first.
- Injection and posting run only when explicitly enabled, into a `game` PID from a rig `pids.json`,
  with the save text and non-ironman (the `memchannel` gate). Default is off.

## What is verified where

The compile is checked by running `build.py` against the installed executable (CI is Linux-only
today; a Windows runner that builds the DLL would come with #472). The runtime — injection, the
IDXGISwapChain::Present hook that drains the pipe on the render thread, the command construction, and
the acks — is proven only by the rig probes P2/P3 in the issue, never on the user's real game.
