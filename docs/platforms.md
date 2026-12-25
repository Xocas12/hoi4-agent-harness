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
| Process list, launch, kill, helpers | measured | not yet (#469): play-ai finds the game and then cannot start it | not yet (#469) | #469 |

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
