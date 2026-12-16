# World file: you play Russia (SOV); a person plays Germany (GER)
build 3 | game date 1938-06-23
Freshness: LOG sections are live to 1938-06-23 (game.log, the mod writes daily or weekly); SAVE sections are the autosave of 1938-06-01, 22 days old (the game saves on the 1st of each month). Where they disagree, the log is newer. Foreign armies, factories and stockpiles are what your intel shows (ranges or unknown), never the true numbers.

## Now (log 1938-06-23)
PP 64 (net +0.9/day over 30 days, after what the AI spent) | stability 50% | war support 47% | manpower 912,316
PP spent in one go (newest last): 25 on 1937-07-15, 25 on 1937-08-02, 149 on 1938-02-21, 49 on 1938-04-20. A law, an advisor or a decision: the Laws line shows what changed; the game's AI spends unless steer_spending holds it back.
Factories: 52 civ (+20 from trade) / 40 mil / 6 dockyards
Focus: SOV_left_purges
Research: basic_heavy_tank_chassis; infantry_weapons2; interwar_antitank
Resources (net a day, mod): steel +204, chromium +169, oil +99, aluminium +35, tungsten +30, rubber +7
Equipment gap: infantry_equipment short 10,613 (armies hold 87,937 of 98,550, stock 0); light_tank_chassis short 2,181 (armies hold 1,419 of 3,600, stock 0); motorized_equipment short 610 (armies hold 1,280 of 1,890, stock 0); artillery_equipment short 1 (armies hold 959 of 960, stock 458) (+1 more)

