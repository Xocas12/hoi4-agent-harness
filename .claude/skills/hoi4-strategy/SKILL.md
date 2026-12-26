---
name: hoi4-strategy
description: How Hearts of Iron IV works and how to play a country well, in vanilla or any mod: the engine dynamics (organization and strength, combat width, supply, production efficiency, research, political power), judging a country and choosing a style, reading a mod's decisions, custom windows and balance of power bars; then vanilla 1.20's exact numbers, the 1.17-1.20 changes and a do-not list. Use before steering or playing a HOI4 country with the harness (rival, campaign, mailbox player), or when judging a HOI4 strategy.
---

<!-- GENERATED from src/hoi4_harness/guidance/strategy.md by hoi4_harness.guidance.skill_text. Edit that file, then run: python -m hoi4_harness.guidance --write-skill -->

# Hearts of Iron IV: how the game works, and how to play a country well

Part 1 is the engine: the dynamics that hold in vanilla and in mods (Kaiserreich, TNO, Millennium Dawn, Old World Blues, Road to 56 and the rest), because mods change the content and the numbers, not the machine. Part 2 is vanilla 1.20: exact numbers and what plays well now.

In a mod, trust Part 1 and check Part 2 against what the playset says. The brief, the "This playset" section, `describe_action`, `list_decisions` and `list_gui_buttons` show the playset's real ids, costs and conditions. When they disagree with this sheet, the game is right.

# The game in brief

Hearts of Iron IV is a real-time grand strategy game of the Second World War era (mods move it to other eras and worlds). You lead one country. Time runs in hours and days at a speed the player sets, and can be paused. There is no turn order: every country acts at once, and the game's AI runs every country nobody plays.

A country's life runs in a loop. Political power, earned daily, pays for laws, advisors and decisions. Those set what the economy and army can do. Factories build more factories and produce equipment, and equipment fills divisions. Divisions fight wars. Wars are won by taking victory points until the enemy surrenders.

The words that recur:
- **State and province.** The map's units: a province is a tile, and a state is a group of them holding factories, resources and manpower. A state has an owner; the country occupying it in a war is its controller.
- **National focus.** One step on the country's own tree of goals, about 70 days each. It grants factories, claims, wars, alliances and spirits. Most of a country's story is in its focus tree.
- **Decisions.** Actions bought with political power, sometimes timed, often specific to a country. Missions are timed challenges the game gives you.
- **Ideas.** Laws (economy, trade, conscription), advisors and national spirits: standing modifiers on the country.
- **Civilian factory** (builds and trades), **military factory** (equipment), **dockyard** (ships).
- **Division and template.** A division is a unit on the map. Its template is the recipe of battalions and support companies, and it decides cost, width and stats.
- **Organization and strength.** How long a division keeps fighting, and how much of it is left.
- **War support and stability.** How willing the people are to fight, and how content they are. Both gate laws and wars.
- **World tension.** How close the world is to war. Aggression raises it, and some actions (notably for democracies) need it high.
- **Faction.** An alliance with a leader. Members share wars.
- **Victory points.** Cities and capitals; losing them drives surrender.

# Playing to win: five habits and the economy pass

The game's AI and a casual player lose to the same five habits. Every campaign that collapsed so far did so on the economy and the army behind the front, not on the front itself: the model spent its turns on front orders while production, templates and research ran on the AI's defaults. Fronts matter, but they are fed by what is built behind them.

**The five habits.**

1. **One or two good templates, not many.** A line infantry template that holds and an assault template (armour, or infantry with heavy support) that breaks through. Design them for the enemy you will fight: anti-tank where they field armour, anti-air where they hold the air, engineers where the ground is rough. Update them when research gives a better battalion or company, and keep every division on one of the two. Many templates split the equipment and leave every division short.
2. **Production on a few lines, not spread thin.** Infantry equipment, support equipment, artillery, the armour or plane your plan needs, and trucks if you move. Several factories on each line, not one factory each on a dozen lines: a line grows more efficient the longer it runs, and the equipment gap in the brief tells you which line is short. Do not switch lines back and forth.
3. **Fighters for air superiority.** Air superiority over your front multiplies every division in it, and losing it halves them. Build fighters before close air support or bombers, base them near the front, put them on air superiority over the regions you fight in, and read the air colours in the brief: red over your front is an emergency.
4. **Concentrated pushes and encirclements.** Do not attack everywhere at once. Pick one or two points, mass the assault divisions and support there, push through, and turn in behind the enemy line to cut divisions off. Encircled divisions without supply die; a broad push only bleeds. Hold everywhere else.
5. **An economic plan: civilian factories early, military factories later.** Build civilian factories while war is far, switch to military factories as it nears, and raise the economy law in step. The switch date is the plan's most important number; write it in your notes and keep to it.

**The economy pass.** Every few wakes, and always when the brief asks for it, answer these before any front order, each with an action or a reason not to act:

1. **Templates.** Do your templates fit the enemy you face now and use your newest battalions? If not, design or edit one.
2. **Production.** Does production match the equipment gap, and is it on few enough lines? If not, move factories.
3. **Research.** Is research aimed at what you need in the next two years (the next tank, fighter, artillery, industry), with no idle slot? If not, steer it.
4. **Construction and laws.** Is the factory plan on schedule (civilian then military), and is the economy law right for the date? If not, change it.
5. **Air.** Do you hold the air over your fronts? If not, fighters first.

Write the answers in a `note`, one line each. Leaving a lever to the game's AI is fine when it is a decision; it is a mistake when it is an oversight.

# Part 1: the engine (any playset)

## How a battle is decided

- **Organization and strength.** Every division has organization (how long it keeps fighting) and strength (its men and equipment, its HP).
  - Attacks hit both, and a division at zero organization retreats, whatever its strength. So most battles are won by draining organization, not by killing.
  - Strength decides what survives and how fast a division comes back.
  - High-organization divisions hold lines. High-attack, low-organization divisions break them but cannot hold for long.
- **Attack against defense; breakthrough against attack.**
  - A defender's defense, and an attacker's breakthrough, decide how many incoming attacks are absorbed. Attacks beyond that hit far harder.
  - So infantry holds by defense, entrenchment and terrain, and tanks attack with breakthrough.
  - Soft attack hurts unarmoured targets and hard attack hurts armour. Armour that the enemy's piercing cannot beat takes and deals much better trades.
- **Combat width.** Each battle has a frontage set by the terrain, and wider again for each extra direction the attack comes from.
  - Divisions that fit the width fight at full strength. Width over the limit is penalised. Width left unfilled is wasted.
  - So division size is chosen to fit the terrain where you fight. Attacking from several directions at once is how a big army brings more of itself to bear.
- **Terrain, rivers, forts, weather.**
  - Attacking into mountains, marshes, forests, cities, across rivers or into forts costs heavily.
  - Winter, mud and heat add attrition. Night favours the side with better equipment for it.
  - The defender chooses where to stand. A front along a river or a mountain line holds with fewer men.
- **Entrenchment and planning.** Divisions dig in while they hold, and plans gain a bonus while they are drawn up. Both are lost by moving. A rushed attack throws away the planning bonus; a defender who has been sitting on a line for months is much harder to move.
- **Air.** Air superiority over a region multiplies everything below it.
  - Enemy close air support and bombers hit divisions and supply.
  - Losing the air slows reinforcement and lowers combat performance.
  - Fighters for superiority come first, ground attack second.
- **Experience and leaders.** Generals' traits and skill, and the army's experience and doctrine, change the numbers. Doctrine is a long commitment that shapes which templates work.

## Supply, the thing that ends offensives

- Supply flows from the capital along railways to hubs, then to the front by trucks or horses. A front past its hubs, or cut off by enemy control, loses organization and strength every day.
- Ports, rails, hubs and trucks are what keep an advance moving, not more divisions. An advance that outruns its rail stalls and then breaks.
- Fuel is separate. Motorised, mechanised and armoured divisions, planes and ships burn it, and a country that runs dry stops moving.
- Islands and overseas fronts live on convoys. Convoys sunk on the way are supply that never arrives.

## Production, construction and research

