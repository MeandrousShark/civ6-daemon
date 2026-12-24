"""Victory domain — Lua builders and parsers."""

from __future__ import annotations

import logging

from civ_mcp.lua._helpers import _LUA_COMPAT, _LUA_VICTORY_ENABLED, SENTINEL, _int
from civ_mcp.lua.models import (
    CultureTotal,
    DemographicEntry,
    OriginalCapital,
    SpaceProject,
    VictoryPlayerProgress,
    VictoryProgress,
)


log = logging.getLogger(__name__)


def _num(s: str) -> int | float:
    """Parse "12", "12.0" or "33.5" (light years can be fractional)."""
    v = float(s)
    return int(v) if v == int(v) else v


SPACE_PROJECT_LABELS = ("Satellite", "Moon", "Mars", "Exoplanet")

# Lua fragment: spaceDone(player) -> "e,m,b,x" flags (1 done, 0 not, ? unknown), count.
# Uses GetNumProjectsAdvanced like the game's own WorldRankings screen;
# GetScienceVictoryPoints is the Exoplanet ship's travel (light years), not projects.
_LUA_SPACE_PROJECTS = """
local SPACE_PROJECTS = {
    {"PROJECT_LAUNCH_EARTH_SATELLITE"},
    {"PROJECT_LAUNCH_MOON_LANDING"},
    {"PROJECT_LAUNCH_MARS_BASE", "PROJECT_LAUNCH_MARS_COLONY"},
    {"PROJECT_LAUNCH_EXOPLANET_EXPEDITION"},
}
local function spaceDone(pl)
    local flags, n = {}, 0
    for _, names in ipairs(SPACE_PROJECTS) do
        local v = "?"
        for _, nm in ipairs(names) do
            local row = GameInfo.Projects[nm]
            if row then
                local ok, c = pcall(function() return pl:GetStats():GetNumProjectsAdvanced(row.Index) end)
                if ok and type(c) == "number" then v = (c > 0) and "1" or "0" end
                break
            end
        end
        if v == "1" then n = n + 1 end
        table.insert(flags, v)
    end
    return table.concat(flags, ","), n
end
local function spaceTravel(pl)
    local ly, need = 0, 0
    pcall(function() ly = pl:GetStats():GetScienceVictoryPoints() end)
    pcall(function() need = pl:GetStats():GetScienceVictoryPointsTotalNeeded() end)
    return ly or 0, need or 0
end
"""


def build_space_race_query() -> str:
    """InGame: space projects done and Exoplanet travel for every known major.

    Prints SPACEDONE|pid|name|e,m,b,x|lightyears|needed. Flags are 1/0/?
    for Satellite, Moon, Mars, Exoplanet.
    """
    return (
        """
local me = Game.GetLocalPlayer()
local pDiplo = Players[me]:GetDiplomacy()
"""
        + _LUA_SPACE_PROJECTS
        + """
print("SPACEME|" .. me)
for i = 0, 62 do
    local p = Players[i]
    if p and p:IsMajor() and p:IsAlive() and (i == me or pDiplo:HasMet(i)) then
        local flags = spaceDone(p)
        local ly, need = spaceTravel(p)
        local name = Locale.Lookup(PlayerConfigurations[i]:GetCivilizationShortDescription()):gsub("|", "/")
        print("SPACEDONE|" .. i .. "|" .. name .. "|" .. flags .. "|" .. ly .. "|" .. need)
    end
end
print("{SENTINEL}")
"""
    ).replace("{SENTINEL}", SENTINEL)


def parse_space_flags(text: str) -> list[bool | None]:
    """ "1,0,?,0" -> [True, False, None, False]; always 4 entries."""
    vals = text.split(",")
    out: list[bool | None] = []
    for i in range(4):
        v = vals[i] if i < len(vals) else "?"
        out.append(True if v == "1" else False if v == "0" else None)
    return out


