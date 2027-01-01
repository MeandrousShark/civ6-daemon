# Lessons (cross-game runbook)

Mistakes that the tools can't catch for us. Rules the tools now enforce (refusals,
tripwires, review lines) were removed; their messages carry the reason. When the user
corrects something, add or update a bullet here: **Rule.** Why (game, turn). Check.
If the check is mechanical, make it a tool guard or tripwire instead and drop the bullet.

## Strategy

- **Keep a written long-term plan** (victory path, expansion/war target, milestone turns)
  and make each turn serve it. Rome T1-32 drifted reactively while boxed in. Check: the
  diary `planning` field names the phase, target and next milestone turn.
- **Fix an era-score gap the turn `ERA_DARK_RISK` fires, with moments checked in the game
  text.** England T81-89 fell 4 short: the admiral-kill target fled, the settle site was
  out of reach and would have bled -9 loyalty, and gold patronage gave +1, not +3. Check:
  each planned moment's conditions read from `Expansion1_Moments.xml`/`_Text.xml`, and
  at least 2x the shortfall scheduled.
- **When at war, put the whole empire on it, then catch up after.** Babylon (user): the second Greek
  war ran on 9 to 12 units while cities built districts and settlers, so Athens took T126-T158 and the
  last Greek city fell only at T220. Check: before declaring, every productive city has units or siege
  queued, military policies are slotted and gold goes to units and upgrades; builds go back to economy
  when the target falls or peace is signed, never halfway.
- **Don't pick a victory path before the opening war is decided.** Keep the shortlist
  loose (confidence notes, no commitment) until the first big war resolves. England T22
  (user). Check: no `committed` path before ~T60 or the war's end.
- **Never list Score as a fallback path** unless within 10 turns of the turn limit.
  India T210 (user). Check: shortlists cover Domination, Science, Culture, Religion,
  Diplomatic only.
- **Scout the gaps next to our own cities**, not just far away. Rome T32. Check:
  `get_map_area` radius 4 around each city; fog within ~6 tiles gets a scout.