- **Construction.** Civilian factories build: more factories, infrastructure, rail, forts, refineries. A civilian factory spent on construction compounds. Trade, consumer goods and some laws or spirits take civilian factories away from it.
- **Production.**
  - Military factories make equipment and dockyards make ships.
  - Each line builds efficiency over time, so switching a line throws efficiency away.
  - A line short of a resource slows down.
  - Equipment unproduced is equipment unreinforced: a large army without the factories behind it is a hollow one.
- **The core trade-off.** Factories built early compound; factories built late come too late. The longer the peace, the more building pays. The nearer the war, the more each civilian factory should have been a military one. Know when your war starts.
- **Research.**
  - Each slot researches one tech at a time. Techs ahead of their year research much slower; a tech past its year gets no discount, it simply loses the penalty.
  - Industry and construction techs pay back across everything, so they come early. Then equipment you actually produce, the doctrine you committed to, and air.
  - Research nothing you will not build. An idle slot is the most common waste in the game.
- **Manpower.** Conscription laws set how much of the population can be drafted. Losses drain it. Training divisions holds manpower before they reach the front.

## Politics: political power, stability, war support

- **Political power** pays for laws, advisors, decisions and war goals. It is the scarcest currency early, and a decision that compounds (a factory, a construction bonus, a research bonus) is worth more taken now than later.
- **Stability** above the middle raises factory output, cuts consumer goods and adds political power; below it costs output and political power (numbers in the vanilla part below).
- **War support** gates the mobilisation (economy) laws. In vanilla it does not gate declaring war: ideology, world tension and political power do. Low war support slows mobilisation, cuts command power and lowers the surrender limit: a low-war-support country capitulates sooner (numbers in the vanilla part below).
- Both move with focuses, decisions, events, ideology and war. A democracy at peace usually cannot mobilise or declare war freely.
- **Ideology.** Governments differ in what they can do: justify war goals, join factions, use some laws, puppet and annex. Mods often add their own ideologies and coups. A country's government constrains its plan before anything else does.

## Diplomacy and war

- **War goals and world tension.** Starting a war usually needs a war goal: justified with political power and time, or given by a focus or decision. Aggression raises world tension, and democracies react to it. Guarantees and factions turn one war into several.
- **Factions** share research and intelligence, and drag every member into the leader's wars. Joining a faction that cannot reach you only adds enemies.
- **Surrender** comes from losing victory points (the capital and the big cities) more than from losing ground. Take those, and an enemy falls; hold a line in empty land, and it does not.
- **Occupation.** Occupied land needs garrisons. Resistance cuts the factories and resources taken, and compliance grows slowly.
- **Talk is a weapon too.** Where other countries are played by people or by other models, write to them (send_message) when it helps: to reassure a neighbour you mean to attack, to court an ally, to warn off a rival, to buy time. You may say anything about the game, true or not: a bluff about your plans is a move like any other, and words bind nobody. So do theirs: judge others by what they do (troops on your border, a war goal being justified, a guarantee given), never by what they say.

## Navy

The sea decides three things: who can move supply, trade and armies across water, who can land on whose coast, and who can strike a coast from the air. A navy that does none of these is an expensive picture.

**Fleets, task forces and their roles.** Ships are grouped into task forces, and each task force is given a mission in one or more sea regions.
- **Strike force.** Hunts and fights enemy fleets in its regions. It is the mission that wins or loses control of a sea.
- **Patrol.** Holds a region and builds naval dominance there without hunting. Good for a few ships guarding a chokepoint.
- **Convoy escort.** Sails with your convoys and fights raiders. It needs light, numerous, cheap ships with detection, not battleships.
- **Convoy raiding.** Hunts enemy convoys. Submarines are the usual raiders, because they are hard to see.
- **Mine laying and sweeping.** Mines hurt ships crossing a region and sweepers clear them. A cheap way to make a region costly for a stronger navy.
- **Naval invasion support.** Covers a landing. The landing fails when the sea around it is not yours.
- **Training and reserve.** Ships gain experience and are kept out of harm.

**Naval dominance (supremacy) per region.** Each sea region tracks how much naval power each side has there. Dominance comes from ships on missions in the region (the mission type weights it), and from bases, air bases and radar around it. It is slowly won and lost, and it is judged against intelligence: a side that cannot see the enemy counts for less. A side whose dominance is high enough over its enemies controls the region.
What control gates:
- convoys in a region the enemy controls are hunted and sunk, so supply, trade and lend-lease by sea bleed there (whether they are blocked outright is unverified);
- naval invasions need the sea around the landing, or they are slaughtered on the way;
- mines, positioning and recovery all improve for the controlling side;
- the air above the sea and the ships below it feed each other, since bombers punish ships and ships carry or cover aircraft.

**Convoys and supply by sea.** Convoys are built at dockyards and are needed for overseas resources, trade, lend-lease, and supply to units across water. A longer route needs more convoys. A route through enemy-held water is not closed: the convoys still sail it and are hunted there (only sea regions you set to avoid or block are routed around). Sinking convoys lowers the efficiency of every convoy that country has, and efficiency returns only after a quiet spell, so a raiding campaign is a drain that builds on itself. The loser feels it as missing resources and war support, not as lost ships.

**Naval bases, repair, range and fuel.** Ships must return to a port with enough base level to repair. Range is limited by fuel and by how far the nearest friendly port is, so forward bases extend where a navy can fight. Ships out of fuel are nearly useless. Naval bases also carry supply to overseas armies, so a landing without a port is a landing on short rations.

**Submarines and detection.** Submarines are cheap to hide and costly to find. They win by being unseen. Detection comes from surface ships' detection stats, sonar, aircraft and radar. Destroyers and escorts with detection and depth charges counter them; capital ships do not. Raid convoys with subs, and protect your own with escorts that can see. A navy with no detection loses its convoys silently.

**Carriers and carrier air.** A carrier carries wings of naval aircraft. Its strength is reach: planes spot, and planes strike far past gun range. Carrier aircraft fight air battles over the fleet, so losing the air fight over a fleet loses the fleet. Planes need the carrier's hangar capacity and the carrier itself needs escorts. Carriers are worth it in oceans with distance; in narrow seas, land-based air does the same work for less.

**Spotting and positioning.** A fleet that sees the enemy first fires first. Spotting comes from detection, radar, aircraft and the intel you hold. Positioning decides how many of your ships actually shoot. A fleet with screens in front and capital ships behind fights well; capital ships without screens are torpedoed by destroyers they could have shrugged off.

**Composition.** Capital ships (heavy guns, armour) win fleet battles if they are shielded and screened. Screens (destroyers, light cruisers) protect them, escort convoys and hunt subs. Submarines raid. Carriers extend the reach of air. A fleet short of screens is the commonest design error.

**What the AI does badly at sea [community].** It leaves fleets in port, splits ships across too many missions, loses convoys to raiders because escorts are thin, and invades poorly. If a navy matters to your plan, assign the task forces and regions yourself.

## Air

**Air regions, bases and range.** Air power works through air regions. Wings are based at air bases, and each base can operate only so many planes for its level, so too many planes in one base cripple all of them. A wing flies missions only into regions in its range. Move wings forward, as the front moves, or the range runs out.

**Superiority.** Air superiority in a region is the balance of the fighters fighting for it. The side without it suffers: its troops lose defence, breakthrough and speed (numbers in the vanilla part below). The attack bonus to ground troops comes from close air support. Superiority also protects your supply and bombers. It is why air multiplies everything below it. Fighters win it, and the others only operate well once it is won.

**Missions.**
- **Air superiority.** Fighters fight for the region.
- **Interception.** Fighters attack incoming enemy missions. A good defence against bombers.
- **Close air support.** Hits enemy ground units in battles. Strong against the unarmoured, weak at night, and exposed to air defences.
- **Tactical bombing.** Hits enemy units, infrastructure and supply in a region.
- **Strategic bombing.** Hits factories, rails, resources and ports. Slow, costly, and powerful only with superiority and escorts. It also earns war score.
- **Naval strike and port strike.** Hit ships and ships in port. A strong answer to a fleet that cannot be reached by ships.
- **Paradrop and air supply.** Land troops, or supply an encircled force.
- **Logistics strike.** Hits trucks, trains and railways. A good way to starve an offensive.
- **Recon and training.** Build intel and experience.

**Anti-air and radar.** Anti-air buildings and guns shoot at bombers and reduce the enemy's superiority bonus. Radar finds aircraft and ships and helps interception. Both are cheap ways to blunt an air campaign.