## Alerts
- equipment short in the field: infantry_equipment 87,937 of 98,550, light_tank_chassis 1,419 of 3,600, motorized_equipment 1,280 of 1,890
- Army condition: 6 out of supply 6+ days in Onega, Vladivostok, 7 under 30% org (inspect_world view=divisions)
- Supply: divisions under 70% supply; Vladivostok hub: railway level 1 at its weakest; Murmansk hub: railway level 1 at its weakest; Onega hub: railway level 1 at its weakest. No tool queues a railway (the game's AI builds them); a supply hub nearer the front (queue_province_building supply_hub) or fewer divisions on the weak line helps.
- Economy check (the economy pass is where you act on these): 4 templates in use: two or three are enough; retire the rest; still on civilian_economy past the playbook's switch to military factories (1938-06-01)

## Changed since you last looked (build 1, game date 1938-01-27)
- 1938-06-23 [log] ended: researching range_improvements (you/now.md)
- 1938-06-09 [log] research complete: 1 new technology (64 researched): range_improvements
- 1938-06-09 [log] research complete: 1 new technology (64 researched)
- 1938-06-09 [log] ended: at war with Russia rebels (D07, communism) (you/now.md)
- 1938-06-09 [log] ended: researching radio (you/now.md)
- 1938-06-09 [log] ended: researching basic_medium_tank_chassis (you/now.md)
- 1938-06-01 [save] ended: civil war in Russia: Russia (SOV) against Russia rebels (D07, communism) (world/wars.md)
- 1938-06-01 [save] ended: civil war in Norway: Norway (NOR) against Norway rebels (D06, democratic) (world/wars.md)
- 1938-06-01 [save] ended: civil war in Latvia: Latvia (LAT) against Latvia rebels (D04, neutrality) (world/wars.md)
- 1938-06-01 [save] ended: war between Russia rebels (D07, communism) and Russia (SOV) (world/wars.md)
- 1938-06-01 [save] ended: market_access with Latvia (LAT) (you/diplomacy.md)
- 1938-06-01 [save] new: trade with Indonesia (INS) (you/diplomacy.md)
- 1938-06-01 [save] planes: 379 -> 1154 (you/navy-air.md)
- 1938-06-01 [save] ships: 43 -> 59 (you/navy-air.md)
- 1938-06-01 [save] new: national spirit SOV_workers_government_idea (you/politics.md)
- 1938-05-25 [log] ITA annexed ALB
- 1938-05-18 [log] ruling party changed: ruling_party (x2)
- 1938-05-18 [log] GER annexed CZE
- 1938-04-04 [log] NOR annexed D06
- 1938-03-27 [log] ruling party changed: ruling_party
- 1938-03-15 [log] ruling party changed: ruling_party
- 1938-02-27 [log] D04 annexed LAT
- 1938-02-08 [log] ruling party changed: ruling_party
- 1938-01-28 [log] war with D07 is over
- (+128 more in changes.md)

## Files (open one with look view=file id=<path>; * = changed since you last looked)
path | what is in it | source, as of | ~tokens
you/now.md* | top bar, focus, research, resources, equipment gap, wars (the freshest numbers) | log 1938-06-23 | 326
you/brief.md* | the one-page summary: army, battles, supply, industry, laws, fronts, odds, pockets, AI intentions | save 1938-06-01 | 1,138
you/politics.md* | ruling party, party support, leaders, elections, laws, advisors, spirits | save 1938-06-01 | 202
you/research.md* | focus and progress, completed focuses, research slots, doctrines, timed and targeted decisions | save 1938-06-01 | 538
you/economy.md* | factories, production lines, stockpile, equipment in service and need, resources, fuel, convoys, trade, design companies, your designs | save+log 1938-06-01 (resources and equipment need: log 1938-06-19) | 2,435
you/army.md* | templates, divisions by state with what faces them, the worst-off divisions, commanders | save 1938-06-01 | 3,301
you/fronts.md* | fronts and how they moved, battles, attack odds by sector, pockets, border states, supply | save 1938-06-01 | 1,258
you/navy-air.md* | fleets and task forces with missions, air wings with bases and missions | save 1938-06-01 | 1,134
you/intel.md* | your agency, operatives, networks, and the intel ledger for every country | save+log 1938-06-01; ledger lines marked (log): 1938-06-23 | 626
you/projects.md* | active and finished projects, facilities, scientists, breakthrough points | save 1938-06-01 | 86
you/occupation.md* | occupied states with resistance and compliance, your land held by others, victory points | save+log 1938-06-01 | 90
you/diplomacy.md* | your wars, treaties, opinions of you, war goals, your faction's goals and rules | save 1938-06-01 | 318
world/wars.md* | every war as two sides with its start date, every civil war, and war news newer than the save | save+log 1938-06-01 | 179
world/treaties.md* | guarantees, non-aggression pacts, subjects, military access, docking, embargoes, volunteers | save 1938-06-01 | 159
world/factions.md* | every faction and its members; goals and rules of yours and the other player's | save 1938-06-01 | 487
world/tension.md* | world tension percent and who raised it, newest last | save+log log 1938-06-23 / save 1938-06-01 | 256
world/countries.md* | every country in one table: ideology, faction, wars, army and factories as your intel shows them | save 1938-06-01 | 2,394
world/map.md* | states held by someone other than their owner (occupation, fronts), by owner and holder | save 1938-06-01 | 109
events.md* | the message feed: states changing hands, wars, annexations, focuses, research, construction | log+save 1938-06-23 | 1,694
changes.md | every change between builds, newest first | build | 3,017

## Countries (98 pages, countries/<TAG>.md, ~31,265 tokens in all; every country is one line in world/countries.md)
- GER* Germany (the person): fascism; axis; divisions 44-206
- MAN* China: fascism; no faction; divisions 10-44
- FIN* Finland: neutrality; no faction; divisions 10-38
- POL* Poland: neutrality; no faction; divisions 56-153
- SIK* Sinkiang: communism; no faction; divisions 0-9
- MON* Mongolia: communism; no faction; divisions 1-9
- PER* Iran: neutrality; no faction; divisions 0-32
- AFG* Afghanistan: neutrality; no faction; divisions 0-25
- TAN* Tannu Tuva: communism; no faction; divisions 1-6
- ROM* Romania: neutrality; no faction; divisions 3-51
- TUR* Turkey: communism; no faction; divisions 11-66
- D04* Latvia rebels: neutrality; no faction; divisions 0-6
- D05* Estonia rebels: fascism; axis; divisions 2-11
- JAP* Japan: neutrality; new order in east asia faction; divisions 60-166
- ENG* Britain: neutrality; no faction; divisions 0-112
- FRA* France: democratic; DEN nordic cooperation alliance; divisions 75-213
- ITA* Italy: neutrality; no faction; divisions 36-164
- USA* America: democratic; usa commonwealth; divisions 47-122
- others: ARG AST BEL BHU BOL BOS BRA BRM BUL CAN CHI CHL COG COL COS CRO CUB D08 DEN DOM ECU ELS ETH GDC GRE GSM GUA GXC HAI HOL HON HUN ICE INS IRE IRQ JOR KUW LEB LIB LIT LUX MAL MEX NEP NIC NOR NXM NZL OMA PAK PAL PAN PAR PHI POR PRC PRU RAJ RKH SAF SAU SHX SIA SIC SLO SLV SPR SWE SWI SYR TIB URG VEN XIC XSM YEM YUG YUN

## How to look
Answer {"look": [{"view": "file", "id": "you/economy.md"}]} to open a file (a long file comes in pages: id "you/army.md#2"); {"view": "file", "id": "GER"} opens a country page; {"view": "find", "id": "Sudetenland"} searches every file for a word and returns the lines; {"view": "changes"} is the change log. The older views (divisions, odds, state id=..., public id=TAG, ...) still answer from the save.