def parse_space_race(lines: list[str]) -> list[dict]:
    """Parse SPACEDONE| lines into dicts with done flags (True/False/None).

    Each row has "me": True for our own player when a SPACEME| line is present.
    """
    rows: list[dict] = []
    me_id = None
    for line in lines:
        if line.startswith("SPACEME|"):
            try:
                me_id = int(line.split("|")[1])
            except (ValueError, IndexError):
                pass
    for line in lines:
        if not line.startswith("SPACEDONE|"):
            continue
        p = line.split("|")
        if len(p) < 6:
            log.warning("Short SPACEDONE line: %r", line)
            continue
        try:
            done = parse_space_flags(p[3])
            rows.append(
                {
                    "player_id": int(p[1]),
                    "name": p[2],
                    "done": done,
                    "count": sum(1 for d in done if d),
                    "lightyears": _num(p[4]),
                    "needed": _num(p[5]),
                    "me": me_id is not None and int(p[1]) == me_id,
                }
            )
        except ValueError:
            log.warning("Unparseable SPACEDONE line: %r", line)
            continue
    return rows


def space_flags_known(rows: list[dict]) -> bool:
    """True if at least one project flag was actually read (not all unknown)."""
    return any(d is not None for r in rows for d in r["done"])


def space_threat_events(rows: list[dict]) -> list[tuple[int, str]]:
    """(priority, message) warnings for rivals' space progress."""
    out: list[tuple[int, str]] = []
    for r in rows:
        if r.get("me"):
            continue
        done = r["done"]
        names = space_project_names(done)
        if not names and r["lightyears"] <= 0:
            continue
        who, have = r["name"], f"{len(names)}/4 ({', '.join(names)})"
        if done[3] or r["lightyears"] > 0:
            out.append(
                (
                    1,
                    f"!! SCIENCE VICTORY IMMINENT: {who} launched the Exoplanet "
                    f"Expedition ({r['lightyears']}/{r['needed']} light years travelled)!",
                )
            )
        elif done[2] or len(names) >= 3:
            out.append(
                (
                    1,
                    f"!! SPACE RACE: {who} has {have} space projects, "
                    "Exoplanet Expedition is next!",
                )
            )
        else:
            out.append((2, f"Space race: {who} has {have} space projects."))
    return out


def space_project_names(done: list[bool | None]) -> list[str]:
    return [lbl for lbl, d in zip(SPACE_PROJECT_LABELS, done) if d]


def build_victory_proximity_query() -> str:
    """InGame: lightweight check for foreign victory threats. Safe for every turn."""
    return (
        _LUA_COMPAT
        + """
local me = Game.GetLocalPlayer()
local pDiplo = Players[me]:GetDiplomacy()
local relCount = {}
local relOwner = {}
local totalMajors = 0
for i = 0, 62 do
    local p = Players[i]
    if p and p:IsMajor() and p:IsAlive() then
        totalMajors = totalMajors + 1
        local majRel = p:GetReligion():GetReligionInMajorityOfCities()
        if majRel >= 0 then
            relCount[majRel] = (relCount[majRel] or 0) + 1
            if not relOwner[majRel] then
                local creator = -1
                for j = 0, 62 do
                    if Players[j] and Players[j]:IsAlive() and Players[j]:GetReligion():GetReligionTypeCreated() == majRel then creator = j end
                end
                if creator >= 0 and creator ~= me then
                    local rEntry = GameInfo.Religions[majRel]
                    local relName = rEntry and Locale.Lookup(rEntry.Name) or "Unknown"
                    if pDiplo:HasMet(creator) then
                        local cfg = PlayerConfigurations[creator]
                        relOwner[majRel] = Locale.Lookup(cfg:GetCivilizationShortDescription()) .. "|" .. relName
                    else
                        relOwner[majRel] = "Unknown civilization|" .. relName
                    end
                end
            end
        end
        if i ~= me and pDiplo:HasMet(i) then
            local okDvp, dvp = pcall(function() return p:GetStats():GetDiplomaticVictoryPoints() end)
            if okDvp and dvp and dvp >= 10 then
                local cfg = PlayerConfigurations[i]
                print("DIPLO_THREAT|" .. Locale.Lookup(cfg:GetCivilizationShortDescription()) .. "|" .. dvp)
            end

        end
        if i ~= me then
            local turnsCul = civmcpCall(-1, p:GetCulture(), "GetTurnsUntilVictory")
            if turnsCul > 0 then
                local cultName = "Unknown civilization"
                if pDiplo:HasMet(i) then
                    cultName = Locale.Lookup(PlayerConfigurations[i]:GetCivilizationShortDescription()):gsub("|", "/")
                end
                print("CULT_THREAT|" .. cultName .. "|" .. turnsCul)
            end
        end
    end
end
for relId, count in pairs(relCount) do
    if relOwner[relId] then
        print("REL_THREAT|" .. relOwner[relId] .. "|" .. count .. "|" .. totalMajors)
    end
end
"""
        + _LUA_VICTORY_ENABLED
        + """
print("{SENTINEL}")
"""
    ).replace("{SENTINEL}", SENTINEL)


