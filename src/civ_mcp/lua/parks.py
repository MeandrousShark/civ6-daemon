"""National Park sites: Lua scan, parser and text output."""

from __future__ import annotations

from dataclasses import dataclass, field

from civ_mcp.lua._helpers import SENTINEL

MAX_SITES = 8

_PARK_SITES_LUA = r"""
local me = Game.GetLocalPlayer()
local vis = PlayersVisibility[me]
local function clean(s) local r = tostring(s):gsub("|", "/") return r end
local cities = {}
for _, c in Players[me]:GetCities():Members() do table.insert(cities, c) end

local charming = nil
for row in GameInfo.AppealHousingChanges() do
    if row.Description == "LOC_TOOLTIP_APPEAL_CHARMING" then charming = row.MinimumValue end
end
charming = charming or 2
-- Buying and swapping stop at this range; culture can take tiles further out
local buyRow = GameInfo.GlobalParameters and GameInfo.GlobalParameters["CITY_MAX_BUY_PLOT_RANGE"]
local buyRange = buyRow and tonumber(buyRow.Value) or 3
local acquireRow = GameInfo.GlobalParameters and GameInfo.GlobalParameters["PLOT_INFLUENCE_MAX_ACQUIRE_DISTANCE"]
local scanRange = acquireRow and tonumber(acquireRow.Value) or 5

-- Brazil and the Biosphere raise the appeal that rainforest and marsh give
local adjust = {}
pcall(function()
    local function isAppealMod(id)
        local m = GameInfo.Modifiers[id]
        return m ~= nil and string.find(m.ModifierType, "FEATURE_APPEAL", 1, true) ~= nil
    end
    local cfg = PlayerConfigurations[me]
    local civ, leader = cfg:GetCivilizationTypeName(), cfg:GetLeaderTypeName()
    local traits, mods = {}, {}
    for row in GameInfo.CivilizationTraits() do
        if row.CivilizationType == civ then traits[row.TraitType] = true end
    end
    for row in GameInfo.LeaderTraits() do
        if row.LeaderType == leader then traits[row.TraitType] = true end
    end
    for row in GameInfo.TraitModifiers() do
        if traits[row.TraitType] and isAppealMod(row.ModifierId) then mods[row.ModifierId] = {} end
    end
    for row in GameInfo.BuildingModifiers() do
        if isAppealMod(row.ModifierId) then
            local b = GameInfo.Buildings[row.BuildingType]
            for _, c in ipairs(cities) do
                if b and c:GetBuildings():HasBuilding(b.Index) then mods[row.ModifierId] = {} end
            end
        end
    end
    for row in GameInfo.ModifierArguments() do
        if mods[row.ModifierId] then mods[row.ModifierId][row.Name] = row.Value end
    end
    for _, a in pairs(mods) do
        if a.FeatureType then
            adjust[a.FeatureType] = (adjust[a.FeatureType] or 0) + (tonumber(a.Amount) or 0)
        end
    end
end)

local skipped, skipWhy = 0, ""

-- A table of facts for a usable tile, false for one that blocks a park
local function inspect(plot)
    local idx = plot:GetIndex()
    if not vis:IsRevealed(idx) then return false end
    if plot:GetDistrictType() >= 0 or plot:GetWonderType() >= 0 or plot:IsNationalPark() then return false end
    local natural = plot:IsNaturalWonder()
    if plot:IsWater() and not natural then return false end
    local owner = plot:GetOwner()
    if owner ~= -1 and owner ~= me then return false end
    local t = {plot = plot, idx = idx, x = plot:GetX(), y = plot:GetY()}
    if owner == me then
        local c = Cities.GetPlotPurchaseCity(plot)
        if c == nil then return false end
        t.ownerId = c:GetID()
        t.ownerName = clean(Locale.Lookup(c:GetName()))
    end
    t.stand = not plot:IsImpassable()
    local imp = plot:GetImprovementType()
    if imp >= 0 then
        local row = GameInfo.Improvements[imp]
        if row.Removable == false then return false end
        t.imp = clean(Locale.Lookup(row.Name))
        t.clear = row.Goody == true or row.BarbarianCamp == true
    end
    t.appeal = plot:GetAppeal()
    local mountain = plot:IsMountain()
    t.kind = natural and "wonder" or (mountain and "mountain" or "land")
    t.short = (natural or mountain) and 0 or math.max(0, charming - t.appeal)
    return t
end

local cache = {}
local function tile(plot)
    local idx = plot:GetIndex()
    if cache[idx] == nil then
        local ok, res = pcall(inspect, plot)
        if not ok then skipped = skipped + 1; skipWhy = clean(res):gsub("[\r\n]", " "); res = false end
        cache[idx] = res
    end
    return cache[idx]
end

local function neighbors(plot)
    local list = {}
    for d = 0, DirectionTypes.NUM_DIRECTION_TYPES - 1 do
        local n = Map.GetAdjacentPlot(plot:GetX(), plot:GetY(), d)
        if n then table.insert(list, n) end
    end
    return list
end

-- A feature a builder can remove to raise the appeal next to it
local function chopAt(plot, inDiamond)
    local f = plot:GetFeatureType()
    if f < 0 then return nil end
    local row = GameInfo.Features[f]
    if row.Removable ~= true or (row.Appeal or 0) + (adjust[row.FeatureType] or 0) >= 0 then return nil end
    if plot:GetDistrictType() >= 0 or plot:IsNationalPark() then return nil end
    -- A diamond tile gets bought and cleared by its own listed changes
    if not inDiamond and (plot:GetOwner() ~= me or plot:GetImprovementType() >= 0) then return nil end
    local need = nil
    local tech = row.RemoveTech and GameInfo.Technologies[row.RemoveTech]
    if tech and not Players[me]:GetTechs():HasTech(tech.Index) then need = clean(Locale.Lookup(tech.Name)) end
    return {x = plot:GetX(), y = plot:GetY(), name = clean(Locale.Lookup(row.Name)), need = need}
end

local function appealFixes(ts, changes)
    local inDiamond = {}
    for _, t in ipairs(ts) do inDiamond[t.idx] = true end
    local options, order = {}, {}
    for _, t in ipairs(ts) do
        if t.short == 1 then
            for _, n in ipairs(neighbors(t.plot)) do
                local idx = n:GetIndex()
                if options[idx] == nil then
                    local ok, chop = pcall(chopAt, n, inDiamond[idx])
                    options[idx] = (ok and chop) or false
                    if options[idx] then
                        options[idx].covers = {}
                        table.insert(order, idx)
                    end
                end
                if options[idx] then table.insert(options[idx].covers, t) end
            end
        end
    end
    -- One removal can serve several short tiles, so take the widest first
    local fixed = {}
    while true do
        local best, bestScore = nil, 0
        for _, idx in ipairs(order) do
            local o, count = options[idx], 0
            for _, t in ipairs(o.covers) do if not fixed[t.idx] then count = count + 1 end end
            local score = count * 2 + ((count > 0 and not o.need) and 1 or 0)
            if count > 0 and score > bestScore then best, bestScore = o, score end
        end
        if not best then break end
        local names = {}
        for _, t in ipairs(best.covers) do
            if not fixed[t.idx] then
                fixed[t.idx] = true
                table.insert(names, "(" .. t.x .. "," .. t.y .. ")")
            end
        end
        local text = "remove_feature " .. best.name .. " on (" .. best.x .. "," .. best.y .. "): +1 appeal to " .. table.concat(names, " and ")
        if best.need then text = text .. " (needs " .. best.need .. " first)" end
        table.insert(changes, text)
    end
    for _, t in ipairs(ts) do
        if t.short > 0 and not fixed[t.idx] then
            table.insert(changes, "(" .. t.x .. "," .. t.y .. ") appeal is " .. t.appeal .. ", short by " .. t.short .. " (no fix found)")
        end
    end
end

-- The city that needs the fewest buys and swaps to own all four
local function pickCity(ts)
    local best, bestKey = nil, nil
    for _, c in ipairs(cities) do
        local cid, ok, moves, buys, dist = c:GetID(), true, 0, 0, 0
        for _, t in ipairs(ts) do
            local d = Map.GetPlotDistance(c:GetX(), c:GetY(), t.x, t.y)
            dist = dist + d
            if t.ownerId ~= cid then
                if d > buyRange then ok = false break end
                moves = moves + 1
                if t.ownerId == nil then buys = buys + 1 end
            end
        end
        local key = moves * 10000 + buys * 100 + dist
        if ok and (bestKey == nil or key < bestKey) then best, bestKey = c, key end
    end
    return best
end

-- Every plot a city could own is a possible bottom tile
local bottoms, seen = {}, {}
for _, c in ipairs(cities) do
    local start = Map.GetPlot(c:GetX(), c:GetY())
    local ring, visited = {start}, {[start:GetIndex()] = true}
    for _ = 1, scanRange do
        local nextRing = {}
        for _, p in ipairs(ring) do
            for _, n in ipairs(neighbors(p)) do
                local idx = n:GetIndex()
                if not visited[idx] then
                    visited[idx] = true
                    table.insert(nextRing, n)
                    if not seen[idx] then seen[idx] = true; table.insert(bottoms, n) end
                end
            end
        end
        ring = nextRing
    end
end

local function evaluate(b)
    local l = Map.GetAdjacentPlot(b:GetX(), b:GetY(), DirectionTypes.DIRECTION_NORTHWEST)
    local r = Map.GetAdjacentPlot(b:GetX(), b:GetY(), DirectionTypes.DIRECTION_NORTHEAST)
    local top = l and Map.GetAdjacentPlot(l:GetX(), l:GetY(), DirectionTypes.DIRECTION_NORTHEAST)
    if not (l and r and top) then return nil end
    local ts = {}
    for _, p in ipairs({b, l, r, top}) do
        local t = tile(p)
        if not t then return nil end
        table.insert(ts, t)
    end
    if not (ts[1].stand or ts[2].stand or ts[3].stand or ts[4].stand) then return nil end
    local city = pickCity(ts)
    if not city then return nil end
    local cid, cname = city:GetID(), clean(Locale.Lookup(city:GetName()))
    local changes, total = {}, 0
    for _, t in ipairs(ts) do
        total = total + t.appeal
        local at = "(" .. t.x .. "," .. t.y .. ")"
        if t.ownerId == nil then
            table.insert(changes, "purchase_tile " .. at .. " for " .. cname)
        elseif t.ownerId ~= cid then
            table.insert(changes, "swap_tile " .. at .. " from " .. t.ownerName .. " to " .. cname)
        end
    end
    for _, t in ipairs(ts) do
        if t.imp then
            local at = "(" .. t.x .. "," .. t.y .. ")"
            if t.clear then
                table.insert(changes, "clear the " .. t.imp .. " on " .. at .. " (move a unit onto it)")
            else
                local text = "remove_improvement " .. t.imp .. " on " .. at
                if not t.stand then text = text .. " (a builder can't stand there, so it may not be removable)" end
                table.insert(changes, text)
            end
        end
    end
    appealFixes(ts, changes)
    return {tiles = ts, city = cname, total = total, changes = changes, idx = ts[1].idx}
end

local sites = {}
for _, b in ipairs(bottoms) do
    local ok, site = pcall(evaluate, b)
    if not ok then
        skipped = skipped + 1
        skipWhy = clean(site):gsub("[\r\n]", " ")
    elseif site then
        table.insert(sites, site)
    end
end
table.sort(sites, function(a, b)
    if #a.changes ~= #b.changes then return #a.changes < #b.changes end
    if a.total ~= b.total then return a.total > b.total end
    return a.idx < b.idx
end)

local ready = 0
for _, s in ipairs(sites) do if #s.changes == 0 then ready = ready + 1 end end
print("PSUMMARY|" .. #sites .. "|" .. ready .. "|" .. charming)
pcall(function()
    local listed = {}
    for _, idx in ipairs(Game.GetNationalParks():GetPossibleParkTiles(me) or {}) do
        local p = Map.GetPlotByIndex(idx)
        if p then table.insert(listed, p:GetX() .. "," .. p:GetY()) end
    end
    print("PGAME|" .. table.concat(listed, ";"))
end)
if skipped > 0 then print("PSKIP|" .. skipped .. "|" .. skipWhy) end
for i = 1, math.min(#sites, __MAX_SITES__) do
    local s = sites[i]
    print("PSITE|" .. s.city .. "|" .. s.total)
    for _, t in ipairs(s.tiles) do
        print("PTILE|" .. t.x .. "," .. t.y .. "|" .. t.appeal .. "|" .. t.kind .. "|" .. (t.stand and 1 or 0))
    end
    for _, text in ipairs(s.changes) do print("PFIX|" .. text) end
end
print("__SENTINEL__")
"""


