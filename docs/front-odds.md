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

For every enemy-held land province next to one where own divisions stand:

* **the ground**: the directions it can be attacked from, the divisions in each and whether that
  border crosses a river; the attack multiplier from terrain, river (weighted by the divisions that
  cross), land fort and stacking past the limit.
* **power per division**: its template's combat width over a standard 20 (size; sub-unit widths are
  read from the playset's `common/units`, so Red Dusk's 1-wide militia and 3-wide tanks count right),
  times its organisation and its strength as shares of the best copy of its template (the save writes
  no maximum). The defender's is also times `1 + DIG_IN_FACTOR x entrenchment`.
* **combat width**: only the strongest divisions that fit the battle's width (terrain width plus the
  support width per extra direction) count, on both sides; the rest wait.
* **what the player can see of the defender**:
  * fighting own divisions: exact, as the battle window shows its bars;
  * army intel 70% or more on its country: exact;
  * 5-70%: an estimate range, like the strength estimate the game shows by spotting level
    (`INTEL_LEVEL_*_STRENGTH_ESTIMATE_HALF_RANGE_PERCENTAGE`), on intel.py's scale (about +-80% at 5%,
    narrowing to exact at 70%) and placed by a stable hash so its middle does not give the truth away;
  * under 5%: only the count, each taken as a fresh standard division that is not dug in, with the
    widest range.
* **the effective ratio**: own power x the ground multiplier over the defender's power, with the range
  the estimate allows. 1.15 or better is "worth attacking", 2 "strong", under 0.8 "do not attack".

The brief prints the best approach to each enemy state on the line (six of them); `inspect_world
view=odds` lists every approach with both sides' power and the range.

On the 1939 CHI save the power reading changed the picture: the Japanese divisions in contact were at
organisation 6-22 out of 43-62, so two of them in Henan were worth 0.5 standard divisions, not 2. The
count ratio had hidden that they were worn out.

Also counted:

* **generals**: the general of each division's army adds his attack skill to its attack and his
  defence skill to its defence, at the playset's rate (`common/unit_leader`: 2.5% a level in vanilla
  and Red Dusk). An army's `leader={ id }` names the character's `corps_commander` block, not the
  character, so the rank blocks are indexed by their own id. The defender's general is in the exact
  and estimated power, not in a count-only guess.
* **air superiority**: over the strategic regions the player's own wings fly in (the air map's colour,
  airsup.py), the side under the other's superiority loses up to `ENEMY_AIR_SUPERIORITY_IMPACT` (-35%),
  scaled by how far the fighter share is from even. An approximation: the game weighs superiority and
  AA more finely, and close air support is not counted.
* **encirclement**: a defender in an enemy pocket (pockets.py) fights at `ENCIRCLED_PENALTY` (-30%),
  as the map shows it cut off; an own division in a pocket and out of supply attacks at the same.

Still not counted: equipment and technology (attack and defence per battalion come from the equipment
in use, which needs every country's equipment stats), experience (the save holds raw points, and how
they map to the game's experience levels is not verified), close air support and the defender's supply
outside a pocket. The front report's win rates remain the check on a ratio.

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

`SectorState` carries `attack_mult` (the best approach's multiplier), `power_ratio` (its effective
ratio with power counted) and `cut_gain` (divisions a cut through the state would trap). The rule
baseline picks its main effort by the power ratio when there is one (the count ratio times the
multiplier otherwise), and pushes
a sector that closes a pocket ahead of easier ground when the effective ratio is 0.9 or better. Neither
is a learned feature yet: adding them to `features.FEATURES` would change the vector shape saved models
are checked against.