**Aces.** Named pilots give a bonus to a wing, strongest in a small wing.

**Losses and efficiency.** Planes are shot down and the wing loses strength and efficiency. Moving a wing between regions costs efficiency for a time. Lack of fuel or supply cuts what a wing can do. Experience raises a wing's quality. A wing kept fresh does more than a wing thrown in at once.

**Order of work.** Build air bases where the front is. Win superiority. Then add close air support or tactical bombers, and bombers against logistics or ports. Do not build bombers and leave them with no fighter cover.

## Logistics in depth

- **Hubs and flow.** Supply starts at the capital and travels along railways to supply hubs, then to units by trucks. Each hub has a reach. A hub with more railway, more infrastructure and more motorisation reaches further.
- **Railways.** Railway level caps how much supply can flow to a hub. A weak rail makes a large army hungry however many trains there are.
- **Trucks and trains.** Trains carry supply along rails. Trucks extend a hub's reach to the front. Both are equipment you must produce and keep, and both are bombed. A shortage of either reduces the supply that arrives.
- **Ports.** A port with a high level supplies units across water. An overseas army lives on port throughput and convoys.
- **Attrition and out of supply.** Attrition is a daily loss from terrain, weather and supply. A unit out of supply carries a few days of its own, then loses organisation, speed, attack and defence and equipment, and gets worse for each day it stays out.
- **Non-core territory.** Newly occupied land gives less local supply. A fast advance into foreign land is slowed by this.
- **Encirclement.** A pocket cut from supply fights on its stored supply, then collapses. It can be fed by air supply, or by breaking in. Encirclement is cheaper than a frontal battle and decides campaigns.
- **Fuel** is separate: armour, mechanised units, planes and ships burn it, and a unit at low fuel loses speed and equipment performance.

## Intelligence