@dataclass
class ParkTile:
    x: int
    y: int
    appeal: int
    kind: str  # "land", "mountain" or "wonder"
    can_stand: bool


@dataclass
class ParkSite:
    city: str
    total_appeal: int
    tiles: list[ParkTile] = field(default_factory=list)  # bottom tile first
    changes: list[str] = field(default_factory=list)


@dataclass
class ParkSites:
    sites: list[ParkSite] = field(default_factory=list)
    total: int = 0
    ready: int = 0
    charming: int = 2
    # Tiles the game itself lists as able to host a park now; None if unreadable
    game_tiles: list[tuple[int, int]] | None = None
    skipped: int = 0
    skip_reason: str = ""


def build_park_sites_query() -> str:
    """Scan revealed tiles near our cities for National Park diamonds (InGame context).

    A diamond is a bottom tile, its NW and NE neighbours and the tile above them.
    Water, foreign, district, wonder and existing park tiles drop a diamond.
    """
    return _PARK_SITES_LUA.replace("__MAX_SITES__", str(MAX_SITES)).replace(
        "__SENTINEL__", SENTINEL
    )


def _xy(text: str) -> tuple[int, int]:
    x, y = text.split(",")
    return int(x), int(y)


def parse_park_sites(lines: list[str]) -> ParkSites:
    """Parse the PSUMMARY, PGAME, PSKIP, PSITE, PTILE and PFIX lines."""
    out = ParkSites()
    summary = False
    for line in lines:
        tag, _, rest = line.partition("|")
        if tag == "PSUMMARY":
            total, ready, charming = rest.split("|")
            out.total, out.ready, out.charming = int(total), int(ready), int(charming)
            summary = True
        elif tag == "PGAME":
            out.game_tiles = [_xy(p) for p in rest.split(";") if p]
        elif tag == "PSKIP":
            count, _, reason = rest.partition("|")
            out.skipped, out.skip_reason = int(count), reason
        elif tag == "PSITE":
            city, total = rest.rsplit("|", 1)
            out.sites.append(ParkSite(city, int(total)))
        elif tag == "PTILE" and out.sites:
            xy, appeal, kind, stand = rest.split("|")
            x, y = _xy(xy)
            out.sites[-1].tiles.append(ParkTile(x, y, int(appeal), kind, stand == "1"))
        elif tag == "PFIX" and out.sites:
            out.sites[-1].changes.append(rest)
    if not summary:
        raise ValueError("park scan returned no result: " + " / ".join(lines[:3]))
    return out


