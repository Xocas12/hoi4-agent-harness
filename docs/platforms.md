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