def build_victory_progress_query() -> str:
    """Build a Lua query for victory progress of all players (InGame context).

    Outputs lines:
      PLAYER|pid|name|score|sciVP|sciNeeded|diploVP|tourism|milStr|techs|civics|relCities|staycationers|hasReligion
      CULTURE|civName|ourTourists|theirStaycationers|dominant
      CAPITAL|civName|holdsOwn
      RELMAJ|civName|religionName
    """
    return f"""
{_LUA_COMPAT}
local me = Game.GetLocalPlayer()
local pDiplo = Players[me]:GetDiplomacy()
local pCul = Players[me]:GetCulture()
{_LUA_SPACE_PROJECTS}

local dPop, dMil, dFood, dGold, dLand, dProd = {{}}, {{}}, {{}}, {{}}, {{}}, {{}}
for i = 0, 62 do
    local p = Players[i]
    if p and p:IsMajor() and p:IsAlive() then
        local met = pDiplo:HasMet(i) or i == me
        if met then
            local cfg = PlayerConfigurations[i]
            local name = Locale.Lookup(cfg:GetCivilizationShortDescription())
            local st = p:GetStats()
            local sciVP = civmcpCall(0, st, "GetScienceVictoryPoints")
            local sciNeeded = civmcpCall(0, st, "GetScienceVictoryPointsTotalNeeded")
            local diploVP = civmcpCall(0, st, "GetDiplomaticVictoryPoints")
            local tourism = st:GetTourism()
            local milStr = st:GetMilitaryStrength()
            local techs = st:GetNumTechsResearched()
            local civics = st:GetNumCivicsCompleted()
            local relCities = st:GetNumCitiesFollowingReligion()
            local stay = p:GetCulture():GetStaycationers()
            local hasRel = p:GetReligion():GetReligionTypeCreated() >= 0
            local nCities = 0; for _ in p:GetCities():Members() do nCities = nCities + 1 end
            local pSci = p:GetTechs():GetScienceYield()
            local pCulYield = p:GetCulture():GetCultureYield()
            local pGold2 = p:GetTreasury():GetGoldYield() - p:GetTreasury():GetTotalMaintenance()
            -- Space race: count spaceports
            local spaceports = 0
            for _, city in p:GetCities():Members() do
                for _, d in city:GetDistricts():Members() do
                    local dInfo = GameInfo.Districts[d:GetType()]
                    if dInfo and dInfo.DistrictType == "DISTRICT_SPACEPORT" and d:IsComplete() then
                        spaceports = spaceports + 1
                    end
                end
            end
            print("PLAYER|" .. i .. "|" .. name .. "|" .. p:GetScore() .. "|" .. sciVP .. "|" .. sciNeeded .. "|" .. diploVP .. "|" .. tourism .. "|" .. milStr .. "|" .. techs .. "|" .. civics .. "|" .. relCities .. "|" .. stay .. "|" .. tostring(hasRel) .. "|" .. nCities .. "|" .. string.format("%.1f", pSci) .. "|" .. string.format("%.1f", pCulYield) .. "|" .. string.format("%.1f", pGold2))
            print("SPACE|" .. name .. "|" .. spaceports .. "|" .. sciVP .. "/" .. sciNeeded)
            local sFlags = spaceDone(p)
            print("SPACEDONE|" .. i .. "|" .. name .. "|" .. sFlags .. "|" .. sciVP .. "|" .. sciNeeded)
            if i == me then
                -- Space project chain detail (our player only)
                local spaceChain = {{}}
                if GameInfo.Projects["PROJECT_LAUNCH_MARS_HABITAT"] then
                    spaceChain = {{
                        {{"PROJECT_LAUNCH_EARTH_SATELLITE", "TECH_ROCKETRY"}},
                        {{"PROJECT_LAUNCH_MOON_LANDING", "TECH_SATELLITES"}},
                        {{"PROJECT_LAUNCH_MARS_HABITAT", "TECH_NUCLEAR_FUSION"}},
                        {{"PROJECT_LAUNCH_MARS_HYDROPONICS", "TECH_NUCLEAR_FUSION"}},
                        {{"PROJECT_LAUNCH_MARS_REACTOR", "TECH_NUCLEAR_FUSION"}},
                    }}
                else
                    spaceChain = {{
                        {{"PROJECT_LAUNCH_EARTH_SATELLITE", "TECH_ROCKETRY"}},
                        {{"PROJECT_LAUNCH_MOON_LANDING", "TECH_SATELLITES"}},
                        {{"PROJECT_LAUNCH_MARS_COLONY", "TECH_NUCLEAR_FUSION"}},
                        {{"PROJECT_LAUNCH_MARS_BASE", "TECH_NANOTECHNOLOGY"}},
                    }}
                end
                if GameInfo.Projects["PROJECT_LAUNCH_EXOPLANET_EXPEDITION"] then
                    table.insert(spaceChain, {{"PROJECT_LAUNCH_EXOPLANET_EXPEDITION", "TECH_SMART_MATERIALS"}})
                end
                local pTechs = p:GetTechs()
                local completedCount = 0
                for _, sp in ipairs(spaceChain) do
                    local projType, techType = sp[1], sp[2]
                    local projRow = GameInfo.Projects[projType]
                    if projRow then
                        local projName = Locale.Lookup(projRow.Name)
                        techType = projRow.PrereqTech or techType
                        local techRow = GameInfo.Technologies[techType]
                        local hasTech = techRow and pTechs:HasTech(techRow.Index) or false
                        local status = "locked"
                        local progPct, turnsLeft, cost, cityBuild = 0, 0, 0, ""
                        local building = false
                        for _, city in p:GetCities():Members() do
                            local bq = city:GetBuildQueue()
                            local okH, h = pcall(function() return bq:GetCurrentProductionTypeHash() end)
                            if okH and h and h == projRow.Hash then
                                status = "building"
                                building = true
                                pcall(function()
                                    turnsLeft = bq:GetTurnsLeft(projRow.Hash)
                                    cost = math.floor(bq:GetProductionCost(projRow.Hash))
                                    local prog = bq:GetProductionProgress(projRow.Hash)
                                    if cost > 0 then progPct = math.floor(prog * 100 / cost) end
                                end)
                                cityBuild = Locale.Lookup(city:GetName())
                                break
                            end
                        end
                        if not building then
                            local adv = 0
                            pcall(function() adv = st:GetNumProjectsAdvanced(projRow.Index) end)
                            if adv > 0 then
                                status = "completed"
                                completedCount = completedCount + 1
                            elseif hasTech then
                                -- Check if any city with a spaceport can actually build it
                                local canBuild = false
                                pcall(function()
                                    for _, city in p:GetCities():Members() do
                                        local bq = city:GetBuildQueue()
                                        local c = bq:GetProductionCost(projRow.Hash)
                                        if c and c > 0 then
                                            cost = math.floor(c)
                                            canBuild = true
                                            break
                                        end
                                    end
                                end)
                                status = canBuild and "ready" or "unlocked"
                            end
                        end
                        print("SPACEPROJ|" .. projType .. "|" .. projName .. "|" .. status .. "|" .. progPct .. "|" .. turnsLeft .. "|" .. cost .. "|" .. techType .. "|" .. tostring(hasTech) .. "|" .. cityBuild)
                    end
                end
            end
            if i ~= me then
                local ourTourists = pCul:GetTouristsFrom(i)
                local theirStay = p:GetCulture():GetStaycationers()
                local dominant = civmcpCall(false, pCul, "IsDominantOver", i)
                print("CULTURE|" .. name .. "|" .. ourTourists .. "|" .. theirStay .. "|" .. tostring(dominant))
            end
            local cap = p:GetCities():GetCapitalCity()
            local holdsOwn = cap and cap:IsOriginalCapital() or false
            print("CAPITAL|" .. name .. "|" .. tostring(holdsOwn))
            local majRel = p:GetReligion():GetReligionInMajorityOfCities()
            local relName = "none"
            if majRel >= 0 then
                local r = GameInfo.Religions[majRel]
                if r then relName = r.ReligionType end
            end
            print("RELMAJ|" .. name .. "|" .. relName)
            local createdRel = p:GetReligion():GetReligionTypeCreated()
            if createdRel >= 0 then
                local rEntry = GameInfo.Religions[createdRel]
                local fName = rEntry and Locale.Lookup(rEntry.Name) or "Unknown"
                print("RELFOUNDED|" .. name .. "|" .. fName)
            end
        end
        -- Demographics: collect for ALL alive majors (anonymized aggregates)
        local totalPop = 0
        local totalFood, totalProd = 0, 0
        local ownedPlots = 0
        for _, c in p:GetCities():Members() do
            totalPop = totalPop + c:GetPopulation()
            totalFood = totalFood + c:GetYield(0)
            totalProd = totalProd + c:GetYield(1)
            local ok, pp = pcall(function() return Map.GetCityPlots():GetPurchasedPlots(c) end)
            if ok and pp then ownedPlots = ownedPlots + #pp end
        end
        local milVal = p:GetStats():GetMilitaryStrength()
        local netGold = p:GetTreasury():GetGoldYield() - p:GetTreasury():GetTotalMaintenance()
        table.insert(dPop, {{v=totalPop, mine=(i==me)}})
        table.insert(dMil, {{v=milVal, mine=(i==me)}})
        table.insert(dFood, {{v=totalFood, mine=(i==me)}})
        table.insert(dGold, {{v=netGold, mine=(i==me)}})
        table.insert(dLand, {{v=ownedPlots, mine=(i==me)}})
        table.insert(dProd, {{v=totalProd, mine=(i==me)}})
    end
end
local function emitDemo(label, arr)
    table.sort(arr, function(a, b) return a.v > b.v end)
    local best, worst, total = arr[1].v, arr[#arr].v, 0
    local myRank, myVal = 0, 0
    for idx, e in ipairs(arr) do
        total = total + e.v
        if e.mine then myRank = idx; myVal = e.v end
    end
    local avg = total / #arr
    print("DEMO|" .. label .. "|" .. myRank .. "|" .. string.format("%.1f", myVal) .. "|" .. string.format("%.1f", best) .. "|" .. string.format("%.1f", avg) .. "|" .. string.format("%.1f", worst))
end
emitDemo("Population", dPop)
emitDemo("Soldiers", dMil)
emitDemo("CropYield", dFood)
emitDemo("GNP", dGold)
emitDemo("Land", dLand)
emitDemo("Goods", dProd)
local nMajors = 0
local nRels = 0
for i = 0, 62 do
    if Players[i] and Players[i]:IsMajor() and Players[i]:IsAlive() then
        nMajors = nMajors + 1
        if Players[i]:GetReligion():GetReligionTypeCreated() >= 0 then nRels = nRels + 1 end
    end
end
print("RELSLOTS|" .. nRels .. "|" .. (math.floor(nMajors / 2) + 1))
{_LUA_VICTORY_ENABLED}
print("{SENTINEL}")
"""