def _tile_text(t: ParkTile) -> str:
    kind = "" if t.kind == "land" else f"{t.kind}, "
    return f"({t.x},{t.y}) {kind}appeal {t.appeal}"


def narrate_park_sites(data: ParkSites) -> str:
    notes: list[str] = []
    if data.game_tiles is not None:
        listed = " ".join(f"({x},{y})" for x, y in data.game_tiles) or "none"
        notes.append(f"Tiles the game itself lists as parkable now: {listed}")
    if data.skipped:
        notes.append(
            f"WARNING: {data.skipped} tile(s) could not be read and were skipped: "
            f"{data.skip_reason}"
        )
    if not data.sites:
        return "\n".join(
            [
                "No National Park sites found near your cities. Every revealed diamond "
                "has a tile that is water, foreign, a district, a wonder or already a "
                "park, or no city of yours can own all four.",
                *notes,
            ]
        )
    lines = [
        f"National Park sites: {data.ready} ready, {data.total - data.ready} need "
        f"changes (tiles need appeal {data.charming}+, a mountain or a natural wonder)"
    ]
    for n, site in enumerate(data.sites, 1):
        state = "READY" if not site.changes else f"{len(site.changes)} change(s)"
        bottom = site.tiles[0]
        stand = " ".join(f"({t.x},{t.y})" for t in site.tiles if t.can_stand)
        lines.append(
            f"{n}. [{state}] bottom ({bottom.x},{bottom.y}), city {site.city}, "
            f"total appeal {site.total_appeal}"
        )
        lines.append("   tiles: " + "; ".join(_tile_text(t) for t in site.tiles))
        lines.append(f"   Naturalist can stand on: {stand or 'none of them'}")
        for i, change in enumerate(site.changes, 1):
            lines.append(f"   {i}) {change}")
    more = data.total - len(data.sites)
    if more > 0:
        lines.append(f"+{more} more")
    lines.extend(notes)
    if any(c.startswith("purchase_tile") for s in data.sites for c in s.changes):
        lines.append("purchase_tile only works on a tile touching that city's borders.")
    lines.append(
        "To designate: put a Naturalist on one of the tiles, then unit_action "
        "designate_park. The game's own check decides."
    )
    return "\n".join(lines)