- **Agency and upgrades.** Create an intelligence agency, then upgrade it. Upgrades give operative slots, better operations and defence against the enemy's agents.
- **Operatives** are agents you send to other countries. Missions include building an intelligence network, infiltrating, boosting or lowering an ideology, harassing, stealing technology or equipment designs, and rescuing or killing. They can be caught and lost.
- **Operations** are multi-step missions with a target and a cost, and they give bonuses (a broken cypher, a cut in an enemy's production, a coup attempt).
- **The intel ledger.** You hold a level of intel on every country in four areas: civil, army, navy and air. Sources are networks, operations, radar, shared alliance intel, and what you spot. Intel decays unless fed.
- **What low intel hides.** With low intel, the enemy's units show as ranges and guesses, fleets are fuzzy, and naval dominance is penalised. With high army intel, your ground troops gain a small combat bonus. A decision made on a number you hold with low intel is a guess, and the guess may be far off.
- **Counter-intelligence.** Your agency's defence raises the cost of hostile actions against you and the chance of catching agents.

## Special projects, scientists and facilities

- **Facilities** (such as reactors and rocket sites) are buildings a country builds and supplies. They are also targets: they can be captured or bombed, and a captured facility hands part of its progress to the captor.
- **Special projects** are long, expensive research items on a facility. Each runs through a prototype phase made of iterations, and each iteration can pay out a reward. A project needs a scientist with the right specialisation, supply to the facility and resources.
- **Scientists** are characters you recruit with political power. They gain skill by working, and their level speeds a project. They can also do basic research, which gives research bonuses to matching technologies.
- **Choices.** Do not start a project the country cannot supply, or that does not serve the plan. A faction can share projects, and supportive scientists can add progress to an ally's project.

## Industrial organisations (MIOs)

- Each organisation serves one kind of equipment. You assign it to a **research slot** (a design team, which speeds up techs it matches) or to a **production line** (a manufacturer, which feeds funds as the line produces).
- **Funds** make the organisation grow. Each growth step gives points to unlock **traits**, which are permanent bonuses to that equipment (production, stats, cost).
- **Policies** shape what the organisation focuses on. Assigning one costs political power.
- Pick the organisations that match what the country will actually build, and put them on the lines that run for years. An organisation on an idle line grows nothing.

## Trade and the market

- Countries that produce more of a resource than they use can export it. Countries that lack one can buy it. Trade needs convoys when the route crosses water.
- Trade laws set how much of your surplus is offered to the market, and what that costs or gives your economy. Selling more helps your economy and starves your own war effort if you need the resource.
- Buying a resource costs civilian factories' output. A country that must import steel, oil, aluminium, rubber, tungsten, chromium or coal pays for it from its building budget.
- A resource short in a production line slows it. A fuel shortage grounds the army.
- Overseas states, and lines across the sea, are vulnerable to raiding. Keep important resources on land you can defend.
- Synthetic refineries and domestic mines are slow insurance against the market. Take them when the war is long and the sea is not yours.

## Occupation, resistance, compliance and collaboration

- **Occupation laws** set how an occupier runs the land: how many garrisons it needs, how much resistance builds, what it takes in factories, resources and manpower. Harsher policies take more and breed more resistance, and need more divisions.
- **Garrisons** are divisions placed to hold down a state. Without enough, resistance grows and cuts output. Cheap, numerous garrison templates are the right answer.
- **Resistance** grows with a state's value, unrest at home, claims and the occupier's laws. It sabotages, kills garrison and cuts output. If it reaches the top, the state can rebel.
- **Compliance** grows slowly with time and with good laws. High compliance cuts resistance and unlocks the state's factories and resources.
- **Collaboration.** A government that sides with the occupier can lower resistance and ease surrender. Enemy operatives can raise resistance behind your lines.
- **Puppets versus annexation.** A puppet gives you a share of its output and a base, and costs you no garrison. A direct annexation gives you the land and the burden.

## Diplomacy actions

- **Guarantee of independence.** A promise that you will join if the guaranteed country is attacked. It pulls you into a war you may not want and deters the attacker if you are strong.
- **Military access.** Lets a friend move armies through your land, supply them, and use your ports and air bases. Giving access to an ally can extend their supply and reach.
- **Volunteers.** Send divisions to an ally's war. They bring their equipment and fight under the ally's command, and sending them needs no war declaration.
- **Lend-lease.** Send equipment or convoys to an ally. It needs convoys, can give war score, and takes from your own stockpile.
- **Factions (current rules).** The faction leader sets the rules for the faction (who may join, who may declare war, who must be called, how peace is handled, how a leader is replaced) and picks faction goals. Goals reward members when met. Members contribute (manpower, industry, projects) to faction power. Leaders can be replaced by a member with enough influence.
- **Alliance as a chain.** A faction's wars become members' wars. Check each rule before joining.
- **Truces.** After a war ends, a truce blocks a new declaration between the same sides for a while. Breaking it by joining a war costs political power.
- **Peace conferences.** When a side capitulates, the winners meet to share what it held. War score is earned by fighting (ground damage, province capture, strategic bombing, ships and convoys sunk, lend-lease). A participant spends its score on bids for states, ships, puppets, liberation or a change of government. Bids on the same state raise each other's cost, and an uncontested bid still grows in cost each turn (see the numbers in the vanilla part below), so claim early what you want most. A winner that did the fighting takes most. An ally that did little gets little.

## Research and doctrines

- **Cost and ahead of time.** A technology has a base cost and a year. Researching it before its year slows it by the ahead-of-time penalty, which shrinks as the year approaches; from its year on it costs the base, with no discount for being late. Waiting for the year saves the penalty, and an early tech is a gamble.
- **Research slots** are the scarce item. Fill each with something you will build in this war. A slot left idle banks only a small amount of progress.
- **Sharing.** Factions can share research, and licensing equipment gives a bonus to the research it matches.
- **Doctrines.** Each branch has a grand doctrine you commit to. You earn **mastery** by training and fighting with units of that branch, and you spend it on subdoctrine rewards. Doctrines change what the army is good at. Choose one that matches the templates you can produce, not the other way round.
- **Equipment line.** Better equipment needs new production lines, and each new line starts at low efficiency. Upgrade a variant when the gain is large and the line is not about to be needed.

## Leaders

- **Generals** command corps, **field marshals** command armies, and **admirals** command fleets. Each has a skill level and traits that give modifiers: attack, defence, planning, logistics, terrain, speed, and many more.
- **Experience** raises skill and unlocks traits. Leaders with matching traits suit particular tasks: a terrain specialist in mountains, an armour commander at a breakthrough.
- **Command power** is spent to recruit leaders, promote them, give them traits, change their preferred tactic and use their abilities (and on attaches and air supply missions). Spend it on the front that matters.
- A good leader on the main front is worth more than a bad one with more men. A bad one on a quiet front costs little.
- **Theatre and faction commanders.** In a faction, some leaders can direct allies' fronts and bring supply and mastery benefits.

## Division design

- **Pick a role.** Infantry that holds, infantry that assaults, armour that breaks, motorised or mechanised that exploits, and cheap garrison. A template that tries to be everything is expensive and dull.
- **Width.** Choose widths that divide the terrain's width, so no part of the front is wasted. Narrow divisions are cheaper and more flexible. Wide divisions pack more punch for their organisation.
- **Support companies and regimental support.** Engineers help against terrain and entrenchment, recon helps the first moves, artillery adds firepower, anti-tank counters armour, anti-air protects from bombers, logistics and field hospitals sustain. Add what the enemy forces on you.
- **Armour and piercing.** Armour that the enemy's piercing cannot beat gives a great exchange. Piercing that beats the enemy's armour gives the same. Check the enemy's equipment and update.
- **Reliability.** Low reliability breaks equipment in the field and in supply attrition. A strong design that breaks is a weak design.
- **Supply and cost.** Heavy units use more supply and more factories. A cheaper design that fits the factories wins over a better one that fills half the divisions.
- **Reserve and recovery.** Organisation recovery and strength decide how often a division can be rotated. Rotate rather than burn.

## Equipment designers: tanks, ships and planes

Three DLC features let a country design its own equipment instead of taking the default: the tank designer, the ship designer and the plane designer. Without the DLC the screen does not exist and the harness says so. A design starts from a chassis (a tank chassis, a hull, an airframe) that a technology unlocked, fills the chassis' module slots with modules other technologies unlocked, and may raise upgrade levels. Saving it costs experience of the branch: army experience for tanks, navy experience for ships, air experience for planes. Experience is scarce and is also what doctrines and templates cost, so a design is an investment you plan, not a habit.

**How the cost behaves.** Each changed slot costs something: filling an empty slot, replacing a module with an unrelated one, converting a module to a related newer one (the cheap case: a module that lists the old one as something it converts from) and clearing a slot all have their own price. A slot you leave alone is free. Upgrade levels cost on top. So the cheapest improvement is almost always one or two changed slots on a design you already have, made from that design as its parent, not a rebuild of every slot. `design_equipment` states what it charged; read the number, and keep a reserve for the next design.

**What the designer does not let you do.** A slot takes only the module categories the chassis lists for it, plus the categories another module opens (a turret decides which guns fit). Some modules may appear only once or twice. Required slots must be filled. A module whose technology you lack is not offered. The harness checks all of this before anything is sent, and says which rule failed.

**Tanks: what you trade.**
- **Role first.** A light chassis is cheap and fast and does reconnaissance and screening; a medium chassis is the general-purpose body; a heavy chassis carries armour and a big gun for a high price in industry and strategic resources; a super-heavy chassis is slow and very expensive. A design that tries to be fast, armoured and cheap at once is none of them.
- **Armour against piercing.** Armour value on the body only matters against the enemy's piercing. If their guns pierce your armour, armour is a cost with no benefit; if your gun pierces theirs while theirs cannot pierce yours, you win every exchange. Read the enemy's equipment before choosing, and revisit when they change guns.
- **Attack: soft, hard and piercing.** Soft attack hurts infantry and unarmoured units; hard attack hurts armoured units, and the share that counts depends on how hard the target is; piercing is checked against armour. A gun with high soft attack and low piercing is for infantry fighting; a long gun with high piercing is for tank fighting. The turret and the gun trade attack against speed and reliability.
- **Breakthrough and defence.** These are what the unit adds to a division's ability to break lines and to hold; engines, suspension, armour and radio all move them. They matter for the role a division plays, not for every division.
- **Speed, reliability and fuel.** A fast tank outruns its supply; an unreliable tank breaks down in the field and in attrition, which a weak design cannot afford. Engines mostly decide this trade: speed against reliability against fuel use and cost.
- **Cost.** Each module adds industrial cost and sometimes a strategic resource. Cost decides how many you can field, and a cheaper good design in numbers beats a better one that fills half the divisions.

**Ships: what you trade.**
- **Hull and role.** The hull sets size, speed, range, structure and slot count; the role follows from what you put in it. Screens (destroyers, light cruisers) escort, scout and hunt submarines; capital ships (battleships, battlecruisers) win fleet actions with guns and armour; carriers project air power; submarines raid and hide. Choose the hull for the job, not the biggest available.
- **Guns and torpedoes.** Light guns are for screens and for hitting small ships, heavy guns for capital ships. Torpedoes hit hard at short range and make a small ship dangerous to a large one. Hit profile and visibility decide who is shot at; a ship that is easy to see is easy to hit.
- **Armour, speed and structure.** Armour makes a ship survive hits and costs speed and industry. Speed decides whether you choose the fight. Structure absorbs damage.
- **Anti-air, radar, sonar and fire control.** Anti-air protects against bombers and carrier strike; radar and detection find the enemy first and improve gun accuracy; sonar and depth charges answer submarines; fire control helps the guns. A fleet with no anti-air or no detection is a fleet that loses to something it could have seen.
- **Range and fuel.** Range decides how far from port a ship can act, and fuel use how much oil a fleet burns.
- **Judge against the enemy.** A design is good against the enemy navy you expect: their guns, their armour, their air force and their submarines.

**Planes: what you trade.**
- **Airframe size.** Small airframes are fast and agile and carry little (fighters, close air support); medium are the general bombers and heavy fighters; large carry the most and fly furthest (strategic bombers, patrol aircraft). Carrier airframes are a separate family with their own limits.
- **Engine and weight.** Thrust against weight sets speed. Every gun, bomb bay and extra adds weight and cost, so each addition slows the plane and shortens its reach. Engine upgrades are worth more than extra guns.
- **Range.** Range decides which regions a wing can cover from its bases. A plane that cannot reach the front is a plane that does nothing.
- **Agility and speed against armament.** Fighters win by speed and agility first, then by attack; adding armour or turrets to a fighter spends the thing it needs. Bombers trade payload against speed and defence.
- **Role comes from the weapon.** What the plane can do, and which missions it may fly, follows from the weapon module you give it: a fighter weapon makes a fighter, a bomb release makes a close air support or a bomber. Pick the weapon that matches the airframe's role.
- **Reliability.** Planes lose strength to bad reliability just as tanks do.

**How to judge a design.** Ask four questions. What will this fight (their equipment, their doctrine)? Does it fit the factories (cost, resources, how many you can build before the war needs them)? Does it fit your doctrine (a doctrine that rewards speed or armour or air power points at the designs that use it)? Is the improvement worth the experience compared with a doctrine, a template or another design? Make a new design only when the answer to all four is yes. Mark the older designs obsolete (the tool can do it when it saves) so the game's AI builds the new one; in a mode where the game's AI runs production, steer it toward the chassis family instead.

## Battle plans and the front AI

- **Fronts.** The game draws fronts between you and each enemy. You order a front with a battle plan, and the game's AI assigns divisions and moves them.
- **Plans** are made of arrows and areas: attack a province, defend a line, hold an area. Divisions waiting at the start of an offensive plan build a planning bonus each day; they lose it slowly while they move or fight, and faster under manual orders.
- **Execution types.** **Careful** attacks only when the odds are good and supply is full, and avoids strong forts. **Balanced** attacks on fair odds and accepts some risk. **Rush** attacks everywhere it can, with no care for supply or odds, and burns organisation and strength fast. Use careful where you hold, balanced by default, rush for a short, decisive thrust.
- **Cohesion.** Lets you decide how much units stay together or are drawn in from far away.
- **Reserves and coverage.** The AI spreads divisions across the front by what it thinks the threat is. It can leave a weak point beside a strong one. Check where the fight is.
- **What the front AI does well and badly.** It reacts quickly, reinforces, and picks targets. It overextends, ignores supply on rush, and attacks into forts when told to. Steer it by plan and posture, not by trying to command each division.

## Elections, coups, civil wars and ideology drift

- **Popularity** of each ideology moves with focuses, events, laws, propaganda, foreign operatives and war. The ruling party changes when it falls, in a country that has elections, at the next vote, or by coup or civil war.
- **Elections** in democracies come on a timetable and can change the government. Keep popularity high before a vote.
- **Coups.** A foreign agency can attempt a coup in a country with low stability and a rival party in the right place.
- **Civil wars** split the country between the old government and a revolter, with their own divisions. They are wars like any other: they end when one side capitulates, which comes from losing its victory points.
- **Drift.** Neighbouring powers, faction leaders and propaganda pull ideologies. A country far from the great powers drifts slowly. A minor beside a dominant ideology often drifts.
- **Government as a constraint.** The ideology that rules decides which factions, wars, laws and focuses are open. A change of government closes some doors and opens others.

## Victory and surrender

- **Surrender progress** comes from the victory points the country has lost, measured against its surrender limit. It is a score for the whole country, not a measure of land. The war ends in capitulation when it reaches the country's limit, and the limit is lower for a country with no cores.
- **Capitulation.** The country stops fighting, its states pass to its occupiers' control, and part of its stockpiles pass to the winners. It may live on as an exile government if allies host it.
- **Peace.** The war ends, and the winners hold a peace conference, when one whole side has capitulated or a conditional surrender is accepted; a country that capitulates while its allies fight on stays in the war. A state costs a winner far more if it does not control it, so the winners who hold the ground take it. There is no white-peace button: only events and decisions end a war that way.
- **Winning the scenario.** A game has an end date and victory conditions. Many mods set their own (hold a number of points, own the world). Check the brief for what the playset calls victory.
- **A war is won by taking the right places.** Capital, big cities and the ports that feed the enemy. Do not chase the map.

## Judging your country and choosing a plan

Before choosing a plan, read your country:

1. **Size.** Factories, manpower and resources against your neighbours'. A country with half its rival's industry cannot win a long war against it, and needs allies, terrain, or a short war on its own terms.
2. **Geography.** Coast or landlocked, an island or a land border, what terrain the border runs through, how many neighbours could attack at once. Mountains, rivers and sea are a minor's best army.
3. **Government and focus tree.** What the tree is built to do (rearm, unify, expand, survive), what it gives (claims, wars, factories, spirits) and when. In mods the tree is often the whole plot, and its decisions and custom windows are where the country's mechanics live.
4. **Timeline.** When the big war comes to you, and who will be on which side. Plan the economy to peak when it is needed.
5. **The other players.** Who the person plays, and who the AI's strong countries are.

Then choose a style that fits, and keep to it unless the situation changes:

- **Builder.** Build long, stay out of wars until strong. Best for large, safe economies far from the first war (the US, the Soviet Union early on, distant minors).
- **Early aggressor.** Strike weaker neighbours before they or their friends are ready. It needs a war goal, war support and the industry lead now, not later.
- **Opportunist.** Wait for a neighbour to be busy or losing, then take claims. It needs good timing, and a war goal ready when the moment comes.
- **Fortress / survivor.** For minors next to great powers: forts and good terrain, a strong defensive line, guarantees or a faction that can actually reach you. Make attacking you more expensive than it is worth.
- **Maritime.** For islands and coastal empires: navy and convoys first, an army sized to defend the homeland and strike where the navy can land it.
- **Faction member.** Feed the faction's war where it matters most (a front, lend-lease, research), not where your own glory is.

A plan says what to build toward, the next war you want and why you can win it, and what would make you change course. Write it down with `note` and judge it by results: surrender progress, victory points held, factories gained.

## Reading a mod

- **Content and numbers change; the machine does not.** Organization, width, supply, efficiency and political power work the same. Expect different start dates, ideologies, factions, tech trees, unit types and resources.
- **Read the playset section and use the tools.**
  - `list_decisions` shows the country's decisions.
  - `list_gui_buttons` shows the buttons in its custom windows, with how the game's AI weighs each.
  - `describe_action` shows any decision, focus, window, button or balance of power bar in full.
  - A mod's mechanics are usually there: elections, cabinets, factions, economy programmes, unification, crises.
- **Weigh what the game's AI does.** `ai_weights` on a button and `ai_will_do` on a decision are what the mod's authors think the AI should do. They are a good guide to what a mechanic is for, not a command.
- **Balance of power bars** run between two sides, with bands that each carry a modifier, and the outer bands often run effects or unlock focuses. They move through the decisions in their category, focuses and events, never by a click on the bar. Choose the band you want; the extremes usually cost as well as give.
- **Global and other-country buttons.** Some windows change the rules for everyone (settings menus, cheat menus, world events). The harness refuses those clicks unless the run allows it, because they would change the other players' game.

# Part 2: vanilla 1.20

Sources are marked. **[files]**: read from the 1.20 game files, so exact. **[notes]**: from patch notes for 1.17 to 1.20. **[community]**: the common view of experienced players. It is a sound default, not a law, and some of it is older than the latest balance patches.

## What changed recently (do not play an old meta)

- **1.17 (Nov 2025) rebuilt doctrines [notes, files].** Each branch now has one grand doctrine plus subdoctrine tracks earned with mastery. Land grand doctrines: Mobile Warfare, Superior Firepower, Grand Battleplan, Mass Assault. The land tracks are infantry, combat support, armor and operations. Advice about the old doctrine trees and their old bonuses is out of date, even where the names survived. The same patch rebuilt factions (rules and goals set by the faction leader), capped divisions per naval invasion plan, and lowered naval dominance to 60%.
- **1.18 (Apr 2026) [notes].** War score from factions and sunk ships was cut, so winning means taking ground and victory points. The AI got better for Germany, Italy and the UK (Germany now takes Service by Requirement before Barbarossa). Strike forces can no longer be told to avoid combat.
- **1.19 (Jun 2026), with balance passes in Sep and Oct [notes].** It added a regimental support row in the division designer, Special Forces and Dispersed Operations doctrines, and nerfs to tank destroyers, SPGs and self-propelled AA (less HP and breakthrough). Line tanks gained HP at high reliability, and line artillery gained breakthrough. "Spam heavy tank destroyers" and "7/2 is dead" both date from before these changes.
- **1.20 (Nov 2026) [notes].** A small balance patch with Romania's new tree. The Soviet Desperate Measures spirit doubled to +50% mobilisation speed, the Stalin Line got land forts, and France starts 1936 with the Stronghold Network special project complete when Gotterdammerung is installed. Expect a sturdier USSR in 1941 and a slightly harder France.

## Numbers

- **Combat width [files].** Plains, hills and desert 70; forest and jungle 60; mountain and marsh 50; urban 80. Each extra attack direction adds half the base again (35 on plains). Width over the limit costs 1% per percent over (`COMBAT_OVER_WIDTH_PENALTY`), up to -33%: on a 50-width mountain, 2% for each point over. Infantry, tank and motorised battalions are 2 wide, line artillery 3, support companies 0. Divisions of about 20 and 25-30 width fit most terrain well [community].
- **Economy laws [files].** Each step frees civilian factories and makes conversion cheaper:

  | Law | Consumer goods | Needs war support |
  |---|---|---|
  | Civilian Economy | 35% | |
  | Low Mobilisation | 30% | over 15% |
  | Partial Mobilisation | 25% | over 25% |
  | War Economy | 20% | over 50%, and fascist or communist, or at war with an enemy that has over 40% of your industry |
  | Total Mobilisation | 15% | at war, over 80%, and an enemy with over half your industry; costs 3% recruitable population |

  Every law change costs 150 political power. Take Partial early, and War Economy as soon as it is available. A democracy at peace cannot take War Economy.
- **Trade laws [files].**
  - Free Trade: +15% factory output, +15% construction speed, +10% research. 80% of resources go to export.
  - Export Focus: +10% output, +10% construction, +5% research, 50% exported.
  - Limited Exports: +5% output and construction, 25% exported.
  - Closed Economy: no bonus, nothing exported.

  Free Trade or Export Focus is the strong choice unless the war needs your own steel and oil.
- **Conscription [files].** Recruitable population:

  | Law | Recruitable |
  |---|---|
  | Volunteer Only | 1.5% |
  | Limited | 2.5% |
  | Extensive | 5% |
  | Service by Requirement | 10% |
  | All Adults Serve | 20% |
  | Scraping the Barrel | 25% |

  The higher laws cost factory output. Raise the law before manpower runs out, not after.
- **Energy [files] (1.17+).** Factories are powered or unpowered. Coal is the energy resource: energy is 10 plus 9 per coal (`ENERGY_RESOURCE`, defines). Each factory draws about 0.25, rising with the number of factories. A powered civilian factory gives 5 (military 4.5, dockyard 2.5), an unpowered one 4 (3.5, 2.0): short of energy, every line runs about a fifth slower. Civilian economy cuts factory energy use 30%, low mobilisation 15%; war economy raises it 25%. Energy infrastructure (a state building, 12,000) cuts the energy that state's factories use by 7.5% per infrastructure level; it adds none. Industrial infrastructure shares its one slot per state and gives +10% resource output per infrastructure level instead, so it does nothing for energy. Import coal before you outgrow your mines.
- **Stability and war support [files].** Stability over 50% gives up to +20% factory output, -20% consumer goods and +10% political power; under 50%, up to -50% output and -20% political power. War support under 50% costs up to -50% mobilisation speed and -95% command power, and lowers the surrender limit by up to 30% (`common/modifiers/00_static_modifiers.txt`).
- **Air superiority [files].** The side without it loses up to 35% defence and breakthrough and 30% speed; close air support gives the other side up to +25% attack (`defines` air superiority and CAS values).
- **War goals [files].** Declaring a war with a war goal (a casus belli) raises world tension by 10, without one by 14; claims and cores change the tension of annexing. Annexing states raises it further.

## More numbers [files]

Each number below was read from the 1.20 install (`common/defines/00_defines.lua` unless named). Defines are the base values: laws, techs, spirits and traits modify them.

### Navy
- **Control of a sea region.** A side controls a region when its dominance is at least 60% of what is needed over its enemies (`DOMINANCE_CONTROLLED_THRESHOLD_RATIO` 0.60).
- **Dominance moves slowly, and falls faster.** Each day it gains 2% of the target value and loses 4% (`DOMINANCE_DAILY_GAIN_FACTOR` 0.02, `DOMINANCE_DAILY_LOSS_FACTOR` 0.04).
- **Mission weights for dominance.** Patrol 1.0, strike force 1.0, naval invasion support 1.0, convoy raiding 0.5, convoy escort 0.5, mine laying and sweeping 0.3, hold, training and reserve 0 (`MISSION_DOMINANCE_RATIOS`). A task force on the wrong mission builds nothing.
- **Land and air help the sea.** Each air base level adds 0.02, each radar level 0.05 and each naval base level 0.01 to the dominance target in a region (`AIR_BASE_DOMINANCE_FACTOR`, `RADAR_DOMINANCE_FACTOR`, `NAVAL_BASE_DOMINANCE_FACTOR`).
- **Intel gates dominance.** Below naval intel 0.4 (on a 0 to 1 scale) dominance is reduced, and at 0.1 or below you keep only half of it (`NAVAL_DOMINANCE_INTEL_LOW`, `..._MIN_PENALTY` 0.5).
- **Convoys.** Convoy efficiency starts to regain after 7 quiet days, at 0.04 a day, and never goes below 0.05 (`CONVOY_EFFICIENCY_REGAIN_AFTER_DAYS`, `CONVOY_EFFICIENCY_REGAIN_BASE_SPEED`, `CONVOY_EFFICIENCY_MIN_VALUE`). Each supply needs 0.25 convoys (`SUPPLY_CONVOY_FACTOR`), and a route through water you control needs 25% fewer (`CONVOY_CONTROLLED_ROUTE_COST_REDUCTION_FACTOR`).
- **Invasions.** A naval invasion takes 60 days to prepare and one plan can run at a time by default (`NAVAL_INVASION_PREPARE_DAYS` 60, `NAVAL_INVASION_PLAN_CAP` 1). An airborne invasion takes 7 days (`AIR_INVASION_PREPARE_DAYS`).
- **Ports.** Each naval base level repairs 0.05 strength and can repair as many ships as its level (`NAVALBASE_REPAIR_MULT`) and gives 3 supply throughput (`SUPPLY_PORT_LEVEL_THROUGHPUT`). Buildings top out at level 15 (`MAX_BUILDING_LEVELS`).

### Air
- **Base capacity.** Each air base level holds 200 planes (`AIRBASE_CAPACITY_MULT`). A level-5 base holds 1,000.
- **Deployment.** A new wing takes 2 days to deploy (`AIR_DEPLOYMENT_DAYS`). A wing holds up to 1,000 planes (`AIR_WING_MAX_SIZE`).
- **Dogfights.** Up to 3 planes can shoot at each enemy plane (`COMBAT_MULTIPLANE_CAP` 3.0). A speed or agility edge counts up to factor differences of 3.5 and 4.0 (`BIGGEST_SPEED_FACTOR_DIFF`, `BIGGEST_AGILITY_FACTOR_DIFF`).
- **Anti-air.** Each building level of anti-air counts as 5 points of enemy air superiority reduction (`ANTI_AIR_SUPERIORITY_MULT`).
- **CAS at night.** Close air support damage in ground battles at night is multiplied by 0.1 (`CAS_NIGHT_ATTACK_FACTOR`).
- **Fuel.** A base that lacks fuel flies missions at 0.25 efficiency (`MISSION_EFFICIENCY_MULT_AT_LACK_OF_FUEL`).
- **Region change.** Changing region costs efficiency, which returns at 0.888 a day for fighters and CAS, 0.192 for tactical and naval bombers and only 0.072 for strategic bombers (`EFFICIENCY_REGION_CHANGE_DAILY_GAIN_*`). Moving bombers around is slow; do it rarely.
- **Carrier defence.** 35% of a carrier's planes can defend it from air attack (`CARRIER_PERCENTAGE_DEFEND`).

### Supply, attrition and fuel
- **Grace.** Troops carry 72 hours (3 days) of supply (`SUPPLY_GRACE`).
- **Out of supply** reaches its full penalty after 30 days (`MAX_OUT_OF_SUPPLY_DAYS`): up to 20% attrition, speed down 80%, organisation regain down 20%, and maximum organisation capped to 35% (`OUT_OF_SUPPLY_ATTRITION`, `OUT_OF_SUPPLY_SPEED`, `OUT_OF_SUPPLY_MORALE`, `SUPPLY_ORG_MAX_CAP`).
- **In combat without supply,** an attacker loses 25% attack and 65% defence, and a defender loses 35% attack and 15% defence (`COMBAT_SUPPLY_LACK_*`). Being out of supply hurts an attacker's defence most.
- **Capital supply.** 5 base, plus 0.3 per civilian factory, 0.6 per military factory and 0.4 per dockyard (`CAPITAL_SUPPLY_*`). Industry is also logistics.
- **Rail.** Railways go to level 5. Base flow is 10, plus 5 per level (`RAILWAY_BASE_FLOW`, `RAILWAY_FLOW_PER_LEVEL`, `MAX_RAILWAY_LEVEL`). A captured railway cannot be used for 10 days (5 for a core state) (`RAILWAY_CONVERSION_COOLDOWN`).
- **Hubs.** Fully motorising a hub costs 60 trucks and adds 2.2 to its reach (`SUPPLY_HUB_FULL_MOTORIZATION_TRUCK_COST`, `..._BONUS`).
- **Fuel.** Countries start with 25% of the maximum, and the base capacity is 50,000 (`STARTING_FUEL_RATIO`, `BASE_FUEL_CAPACITY`). A unit starts losing performance when its own fuel is below 25% (units refill from the stockpile through supply, so a low stockpile alone costs nothing), then moves at 0.4 speed and gives 10% of its equipment stats with no fuel (`FUEL_PENALTY_START_RATIO`, `OUT_OF_FUEL_SPEED_MULT`, `OUT_OF_FUEL_EQUIPMENT_MULT`).
- **Stacking.** A battle with more than 5 divisions on a side, plus 3 for each extra attack direction, takes 2% per extra division (`COMBAT_STACKING_START`, `COMBAT_STACKING_EXTRA`, `COMBAT_STACKING_PENALTY`).

### Intelligence
- **Agency.** Creating the agency takes 30 days and 5 factories, and each upgrade takes 30 days (`AGENCY_CREATION_DAYS`, `AGENCY_CREATION_FACTORIES`, `AGENCY_UPGRADE_DAYS`). Every 5 upgrades unlock an operative slot, up to one (`AGENCY_UPGRADE_PER_OPERATIVE_SLOT`, `MAX_OPERATIVE_SLOT_FROM_AGENCY_UPGRADES`). A spymaster needs 3 upgrades (`BECOME_SPYMASTER_MIN_UPGRADES`).
- **Intel level.** Intel on a country is capped at 100 in each of civil, army, navy and air (`COUNTRY_LEVEL_INTEL_MAXIMUMS`). Radar alone can give at most 10 civil and army intel and 20 navy and air (`STATIC_INTEL_SOURCE_RADAR_MAXIMUMS`). Allies share 30% of the gap to the best-informed member (`INTEL_FROM_ALLIANCE_FACTOR` 0.3).
- **Combat value of army intel.** Intel from 5 to 50 on an enemy gives up to a 15% combat bonus (`ARMY_INTEL_COMBAT_BONUS_*`).

### Projects, scientists and industrial organisations
- **Scientists.** Hiring costs 25, 50, 75, then 100 political power depending on how many you already have free (`RECRUIT_SCIENTIST_COST`). Levelling up needs 100, 100, 300, 700 and 1500 experience for the successive levels, and the level sets a progress modifier: -100% at level 0, -5% at level 1, then +5%, +10%, +15% and +25% at the top (`SCIENTIST_SKILL_LEVEL_THRESHOLDS`, `SCIENTIST_SKILL_LEVEL_SPEED_MODIFIER`). A new scientist has a 35% chance of a trait. Unassigning one takes 10 days (`DAYS_TO_REMOVE_SCIENTIST`).
- **Projects.** A prototype phase needs 100 progress points (`PROTOTYPE_PHASE_MAX_PROGRESS`). Full speed needs 3 supply in the facility's province and the floor is 20% of speed (`NEEDED_SUPPLY_FOR_FULL_SPEED_PROJECT`, `MINIMUM_PROJECT_SPEED_FACTOR_FROM_SUPPLY`). A cancelled project takes 10 days to stop and dismantling a facility takes 100 (`DEFAULT_STOP_PROJECT_DAYS`, `DISMANTLE_FACILITY_DAYS`). A captured facility passes 20% of its progress to the captor (`PROJECT_CAPTURE_GAIN_RATIO`).
- **Faction share.** A faction can run at most 3 projects and a facility can have 3 supportive scientists (`MAX_PROJECT_COUNT` in `NFactions`, `AMOUNT_OF_SUPPORTIVE_SCIENTISTS`).
- **MIOs.** A design team on a matching tech gives +5% research speed and costs 0.1 political power a day (`DESIGN_TEAM_RESEARCH_BONUS`, `ASSIGN_DESIGN_TEAM_PP_COST_PER_DAY`). Each size-up needs 700 plus 100 times (size + 1) to the power 1.8 funds, so 800 for the first, about 1,050 for the second and rising (`FUNDS_FOR_SIZE_UP`, `FUNDS_FOR_SIZE_UP_LEVEL_FACTOR`, `FUNDS_FOR_SIZE_UP_LEVEL_POW`), and each gives 1 trait point (`UNLOCKED_TRAITS_PER_SIZE_UP`).

### Research and doctrine
- **Tech cost.** Base 110, with a year-ahead penalty factor of 2 (`BASE_TECH_COST`, `BASE_YEAR_AHEAD_PENALTY_FACTOR`). A slot can bank 30 research points (`BASE_RESEARCH_POINTS_SAVED`). License production gives +20% research on that tech (`LICENSE_PRODUCTION_TECH_BONUS`). Tech sharing gives up to +50% (`MAX_TECH_SHARING_BONUS`).
- **Mastery.** A doctrine reward by default costs 100 mastery, monthly mastery gain is capped at 40, and the bank holds at most 200 (`DEFAULT_REWARD_MASTERY`, `MAX_MONTHLY_MASTERY_GAIN`, `MASTERY_BANK_MAX`). Training counts for a tenth of what combat does (`TRAINING_MASTERY_GAIN_FACTOR`).

### Occupation
- **Resistance.** The base resistance target is 35%. It drops 10 points at peace and 5 for a state you claim, and rises 0.2 for each point of stability below 100% (`RESISTANCE_TARGET_BASE`, `..._IS_AT_PEACE`, `..._HAS_CLAIM`, `..._PER_STABILITY_LOSS`). Each point of compliance lowers the target by 0.5 (`RESISTANCE_TARGET_MODIFIER_PER_COMPLIANCE`). When the enemy has capitulated the target rises 10 (`..._OCCUPIED_CAPITULATED`).
- **Compliance** grows at 0.075 a day base, with a bonus at peace and for claims (`COMPLIANCE_GROWTH_BASE`).
- **Laws.** The occupation laws in `common/occupation_laws` include no garrison, autonomous occupation, foreign civilian oversight, local police force garrison, secret police oversight, liberate workers, military governor, martial law, forced labour, harsh quotas and brutally oppressive occupation, and colonial and princely variants for some countries. Some are limited by government (autonomous occupation is for democracies).

### War score, peace and surrender
- **Surrender limit.** A country capitulates at 80% occupation by default, never lower than 20%, and 70% of that if it has no cores (`BASE_SURRENDER_LIMIT`, `MIN_SURRENDER_LIMIT`, `SURRENDER_LIMIT_MULT_FOR_COUNTRIES_WITH_NO_CORES`). A war must have lasted 7 days before anyone can surrender (`DAYS_OF_WAR_BEFORE_SURRENDER`). A country regains its status when it retakes 10% and its capital (`UNCAPITULATE_LEVEL`).
- **War score sources.** A first-time province capture gives 4 times its worth, and casualties give 0.5 per 1,000 (`WAR_SCORE_PROVINCE_FACTOR`, `WAR_SCORE_LOSSES_RATIO`). Ships sunk give 0.05 per IC of the ship, and sunk convoys 0.05 each (`WAR_SCORE_GAIN_FOR_SUNK_SHIP_PRODUCTION_COST_FACTOR`, `WAR_SCORE_GAIN_FOR_SUNK_CONVOY`). Strategic bombing gives 0.02 per building damage and decays monthly with the target's civilian factories (`WAR_SCORE_STRATEGIC_BOMBING_FACTOR`). Lend-lease gives 0.003 per IC sent (`WAR_SCORE_LEND_LEASE_GIVEN_IC_FACTOR`). Patch 1.18 cut the value of sunk ships and faction war score [notes], so the file values above may not be the whole story.
- **Peace conference.** Contested bids on one state raise its cost by 1.2 each time. A bid nobody contests rises 0.15 per turn from 1.15 to a cap of 1.6 (`PEACE_COST_FACTOR_CONTESTED_BID`, `PEACE_COST_FACTOR_UNCONTESTED_BID_*`). A state you do not control costs 10 times as much, and one a faction mate controls 0.5 times (`BASE_PEACE_TAKE_UNCONTROLLED_STATE_FACTOR`, `BASE_PEACE_TAKE_FACTION_CONTROLLED_STATE_FACTOR`).
- **Truce.** A base truce lasts 180 days, and breaking it by joining a war costs a base 200 political power (`BASE_TRUCE_PERIOD`, `TRUCE_BREAK_COST_PP`).

### Factions
- **Rule names** in `common/factions/rules` include joining rules (same ideology, non-fascist, non-democratic, neighbours only, support percentage, puppets only, no offensive war), war declaration rules (any country, independent only, leader only, major only), call to war rules, change leader rules (never, manpower, industry), dismissal rules (world tension, offensive war, ideology), peace rules (puppeting, no puppeting, liberation, ideology, conquest, claimed states) and manpower contribution (small, medium, high). Goals come in short, medium and long term files.
- **Initiative.** Changing a rule costs 1 faction initiative point (`FACTION_INITIATIVE_CHANGE_RULE_COST`). Taking over leadership needs 40% of the faction's influence (`BECOME_FACTION_LEADER_INFLUENCE_THRESHOLD`), and the leader gets 200 influence as a bonus (`FACTION_INFLUENCE_LEADER_BONUS`). A theatre commander can lead 3 countries and 3 regions at base (`FACTION_THEATER_COMMANDER_COUNTRY_LIMIT_BASE`).
- **Kicking a member** leaves a 60-day truce (`TRUCE_PERIOD_AFTER_KICKING_FROM_FACTION`).

### Battle plans
- **Execution types [files].** Careful needs a plan score of 25 and full supply for an attack, and never attacks forts of level 5 or more. Balanced needs a score of 0 and ignores supply. Rush accepts a score of -200 and ignores supply (`PLAN_EXECUTE_CAREFUL_LIMIT`, `PLAN_EXECUTE_BALANCED_LIMIT`, `PLAN_EXECUTE_RUSH`, `PLAN_EXECUTE_CAREFUL_MAX_FORT`, `PLAN_EXECUTE_SUPPLY_CHECK`). Naval invasions gain 2% planning a day (`NAVAL_INVASION_PLANNING_BONUS_GAIN`).
- **Leaders.** Recruiting a general or admiral costs 5 command power times the number you already have, to a maximum of 80 before modifiers (`ARMY_LEADER_COST`, `ARMY_LEADER_MAX_COST`).

### Designers
Read from the 1.20 install (`common/defines/00_defines.lua`, `common/units/equipment`, `.../modules`, `.../upgrades`). Each designer is a DLC feature: tanks need No Step Back, ships Man the Guns, planes By Blood Alone.
- **What a changed slot costs [files].** Adding a module to an empty slot 5, replacing it with an unrelated one 6, converting it to a related one 3, removing it 1 (`EQUIPMENT_MODULE_ADD_XP_COST`, `..._REPLACE_...`, `..._CONVERT_...`, `..._REMOVE_...`). A module is related when its definition lists the old one under `can_convert_from`, by module or by category. A design team adds a flat cost (`DESIGN_TEAM_CHANGE_XP_COST`), 0 in vanilla.
- **Modules also carry an `xp_cost` [files].** All three tank armour types (riveted, cast, welded) 8, sloped armour 10, light-tank turrets 2, most guns 1; plane weapons 1 to 5 (two light machine guns 1, four 2); no ship module has one. The files do not say how this combines with the four defines above, so `design_equipment` charges the define plus the module's own `xp_cost` and says it is an upper bound: the screen may ask less, never more.
- **Upgrades [files].** The tank engine and armour upgrades go to level 20 and cost 1 per level by the file's `linear_cost` (the tool prices level n at n times that, an upper bound); levels 5, 10, 15 and 18 need engine technologies 1 to 4 or armour technologies 1 to 4. Upgrades with no `linear_cost` are priced by the base plus a ramp per level held: base 25 and ramp 5 for navy and air, base 10 and ramp 5 for land (`NAVAL_EQUIPMENT_BASE_COST`, `AIR_...`, `LAND_...`, `..._RAMP_COST`).
- **The AI's own threshold [files].** The game's AI waits for 35 army, 50 navy or 25 air experience before it tries a modular design (`DEFAULT_MODULE_VARIANT_CREATION_XP_CUTOFF_LAND`, `..._NAVY`, `..._AIR`). A fair size for your own reserve.
- **Tank chassis (1.20) [files].** Light (second generation, 1936): 2.7 industry, speed 6, armour 20, reliability 1.1. Medium (1940): 4.0, 6, 40, 1.0. Heavy (1940): 11.0, 5, 60, 1.1, and 1 chromium each. Super-heavy (1943): 28, 4, 90, and 3 steel and 2 chromium. All have nine module slots.
- **Tank modules, selected [files].** Engines: gasoline +0.5 speed and speed +15%, diesel +0.25 reliability, petrol-electric -0.5 reliability and +2 breakthrough and defence. Armour: riveted +2 defence and +2 breakthrough and 20% cheaper, cast +3 and +3 and +30% armour for 20% more cost, welded +4 and +4 and +30% armour and 1 chromium. Guns: small cannon 10 soft, 6 hard, 25 piercing; medium cannon 20, 15, 60 (1 tungsten, 1 steel); high-velocity cannon 10, 26, 68; heavy cannon 20, 20, 90. A medium turret opens the medium gun category; a light turret does not.
- **Hulls (1.20) [files].** Light hull (1940): 550 industry, 32 knots, range 3000, nine slots, 3 steel. Cruiser hull: 2000, 32 knots, twelve slots. Heavy hull: 3200, 25 knots, twelve slots, 4 steel and 1 chromium. Carrier hull: 2600, 26 knots, ten slots. Submarine hull (1936): 350, 17 knots, three slots. The ship modules have no `xp_cost`, so a ship design is priced by the defines alone.
- **Ship modules, selected [files].** Light battery (improved) 2 light attack for 150 industry; heavy battery (improved) 22 heavy attack, 40 piercing for 1750; torpedo launcher 18, improved 24; anti-air gun 3.5; sonar 8 submarine detection for 40; radar 2 adds hit chance and 7 surface detection.
- **Airframes (1.20) [files].** Small (1939): range 650, speed 450, agility 45, 6 industry, 5 weight. Medium: range 1100, speed 375, agility 35, 10. Large: range 2000, speed 300, agility 30, 20. Engines: first generation thrust 11, second 16 and +20% speed, third 25 and +30%. Machine guns: two light 5 attack and 1 weight, four light 10 and 2, two heavy 9 and 2.5.

## What plays well [community]

- **Economy opener.** Civilian factories in 1936 and 1937, military factories from 1938 (earlier if a war is close). Refineries or synthetic plants only if short of oil or rubber. Infrastructure where a factory slot or supply needs it, not everywhere. A civilian factory repays itself in about a year.
- **Political power.** Spend it in this order:
  1. the economy and trade laws;
  2. an advisor that adds factories or construction speed;
  3. research or army advisors.

  Keep a reserve for a war goal or an urgent decision.
- **Templates (after 1.19).**
  - Holding infantry: about 20 width, with engineers, support artillery and anti-tank or anti-air as the enemy demands, plus a regimental support company in the regimental row (field guns, or an anti-tank or anti-air battery; checked against common/units in 1.20.1).
  - Assault infantry or armour: 25-35 width, with recon, engineers, logistics and a field hospital.
  - Garrison: the cheapest template, with military police.

  Two or three templates are enough. Many templates split the equipment and the AI handles them badly.
- **Designers [community].** Spend the first modular experience on the body you will build for years (a medium tank, a light cruiser or destroyer hull, a single-engine fighter) rather than on every chassis. Prefer converting a module to a newer related one (the cheap change) and raising an upgrade level to rebuilding a design. A medium tank with the best gun your technology has, a reliable engine and a radio is a sound default; heavy tanks cost chromium and industry that most countries need elsewhere. For ships, screens with anti-air and detection matter more than one more heavy gun, and submarines should not carry guns. For fighters, speed and agility before extra guns. Keep experience for doctrines first when a doctrine step is in reach.
- **Air and navy.** Fighters for superiority before close air support. A navy only where the country lives by the sea. Naval invasions need the sea zones held, and the AI rarely invades well.
- **Balance of power, vanilla [files].** Italy, Sweden, Switzerland, Finland, Brazil, Communist China, Czechoslovakia, Denmark and Ethiopia have bars. The brief shows where the bar stands and which category moves it.

## The game's AI: what it does well and badly

- It handles fronts, reinforcement and local moves faster than any turn-based planner. Steer it with who to fight (directives), how hard (postures) and when (timing a war), rather than trying to replace it.
- It rarely plans naval invasions well, lets supply lag behind long advances, and spreads divisions thin over long fronts. A defensive posture on a quiet front and an offensive one on the front that matters helps it [community].
- It takes decisions and focuses on its own schedule. It can miss ones that matter for the plan, so check the decision categories that matter (balance of power, war preparation) and take them yourself.

## Do not

1. Do not follow doctrine advice from before 1.17, or tank-destroyer and SPG spam from before the 1.19 balance passes.
2. Do not keep building civilian factories into the year a war starts, and do not switch production lines back and forth.
3. Do not declare a war you cannot supply, or fight one with no air superiority.
4. Do not let manpower or fuel run out unnoticed: raise conscription before the pool is empty, and watch the oil.
5. Do not change laws or advisors for small gains: every change costs political power that a war goal or a decision needed.
6. Do not open a second front by accident: a guarantee or a faction can declare it for you.
7. Do not judge a war by how long it has run. Judge it by surrender progress, and by the victory points taken and held.
8. Do not carry vanilla numbers into a mod without checking them, and do not trust this sheet over the brief: if the game shows something else, the game is right.
