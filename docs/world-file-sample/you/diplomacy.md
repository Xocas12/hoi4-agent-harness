# Your diplomacy and faction
source: save | as of 1938-06-01 | file: you/diplomacy.md


## Diplomacy
treaties:
  POR: trade_equipment 1938.2.5.8; market_access yes
  INS: trade 1938.1.26.19
faction: SOV
opinions:
  POL: opinion -60; attitude neutral
  ITA: opinion -60; attitude neutral
  FIN: opinion -60; attitude neutral
  AFG: opinion -60; attitude neutral
  PER: opinion -60; attitude neutral
  SIK: opinion 80; attitude neutral
  MON: opinion -55; attitude allied
  TAN: opinion -95; attitude allied
  D05: opinion -60; attitude neutral
war_goals:
  - type civil_war; target D07
world_tension: 0.39
mod_read_on: 1938-06-19

## Faction
template: fourth_international
ideology: communism
leader: SOV
members: SOV
since_leader_change: 1938.4.20.1
manifest: Spread of communism
goals:
  - goal Undoing brest litowsk; status active
  - goal The red tide; status active
  - goal Growing the faction; status active
rules: Joining rule communist only, Dismissal rule ideology not communism, War declaration rule major only, Change leader rule industry, Change leader rule manpower, Change leader rule influence
upgrade_slots: Spymaster, Head of Cryptology, Head of Counter Intelligence, Head of Operations
research_sharing: no
manpower_sharing: no
tech_sharing_group: SOV
