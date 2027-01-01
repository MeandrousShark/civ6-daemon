# Deity playbook

Triggers and benchmarks for Deity (Gathering Storm). The AI starts with extra units
and settlers plus hidden combat and yield bonuses; a passive player is behind by T50.
Fast expansion plus targeted aggression is the counter.

Numbers were checked against the installed game data. "Engine behavior" items are
community-tested, not in the XML. Mods can change unit stats; `get_units` shows live ones.
Check numbers against the game files, not web guides (often wrong). Install:
`~/.local/share/Steam/steamapps/common/Sid Meier's Civilization VI/`. Rules data in
`Base/Assets/Gameplay/Data/` and `DLC/Expansion2/Data/` (GS loads the `Expansion1_*.xml`
copies inside `Expansion2`; later files `<Update>`/`<Delete>` rows; `DLC/Ethiopia/Data/`
replaces city-state envoy bonuses). The game's own UI Lua is the best source for API names.

## Benchmarks (every 10 turns)

| Turn | T50 | T70 | T100 |
|------|-----|-----|------|
| Cities (settled or captured) | 3-4 | 5-6 | 8+ |

- Below benchmark: the best food/production city queues a Settler this turn (if done in
  12 turns or less), or the plan names the city to capture and the turn.
- A captured city is a free grown city with districts; it replaces Settlers.
- Grow to ~8+ cities, ~4-5 tiles apart. Settlers need pop 2+; run Colonization.
- A neighbor boxing us in caps our city count all game: make it the war target early
  (no walls, few units, tier-1 government).
- AI Settlers/Builders move lightly escorted. Capturing one (scouts can) is a free city
  or 3 charges; often worth a war in the first ~40 turns.

## Opening (T1-30)

- Settle T1-2; move at most 1 tile unless it reaches fresh water or coast.
- Order: Scout/Slinger, Slinger/Warrior, Settler (pop 2), Settler, Builder.
- Expect an AI rush T12-35. Have 3+ military by T20, fortified on hills/forest near the
  capital; let them attack into you.
- Clear barbarian camps within ~6 tiles fast.

## Policies and governments

- Changes are free the turn a civic completes: re-slot every time.
  Settlers -> Colonization; Builders -> Ilkum (+30%); Ancient/Classical military -> Agoge
  (+50%); barbarians -> Discipline; else Urban Planning.
- Feudalism wave: Builders under Ilkum finished just before Feudalism, then more under
  Serfdom (+2 charges).
- Governments (military/economic/diplomatic/wildcard): Classical Republic 0/2/1/1 for
  growth, Oligarchy 2/1/0/1 for early war; Merchant Republic 1/2/2/1, Monarchy 2/1/1/2,
  Theocracy 2/2/1/1; Democracy 1/3/2/2 or Fascism 4/1/1/2 (+5 CS) later. Synthetic
  Technocracy +30% production on projects. Each tier +1 favor/turn and more envoys.
- Gov Plaza tier-3 buildings unlock that government's Legacy card (War Department under
  Fascism gave the Fascist Legacy card).

## Builders and chopping

- Base chop: forest 20 production, rainforest 10+10 food, marsh 20 food; scales with
  game progress; Magnus +50%. Early chops into Settlers or military to stack policies.
- Charge order: farms/mines on worked tiles, luxuries/strategics, then chops.

## Districts

- Cost locks when placed: place a district the turn it unlocks, finish later (place,
  then set the old item back).
- A type costs 25% less while we own fewer than the average civ.
- Per city: Campus first, then Commercial Hub (river) or Harbor, Industrial Zone in
  production cities, Theater for culture. One Government Plaza early (+1 adjacency to
  neighbors). Holy Site only for a religion plan or +3 adjacency.
- Specialty districts get +1 per 2 adjacent districts: cluster them.

## Governors

Magnus first in the capital when expanding (Provision). Pingala for science/culture.
Victor at a war front, Liang for builders, Amani for suzerainty. A new or captured city
with low loyalty gets a governor the same turn.

## City-states and envoys

| Type | 1 envoy | 3 | 6 |
|---|---|---|---|
| Scientific | +1 science capital + Library | +2 University | +3 Research Lab |
| Cultural | +1 culture capital + Amphitheater | +2 Art/Archaeology Museum | +3 Broadcast Center |
| Religious | +1 faith capital + Shrine | +2 Temple | +3 worship building |
| Trade | +2 gold capital + Market/Lighthouse | +4 Bank/Shipyard | +6 Stock Exchange/Seaport |
| Industrial | +1 production capital + Workshop | +2 Factory | +3 Power Plant |
| Militaristic | +1 unit production capital + Barracks/Stable | +2 Armory | +3 Military Academy |

