# Supply from memory: what the executable shows (A7, D12, E10)

Rows A7 (a base's low supply alert), D12 (the supply map) and E10 (supply in a foreign state) have
no script or save route. No 1.20 trigger or variable reads supply per province, state or base, and
the save keeps no supply figure per province. The supply map is on a player's screen, so a
read-only memory route is the human-equivalent one left.

This page is the static work toward that route, read from `hoi4.exe` 1.20.2.1 (PE timestamp
1797266916) with `cmdmap.read_image` and capstone. **Nothing here is verified on a running game,
and no harness code reads any of it.** The memory route stays off (`memsight` reads only
`confirmed` fields, and none of these is listed).

## What is found

| What | RVA | How it was found |
|---|---|---|
| `NSupply.ALERT_LOW_SUPPLY_LEVEL`, its value (fixed64) | `0x33f44d0` | the define's registration (`0x9f09b0`) loads the name string (`0x29b2308`) and passes this global as the storage |
| `NSupply.ALERT_VERY_LOW_SUPPLY_LEVEL` (fixed64) | `0x33f43b0` | the same, in `0x9f0d00` (name `0x29b21c0`) |
| The supply level of a value | `0x16e0ea0` (a leaf with no unwind entry) | it reads only those two globals: `rcx < VERY_LOW` gives 0, `rcx < LOW` gives 1, otherwise 2. These are the alert's two levels (`base_very_low_supply`, `base_low_supply`) |

There are seven calls to the level function. They are in `0xb5bee0` (2), `0xb6ae8e` (2), `0xb7da90`
(2) and `0x195001b` (1).

- `0xb6ae8e` and `0xb7da90` have the same shape. Each takes an object through two virtual calls,
  `[vtbl+0x20]` then `[vtbl+0x40]`. It skips the object when `[obj+0x2f8]` is nonzero. It then
  compares the level of `[x+0x40]` with the level of the value returned by `0xce8a80`.
  `0xce8a80` divides `[y+0x610]` by `[y+0x600]` times a global count, which reads as a ratio.
- `0x195001b` walks a 16-byte-stride array of province handles and resolves each with
  `0x228e830`. On the result it compares `[r+0x30]` with `0x186a0` (fixed64 1.0), takes the level
  of `[r+0x30]` and keeps the lowest level seen. This is the best candidate for "the lowest supply
  in an area": `[r+0x30]` would be a supply ratio, with 1.0 meaning full supply.

## What is not known, and what would settle it

- Which object `0x228e830` returns (a province's supply record or a unit's), and how to reach it
  from the game state root (`0x33ee030`, mem_offsets.json).
- Whether `[r+0x30]` is the figure the supply map colours a province by.

The rig settles both. Pause a game and read `[r+0x30]` for a few provinces through the resolver.
Compare each reading with the supply map's tooltip for the same province, one in full supply and
one in each of the alert's two levels. Only after that can a field go into `mem_offsets.json` as
`confirmed`, and only then can a view or a wake read it. The check is in the rig queue
(`C:/dev/hoi4-rehearse/RIG_QUEUE.md`).

The figure a player sees for a foreign state (E10) is the same map with the same tooltip, so E10
takes the same field once it is confirmed.