def parse_victory_progress_response(lines: list[str]) -> VictoryProgress:
    """Parse victory progress from Lua output."""
    players: list[VictoryPlayerProgress] = []
    our_tourists: dict[str, int] = {}
    their_stay: dict[str, int] = {}
    culture_dominant: dict[str, bool] = {}
    capitals: dict[str, bool] = {}
    rel_majority: dict[str, str] = {}
    rel_founded_names: dict[str, str] = {}
    religions_founded = 0
    religions_max = 0
    demographics: dict[str, DemographicEntry] = {}
    space_projects: list[SpaceProject] = []
    enabled_victories: set[str] = set()

    for line in lines:
        if line.startswith("PLAYER|"):
            p = line.split("|")
            if len(p) < 14:
                continue
            players.append(
                VictoryPlayerProgress(
                    player_id=int(p[1]),
                    name=p[2],
                    score=_int(p[3]),
                    science_vp=_num(p[4]),
                    science_vp_needed=_num(p[5]),
                    diplomatic_vp=_int(p[6]),
                    tourism=_int(p[7]),
                    military_strength=_int(p[8]),
                    techs_researched=_int(p[9]),
                    civics_completed=_int(p[10]),
                    religion_cities=_int(p[11]),
                    staycationers=_int(p[12]),
                    has_religion=p[13] == "true",
                    num_cities=_int(p[14]) if len(p) > 14 else 0,
                    science_yield=float(p[15]) if len(p) > 15 else 0.0,
                    culture_yield=float(p[16]) if len(p) > 16 else 0.0,
                    gold_yield=float(p[17]) if len(p) > 17 else 0.0,
                )
            )
        elif line.startswith("SPACEDONE|"):
            sd = parse_space_race([line])
            if sd:
                for pl in players:
                    if pl.player_id == sd[0]["player_id"]:
                        pl.space_done = sd[0]["done"]
                        break
        elif line.startswith("SPACE|"):
            p = line.split("|")
            if len(p) >= 4:
                sp_name = p[1]
                sp_ports = int(p[2])
                sp_prog = p[3]
                for pl in players:
                    if pl.name == sp_name:
                        pl.spaceports = sp_ports
                        pl.space_progress = sp_prog
                        break
        elif line.startswith("CULTURE|"):
            p = line.split("|")
            if len(p) >= 5:
                our_tourists[p[1]] = int(p[2])
                their_stay[p[1]] = int(p[3])
                culture_dominant[p[1]] = p[4] == "true"
        elif line.startswith("CAPITAL|"):
            p = line.split("|")
            if len(p) >= 3:
                capitals[p[1]] = p[2] == "true"
        elif line.startswith("RELMAJ|"):
            p = line.split("|")
            if len(p) >= 3:
                rel_majority[p[1]] = p[2]
        elif line.startswith("RELFOUNDED|"):
            p = line.split("|")
            if len(p) >= 3:
                rel_founded_names[p[1]] = p[2]
        elif line.startswith("RELSLOTS|"):
            p = line.split("|")
            if len(p) >= 3:
                religions_founded = int(p[1])
                religions_max = int(p[2])
        elif line.startswith("SPACEPROJ|"):
            p = line.split("|")
            if len(p) >= 9:
                space_projects.append(
                    SpaceProject(
                        project_type=p[1],
                        name=p[2],
                        status=p[3],
                        progress_pct=int(p[4]),
                        turns_remaining=int(p[5]),
                        cost=int(p[6]),
                        tech_prereq=p[7],
                        has_tech=p[8] == "true",
                        city_name=p[9] if len(p) > 9 else "",
                    )
                )
        elif line.startswith("DEMO|"):
            p = line.split("|")
            if len(p) >= 6:
                demographics[p[1]] = DemographicEntry(
                    rank=int(p[2]),
                    value=float(p[3]),
                    best=float(p[4]),
                    average=float(p[5]),
                    worst=float(p[6]) if len(p) > 6 else float(p[5]),
                )
        elif line.startswith("VENABLED|"):
            enabled_victories.add(line.split("|", 1)[1])

    return VictoryProgress(
        players=players,
        our_tourists_from=our_tourists,
        their_staycationers=their_stay,
        culture_dominant=culture_dominant,
        capitals_held=capitals,
        religion_majority=rel_majority,
        religion_founded_names=rel_founded_names,
        religions_founded=religions_founded,
        religions_max=religions_max,
        demographics=demographics,
        space_projects=space_projects,
        enabled_victories=enabled_victories,
    )