Consulate counts as the tier-3 building, Chancery as tier-6, for every type.

- Suzerain: 3+ envoys and strictly more than anyone (ties give nobody). +1 favor/turn,
  its resources, bonus, levies.
- New city-state -> 1 envoy now. Uncontested -> stop at 3. Contested -> only if we can
  finish 1-2 ahead; skip races where the AI has 5+. Go to 6 only with several tier-3
  buildings or a Chancery. Spend envoys the turn we get them.
- Diplomatic League doubles the first envoy per city-state. Diplomatic Quarter next to
  the city center: +1 envoy, Consulate +2 envoy points/turn.
- War on a city-state wipes our envoys there.

## Era score

- Thresholds: Dark below 14, Golden at 28; +1 per city, +5 per past Golden, -5 per past Dark.
- Cheap moments: camp clear +2/+3, meet civ +1, natural wonder +1/+3, first suzerain +2,
  high-adjacency district +3, unique district +4, wonder +4, captures, first techs/civics.
- 10 turns before an era ends below Normal: buy moments (`ERA_ENDING_SOON` tripwire).
- Dedications: Monumentality (expansion, faith-buy settlers in a Golden Age), Free Inquiry,
  Reform the Coinage, Exodus. A Golden Age in a later era can offer a free GDR.

## War against the Deity AI

- The AI focuses the weakest or most damaged unit in reach. Never end a turn with a
  wounded unit it can reach.
- Defense: hills +3, woods/rainforest +3, across a river +5, fortify +3/+6. Marsh and
  floodplains -2.
- Healing: city 20, own land 15, neutral 10, enemy 5. Fight inside our borders when we can.
- Damage 24-36 (avg 30) at even CS, times e^(0.04 x CS diff). The AI has a hidden bonus:
  attack with a margin; at a deficit only to finish a kill.
- Flanking/support exist only with Military Tradition.
- Attack order each war turn: bombers/siege on walls and garrison, then fighters/ranged
  on units or the city, then melee only for a kill or the capture. Save melee HP.
- After declaring war, try a ranged or air attack the same turn; only treat it as a
  staging turn if that returns NO_ENEMY.
- Counter anti-cavalry with melee, never cavalry (cavalry takes +10 against it).
- Melee vs crossbows/archers: take Tortoise first.
- Early iron is scarce: upgrade Warriors instead of building new units.
- Naval melee can capture coastal cities (a second attack direction) but can't attack
  land units; galleys can't enter ocean. Naval ranged hits land.
- Kill enemy religious units at war: stand on their tile, then `condemn_heretic`.
- Pillage (`unit_action pillage`, 3 moves): farms/fishing boats heal +50 HP; mines/lumber
  mills 50 gold; quarries/pastures/plantations/camps 25 faith; districts give their yield.
  Air strikes on an empty district pillage one building per strike (cuts a siege
  target's production).
- Sieging a walled city:
  - Wall damage: melee 15%, land ranged 50% (and -17 RS), siege 100%. Walls 100/200/300.
  - Ram beats Ancient walls only; Siege Tower Ancient and Medieval.
  - Hit walls every turn (they repair after 3 quiet turns).
  - Zone all 6 tiles so the garrison can't heal (ranged/siege don't zone):
    `SIEGE_RING_GAP` tripwire.
  - Units under ~60 HP end 3+ tiles from every walled city.
  - Renaissance walls on a capital need 3+ siege units, Artillery or air. Siege units 2
    tiles from a city with a Field Cannon get focused; fire from range 3.
  - Only melee captures; keep one with moves for the final hit. Heavy/light cavalry ignore ZOC.
- War cost: formal war (denounce, wait 5 turns) is 2/3 the grievances of surprise; check
  `get_war_options` for the cheapest casus belli. Razing costs 3x keeping. Keep and
  garrison captures; convert them to our religion.
- War weariness: +2 per fight abroad, +3 per unit killed, 400 = -1 amenity; decays
  50/turn at war, 200 at peace.
- The AI rarely cedes cities in peace deals: take them first.

## Economy

- Trade route slots: Foreign Trade +1, +1 per city with a Market or Lighthouse.
- Fill every slot. Domestic yields go to the origin: feed new cities by starting routes
  there (rebase with `teleport`) until ~pop 8, then international for gold.
- Sell surplus luxuries and spare favor to AIs (the user handles trades for now).
- Amenities are a yield multiplier, not just a floor to stay above. Surplus 0 to 2 is Content
  (no bonus), 3 to 4 Happy (+10% to all non-food yields), 5+ Ecstatic (+20%, and +20% growth).
  Push the best science and production cities to 5 first, before space projects.
