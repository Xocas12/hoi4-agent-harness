# Attack odds, river crossings and encirclements

Front micro was the weakest part of the model's play: it pushed where the division count looked good
and the ground did not, and it never looked for a place to close behind the enemy. Three readings fix
what it sees. All three come from the save and the playset's files, not from the game's memory, and
the ideas come from Clausewitz-MCP (github.com/smerss/Clausewitz-MCP, MIT), which reads the same
things out of the running Linux 1.19.2 process.

## Combat rules (`combat_rules.py`)

The penalties an attack takes, read from the playset with the game's layering:

| number | file | vanilla | Red Dusk |
|---|---|---|---|
| small / large river crossing | `common/defines`, `NMilitary.RIVER_CROSSING_PENALTY(_LARGE)` | -30% / -60% | same |
| fort, per level | `BASE_FORT_PENALTY` | -15% | same |
| stacking: start, extra per direction, per division over | `COMBAT_STACKING_START` / `_EXTRA` / `_PENALTY` | 5, 3, -2% | 8, 4, -2% |
| terrain attack, combat width, width per extra direction | `common/terrain`, `categories` | forest -15%, 60, 30 | forest -15%, 84, 42; adds `forest_hills` |

A mod's `00_defines.lua` replaces the game's; `NDefines.NMilitary.X = v` lines anywhere override the
table; a mod's terrain file replaces the game's of the same name. Anything unset falls back to vanilla
1.20.

## River crossings (`rivers.py`)

No file lists crossings and the save names none, so they are read off `map/rivers.bmp` (8-bit
paletted, indices up to `RIVER_SMALL_STOP_INDEX` small, up to `RIVER_LARGE_STOP_INDEX` large). A pair
of land provinces is a crossing when at least 30% of the pixels along their border, and at least 3, are
river; large when half the river pixels are. One pass over the vanilla map takes about 6 s and finds
5,085 crossings (3,375 small, 1,710 large); it is cached next to the map cache. Spot check: the
Alsace-Baden border (the Rhine) reads as five large crossings and two dry ones. This is a reading of
the picture, not the game's own crossing table.

## Attack odds (`frontodds.py`)

For every enemy-held land province next to one where own divisions stand: the directions it can be
attacked from, the divisions in each and whether that border crosses a river; the attack multiplier
(terrain, river weighted by the divisions that cross, land fort, stacking past the limit); and the
effective ratio, own divisions weighted by how full they are times the multiplier, over the enemy
divisions seen there. 1.15 or better is "worth attacking", 2 "strong", under 0.8 "do not attack".

The brief prints the best approach to each enemy state on the line (six of them); `inspect_world
view=odds` lists every approach. Not included, and said so: the defender's entrenchment, its
organisation and strength outside a battle (the fog rule in `world._foreign_division`), air support,
and template quality. Divisions count alike, so on a front where one side's divisions are much
stronger (CHI against JAP) the ratio flatters the weaker side; the front report's win rates are the
check.

## Pockets and cuts (`pockets.py`)

Cut off means no path over land, or a strait, held by the same side to that side's capital state or a
naval base (supply also comes in by sea). Read for both sides:

* **enemy pockets**: enemy divisions already cut off, to reduce before they break out;
* **cuts**: the smallest set of up to three enemy provinces (candidates: at the line and two rings
  behind it, undefended first, never the capital state, since a country that loses its capital moves
  it) whose capture would cut off the most enemy divisions;
* **own pockets**: the player's divisions cut off, with their days out of supply from the save. The
  player's faction counts as its side: on the 1939 CHI save, leaving the United Front's land out
  showed five divisions in Hebei as cut off that were not.

Being cut off is not starving yet: divisions carry a few days of supply. The brief prints cuts and
pockets; `inspect_world view=pockets` lists them in full.

## The micro controller

`SectorState` carries `attack_mult` (the best approach's multiplier) and `cut_gain` (divisions a cut
through the state would trap). The rule baseline picks its main effort by effective ratio, and pushes
a sector that closes a pocket ahead of easier ground when the effective ratio is 0.9 or better. Neither
is a learned feature yet: adding them to `features.FEATURES` would change the vector shape saved models
are checked against.