def build_original_capitals_query() -> str:
    """InGame: original capital of every major civ that was ever alive.

    Prints ORIGCAP|pid|civ|alive|isUs|met|cityName|x|y|ownerId|ownerName, then
    ORIGVIS|pid|revealed for each met rival whose capital was found (1 when its
    plot is revealed to us). A civ whose original capital is gone has an empty
    city name and -1 for x, y and the owner. City-states never appear: their
    capitals don't count for domination.
    """
    return (
        _LUA_COMPAT
        + """
local me = Game.GetLocalPlayer()
local pDiplo = Players[me]:GetDiplomacy()
local everAlive = {}
local listed = civmcpCall(nil, PlayerManager, "GetWasEverAliveMajors")
if listed ~= nil then
    for _, pl in ipairs(listed) do
        local okId, pid = pcall(function() return pl:GetID() end)
        if not okId then pid = pl end
        if type(pid) == "number" then everAlive[pid] = true end
    end
else
    for i = 0, 62 do
        if Players[i] and Players[i]:IsMajor() then everAlive[i] = true end
    end
end
-- Cities keep their original owner, so a captured capital is still found here.
local found = {}
for i = 0, 62 do
    local q = Players[i]
    local okCs, cs = pcall(function() return q:GetCities() end)
    if q ~= nil and okCs and cs ~= nil then
        for _, c in cs:Members() do
            if c:IsOriginalCapital() then
                local orig = c:GetOriginalOwner()
                if found[orig] == nil and Players[orig] ~= nil and Players[orig]:IsMajor() then
                    found[orig] = c
                end
            end
        end
    end
end
for pid = 0, 62 do
    if everAlive[pid] and Players[pid] ~= nil then
        local name = Locale.Lookup(PlayerConfigurations[pid]:GetCivilizationShortDescription()):gsub("|", "/")
        local alive = Players[pid]:IsAlive() and 1 or 0
        local isUs = (pid == me) and 1 or 0
        local met = (pid == me or pDiplo:HasMet(pid)) and 1 or 0
        local c = found[pid]
        if c ~= nil then
            local cname = Locale.Lookup(c:GetName()):gsub("|", "/")
            local owner = c:GetOwner()
            local oname = Locale.Lookup(PlayerConfigurations[owner]:GetCivilizationShortDescription()):gsub("|", "/")
            print("ORIGCAP|" .. pid .. "|" .. name .. "|" .. alive .. "|" .. isUs .. "|" .. met .. "|" .. cname .. "|" .. c:GetX() .. "|" .. c:GetY() .. "|" .. owner .. "|" .. oname)
        else
            print("ORIGCAP|" .. pid .. "|" .. name .. "|" .. alive .. "|" .. isUs .. "|" .. met .. "||-1|-1|-1|")
        end
        if c ~= nil and met == 1 and isUs == 0 then
            local revealed = 0
            pcall(function()
                if PlayersVisibility[me]:IsRevealed(c:GetX(), c:GetY()) then revealed = 1 end
            end)
            print("ORIGVIS|" .. pid .. "|" .. revealed)
        end
    end
end
print("{SENTINEL}")
"""
    ).replace("{SENTINEL}", SENTINEL)