- Strategic resources are a capped stockpile spent by units and upgrades.

## Secret Societies (game mode)

Join one ever (`appoint_governor("GOVERNOR_<SOCIETY>")`), permanent.

| Society | Found by | Tier 1 | Medieval | Industrial |
|---|---|---|---|---|
| Hermetic Order | natural wonder | +2 adjacency per Ley Line | Alchemical Society | +1 Ley Line yield per GP |
| Owls of Minerva | city-state meet | +1 Economic slot, routes give envoys | Gilded Vault | +1 Wildcard, +2 spies |
| Voidsingers | goody hut | Old God Obelisk | 20% faith as gold/science/culture | Cultists |
| Sanguine Pact | camp clear | Vampire in capital | Vampire Castles | Vampires -5 CS adjacent |

Hermetic for science/culture (join before placing districts), Owls for diplomacy/trade
(lean Owls when close: gold helps every victory), Voidsingers for religion, Sanguine for
early domination. Same-society AIs +8 opinion, others -5.

## Barbarian Clans (game mode)

From `DLC/BarbarianClansMode/Data/BarbarianClansMode_GameplayData.xml`; final costs are
engine-computed, so read the live price in the outpost popup.

- Camps survive a unit entering them. Interactions from the outpost banner:
  - **Hire**: 0.6x the unit's buy price (warrior 95g vs 160g, England T13); needs a city;
    cooldown 15 turns (naval 20). Cheapest emergency defender.
  - **Bribe**: base 50g (naval 30), rises with city count; stops attacks on our cities
    (likely 20 turns).
  - **Incite** vs a met civ: 160g melee, 200 cavalry, 120 naval; cooldown 15.
  - **Ransom** a captured unit: 0.75x its price.
  - **Raid** (combat unit enters): gold, outpost survives, cooldown 10.
  - **Disperse**: destroys it, 10 XP (plus the base camp gold/era score, unverified).
    Tool: `unit_action` `disperse_camp` / `raid_camp`; the unit needs moves left, and attacking into the camp uses them, so disperse the turn after.
- Conversion to a city-state at 120 points, mostly from food on unowned tiles nearby;
  hire +5, bribe +8, raid -10, incite/ransom -5. Converting gives a new city-state to
  envoy, nothing direct.
- Clan types: flatland/woodland/hills melee, horse/chariot/jungle cavalry (need horses or
  ivory within 3), naval (coastal). Ranged share 15-50% by type.

## Victory notes

- Science: Earth Satellite, Moon Landing, Mars Colony, Exoplanet Expedition, then travel.
  Spaceport needs flat land.
  - Science endgame (Scotland, T242-264): the ship flies 50 light years at 1 a turn, +1 per laser.
    Offworld Mission unlocks lasers and needs the other future techs, so research them during the ship build.
    Have 3 Spaceports ready. A ground laser adds 5 power demand; an orbital one costs 30 aluminum.
  - Royal Society: a Builder on the Spaceport tile, `project_production`. It spends all its charges at once
    (about 30 production each) and each city takes one Builder a turn, so have a full Builder per Spaceport
    ready every turn. A laser that reaches 600 this way finishes at once and counts that same turn.
  - A ground laser adds nothing until its city is powered, which the game works out at the turn change.
  - Save for the laser turns: 1000g a Builder, 30 aluminum an orbital laser. Babylon (T265-273) built 5
    lasers and missed a turn by 1 light year, for lack of one Builder.
  - Time a civic to finish when lasers unlock: the switch to Synthetic Technocracy is then free.
- Culture: our total visiting tourists beat every other civ's domestic count, so eliminating the
  civ with the most domestic tourists lowers the bar. Open borders and trade routes +25% per civ;
  Environmentalism +25%, Heritage Tourism, Online Communities, luxury monopolies (+301% in game 3).
  Base tourism: National Parks (`get_park_sites`), Ski Resorts (never next to each other), Seaside Resorts, Alcazars and other improvements with culture.
- Religion: if a rival nears majority everywhere, take its holy city; Inquisitors defend.
- Domination: original capitals of major civs only (`get_victory_progress` lists them).
- Diplomatic: 20 DVP; the AI votes against the leader.
  - Aid Requests pay the winner 2 DVP. One `PROJECT_SEND_AID` scores 200 in every open one; 1 gold = 1 point.
  - Winning-side vote +1 DVP. DVP resolution: A +2 to target, B -2.
  - Border Control Treaty: always 2 votes on A for ourselves; it wins every time (user). Queue
    `{"hash": -2026419498, "option": 1, "target": 0, "votes": 2}` before every session.
  - If the bloc will strip us and we can't outvote it, vote B on ourselves (-1 net).
