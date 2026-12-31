# Playsets: custom maps and total conversions

Everything the harness knew about HOI4 used to be vanilla 1936. A total
conversion (Kaiserreich, Millennium Dawn, The New Order, Old World Blues) or a
map mod changes the countries, states, focus trees, technologies and calendar,
and a model that remembers the base game invents ids that do not exist there.
It does that in vanilla too: one live run tried `SWE_industrialization`,
`SWE_industrialization_effort`, `SWE_expand_industry` and
`SWE_defense_industrialization`, and nothing told it none of them were real.

## Pointing the harness at a playset

```bash
export HOI4_GAME_DIR="C:/Program Files (x86)/Steam/steamapps/common/Hearts of Iron IV"
export HOI4_MOD_DIRS="C:/.../workshop/content/394360/1521695605;C:/.../mod/llm_bridge"
hoi4-harness index                    # what exists: countries, trees, techs, states
hoi4-harness index --country GER --all
```

A mod can also be named the way the launcher names it, by its descriptor:
`--mod ".../Documents/Paradox Interactive/Hearts of Iron IV/mod/ugc_2438003901.mod"`
resolves to the folder that file's `path=` line points at. The harness does not
read the launcher's `dlc_load.json`; list the mods yourself, in the playset's
order (the launcher's playset screen shows it).
It does read the DLC half of that file (`disabled_dlcs`) and the install's `dlc/` folder, to
know which DLCs are on: see [dlc.md](dlc.md).

`HOI4_GAME_DIR` is the **install** (the folder holding `common/`), not the
Documents folder where saves and logs live. `HOI4_MOD_DIRS` lists mod folders in
load order, separated like `PATH` (`;` on Windows, `:` elsewhere); `--game-dir`
and a repeated `--mod` do the same on the command line, and `game_dir` /
`mod_dirs` in a profile.

The index layers files the way the game does: a mod file at the same relative
path replaces the one before it, a `replace_path` in a mod's `descriptor.mod`
drops everything loaded earlier under that folder, and a localisation key is
renamed only from a `replace/` folder. The bridge mod itself does not count as
content: vanilla plus LLM Bridge is still `vanilla`.

## What it changes

With a playset configured:

- **Invented ids are refused locally**, before they reach the game where they
  would silently do nothing. `set_national_focus`, `start_research`,
  `queue_construction` (state by id or name), and the country in
  `set_ai_directive`, `diplomacy` and `set_trade` are checked, and a rejection
  names the nearest real ids:

  ```
  There is no focus 'SWE_expand_industries' in this playset (vanilla).
  Nearest real ones: SWE_expand_industry.
  ```

  (From the test fixture; its ids are invented, not the game's.)

  A real focus from another country's tree is refused as such, not as unknown.
- **The brief offers the relevant slice**: when no focus is running, the
  focuses the country can start *now* (prerequisites met, not yet done), capped
  at twelve. Never the whole tree, and never the technology list, which is far
  too long for a prompt. An adapter that cannot see completed focuses gets the
  tree's roots, labelled as such.
- **The transcript records the playset** — its name, the mods and versions, and
  a fingerprint of the indexed vocabulary — as its first record, so a transcript
  always says which world produced it.
- **A non-vanilla playset gets one paragraph in the system prompt** telling the
  model its memory of the base game and any history the guidance pack assumes
  may be wrong, and to trust the reports. It sits in the stable prefix, so it is
  cached like the rest.
- **Scenarios declare their playset** (`Scenario.playset`, `vanilla` for all six
  shipped ones) and a run configured for a different one is refused rather than
  scored against objectives written for another map.

Without a playset, nothing changes: ids pass through to the adapter as before,
and the mock accepts whatever it is given.

## Running the bridge mod alongside another mod

LLM Bridge only adds files, every one prefixed `llm_bridge`, in its own decision
categories, and it touches no vanilla file. It coexists with a total conversion
as long as it loads **after** it:

1. `live_setup.py prepare` (and so `play-ai`) writes a `dependencies={ ... }`
   block into the installed `llm_bridge.mod` and `llm_bridge/descriptor.mod`
   that names every other mod `dlc_load.json` enables, and puts LLM Bridge
   last in that list too. A vanilla session (`play-ai --vanilla`, or no other
   mods) gets no block: the bridge must not name a mod the game does not load.
   The repo's descriptors carry no block; the install compares them with it
   left out, so the block alone is never "a changed file".
2. Why: a total conversion commonly uses `replace_path` on folders like
   `common/on_actions`, `common/scripted_effects` or `events`, which drops
   files loaded *before* it in those folders, the bridge's included. Being
   last in `dlc_load.json` was not enough: on 12-27 a KaiserreduX game ran 22
   game days with no `LLMB|` line in game.log and neither LLM connected
   (#1071). The game orders mods by their dependencies, and KaiserreduX's own
   add-ons declare `dependencies={ "KaiserreduX" }` for the same reason.
   If you enable LLM Bridge by hand in the launcher, make it depend on the
   conversion the same way.
3. The chat panel, the chat window and the play-ai window say when an LLM
   country cannot act, and which of two failures it is (`connection.py`):
   - no `LLMB|` line for it two game days after the log's first date: the AI
     mod is not running ("connects when the clock runs" until the clock moves;
     a restart helps);
   - the mod writes for it but its live channel is not ready: nothing alarming
     during the first locate (minutes in a big game), then "its plan runs, its
     new orders cannot reach the game yet, still trying", and after three failed
     locates "cannot give new orders" with what to do. A channel lost later
     brings the notice back. P0 (12-27) is the case: KaiserreduX's RUS had 274
     mod lines and no channel (#1096, #1118).
   A country is connected only when both hold.
4. If the conversion replaces the country tag list, regenerate the directive
   targets for its tags so `set_ai_directive` can aim at them:

   ```bash
   hoi4-harness index --game-dir ... --mod ...      # read off the country list
   hoi4-harness mod-directives --tags GER,FRA,NFA,...
   ```

4. The bridge's `ai_strategy` types are vanilla's. A conversion that renames or
   removes strategy types leaves those directives inert; the directive-effect
   line in the brief is how you would notice (see
   [hybrid-control.md](hybrid-control.md)).

`hoi4-harness index` checks the order for you: with the bridge listed before a
mod that `replace_path`s a folder the bridge has files in, it prints a
`WARNING` line naming the folders. (The launcher's own order is what the game
uses; the index only reads what you pass it, so pass it in that order.)

## Checked against a real total conversion

Run against The New Order: Last Days of Europe 1.10.0b (workshop 2438003901)
plus four small add-on mods (cheat and tool packs), on game 1.19.5. `index` on vanilla, then on
that playset:

```
vanilla                          TNO playset
countries        439             countries        512
focus trees      67 (10465)      focus trees      457 (15069 focuses)
technologies     552             technologies     897
states           1081            states           2525
```

TNO's descriptor `replace_path`s `common/national_focus`, `common/country_tags`,
`common/technologies` and `history/states`, so none of vanilla's trees survive:
`SWE_defense_act` is refused there ("There is no focus ... Nearest real ones:
GER_fuhrers_wehrmacht"), and an invented `GER_the_old_frend` is refused with
`GER_the_old_friend` first among the near matches. `index` takes about 5 s
for vanilla and 8 s for that playset, paid once at a run's start, not
per turn. Treat the TNO numbers as a data point for the version named above:
a different release or add-on set will print different ones, and the add-ons
here add no ids of their own.


## play-ai with your own playset (wave 3d, #435)

`play-ai` no longer switches to vanilla (`--vanilla` still does). It keeps the mods `dlc_load.json`
enables, in their order, with `llm_bridge` last and depending on each of them (`live_setup.prepare`
writes both, #1071). Everything the
harness builds is built from that merged playset:
- the plans' and the responders' index: `baked.offline_channel(game_dir, tag, mod_dirs)`, with the
  mod folders read from the session's `dlc_load.json` (`--user-dir`'s own in test mode);
- through the index, the live op tables, the surface catalog and press tree, and the probe layout.

Each is stamped with the playset hash (`playset_files.playset_hash`: the game version, then every
enabled mod's file paths, sizes and modification times, in load order) under `playset_stamp`:
`playset.json`, `llmb_mb_tables[_<TAG>].json`, `llmb_surface_<TAG>.json`,
`llmb_<TAG>_surface_layout.txt`. Before launching, `play-ai` compares the hash of what the game will
load with the installed tables' stamps, and each responder does the same before it opens its chat.
A mismatch (a mod updated or reordered since the tables were built, or a failed install that left
an older table) refuses the start and names the file; `play-ai` then puts the settings back. A
country whose responder never got ready is not checked (it posts nothing; its chat is off). The
hash is taken with `os.scandir` (no file is opened) and remembered per process. DLC choices are not
in the hash.

To be shown in a running game: with one Workshop mod enabled, the mod loads, `llm_bridge` loads
after it (game.log), and a live order naming a mod-only item is acknowledged.

## Direct orders in a mod with its own country tags

The command DLL names a country by the engine's number: its 1-based place in the country list the
game built when it started. KaiserreduX and most conversions have a list of their own, so
`country_index.py` (#1198) takes the number from the running game's newest text save and posts only
when the playset's merged `common/country_tags` files give the same list. Otherwise the order is
refused with the reason. A save older than the game process is not used: after a launch the session
asks for one save as soon as the command channel is ready, once per game process for all its LLM
countries, whatever `--fresh-save` says (#1206). A person's autosave is put back.

**The switch.** These orders are off in such a mod until a live check has shown that the numbers
name the right countries there:

    python -m hoi4_harness.country_index status --user-dir <dir>
    python -m hoi4_harness.country_index on --user-dir <dir>
    python -m hoi4_harness.country_index off --user-dir <dir>

It is kept per country list (`country_index.json` in the harness home), so a mod update that changes
the list is off again. A running session sees it at its next order; no restart is needed. A playset
with the base game's tags has no switch and works as before.

**The live check.** `scripts/country_index_probe.py`, on a paused rig game: it compares the lists,
opens one production line for its own country and looks for it in the next save under every country,
removes it, then asks one other country for docking rights. It stops at the first wrong country.

**The list does not change during a game.** Civil war tags (`D01` and up) and countries that can be
released are on it from the start. Eight vanilla saves from 1936 to 1944 have the same 439 countries
in the same order, with three civil war tags in use in the first and at least eight in the last; two
KaiserreduX start saves have the same 406. The newest save is still read again whenever it changes.

**While the switch is off**

| Order | What is left |
|---|---|
| event answers | the mod's event weights |
| focus pick | the mod's pick gate |
| diplomacy | the mod's steers and direct clicks |
| `set_doctrine` | the mod's order |
| a new production line | the mod's minimum; existing lines are still edited |
| `set_research` | `steer_research` only |
| `trade_resource` | nothing: the game's AI trades |
| `plan_raid` | `raid_priority` only |
| the nine intelligence orders | the spy steers only |
| `answer_request` | nothing |