def parse_original_capitals(lines: list[str]) -> list[OriginalCapital]:
    """Parse ORIGCAP| lines from build_original_capitals_query, in player-id order.

    An ORIGVIS| line marks a met rival's capital plot as hidden (0) or revealed (1).
    A civ without one counts as revealed.
    """
    out: list[OriginalCapital] = []
    plot_revealed = {
        p[1]: p[2] == "1"
        for p in (line.split("|") for line in lines if line.startswith("ORIGVIS|"))
        if len(p) >= 3
    }
    for line in lines:
        if not line.startswith("ORIGCAP|"):
            continue
        p = line.split("|")
        if len(p) < 11:
            log.warning("Short ORIGCAP line: %r", line)
            continue
        try:
            out.append(
                OriginalCapital(
                    player_id=int(p[1]),
                    civ_name=p[2],
                    alive=p[3] == "1",
                    is_us=p[4] == "1",
                    met=p[5] == "1",
                    city_name=p[6],
                    x=int(p[7]),
                    y=int(p[8]),
                    owner_id=int(p[9]),
                    owner_name=p[10],
                    revealed=plot_revealed.get(p[1], True),
                )
            )
        except ValueError:
            log.warning("Unparseable ORIGCAP line: %r", line)
    return out


def build_culture_totals_query() -> str:
    """InGame: visiting and domestic tourists and the culture countdown for every living major.

    Prints CULTURETOT|pid|name|visiting|domestic|turnsUntilVictory|isUs. Visiting is all
    tourists visiting that civ; the game wins culture with more than every other civ's
    domestic count. turnsUntilVictory is -1 when the game shows no countdown.
    """
    return (
        _LUA_COMPAT
        + """
local me = Game.GetLocalPlayer()
for i = 0, 62 do
    local p = Players[i]
    if p and p:IsMajor() and p:IsAlive() then
        local cu = p:GetCulture()
        local name = Locale.Lookup(PlayerConfigurations[i]:GetCivilizationShortDescription()):gsub("|", "/")
        local visiting = civmcpCall(0, cu, "GetTouristsTo")
        local domestic = civmcpCall(0, cu, "GetStaycationers")
        local turns = civmcpCall(-1, cu, "GetTurnsUntilVictory")
        print("CULTURETOT|" .. i .. "|" .. name .. "|" .. visiting .. "|" .. domestic .. "|" .. turns .. "|" .. (i == me and 1 or 0))
    end
end
print("{SENTINEL}")
"""
    ).replace("{SENTINEL}", SENTINEL)


def parse_culture_totals_response(lines: list[str]) -> list[CultureTotal]:
    """Parse CULTURETOT| lines; malformed lines are skipped."""
    rows: list[CultureTotal] = []
    for line in lines:
        if not line.startswith("CULTURETOT|"):
            continue
        p = line.split("|")
        if len(p) < 7:
            continue
        try:
            rows.append(
                CultureTotal(
                    player_id=_int(p[1]),
                    name=p[2],
                    visiting=_int(p[3]),
                    staycationers=_int(p[4]),
                    turns_until_victory=_int(p[5]),
                    is_us=p[6] == "1",
                )
            )
        except ValueError:
            log.warning("Unparseable CULTURETOT line: %r", line)
    return rows


def original_capital_holders(caps: list[OriginalCapital]) -> dict[str, bool]:
    """civ name -> the civ still owns its own original capital (found cities only)."""
    return {c.civ_name: c.owner_id == c.player_id for c in caps if c.city_name}
