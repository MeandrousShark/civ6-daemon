---
type: notes
status: active
tags: [civ6, ludwig, mods]
---

# Game 6: Ludwig II and the game modes

Read from the installed game and mod files on 2026-12-31.

## Ludwig II (Germany)

- **Swan King:** a wonder gives +2 culture per adjacent district, even while unfinished. After Castles,
  all culture adjacency also gives tourism.
- **Free Imperial Cities:** one more district per city than population allows.
- **Hansa** (Industrial Zone, Apprenticeship, half price): +2 per Commercial Hub, Aqueduct, Canal and
  Dam, +1 per resource, +1 per 2 districts.
- **U-Boat** (Submarine): cheaper, +10 CS on ocean.

Plan: in each city pick one wonder tile with as many district tiles around it as possible, place the
wonder early and ring it with districts. Pair every Hansa with a Commercial Hub and an Aqueduct.
Each turn a district or wonder is placed, check the open tiles around every wonder first (user, T113).
T113: placing Temple of Artemis at (51,21) next to 5 districts gave +11 culture at once.
An unfinished wonder is lost if another civ completes it, so prefer ones nobody is racing for.

## Urban Identities (mod)

The map has marked regions. The first major civ to settle or capture a city in a region gets its trait for
good; the city center must stand on a region tile. Best for us:

- Wonders and districts: Igneous Intrusion (+15% wonders with an Industrial Zone on a region tile),
  Steep Slopes (+2 adjacency on region tiles, but -30% district production), Hardwood Trees (+1 production per era).
- Theater Square: Clay Deposits (+2 culture, and production if next to an Industrial Zone), Scenic Vistas (+3
  culture, -15% districts), Massive Trees (+3, -15% districts).
- Trade: Mountain Pass (Commercial Hub +4 gold, +1 route), Natural Outpost (Encampment +2 routes).
- Growth and amenities: Karst Aquifers, Idyllic Scenery, Rejuvenating Springs.
- Lose everything with an Industrial Zone: Spawning Grounds, Bird Sanctuary. With a Campus: Ominous Forest,
  Geyser Field. With a Harbor: Undersea Formations.

`.civ-scripting/regions.sh` lists the regions on revealed tiles.

## Monopolies and Corporations

- Industry: 2 improved copies of one luxury (a suzerain city-state's count) plus Currency; a Builder
  charge on one of them. One per city. Culture luxuries (+20%): coffee, silk, spices, wine. Gypsum
  and marble: +30% buildings. Science (+15%): tea, mercury, turtles.
- Corporation: 3 copies, an Industry, Economics and an unspent Great Merchant. Doubles the bonus.
- Monopoly at 60% of the world's copies: gold, and tourism for each civ without the luxury.

## Oceans (mod)

Kelp: +1 food, slows ships, removable with Celestial Navigation. Sea luxuries differ per continent.
Fisheries can't be worked but give adjacent Fishing Boats +2 food.

Barbarian Clans and Secret Societies are in `rules/deity-playbook.md`.

## Alcazars (user, T117)

We are suzerain of Granada, so Builders can make them. +2 culture, science equal to half the tile's
Appeal, tourism from culture after Flight. Any land tile without a feature or resource, never next
to another Alcazar. `get_builder_tasks` does not list them: check open tiles by Appeal by hand.

## Tourism routes (user, T130)

- Open borders and a trade route each add +25% tourism towards that civ. Alliances already include mutual open borders
  (checked T130 for America, India and England).
- Keep one international route to every major civ. Spend gold on Markets and Lighthouses for capacity, then Traders.
- Egypt (denounced us) and the unmet civ still need borders and a route.