- **Read effects from the game, never from memory** (buildings, units, policies, GPs,
  government-exclusive cards). Rome T127 (Intelligence Agency), T171 (New Deal on
  Monarchy); England T55 (planned to buy walls: only Valletta's suzerain can). Check:
  `Locale.Lookup(GameInfo.<Table>[x].Description)` or the tool's description; `HasTech`
  before estimating turns to a tech; a buy plan needs a `buy:` price in
  `get_city_production`.
- **Compare every unlocked policy card, not just the slotted ones, each time changes are free.**
  England T222 (user): with 13 suzerainties, International Space Agency (Globalization) was worth
  +1073 science and Collective Activism (Social Media) +455 culture a turn, both unused while
  Raj and Wisselbanken held slots. Check: read the full `get_policies` output, never only the
  slot lines, and estimate each card's yield; per-suzerain cards are +5% each.
- **Treat `Consider Changing Governments` as a decision, not noise.** England T214-222 (user):
  stayed in Communism while Digital Democracy (+2 amenities per city, +2 culture per specialty
  district, 3 diplomatic and 5 wildcard slots) and Synthetic Technocracy unlocked. Digital
  Democracy's civic was open from T208 and started only at T214. Check: when the prompt fires,
  compare slots, bonus and penalty with the current government; queue a government's civic the
  turn it opens.
- **A district on rainforest, woods or marsh needs the tech that clears the feature.** Scotland
  T28 (user): bought a rainforest Campus tile for 80g, unusable until Bronze Working. Check:
  `CityManager.GetOperationTargets` puts the tile in `PLOTS`, not `BLOCKED_PLOTS`, before
  spending gold on it; an owned improved resource tile is blocked too.
- **Read a Great General/Admiral's aura before retiring it**; at war the aura usually
  beats activation. India T210 (Samori Toure). Check: passives in `get_great_people`.
- **Read a Great Person's effect in one call, pick the tile, then activate in the next.**
  England T142: Galileo (250 science per adjacent mountain) was activated in the same command
  that read his text, on a 1-mountain tile with a 3-mountain tile next door. Check: no
  `action=activate` in a command that also reads the effect.
- **Pass on a Great Person the empire can't use.** Passing costs only part of the points and the
  rest carries over to the next one. Scotland T128 (user): recruited Hildegard, who needs a Holy
  Site we don't have, for 120 points when passing cost 24. Check: a city has the district the
  ability needs before `recruit_great_person`; otherwise read the pass cost and
  `reject_great_person`.
- **A Great Merchant must be unspent to found a Corporation**; one that has used any charge
  can't. A suzerain city-state's copy counts toward the 3 resources. England T170 (user).
  Check: full charges, plus our copies and city-state copies, before moving the merchant.
- **Check a city's districts before sending a spy** (gold needs a Commercial Hub).
  England T160 (Tyre). Check: list the target's districts before `spy_action travel`.
- **A city-state with no suzerain can be a tie at a high count, not open.** Babylon T254: 3 envoys
  went to Singapore for a suzerainty, but Korea and Vietnam were tied at 7. Check: every major's
  `GetInfluence():GetTokensReceived(id)` for that city-state before sending more than 1 envoy.
- **Counterspy missions, friendships and alliances expire quietly.** Babylon T269-270: both alliances
  lapsed together and the main Spaceport's counterspy went idle during the laser build. Check:
  `get_spies` for a spy with no mission and `get_diplomacy` for lapsed allies every 5 turns; renew the
  friendship first, then the alliance.
- **Levied city-state units go home when the levy ends.** India T120. Check: note the
  end turn in the plan; units vanishing with no combat were probably levied.
- **Levied units can't act on the levy turn.** Levy the turn before declaring war so they
  strike first. England T22 (user). Check: levy turn < war turn.
- **Plan museum themes before activating an artist.** An art museum needs 3 works of one type by
  3 different artists, and new art can't move for 10 turns. England T218 (Birmingham). Check:
  the target museum's works, and the type of the artist's next work, before `activate`.
- **Run `get_park_sites` before buying a Naturalist.** All 4 tiles must belong to one city;
  the tool lists ready sites and the exact changes for near misses. Rome T156, England T223
  (one 375g tile purchase made a park).

## Units and civilians

- **Plan arrivals with moves to spare.** Rough terrain, river crossings (no bridge) and
  the pathfinder's taste for jungle can leave a unit unable to act. Rome T8, T14, T44,
  T110; India T45. Check: `get_pathing_estimate` moves-left on arrival; ranged units
  move one known flat tile at a time when they must shoot after moving.
- **Support units move with their escort.** A ram or siege tower left alone next to an
  enemy dies or is captured on the AI turn. England T91, T107 (two rams). Check: after
  moving the escort, every support unit near the front shares a tile with a combat unit.
- **Moves can embark mid-path even when the destination is land.** England T71-93: a
  horseman, swordsmen and a settler ended embarked next to enemies. Check: near the
  front, move to an adjacent land tile per call.
- **Re-read a unit's tile right before moving it when the user is playing along.** England
  T191 (user): the Modern Armor stood next to a 3 HP city, and a move planned from its old
  tile drove it away from the capture. Check: `get_units` in the call before the move, and
  no move for a unit whose tile changed since the plan.
- **Never attack with a land unit from the water.** England T185 (user): an embarked Tank
  took 42 damage from a city for 7 dealt, and the preview said 11. Check: before a land
  unit's `attack`, its own tile is land; use naval melee for cities ringed by water.
- **Near the front, march one leg at a time and stop at named safe tiles**; keep units
  4+ tiles from a defended enemy city until the assault turn. Route civilians through
  waypoints behind the line. India T226 (Tank next to a Vampire), T231 (builders), T232
  (two Tanks 2-3 tiles from Uppsala). Check: the move's `EXPOSED:` line.
- **A unit under half HP leaves the front the same turn, even if it could still kill something.**
  Babylon T158 (Bombard), T166 and T179 (Line Infantry): each stayed in reach of cavalry or a city
  and died on the AI turn, the last one with its Siege Tower. Check: the snapshot's
  `WOUNDED_EXPOSED` line is empty before `end_turn`; swap the unit into a city or put it 3+ tiles back.
- **Never chain an action onto a move without checking the unit arrived.** England T215 (a farm
  demolished on the wrong tile), T219 (El Greco painted in the wrong museum after a blocked
  move); Babylon T79 (a settler stopped one tile short and founded next to a volcano). Check: the
  unit's x,y equals the target before `improve`, `remove_improvement`, `activate` or `found_city`.
- **Never end a unit's turn on a floodplain when another tile will do.** Scotland T30: a flood took
  60 HP off a healthy warrior parked at (63,20). Check: the parking tile's feature is not
  FLOODPLAINS; civilians too.
- **Re-issue multi-turn moves each turn** for units not under plan marches. Rome T27.
- **A missing unit id doesn't mean the unit died.** Scotland T258: the Ironclad was reported lost, but
  the user had upgraded it to a Destroyer, which gives a new id. Check: `get_units` at its last tile.
- **Drive scouts by hand.** Auto-explore walks into camps and stalls near foreign units.
- **`unit_action attack` always attacks; never call it just to read the estimate.** Use
  `preview=true`. England T57 (galley traded 37 HP for 20 into a fresh galley). Check:
  an attack call is a decision, made after the preview.
- **Promote before acting** (XP doesn't overflow), except when the unit's action this
  turn is time-critical (capture, flip-the-city spread, needed rebase). India T211.
  Units with 0 moves can't be promoted until next turn.
- **Some districts defend like an Encampment** (Gaul's Oppidum: HP, ranged strike, ZOC).
  India T202. Check: `GameInfo.Districts[x]` HitPoints before parking wounded units near
  an enemy city's districts; bomb them first.
- **Siege units that can't see the city: upgrade the Balloon to a Drone** rather than
  repositioning for turns. Rome T166-170. Check: `GetOperationTargets(unit, RANGE_ATTACK)`
  lists the city plot.
- **A coastal improvement that refuses repair was likely lost to sea level rise**; it
  needs a Flood Barrier. Rome T176-180.
- **Never park a builder on an unescorted outer-ring tile waiting for a tech.** Rome T1.
- **Improve every tile a city works, all game.** Babylon (user): 26 improvements for 35 citizens at T112,
  97 for 191 at T264, and 31 open builder jobs at T261 while 5 builders sat idle, 4 of them saved for
  lasers. More food and production early compounds. Check: the `UNIMPROVED_TILES`
  tripwire is quiet, or a Builder is queued the same turn.
- **Early builder charges go to resource tiles only**, never plain farms; hold the charge until
  the tile is owned or the tech is in. Scotland T3 (user: wheat, then the salt mine). Check: in
  the opening, the tile of every `improve` has a resource.

## Diplomacy and threats

- **A city under half HP with enemies landing comes before kills.** Buy or pull
  defenders in, heal the garrison, and count the attackers that can reach it next turn.
  England T59-60 (Sheffield at 86/200, user stepped in). Check: on `CITY_DAMAGED`, list the
  enemy units within 2 tiles and the city's HP after their likely hits.
- **Recheck neighbors every ~5 turns early; Unfriendly means war in 10-20 turns.** Rome
  T18 (Persia, 3x military). Check: `get_diplomacy`; on Unfriendly with 2x+ military,
  walls, a ranged unit per border city, units on hills.
- **Declare friendship with every FRIENDLY AI that isn't a war target in ~30 turns**
  (civ review lists them). The AI only accepts at Friendly. Rome T49.
- **Trades are the user's** until a live send test passes (sends are gated). Multi-step
  diplomacy must be paced across separate calls, never request/send/close in one Lua
  chunk (India T48-T125 hangs; details in `docs/scripted-play.md`).
- **Quote again after every sale; an AI's price is only good until its income changes.** Scotland T142
  (user): India paid 15 a turn for tea, then a silk offer at its older 16 a turn quote only
  opened an empty trade screen, three times (it could pay 4). Check: a fresh quote between two
  sales to the same civ, and no second try after "did not answer".
- **A test-mode trade quote runs high; ask about 25% less when sending.** Babylon T100-109: Mali's
  horse quotes were refused at full price and cleared about a quarter lower. Check: the first send
  is at most 75% of the quote.
- **A border troop warning answered NEGATIVE declares a surprise war.** Scotland T215: Tomyris said
  "your troops tread too close to my borders" with a free Liberation War ready, and NEGATIVE sent
  DECLARE_SURPRISE_WAR (150 grievances). Check: before answering, read the session's statement in
  `DiplomacyManager.csv`; on WARNING_TOO_MANY_TROOPS_NEAR_ME declare the chosen war first, or answer
  POSITIVE and pull back.
- **Read a target city's walls and defense before declaring or staging a war.** Scotland T215: the
  army reached Delhi with Mortars that did about 6 damage to 300 HP Renaissance walls at defense 83.
  Check: an `attack preview=true` estimate, or the target's wall HP, before the first unit marches.
- **World Congress:** queue votes the turn before the session (only `IsNew` rows count);
  vote YES on every non-hostile special-session proposal (World's Fair, Games, aid), and
  NEVER vote down a World's Fair (England T212, user);
  size votes to beat the biggest rival plus one. Rome T138, T188; India T117, T147, T207.
- **Never queue an empty Congress ballot (`votes='[]'`)**: the handler then votes option A on
  everything and spreads all our favor. England T180 (157 favor). Check: queue explicit
  entries; a listed resolution with `votes: 1` is free, and unlisted ones get the free vote.

- **Only use what our civ has revealed.** Ludwig T146-T154 (user): raw Lua listed all of Egypt's cities,
  and the war plan targeted Akhetaten, which was never revealed on our map. Check: any Lua that reads a
  rival's cities or units filters on `PlayersVisibility[0]:IsRevealed(x, y)` (units: `IsVisible`).
- **Don't stage inside a target's borders before declaring war.** Ludwig T154 (user, not fully sure):
  declaring may push our units out of their territory. Check: units wait just outside the border, unless
  a test in this game shows they stay.
- **An unwalled city won't stay unwalled, so bring siege.** Ludwig T154 (user): Shedet built walls while
  the army was still marching. Check: Trebuchets or a Siege Tower travel with the army, and the walls are
  read again on the turn of the declaration.

## Turn flow

- **Turn opener before moving units:** great people (recruit, activate), empty
  tech/civic, policies (empty or free this turn), new government, governor points,
  envoys, dedication, empty build queues. India T200-209 (user).
- **`end_turn` runs alone and its output is read in full.** Never chain it after
  purchases or attacks, never pipe it through head/tail, never use it as a placeholder.
  Rome T160; India T110, T140, T173. If it didn't advance, clear every blocker.
- **After a dismissed war or special session, read the turn before calling `end_turn`
  again.** The AI phase can still be running; a re-send ends the next turn unplayed.
  England T100-101. Check: `get_game_overview` turn matches the turn being played.
- **`skip_remaining_units` zeroes every unmoved unit**, civilians and marching armies
  included; order everything first. Rome T64; India T136.
- **A new Corporation must be named before the turn can end**, and only the user can type
  the name in the game popup. England T193 (user): `end_turn` hung on it. Check: after
  founding one, stop, suggest a few silly names, and wait for the user to name it.
- **After exploration moves, check `get_pending_diplomacy` before `end_turn`**; a
  first-meet greeting can hang the turn. Rome T122.
- **Pin every target, attack tile and settle site** with `set_map_pin`
  (`ICON_DISTRICT_CITY_CENTER` for settle sites; the user's mod clears it on founding).
  Rome T68.
- **`purchase_item` buys for real; `confirm=False` is not a price check.** Get costs
  from read-only Lua (`city:GetGold():GetPurchaseCost(...)`). Never restart the daemon
  while a coder agent is still editing. England T12 (game crashed mid-buy).
- **Restarts, reloads and spy escape routes are the user's.** On a hang, stop the daemon
  by PID and name the autosave to load. India T48; Rome T141 (escape-route crash).
- **Never fire the game's UI events from Lua to show text** (`Events.StatusMessage`). Scotland T235
  (user): a greeting sent that way was followed by a refused `end_turn` and a game crash. Check: talk
  to the user in the session only; no `Events.*(...)` calls in any Lua.
- **FireTuner and hotseat don't mix**; a multiplayer session is refused, so stop and
  report it.
