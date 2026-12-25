# Linux and macOS

play-ai was written and measured on Windows. Steam also lists Hearts of Iron IV for Linux and
macOS, and the harness has code for both behind one package, `src/hoi4_harness/plat`.

**Both are experimental.** That code is tested against fakes and on CI runners. No running game on
Linux or macOS has verified any of it: it was written without access to either. Each section below
ends with the live probe an owner of such a machine runs, and what it must show. Until those are
reported back on the issue named, treat every Linux and macOS claim here as unverified.

On Windows everything found before is found first, as before, and the code that ran still runs. One
thing is added there: Steam libraries other than the default are searched too.

## Status

| Part | Windows | Linux | macOS | Issue |
| --- | --- | --- | --- | --- |
| Finding Steam, the game, the user folder | measured | written, unverified | written, unverified | #468 |
| Process list, launch, helpers, settings backup | measured | written; the process list, the shim's permission (a sibling reads a stand-in process only through it), the group kill and the parent-death signal are tested on a real kernel; no game | written, unverified | #469 |
| Test mode (`--hook-docs`) | measured (Frida hook) | written, unverified (`XDG_DATA_HOME`, checked after the start) | refused | #469 |
| Live channel (the AI acts while you play) | measured | written; reading and writing another process by `/proc/<pid>/mem` is tested on a real kernel; the game's node layout is assumed, not measured | written; on GitHub's macOS runner the Mach calls refused an ordinary user and, as root, found, read and wrote a stand-in process's node; no game. Needs root or a debugger entitlement, and may be refused even then for the game: expect the plan path | #470 |
| Chat panel on the game window | measured | X11: written; finding the window, placing the panel on it, hiding behind another program, and Ctrl+Enter with a typed key reaching the panel are tested on a real X server (Xvfb, with and without a window manager) against a stand-in window; following a moved window is not tested; no game. Wayland: not possible, a separate chat window opens | off by default, a separate chat window opens; the panel's window-list and key-state calls ran on GitHub's macOS runner (no game, no panel), the rest is written against a fake and untested | #471 |
| Key input (`adapters/keys.py`; no play-ai path uses it) | measured | X11: XTest, tested on a real X server; Wayland: refused | CGEvent, needs the Accessibility permission; untested | #471 |
| Plan path (the AI's plan is baked in at launch) | measured | files only: follows from the rows above | files only: follows from the rows above | #468, #469 |

## Paths

`hoi4-harness platform` prints what was found. It reads folders and `launcher-settings.json`;
it starts nothing and writes nothing.

| | Windows | Linux | macOS |
| --- | --- | --- | --- |
| Steam | `C:/Program Files (x86)/Steam` | `~/.steam/steam`, `~/.local/share/Steam` | `~/Library/Application Support/Steam` |
| Game folder | `<library>/steamapps/common/Hearts of Iron IV` | same | same |
| Executable | `hoi4.exe` | `hoi4` | `hoi4.app/Contents/MacOS/hoi4` |
| User folder | `Documents/Paradox Interactive/Hearts of Iron IV` (OneDrive or not) | `~/.local/share/Paradox Interactive/Hearts of Iron IV` (`$XDG_DATA_HOME`) | `~/Documents/Paradox Interactive/Hearts of Iron IV` |
| Launcher's own folder (reported only) | `%APPDATA%` and `%LOCALAPPDATA%/Paradox Interactive/launcher-v2` | `~/.local/share/Paradox Interactive/launcher-v2` (not looked at) | `~/Library/Application Support/Paradox Interactive/launcher-v2` (not looked at) |

In the user folder on every OS: `dlc_load.json`, `settings.txt`, `launcher-v2.sqlite` (the
playsets), `mod/`, `save games/`, `logs/game.log`.

Other Steam libraries are read from `steamapps/libraryfolders.vdf`, on Windows too. Off Windows,
the executable named by the game's own `launcher-settings.json` (`exePath`) is used when that file
is there; the table's value is the fallback. The user folder that file names (`gameDataPath`) is
printed and compared with the one found, not used. `--game-dir`, `HOI4_GAME_DIR` and
`HOI4_USER_DIR` name a folder outright on every OS.

Not served:

- **The Windows build under Proton or Wine.** `platform` says so when the game folder holds
  `hoi4.exe` on Linux. Switch to the native build in Steam (Properties > Compatibility).
- **Flatpak or Snap Steam: untested.** The game is looked for in those packages' folders, and its
  user folder in their data homes. It runs in a sandbox; whether the live channel can read it is
  not known. The plan path (`--no-live-channel`) needs only files.
- **A Steam client outside Program Files on Windows** (say `D:/Steam`) is not found: the registry is
  not read. Pass `--game-dir`.

### Live probe 1: paths (#468)

On a machine with the game installed and started at least once:

```
hoi4-harness platform
```

Pass: the last line is `everything play-ai looks for on this OS was found.`, no line starts with
`missing:`, the executable line
names a file that exists, and the user folder is the one the game writes (its `logs/game.log`
changes when you start the game). Paste the output on #468. If a path is wrong, `--game-dir` and
`--user-dir` are the way round it, and the wrong line is the bug report.

## Processes and launch

| | Windows | Linux | macOS |
| --- | --- | --- | --- |
| Is the game running, its pid and creation time | Toolhelp32, `tasklist` | `/proc/<pid>/{exe,cmdline,comm,stat}` | `ps -axo pid=,stat=,lstart=,comm=` |
| Starting the game | `hoi4.exe -gdpr-compliant` | the launch shim, then `hoi4 -gdpr-compliant` | the launch shim, then `hoi4.app/Contents/MacOS/hoi4 -gdpr-compliant` |
| Helpers end with play-ai | a job object (kill on close), their children too | the kernel's parent-death signal: the helpers themselves, not the processes they started | only when play-ai tidies up; the overlay also watches play-ai's pid |
| `--shortcut` | `Play HOI4 vs AI.lnk` on the desktop | `play-hoi4-vs-ai.desktop` on the desktop | `Play HOI4 vs AI.command` on the desktop |
| Renderer | set to DirectX 11 for the session (OpenGL leaked memory on Windows, #157), put back afterwards | left as it is | left as it is |

A process list that cannot be read counts as "the game is running": play-ai then refuses to touch
the settings.

The settings backup and restore (`scripts/live_setup.py`) are file copies inside the user folder
and are the same on every OS. Whether the OpenGL memory leak of #157 exists on the Linux or macOS
renderer is not known; `hoi4-harness memory-probe` measures it.

On macOS a play-ai that is killed outright (not Ctrl+C, not a closed game) leaves its responder
processes running: macOS has nothing like a job object or a parent-death signal. They hold no
game resources; end them with `pkill -f "hoi4_harness.cli baked"`.

### The launch shim, and what it asks of Linux

`src/hoi4_harness/plat/launch_shim.py` runs in the process that becomes the game. It starts a
session of its own (the game survives the terminal closing, as on Windows) and then `exec`s the
game, so the pid play-ai holds is the game's.

On Linux it first makes one call, `prctl(PR_SET_PTRACER, <play-ai's pid>)`. Most distributions run
the Yama security module with `kernel.yama.ptrace_scope = 1`, under which a process may read
another's memory only if it is that process's ancestor or the target has named it. The live
channel's readers are play-ai's other children, siblings of the game, so without the call they are
refused. The call is Yama's own mechanism for this.

What it grants, exactly: play-ai and every process play-ai starts may attach to this one game
process, which means read and write its memory. "Every process play-ai starts" includes the AI
responders (Claude Code) and any tool they run. Normally only a program's ancestors may do that.
It ends when the game or play-ai exits, needs no root, and changes no system setting. play-ai
prints a line saying so when it starts the game. With `--no-live-channel` the call is not made.

It does not work when the game binary is setuid or unreadable, or when a launch prefix puts the
game in another pid namespace (pressure-vessel, Flatpak): the channel is then refused as if the
shim had not run.

What the harness never does: change `ptrace_scope`, call `sudo`, or set capabilities. If you start
the game another way (Steam, `--no-launch`), the shim has not run, and on a `ptrace_scope = 1`
system the live channel is refused and play-ai continues on the plan path. Your options then, in
order of preference:

1. Let play-ai start the game (the default).
2. For one boot, as root: `sysctl kernel.yama.ptrace_scope=0`. This lets every program of yours
   read every other program of yours until the next boot, which is the protection Yama exists
   for. Put it back with `sysctl kernel.yama.ptrace_scope=1`.
3. Not recommended: `setcap cap_sys_ptrace=eip` on a Python interpreter gives every script run
   with it the right to read any process on the machine.

`ptrace_scope = 2` or `3` (admin only, or nobody) cannot be met without root; play-ai uses the plan
path there.

`HOI4_LAUNCH_PREFIX` puts words before the executable, for a game that only starts inside the
Steam runtime (for example `HOI4_LAUNCH_PREFIX="$HOME/.steam/steam/ubuntu12_32/steam-runtime/run.sh"`).
A prefix that starts the game as a child, instead of becoming it, loses the shim's permission.

### Test mode (`--user-dir` with `--hook-docs`)

On Windows the game is started under a Frida hook that answers its "where is Documents" call, and
it is killed before it runs if the hook did not take.

On Linux the game is started with `XDG_DATA_HOME` pointing at a folder whose
`Paradox Interactive/Hearts of Iron IV` is the test folder. play-ai then reads the game's open
files from `/proc/<pid>/fd` for up to 30 seconds: it must see one under the test folder and none
under your own for five seconds more, or it stops the game (and its process group) and refuses.

This is weaker than the Windows hook, in three ways. It runs after the game has started. It sees
only files that are open at the moment it looks (twice a second): a game that ignored the variable
and opened, wrote and closed a file in your real folder between two looks is not seen, and runs
for up to 30 seconds before it is stopped. And once it has accepted the game it does not look
again. That the Linux build honours `XDG_DATA_HOME` at all is an assumption nobody has tested.
Back up your user folder before the first run of this mode on Linux.

On macOS `--hook-docs` is refused: no way was found to give the game another Documents folder
that can be checked. `--user-dir` with `--no-launch` (a dry run) works.

### Live probe 2: processes and launch (#469)

Close the game. Then, in a terminal:

```
hoi4-harness play-ai --me GER --ai SOV --no-live-channel
```

Pass, in order:

1. Before the game starts: `Your game settings are backed up (...)`.
2. The game starts. In another terminal, `cat ~/.hoi4-harness/play/runs/play-ger-vs-sov/pids.json`
   shows one row with `"status": "live"`, `"image": "hoi4"`, and the pid that
   `pgrep -x hoi4` (Linux) or `pgrep hoi4` (macOS) prints.
3. Start a second `hoi4-harness play-ai ...` while the game runs: it answers
   `Cannot start: Hearts of Iron IV is running: close it first`.
4. Quit the game: the first terminal prints `Your game settings and mods are back as they were.`,
   and `dlc_load.json` in the user folder no longer lists `mod/llm_bridge.mod`.

If the game does not start from the shim but does from Steam, note the error it printed, try
`HOI4_LAUNCH_PREFIX` as above, and report both on #469.

## The live channel: the game's memory

With the live channel the AI's orders reach the running game: a helper finds a few of the mod's
own variables in the game's memory and writes numbers into them, which the mod's script reads
(`docs/live-channel.md`). Without it the AI still plays, from the plan written into the mod when
the game starts; a plan it revises in chat applies from the next launch. play-ai tries the
channel by default on every OS and goes on with the plan path when it cannot attach. It says
which in the AI country's `chat.out` in the run folder (`live channel SOV: not attached: ...`),
and the reason names the missing privilege. `--no-live-channel` does not try.

Two things differ per OS: how another process's memory is reached, and how the game's variables
are laid out in it.

### Privileges

| | What is used | What it needs | What the harness will not do |
| --- | --- | --- | --- |
| Windows | `ReadProcessMemory` / `WriteProcessMemory` | the same user; no administrator | |
| Linux | `/proc/<pid>/maps` and `/proc/<pid>/mem` | the same user, and under `ptrace_scope = 1` the launch shim above (play-ai starting the game). Refused under `ptrace_scope` 2 or 3, for a setuid game, and across a Flatpak, Snap or container boundary | change `ptrace_scope`, call `sudo`, set capabilities |
| macOS | `task_for_pid`, `mach_vm_region`, `mach_vm_read_overwrite`, `mach_vm_write` | root, or a caller signed with `com.apple.security.cs.debugger`; and a game that is not protected by the hardened runtime, or SIP off | ask for root, sign anything, re-sign the game, touch SIP |

`hoi4-harness platform` prints the `memory access` line for the machine it runs on.

### macOS memory access

macOS has no counterpart to the Linux shim. A process hands out its task port (the right to read
and write its memory) only through `task_for_pid`, which the system grants to root and to
programs carrying the debugger entitlement, and withholds for a target signed with the hardened
runtime unless that target carries `get-task-allow` or System Integrity Protection is off. A
Python interpreter has no entitlement, and play-ai does not run as root.

What has been seen on a real Mac is GitHub's macOS runner (arm64), against a Python child
process standing in for the game: as an ordinary user `task_for_pid` returned 5 and the
documented refusal was printed; as root the port was granted, and the node was found by name,
read and written (#500's CI log). The game itself has not been tried.

So for an ordinary run on macOS the live channel is refused, play-ai prints that this is expected
when it starts the game, and the AI plays on the plan path. That is the supported mode on macOS
today.

The route that may work, for an owner who chooses it: run play-ai itself as root
(`sudo hoi4-harness play-ai ...`). That gives root to play-ai and to everything it starts,
including the AI responders and their tools, and files it writes in your user folder become
root's. It is your decision to make, not something the harness does or suggests in its output.
Whether Steam's `hoi4` binary is signed with the hardened runtime is not known here; if it is,
root is probably refused too, and the error then names the two commands that show why. A probe
saved under `sudo` lands in root's home, where a later ordinary run does not read it: pass the
layout with `HOI4_NODE_LAYOUT` instead. Probe 3 below finds out. Turning SIP off or re-signing
the game would also work and is not recommended: both weaken protections for the whole machine or
break the game's signature.

### The node layout

The helper finds a variable by the name stored next to its value: a C++ `std::string`, then the
8-byte number. How a short string is stored depends on the C++ library, so the pattern searched
for is data (`varnodes.NodeLayout`), one per library:

| Name | Library | String size | Name at | Length at | Used by default for |
| --- | --- | --- | --- | --- | --- |
| `msvc` | Microsoft | 32 | 0 | 16 (8 bytes), capacity 15 at 24 | Windows. Measured on `hoi4.exe` 1.20 |
| `libstdcxx` | GNU libstdc++ | 32 | 16 | 8 (8 bytes); a pointer to the name at 0 | Linux, unless the game has `libc++.so` mapped. Assumed |
| `libcxx` | LLVM libc++ | 24 | 1 | 0 (1 byte, twice the length) | macOS, an Intel-only binary (also under Rosetta); Linux when the game has `libc++.so` mapped. Assumed |
| `libcxx-alt` | LLVM libc++, alternate layout | 24 | 0 | 23 (1 byte) | macOS, arm64 binary. Assumed |

For a universal macOS binary the choice follows the architecture of the Python that runs the
harness, which is wrong when the game is forced to Rosetta; the probe settles it.

"Assumed" means: this is how that library lays out a short string, and the Windows measurement
says the game keeps a variable's name as a string directly before its value. Whether the Linux
and macOS builds keep the same node (and were built with those libraries) has not been measured.
A wrong layout is safe: the helper finds no mailbox, never reaches ready, and writes nothing (a
test holds every pair of the four to that); every write is preceded by a check that the bytes at the address are
still that variable's node.

The layout a process gets on Linux and macOS, first match wins (Windows always uses `msvc`):

1. `HOI4_NODE_LAYOUT`: one of the names above, or the path of a JSON file describing a layout
   (`{"name": "mine", "header": 40, "name_at": 8, "size_at": 0, "size_kind": "u64", "room": 23}`;
   optional `cap_at`/`cap` and `ptr_at`). A new layout needs no code change.
2. The layout `hoi4-harness mem-probe --save` recorded on this machine
   (`~/.hoi4-harness/node-layout.json`), while the game executable has the size it had then.
3. The default in the table.

### Live probe 3: the memory channel (#470)

This probe only reads the game. Use a throwaway, non-ironman save.

1. Start a game with the AI mod and no live channel, and let it run a few in-game hours:

   ```
   hoi4-harness play-ai --me GER --ai SOV --no-live-channel
   ```

   On Linux, if `hoi4-harness platform` shows `ptrace_scope = 1`, the probe in a second
   terminal is not one of play-ai's processes and is refused. For this probe run only, start the
   game with

   ```
   HOI4_PTRACE_ANY=1 hoi4-harness play-ai --me GER --ai SOV --no-live-channel
   ```

   which makes the shim name every program of yours, not just play-ai's, as allowed to read and
   write this one game process until it exits. play-ai prints that it is on. It changes no
   system setting; do not leave it set.

2. While the game runs unpaused:

   ```
   hoi4-harness mem-probe
   ```

   On macOS expect `macOS refused the game's task port`. Report that line, then, if you choose
   to, repeat with `sudo` and report what root gets.

   Pass: exactly one line starts with `PASS`, it lists a mailbox for the AI's slot, and the last
   line is `layout: <name>  (the platform default)`. If another layout passes, run
   `hoi4-harness mem-probe --save` and report it. If none passes, run
   `hoi4-harness mem-probe --dump` and paste the output: it shows the bytes around the name
   `llmb_mb_beacon`, with the 8-byte words near it decoded, which is what a new layout is
   written from.

3. The channel itself. Quit, then start again with the channel on (the default):

   ```
   hoi4-harness play-ai --me GER --ai SOV
   ```

   Pass: within two minutes of unpausing, `sov/chat.out` in the run folder
   (`~/.hoi4-harness/play/runs/play-ger-vs-sov`) has `live channel SOV: attached to PID`, and
   the `memchannel.jsonl` under that folder has a row with `"kind": "attached"` and rows with
   `"kind": "ack"`. `not attached: ...` in `chat.out` is the result to report otherwise.
   Then tell the AI in chat to change something visible (for example its research), and see it
   happen without a restart.

Paste the outputs on #470, with the OS version, the game version, and on macOS the output of
`codesign -dv --entitlements - "<game folder>/hoi4.app"`, which shows whether the game is
hardened.

## The chat: a panel on the game, or a separate window

On Windows the chat is a small panel that sits on the game window's lower left, follows it,
hides when another program is in front, and opens for typing on Ctrl+Enter. It needs four things
from the window system: the list of windows with their titles and pids, the game window's
rectangle, which window is in front, and whether Ctrl+Enter is held.

| Session | What the chat is | Why |
| --- | --- | --- |
| Windows | the panel | as before |
| Linux, X11 | the panel (`plat/x11.py`: Xlib through ctypes, nothing to install) | X gives all four |
| Linux, Wayland | a separate chat window | Wayland does not tell one program where another's window is, which is in front, or what keys are held. That is its design, not a missing feature here |
| macOS | a separate chat window | the panel code exists (`plat/quartz.py`) but nothing of it has run on a Mac, and two things it needs are doubtful there: a borderless window taking the keyboard, and showing above a full-screen game |
| No display | a message, and `hoi4-harness chat` in a terminal | |

play-ai prints one line when the chat is a separate window, with the reason. The separate window
is the ordinary `chat-gui` window for this session's countries; it closes when play-ai ends.
`hoi4-harness platform` prints the `chat` line for the session it runs in.

`HOI4_CHAT_OVERLAY=overlay` tries the panel anyway (macOS; or Wayland, through XWayland, where
it works only if the game is an XWayland client too and the compositor keeps
`_NET_ACTIVE_WINDOW` for such windows). `HOI4_CHAT_OVERLAY=window` asks for the separate window
on X11. If the panel's backend cannot start, the separate window opens and the reason is in
`overlay.err` in the run folder.

On X11 the panel is an unmanaged (override-redirect) window that is raised as it goes, since no
window manager keeps one program's window above another's. Not known until someone runs it:
whether a full-screen game lets it show (windowed or borderless should), and whether the game
gives up the keyboard when the panel asks for it. A game window that carries no `_NET_WM_PID`
is followed when exactly one game is running.
With Flatpak Steam the pid a window carries is the one inside the sandbox, which is not the pid
play-ai recorded: the panel then never binds. Untested; `HOI4_CHAT_OVERLAY=window` is the way
round it.

### Key input

`adapters/keys.py` sends PC scan codes. No play-ai path sends keys (the AI acts through the mod
and the live channel); the driver modes do. Off Windows the same codes go out as XTest events on
X11 (keycode = scan code + 8, a key position as on Windows) and as CGEvents on macOS, which
macOS delivers only from a program allowed under Privacy & Security > Accessibility. On Wayland
it refuses and says why. Whether the game's input layer accepts these on Linux or macOS is not
known.

### Live probe 4: the chat (#471)

1. `hoi4-harness platform`: note the `chat` line.
2. `hoi4-harness play-ai --me GER --ai SOV`, game in windowed or borderless mode.
3. X11. Pass: a small tab or panel sits inside the game window's lower left; move the game
   window and it follows within a second; click another program's window and it disappears,
   click the game and it is back; with the game in front press Ctrl+Enter, type a line, press
   Enter: the line appears in the panel, the AI answers, and the keyboard is back in the game.
   Then switch the game to full screen and say whether the panel still shows.
4. Wayland and macOS. Pass: play-ai printed `The chat opens as a separate window ...`, the
   window opened, a line typed there is answered, and the window closes when the game is quit.
5. Optional, macOS or Wayland: repeat with `HOI4_CHAT_OVERLAY=overlay` and report what happens,
   including nothing.

Report on #471 with the desktop (GNOME, KDE, ...), the session type (`echo $XDG_SESSION_TYPE`),
and `overlay.err` from the run folder if anything was off.
