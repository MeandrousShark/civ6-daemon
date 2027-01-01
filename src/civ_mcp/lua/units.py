"""Units domain — Lua builders and parsers."""

from __future__ import annotations

import math
from collections.abc import Iterable
from typing import NamedTuple

from civ_mcp.lua._helpers import (
    _LUA_RES_VISIBLE,
    _LUA_ROYAL_SOCIETY,
    SENTINEL,
    UNSUPPORTED_PREFIX,
    _bail,
    _bail_lua,
    _lua_get_unit,
    _lua_get_unit_gamecore,
    lua_ident,
    lua_int,
)
from civ_mcp.lua.models import (
    BuilderInfo,
    BuilderTask,
    CityCombatEstimate,
    CombatEstimate,
    CombatSim,
    PathingEstimate,
    UNWORKABLE_PRIORITIES,
    ThreatInfo,
    UnitInfo,
)


# Lua helpers shared by the units query, attack and estimate builders. They
# need a `me` local (the local player id) and avoid braces so they can sit in
# f-strings. Map.GetUnitsAt / Units.GetUnitsInPlotLayerID can list dead units
# (GetComponentID() is nil), so a unit counts only if it is a member of its
# owner's unit list on that tile.
_LUA_LIVE_UNIT = """
local function civmcpLiveUnit(other, tx, ty)
    local okId, cid = pcall(function() return other:GetComponentID() end)
    if okId and cid == nil then return nil end
    local owner = other:GetOwner()
    local okM, found = pcall(function()
        for _, m in Players[owner]:GetUnits():Members() do
            if m:GetX() == tx and m:GetY() == ty and m:GetComponentID() ~= nil then
                local same = true
                pcall(function() same = (m:GetID() == other:GetID()) end)
                if same then return m end
            end
        end
        return nil
    end)
    if not okM then return other end
    return found
end
-- Units of every player within radius r of (cx, cy), read from the owners' unit lists.
-- Map.GetUnitsAt leaves religious units out in InGame, so these lists are their only source.
local function civmcpUnitsNear(cx, cy, r)
    local out = {}
    for pid = 0, 63 do
        pcall(function()
            local p = Players[pid]
            if p:IsAlive() then
                for _, m in p:GetUnits():Members() do
                    local mx, my = m:GetX(), m:GetY()
                    if mx >= cx - r and mx <= cx + r and my >= cy - r and my <= cy + r then
                        out[#out + 1] = m
                    end
                end
            end
        end)
    end
    return out
end
local function civmcpIsReligious(m)
    local info = GameInfo.Units[m:GetType()]
    return info ~= nil and (info.ReligiousStrength or 0) > 0
end
-- Barbarians and civs we are at war with: the only owners military units may fight
local function civmcpAtWarWith(owner)
    if owner == 63 then return true end
    local ok, war = pcall(function() return Players[me]:GetDiplomacy():IsAtWarWith(owner) end)
    return ok and war == true
end
local function civmcpFindDefender(tx, ty)
    local fallback, fallbackName, ghosts = nil, "unknown", 0
    local list = Map.GetUnitsAt(tx, ty)
    if list then
        for other in list:Units() do
            if other:GetOwner() ~= me then
                local live = civmcpLiveUnit(other, tx, ty)
                if live == nil then
                    ghosts = ghosts + 1
                else
                    local eInfo = GameInfo.Units[live:GetType()]
                    local eName = eInfo and eInfo.UnitType or "UNKNOWN"
                    if (eInfo and eInfo.Combat or 0) > 0 then return live, eName, ghosts end
                    if fallback == nil then fallback, fallbackName = live, eName end
                end
            end
        end
    end
    -- Religious units are missing from GetUnitsAt. Only when nothing else is on the tile,
    -- a unit may take one whose owner it is at war with (condemn or capture).
    if fallback == nil then
        for _, other in ipairs(civmcpUnitsNear(tx, ty, 0)) do
            if other:GetOwner() ~= me and civmcpIsReligious(other) and civmcpAtWarWith(other:GetOwner()) then
                local live = civmcpLiveUnit(other, tx, ty)
                if live == nil then
                    ghosts = ghosts + 1
                elseif fallback == nil then
                    local eInfo = GameInfo.Units[live:GetType()]
                    fallback, fallbackName = live, eInfo and eInfo.UnitType or "UNKNOWN"
                end
            end
        end
    end
    return fallback, fallbackName, ghosts
end
-- Same (non-negative) religion on both units: no theological combat between them
local function civmcpSameReligion(a, b)
    local ok, same = pcall(function()
        local ra, rb = a:GetReligionType(), b:GetReligionType()
        return ra ~= nil and rb ~= nil and ra >= 0 and ra == rb
    end)
    return ok and same == true
end
-- Live religious unit of another player on a tile whose religion differs from att's: the target
-- of theological combat. War is not needed, so peace and war targets both count.
local function civmcpFindReligious(tx, ty, att)
    local ghosts = 0
    for _, other in ipairs(civmcpUnitsNear(tx, ty, 0)) do
        if other:GetOwner() ~= me then
            local live = civmcpLiveUnit(other, tx, ty)
            if live == nil then
                ghosts = ghosts + 1
            else
                local eInfo = GameInfo.Units[live:GetType()]
                if eInfo and (eInfo.ReligiousStrength or 0) > 0 and not civmcpSameReligion(att, live) then
                    return live, eInfo.UnitType, ghosts
                end
            end
        end
    end
    return nil, "unknown", ghosts
end
"""

_LUA_COMBAT_SIM = """
local sim = ""
pcall(function()
    local attId, defId = unit:GetComponentID(), enemy:GetComponentID()
    if attId == nil or defId == nil then return end
    if CombatManager == nil or CombatManager.SimulateAttackVersus == nil then return end
    local r = CombatManager.SimulateAttackVersus(attId, defId)
    if r == nil then return end
    local A, D = r[CombatResultParameters.ATTACKER], r[CombatResultParameters.DEFENDER]
    if A == nil or D == nil then return end
    local aCS, dCS = A[CombatResultParameters.COMBAT_STRENGTH], D[CombatResultParameters.COMBAT_STRENGTH]
    local dmgD, dmgA = D[CombatResultParameters.DAMAGE_TO], A[CombatResultParameters.DAMAGE_TO]
    if aCS and dCS and dmgD and dmgA then sim = aCS .. "," .. dCS .. "," .. dmgD .. "," .. dmgA end
end)
"""

# The unit's live attack range (promotions like Forward Observers raise it);
# the GameInfo base Range is only the fallback.
_LUA_LIVE_RANGE = """
local function civmcpRange(u, info)
    local ok, r = pcall(function() return u:GetRange() end)
    if ok and type(r) == "number" and r > 0 then return r end
    return info and info.Range or 1
end
"""


def build_units_query() -> str:
    """InGame context: lists all units with upgrade and builder improvement info."""
    return (
        """
local id = Game.GetLocalPlayer()
local me = id
{LIVE_UNIT}
{LIVE_RANGE}
-- Enemy city center (empty or garrisoned) as an attack target, "" if none
local function civmcpCityTarget(tx, ty)
    local ok, res = pcall(function()
        local plot = Map.GetPlot(tx, ty)
        if not plot or not plot:IsCity() then return "" end
        local owner = plot:GetOwner()
        if owner < 0 or owner == id then return "" end
        if owner ~= 63 and not Players[id]:GetDiplomacy():IsAtWarWith(owner) then return "" end
        local hp = "?"
        for _, c in Players[owner]:GetCities():Members() do
            if c:GetX() == tx and c:GetY() == ty then
                local ccIdx = GameInfo.Districts["DISTRICT_CITY_CENTER"].Index
                for _, d in c:GetDistricts():Members() do
                    if d:GetType() == ccIdx then
                        hp = d:GetMaxDamage(DefenseTypes.DISTRICT_GARRISON) - d:GetDamage(DefenseTypes.DISTRICT_GARRISON)
                        break
                    end
                end
            end
        end
        return "CITY_CENTER@" .. tx .. "," .. ty .. "(" .. hp .. "hp)"
    end)
    if ok then return res end
    return ""
end
for i, u in Players[id]:GetUnits():Members() do
    local x, y = u:GetX(), u:GetY()
    if x ~= -9999 then
        local uid = u:GetID()
        local entry = GameInfo.Units[u:GetType()]
        local ut = entry and entry.UnitType or "UNKNOWN"
        local nm = Locale.Lookup(u:GetName())
        local cs = entry and entry.Combat or 0
        local rs = entry and entry.RangedCombat or 0
        local charges = u:GetBuildCharges() or 0
        local gp = u:GetGreatPerson()
        if gp then
            local ok_gp, gp_charges = pcall(function() return gp:GetActionCharges() end)
            if ok_gp and gp_charges and gp_charges > 0 then charges = gp_charges end
            if charges == 0 then
                -- Cultural GPs (Writers/Artists/Musicians) return 0 from
                -- GetActionCharges(). Fall back to the individual definition.
                pcall(function()
                    local indIdx = gp:GetIndividual()
                    for ind in GameInfo.GreatPersonIndividuals() do
                        if ind.Index == indIdx then
                            charges = ind.ActionCharges or 0
                            break
                        end
                    end
                end)
            end
        end
        if charges == 0 then
            local ok_sp, sp = pcall(function() return u:GetSpreadCharges() end)
            if ok_sp and sp and sp > 0 then charges = sp end
        end
        local relName = ""
        local ok_r, rIdx = pcall(function() return u:GetReligionType() end)
        if ok_r and rIdx and rIdx >= 0 then
            for row in GameInfo.Religions() do
                if row.Index == rIdx then relName = row.ReligionType; break end
            end
        end
        -- Scan for attackable enemies if unit has moves. Siege units carry their
        -- ranged strength in Bombard (RangedCombat is 0), so count it as ranged.
        local targets = ""
        local bm = entry and entry.Bombard or 0
        local isRangedUnit = rs > 0 or bm > 0
        if u:GetMovesRemaining() > 0 and (cs > 0 or isRangedUnit) then
            local rng = isRangedUnit and civmcpRange(u, entry) or 1
            local tgtList = {}
            local vis = PlayersVisibility[id]
            -- Engine agrees we can actually fire at (tx,ty); melee (d==1) needs no LOS.
            -- Air units strike with AIR_ATTACK (as the attack tool does), and a
            -- refused engine check counts as "can't hit" rather than failing the scan.
            local isAirU = entry ~= nil and entry.Domain == "DOMAIN_AIR"
            local function canHit(tx, ty, d)
                if not (isRangedUnit and d > 1) then return true end
                local lp = {}
                lp[UnitOperationTypes.PARAM_X] = tx
                lp[UnitOperationTypes.PARAM_Y] = ty
                local op = isAirU and UnitOperationTypes.AIR_ATTACK or UnitOperationTypes.RANGE_ATTACK
                local okC, res = pcall(UnitManager.CanStartOperation, u, op, nil, lp)
                return okC and res or false
            end
            -- Rival religious units at war, within reach (GetUnitsAt leaves them out)
            local warReligious = {}
            for _, other in ipairs(civmcpUnitsNear(x, y, rng)) do
                if other:GetOwner() ~= id and civmcpIsReligious(other) and civmcpAtWarWith(other:GetOwner()) then
                    warReligious[#warReligious + 1] = other
                end
            end
            for dy = -rng, rng do
                for dx = -rng, rng do
                    local tx, ty = x + dx, y + dy
                    local d = Map.GetPlotDistance(x, y, tx, ty)
                    if d >= 1 and d <= rng then
                        local sawHostile, sawOther, religiousHere = false, false, false
                        local plotUnits = Map.GetUnitsAt(tx, ty)
                        if plotUnits then
                            for other in plotUnits:Units() do
                                local otherOwner = other:GetOwner()
                                if otherOwner ~= id then
                                    local live = civmcpLiveUnit(other, tx, ty)
                                    if live ~= nil then sawOther = true end
                                    if live ~= nil and (otherOwner == 63 or Players[id]:GetDiplomacy():IsAtWarWith(otherOwner)) then
                                        sawHostile = true
                                        local losOK = canHit(tx, ty, d)
                                        -- Only tiles we can see now (fog can list units that moved on)
                                        if losOK and vis:IsVisible(tx, ty) then
                                            local eInfo = GameInfo.Units[live:GetType()]
                                            local eName = eInfo and eInfo.UnitType or "UNKNOWN"
                                            local eHP = live:GetMaxDamage() - live:GetDamage()
                                            table.insert(tgtList, eName .. "@" .. tx .. "," .. ty .. "(" .. eHP .. "hp)")
                                        end
                                    end
                                end
                            end
                        end
                        -- Like civmcpFindDefender: a religious unit counts only when nothing else is on the tile
                        if not sawOther then
                            for _, other in ipairs(warReligious) do
                                if other:GetX() == tx and other:GetY() == ty then
                                    local live = civmcpLiveUnit(other, tx, ty)
                                    if live ~= nil then
                                        religiousHere = true
                                        if canHit(tx, ty, d) and vis:IsVisible(tx, ty) then
                                            local eInfo = GameInfo.Units[live:GetType()]
                                            local eName = eInfo and eInfo.UnitType or "UNKNOWN"
                                            local eHP = live:GetMaxDamage() - live:GetDamage()
                                            table.insert(tgtList, eName .. "@" .. tx .. "," .. ty .. "(" .. eHP .. "hp)")
                                        end
                                        break
                                    end
                                end
                            end
                        end
                        if not sawHostile and not religiousHere and vis:IsVisible(tx, ty) then
                            local ct = civmcpCityTarget(tx, ty)
                            if ct ~= "" and canHit(tx, ty, d) then table.insert(tgtList, ct) end
                        end
                    end
                end
            end
            if #tgtList > 0 then targets = table.concat(tgtList, ";") end
        end
        -- Religious units (Apostle) can attack rival religious units within reach
        if targets == "" and u:GetMovesRemaining() > 0 and entry and (entry.ReligiousStrength or 0) > 0 then
            local rList = {}
            local vis = PlayersVisibility[id]
            local near = civmcpUnitsNear(x, y, 2)
            for dy = -2, 2 do
                for dx = -2, 2 do
                    local tx, ty = x + dx, y + dy
                    local d = Map.GetPlotDistance(x, y, tx, ty)
                    if d >= 1 and d <= 2 and vis:IsVisible(tx, ty) then
                        for _, other in ipairs(near) do
                            local otherOwner = other:GetOwner()
                            if otherOwner ~= id and other:GetX() == tx and other:GetY() == ty then
                                local live = civmcpLiveUnit(other, tx, ty)
                                local eInfo = live and GameInfo.Units[live:GetType()]
                                if eInfo and (eInfo.ReligiousStrength or 0) > 0 and not civmcpSameReligion(u, live) then
                                    local rp = {}
                                    rp[UnitOperationTypes.PARAM_X] = tx
                                    rp[UnitOperationTypes.PARAM_Y] = ty
                                    rp[UnitOperationTypes.PARAM_MODIFIERS] = UnitOperationMoveModifiers.ATTACK
                                    local okC, canC = pcall(function() return UnitManager.CanStartOperation(u, UnitOperationTypes.MOVE_TO, nil, rp) end)
                                    if okC and canC then
                                        table.insert(rList, eInfo.UnitType .. "@" .. tx .. "," .. ty .. "(" .. (live:GetMaxDamage() - live:GetDamage()) .. "hp)")
                                    end
                                end
                            end
                        end
                    end
                end
            end
            if #rList > 0 then targets = table.concat(rList, ";") end
        end
        -- NOTE: promotion detection is intentionally omitted here.
        -- GetExperiencePoints() >= GetExperienceForNextLevel() stays true after
        -- SetPromotion() (level and XP are not consumed), so any mid-turn check
        -- fires one turn early AND causes double-promotions when end_turn's
        -- authoritative GameCore CanPromote check also fires.
        -- All promotion handling is routed through the end_turn blocker (which
        -- uses CanPromote in GameCore — the only correct check).
        local promo = "0"
        -- Upgrade info (InGame only: CanStartCommand)
        local canUp, upName, upCost = "0", "", "0"
        local ok1, _ = pcall(function()
            if UnitManager.CanStartCommand(u, UnitCommandTypes.UPGRADE, nil, true) then
                canUp = "1"
                local c2 = u:GetUpgradeCost()
                if c2 then upCost = tostring(c2) end
                if entry and entry.UpgradeUnitCollection then
                    for _, row in ipairs(entry.UpgradeUnitCollection) do
                        if row.UpgradeUnit then upName = row.UpgradeUnit end
                        break
                    end
                end
            end
        end)
        -- Builder improvement advisor (InGame only: CanStartOperation)
        local validImps = ""
        if ut == "UNIT_BUILDER" and u:GetMovesRemaining() > 0 then
            local plot = Map.GetPlot(x, y)
            if plot and plot:GetOwner() == id then
                local impList = {}
                for imp in GameInfo.Improvements() do
                    if imp.Buildable and not imp.TraitType then
                        local bParams = {}
                        bParams[UnitOperationTypes.PARAM_X] = x
                        bParams[UnitOperationTypes.PARAM_Y] = y
                        bParams[UnitOperationTypes.PARAM_IMPROVEMENT_TYPE] = imp.Hash
                        local ok2, _ = pcall(function()
                            if UnitManager.CanStartOperation(u, UnitOperationTypes.BUILD_IMPROVEMENT, nil, bParams) then
                                table.insert(impList, imp.ImprovementType)
                            end
                        end)
                    end
                end
                if #impList > 0 then validImps = table.concat(impList, ";") end
            end
        end
        -- Military Engineer advisor (BUILD_ROUTE + fort/airstrip)
        if ut == "UNIT_MILITARY_ENGINEER" and u:GetMovesRemaining() > 0 then
            local meList = {}
            pcall(function()
                local opRow = GameInfo.UnitOperations["UNITOPERATION_BUILD_ROUTE"]
                if opRow then
                    local rp = {}
                    rp[UnitOperationTypes.PARAM_X] = x
                    rp[UnitOperationTypes.PARAM_Y] = y
                    if UnitManager.CanStartOperation(u, opRow.Hash, nil, rp) then
                        table.insert(meList, "BUILD_ROUTE")
                    end
                end
            end)
            local plot = Map.GetPlot(x, y)
            if plot and plot:GetOwner() == id then
                for imp in GameInfo.Improvements() do
                    if imp.Buildable and not imp.TraitType then
                        pcall(function()
                            local bp = {}
                            bp[UnitOperationTypes.PARAM_X] = x
                            bp[UnitOperationTypes.PARAM_Y] = y
                            bp[UnitOperationTypes.PARAM_IMPROVEMENT_TYPE] = imp.Hash
                            if UnitManager.CanStartOperation(u, UnitOperationTypes.BUILD_IMPROVEMENT, nil, bp) then
                                table.insert(meList, imp.ImprovementType)
                            end
                        end)
                    end
                end
            end
            if #meList > 0 then validImps = table.concat(meList, ";") end
        end
        -- Corps/army formation (as in the form_corps readback); "" for a single unit
        local formation = ""
        pcall(function()
            local f = u:GetMilitaryFormation()
            if MilitaryFormationTypes and f == MilitaryFormationTypes.CORPS_FORMATION then formation = "Corps"
            elseif MilitaryFormationTypes and f == MilitaryFormationTypes.ARMY_FORMATION then formation = "Army" end
        end)
        print(uid .. "|" .. (uid % 65536) .. "|" .. nm .. "|" .. ut .. "|" .. x .. "," .. y .. "|" .. u:GetMovesRemaining() .. "/" .. u:GetMaxMoves() .. "|" .. (u:GetMaxDamage() - u:GetDamage()) .. "/" .. u:GetMaxDamage() .. "|" .. cs .. "|" .. rs .. "|" .. charges .. "|" .. targets .. "|" .. promo .. "|" .. canUp .. "|" .. upName .. "|" .. upCost .. "|" .. validImps .. "|" .. relName .. "|" .. formation)
    end
end
print("{SENTINEL}")
""".replace("{LIVE_UNIT}", _LUA_LIVE_UNIT)
        .replace("{LIVE_RANGE}", _LUA_LIVE_RANGE)
        .replace("{SENTINEL}", SENTINEL)
    )


def build_move_unit(
    unit_index: int,
    target_x: int,
    target_y: int,
    allow_embark: bool = False,
    leave_city_empty: bool = False,
) -> str:
    allow_embark_lua = "true" if allow_embark else "false"
    leave_lua = "true" if leave_city_empty else "false"
    return f"""
{_lua_get_unit(unit_index)}
{_LUA_LIVE_UNIT}
if unit:GetMovesRemaining() <= 0 then
    {_bail("ERR:NO_MOVES|Unit has no movement points remaining this turn. Use skip or wait until next turn.")}
end
if not UnitManager.CanStartOperation(unit, UnitOperationTypes.MOVE_TO, nil, true) then
    {_bail("ERR:CANNOT_MOVE|Unit cannot move (invalid state)")}
end
-- Pre-check: stacking conflict at target tile
-- One unit per formation class per tile (land combat, support, civilian...)
-- Religious units sit in their own layer: they clash only with other religious units
local function isReligious(info)
    return info ~= nil and (info.UnitType == "UNIT_GURU"
        or (info.ReligiousStrength or 0) > 0
        or (info.SpreadCharges or 0) > 0
        or (info.ReligiousHealCharges or 0) > 0)
end
local unitInfo = GameInfo.Units[unit:GetType()]
local myClass = unitInfo and unitInfo.FormationClass
local myReligious = isReligious(unitInfo)
-- A land military unit ordered onto water embarks: it loses its land defense (allow_embark=True overrides)
local landMilitary = unitInfo ~= nil and unitInfo.Domain == "DOMAIN_LAND" and ((unitInfo.Combat or 0) > 0 or (unitInfo.RangedCombat or 0) > 0)
if landMilitary and not {allow_embark_lua} then
    local wPlot = Map.GetPlot({target_x}, {target_y})
    local onWater, isLake = false, false
    if wPlot then
        pcall(function() onWater = wPlot:IsWater() end)
        pcall(function() isLake = wPlot:IsLake() end)
    end
    if onWater then
        {_bail_lua(f'"ERR:EMBARK_REFUSED|" .. unitInfo.UnitType .. " cannot move onto ({target_x},{target_y}): that tile is water (" .. (isLake and "lake" or "ocean") .. "), so the unit would embark and lose its land defense. Pass allow_embark=True to move there anyway."')}
    end
    -- A land destination can still route over water: the unit embarks mid-path. An unreadable path lets the move through.
    local crossX, crossY = nil, nil
    pcall(function()
        local uPlot = Map.GetPlot(unit:GetX(), unit:GetY())
        if uPlot == nil or uPlot:IsWater() then return end
        local tPlot = Map.GetPlot({target_x}, {target_y})
        if tPlot == nil then return end
        local wPath = UnitManager.GetMoveToPath(unit, tPlot:GetIndex())
        if wPath == nil or #wPath == 0 then return end
        local wLast = Map.GetPlotByIndex(wPath[#wPath])
        if wLast == nil or wLast:GetX() ~= {target_x} or wLast:GetY() ~= {target_y} then return end
        for _, pIdx in ipairs(wPath) do
            local pp = Map.GetPlotByIndex(pIdx)
            if pp ~= nil and pp:IsWater() then
                crossX, crossY = pp:GetX(), pp:GetY()
                return
            end
        end
    end)
    if crossX ~= nil then
        {_bail_lua(f'"ERR:EMBARK_REFUSED|" .. unitInfo.UnitType .. " path to ({target_x},{target_y}) crosses water at (" .. crossX .. "," .. crossY .. ") and would embark. Pass allow_embark=True, or move to a land waypoint first."')}
    end
end
local tgtOnTile = {{}}
local tgtUnits = Map.GetUnitsAt({target_x}, {target_y})
if tgtUnits then
    for other in tgtUnits:Units() do tgtOnTile[#tgtOnTile + 1] = other end
end
-- Religious units are missing from GetUnitsAt. A religious mover needs all of them (own ones for
-- stacking, rival ones for theological combat); other movers need rival ones only at war (condemn).
for _, other in ipairs(civmcpUnitsNear({target_x}, {target_y}, 0)) do
    if other:GetOwner() == me then
        if myReligious then tgtOnTile[#tgtOnTile + 1] = other end
    elseif myReligious or (civmcpIsReligious(other) and civmcpAtWarWith(other:GetOwner())) then
        tgtOnTile[#tgtOnTile + 1] = other
    end
end
if myClass then
    for _, other in ipairs(tgtOnTile) do
        if other:GetOwner() == me then
            local otherInfo = GameInfo.Units[other:GetType()]
            local otherReligious = isReligious(otherInfo)
            local clash
            if myReligious or otherReligious then
                clash = myReligious and otherReligious
            else
                clash = otherInfo and otherInfo.FormationClass == myClass
            end
            if clash then
                local otherName = otherInfo and otherInfo.UnitType or "unit"
                {_bail_lua(f'"ERR:STACKING_CONFLICT|Friendly " .. otherName .. " already on ({target_x},{target_y}). Cannot stack same formation class."')}
            end
        end
    end
end
-- Religious units never enter a foreign city center: they spread from an adjacent tile or from inside its borders
if myReligious then
    local cPlot = Map.GetPlot({target_x}, {target_y})
    local cOwner = -1
    pcall(function() if cPlot:IsCity() then cOwner = cPlot:GetOwner() end end)
    if cOwner >= 0 and cOwner ~= me then
        {_bail(f"ERR:FOREIGN_CITY_CENTER|Religious unit cannot move onto the city center at ({target_x},{target_y}), a foreign city. Religious units spread from an adjacent tile or inside its borders instead.")}
    end
end
-- An enemy district with hit points on the tile is a combat target: moving there attacks it
local defended = nil
pcall(function()
    local dPlot = Map.GetPlot({target_x}, {target_y})
    local dOwner = dPlot:GetOwner()
    if dOwner < 0 or dOwner == me then return end
    if dOwner ~= 63 and not Players[me]:GetDiplomacy():IsAtWarWith(dOwner) then return end
    local dt = dPlot:GetDistrictType()
    local d = dt >= 0 and CityManager.GetDistrictAt(dPlot) or nil
    if d == nil then return end
    local row = GameInfo.Districts[dt]
    local isCityCenter = row ~= nil and row.DistrictType == "DISTRICT_CITY_CENTER"
    local hostileHere = false
    for _, other in ipairs(tgtOnTile) do
        if other:GetOwner() ~= me and civmcpAtWarWith(other:GetOwner()) then hostileHere = true end
    end
    -- Moving into an empty enemy city center captures it; only an occupied one is a fight
    if isCityCenter and not hostileHere then return end
    local gMax = d:GetMaxDamage(DefenseTypes.DISTRICT_GARRISON) or 0
    local gHP = gMax - (d:GetDamage(DefenseTypes.DISTRICT_GARRISON) or 0)
    if gMax <= 0 or gHP <= 0 then return end
    local wMax = d:GetMaxDamage(DefenseTypes.DISTRICT_OUTER) or 0
    local wHP = wMax - (d:GetDamage(DefenseTypes.DISTRICT_OUTER) or 0)
    defended = {{name = row and row.DistrictType or "district", gHP = gHP, gMax = gMax, wHP = wHP, wMax = wMax}}
end)
if defended then
    {_bail_lua(f'"ERR:DEFENDED_DISTRICT|Target tile has enemy " .. defended.name .. " (garrison " .. defended.gHP .. "/" .. defended.gMax .. ", walls " .. defended.wHP .. "/" .. defended.wMax .. ") at ({target_x},{target_y}). Moving there is a melee attack on the district, not a move. To strike it, call unit_action with action attack at target_x={target_x}, target_y={target_y}."')}
end
-- A city's last land military unit may not leave while a hostile unit is within 2 tiles.
-- Any failed read lets the move through; leave_city_empty=True skips the check.
local function civmcpLandMilitary(m)
    local mi = GameInfo.Units[m:GetType()]
    return mi ~= nil and mi.Domain == "DOMAIN_LAND" and mi.FormationClass ~= "FORMATION_CLASS_CIVILIAN"
        and ((mi.Combat or 0) > 0 or (mi.RangedCombat or 0) > 0) and not civmcpIsReligious(m)
end
local guardMsg = nil
if not {leave_lua} then
    pcall(function()
        local ux, uy = unit:GetX(), unit:GetY()
        if not civmcpLandMilitary(unit) then return end
        -- An attack from the city is not a departure.
        local attacking = false
        pcall(function()
            for _, o in ipairs(Units.GetUnitsInPlot(Map.GetPlot({target_x}, {target_y}))) do
                if o:GetOwner() ~= me and civmcpAtWarWith(o:GetOwner()) then attacking = true end
            end
        end)
        if attacking then return end
        local myCity = nil
        for _, c in Players[me]:GetCities():Members() do
            if c:GetX() == ux and c:GetY() == uy then myCity = c end
        end
        if myCity == nil then return end
        local garrison = 0
        for _, m in Players[me]:GetUnits():Members() do
            if m:GetX() == ux and m:GetY() == uy and m:GetID() ~= unit:GetID()
                and civmcpLandMilitary(m) and civmcpLiveUnit(m, ux, uy) ~= nil then
                garrison = garrison + 1
            end
        end
        if garrison > 0 then return end
        local vis = PlayersVisibility[me]
        local nearD, nearU = 99, nil
        for _, other in ipairs(civmcpUnitsNear(ux, uy, 2)) do
            local d = Map.GetPlotDistance(ux, uy, other:GetX(), other:GetY())
            if other:GetOwner() ~= me and d <= 2 and d < nearD and civmcpAtWarWith(other:GetOwner()) then
                local seen = false
                pcall(function() seen = vis:IsVisible(other:GetX(), other:GetY()) == true end)
                if seen then nearD, nearU = d, other end
            end
        end
        if nearU == nil then return end
        local ui = GameInfo.Units[unit:GetType()]
        local ni = GameInfo.Units[nearU:GetType()]
        local cityName = (Locale.Lookup(myCity:GetName()):gsub("|", "/"))
        guardMsg = "ERR:CITY_LEFT_EMPTY|Moving " .. (ui and ui.UnitType or "unit") .. " leaves " .. cityName
            .. " with no garrison while " .. (ni and ni.UnitType or "unit") .. " is " .. nearD
            .. (nearD == 1 and " tile" or " tiles") .. " away. Units cannot stack in a city: swap in the same turn (this move with leave_city_empty=true, then the replacement in before end_turn)."
    end)
end
if guardMsg then
    {_bail_lua("guardMsg")}
end
local fromX, fromY = unit:GetX(), unit:GetY()
local params = {{}}
params[UnitOperationTypes.PARAM_X] = {target_x}
params[UnitOperationTypes.PARAM_Y] = {target_y}
-- Add ATTACK modifier if hostile unit on target tile (needed for civilian capture)
-- Only units of civs we are at war with (and barbarians) make the move a capture or attack;
-- a unit of an ally or a peaceful civ is just a stack-mate
local hasHostile = false
for _, other in ipairs(tgtOnTile) do
    if other:GetOwner() ~= me and civmcpAtWarWith(other:GetOwner()) then hasHostile = true end
end
if hasHostile then
    params[UnitOperationTypes.PARAM_MODIFIERS] = UnitOperationMoveModifiers.ATTACK
else
    -- Unreachable tiles (mountains, closed borders) still zero the unit's moves when MOVE_TO is sent
    local tgtPlot = Map.GetPlot({target_x}, {target_y})
    local mvPath = tgtPlot and UnitManager.GetMoveToPath(unit, tgtPlot:GetIndex()) or nil
    local lastPlot = (mvPath and #mvPath > 0) and Map.GetPlotByIndex(mvPath[#mvPath]) or nil
    if lastPlot == nil or lastPlot:GetX() ~= {target_x} or lastPlot:GetY() ~= {target_y} then
        {_bail(f"ERR:BLOCKED|No path to ({target_x},{target_y}) this turn. No order was given.")}
    end
end
UnitManager.RequestOperation(unit, UnitOperationTypes.MOVE_TO, params)
local tag = hasHostile and "OK:CAPTURE_MOVE|" or "OK:MOVING_TO|"
print(tag .. {target_x} .. "," .. {target_y} .. "|from:" .. fromX .. "," .. fromY)
print("{SENTINEL}")
"""


def build_move_exposure_query(unit_index: int) -> str:
    """InGame, read only: what visible enemy military stands near the unit after a move.

    Prints ``EXPOSURE|military 0/1|moves left|enemy unit type|x|y|distance|city|city distance``.
    The enemy unit is the nearest visible one within 2 tiles (99 and "-" when none); the city is
    the nearest enemy city center within 3 tiles ("-" and 99 when none). parse_move_exposure
    turns it into the warning.
    """
    return f"""
{_lua_get_unit(unit_index)}
{_LUA_LIVE_UNIT}
local ux, uy = unit:GetX(), unit:GetY()
local uInfo = GameInfo.Units[unit:GetType()]
local isMil = uInfo ~= nil and ((uInfo.Combat or 0) > 0 or (uInfo.RangedCombat or 0) > 0) and not civmcpIsReligious(unit)
local vis = PlayersVisibility[me]
local nearD, nearName, nx, ny = 99, "-", 0, 0
for _, other in ipairs(civmcpUnitsNear(ux, uy, 2)) do
    local oi = GameInfo.Units[other:GetType()]
    local oOwner = other:GetOwner()
    if oOwner ~= me and oi and ((oi.Combat or 0) > 0 or (oi.RangedCombat or 0) > 0) and not civmcpIsReligious(other) and civmcpAtWarWith(oOwner) then
        local ox, oy = other:GetX(), other:GetY()
        local seen = true
        if vis then pcall(function() seen = vis:IsVisible(ox, oy) end) end
        if seen then
            local d = Map.GetPlotDistance(ux, uy, ox, oy)
            if d < nearD then nearD, nearName, nx, ny = d, oi.UnitType, ox, oy end
        end
    end
end
local cityD, cityName = 99, "-"
for pid = 0, 63 do
    pcall(function()
        local p = Players[pid]
        if pid ~= me and p and p:IsAlive() and civmcpAtWarWith(pid) then
            for _, c in p:GetCities():Members() do
                local d = Map.GetPlotDistance(ux, uy, c:GetX(), c:GetY())
                if d < cityD then cityD, cityName = d, (Locale.Lookup(c:GetName()):gsub("|", "/")) end
            end
        end
    end)
end
print("EXPOSURE|" .. (isMil and 1 or 0) .. "|" .. unit:GetMovesRemaining() .. "|" .. nearName .. "|" .. nx .. "|" .. ny .. "|" .. nearD .. "|" .. cityName .. "|" .. cityD)
print("{SENTINEL}")
"""


def parse_move_exposure(lines: list[str]) -> str | None:
    """The EXPOSED warning for a move that ended near enemy military, or None.

    Warns when the nearest visible enemy military unit is within 2 tiles and the moved unit is
    civilian, support or religious, or military with no moves left.
    """
    for line in lines:
        if not line.startswith("EXPOSURE|"):
            continue
        parts = line.split("|")
        if len(parts) != 9:
            return None
        try:
            military = parts[1] == "1"
            moves = float(parts[2])
            enemy, ex, ey = parts[3], int(parts[4]), int(parts[5])
            enemy_dist = int(parts[6])
            city, city_dist = parts[7], int(parts[8])
        except ValueError:
            return None
        if enemy_dist > 2 or (military and moves > 0):
            return None
        tiles = "tile" if enemy_dist == 1 else "tiles"
        msg = f"EXPOSED: nearest enemy {enemy} at ({ex},{ey}), {enemy_dist} {tiles}"
        if city != "-" and city_dist <= 3:
            msg += f"; enemy city {city} at {city_dist} tiles"
        return msg
    return None


def build_pillage_unit(unit_index: int) -> str:
    """InGame: order the unit to pillage the improvement or district on its own tile.

    Prints ``OK:PILLAGE_SENT|unit|target|x|y|hp|max hp|moves|gold|faith|science|imp pillaged|district pillaged``
    with the readings from before the order (parse_pillage_sent). The pillage is checked afterwards
    with build_pillage_readback.
    """
    return f"""
{_lua_get_unit(unit_index)}
local ux, uy = unit:GetX(), unit:GetY()
local uInfo = GameInfo.Units[unit:GetType()]
local uName = uInfo and uInfo.UnitType or "UNKNOWN"
local plot = Map.GetPlot(ux, uy)
local impRow = nil
local imp = plot:GetImprovementType()
if imp ~= nil and imp >= 0 then impRow = GameInfo.Improvements[imp] end
local dt = plot:GetDistrictType()
local district = nil
if dt ~= nil and dt >= 0 then district = CityManager.GetDistrictAt(plot) end
if impRow == nil and district == nil then
    {_bail_lua('"ERR:NOTHING_TO_PILLAGE|" .. uName .. " at (" .. ux .. "," .. uy .. ") has no improvement or district to pillage."')}
end
local targetName = impRow and impRow.ImprovementType or GameInfo.Districts[dt].DistrictType
if unit:GetMovesRemaining() <= 0 then
    {_bail("ERR:NO_MOVES|Unit has no movement points left; pillaging needs moves. Wait until next turn.")}
end
if not UnitManager.CanStartOperation(unit, UnitOperationTypes.PILLAGE, nil, true) then
    {_bail_lua('"ERR:CANNOT_PILLAGE|The game refuses to pillage " .. targetName .. " at (" .. ux .. "," .. uy .. "): it must be an enemy tile (at war) that is not pillaged yet, and the unit needs moves."')}
end
local P = Players[me]
local tech = P:GetTechs():GetResearchingTech()
local sci = (tech ~= nil and tech >= 0) and P:GetTechs():GetResearchProgress(tech) or -1
local impPil = (impRow ~= nil and plot:IsImprovementPillaged()) and 1 or 0
local distPil = (district ~= nil and district:IsPillaged()) and 1 or 0
local hp, maxHp = unit:GetMaxDamage() - unit:GetDamage(), unit:GetMaxDamage()
local before = string.format("%.2f|%.2f|%.2f", P:GetTreasury():GetGoldBalance(), P:GetReligion():GetFaithBalance(), sci)
UnitManager.RequestOperation(unit, UnitOperationTypes.PILLAGE)
print("OK:PILLAGE_SENT|" .. uName .. "|" .. targetName .. "|" .. ux .. "|" .. uy .. "|" .. hp .. "|" .. maxHp .. "|" .. unit:GetMovesRemaining() .. "|" .. before .. "|" .. impPil .. "|" .. distPil)
print("{SENTINEL}")
"""


def parse_pillage_sent(text: str) -> dict | None:
    """Readings from the OK:PILLAGE_SENT line (build_pillage_unit), or None if it doesn't match."""
    parts = text.split("|")
    if len(parts) != 13 or parts[0] != "PILLAGE_SENT":
        return None
    try:
        return {
            "unit": parts[1],
            "target": parts[2],
            "x": int(parts[3]),
            "y": int(parts[4]),
            "hp": float(parts[5]),
            "max_hp": float(parts[6]),
            "moves": float(parts[7]),
            "gold": float(parts[8]),
            "faith": float(parts[9]),
            "science": float(parts[10]),
            "imp_pillaged": parts[11] == "1",
            "district_pillaged": parts[12] == "1",
        }
    except ValueError:
        return None


def build_pillage_readback(unit_index: int, x: int, y: int) -> str:
    """InGame, read only: the tile's pillage flags, the unit's HP and moves, and the player's yields.

    Prints ``PILLAGE_STATE|alive|imp|district|hp|max hp|moves|gold|faith|science`` (parse_pillage_state).
    """
    return f"""
local me = Game.GetLocalPlayer()
local unit = UnitManager.GetUnit(me, {int(unit_index)})
local P = Players[me]
local plot = Map.GetPlot({int(x)}, {int(y)})
local imp = plot:IsImprovementPillaged() and 1 or 0
local dist = 0
local dt = plot:GetDistrictType()
if dt ~= nil and dt >= 0 then
    local d = CityManager.GetDistrictAt(plot)
    if d and d:IsPillaged() then dist = 1 end
end
local tech = P:GetTechs():GetResearchingTech()
local sci = (tech ~= nil and tech >= 0) and P:GetTechs():GetResearchProgress(tech) or -1
local yields = string.format("%.2f|%.2f|%.2f", P:GetTreasury():GetGoldBalance(), P:GetReligion():GetFaithBalance(), sci)
if unit then
    print(string.format("PILLAGE_STATE|1|%d|%d|%.2f|%.2f|%.2f|", imp, dist, unit:GetMaxDamage() - unit:GetDamage(), unit:GetMaxDamage(), unit:GetMovesRemaining()) .. yields)
else
    print(string.format("PILLAGE_STATE|0|%d|%d|0|0|0|", imp, dist) .. yields)
end
print("{SENTINEL}")
"""


def parse_pillage_state(lines: list[str]) -> dict | None:
    """Readings from build_pillage_readback, or None if the state line is missing."""
    for line in lines:
        if not line.startswith("PILLAGE_STATE|"):
            continue
        parts = line.split("|")
        if len(parts) != 10:
            return None
        try:
            return {
                "alive": parts[1] == "1",
                "imp_pillaged": parts[2] == "1",
                "district_pillaged": parts[3] == "1",
                "hp": float(parts[4]),
                "max_hp": float(parts[5]),
                "moves": float(parts[6]),
                "gold": float(parts[7]),
                "faith": float(parts[8]),
                "science": float(parts[9]),
            }
        except ValueError:
            return None
    return None


def build_condemn_heretic(unit_index: int, target_x: int, target_y: int) -> str:
    """InGame: a military unit standing on (x, y) condemns the rival religious unit there.

    Religious units stack in their own layer, so the military unit has to move onto the tile
    first. Prints ``OK:CONDEMN_SENT|unit|target label|target type|owner|target id``.
    """
    return f"""
{_lua_get_unit(unit_index)}
{_LUA_LIVE_UNIT}
local ux, uy = unit:GetX(), unit:GetY()
local uInfo = GameInfo.Units[unit:GetType()]
local uName = uInfo and uInfo.UnitType or "UNKNOWN"
if ux ~= {int(target_x)} or uy ~= {int(target_y)} then
    {_bail_lua(f'"ERR:NOT_ON_TILE|" .. uName .. " is at (" .. ux .. "," .. uy .. "), not on ({target_x},{target_y}). Move it onto the target tile first, then condemn."')}
end
if unit:GetMovesRemaining() <= 0 then
    {_bail("ERR:NO_MOVES|Unit has no movement points left; condemning needs moves. Wait until next turn.")}
end
local heretic = civmcpFindReligious({int(target_x)}, {int(target_y)}, unit)
if heretic == nil then
    {_bail(f"ERR:NO_TARGET|No rival religious unit on ({target_x},{target_y}) to condemn.")}
end
local hInfo = GameInfo.Units[heretic:GetType()]
local hName = hInfo and hInfo.UnitType or "UNKNOWN"
local params = {{}}
params[UnitCommandTypes.PARAM_X] = {int(target_x)}
params[UnitCommandTypes.PARAM_Y] = {int(target_y)}
if not UnitManager.CanStartCommand(unit, UnitCommandTypes.CONDEMN_HERETIC, params, true) then
    {_bail_lua('"ERR:CANNOT_CONDEMN|" .. uName .. " cannot condemn " .. hName .. " at (" .. ux .. "," .. uy .. "): the game refuses it. It needs a military unit with moves left and a rival religious unit on its tile."')}
end
local hLabel = (Locale.Lookup(heretic:GetName()):gsub("|", "/"))
local hOwner, hId = heretic:GetOwner(), heretic:GetID()
UnitManager.RequestCommand(unit, UnitCommandTypes.CONDEMN_HERETIC, params)
print("OK:CONDEMN_SENT|" .. uName .. "|" .. hLabel .. "|" .. hName .. "|" .. hOwner .. "|" .. hId)
print("{SENTINEL}")
"""


def build_condemn_readback(owner: int, unit_id: int, x: int, y: int) -> str:
    """InGame, read only: ``CONDEMN_STATE|1`` while the religious unit is still alive on (x, y)."""
    return f"""
local P = Players[{int(owner)}]
local u = P and P:GetUnits():FindID({int(unit_id)})
local alive = u ~= nil and u:GetComponentID() ~= nil and u:GetX() == {int(x)} and u:GetY() == {int(y)}
print("CONDEMN_STATE|" .. (alive and 1 or 0))
print("{SENTINEL}")
"""


def build_clan_camp_command(unit_index: int, disperse: bool) -> str:
    """InGame: a military unit on a barbarian camp runs the Barbarian Clans disperse or raid command.

    These are UnitCommands, so they need the InGame context (CanStartCommand is nil in GameCore).
    The real CanStartCommand check gates the order, not the loose UI check. Prints
    ``OK:CLAN_SENT|unit|x|y|gold`` (parse_clan_sent); the outcome is read back with build_clan_camp_readback.
    """
    command = (
        "UNITCOMMAND_TREAT_WITH_CLAN_DISPERSE"
        if disperse
        else "UNITCOMMAND_TREAT_WITH_CLAN_RAID"
    )
    verb = "disperse" if disperse else "raid"
    mode_off = _bail(
        f"ERR:MODE_OFF|Barbarian Clans mode is not active in this game ({command} is not in the game data)."
    )
    not_on_camp = _bail_lua(
        '"ERR:NOT_ON_CAMP|" .. uName .. " at (" .. ux .. "," .. uy .. ") is not on a barbarian camp. '
        'Move it onto the camp first."'
    )
    cannot = _bail_lua(
        '"ERR:CANNOT_COMMAND|" .. uName .. " cannot '
        + verb
        + ' the camp at (" .. ux .. "," .. uy .. "), moves left " .. string.format("%g", moves) .. ". " .. hint'
    )
    return f"""
{_lua_get_unit(unit_index)}
local ux, uy = unit:GetX(), unit:GetY()
local uInfo = GameInfo.Units[unit:GetType()]
local uName = uInfo and uInfo.UnitType or "UNKNOWN"
local cmdRow = GameInfo.UnitCommands["{command}"]
if cmdRow == nil then
    {mode_off}
end
local plot = Map.GetPlot(ux, uy)
local imp = plot:GetImprovementType()
local impRow = nil
if imp ~= nil and imp >= 0 then impRow = GameInfo.Improvements[imp] end
if impRow == nil or impRow.ImprovementType ~= "IMPROVEMENT_BARBARIAN_CAMP" then
    {not_on_camp}
end
local moves = unit:GetMovesRemaining()
if not UnitManager.CanStartCommand(unit, cmdRow.Hash, nil, true) then
    local hint = "The game refuses it now."
    if moves <= 0 then hint = "No moves left (attacking into the camp uses them); try again next turn." end
    {cannot}
end
local gold = Players[me]:GetTreasury():GetGoldBalance()
UnitManager.RequestCommand(unit, cmdRow.Hash, {{}})
print("OK:CLAN_SENT|" .. uName .. "|" .. ux .. "|" .. uy .. "|" .. string.format("%.2f", gold))
print("{SENTINEL}")
"""


def parse_clan_sent(text: str) -> dict | None:
    """Readings from the OK:CLAN_SENT line (build_clan_camp_command), or None if it doesn't match."""
    parts = text.split("|")
    if len(parts) != 5 or parts[0] != "CLAN_SENT":
        return None
    try:
        return {
            "unit": parts[1],
            "x": int(parts[2]),
            "y": int(parts[3]),
            "gold": float(parts[4]),
        }
    except ValueError:
        return None


def build_clan_camp_readback(x: int, y: int) -> str:
    """InGame, read only: ``CLAN_STATE|camp|gold`` for the tile and the treasury (parse_clan_state)."""
    return f"""
local me = Game.GetLocalPlayer()
local plot = Map.GetPlot({int(x)}, {int(y)})
local imp = plot:GetImprovementType()
local camp = 0
if imp ~= nil and imp >= 0 and GameInfo.Improvements[imp] and GameInfo.Improvements[imp].ImprovementType == "IMPROVEMENT_BARBARIAN_CAMP" then camp = 1 end
print(string.format("CLAN_STATE|%d|%.2f", camp, Players[me]:GetTreasury():GetGoldBalance()))
print("{SENTINEL}")
"""


def parse_clan_state(lines: list[str]) -> dict | None:
    """Readings from build_clan_camp_readback, or None if the state line is missing."""
    for line in lines:
        if not line.startswith("CLAN_STATE|"):
            continue
        parts = line.split("|")
        if len(parts) != 3:
            return None
        try:
            return {"camp": parts[1] == "1", "gold": float(parts[2])}
        except ValueError:
            return None
    return None


def build_unit_position_query(
    unit_index: int,
    move_target_x: int | None = None,
    move_target_y: int | None = None,
) -> str:
    """GameCore: read a unit's current position.

    When *move_target_x/y* are provided, also diagnoses why a blocked move
    failed (water, mountain, foreign border) so the caller doesn't need a
    second round-trip.
    """
    diag_block = ""
    if move_target_x is not None and move_target_y is not None:
        diag_block = f"""
-- Diagnose blocked move target
pcall(function()
    local plot = Map.GetPlot({move_target_x}, {move_target_y})
    if not plot then print("DIAG|UNKNOWN|tile does not exist"); return end
    -- Religious units (ReligiousStrength > 0) get no Open Borders hint
    local uInfo = u and GameInfo.Units[u:GetType()]
    local religious = uInfo ~= nil and (uInfo.ReligiousStrength or 0) > 0
    if plot:IsWater() then
        local hasShip = false
        pcall(function()
            local tech = GameInfo.Technologies["TECH_SHIPBUILDING"]
            if tech then hasShip = Players[me]:GetTechs():HasTech(tech.Index) end
        end)
        if hasShip then print("DIAG|WATER_OK|water tile (can embark)")
        else print("DIAG|WATER|water tile - land units need Shipbuilding tech to embark") end
    elseif plot:IsMountain() then
        print("DIAG|MOUNTAIN|impassable mountain")
    elseif plot:IsImpassable() then
        print("DIAG|IMPASSABLE|impassable terrain (ice or natural wonder)")
    else
        local owner = plot:GetOwner()
        if owner >= 0 and owner ~= me then
            local civName = "player " .. owner
            pcall(function()
                local cfg = PlayerConfigurations[owner]
                civName = cfg and Locale.Lookup(cfg:GetCivilizationShortDescription()) or civName
            end)
            local atWar = false
            pcall(function() atWar = Players[me]:GetDiplomacy():IsAtWarWith(owner) end)
            local isMajor = true
            pcall(function() isMajor = Players[owner]:IsMajor() end)
            if plot:IsCity() then
                print("DIAG|CITY_CENTER|target is " .. civName .. "'s city center; move to an adjacent tile instead")
            elseif atWar then
                print("DIAG|UNKNOWN|tile is enemy territory but movement still blocked - check path")
            elseif religious then
                print("DIAG|UNKNOWN|foreign territory (" .. civName .. ") - religious units need no Open Borders; check the path")
            elseif isMajor then
                print("DIAG|BORDER|foreign territory (" .. civName .. ") - need Open Borders via propose_trade")
            else
                -- A suzerain can already enter; claim a border block only if we are not one
                local suzerain = false
                pcall(function() suzerain = (Players[owner]:GetInfluence():GetSuzerain() == me) end)
                if suzerain then
                    print("DIAG|UNKNOWN|city-state territory (" .. civName .. ") - we are its suzerain, so its borders are not the block; check the path (terrain, stacking, zone of control)")
                else
                    print("DIAG|BORDER_CS|city-state territory (" .. civName .. ") - need suzerainty or Open Borders")
                end
            end
        else
            print("DIAG|UNKNOWN|tile appears passable - path may be blocked by intermediate tiles")
        end
    end
end)
"""
    return f"""
local me = Game.GetLocalPlayer()
local u = Players[me]:GetUnits():FindID({unit_index})
if u then print("POS|" .. u:GetX() .. "|" .. u:GetY()) else print("POS|GONE") end
{diag_block}print("{SENTINEL}")
"""


def parse_unit_position(lines: list[str]) -> tuple[int, int] | None:
    """Parse ``POS|x|y`` from build_unit_position_query; None when the unit is gone."""
    for line in lines:
        parts = line.split("|")
        if parts[0] == "POS" and len(parts) >= 3:
            try:
                return int(parts[1]), int(parts[2])
            except ValueError:
                return None
    return None


def _melee_approach_check(target_x: int, target_y: int) -> str:
    """InGame Lua: a melee unit that isn't next to its target may only go in if a tile
    beside the target is reached this turn with a move to spare.

    Entering an enemy zone of control or crossing a river ends movement, so those
    paths fail. Step costs follow the [mv:N] estimate in lua/map.py (approximate;
    the engine doesn't expose step costs). Skipped when the build has no
    UnitManager.GetMoveToPath.
    """
    tx = lua_int(target_x, "target_x")
    ty = lua_int(target_y, "target_y")
    return f"""
if UnitManager.GetMoveToPath then
    -- The engine's own list of plots under enemy zone of control (what the ZOC lens draws)
    local zocSet = nil
    pcall(function()
        local z = UnitManager.GetReachableZonesOfControl(unit, true)
        if type(z) == "table" then
            zocSet = {{}}
            for _, v in pairs(z) do
                if type(v) == "number" then zocSet[v] = true end
            end
        end
    end)
    -- Units with ABILITY_IGNORE_ZOC (cavalry, raiders) are not stopped by zone of control
    local ignoresZoc = false
    pcall(function()
        local info = GameInfo.Units[unit:GetType()]
        local unitTags, zocTags = {{}}, {{}}
        for r in GameInfo.TypeTags() do
            if info and r.Type == info.UnitType then unitTags[r.Tag] = true end
            if r.Type == "ABILITY_IGNORE_ZOC" then zocTags[r.Tag] = true end
        end
        for tag in pairs(unitTags) do
            if zocTags[tag] then ignoresZoc = true end
        end
        -- Giant Death Robot: its Jump action passes zone of control (not in the ability data; seen live)
        if info and info.UnitType == "UNIT_GIANT_DEATH_ROBOT" then ignoresZoc = true end
    end)
    -- Enemy city centers, encampments and similar districts exert ZOC too
    local function civmcpDistrictZoc(n)
        local ok, z = pcall(function()
            local owner = n:GetOwner()
            if owner == nil or owner < 0 or owner == me then return false end
            if owner ~= 63 and not Players[me]:GetDiplomacy():IsAtWarWith(owner) then return false end
            local dt = n:GetDistrictType()
            if dt == nil or dt < 0 then return false end
            local row = GameInfo.Districts[dt]
            return row ~= nil and row.ZOC == true
        end)
        return ok and z == true
    end
    local function civmcpZocAt(p)
        if ignoresZoc then return false end
        if zocSet and zocSet[p:GetIndex()] then return true end
        for d = 0, 5 do
            local n = Map.GetAdjacentPlot(p:GetX(), p:GetY(), d)
            if n and civmcpDistrictZoc(n) then return true end
            local us = n and Map.GetUnitsAt(n:GetX(), n:GetY())
            if us then
                for other in us:Units() do
                    local oi = GameInfo.Units[other:GetType()]
                    if other:GetOwner() ~= me and oi and oi.ZoneOfControl then return true end
                end
            end
        end
        return false
    end
    local function civmcpStepCost(p)
        local routeType = -1
        pcall(function() routeType = p:GetRouteType() end)
        if routeType >= 0 then return 1 end
        local c = p:IsHills() and 2 or 1
        local f = p:GetFeatureType()
        if f >= 0 and GameInfo.Features[f] and GameInfo.Features[f].MovementChange then
            c = c + math.max(0, GameInfo.Features[f].MovementChange)
        end
        return c
    end
    local adjacentNow = false
    for d = 0, 5 do
        local ap = Map.GetAdjacentPlot(ux, uy, d)
        if ap and ap:GetX() == {tx} and ap:GetY() == {ty} then adjacentNow = true end
    end
    if not adjacentNow and ignoresZoc and UnitManager.GetMoveToPathEx then
        -- The engine's turn count already includes zone of control, rivers and terrain.
        -- Reachable when every plot on the path is reached this turn and the path ends on the target or beside it.
        local reachable = false
        local okEx, ex = pcall(function()
            return UnitManager.GetMoveToPathEx(unit, Map.GetPlot({tx}, {ty}):GetIndex())
        end)
        if okEx and type(ex) == "table" and type(ex.plots) == "table" and #ex.plots > 0 and type(ex.turns) == "table" then
            reachable = true
            for i = 1, #ex.plots do
                if ex.turns[i] ~= 1 then reachable = false end
            end
            local last = Map.GetPlotByIndex(ex.plots[#ex.plots])
            if last == nil or Map.GetPlotDistance(last:GetX(), last:GetY(), {tx}, {ty}) > 1 then reachable = false end
        end
        if not reachable then
            {_bail_lua(f'"ERR:NOT_REACHABLE|Target at ({tx},{ty}) is " .. dist .. " tiles away; the engine path does not reach it this turn (this unit ignores zone of control, but moves and rivers still count). Unit keeps its moves."')}
        end
    elseif not adjacentNow then
        local movesLeft = unit:GetMovesRemaining()
        local found = false
        local nGoals, nZoc = 0, 0
        for d = 0, 5 do
            local goal = Map.GetAdjacentPlot({tx}, {ty}, d)
            if goal and not goal:IsWater() and not goal:IsMountain() then
                nGoals = nGoals + 1
                if civmcpZocAt(goal) then nZoc = nZoc + 1 end
                local path = UnitManager.GetMoveToPath(unit, goal:GetIndex())
                if path and #path > 0 then
                    local ok, cost, prev = true, 0, Map.GetPlot(ux, uy)
                    local startIdx = prev:GetIndex()
                    for _, pIdx in ipairs(path) do
                        -- The engine path may open with the tile we stand on; leaving it costs nothing
                        if pIdx ~= startIdx then
                            local step = Map.GetPlotByIndex(pIdx)
                            if step == nil or prev:IsRiverCrossingToPlot(step) or civmcpZocAt(step) then
                                ok = false
                                break
                            end
                            cost = cost + civmcpStepCost(step)
                            prev = step
                        end
                    end
                    if ok and prev:GetX() == goal:GetX() and prev:GetY() == goal:GetY() and cost <= movesLeft - 1 then
                        found = true
                    end
                end
            end
        end
        if not found and nGoals > 0 and nZoc == nGoals then
            {_bail_lua(f'"ERR:NOT_REACHABLE|Target at ({tx},{ty}) is " .. dist .. " tiles away; every tile next to the target is in enemy zone of control; start the turn adjacent. Unit keeps its moves."')}
        end
        if not found then
            {_bail_lua(f'"ERR:NOT_REACHABLE|Target at ({tx},{ty}) is " .. dist .. " tiles away; no tile next to it is reachable this turn with a move to spare (enemy zone of control, river crossings and terrain cost count). Unit keeps its moves."')}
        end
    end
end"""


# Air strikes on districts (InGame; needs a `me` local). Any enemy district on the tile
# counts, city centers included. Garrison and outer defense (walls) come from DefenseTypes.
_LUA_AIR_DISTRICT = """
local function civmcpIsMilitary(u)
    local info = GameInfo.Units[u:GetType()]
    return info ~= nil and ((info.Combat or 0) > 0 or (info.RangedCombat or 0) > 0)
end
-- Enemy district on a tile: owner, owning city and the district object (nil when none)
local function civmcpEnemyDistrictAt(tx, ty)
    local ok, owner, dCity, dObj = pcall(function()
        local tplot = Map.GetPlot(tx, ty)
        if tplot == nil or tplot:GetOwner() < 0 or tplot:GetDistrictType() < 0 then return nil end
        local c = Cities.GetPlotPurchaseCity(tplot)
        if c == nil or c:GetOwner() == me then return nil end
        for _, d in c:GetDistricts():Members() do
            if d:GetX() == tx and d:GetY() == ty then return c:GetOwner(), c, d end
        end
        return nil
    end)
    if ok and dObj then return owner, dCity, dObj end
    return nil
end
-- Current and maximum HP of a district's garrison or outer defense (walls)
local function civmcpGarrisonOf(d, kind)
    local ok, hp, mx = pcall(function()
        local m = d:GetMaxDamage(kind) or 0
        return m - (d:GetDamage(kind) or 0), m
    end)
    if ok then return hp, mx end
    return 0, 0
end
-- Prints "<prefix>|GARRISON|hp|max", "<prefix>|OUTER|hp|max" and "<prefix>|PILLAGED|<type>"
-- for every pillaged district or building of the district on the tile
local function civmcpPrintDistrictState(prefix, tx, ty)
    pcall(function()
        local _, c, d = civmcpEnemyDistrictAt(tx, ty)
        if d == nil then return end
        local gHP, gMax = civmcpGarrisonOf(d, DefenseTypes.DISTRICT_GARRISON)
        local wHP, wMax = civmcpGarrisonOf(d, DefenseTypes.DISTRICT_OUTER)
        print(prefix .. "|GARRISON|" .. gHP .. "|" .. gMax)
        print(prefix .. "|OUTER|" .. wHP .. "|" .. wMax)
        local dInfo = GameInfo.Districts[d:GetType()]
        if dInfo == nil then return end
        if d:IsPillaged() then print(prefix .. "|PILLAGED|" .. dInfo.DistrictType) end
        local pBuildings = c:GetBuildings()
        for bldg in GameInfo.Buildings() do
            if bldg.PrereqDistrict == dInfo.DistrictType and pBuildings:HasBuilding(bldg.Index) and pBuildings:IsPillaged(bldg.Index) then
                print(prefix .. "|PILLAGED|" .. bldg.BuildingType)
            end
        end
    end)
end
"""


def build_district_state_query(target_x: int, target_y: int) -> str:
    """InGame context: garrison, walls and pillaged parts of the enemy district on a tile.

    Prints ``STATE|GARRISON|hp|max``, ``STATE|OUTER|hp|max`` and one
    ``STATE|PILLAGED|<type>`` per pillaged district or building.
    """
    tx = lua_int(target_x, "target_x")
    ty = lua_int(target_y, "target_y")
    return f"""
local me = Game.GetLocalPlayer()
{_LUA_AIR_DISTRICT}
civmcpPrintDistrictState("STATE", {tx}, {ty})
print("{SENTINEL}")
"""


class DistrictState(NamedTuple):
    """Garrison and walls as (hp, max), and the pillaged district and building types."""

    garrison: tuple[int, int]
    outer: tuple[int, int]
    pillaged: frozenset[str]


def parse_district_state(
    lines: list[str], prefix: str = "STATE"
) -> DistrictState | None:
    """Parse the lines printed by civmcpPrintDistrictState under ``prefix``; None if none came."""
    garrison = outer = None
    pillaged: set[str] = set()
    for line in lines:
        parts = line.split("|")
        if len(parts) < 2 or parts[0] != prefix:
            continue
        try:
            if parts[1] == "GARRISON" and len(parts) >= 4:
                garrison = (int(parts[2]), int(parts[3]))
            elif parts[1] == "OUTER" and len(parts) >= 4:
                outer = (int(parts[2]), int(parts[3]))
            elif parts[1] == "PILLAGED" and len(parts) >= 3:
                pillaged.add(parts[2])
        except ValueError:
            return None
    if garrison is None:
        return None
    return DistrictState(garrison, outer or (0, 0), frozenset(pillaged))


def _attack_preview_exit(
    kind: str, target_x: int, target_y: int, suffix: str = ""
) -> str:
    """Lua: a preview stops here, after every check, before the operation is requested.

    ``suffix`` is an extra Lua expression appended to the preview line.
    """
    expr = (
        f'"OK:ATTACK_PREVIEW|{kind}|target:" .. enemyName .. " at ({target_x},{target_y})"'
        f' .. "|enemy HP:" .. enemyHP .. "/" .. enemyMaxHP .. "|your HP:" .. myHP'
        f' .. "|from:" .. ux .. "," .. uy .. cityTag'
    )
    if suffix:
        expr += f" .. {suffix}"
    return f"if previewOnly then {_bail_lua(expr)} end"


def _melee_request_check() -> str:
    """Lua: melee=true on an air unit or a unit with no melee strength is refused, not shot.

    Religious attackers are skipped: theological combat never takes the melee path.
    Needs unitInfo and isAirUnit in scope.
    """
    refuse_air = _bail_lua(
        '"ERR:NO_MELEE|" .. meleeName .. " is an air unit with no melee attack. '
        'Drop melee=true; air units strike with action=attack."'
    )
    refuse_zero = _bail_lua(
        '"ERR:NO_MELEE|" .. meleeName .. " has no melee strength (Combat 0), so it can only '
        'attack at range. Drop melee=true."'
    )
    return f"""if meleeOnly and not religiousAttacker then
    local meleeName = unitInfo and unitInfo.UnitType or "UNKNOWN"
    if isAirUnit then {refuse_air} end
    if (unitInfo and unitInfo.Combat or 0) <= 0 then {refuse_zero} end
end"""


def build_attack_unit(
    unit_index: int,
    target_x: int,
    target_y: int,
    preview: bool = False,
    melee: bool = False,
) -> str:
    lua_preview = "true" if preview else "false"
    lua_melee = "true" if melee else "false"
    return f"""
{_lua_get_unit(unit_index)}
local ux, uy = unit:GetX(), unit:GetY()
local dist = Map.GetPlotDistance(ux, uy, {target_x}, {target_y})
local previewOnly = {lua_preview}
local meleeOnly = {lua_melee}
{_LUA_LIVE_UNIT}
{_LUA_LIVE_RANGE}
{_LUA_AIR_DISTRICT}
-- Find a live hostile unit on the target tile (prefer military over civilian)
local enemy, enemyName, ghostCount = civmcpFindDefender({target_x}, {target_y})
-- A religious attacker (Apostle) fights the religious unit on the tile (theological combat)
local religiousAttacker = false
do
    local ai = GameInfo.Units[unit:GetType()]
    religiousAttacker = ai ~= nil and (ai.ReligiousStrength or 0) > 0
end
if religiousAttacker then
    enemy, enemyName, ghostCount = civmcpFindReligious({target_x}, {target_y}, unit)
    if enemy == nil then
        {_bail(f"ERR:NO_ENEMY|No rival-religion religious unit at ({target_x},{target_y}); religious units can only attack religious units of another religion (war is not needed).")}
    end
end
-- Air units: the enemy district on the tile (city center or other, with or without units) is a candidate target
local unitInfo = GameInfo.Units[unit:GetType()]
local isAirUnit = unitInfo ~= nil and unitInfo.Domain == "DOMAIN_AIR"
{_melee_request_check()}
-- A unit with both attacks: its ranged strike gets a note on how to get the melee attack
local dualUnit = unitInfo ~= nil and (unitInfo.Range or 0) > 0 and (unitInfo.RangedCombat or 0) > 0
    and (unitInfo.Combat or 0) >= unitInfo.RangedCombat
local airDistOwner, airDistCity, airDist = nil, nil, nil
if isAirUnit then airDistOwner, airDistCity, airDist = civmcpEnemyDistrictAt({target_x}, {target_y}) end
-- Empty enemy city center: its garrison is the target (ranged, or melee from an adjacent tile)
local cityTarget = false
local districtTarget = false
local cityOwner = -1
local cityObj = nil
local garDistrict = nil
-- Air strike on an enemy district: its city center or the district itself is the target
local function civmcpSetDistrictTarget(owner, dCity, dist)
    local dInfo = GameInfo.Districts[dist:GetType()]
    local dType = dInfo and dInfo.DistrictType or "DISTRICT"
    local cname = dCity and Locale.Lookup(dCity:GetName()) or "?"
    cityOwner = owner
    garDistrict = dist
    if dType == "DISTRICT_CITY_CENTER" then
        cityTarget = true
        cityObj = dCity
        enemyName = "CITY_CENTER (" .. cname .. ")"
    else
        districtTarget = true
        enemyName = dType .. " (" .. cname .. ")"
    end
end
-- A unit of a civ we are at peace with does not stop an at-war city or district on the tile from being the target
if enemy ~= nil and not religiousAttacker and not civmcpAtWarWith(enemy:GetOwner()) then
    local dOwner, _, dDist = civmcpEnemyDistrictAt({target_x}, {target_y})
    if dDist ~= nil and civmcpAtWarWith(dOwner) then
        local dInfo = GameInfo.Districts[dDist:GetType()]
        local isCenter = dInfo ~= nil and dInfo.DistrictType == "DISTRICT_CITY_CENTER"
        if isCenter or civmcpGarrisonOf(dDist, DefenseTypes.DISTRICT_GARRISON) > 0 then enemy = nil end
    end
end
if enemy == nil then
    local tplot = Map.GetPlot({target_x}, {target_y})
    if tplot and tplot:IsCity() and tplot:GetOwner() >= 0 and tplot:GetOwner() ~= me then
        cityOwner = tplot:GetOwner()
        pcall(function()
            for _, c in Players[cityOwner]:GetCities():Members() do
                if c:GetX() == {target_x} and c:GetY() == {target_y} then cityObj = c end
            end
        end)
        if cityObj then
            local ccIdx = GameInfo.Districts["DISTRICT_CITY_CENTER"].Index
            for _, d in cityObj:GetDistricts():Members() do
                if d:GetType() == ccIdx then garDistrict = d; break end
            end
        end
    end
    -- Melee and ranged attackers can also strike an enemy district with garrison HP and no unit on it
    -- (Encampment, Oppidum), the same target move refuses as DEFENDED_DISTRICT. The engine checks the strike.
    if garDistrict == nil and airDist == nil then
        local dOwner, dCity, dDist = civmcpEnemyDistrictAt({target_x}, {target_y})
        if dDist ~= nil and civmcpGarrisonOf(dDist, DefenseTypes.DISTRICT_GARRISON) > 0 then
            civmcpSetDistrictTarget(dOwner, dCity, dDist)
        end
    end
    if garDistrict == nil and airDist == nil then
        if ghostCount > 0 then
            {_bail(f"ERR:NO_ENEMY|No live hostile unit at ({target_x},{target_y}): the game still lists a dead unit record there, so the target is already gone. Re-read get_units.")}
        end
        -- Right after a declaration the combat engine may not have synced yet; a ranged or air attack often still goes through
        local warHere = false
        pcall(function()
            local tOwner = Map.GetPlot({target_x}, {target_y}):GetOwner()
            if tOwner >= 0 and tOwner ~= me and civmcpAtWarWith(tOwner) then warHere = true end
            for _, other in ipairs(civmcpUnitsNear({target_x}, {target_y}, 0)) do
                if other:GetOwner() ~= me and civmcpAtWarWith(other:GetOwner()) then warHere = true end
            end
        end)
        local warHint = warHere and ". If war was declared this turn, try a ranged or air attack first; combat may need a turn to sync" or ""
        {_bail_lua(f'"ERR:NO_ENEMY|No hostile unit at ({target_x},{target_y})" .. warHint')}
    end
    if garDistrict ~= nil and not districtTarget then
        cityTarget = true
        enemyName = "CITY_CENTER (" .. Locale.Lookup(cityObj:GetName()) .. ")"
    end
end
-- Air strikes: a district on the tile is the target, with or without units. A military unit on a
-- district with no garrison HP (a pillage target) is struck instead. Support and civilian units
-- alone are refused: the strike would be wasted.
if isAirUnit then
    local military = enemy ~= nil and civmcpIsMilitary(enemy)
    if airDist ~= nil and not cityTarget then
        local _, airGarMax = civmcpGarrisonOf(airDist, DefenseTypes.DISTRICT_GARRISON)
        if airGarMax > 0 or not military then
            civmcpSetDistrictTarget(airDistOwner, airDistCity, airDist)
        end
    end
    if enemy ~= nil and not military and not cityTarget and not districtTarget then
        {_bail_lua(f'"ERR:NO_AIR_TARGET|Only " .. enemyName .. " (support or civilian, no combat strength) at ({target_x},{target_y}), with no city or district there. An air strike would be wasted; target a tile with a military unit, a city or a district."')}
    end
end
-- Check diplomatic status — can only attack units you're at war with (barbarians always attackable)
local enemyOwner = (cityTarget or districtTarget) and cityOwner or enemy:GetOwner()
-- Theological combat needs no war
if enemyOwner ~= 63 and not religiousAttacker then
    local pDiplo = Players[me]:GetDiplomacy()
    if not pDiplo:IsAtWarWith(enemyOwner) then
        local ownerCfg = PlayerConfigurations[enemyOwner]
        local ownerName = ownerCfg and Locale.Lookup(ownerCfg:GetCivilizationDescription()) or ("player " .. enemyOwner)
        {_bail_lua('"ERR:NOT_AT_WAR|Cannot attack " .. enemyName .. " — you are at peace with " .. ownerName .. ". Declare war first or target a different unit."')}
    end
end
-- A ground target in fog: the unit list there may be stale, so refuse before sending anything.
-- Air strikes keep their own visibility handling below (a fogged city can still be struck).
local tileSeen = true
pcall(function() tileSeen = PlayersVisibility[me]:IsVisible({target_x}, {target_y}) end)
if tileSeen == false and not isAirUnit then
    {_bail(f"ERR:NOT_VISIBLE|Target ({target_x},{target_y}) is in fog: we cannot see it now, so the unit list there is stale. Move a unit or spotter in sight first; no order was given.")}
end
local enemyHP, enemyMaxHP
if cityTarget or districtTarget then
    enemyMaxHP = garDistrict:GetMaxDamage(DefenseTypes.DISTRICT_GARRISON)
    enemyHP = enemyMaxHP - garDistrict:GetDamage(DefenseTypes.DISTRICT_GARRISON)
else
    enemyHP = enemy:GetMaxDamage() - enemy:GetDamage()
    enemyMaxHP = enemy:GetMaxDamage()
end
local cityTag = ""
if cityTarget then
    cityTag = "|city_owner:" .. cityOwner
elseif districtTarget then
    cityTag = "|district_owner:" .. cityOwner
end
-- Enemy city center on a tile: owner, city and garrison district (nil when none)
local function civmcpCityCenterAt(tx, ty)
    local ok, owner, cityObj, garDist = pcall(function()
        local tplot = Map.GetPlot(tx, ty)
        if not (tplot and tplot:IsCity() and tplot:GetOwner() >= 0 and tplot:GetOwner() ~= me) then return nil end
        local o = tplot:GetOwner()
        local c, g = nil, nil
        for _, city in Players[o]:GetCities():Members() do
            if city:GetX() == tx and city:GetY() == ty then c = city end
        end
        if c then
            local ccIdx = GameInfo.Districts["DISTRICT_CITY_CENTER"].Index
            for _, d in c:GetDistricts():Members() do
                if d:GetType() == ccIdx then g = d; break end
            end
        end
        return o, c, g
    end)
    if ok then return owner, cityObj, garDist end
    return nil
end
-- A ranged or air strike on an enemy city tile hits the city, even with a unit garrisoned in it
local function civmcpStrikeCity()
    local owner, cityObj, garDist = civmcpCityCenterAt({target_x}, {target_y})
    if garDist == nil then return end
    enemyName = "CITY_CENTER (" .. Locale.Lookup(cityObj:GetName()) .. ")"
    enemyMaxHP = garDist:GetMaxDamage(DefenseTypes.DISTRICT_GARRISON)
    enemyHP = enemyMaxHP - garDist:GetDamage(DefenseTypes.DISTRICT_GARRISON)
    cityTag = "|city_owner:" .. owner
end
local myHP = unit:GetMaxDamage() - unit:GetDamage()
local params = {{}}
params[UnitOperationTypes.PARAM_X] = {target_x}
params[UnitOperationTypes.PARAM_Y] = {target_y}
-- Determine attack type
if religiousAttacker then
    -- Theological combat: MOVE_TO with the attack modifier, as the game's UI sends it
    if unit:GetMovesRemaining() <= 0 then
        {_bail("ERR:NO_MOVES|Unit has no movement points for theological combat. Wait until next turn.")}
    end
    params[UnitOperationTypes.PARAM_MODIFIERS] = UnitOperationMoveModifiers.ATTACK
    if not UnitManager.CanStartOperation(unit, UnitOperationTypes.MOVE_TO, nil, params) then
        {_bail_lua(f'"ERR:ATTACK_BLOCKED|Cannot attack " .. enemyName .. " at ({target_x},{target_y}) (map dist=" .. dist .. "). Only Apostles and similar units fight; check the unit has moves, the target is within reach and no popup is open."')}
    end
{_LUA_COMBAT_SIM}
    {_attack_preview_exit("THEOLOGICAL_ATTACK", target_x, target_y)}
    UnitManager.RequestOperation(unit, UnitOperationTypes.MOVE_TO, params)
    local newX, newY = unit:GetX(), unit:GetY()
    local newDist = Map.GetPlotDistance(newX, newY, {target_x}, {target_y})
    if newDist > 1 then
        print("ERR:STOPPED_SHORT|Unit was sent from (" .. ux .. "," .. uy .. ") toward the target at ({target_x},{target_y}) and did not end next to it (read back " .. newDist .. " tiles away at (" .. newX .. "," .. newY .. ")). from:" .. ux .. "," .. uy .. "|pending:THEOLOGICAL_ATTACK|target:" .. enemyName .. " at ({target_x},{target_y})|enemy HP:" .. enemyHP .. " -> ?/" .. enemyMaxHP .. "|your HP:" .. myHP .. " -> ?|sim:" .. (sim ~= "" and sim or "none") .. "|from:" .. ux .. "," .. uy)
        print("{SENTINEL}"); return
    end
    local report = "OK:THEOLOGICAL_ATTACK|target:" .. enemyName .. " at ({target_x},{target_y})"
    report = report .. "|enemy HP:" .. enemyHP .. " -> ?/" .. enemyMaxHP
    report = report .. "|your HP:" .. myHP .. " -> ?|sim:" .. (sim ~= "" and sim or "none") .. "|from:" .. newX .. "," .. newY
    print(report)
    print("{SENTINEL}"); return
end
-- Air units (DOMAIN_AIR) always take the air strike path, never the melee one (approach, ZOC, reachability)
local isRanged = (not isAirUnit) and (not meleeOnly) and UnitManager.CanStartOperation(unit, UnitOperationTypes.RANGE_ATTACK, nil, true)
local isAir = isAirUnit or ((not isRanged) and UnitManager.CanStartOperation(unit, UnitOperationTypes.AIR_ATTACK, nil, params))
if isRanged then
    if unit:GetMovesRemaining() <= 0 then
        {_bail("ERR:NO_MOVES|Unit has no movement points for ranged attack. Ranged attacks require movement. Move and attack on separate turns, or attack before moving.")}
    end
    local rng = civmcpRange(unit, unitInfo)
    if dist > rng then
        {_bail_lua('"ERR:OUT_OF_RANGE|Target at distance " .. dist .. " but range is " .. rng .. ". Move closer first."')}
    end
    -- LOS check: CanStartOperation with target params is authoritative;
    -- GetOperationTargets returns empty for some valid targets (naval units, etc.)
    local losParams = {{}}
    losParams[UnitOperationTypes.PARAM_X] = {target_x}
    losParams[UnitOperationTypes.PARAM_Y] = {target_y}
    local canRanged = UnitManager.CanStartOperation(unit, UnitOperationTypes.RANGE_ATTACK, nil, losParams)
    if canRanged then
        civmcpStrikeCity()
        local rangedNote = dualUnit and "|note:ranged attack; melee=true needed for a melee attack or capture" or ""
        {_attack_preview_exit("RANGE_ATTACK", target_x, target_y, "rangedNote")}
        if districtTarget then civmcpPrintDistrictState("PRE_STATE", {target_x}, {target_y}) end
        UnitManager.RequestOperation(unit, UnitOperationTypes.RANGE_ATTACK, params)
        print("OK:RANGE_ATTACK|target:" .. enemyName .. " at ({target_x},{target_y})|pre_hp:" .. enemyHP .. "/" .. enemyMaxHP .. "|your HP:" .. myHP .. "|range:" .. rng .. " dist:" .. dist .. "|from:" .. ux .. "," .. uy .. cityTag .. rangedNote)
        print("{SENTINEL}"); return
    elseif dist <= 1 then
        -- Ranged failed at melee range: fall through to melee attack below
        isRanged = false
    else
        {_bail_lua(f'"ERR:NO_LOS|Cannot ranged-attack target at ({target_x},{target_y}) from (" .. ux .. "," .. uy .. "). LOS blocked or unit already attacked this turn."')}
    end
end
if isAir then
    -- Air units (jet bombers, jet fighters, bombers, fighters): use AIR_ATTACK operation.
    -- Combat resolves asynchronously in the UI so post-combat HP reads may be stale.
    if unit:GetMovesRemaining() <= 0 then
        {_bail("ERR:NO_MOVES|Aircraft has no moves left this turn (already attacked, rebased or just bought). Wait until next turn.")}
    end
    local rng = civmcpRange(unit, unitInfo)
    if dist > rng then
        {_bail_lua('"ERR:OUT_OF_RANGE|Target at distance " .. dist .. " but air range is " .. rng .. ". Rebase closer first."')}
    end
    if not UnitManager.CanStartOperation(unit, UnitOperationTypes.AIR_ATTACK, nil, params) then
        {_bail_lua(f'"ERR:ATTACK_BLOCKED|Cannot air-attack " .. enemyName .. " at ({target_x},{target_y}). The engine refuses the strike (range, line of sight, target visibility or an open popup)."')}
    end
    civmcpStrikeCity()
    {_attack_preview_exit("AIR_ATTACK", target_x, target_y)}
    if districtTarget then civmcpPrintDistrictState("PRE_STATE", {target_x}, {target_y}) end
    UnitManager.RequestOperation(unit, UnitOperationTypes.AIR_ATTACK, params)
    print("OK:AIR_ATTACK|target:" .. enemyName .. " at ({target_x},{target_y})|pre_hp:" .. enemyHP .. "/" .. enemyMaxHP .. "|bomber HP:" .. myHP .. "|range:" .. rng .. " dist:" .. dist .. "|from:" .. ux .. "," .. uy .. cityTag)
else
    -- Melee: let CanStartOperation be the authority on adjacency/validity.
    -- Map.GetPlotDistance can misreport distance on offset hex grids, so we
    -- do not use it as a gate here — only as a diagnostic in the error message.
    local myCS = unitInfo and unitInfo.Combat or 0
    -- Land melee units cannot attack embarked or naval units (the engine's combat
    -- sim refuses the pair); say so instead of moving next to them.
    if unitInfo and unitInfo.Domain == "DOMAIN_LAND" and not cityTarget then
        local tplot = Map.GetPlot({target_x}, {target_y})
        local onWater = false
        if tplot then pcall(function() onWater = tplot:IsWater() end) end
        if onWater then
            {_bail_lua(f'"ERR:CANNOT_ATTACK_EMBARKED|" .. enemyName .. " at ({target_x},{target_y}) is on water (embarked or a ship); a land melee unit cannot attack it. Use a ranged unit or a naval unit."')}
        end
    end
    -- Movement check: melee attack requires movement points (ranged does not)
    if unit:GetMovesRemaining() <= 0 then
        {_bail("ERR:NO_MOVES|Unit has no movement points for melee attack. Melee requires movement to close distance. Wait until next turn.")}
    end
    -- ZOC check: if unit entered enemy ZOC this turn, it cannot attack until next turn.
    -- CanStartOperation returns true but RequestOperation silently queues for next turn.
    if unit:HasMovedIntoZOC() then
        {_bail_lua('"ERR:ZOC|Unit entered Zone of Control this turn — cannot attack until next turn. End turn and attack from current position next turn."')}
    end
    {_melee_approach_check(target_x, target_y)}
    params[UnitOperationTypes.PARAM_MODIFIERS] = UnitOperationMoveModifiers.ATTACK
    if not UnitManager.CanStartOperation(unit, UnitOperationTypes.MOVE_TO, nil, params) then
        {_bail_lua(f'"ERR:ATTACK_BLOCKED|Cannot attack " .. enemyName .. " at ({target_x},{target_y}) (map dist=" .. dist .. "). Unit not adjacent or blocked by popup/diplomacy."')}
    end
    {_attack_preview_exit("MELEE_ATTACK", target_x, target_y)}
    if districtTarget then civmcpPrintDistrictState("PRE_STATE", {target_x}, {target_y}) end
    UnitManager.RequestOperation(unit, UnitOperationTypes.MOVE_TO, params)
    -- Verify unit reached adjacency (MOVE_TO resolves synchronously for movement).
    -- "from" below is this post-move tile, so a later position change means the
    -- combat itself moved the unit.
    local newX, newY = unit:GetX(), unit:GetY()
    local newDist = Map.GetPlotDistance(newX, newY, {target_x}, {target_y})
    if newDist > 1 then
        -- The tile read right after the move can be stale; the caller re-reads the
        -- real stop tile and rewrites this message (see GameState.attack_unit).
        print("ERR:STOPPED_SHORT|Unit was sent from (" .. ux .. "," .. uy .. ") toward the target at ({target_x},{target_y}) and did not end next to it (read back " .. newDist .. " tiles away at (" .. newX .. "," .. newY .. ")). from:" .. ux .. "," .. uy .. "|pending:MELEE_ATTACK|target:" .. enemyName .. " at ({target_x},{target_y})|enemy HP:" .. enemyHP .. " -> ?/" .. enemyMaxHP .. "|your HP:" .. myHP .. " -> ? CS:" .. myCS .. "|from:" .. ux .. "," .. uy .. cityTag)
        print("{SENTINEL}"); return
    end
    -- Combat resolves asynchronously: same-frame HP reads are pre-combat, so
    -- the post-combat values stay "?" here and are filled in by the caller.
    local report = "OK:MELEE_ATTACK|target:" .. enemyName .. " at ({target_x},{target_y})"
    report = report .. "|enemy HP:" .. enemyHP .. " -> ?/" .. enemyMaxHP
    report = report .. "|your HP:" .. myHP .. " -> ? CS:" .. myCS .. "|from:" .. newX .. "," .. newY .. cityTag
    print(report)
end
print("{SENTINEL}")
"""


def build_attack_followup_query(
    target_x: int, target_y: int, attacker_index: int | None = None
) -> str:
    """InGame context: get actual HP of units at target tile after combat.

    Also checks for city defenses (walls/garrison) at the target — when
    attacking a walled city, damage goes to walls first so the garrison
    unit's HP stays unchanged even though the attack succeeded.

    Runs in InGame context because enemy city district APIs
    (GetDistricts, GetMaxDamage) are not available in GameCore.

    With ``attacker_index`` it also prints ``ATTACKER|hp/max|x,y`` (or
    ``ATTACKER|GONE``) so callers can see the attacker's real outcome.
    """
    attacker_block = ""
    if attacker_index is not None:
        attacker_block = f"""
local au = UnitManager.GetUnit(Game.GetLocalPlayer(), {int(attacker_index)})
if au then
    print("ATTACKER|" .. (au:GetMaxDamage() - au:GetDamage()) .. "/" .. au:GetMaxDamage() .. "|" .. au:GetX() .. "," .. au:GetY())
else
    print("ATTACKER|GONE")
end
"""
    return f"""{attacker_block}
local found = false
for i = 0, 63 do
    if Players[i] and Players[i]:IsAlive() then
        for _, u in Players[i]:GetUnits():Members() do
            if u:GetX() == {target_x} and u:GetY() == {target_y} then
                local hp = u:GetMaxDamage() - u:GetDamage()
                local entry = GameInfo.Units[u:GetType()]
                local name = entry and entry.UnitType or "UNKNOWN"
                print("UNIT|" .. name .. "|" .. hp .. "/" .. u:GetMaxDamage() .. "|owner:" .. i)
                found = true
            end
        end
        pcall(function()
            for _, c in Players[i]:GetCities():Members() do
                if c:GetX() == {target_x} and c:GetY() == {target_y} then
                    print("CITY_OWNER|" .. i)
                    local ccIdx = GameInfo.Districts["DISTRICT_CITY_CENTER"].Index
                    for _, d in c:GetDistricts():Members() do
                        if d:GetType() == ccIdx then
                            pcall(function()
                                local wMax = d:GetMaxDamage(DefenseTypes.DISTRICT_OUTER) or 0
                                local wHP = wMax - (d:GetDamage(DefenseTypes.DISTRICT_OUTER) or 0)
                                local gMax = d:GetMaxDamage(DefenseTypes.DISTRICT_GARRISON) or 0
                                local gHP = gMax - (d:GetDamage(DefenseTypes.DISTRICT_GARRISON) or 0)
                                if wMax > 0 or gMax > 0 then
                                    print("CITY_DEF|wall:" .. wHP .. "/" .. wMax .. "|garrison:" .. gHP .. "/" .. gMax)
                                end
                            end)
                            break
                        end
                    end
                end
            end
        end)
    end
end
if not found then print("EMPTY") end
print("{SENTINEL}")
"""


def build_attack_stop_query(unit_index: int, target_x: int, target_y: int) -> str:
    """InGame: where a unit really is after an attack move, for STOPPED_SHORT.

    Prints ``STOP|x|y|moves_left|in_zoc|dist_to_target``. The position read
    inside the attack call can be stale because the move resolves afterwards.
    """
    tx = lua_int(target_x, "target_x")
    ty = lua_int(target_y, "target_y")
    return f"""
{_lua_get_unit(unit_index)}
local zoc = 0
pcall(function() if unit:HasMovedIntoZOC() then zoc = 1 end end)
print("STOP|" .. unit:GetX() .. "|" .. unit:GetY() .. "|" .. unit:GetMovesRemaining() .. "|" .. zoc .. "|" .. Map.GetPlotDistance(unit:GetX(), unit:GetY(), {tx}, {ty}))
print("{SENTINEL}")
"""


def parse_attack_stop(lines: list[str]) -> tuple[int, int, float, bool, int] | None:
    """STOP line -> (x, y, moves_left, in_zoc, distance_to_target)."""
    for line in lines:
        if line.startswith("STOP|"):
            p = line.split("|")
            try:
                return int(p[1]), int(p[2]), float(p[3]), p[4] == "1", int(p[5])
            except (IndexError, ValueError):
                return None
    return None


def describe_stopped_short(
    origin: tuple[int, int],
    target: tuple[int, int],
    stop: tuple[int, int, float, bool, int],
) -> str:
    """Plain-language reason a melee approach ended where it did."""
    x, y, moves, in_zoc, dist = stop
    tgt = f"({target[0]},{target[1]})"
    if (x, y) == origin:
        return (
            f"Unit did not leave ({x},{y}); the move toward the target at {tgt} "
            "did not happen. It may still have its moves."
        )
    if dist <= 1:
        if in_zoc and moves <= 0:
            return (
                f"Unit moved to ({x},{y}), next to the target at {tgt}, but that tile "
                "is in enemy zone of control and it has no moves left to attack. "
                "Attack next turn from there."
            )
        return (
            f"Unit moved to ({x},{y}), next to the target at {tgt}, with "
            f"{moves:g} moves left. Attack again from there."
        )
    if in_zoc:
        return (
            f"Unit entered enemy zone of control at ({x},{y}), {dist} tiles from the "
            f"target at {tgt}; entering it ended its movement. Try again next turn."
        )
    return (
        f"Unit moved to ({x},{y}) but is still {dist} tiles from the target at {tgt}; "
        "it ran out of movement (terrain or river costs). Try again next turn."
    )


def build_rebase_unit(unit_index: int, target_x: int, target_y: int) -> str:
    """InGame context: rebase an air unit to a base the game lists for it.

    The base must be in UnitManager.GetOperationTargets(REBASE) (plot index =
    y * width + x) when that list can be read. A tile the list leaves out is
    refused with the nearest valid bases, so a rebase never goes to a city
    without an Aerodrome, which the engine accepts and then ignores. If the
    list cannot be read (error, nil, or no PLOTS), only the targeted
    CanStartOperation check decides, as the game UI does on click. Prints
    ``OK:REBASE|...|from:x,y`` once requested.
    """
    tx = lua_int(target_x, "target_x")
    ty = lua_int(target_y, "target_y")
    return f"""
{_lua_get_unit(unit_index)}
if unit:GetX() == -9999 then {_bail("ERR:UNIT_CONSUMED")} end
local info = GameInfo.Units[unit:GetType()]
local ut = info and info.UnitType or "UNKNOWN"
if not (info and info.Domain == "DOMAIN_AIR") then {_bail_lua('"ERR:NOT_AIR|" .. ut .. " is not an air unit; only air units rebase."')} end
local W = Map.GetGridSize()
local function civmcpBaseName(bx, by)
    local p = Map.GetPlot(bx, by)
    if p:IsCity() then
        local okN, nm = pcall(function()
            local c = Cities.GetPlotPurchaseCity(p)
            return c and Locale.Lookup(c:GetName()) or nil
        end)
        return (okN and nm) or "city"
    end
    local dt = p:GetDistrictType()
    if dt >= 0 then return GameInfo.Districts[dt].DistrictType end
    local imp = p:GetImprovementType()
    if imp >= 0 then return GameInfo.Improvements[imp].ImprovementType end
    return "tile"
end
local tIdx = {ty} * W + {tx}
local valid = false
local bases = {{}}
local okT, targets = pcall(UnitManager.GetOperationTargets, unit, UnitOperationTypes.REBASE)
local okP, plotList = false, nil
if okT then okP, plotList = pcall(function() return targets[UnitOperationResults.PLOTS] end) end
-- An unreadable list (error, nil, or no PLOTS) is not the same as an empty one
local listRead = okT and okP and type(plotList) == "table"
if listRead then
    for _, idx in ipairs(plotList) do
        local bx, by = idx % W, math.floor(idx / W)
        if idx == tIdx then valid = true end
        bases[#bases + 1] = {{ d = Map.GetPlotDistance(bx, by, {tx}, {ty}), x = bx, y = by, name = civmcpBaseName(bx, by) }}
    end
end
if listRead and not valid then
    table.sort(bases, function(a, b) return a.d < b.d end)
    local near = {{}}
    for i = 1, math.min(5, #bases) do
        local b = bases[i]
        near[#near + 1] = b.name .. " (" .. b.x .. "," .. b.y .. ") " .. b.d .. " tiles"
    end
    local tail = #near > 0 and table.concat(near, "; ") or "none in reach of this unit"
    {_bail_lua(f'"ERR:NOT_A_BASE|({tx},{ty}) is not a base " .. ut .. " can rebase to. Nearest valid bases: " .. tail .. "."')}
end
local params = {{}}
params[UnitOperationTypes.PARAM_X] = {tx}
params[UnitOperationTypes.PARAM_Y] = {ty}
if not UnitManager.CanStartOperation(unit, UnitOperationTypes.REBASE, nil, params) then
    if listRead then
        {_bail_lua(f'"ERR:REBASE_BLOCKED|" .. ut .. " cannot rebase to ({tx},{ty}) now; the game refuses it (no moves left, or the base is full)."')}
    end
    {_bail_lua(f'"ERR:REBASE_BLOCKED|" .. ut .. " cannot rebase to ({tx},{ty}) now; the game refuses it (no moves left, or the base is full). The game did not list its bases, so this is the targeted check alone."')}
end
local fx, fy = unit:GetX(), unit:GetY()
UnitManager.RequestOperation(unit, UnitOperationTypes.REBASE, params)
print("OK:REBASE|" .. ut .. " from (" .. fx .. "," .. fy .. ") to ({tx},{ty})|from:" .. fx .. "," .. fy)
print("{SENTINEL}")
"""


def build_suzerain_check_query(x: int, y: int) -> str:
    """InGame: is the owner of tile (x, y) a city-state we are suzerain of.

    Prints ``SUZERAIN|1|<civ>`` or ``SUZERAIN|0``.
    """
    px = lua_int(x, "x")
    py = lua_int(y, "y")
    return f"""
local me = Game.GetLocalPlayer()
local plot = Map.GetPlot({px}, {py})
local owner = plot and plot:GetOwner() or -1
local suz = false
if owner >= 0 and owner ~= me then
    pcall(function() suz = (Players[owner]:GetInfluence():GetSuzerain() == me) end)
end
local civName = "player " .. owner
pcall(function() civName = Locale.Lookup(PlayerConfigurations[owner]:GetCivilizationShortDescription()) end)
print("SUZERAIN|" .. (suz and "1" or "0") .. "|" .. civName)
print("{SENTINEL}")
"""


def parse_suzerain_check(lines: list[str]) -> str | None:
    """Civ name when SUZERAIN|1, else None."""
    for line in lines:
        if line.startswith("SUZERAIN|1|"):
            return line.split("|", 2)[2]
    return None


def suzerain_border_reason(civ_name: str) -> str:
    return (
        f"city-state territory ({civ_name}) - we are its suzerain, so its borders "
        "are not the block; check the path (terrain, stacking, zone of control)"
    )


def parse_blocked_diagnostic(lines: list[str]) -> str:
    """Extract human-readable block reason from diagnostic Lua output."""
    for line in lines:
        if line.startswith("DIAG|"):
            parts = line.split("|", 2)
            if len(parts) >= 3:
                return parts[2]
    return "unit did not move — impassable terrain, border, or no path"


def build_combat_estimate_query(
    unit_index: int, target_x: int, target_y: int, melee: bool = False
) -> str:
    """InGame context: gather combat stats for damage estimation (no attack executed).

    Includes: base CS, promotions, fortification, terrain (hills, forest/jungle),
    river defense, marsh/floodplains, flanking and support (Military Tradition).
    With ``melee`` the estimate uses the melee strength (Combat), even for a dual unit.
    """
    lua_melee = "true" if melee else "false"
    return f"""
{_lua_get_unit(unit_index)}
{_LUA_AIR_DISTRICT}
local ux, uy = unit:GetX(), unit:GetY()
local dist = Map.GetPlotDistance(ux, uy, {target_x}, {target_y})
local meleeOnly = {lua_melee}
local unitInfo = GameInfo.Units[unit:GetType()]
local attType = unitInfo and unitInfo.UnitType or "UNKNOWN"
local attCS = unitInfo and unitInfo.Combat or 0
-- Siege units carry their ranged strength in Bombard (RangedCombat is 0)
local attRS = math.max(unitInfo and unitInfo.RangedCombat or 0, unitInfo and unitInfo.Bombard or 0)
local isAirUnit = unitInfo ~= nil and unitInfo.Domain == "DOMAIN_AIR"
-- Ranged and bombard units shoot adjacent targets too, with no return fire
local isRanged = isAirUnit or (attRS > 0 and not meleeOnly)
local effAttCS = (isRanged and attRS > 0) and attRS or attCS
{_LUA_LIVE_UNIT}
-- Find defender (a dead unit record does not count)
local enemy, _, ghostCount = civmcpFindDefender({target_x}, {target_y})
-- A religious attacker fights the religious unit on the tile (theological combat)
local religiousAttacker = unitInfo ~= nil and (unitInfo.ReligiousStrength or 0) > 0
{_melee_request_check()}
if religiousAttacker then enemy, _, ghostCount = civmcpFindReligious({target_x}, {target_y}, unit) end
-- An enemy city or district with garrison HP is what the attack fights, not the unit garrisoned in it
local cityOwner, cityObj, cityDist = nil, nil, nil
if not religiousAttacker then
    cityOwner, cityObj, cityDist = civmcpEnemyDistrictAt({target_x}, {target_y})
    if cityDist ~= nil then
        local _, cityGarMax = civmcpGarrisonOf(cityDist, DefenseTypes.DISTRICT_GARRISON)
        if cityGarMax <= 0 then cityDist = nil end
    end
end
if cityDist ~= nil then
    if cityOwner ~= 63 and not Players[me]:GetDiplomacy():IsAtWarWith(cityOwner) then
        local ownerCfg = PlayerConfigurations[cityOwner]
        local ownerName = ownerCfg and Locale.Lookup(ownerCfg:GetCivilizationDescription()) or ("player " .. cityOwner)
        {_bail_lua(f'"ERR:NOT_AT_WAR|Cannot attack the city or district at ({target_x},{target_y}): you are at peace with " .. ownerName .. ". Declare war first."')}
    end
    local dInfo = GameInfo.Districts[cityDist:GetType()]
    local dType = dInfo and dInfo.DistrictType or "DISTRICT"
    local cName = (Locale.Lookup(cityObj:GetName()):gsub("|", "/"))
    local gHP, gMax = civmcpGarrisonOf(cityDist, DefenseTypes.DISTRICT_GARRISON)
    local wHP, wMax = civmcpGarrisonOf(cityDist, DefenseTypes.DISTRICT_OUTER)
    local defStr = -1
    pcall(function() defStr = cityDist:GetDefenseStrength() end)
    -- A ram next to the attacker gives melee full wall damage; a siege tower bypasses the walls
    local function civmcpIsType(info, name) return info ~= nil and info.UnitType == name end
    local ram, tower = civmcpIsType(unitInfo, "UNIT_BATTERING_RAM"), civmcpIsType(unitInfo, "UNIT_SIEGE_TOWER")
    -- The attacker's own tile counts too: support units stack with the attacker
    local function civmcpScanSupport(px, py)
        local here = Map.GetUnitsAt(px, py)
        if here then
            for adjU in here:Units() do
                if adjU:GetOwner() == me then
                    local ai = GameInfo.Units[adjU:GetType()]
                    if civmcpIsType(ai, "UNIT_BATTERING_RAM") then ram = true end
                    if civmcpIsType(ai, "UNIT_SIEGE_TOWER") then tower = true end
                end
            end
        end
    end
    pcall(function()
        civmcpScanSupport(ux, uy)
        for dir = 0, DirectionTypes.NUM_DIRECTION_TYPES - 1 do
            local adjPlot = Map.GetAdjacentPlot(ux, uy, dir)
            if adjPlot then civmcpScanSupport(adjPlot:GetX(), adjPlot:GetY()) end
        end
    end)
    local isSiege = (unitInfo and (unitInfo.Bombard or 0) > 0) and 1 or 0
    local myHPc = unit:GetMaxDamage() - unit:GetDamage()
    -- A unit with a ranged attack shoots the city even from an adjacent tile
    local cityRanged = isRanged or (attRS > 0 and not meleeOnly)
    local cityCS = (cityRanged and attRS > 0) and attRS or effAttCS
    print("CITY_ESTIMATE|" .. attType .. "|" .. dType .. "|" .. cName .. "|" .. cityCS .. "|" .. (cityRanged and "1" or "0") .. "|" .. isSiege .. "|" .. (isAirUnit and "1" or "0") .. "|" .. (ram and "1" or "0") .. "|" .. (tower and "1" or "0") .. "|" .. defStr .. "|" .. wHP .. "|" .. wMax .. "|" .. gHP .. "|" .. gMax .. "|" .. myHPc)
    print("{SENTINEL}"); return
end
if enemy == nil then
    if religiousAttacker then {_bail(f"ERR:NO_ENEMY|No rival-religion religious unit at ({target_x},{target_y}); religious units can only attack religious units of another religion (war is not needed).")} end
    if ghostCount > 0 then {_bail(f"ERR:NO_ENEMY|No live hostile unit at ({target_x},{target_y}): the game still lists a dead unit record there.")} end
    {_bail(f"ERR:NO_ENEMY|No hostile unit at ({target_x},{target_y})")}
end
-- Check diplomatic status — estimates for units at peace are misleading
local enemyOwner = enemy:GetOwner()
if enemyOwner ~= 63 and not religiousAttacker then
    local pDiplo = Players[me]:GetDiplomacy()
    if not pDiplo:IsAtWarWith(enemyOwner) then
        local ownerCfg = PlayerConfigurations[enemyOwner]
        local ownerName = ownerCfg and Locale.Lookup(ownerCfg:GetCivilizationDescription()) or ("player " .. enemyOwner)
        local eInfo2 = GameInfo.Units[enemy:GetType()]
        local eName = eInfo2 and eInfo2.UnitType or "UNKNOWN"
        {_bail_lua('"ERR:NOT_AT_WAR|Cannot attack " .. eName .. " — you are at peace with " .. ownerName .. ". Declare war first."')}
    end
end
local eInfo = GameInfo.Units[enemy:GetType()]
local defType = eInfo and eInfo.UnitType or "UNKNOWN"
local defCS = eInfo and eInfo.Combat or 0
local enemyHP = enemy:GetMaxDamage() - enemy:GetDamage()
local myHP = unit:GetMaxDamage() - unit:GetDamage()
-- Theological combat: religious strength, no terrain or fortify bonuses; the engine sim has the real damage
if religiousAttacker then
    local attRel = unitInfo.ReligiousStrength or 0
    local defRel = eInfo and eInfo.ReligiousStrength or 0
    {_LUA_COMBAT_SIM}
    print("ESTIMATE|" .. attType .. "|" .. defType .. "|" .. attRel .. "|" .. defRel .. "|0|theological combat (religious strength, no terrain bonus)|" .. myHP .. "|" .. enemyHP .. "|" .. sim)
    print("{SENTINEL}"); return
end
-- Land melee units cannot attack embarked or naval units
if attRS == 0 and unitInfo and unitInfo.Domain == "DOMAIN_LAND" then
    local onWater = false
    local wp = Map.GetPlot({target_x}, {target_y})
    if wp then pcall(function() onWater = wp:IsWater() end) end
    if onWater then
        {_bail_lua(f'"ERR:CANNOT_ATTACK_EMBARKED|" .. defType .. " at ({target_x},{target_y}) is on water (embarked or a ship); a land melee unit cannot attack it."')}
    end
end
-- Requirement data from the ruleset, indexed once, so promotion modifiers
-- apply only when their SubjectRequirementSet holds for this fight.
local tgtPlot = Map.GetPlot({target_x}, {target_y})
local setTypes, setReqs, reqRows, reqArgs = {{}}, {{}}, {{}}, {{}}
local reqDataOk = pcall(function()
    for r in GameInfo.RequirementSets() do setTypes[r.RequirementSetId] = r.RequirementSetType end
    for r in GameInfo.RequirementSetRequirements() do
        local t = setReqs[r.RequirementSetId]
        if not t then t = {{}}; setReqs[r.RequirementSetId] = t end
        table.insert(t, r.RequirementId)
    end
    for r in GameInfo.Requirements() do reqRows[r.RequirementId] = r end
    for a in GameInfo.RequirementArguments() do
        local t = reqArgs[a.RequirementId]
        if not t then t = {{}}; reqArgs[a.RequirementId] = t end
        t[a.Name] = a.Value
    end
end)
local function unitRow(u)
    return GameInfo.Units[u:GetType()]
end
-- Three-valued: true, false, or nil when the requirement type is not modelled
local setMet
local function reqMet(reqId, ctx, depth)
    local r = reqRows[reqId]
    if not r or depth > 6 then return nil end
    local a = reqArgs[reqId] or {{}}
    local rt = r.RequirementType
    local v = nil
    if rt == "REQUIREMENT_PLAYER_IS_ATTACKING" then
        v = ctx.attacking
    elseif rt == "REQUIREMENT_COMBAT_TYPE_MATCHES" then
        if a.CombatType == "COMBAT_RANGED" then v = ctx.ranged
        elseif a.CombatType == "COMBAT_MELEE" then v = not ctx.ranged end
    elseif rt == "REQUIREMENT_REQUIREMENTSET_IS_MET" then
        v = setMet(a.RequirementSetId, ctx, depth + 1)
    elseif rt == "REQUIREMENT_PLOT_HAS_ANY_DISTRICT" then
        -- Combat plot is the defender's tile; a unit in the open has none
        if tgtPlot then
            local ok, d = pcall(function() return tgtPlot:GetDistrictType() end)
            if ok and d ~= nil then v = (d >= 0) end
        end
    elseif rt == "REQUIREMENT_OPPONENT_UNIT_PROMOTION_CLASS_MATCHES" then
        local row = unitRow(ctx.opponent)
        if row then v = (row.PromotionClass == a.UnitPromotionClass) end
    elseif rt == "REQUIREMENT_UNIT_PROMOTION_CLASS_MATCHES" then
        local row = unitRow(ctx.subject)
        if row then v = (row.PromotionClass == a.UnitPromotionClass) end
    elseif rt == "REQUIREMENT_OPPONENT_UNIT_DOMAIN_MATCHES" then
        local row = unitRow(ctx.opponent)
        if row then v = (row.Domain == a.UnitDomain) end
    elseif rt == "REQUIREMENT_PLOT_IS_HILLS" then
        local sp = Map.GetPlot(ctx.subject:GetX(), ctx.subject:GetY())
        if sp then v = sp:IsHills() end
    end
    if v ~= nil and (r.Inverse == true or r.Inverse == 1) then v = not v end
    return v
end
setMet = function(setId, ctx, depth)
    local reqs = setReqs[setId]
    if not reqs then return nil end
    local isAny = (setTypes[setId] == "REQUIREMENTSET_TEST_ANY")
    local sawNil = false
    for _, rid in ipairs(reqs) do
        local v = reqMet(rid, ctx, depth)
        if v == nil then sawNil = true
        elseif isAny and v then return true
        elseif (not isAny) and (not v) then return false end
    end
    if sawNil then return nil end
    return not isAny
end
-- Build promotion -> CS bonus lookup table
local promoBonuses = {{}}
pcall(function()
    local modArgs = {{}}
    for arg in GameInfo.ModifierArguments() do
        if arg.Name == "Amount" then modArgs[arg.ModifierId] = tonumber(arg.Value) or 0 end
    end
    for pm in GameInfo.UnitPromotionModifiers() do
        local mod = GameInfo.Modifiers[pm.ModifierId]
        if mod and mod.ModifierType == "MODIFIER_UNIT_ADJUST_COMBAT_STRENGTH" then
            local val = modArgs[pm.ModifierId] or 0
            if val ~= 0 then
                if not promoBonuses[pm.UnitPromotionType] then
                    promoBonuses[pm.UnitPromotionType] = {{}}
                end
                table.insert(promoBonuses[pm.UnitPromotionType], {{
                    amount = val,
                    name = pm.ModifierId,
                    reqSet = mod.SubjectRequirementSetId
                }})
            end
        end
    end
end)
-- Sum promotion bonuses for a unit in this fight. Modifiers whose conditions
-- fail (wrong role, combat type, or target) are dropped; unmodelled
-- requirement types still apply and are tagged "unverified".
local function getPromoBonuses(u, ctx)
    local total = 0
    local parts = {{}}
    local exp = u:GetExperience()
    for promoType, infos in pairs(promoBonuses) do
        local promoRow = GameInfo.UnitPromotions[promoType]
        if promoRow then
            local ok, has = pcall(function() return exp:HasPromotion(promoRow.Index) end)
            if ok and has then
                for _, info in ipairs(infos) do
                    local met = true
                    if info.reqSet then
                        if reqDataOk then met = setMet(info.reqSet, ctx, 0) else met = nil end
                    end
                    if met ~= false then
                        total = total + info.amount
                        local short = info.name:gsub("MODIFIER_", "")
                        local tag = (met == nil) and " (unverified)" or ""
                        table.insert(parts, short .. " " .. (info.amount > 0 and "+" or "") .. info.amount .. tag)
                    end
                end
            end
        end
    end
    return total, parts
end
-- Gather modifiers
local mods = {{}}
local defModTotal = 0
local attModTotal = 0
-- Attacker promotion bonuses
local attPromoBonus, attPromoMods = getPromoBonuses(unit, {{ subject = unit, opponent = enemy, attacking = true, ranged = isRanged }})
if attPromoBonus ~= 0 then
    attModTotal = attModTotal + attPromoBonus
    for _, m in ipairs(attPromoMods) do table.insert(mods, "att " .. m) end
end
-- Defender promotion bonuses
local defPromoBonus, defPromoMods = getPromoBonuses(enemy, {{ subject = enemy, opponent = unit, attacking = false, ranged = isRanged }})
if defPromoBonus ~= 0 then
    defModTotal = defModTotal + defPromoBonus
    for _, m in ipairs(defPromoMods) do table.insert(mods, "def " .. m) end
end
-- Defender fortified?
local ok1, ft = pcall(function() return enemy:GetFortifyTurns() end)
if ok1 and ft and ft > 0 then
    local bonus = math.min(ft * 3, 6)
    table.insert(mods, "fortified +" .. bonus)
    defModTotal = defModTotal + bonus
end
-- Defender on hills?
if tgtPlot and tgtPlot:IsHills() then
    table.insert(mods, "hills +3")
    defModTotal = defModTotal + 3
end
-- Feature defense from GameInfo (forest/jungle +3, marsh/floodplains -2), with fallbacks
if tgtPlot then
    local feat = tgtPlot:GetFeatureType()
    if feat >= 0 then
        local fInfo = GameInfo.Features[feat]
        local fallbacks = {{
            FEATURE_FOREST = 3, FEATURE_JUNGLE = 3, FEATURE_MARSH = -2,
            FEATURE_FLOODPLAINS = -2, FEATURE_FLOODPLAINS_GRASSLAND = -2,
            FEATURE_FLOODPLAINS_PLAINS = -2,
        }}
        if fInfo then
            local fv = fInfo.DefenseModifier
            if fv == nil then fv = fallbacks[fInfo.FeatureType] end
            if fv and fv ~= 0 then
                table.insert(mods, fInfo.FeatureType:gsub("FEATURE_",""):lower() .. " " .. (fv > 0 and "+" or "") .. fv)
                defModTotal = defModTotal + fv
            end
        end
    end
end
-- River defense: defender gets +5 against melee attacking across a river
if not isRanged and tgtPlot then
    local attPlot = Map.GetPlot(ux, uy)
    if attPlot and tgtPlot:IsRiverCrossingToPlot(attPlot) then
        table.insert(mods, "river +5")
        defModTotal = defModTotal + 5
    end
end
-- Flanking and support need the Military Tradition civic (barbs/city-states may lack a civics tree)
local milTrad = GameInfo.Civics["CIVIC_MILITARY_TRADITION"]
local function hasMilTrad(pid)
    if not milTrad then return false end
    local ok, has = pcall(function() return Players[pid]:GetCulture():HasCivic(milTrad.Index) end)
    return ok and has == true
end
-- Flanking: adjacent friendly land melee units (not ranged/recon/support/civilian), excluding attacker
local flankBonus = 0
if not isRanged and hasMilTrad(me) then
    for dir = 0, DirectionTypes.NUM_DIRECTION_TYPES - 1 do
        local adjPlot = Map.GetAdjacentPlot({target_x}, {target_y}, dir)
        if adjPlot and not (adjPlot:GetX() == ux and adjPlot:GetY() == uy) then
            local adjUnits = Map.GetUnitsAt(adjPlot:GetX(), adjPlot:GetY())
            if adjUnits then
                for adjU in adjUnits:Units() do
                    if adjU:GetOwner() == me then
                        local adjInfo = GameInfo.Units[adjU:GetType()]
                        if adjInfo and (adjInfo.Combat or 0) > 0
                            and (adjInfo.RangedCombat or 0) == 0
                            and adjInfo.FormationClass == "FORMATION_CLASS_LAND_COMBAT"
                            and adjInfo.PromotionClass ~= "PROMOTION_CLASS_RECON" then
                            flankBonus = flankBonus + 2
                        end
                    end
                end
            end
        end
    end
    if flankBonus > 0 then
        table.insert(mods, "flank +" .. flankBonus)
        attModTotal = attModTotal + flankBonus
    end
end
-- Support: defender's adjacent friendlies (defender's owner needs Military Tradition)
local supportBonus = 0
if not isRanged and hasMilTrad(enemy:GetOwner()) then
    local enemyOwner = enemy:GetOwner()
    for dir = 0, DirectionTypes.NUM_DIRECTION_TYPES - 1 do
        local adjPlot = Map.GetAdjacentPlot({target_x}, {target_y}, dir)
        if adjPlot then
            local adjUnits = Map.GetUnitsAt(adjPlot:GetX(), adjPlot:GetY())
            if adjUnits then
                for adjU in adjUnits:Units() do
                    if adjU:GetOwner() == enemyOwner and adjU ~= enemy then
                        local adjInfo = GameInfo.Units[adjU:GetType()]
                        if adjInfo and (adjInfo.Combat or 0) > 0 then
                            supportBonus = supportBonus + 2
                        end
                    end
                end
            end
        end
    end
    if supportBonus > 0 then
        table.insert(mods, "support +" .. supportBonus)
        defModTotal = defModTotal + supportBonus
    end
end
local effDefCS = defCS + defModTotal
effAttCS = effAttCS + attModTotal
-- The game's own combat sim (attCS,defCS,dmgToDef,dmgToAtt); empty when it refuses or is missing
{_LUA_COMBAT_SIM}
print("ESTIMATE|" .. attType .. "|" .. defType .. "|" .. effAttCS .. "|" .. effDefCS .. "|" .. (isRanged and "1" or "0") .. "|" .. table.concat(mods, ";") .. "|" .. myHP .. "|" .. enemyHP .. "|" .. sim)
print("{SENTINEL}")
"""


def _damage_range(diff: float) -> tuple[int, int, int]:
    """Return (min, avg, max) combat damage for a CS difference."""
    scale = math.exp(0.04 * diff)
    lo, avg, hi = (max(1, round(b * scale)) for b in (24, 30, 36))
    return lo, avg, hi


def parse_combat_estimate(
    lines: list[str], att_cs: int, def_cs: int
) -> CombatEstimate | None:
    """Parse ESTIMATE line and compute damage using Civ 6 formula."""
    for line in lines:
        if line.startswith("ESTIMATE|"):
            p = line.split("|")
            if len(p) < 9:
                return None
            eff_att = int(p[3])
            eff_def = int(p[4])
            is_ranged = p[5] == "1"
            mods = [m for m in p[6].split(";") if m]
            my_hp = int(p[7])
            enemy_hp = int(p[8])
            sim = _parse_combat_sim(p[9]) if len(p) > 9 else None
            # Civ 6: (24 + rand 0..12) * e^(0.04 * CS diff), min 1
            if eff_att > 0 and eff_def > 0:
                dmg_to_def = _damage_range(eff_att - eff_def)
                dmg_to_att = (
                    (0, 0, 0) if is_ranged else _damage_range(eff_def - eff_att)
                )
            else:
                dmg_to_def = dmg_to_att = (0, 0, 0)
            return CombatEstimate(
                attacker_type=p[1],
                defender_type=p[2],
                attacker_cs=eff_att,
                defender_cs=eff_def,
                is_ranged=is_ranged,
                modifiers=mods,
                est_damage_to_defender=dmg_to_def[1],
                est_damage_to_attacker=dmg_to_att[1],
                damage_to_defender_range=(dmg_to_def[0], dmg_to_def[2]),
                damage_to_attacker_range=(dmg_to_att[0], dmg_to_att[2]),
                defender_hp=enemy_hp,
                attacker_hp=my_hp,
                sim=sim,
            )
    return None


def parse_city_combat_estimate(lines: list[str]) -> CityCombatEstimate | None:
    """Parse the CITY_ESTIMATE line (an attack on a city or district), or None."""
    for line in lines:
        if not line.startswith("CITY_ESTIMATE|"):
            continue
        p = line.split("|")
        if len(p) != 16:
            return None
        try:
            return CityCombatEstimate(
                attacker_type=p[1],
                district_type=p[2],
                city_name=p[3],
                attacker_cs=round(float(p[4])),
                is_ranged=p[5] == "1",
                is_siege=p[6] == "1",
                is_air=p[7] == "1",
                ram_adjacent=p[8] == "1",
                tower_adjacent=p[9] == "1",
                defense_strength=round(float(p[10])),
                walls_hp=round(float(p[11])),
                walls_max=round(float(p[12])),
                garrison_hp=round(float(p[13])),
                garrison_max=round(float(p[14])),
                attacker_hp=round(float(p[15])),
            )
        except ValueError:
            return None
    return None


def _parse_combat_sim(field: str) -> CombatSim | None:
    """ "attCS,defCS,dmgToDef,dmgToAtt" from the engine sim, or None."""
    try:
        a_cs, d_cs, dmg_d, dmg_a = (round(float(v)) for v in field.split(","))
    except ValueError:
        return None
    return CombatSim(a_cs, d_cs, dmg_d, dmg_a)


def build_threat_scan_query() -> str:
    """GameCore: scan for foreign military units visible to the player.

    Scans all players (not just barbarians) but only reports units on tiles
    the player can currently see (PlayersVisibility:IsVisible). No arbitrary
    distance limits — fog of war is the natural filter.

    Uses GameCore context but filters by fog of war — only reports units
    on tiles the player can currently see (PlayersVisibility:IsVisible).
    Reports owner, HP, combat strength, and distance from nearest friendly position.
    """
    return """
local me = Game.GetLocalPlayer()
local pDiplo = Players[me]:GetDiplomacy()
local pVis = PlayersVisibility[me]
local myPos = {}
for _, c in Players[me]:GetCities():Members() do
    table.insert(myPos, {c:GetX(), c:GetY()})
end
for _, u in Players[me]:GetUnits():Members() do
    local ux, uy = u:GetX(), u:GetY()
    if ux ~= -9999 then table.insert(myPos, {ux, uy}) end
end
local found = false
for pid = 0, 63 do
    if pid ~= me and Players[pid] and Players[pid]:IsAlive() then
        local isMajor = Players[pid]:IsMajor()
        local isBarbarian = (pid == 63)
        -- Skip city-state units unless we're at war with them
        if not isMajor and not isBarbarian and not pDiplo:IsAtWarWith(pid) then
            -- City-state, not at war: not a threat
        else
        local ownerName = "Barbarian"
        if pid ~= 63 then
            local cfg = PlayerConfigurations[pid]
            if cfg then ownerName = Locale.Lookup(cfg:GetCivilizationShortDescription()) end
        end
        for _, bu in Players[pid]:GetUnits():Members() do
            local bx, by = bu:GetX(), bu:GetY()
            if bx ~= -9999 and pVis:IsVisible(bx, by) then
                local uType = bu:GetType()
                if uType then
                    local entry = GameInfo.Units[uType]
                    local bcs = entry and entry.Combat or 0
                    if bcs > 0 or (entry and entry.RangedCombat and entry.RangedCombat > 0) then
                        local minDist = 999
                        for _, pos in ipairs(myPos) do
                            local d = Map.GetPlotDistance(pos[1], pos[2], bx, by)
                            if d < minDist then minDist = d end
                        end
                        local name = entry and entry.UnitType or "UNKNOWN"
                        local hp = bu:GetMaxDamage() - bu:GetDamage()
                        local brs = entry and entry.RangedCombat or 0
                        local isCS = Players[pid]:IsMajor() and "0" or "1"
                        print("THREAT|" .. pid .. "|" .. ownerName:gsub("|","/") .. "|" .. name .. "|" .. bx .. "," .. by .. "|" .. hp .. "/" .. bu:GetMaxDamage() .. "|CS:" .. bcs .. "|RS:" .. brs .. "|dist:" .. minDist .. "|cs:" .. isCS .. "|uid:" .. bu:GetID())
                        found = true
                    end
                end
            end
        end
        end -- close city-state skip if/else
    end -- close if pid alive
end -- close for pid
if not found then print("NO_THREATS") end
print("{SENTINEL}")
""".replace("{SENTINEL}", SENTINEL)


def build_friendly_players_query() -> str:
    """InGame: ids of allies and declared friends (not at war with us).

    GetDiplomaticAI is nil in GameCore, so this cannot live in the threat scan.
    """
    return """
local me = Game.GetLocalPlayer()
local pDiplo = Players[me]:GetDiplomacy()
for pid = 0, 62 do
    if pid ~= me and Players[pid] and Players[pid]:IsAlive() and Players[pid]:IsMajor()
        and not pDiplo:IsAtWarWith(pid) then
        local ok, idx = pcall(function() return Players[pid]:GetDiplomaticAI():GetDiplomaticStateIndex(me) end)
        if ok and (idx == 0 or idx == 1) then print("FRIEND|" .. pid) end
    end
end
print("{SENTINEL}")
""".replace("{SENTINEL}", SENTINEL)


def parse_friendly_players(lines: list[str]) -> set[int]:
    out: set[int] = set()
    for line in lines:
        if line.startswith("FRIEND|"):
            try:
                out.add(int(line.split("|")[1]))
            except (IndexError, ValueError):
                pass
    return out


def build_fortify_unit(unit_index: int) -> str:
    return f"""
{_lua_get_unit(unit_index)}
if unit:GetFortifyTurns() > 0 then
    print("OK:ALREADY_FORTIFIED|Fortify turns: " .. unit:GetFortifyTurns())
    print("{SENTINEL}"); return
end
if UnitManager.CanStartOperation(unit, UnitOperationTypes.FORTIFY, nil, true) then
    UnitManager.RequestOperation(unit, UnitOperationTypes.FORTIFY)
    print("OK:FORTIFIED")
else
    local sleepOp = GameInfo.UnitOperations["UNITOPERATION_SLEEP"]
    if sleepOp and UnitManager.CanStartOperation(unit, sleepOp.Hash, nil, true) then
        UnitManager.RequestOperation(unit, sleepOp.Hash)
        print("OK:SLEEPING")
    else
        {_bail("ERR:CANNOT_FORTIFY|Unit cannot fortify or sleep")}
    end
end
print("{SENTINEL}")
"""


def build_skip_unit(unit_index: int) -> str:
    """Skip a unit's turn (GameCore context — uses FinishMoves)."""
    return f"""
{_lua_get_unit_gamecore(unit_index)}
UnitManager.FinishMoves(unit)
print("OK:SKIPPED")
print("{SENTINEL}")
"""


def _exclude_lua(exclude_ids: Iterable[int]) -> str:
    """Lua table literal of unit ids to leave alone, e.g. ``{[12]=true,[40]=true}``."""
    ids = sorted({lua_int(i, "unit id") for i in exclude_ids})
    return "{" + ",".join(f"[{i}]=true" for i in ids) + "}"


def build_fortify_remaining_units(exclude_ids: Iterable[int] = ()) -> str:
    """Fortify/heal combat units with remaining moves (InGame context).

    Tries to fortify (or heal if damaged) combat units. Non-combat units
    and units that can't fortify are left for skip_remaining_units to handle.
    Units in exclude_ids are left untouched.
    """
    return """
local me = Game.GetLocalPlayer()
local excluded = EXCLUDE_TABLE
local fortified = 0
local healed = 0
local healHash = GameInfo.UnitOperations["UNITOPERATION_HEAL"] and GameInfo.UnitOperations["UNITOPERATION_HEAL"].Hash
for _, unit in Players[me]:GetUnits():Members() do
    local x = unit:GetX()
    if x ~= -9999 and unit:GetMovesRemaining() > 0 and not excluded[unit:GetID()] then
        local info = GameInfo.Units[unit:GetType()]
        local isCombat = info and info.Combat > 0
        if isCombat then
            if unit:GetDamage() > 0 and healHash then
                local ok = pcall(function()
                    if UnitManager.CanStartOperation(unit, healHash, nil, true) then
                        UnitManager.RequestOperation(unit, healHash)
                        healed = healed + 1
                    end
                end)
            else
                local ok = pcall(function()
                    if UnitManager.CanStartOperation(unit, UnitOperationTypes.FORTIFY, nil, true) then
                        UnitManager.RequestOperation(unit, UnitOperationTypes.FORTIFY)
                        fortified = fortified + 1
                    end
                end)
            end
        end
    end
end
print("OK:FORTIFIED|" .. fortified .. " fortified, " .. healed .. " healing")
print("{SENTINEL}")
""".replace("EXCLUDE_TABLE", _exclude_lua(exclude_ids)).replace("{SENTINEL}", SENTINEL)


def build_skip_remaining_units(
    exclude_ids: Iterable[int] = (),
    route_trader_ids: Iterable[int] = (),
    protect_all_traders: bool = False,
) -> str:
    """Skip all units with moves remaining (GameCore context, FinishMoves for each).

    Units in exclude_ids are left alone (still counted in ``left``). Traders on a
    trade route (route_trader_ids) keep their moves, since the game moves them in
    turn processing; protect_all_traders keeps every trader when the route read
    failed. Idle traders are skipped as usual.
    """
    return (
        """
local me = Game.GetLocalPlayer()
local excluded = EXCLUDE_TABLE
local routed = ROUTE_TABLE
local protectAll = PROTECT_ALL
local count = 0
local left = 0
local kept = 0
for _, unit in Players[me]:GetUnits():Members() do
    local x = unit:GetX()
    if x ~= -9999 and unit:GetMovesRemaining() > 0 then
        local info = GameInfo.Units[unit:GetType()]
        if excluded[unit:GetID()] then
            left = left + 1
        elseif info and info.MakeTradeRoute and (protectAll or routed[unit:GetID()]) then
            kept = kept + 1
        else
            UnitManager.FinishMoves(unit)
            count = count + 1
        end
    end
end
local msg = count .. " units"
if left > 0 then msg = msg .. ", " .. left .. " left alone (excluded)" end
if kept > 0 then
    if protectAll then
        msg = msg .. ", " .. kept .. (kept == 1 and " trader" or " traders") .. " left alone (route check failed)"
    else
        msg = msg .. ", " .. kept .. " on trade routes (not skipped)"
    end
end
print("OK:SKIPPED|" .. msg)
print("{SENTINEL}")
""".replace("EXCLUDE_TABLE", _exclude_lua(exclude_ids))
        .replace("ROUTE_TABLE", _exclude_lua(route_trader_ids))
        .replace("PROTECT_ALL", "true" if protect_all_traders else "false")
        .replace("{SENTINEL}", SENTINEL)
    )


def build_auto_skip_units(
    route_trader_ids: Iterable[int] = (), protect_all_traders: bool = False
) -> str:
    """Clears end_turn's ENDTURN_BLOCKING_UNITS blocker (GameCore context).

    When no unit has moves left, FinishMoves every unit and print AUTO_SKIPPED;
    otherwise print UNITS_NEED_ORDERS. Traders protected as in
    build_skip_remaining_units are neither counted nor touched.
    """
    return (
        """
local me = Game.GetLocalPlayer()
local routed = ROUTE_TABLE
local protectAll = PROTECT_ALL
local function protected(u)
    if not (protectAll or routed[u:GetID()]) then return false end
    local info = GameInfo.Units[u:GetType()]
    return (info and info.MakeTradeRoute) and true or false
end
local anyMoves = false
for _, u in Players[me]:GetUnits():Members() do
    if u:GetX() ~= -9999 and u:GetMovesRemaining() > 0 and not protected(u) then
        anyMoves = true
        break
    end
end
if anyMoves then
    print("UNITS_NEED_ORDERS")
else
    for _, u in Players[me]:GetUnits():Members() do
        if u:GetX() ~= -9999 and not protected(u) then UnitManager.FinishMoves(u) end
    end
    print("AUTO_SKIPPED")
end
print("{SENTINEL}")
""".replace("ROUTE_TABLE", _exclude_lua(route_trader_ids))
        .replace("PROTECT_ALL", "true" if protect_all_traders else "false")
        .replace("{SENTINEL}", SENTINEL)
    )


def build_our_units_list() -> str:
    """InGame: our units as ``UNIT|id|type|x|y|moves|military|awake|full_moves`` rows, then ``UNITEND|count``.

    military is 1 when Combat or RangedCombat is above 0 (as snapshot's _is_mil).
    awake is 0 when the unit has an order (fortify, sleep, sentry, hold, heal).
    It defaults to 1 when the activity can't be read.
    full_moves is 1 when the unit has all its moves, so it hasn't been moved yet.
    """
    return """
local me = Game.GetLocalPlayer()
local n = 0
for _, u in Players[me]:GetUnits():Members() do
    local info = GameInfo.Units[u:GetType()]
    local ut = info and info.UnitType or "UNKNOWN"
    local cs = info and info.Combat or 0
    local rs = info and info.RangedCombat or 0
    local mil = (cs > 0 or rs > 0) and 1 or 0
    local full = 0
    if u:GetMovesRemaining() >= u:GetMaxMoves() then full = 1 end
    local awake = 1
    if ActivityTypes ~= nil and ActivityTypes.ACTIVITY_AWAKE ~= nil then
        local ok, act = pcall(function() return UnitManager.GetActivityType(u) end)
        if ok and act ~= nil then awake = (act == ActivityTypes.ACTIVITY_AWAKE) and 1 or 0 end
    end
    print("UNIT|" .. u:GetID() .. "|" .. ut .. "|" .. u:GetX() .. "|" .. u:GetY() .. "|" .. u:GetMovesRemaining() .. "|" .. mil .. "|" .. awake .. "|" .. full)
    n = n + 1
end
print("UNITEND|" .. n)
print("{SENTINEL}")
""".replace("{SENTINEL}", SENTINEL)


class OwnedUnit(NamedTuple):
    unit_id: int
    unit_type: str
    x: int
    y: int
    moves: float
    military: bool
    awake: bool
    full_moves: bool


def parse_our_units(lines: list[str]) -> list[OwnedUnit]:
    """Our units from build_our_units_list; ValueError unless UNITEND confirms the count."""
    units: list[OwnedUnit] = []
    end: int | None = None
    for line in lines:
        p = line.split("|")
        if p[0] == "UNIT" and len(p) == 9:
            units.append(
                OwnedUnit(
                    int(p[1]),
                    p[2],
                    int(p[3]),
                    int(p[4]),
                    float(p[5]),
                    p[6] == "1",
                    p[7] == "1",
                    p[8] == "1",
                )
            )
        elif p[0] == "UNITEND" and len(p) == 2:
            end = int(p[1])
    if end is None or end != len(units):
        raise ValueError(f"unit list incomplete ({len(units)} units, end {end})")
    return units


def build_automate_explore(unit_index: int) -> str:
    """Automate a unit's exploration (InGame context).

    Refuses while visible hostile military (at war or barbarian) is within 4 tiles: auto-explore
    walks units into them. The refusal lists the units and their tiles.
    """
    return f"""
{_lua_get_unit(unit_index)}
{_LUA_LIVE_UNIT}
-- Every unit of every player, with no coordinate box: the map wraps and hex distance is not a square
local function civmcpAllUnits()
    local out = {{}}
    for pid = 0, 63 do
        pcall(function()
            local p = Players[pid]
            if p:IsAlive() then
                for _, m in p:GetUnits():Members() do out[#out + 1] = m end
            end
        end)
    end
    return out
end
local hostileNear = {{}}
local vis = PlayersVisibility[me]
local ux, uy = unit:GetX(), unit:GetY()
for _, other in ipairs(civmcpAllUnits()) do
    local oOwner = other:GetOwner()
    local oi = GameInfo.Units[other:GetType()]
    local ox, oy = other:GetX(), other:GetY()
    if ox >= 0 and oOwner ~= me and oi and ((oi.Combat or 0) > 0 or (oi.RangedCombat or 0) > 0) and not civmcpIsReligious(other) and civmcpAtWarWith(oOwner) and Map.GetPlotDistance(ux, uy, ox, oy) <= 4 then
        local seen = true
        if vis then pcall(function() seen = vis:IsVisible(ox, oy) end) end
        if seen then
            hostileNear[#hostileNear + 1] = oi.UnitType .. " at (" .. ox .. "," .. oy .. ")"
        end
    end
end
if #hostileNear > 0 then
    {_bail_lua('"ERR:HOSTILE_NEAR|Not automated: hostile military within 4 tiles (" .. table.concat(hostileNear, "; ") .. "). Auto-explore walks into them; move this unit by hand."')}
end
local hash = GameInfo.UnitOperations["UNITOPERATION_AUTOMATE_EXPLORE"].Hash
if not UnitManager.CanStartOperation(unit, hash, nil, nil) then
    {_bail("ERR:CANNOT_AUTOMATE|Unit cannot auto-explore")}
end
UnitManager.RequestOperation(unit, hash, {{}})
print("OK:AUTOMATED|" .. unit:GetX() .. "," .. unit:GetY())
print("{SENTINEL}")
"""


def build_heal_unit(unit_index: int) -> str:
    """Fortify until healed (InGame context). Distinct from plain fortify."""
    return f"""
{_lua_get_unit(unit_index)}
local hp = unit:GetMaxDamage() - unit:GetDamage()
local maxHP = unit:GetMaxDamage()
if hp >= maxHP then {_bail_lua('"ERR:FULL_HP|Unit already at full health (" .. hp .. "/" .. maxHP .. ")"')} end
local healHash = GameInfo.UnitOperations["UNITOPERATION_HEAL"].Hash
if UnitManager.CanStartOperation(unit, healHash, nil, nil) then
    UnitManager.RequestOperation(unit, healHash, {{}})
    print("OK:HEALING|HP:" .. hp .. "/" .. maxHP)
else
    {_bail("ERR:CANNOT_HEAL|Unit cannot fortify-until-healed")}
end
print("{SENTINEL}")
"""


def build_alert_unit(unit_index: int) -> str:
    """Put unit on alert — sleeps but auto-wakes when enemy enters sight (InGame context)."""
    return f"""
{_lua_get_unit(unit_index)}
if UnitManager.CanStartOperation(unit, UnitOperationTypes.ALERT, nil, nil) then
    UnitManager.RequestOperation(unit, UnitOperationTypes.ALERT, {{}})
    print("OK:ALERT|" .. unit:GetX() .. "," .. unit:GetY())
else
    {_bail("ERR:CANNOT_ALERT|Unit cannot be put on alert")}
end
print("{SENTINEL}")
"""


def build_sleep_unit(unit_index: int) -> str:
    """Put unit to sleep — stays until manually woken (InGame context)."""
    return f"""
{_lua_get_unit(unit_index)}
local sleepHash = GameInfo.UnitOperations["UNITOPERATION_SLEEP"].Hash
if UnitManager.CanStartOperation(unit, sleepHash, nil, nil) then
    UnitManager.RequestOperation(unit, sleepHash, {{}})
    print("OK:SLEEPING|" .. unit:GetX() .. "," .. unit:GetY())
else
    {_bail("ERR:CANNOT_SLEEP|Unit cannot sleep")}
end
print("{SENTINEL}")
"""


def build_delete_unit(unit_index: int) -> str:
    """Delete (disband) a unit (InGame context)."""
    return f"""
{_lua_get_unit(unit_index)}
local unitInfo = GameInfo.Units[unit:GetType()]
local uName = unitInfo and unitInfo.UnitType or "UNKNOWN"
if UnitManager.CanStartCommand(unit, UnitCommandTypes.DELETE, true) then
    UnitManager.RequestCommand(unit, UnitCommandTypes.DELETE)
    print("OK:DELETED|" .. uName .. " at " .. unit:GetX() .. "," .. unit:GetY())
else
    {_bail("ERR:CANNOT_DELETE|Unit cannot be deleted")}
end
print("{SENTINEL}")
"""


# Lua: collectReasons(res) gives the localized failure reasons of a CanStartOperation result.
_REASONS_LUA = """
local function collectReasons(res)
    local out = {}
    if res == nil then return out end
    local okList, list = pcall(function()
        local l = nil
        if UnitOperationResults ~= nil and UnitOperationResults.FAILURE_REASONS ~= nil then
            l = res[UnitOperationResults.FAILURE_REASONS]
        end
        if l == nil then l = res.FailureReasons end
        return l
    end)
    if okList and type(list) == "table" then
        for _, r in ipairs(list) do
            local ok, text = pcall(Locale.Lookup, r)
            table.insert(out, (ok and text) or tostring(r))
        end
    end
    return out
end
"""

# Lua: parkDiagnosis(x, y) names the problem tiles of the closest vertical park diamond that
# holds the Naturalist's tile. Explanation only; the game's strict check still decides.
_PARK_DIAGNOSIS_LUA = """
local function parkDiagnosis(ux, uy)
    local charmingMin = nil
    if GameInfo.AppealHousingChanges ~= nil then
        for row in GameInfo.AppealHousingChanges() do
            if row.Description == "LOC_TOOLTIP_APPEAL_CHARMING" then charmingMin = row.MinimumValue end
        end
    end
    local function step(x, y, dir)
        local p = Map.GetAdjacentPlot(x, y, dir)
        if p == nil then return nil, nil end
        return p:GetX(), p:GetY()
    end
    -- Diamond with bottom b: b, its NW and NE neighbours, and the tile above them.
    local function diamond(bx, by)
        local lx, ly = step(bx, by, DirectionTypes.DIRECTION_NORTHWEST)
        local rx, ry = step(bx, by, DirectionTypes.DIRECTION_NORTHEAST)
        if lx == nil or rx == nil then return nil end
        local tx, ty = step(lx, ly, DirectionTypes.DIRECTION_NORTHEAST)
        if tx == nil then return nil end
        return { {bx, by}, {lx, ly}, {rx, ry}, {tx, ty} }
    end
    local function issuesFor(tiles)
        local issues = {}
        local cities = {}
        for i, t in ipairs(tiles) do
            local tag = "(" .. t[1] .. "," .. t[2] .. ")"
            local plot = Map.GetPlot(t[1], t[2])
            if plot ~= nil then
                if plot:GetOwner() ~= me then table.insert(issues, tag .. " is not ours") end
                cities[i] = Cities.GetPlotPurchaseCity(plot)
                local imp = plot:GetImprovementType()
                if imp ~= nil and imp >= 0 then table.insert(issues, tag .. " has an improvement") end
                local dt = plot:GetDistrictType()
                if dt ~= nil and dt >= 0 then table.insert(issues, tag .. " has a district") end
                if plot:IsNationalPark() then table.insert(issues, tag .. " is already in a National Park") end
                local exempt = plot:IsMountain()
                local fType = plot:GetFeatureType()
                if fType ~= nil and fType >= 0 and GameInfo.Features[fType] and GameInfo.Features[fType].NaturalWonder then
                    exempt = true
                end
                if not exempt and charmingMin ~= nil then
                    local appeal = plot:GetAppeal()
                    if appeal ~= nil and appeal < charmingMin then
                        table.insert(issues, tag .. " has appeal " .. appeal .. ", below Charming (" .. charmingMin .. ")")
                    end
                end
            end
        end
        local names, counts, best, bestCount = {}, {}, nil, 0
        for i = 1, #tiles do
            if cities[i] ~= nil then
                local nm = Locale.Lookup(cities[i]:GetName())
                names[i] = nm
                counts[nm] = (counts[nm] or 0) + 1
            end
        end
        for nm, n in pairs(counts) do
            if n > bestCount then best, bestCount = nm, n end
        end
        for i, t in ipairs(tiles) do
            local tag = "(" .. t[1] .. "," .. t[2] .. ")"
            if names[i] == nil then
                table.insert(issues, tag .. " is not inside a city")
            elseif names[i] ~= best then
                table.insert(issues, tag .. " is in " .. names[i] .. " but the other tiles are in " .. best
                    .. "; all four must be in one city (swap_tile can move a tile)")
            end
        end
        return issues
    end
    local bottoms = { {ux, uy} }
    local sx, sy = step(ux, uy, DirectionTypes.DIRECTION_SOUTHEAST)
    if sx ~= nil then table.insert(bottoms, {sx, sy}) end
    local wx, wy = step(ux, uy, DirectionTypes.DIRECTION_SOUTHWEST)
    if wx ~= nil then
        table.insert(bottoms, {wx, wy})
        local bx, by = step(wx, wy, DirectionTypes.DIRECTION_SOUTHEAST)
        if bx ~= nil then table.insert(bottoms, {bx, by}) end
    end
    local bestIssues, bestBottom = nil, nil
    for _, b in ipairs(bottoms) do
        local tiles = diamond(b[1], b[2])
        if tiles ~= nil then
            local issues = issuesFor(tiles)
            if bestIssues == nil or #issues < #bestIssues then
                bestIssues, bestBottom = issues, b
            end
        end
    end
    if bestIssues == nil then return "" end
    local at = "(" .. bestBottom[1] .. "," .. bestBottom[2] .. ")"
    if #bestIssues == 0 then
        return " The closest park diamond (bottom at " .. at .. ") passes these checks, so the game's reason is all we know."
    end
    return " Closest park diamond (bottom at " .. at .. "): " .. table.concat(bestIssues, "; ") .. "."
end
"""


def _improve_adjacent_lua(improvement_name: str, target: tuple[int, int] | None) -> str:
    """Lua for an improvement that goes on a tile next to the builder (BuildOnAdjacentPlot).

    Expects ``unit``, ``me`` and ``imp`` in scope and ``adjacentImp`` set by the caller.
    Refusals list the valid adjacent tiles. Returns when it handles the order.
    Ownership is the game's call: it allows a ski resort on our city-state's mountain.
    """
    given = "true" if target is not None else "false"
    hint = (
        " (it needs a mountain that is not a volcano, in a park or next to another ski resort)"
        if improvement_name == "IMPROVEMENT_SKI_RESORT"
        else ""
    )
    tx, ty = target if target is not None else (0, 0)
    return f"""
if adjacentImp then
    {_REASONS_LUA}
    local ux, uy = unit:GetX(), unit:GetY()
    local hasTarget = {given}
    local tgtX, tgtY = {tx}, {ty}
    local neighbours = {{}}
    local valid = {{}}
    local function adjParams(x, y)
        local p = {{}}
        p[UnitOperationTypes.PARAM_X] = x
        p[UnitOperationTypes.PARAM_Y] = y
        p[UnitOperationTypes.PARAM_IMPROVEMENT_TYPE] = imp.Hash
        return p
    end
    for dir = 0, DirectionTypes.NUM_DIRECTION_TYPES - 1 do
        local adj = Map.GetAdjacentPlot(ux, uy, dir)
        if adj then
            local nx, ny = adj:GetX(), adj:GetY()
            table.insert(neighbours, {{nx, ny}})
            local okA, canA = pcall(function()
                return UnitManager.CanStartOperation(unit, UnitOperationTypes.BUILD_IMPROVEMENT_ADJACENT, nil, adjParams(nx, ny))
            end)
            if okA and canA then table.insert(valid, "(" .. nx .. "," .. ny .. ")") end
        end
    end
    local listStr = #valid > 0 and ("Valid adjacent tiles: " .. table.concat(valid, ", ")) or "No adjacent tile can take it from here"
    if not hasTarget then
        {_bail_lua(f'"ERR:TARGET_REQUIRED|{improvement_name} is built on a tile next to the builder at (" .. ux .. "," .. uy .. "). Pass target_x/target_y. " .. listStr')}
    end
    local isAdj = false
    for _, n in ipairs(neighbours) do
        if n[1] == tgtX and n[2] == tgtY then isAdj = true end
    end
    if not isAdj then
        {_bail_lua('"ERR:NOT_ADJACENT|(" .. tgtX .. "," .. tgtY .. ") is not next to the builder at (" .. ux .. "," .. uy .. "). " .. listStr')}
    end
    if unit:GetMovesRemaining() <= 0 then
        {_bail("ERR:CANNOT_IMPROVE|Builder has no moves remaining this turn")}
    end
    local params = adjParams(tgtX, tgtY)
    local canBuild, opResult = UnitManager.CanStartOperation(unit, UnitOperationTypes.BUILD_IMPROVEMENT_ADJACENT, nil, params, true)
    if not canBuild then
        local reasons = collectReasons(opResult)
        local reasonStr = #reasons > 0 and table.concat(reasons, "; ") or "the game gave no reason{hint}"
        {_bail_lua(f'"ERR:CANNOT_IMPROVE|{improvement_name} cannot go on (" .. tgtX .. "," .. tgtY .. ") from (" .. ux .. "," .. uy .. "): " .. reasonStr .. ". " .. listStr')}
    end
    UnitManager.RequestOperation(unit, UnitOperationTypes.BUILD_IMPROVEMENT_ADJACENT, params)
    print("OK:IMPROVING|{improvement_name}|" .. tgtX .. "," .. tgtY)
    print("{SENTINEL}")
    return
end
"""


def build_improve_tile(
    unit_index: int,
    improvement_name: str,
    target_x: int | None = None,
    target_y: int | None = None,
) -> str:
    """Build an improvement with a builder unit (InGame context).

    improvement_name is e.g. IMPROVEMENT_FARM, IMPROVEMENT_MINE, etc.
    With target_x/target_y the builder must already stand on that tile,
    otherwise nothing is built (NOT_AT_TARGET).
    Improvements with BuildOnAdjacentPlot (ski resort, mountain road and tunnel) go on a
    tile next to the builder: target_x/target_y is then required and must be adjacent.
    """
    lua_ident(improvement_name, "improvement")
    target = None
    target_check = ""
    if target_x is not None and target_y is not None:
        tx = lua_int(target_x, "target_x")
        ty = lua_int(target_y, "target_y")
        target = (tx, ty)
        target_check = f"""
if unit:GetX() ~= {tx} or unit:GetY() ~= {ty} then
    {_bail_lua(f'"ERR:NOT_AT_TARGET|Builder is at (" .. unit:GetX() .. "," .. unit:GetY() .. "), not ({tx},{ty}); improve skipped"')}
end"""
    return f"""
{_lua_get_unit(unit_index)}
local adjacentImp = false
if GameInfo.Improvements_XP2 ~= nil then
    for row in GameInfo.Improvements_XP2() do
        if row.ImprovementType == "{improvement_name}" and row.BuildOnAdjacentPlot then adjacentImp = true; break end
    end
end
if not adjacentImp then{target_check}
end
local imp = GameInfo.Improvements["{improvement_name}"]
if imp == nil then
    -- Feature removals (IMPROVEMENT_REMOVE_*) may not be in Improvements table.
    -- Try scanning by ImprovementType name in case indexed lookup fails.
    for row in GameInfo.Improvements() do
        if row.ImprovementType == "{improvement_name}" then imp = row; break end
    end
    if imp == nil then
        -- List all available improvements so the agent can find the correct name
        local available = {{}}
        local params0 = {{}}
        params0[UnitOperationTypes.PARAM_X] = unit:GetX()
        params0[UnitOperationTypes.PARAM_Y] = unit:GetY()
        for row in GameInfo.Improvements() do
            if row.Buildable then
                params0[UnitOperationTypes.PARAM_IMPROVEMENT_TYPE] = row.Hash
                local ok2, canBuild2 = pcall(function()
                    return UnitManager.CanStartOperation(unit, UnitOperationTypes.BUILD_IMPROVEMENT, nil, params0)
                end)
                if ok2 and canBuild2 then table.insert(available, row.ImprovementType) end
            end
        end
        local hint = #available > 0 and ". Available here: " .. table.concat(available, ", ") or ""
        {_bail_lua(f'"ERR:IMPROVEMENT_NOT_FOUND|{improvement_name} not in game database" .. hint')}
    end
end
{_improve_adjacent_lua(improvement_name, target)}
local plot = Map.GetPlot(unit:GetX(), unit:GetY())
-- Improvements the data allows outside borders (Fort, Airstrip, Mountain Tunnel) go to CanStartOperation
local outsideOk = imp.CanBuildOutsideTerritory == true or imp.CanBuildOutsideTerritory == 1
if plot:GetOwner() ~= me and not outsideOk then
    local ownerId = plot:GetOwner()
    local who = "nobody (unclaimed)"
    if ownerId >= 0 then
        who = "player " .. ownerId
        pcall(function()
            local cfg = PlayerConfigurations[ownerId]
            if cfg then who = Locale.Lookup(cfg:GetCivilizationDescription()) end
            local oc = Cities.GetPlotPurchaseCity(plot)
            if oc then who = who .. ", city " .. Locale.Lookup(oc:GetName()) end
        end)
    end
    {_bail_lua('"ERR:NOT_OWNED|Tile at " .. unit:GetX() .. "," .. unit:GetY() .. " is owned by " .. who .. ", not by us. A builder improves only tiles inside our borders."')}
end
local params = {{}}
params[UnitOperationTypes.PARAM_X] = unit:GetX()
params[UnitOperationTypes.PARAM_Y] = unit:GetY()
params[UnitOperationTypes.PARAM_IMPROVEMENT_TYPE] = imp.Hash
local tileImpIdx = plot:GetImprovementType()
local tileImpRow = tileImpIdx >= 0 and GameInfo.Improvements[tileImpIdx] or nil
-- Only the pillaged improvement itself is repaired; a different one goes through the build path below
if plot:IsImprovementPillaged() and tileImpRow and tileImpRow.ImprovementType == imp.ImprovementType then
    local repairHash = GameInfo.UnitOperations["UNITOPERATION_REPAIR"] and GameInfo.UnitOperations["UNITOPERATION_REPAIR"].Hash
    if repairHash then
        local rParams = {{}}
        rParams[UnitOperationTypes.PARAM_X] = unit:GetX()
        rParams[UnitOperationTypes.PARAM_Y] = unit:GetY()
        -- Include improvement type — REPAIR may need to know WHICH improvement to restore
        local impType = plot:GetImprovementType()
        if impType >= 0 then
            local impRow = GameInfo.Improvements[impType]
            if impRow then rParams[UnitOperationTypes.PARAM_IMPROVEMENT_TYPE] = impRow.Hash end
        end
        local canRepair, rResult = UnitManager.CanStartOperation(unit, repairHash, nil, rParams, true)
        if not canRepair then
            local reasons = {{}}
            if rResult and rResult.FailureReasons then
                for _, r in ipairs(rResult.FailureReasons) do table.insert(reasons, tostring(r)) end
            end
            local reasonStr = #reasons > 0 and " (" .. table.concat(reasons, "; ") .. ")" or ""
            {_bail_lua(f'"ERR:CANNOT_REPAIR|The engine refuses to repair the pillaged improvement at " .. unit:GetX() .. "," .. unit:GetY() .. reasonStr .. ". {improvement_name} was not built."')}
        end
        UnitManager.RequestOperation(unit, repairHash, rParams)
        print("OK:REPAIRING|{improvement_name}|" .. unit:GetX() .. "," .. unit:GetY())
        print("{SENTINEL}"); return
    end
end
if unit:GetMovesRemaining() <= 0 then
    print("ERR:CANNOT_IMPROVE|Builder has no moves remaining this turn")
    print("{SENTINEL}"); return
end
local canBuild, opResult = UnitManager.CanStartOperation(unit, UnitOperationTypes.BUILD_IMPROVEMENT, nil, params, true)
if not canBuild then
    local reasons = {{}}
    if opResult and opResult.FailureReasons then
        for _, r in ipairs(opResult.FailureReasons) do
            table.insert(reasons, tostring(r))
        end
    end
    local reasonStr = #reasons > 0 and table.concat(reasons, "; ") or "unknown reason"
    -- Add diagnostic context
    local diag = {{}}
    local charges = unit:GetBuildCharges()
    if charges <= 0 then
        table.insert(diag, "builder has 0 charges (will be consumed)")
    end
    local existImp = plot:GetImprovementType()
    if existImp >= 0 then
        local eiRow = GameInfo.Improvements[existImp]
        table.insert(diag, "tile already has " .. (eiRow and eiRow.ImprovementType or "improvement"))
    end
    local fType = plot:GetFeatureType()
    if fType >= 0 then
        local fInfo = GameInfo.Features[fType]
        local fName = fInfo and fInfo.FeatureType or "UNKNOWN"
        table.insert(diag, "tile has " .. fName .. " (use remove_feature first)")
    end
    -- List what CAN be built here
    local alts = {{}}
    for altImp in GameInfo.Improvements() do
        if altImp.Buildable and not altImp.TraitType then
            local aParams = {{}}
            aParams[UnitOperationTypes.PARAM_X] = unit:GetX()
            aParams[UnitOperationTypes.PARAM_Y] = unit:GetY()
            aParams[UnitOperationTypes.PARAM_IMPROVEMENT_TYPE] = altImp.Hash
            local ok3, canAlt = pcall(function()
                return UnitManager.CanStartOperation(unit, UnitOperationTypes.BUILD_IMPROVEMENT, nil, aParams)
            end)
            if ok3 and canAlt then table.insert(alts, altImp.ImprovementType) end
        end
    end
    if #alts > 0 then
        table.insert(diag, "can build here: " .. table.concat(alts, ", "))
    else
        table.insert(diag, "no improvements can be built on this tile")
    end
    local diagStr = #diag > 0 and ". " .. table.concat(diag, ". ") or ""
    print("ERR:CANNOT_IMPROVE|" .. reasonStr .. diagStr .. ". Builder at " .. unit:GetX() .. "," .. unit:GetY())
    print("{SENTINEL}"); return
end
UnitManager.RequestOperation(unit, UnitOperationTypes.BUILD_IMPROVEMENT, params)
print("OK:IMPROVING|{improvement_name}|" .. unit:GetX() .. "," .. unit:GetY())
print("{SENTINEL}")
"""


def build_designate_park(unit_index: int) -> str:
    """Designate a National Park on the Naturalist's tile (InGame context).

    Both the UI's loose check and the strict check (no exclusion test, with results)
    must pass, as the game's UnitPanel does. A refusal gives the game's reasons, the
    placement rule, and the problem tile in the closest park diamond when one is found.
    """
    return f"""
{_lua_get_unit(unit_index)}
local opRow = GameInfo.UnitOperations["UNITOPERATION_DESIGNATE_PARK"]
if opRow == nil then {_bail("ERR:OP_NOT_FOUND|UNITOPERATION_DESIGNATE_PARK not available")} end
local op = opRow.Hash
{_REASONS_LUA}
{_PARK_DIAGNOSIS_LUA}
local resFlag = (OperationResultsTypes ~= nil and OperationResultsTypes.NO_TARGETS) or true
local looseOk, looseRes = UnitManager.CanStartOperation(unit, op, nil, true)
local strictOk, strictRes = false, nil
if looseOk then strictOk, strictRes = UnitManager.CanStartOperation(unit, op, nil, false, resFlag) end
if not (looseOk and strictOk) then
    local reasons = collectReasons(strictRes)
    if #reasons == 0 then reasons = collectReasons(looseRes) end
    local why = #reasons > 0 and table.concat(reasons, "; ") or "the game gave no reason"
    why = (why:gsub("%.+$", ""))
    local okDiag, diag = pcall(parkDiagnosis, unit:GetX(), unit:GetY())
    if not okDiag or type(diag) ~= "string" then diag = "" end
    {_bail_lua('"ERR:CANNOT_DESIGNATE_PARK|No National Park can be designated at (" .. unit:GetX() .. "," .. unit:GetY() .. "): " .. why .. "." .. diag .. " A park is four contiguous tiles in one vertical diamond inside one city, with no improvements or districts, each a mountain, a natural wonder or Charming appeal or better."')}
end
UnitManager.RequestOperation(unit, op)
print("OK:PARK_DESIGNATED|" .. unit:GetX() .. "," .. unit:GetY())
print("{SENTINEL}")
"""


def build_remove_feature(unit_index: int) -> str:
    """Remove (chop/harvest) a feature from the tile the builder is standing on.

    Uses UNITOPERATION_REMOVE_FEATURE — works on forest, jungle, marsh.
    The game auto-detects which feature is present; no feature param needed.
    """
    return f"""
{_lua_get_unit(unit_index)}
if unit:GetMovesRemaining() <= 0 then
    {_bail("ERR:NO_MOVES|Builder has no moves remaining this turn")}
end
local plot = Map.GetPlot(unit:GetX(), unit:GetY())
local fType = plot:GetFeatureType()
if fType < 0 then
    {_bail_lua('"ERR:NO_FEATURE|No feature on tile (" .. unit:GetX() .. "," .. unit:GetY() .. ") to remove"')}
end
local fInfo = GameInfo.Features[fType]
local fName = fInfo and fInfo.FeatureType or "UNKNOWN"
local opRow = GameInfo.UnitOperations["UNITOPERATION_REMOVE_FEATURE"]
if not opRow then
    {_bail("ERR:OP_NOT_FOUND|UNITOPERATION_REMOVE_FEATURE not available")}
end
local params = {{}}
params[UnitOperationTypes.PARAM_X] = unit:GetX()
params[UnitOperationTypes.PARAM_Y] = unit:GetY()
local canStart = UnitManager.CanStartOperation(unit, opRow.Hash, nil, params, true)
if not canStart then
    {_bail_lua('"ERR:CANNOT_REMOVE|Cannot remove " .. fName .. " at (" .. unit:GetX() .. "," .. unit:GetY() .. ")"')}
end
UnitManager.RequestOperation(unit, opRow.Hash, params)
print("OK:REMOVING_FEATURE|" .. fName .. " at " .. unit:GetX() .. "," .. unit:GetY())
print("{SENTINEL}")
"""


def build_repair_improvement(unit_index: int) -> str:
    """Repair a pillaged improvement at the builder's current tile (InGame context).

    Auto-detects the pillaged improvement — no improvement name needed.
    """
    return f"""
{_lua_get_unit(unit_index)}
local ux, uy = unit:GetX(), unit:GetY()
if unit:GetMovesRemaining() <= 0 then
    {_bail("ERR:NO_MOVES|Builder has no moves remaining this turn")}
end
local plot = Map.GetPlot(ux, uy)
if not plot then {_bail("ERR:NO_PLOT|Invalid plot")} end
local impType = plot:GetImprovementType()
if impType < 0 then
    {_bail_lua('"ERR:NO_IMPROVEMENT|No improvement on tile (" .. ux .. "," .. uy .. ") to repair"')}
end
local okPil, isPillaged = pcall(function() return plot:IsImprovementPillaged() end)
if not okPil or not isPillaged then
    local impInfo = GameInfo.Improvements[impType]
    local impName = impInfo and impInfo.ImprovementType or "UNKNOWN"
    {_bail_lua('"ERR:NOT_PILLAGED|" .. impName .. " at (" .. ux .. "," .. uy .. ") is not pillaged"')}
end
local impInfo = GameInfo.Improvements[impType]
local impName = impInfo and impInfo.ImprovementType or "UNKNOWN"
local repairOp = GameInfo.UnitOperations["UNITOPERATION_REPAIR"]
if not repairOp then {_bail("ERR:OP_NOT_FOUND|UNITOPERATION_REPAIR not available")} end
local rParams = {{}}
rParams[UnitOperationTypes.PARAM_X] = ux
rParams[UnitOperationTypes.PARAM_Y] = uy
if impInfo then rParams[UnitOperationTypes.PARAM_IMPROVEMENT_TYPE] = impInfo.Hash end
local canRepair, rResult = UnitManager.CanStartOperation(unit, repairOp.Hash, nil, rParams, true)
if not canRepair then
    local reasons = {{}}
    if rResult and rResult.FailureReasons then
        for _, r in ipairs(rResult.FailureReasons) do table.insert(reasons, tostring(r)) end
    end
    local reasonStr = #reasons > 0 and " (" .. table.concat(reasons, "; ") .. ")" or ""
    {_bail_lua('"ERR:CANNOT_REPAIR|The engine refuses to repair " .. impName .. " at (" .. ux .. "," .. uy .. ")" .. reasonStr')}
end
UnitManager.RequestOperation(unit, repairOp.Hash, rParams)
print("OK:REPAIRING|" .. impName .. " at (" .. ux .. "," .. uy .. ")")
print("{SENTINEL}")
"""


def build_remove_improvement(unit_index: int) -> str:
    """Remove (demolish) an intact improvement from the builder's current tile.

    Uses UNITOPERATION_REMOVE_IMPROVEMENT. The game auto-detects which
    improvement is present; no improvement param needed. Costs one builder charge.
    """
    return f"""
{_lua_get_unit(unit_index)}
local ux, uy = unit:GetX(), unit:GetY()
if unit:GetMovesRemaining() <= 0 then
    {_bail("ERR:NO_MOVES|Builder has no moves remaining this turn")}
end
local plot = Map.GetPlot(ux, uy)
if not plot then {_bail("ERR:NO_PLOT|Invalid plot")} end
local impType = plot:GetImprovementType()
if impType < 0 then
    {_bail_lua('"ERR:NO_IMPROVEMENT|No improvement on tile (" .. ux .. "," .. uy .. ") to remove"')}
end
local impInfo = GameInfo.Improvements[impType]
local impName = impInfo and impInfo.ImprovementType or "UNKNOWN"
local opRow = GameInfo.UnitOperations["UNITOPERATION_REMOVE_IMPROVEMENT"]
if not opRow then
    {_bail("ERR:OP_NOT_FOUND|UNITOPERATION_REMOVE_IMPROVEMENT not available in this game version")}
end
local params = {{}}
params[UnitOperationTypes.PARAM_X] = ux
params[UnitOperationTypes.PARAM_Y] = uy
local canStart = UnitManager.CanStartOperation(unit, opRow.Hash, nil, params, true)
if not canStart then
    {_bail_lua('"ERR:CANNOT_REMOVE|Cannot remove " .. impName .. " at (" .. ux .. "," .. uy .. "). Builder must be on the tile with moves and charges."')}
end
UnitManager.RequestOperation(unit, opRow.Hash, params)
print("OK:REMOVING_IMPROVEMENT|" .. impName .. " at (" .. ux .. "," .. uy .. ")")
print("{SENTINEL}")
"""


# UNITCOMMAND_PROJECT_PRODUCTION hash; UnitPanel.lua uses the command row hash
# as the UnitCommandTypes value.
_LUA_PROJECT_CMD = (
    "local cmdHash = UnitCommandTypes.PROJECT_PRODUCTION or "
    '(GameInfo.UnitCommands["UNITCOMMAND_PROJECT_PRODUCTION"] or {}).Hash'
)


def build_project_production(unit_index: int) -> str:
    """InGame: spend the builder's charges on the project of the district's city.

    Royal Society dump (LOC_BUILDING_GOV_SCIENCE_DESCRIPTION: all charges,
    once per turn per city): the builder stands on a district whose city is
    building a project. CanStartCommand(u, cmd, nil, true) / RequestCommand(u,
    cmd) as in UnitPanel.lua. Prints OK:SENT|city_id|city|project|progress|
    cost|charges; the caller reads the result back.
    """
    return f"""
{_lua_get_unit(unit_index)}
{_LUA_PROJECT_CMD}
if cmdHash == nil then {_bail(UNSUPPORTED_PREFIX + "Builder project production (Royal Society) is not in this ruleset")} end
{_LUA_ROYAL_SOCIETY}
local civmcpRS = civmcpRoyalSociety(me)
if civmcpRS == false then {_bail("ERR:NO_ROYAL_SOCIETY|Builder project production needs the Royal Society (BUILDING_GOV_SCIENCE) in the Government Plaza")} end
if civmcpRS == nil then {_bail("ERR:ROYAL_SOCIETY_UNKNOWN|Could not confirm we have the Royal Society (BUILDING_GOV_SCIENCE); not dumping")} end
local ux, uy = unit:GetX(), unit:GetY()
local charges = unit:GetBuildCharges()
if charges <= 0 then {_bail("ERR:NO_CHARGES|Unit has no build charges")} end
if unit:GetMovesRemaining() <= 0 then {_bail("ERR:NO_MOVES|Builder has no moves remaining this turn")} end
local plot = Map.GetPlot(ux, uy)
local distType = plot and plot:GetDistrictType() or -1
if distType < 0 then
    {_bail_lua('"ERR:NOT_ON_DISTRICT|Builder at (" .. ux .. "," .. uy .. ") is not on a district tile; move it onto a district of the city building the project"')}
end
local city = nil
for _, c in Players[me]:GetCities():Members() do
    for _, d in c:GetDistricts():Members() do
        if d:GetX() == ux and d:GetY() == uy then city = c; break end
    end
    if city then break end
end
if city == nil then {_bail_lua('"ERR:NOT_OUR_DISTRICT|The district at (" .. ux .. "," .. uy .. ") is not one of our cities"')} end
local cname = Locale.Lookup(city:GetName()):gsub("|", "/")
local bq = city:GetBuildQueue()
local row, hash = nil, 0
pcall(function()
    hash = bq:GetCurrentProductionTypeHash()
    if hash and hash ~= 0 then row = GameInfo.Projects[hash] end
end)
if row == nil then
    {_bail_lua('"ERR:NO_PROJECT|" .. cname .. " is not building a project; queue one first"')}
end
local prog = math.floor(bq:GetProjectProgress(row.Index) or 0)
local cost = math.floor(bq:GetProjectCost(row.Index) or 0)
local can, res = UnitManager.CanStartCommand(unit, cmdHash, nil, true)
if not can then
    local reasons = {{}}
    if type(res) == "table" then
        for _, v in pairs(res) do
            if type(v) == "table" then
                for _, m in pairs(v) do
                    if type(m) == "string" and m ~= "" then reasons[#reasons + 1] = Locale.Lookup(m) end
                end
            elseif type(v) == "string" and v ~= "" then
                reasons[#reasons + 1] = Locale.Lookup(v)
            end
        end
    end
    local why = #reasons > 0 and table.concat(reasons, "; ") or "the game refused it"
    {_bail_lua('"ERR:CANNOT_DUMP|" .. why .. ". " .. cname .. " is building " .. row.ProjectType .. " (" .. prog .. "/" .. cost .. "). Most likely a builder already dumped its charges in " .. cname .. " this turn (once per city per turn)"')}
end
UnitManager.RequestCommand(unit, cmdHash)
print("OK:SENT|" .. city:GetID() .. "|" .. cname .. "|" .. row.ProjectType .. "|" .. prog .. "|" .. cost .. "|" .. charges .. "|" .. row.Index .. "|" .. hash)
print("{SENTINEL}")
"""


def build_project_production_readback(
    unit_index: int, city_id: int, project_index: int, project_hash: int
) -> str:
    """InGame: NOW|progress|cost|still_current|charges for the pinned project.

    Progress is read by project index even if it left the head of the queue;
    still_current is 1 when the city still builds that hash. progress is -1
    when the queue is unreadable; charges is -1 when the unit is gone (all
    charges spent).
    """
    return f"""
local me = Game.GetLocalPlayer()
local city = CityManager.GetCity(me, {int(city_id)} % 65536)
local prog, cost, cur = -1, -1, 0
if city then
    local ok = pcall(function()
        local bq = city:GetBuildQueue()
        prog = math.floor(bq:GetProjectProgress({int(project_index)}) or 0)
        cost = math.floor(bq:GetProjectCost({int(project_index)}) or 0)
        if bq:GetCurrentProductionTypeHash() == {int(project_hash)} then cur = 1 end
    end)
    if not ok then prog, cost, cur = -1, -1, 0 end
end
local unit = UnitManager.GetUnit(me, {int(unit_index)})
local charges = unit and unit:GetBuildCharges() or -1
print("NOW|" .. prog .. "|" .. cost .. "|" .. cur .. "|" .. charges)
print("{SENTINEL}")
"""


def parse_project_production_sent(text: str) -> dict | None:
    """'SENT|cid|city|project|prog|cost|charges|index|hash' -> dict, None if malformed."""
    p = text.split("|")
    if len(p) < 9 or p[0] != "SENT":
        return None
    try:
        return {
            "city_id": int(p[1]),
            "city": p[2],
            "project": p[3],
            "progress": int(p[4]),
            "cost": int(p[5]),
            "charges": int(p[6]),
            "index": int(p[7]),
            "hash": int(p[8]),
        }
    except ValueError:
        return None


def parse_project_production_now(lines: list[str]) -> dict | None:
    for line in lines:
        p = line.split("|")
        if p[0] == "NOW" and len(p) >= 5:
            try:
                return {
                    "progress": int(p[1]),
                    "cost": int(p[2]),
                    "current": p[3] == "1",
                    "charges": int(p[4]),
                }
            except ValueError:
                return None
    return None


# Collects localized failure reasons from a CanStartCommand/Operation result table.
_LUA_REASONS = """
local function civmcpReasons(res)
    local out = {}
    if type(res) == "table" then
        for _, v in pairs(res) do
            if type(v) == "table" then
                for _, m in pairs(v) do
                    if type(m) == "string" and m ~= "" then out[#out + 1] = Locale.Lookup(m) end
                end
            elseif type(v) == "string" and v ~= "" then
                out[#out + 1] = Locale.Lookup(v)
            end
        end
    end
    return (table.concat(out, "; "):gsub("|", "/"))
end
"""

# unit_action action -> army (True) or corps (False)
FORMATIONS = {"form_corps": False, "form_army": True}


def build_upgrade_resource_query(unit_index: int) -> str:
    """InGame, read only: a unit's upgrade target with its strategic resource cost and our stock.

    Prints ``UPRES|target type|resource type|cost|stock``. Cost is the target's ResourceCost from
    Units_XP2 (the build cost in the game data); resource is "-" and cost 0 when the target needs
    none, and "UPRES|-" when the unit has no upgrade.
    """
    return f"""
{_lua_get_unit(unit_index)}
local info = GameInfo.Units[unit:GetType()]
local upCol = info and info.UpgradeUnitCollection
local upType = ""
if upCol and #upCol > 0 then upType = upCol[1].UpgradeUnit or "" end
if upType == "" then
    print("UPRES|-")
    print("{SENTINEL}")
    return
end
local tInfo = GameInfo.Units[upType]
local resType, cost, stock = "-", 0, 0
if tInfo and tInfo.StrategicResource then
    resType = tInfo.StrategicResource
    local xp2 = nil
    pcall(function() xp2 = GameInfo.Units_XP2[upType] end)
    if xp2 and (xp2.ResourceCost or 0) > 0 then cost = xp2.ResourceCost end
    local resRow = GameInfo.Resources[resType]
    if resRow then
        pcall(function() stock = Players[me]:GetResources():GetResourceAmount(resRow.Index) end)
    end
end
print("UPRES|" .. upType .. "|" .. resType .. "|" .. cost .. "|" .. stock)
print("{SENTINEL}")
"""


def parse_upgrade_resource(lines: list[str]) -> tuple[str, str, int, int] | None:
    """(target type, resource type, cost, stock) from UPRES, or None when there is no upgrade."""
    for line in lines:
        parts = line.split("|")
        if parts[0] == "UPRES" and len(parts) == 5:
            try:
                return parts[1], parts[2], int(float(parts[3])), int(float(parts[4]))
            except ValueError:
                return None
    return None


def build_form_formation(
    unit_index: int,
    army: bool,
    target_x: int | None = None,
    target_y: int | None = None,
    target_unit_id: int | None = None,
) -> str:
    """InGame: merge a unit into this one as a corps or army.

    Same calls as WorldInput.lua FormCorps/FormArmy: params PARAM_UNIT_PLAYER
    and PARAM_UNIT_ID, UnitManager.CanStartCommand(unit, FORM_CORPS|FORM_ARMY,
    params, true), then RequestCommand. Candidates are our other units on
    (target_x, target_y) (Units.GetUnitsInPlotLayerID) or the one unit given.
    On refusal prints the game's reasons and the legal partners from
    UnitManager.GetCommandTargets(unit, cmd)[UnitCommandResults.UNITS].
    Prints OK:SENT|partner_id|partner_name|formation before.
    """
    kind = "ARMY" if army else "CORPS"
    if target_unit_id is not None:
        pick = f"""
local t = UnitManager.GetUnit(me, {lua_int(target_unit_id, "target_unit_id")} % 65536)
if t == nil then {_bail("ERR:TARGET_NOT_FOUND|No unit of ours with that id")} end
cands[1] = t
"""
    elif target_x is not None and target_y is not None:
        tx, ty = lua_int(target_x, "target_x"), lua_int(target_y, "target_y")
        pick = f"""
for _, t in ipairs(Units.GetUnitsInPlotLayerID({tx}, {ty}, MapLayers.ANY)) do
    if t:GetOwner() == me and t:GetID() ~= unit:GetID() then cands[#cands + 1] = t end
end
if #cands == 0 then {_bail(f"ERR:NO_TARGET|No other unit of ours at ({tx},{ty})")} end
"""
    else:
        raise ValueError(
            "form_corps/form_army need target_x/target_y or target_unit_id"
        )
    return f"""
{_lua_get_unit(unit_index)}
{_LUA_REASONS}
local cmd = UnitCommandTypes.FORM_{kind}
if cmd == nil then {_bail(UNSUPPORTED_PREFIX + f"Forming a {kind.lower()} is not in this ruleset")} end
local cands = {{}}
{pick}
local why = {{}}
for _, t in ipairs(cands) do
    local p = {{}}
    p[UnitCommandTypes.PARAM_UNIT_PLAYER] = t:GetOwner()
    p[UnitCommandTypes.PARAM_UNIT_ID] = t:GetID()
    local ok, res = UnitManager.CanStartCommand(unit, cmd, p, true)
    if ok then
        local nm = Locale.Lookup(t:GetName()):gsub("|", "/")
        local before = unit:GetMilitaryFormation()
        UnitManager.RequestCommand(unit, cmd, p)
        print("OK:SENT|" .. t:GetID() .. "|" .. nm .. "|" .. before)
        print("{SENTINEL}")
        return
    end
    local r = civmcpReasons(res)
    why[#why + 1] = Locale.Lookup(t:GetName()) .. ": " .. (r ~= "" and r or "the game refused it")
end
local legal = {{}}
pcall(function()
    local tr = UnitManager.GetCommandTargets(unit, cmd)
    for _, c in ipairs((tr and tr[UnitCommandResults.UNITS]) or {{}}) do
        local u2 = Players[me]:GetUnits():FindID(c.id)
        if u2 then legal[#legal + 1] = Locale.Lookup(u2:GetName()) .. " #" .. u2:GetID() .. " (" .. u2:GetX() .. "," .. u2:GetY() .. ")" end
    end
end)
local tail = #legal > 0 and (" Legal partners: " .. table.concat(legal, ", ")) or " No legal partners right now (same unit type, same formation level, adjacent, needs the civic)."
local body = (table.concat(why, "; ") .. "." .. tail):gsub("[|\\n]", " ")
print("ERR:CANNOT_FORM|" .. body)
print("{SENTINEL}")
"""


def build_formation_readback(unit_index: int) -> str:
    """InGame: FORMATION|now|corps|army (GetMilitaryFormation, as in WorldTracker.lua)."""
    return f"""
local me = Game.GetLocalPlayer()
local unit = UnitManager.GetUnit(me, {int(unit_index)})
local now = unit and unit:GetMilitaryFormation() or -1
print("FORMATION|" .. now .. "|" .. tostring(MilitaryFormationTypes.CORPS_FORMATION) .. "|" .. tostring(MilitaryFormationTypes.ARMY_FORMATION))
print("{SENTINEL}")
"""


def parse_formation_readback(lines: list[str]) -> dict | None:
    for line in lines:
        p = line.split("|")
        if p[0] == "FORMATION" and len(p) >= 4:
            try:
                return {"now": int(p[1]), "corps": int(p[2]), "army": int(p[3])}
            except ValueError:
                return None
    return None


def build_build_route(unit_index: int) -> str:
    """Build a route (road/railroad) on the Military Engineer's current tile.

    Uses UNITOPERATION_BUILD_ROUTE — after Steam Power tech this builds
    railroads (route type 4).  Does NOT consume charges.  Costs 1 Iron +
    1 Coal per railroad tile from the player's stockpile.
    """
    return f"""
{_lua_get_unit(unit_index)}
if unit:GetMovesRemaining() <= 0 then
    {_bail("ERR:NO_MOVES|Military Engineer has no moves remaining this turn")}
end
local x, y = unit:GetX(), unit:GetY()
local plot = Map.GetPlot(x, y)
if not plot or plot:GetOwner() ~= me then
    {_bail_lua('"ERR:NOT_YOUR_TERRITORY|Tile (" .. x .. "," .. y .. ") is not in your territory"')}
end
local opRow = GameInfo.UnitOperations["UNITOPERATION_BUILD_ROUTE"]
if not opRow then
    {_bail("ERR:OP_NOT_FOUND|UNITOPERATION_BUILD_ROUTE not in game database")}
end
local params = {{}}
params[UnitOperationTypes.PARAM_X] = x
params[UnitOperationTypes.PARAM_Y] = y
local canStart = UnitManager.CanStartOperation(unit, opRow.Hash, nil, params, true)
if not canStart then
    local rt = plot:GetRouteType()
    local reason = "unknown reason"
    if rt == 4 then reason = "tile already has a railroad"
    elseif plot:IsCity() then reason = "cannot build on city center"
    end
    {_bail_lua('"ERR:CANNOT_BUILD_ROUTE|" .. reason .. " at (" .. x .. "," .. y .. ")"')}
end
UnitManager.RequestOperation(unit, opRow.Hash, params)
-- Read back route type (may be stale same-frame, but try)
local newRoute = plot:GetRouteType()
local routeName = "ROUTE"
if newRoute == 4 then routeName = "RAILROAD"
elseif newRoute >= 0 then routeName = "ROAD"
end
print("OK:BUILT_" .. routeName .. "|" .. x .. "," .. y)
print("{SENTINEL}")
"""


def parse_units_response(lines: list[str]) -> list[UnitInfo]:
    units = []
    for line in lines:
        parts = line.split("|")
        if len(parts) < 7:
            continue
        x_str, y_str = parts[4].split(",")
        moves_cur, moves_max = parts[5].split("/")
        hp_cur, hp_max = parts[6].split("/")
        cs = int(parts[7]) if len(parts) > 7 else 0
        rs = int(parts[8]) if len(parts) > 8 else 0
        charges = int(parts[9]) if len(parts) > 9 else 0
        targets_raw = parts[10] if len(parts) > 10 else ""
        targets = [t for t in targets_raw.split(";") if t] if targets_raw else []
        needs_promo = parts[11] == "1" if len(parts) > 11 else False
        can_upgrade = parts[12] == "1" if len(parts) > 12 else False
        upgrade_target = parts[13] if len(parts) > 13 else ""
        upgrade_cost = int(parts[14]) if len(parts) > 14 and parts[14].isdigit() else 0
        valid_imps_raw = parts[15] if len(parts) > 15 else ""
        valid_imps = (
            [v for v in valid_imps_raw.split(";") if v] if valid_imps_raw else []
        )
        religion = parts[16] if len(parts) > 16 else ""
        formation = parts[17] if len(parts) > 17 else ""
        units.append(
            UnitInfo(
                unit_id=int(parts[0]),
                unit_index=int(parts[1]),
                name=parts[2],
                unit_type=parts[3],
                x=int(x_str),
                y=int(y_str),
                moves_remaining=float(moves_cur),
                max_moves=float(moves_max),
                health=int(hp_cur),
                max_health=int(hp_max),
                combat_strength=cs,
                ranged_strength=rs,
                build_charges=charges,
                targets=targets,
                needs_promotion=needs_promo,
                can_upgrade=can_upgrade,
                upgrade_target=upgrade_target,
                upgrade_cost=upgrade_cost,
                valid_improvements=valid_imps,
                religion=religion,
                formation=formation,
            )
        )
    return units


def parse_threat_scan_response(lines: list[str]) -> list[ThreatInfo]:
    threats: list[ThreatInfo] = []
    for line in lines:
        if not line.startswith("THREAT|"):
            continue
        parts = line.split("|")
        # Format: THREAT|owner_id|owner_name|unit_type|x,y|hp/max|CS:n|RS:n|dist:n|cs:0/1|uid:N
        if len(parts) >= 9:
            x_str, y_str = parts[4].split(",")
            hp_str, max_str = parts[5].split("/")
            cs = int(parts[6].replace("CS:", "")) if parts[6].startswith("CS:") else 0
            rs = int(parts[7].replace("RS:", "")) if parts[7].startswith("RS:") else 0
            dist = (
                int(parts[8].replace("dist:", ""))
                if parts[8].startswith("dist:")
                else 0
            )
            uid = 0
            if len(parts) > 10 and parts[10].startswith("uid:"):
                uid = int(parts[10][4:])
            threats.append(
                ThreatInfo(
                    unit_type=parts[3],
                    x=int(x_str),
                    y=int(y_str),
                    hp=int(hp_str),
                    max_hp=int(max_str),
                    combat_strength=cs,
                    ranged_strength=rs,
                    distance=dist,
                    owner_id=int(parts[1]),
                    owner_name=parts[2],
                    is_city_state=len(parts) > 9
                    and parts[9].startswith("cs:")
                    and parts[9][3:] == "1",
                    unit_id=uid,
                )
            )
        elif len(parts) >= 7:
            # Legacy format fallback: THREAT|unit_type|x,y|hp/max|CS:n|RS:n|dist:n
            x_str, y_str = parts[2].split(",")
            hp_str, max_str = parts[3].split("/")
            cs = int(parts[4].replace("CS:", "")) if parts[4].startswith("CS:") else 0
            rs = int(parts[5].replace("RS:", "")) if parts[5].startswith("RS:") else 0
            dist = (
                int(parts[6].replace("dist:", ""))
                if parts[6].startswith("dist:")
                else 0
            )
            threats.append(
                ThreatInfo(
                    unit_type=parts[1],
                    x=int(x_str),
                    y=int(y_str),
                    hp=int(hp_str),
                    max_hp=int(max_str),
                    combat_strength=cs,
                    ranged_strength=rs,
                    distance=dist,
                )
            )
    return threats


def build_fog_neighbor_query(positions: list[tuple[int, int]]) -> str:
    """GameCore: for each position, report which adjacent tiles are in fog."""
    checks = "\n".join(f"check({x},{y})" for x, y in positions)
    return f"""
local me = Game.GetLocalPlayer()
local pVis = PlayersVisibility[me]
local dirNames = {{"NE","E","SE","SW","W","NW"}}
function check(cx, cy)
    local plot = Map.GetPlot(cx, cy)
    if not plot then return end
    local fog = {{}}
    for i = 0, 5 do
        local adj = Map.GetAdjacentPlot(cx, cy, i)
        if adj and not pVis:IsVisible(adj:GetX(), adj:GetY()) then
            table.insert(fog, dirNames[i+1])
        end
    end
    if #fog > 0 then
        print("FOG|" .. cx .. "," .. cy .. "|" .. table.concat(fog, ","))
    end
end
{checks}
print("{SENTINEL}")
"""


def parse_fog_neighbor_response(
    lines: list[str],
) -> dict[tuple[int, int], list[str]]:
    """Parse FOG|x,y|dir1,dir2,... lines into {(x,y): [directions]}."""
    result: dict[tuple[int, int], list[str]] = {}
    for line in lines:
        if not line.startswith("FOG|"):
            continue
        parts = line.split("|")
        x_str, y_str = parts[1].split(",")
        result[(int(x_str), int(y_str))] = parts[2].split(",")
    return result


def diff_threats(
    before: list[ThreatInfo], after: list[ThreatInfo]
) -> tuple[list[ThreatInfo], list[ThreatInfo], list[ThreatInfo]]:
    """Compare threat snapshots: (disappeared, new, moved).

    Match by unit_id when available, otherwise by (owner_id, unit_type, x, y).
    """
    after_by_uid: dict[int, ThreatInfo] = {}
    after_by_key: dict[tuple, ThreatInfo] = {}
    after_matched: set[int] = set()

    for i, t in enumerate(after):
        if t.unit_id:
            after_by_uid[t.unit_id] = t
        after_by_key[(t.owner_id, t.unit_type, t.x, t.y)] = t

    disappeared: list[ThreatInfo] = []
    moved: list[ThreatInfo] = []

    for bt in before:
        at = None
        if bt.unit_id and bt.unit_id in after_by_uid:
            at = after_by_uid[bt.unit_id]
        elif (bt.owner_id, bt.unit_type, bt.x, bt.y) in after_by_key:
            at = after_by_key[(bt.owner_id, bt.unit_type, bt.x, bt.y)]

        if at is None:
            disappeared.append(bt)
        else:
            idx = after.index(at)
            after_matched.add(idx)
            if at.x != bt.x or at.y != bt.y:
                moved.append(at)

    new_threats = [t for i, t in enumerate(after) if i not in after_matched]
    return disappeared, new_threats, moved


UNIT_CLASS_TAGS = {
    "PROMOTION_CLASS_LIGHT_CAVALRY": "cavalry",
    "PROMOTION_CLASS_HEAVY_CAVALRY": "cavalry",
    "PROMOTION_CLASS_ANTI_CAVALRY": "anti_cavalry",
}


def build_unit_class_query() -> str:
    """InGame: UCLASS|unit_type|tag for cavalry, anti-cavalry, build-charge and naval unit types.

    Tag is the PromotionClass for cavalry/anti-cavalry, BUILDER for any unit
    type whose Units row has BuildCharges > 0, or the Domain for naval units.
    """
    return """
for row in GameInfo.Units() do
    local pc = row.PromotionClass
    if pc == "PROMOTION_CLASS_LIGHT_CAVALRY" or pc == "PROMOTION_CLASS_HEAVY_CAVALRY"
        or pc == "PROMOTION_CLASS_ANTI_CAVALRY" then
        print("UCLASS|" .. row.UnitType .. "|" .. pc)
    end
    if (row.BuildCharges or 0) > 0 then print("UCLASS|" .. row.UnitType .. "|BUILDER") end
    if row.Domain == "DOMAIN_SEA" then print("UCLASS|" .. row.UnitType .. "|DOMAIN_SEA") end
end
print("{SENTINEL}")
""".replace("{SENTINEL}", SENTINEL)


def parse_unit_classes(lines: list[str]) -> dict[str, list[str]]:
    """UCLASS lines -> {"cavalry": [...], "anti_cavalry": [...], "builder": [...]}."""
    out: dict[str, set[str]] = {
        "cavalry": set(),
        "anti_cavalry": set(),
        "builder": set(),
    }
    for line in lines:
        p = line.strip().split("|")
        if len(p) != 3 or p[0] != "UCLASS":
            continue
        tag = "builder" if p[2] == "BUILDER" else UNIT_CLASS_TAGS.get(p[2])
        if tag:
            out[tag].add(p[1])
    return {k: sorted(v) for k, v in out.items()}


def parse_naval_types(lines: list[str]) -> list[str]:
    """UCLASS lines tagged DOMAIN_SEA -> the naval unit types, sorted."""
    out: set[str] = set()
    for line in lines:
        p = line.strip().split("|")
        if len(p) == 3 and p[0] == "UCLASS" and p[2] == "DOMAIN_SEA":
            out.add(p[1])
    return sorted(out)


def build_pathing_estimate_query(unit_index: int, target_x: int, target_y: int) -> str:
    """InGame context: estimate turns for a unit to reach a destination.

    Uses UnitManager.GetMoveToPath for the full path and
    UnitManager.GetReachableMovement for this-turn reachable tiles.
    """
    return f"""
{_lua_get_unit(unit_index)}
-- Guard: GetMoveToPath returns degenerate paths for units with 0 moves
if unit:GetMovesRemaining() <= 0 then
    print("PATH|-2|0|0")
    print("WAYPOINTS|")
    print("{SENTINEL}")
    return
end
local targetPlot = Map.GetPlot({target_x}, {target_y})
if not targetPlot then {_bail(f"ERR:INVALID_TARGET|Target ({target_x},{target_y}) is out of bounds")} end
local path = UnitManager.GetMoveToPath(unit, targetPlot:GetIndex())
if not path or #path == 0 then
    print("PATH|-1|0|0")
    print("WAYPOINTS|")
    print("{SENTINEL}")
    return
end
-- Validate path reaches destination (GetMoveToPath returns garbage for unreachable targets)
local lastPlot = Map.GetPlotByIndex(path[#path])
if lastPlot:GetX() ~= {target_x} or lastPlot:GetY() ~= {target_y} then
    print("PATH|-1|" .. #path .. "|0")
    print("WAYPOINTS|")
    print("{SENTINEL}")
    return
end
local reach = UnitManager.GetReachableMovement(unit)
local reachSet = {{}}
if reach then
    for _, pIdx in ipairs(reach) do reachSet[pIdx] = true end
end
-- Count how many path tiles are reachable this turn
local reachCount = 0
for _, pIdx in ipairs(path) do
    if reachSet[pIdx] then reachCount = reachCount + 1 end
end
local totalTiles = #path
local tilesPerTurn = math.max(reachCount, 1)
local turnsNeeded
if reachCount >= totalTiles then
    turnsNeeded = 0
else
    turnsNeeded = math.ceil((totalTiles - reachCount) / tilesPerTurn)
end
-- Moves left on arrival at the final turn: the engine's per-plot turn numbers (1 = this turn)
-- and estimated step costs (the same approximation as the [mv:N] tile tags). -1 when unknown.
local function civmcpPathStepCost(p)
    local routeType = -1
    pcall(function() routeType = p:GetRouteType() end)
    if routeType >= 0 then return 1 end
    local c = p:IsHills() and 2 or 1
    local f = p:GetFeatureType()
    if f >= 0 and GameInfo.Features[f] and GameInfo.Features[f].MovementChange then
        c = c + math.max(0, GameInfo.Features[f].MovementChange)
    end
    return c
end
local arriveMoves = -1
local okEx, ex = pcall(function() return UnitManager.GetMoveToPathEx(unit, targetPlot:GetIndex()) end)
if okEx and type(ex) == "table" and type(ex.plots) == "table" and type(ex.turns) == "table"
    and #ex.plots > 0 and #ex.turns == #ex.plots then
    local lastTurn = ex.turns[#ex.turns]
    local startIdx = Map.GetPlot(unit:GetX(), unit:GetY()):GetIndex()
    local spent = 0
    for i = 1, #ex.plots do
        if ex.turns[i] == lastTurn and ex.plots[i] ~= startIdx then
            spent = spent + civmcpPathStepCost(Map.GetPlotByIndex(ex.plots[i]))
        end
    end
    local startMoves = unit:GetMaxMoves()
    if lastTurn == 1 then startMoves = unit:GetMovesRemaining() end
    arriveMoves = math.max(0, startMoves - spent)
end
print("PATH|" .. turnsNeeded .. "|" .. totalTiles .. "|" .. reachCount .. "|" .. arriveMoves)
-- Emit waypoints for context (first tile, last reachable, destination)
local waypoints = {{}}
for i, pIdx in ipairs(path) do
    local plot = Map.GetPlotByIndex(pIdx)
    waypoints[#waypoints + 1] = "(" .. plot:GetX() .. "," .. plot:GetY() .. ")"
end
print("WAYPOINTS|" .. table.concat(waypoints, ";"))
print("{SENTINEL}")
"""


def build_pathing_estimates_query(pairs: list[tuple[int, int, int]]) -> str:
    """InGame: turn estimates for many (unit_index, x, y) pairs in one call.

    Same method as build_pathing_estimate_query (get_pathing_estimate):
    UnitManager.GetMoveToPath (PiratesScenario_StartScript.lua:1149) and
    GetReachableMovement (WorldView/SelectedUnit.lua:53), with reachable tiles
    read once per unit. PEST|unit_index|x|y|turns per pair (-2 no moves, -1 unreachable
    or unknown unit), then PESTEND|count.
    """
    rows = ", ".join(
        f"{{{lua_int(u, 'unit_index')}, {lua_int(x, 'x')}, {lua_int(y, 'y')}}}"
        for u, x, y in pairs
    )
    return f"""
local me = Game.GetLocalPlayer()
local pairs_ = {{{rows}}}
local reachBy = {{}}
local n = 0
for _, pr in ipairs(pairs_) do
    local idx, tx, ty = pr[1], pr[2], pr[3]
    local turns = -1
    local unit = UnitManager.GetUnit(me, idx)
    local plot = Map.GetPlot(tx, ty)
    if unit ~= nil and plot ~= nil then
        if unit:GetMovesRemaining() <= 0 then
            turns = -2
        else
            local path = UnitManager.GetMoveToPath(unit, plot:GetIndex())
            if path and #path > 0 then
                local last = Map.GetPlotByIndex(path[#path])
                if last:GetX() == tx and last:GetY() == ty then
                    local rs = reachBy[idx]
                    if rs == nil then
                        rs = {{}}
                        for _, p in ipairs(UnitManager.GetReachableMovement(unit) or {{}}) do rs[p] = true end
                        reachBy[idx] = rs
                    end
                    local rc = 0
                    for _, p in ipairs(path) do if rs[p] then rc = rc + 1 end end
                    if rc >= #path then turns = 0 else turns = math.ceil((#path - rc) / math.max(rc, 1)) end
                end
            end
        end
    end
    print("PEST|" .. idx .. "|" .. tx .. "|" .. ty .. "|" .. turns)
    n = n + 1
end
print("PESTEND|" .. n)
print("{SENTINEL}")
"""


def parse_pathing_estimates(lines: list[str]) -> list[dict]:
    """[{unit_index, x, y, turns}]; ValueError unless PESTEND confirms every row."""
    rows: list[dict] = []
    end: int | None = None
    for line in lines:
        p = line.split("|")
        if p[0] == "PEST" and len(p) >= 5:
            rows.append(
                {
                    "unit_index": int(p[1]),
                    "x": int(p[2]),
                    "y": int(p[3]),
                    "turns": int(p[4]),
                }
            )
        elif p[0] == "PESTEND" and len(p) >= 2:
            end = int(p[1])
    if end is None or end != len(rows):
        raise ValueError(f"pathing batch incomplete ({len(rows)} rows, end {end})")
    return rows


def build_unit_ids_query() -> str:
    """InGame: UID|unit_id for our units on the map (same filter as
    build_units_query), then UIDEND|count so a cut-off reply is detectable."""
    return f"""
local me = Game.GetLocalPlayer()
local n = 0
for _, u in Players[me]:GetUnits():Members() do
    if u:GetX() ~= -9999 then
        print("UID|" .. u:GetID())
        n = n + 1
    end
end
print("UIDEND|" .. n)
print("{SENTINEL}")
"""


def parse_unit_ids(lines: list[str]) -> list[int]:
    """Our unit ids; ValueError unless UIDEND confirms the full list."""
    ids: list[int] = []
    end: int | None = None
    for line in lines:
        p = line.split("|")
        if p[0] == "UID" and len(p) >= 2:
            ids.append(int(p[1]))
        elif p[0] == "UIDEND" and len(p) >= 2:
            end = int(p[1])
    if end is None or end != len(ids):
        raise ValueError(f"unit id list incomplete ({len(ids)} ids, end {end})")
    return ids


def parse_pathing_arrival_moves(lines: list[str]) -> float | None:
    """Moves left on arrival at the final turn (PATH field 5), or None when the engine path was unknown."""
    for line in lines:
        parts = line.split("|")
        if parts[0] == "PATH" and len(parts) >= 5:
            try:
                moves = float(parts[4])
            except ValueError:
                return None
            return moves if moves >= 0 else None
    return None


def parse_pathing_estimate(lines: list[str]) -> PathingEstimate:
    """Parse PATH| and WAYPOINTS| output."""
    est = PathingEstimate(turns=0, total_tiles=0, reachable_this_turn=0, waypoints=[])
    for line in lines:
        if line.startswith("PATH|"):
            parts = line.split("|")
            if len(parts) >= 4:
                est.turns = int(parts[1])
                est.total_tiles = int(parts[2])
                est.reachable_this_turn = int(parts[3])
        elif line.startswith("WAYPOINTS|"):
            est.waypoints = line.split("|", 1)[1].split(";")
    return est


# ── Post-move visibility ────────────────────────────────────────────────


def build_post_move_visibility_query(now_x: int, now_y: int, radius: int = 4) -> str:
    """GameCore: scan tiles around a position and return revealed tile data.

    Used after a unit move to compute newly-revealed tiles via Python-side diff.
    Radius 4 covers all standard sight ranges (2 for most units, 3 for scouts).
    Output: ``TILE|x,y|terrain|feature|resource:class|hills|camp|units|city``
    """
    return f"""
local cx, cy, r = {now_x}, {now_y}, {radius}
local me = Game.GetLocalPlayer()
local vis = PlayersVisibility[me]
local pTech = Players[me]:GetTechs()
{_LUA_RES_VISIBLE}
for dy = -r, r do
    for dx = -r, r do
        local x, y = cx + dx, cy + dy
        local plot = Map.GetPlot(x, y)
        if plot and vis:IsRevealed(plot:GetX(), plot:GetY()) then
            local terrain = GameInfo.Terrains[plot:GetTerrainType()].TerrainType
            local feature = "none"
            local fi = plot:GetFeatureType()
            if fi >= 0 then feature = GameInfo.Features[fi].FeatureType end
            local resource = "none"
            local ri = plot:GetResourceType()
            if ri >= 0 then
                local re = GameInfo.Resources[ri]
                if resVisible(re) then
                    resource = re.ResourceType .. ":" .. (re.ResourceClassType or "")
                end
            end
            local hills = plot:IsHills() and "1" or "0"
            local camp = "0"
            local ii = plot:GetImprovementType()
            if ii >= 0 then
                local iInfo = GameInfo.Improvements[ii]
                if iInfo and iInfo.ImprovementType == "IMPROVEMENT_BARBARIAN_CAMP" then
                    camp = "1"
                end
            end
            local units = "none"
            if vis:IsVisible(plot:GetX(), plot:GetY()) then
                local uParts = {{}}
                for pid = 0, 63 do
                    if pid ~= me and Players[pid] and Players[pid]:IsAlive() then
                        for _, u in Players[pid]:GetUnits():Members() do
                            if u:GetX() == x and u:GetY() == y then
                                local entry = GameInfo.Units[u:GetType()]
                                local nm = entry and entry.UnitType or "UNKNOWN"
                                local ownerLabel = "Barbarian"
                                if pid ~= 63 then
                                    local cfg = PlayerConfigurations[pid]
                                    if cfg then ownerLabel = Locale.Lookup(cfg:GetCivilizationShortDescription()) end
                                end
                                table.insert(uParts, ownerLabel .. " " .. nm:gsub("UNIT_", ""))
                            end
                        end
                    end
                end
                if #uParts > 0 then units = table.concat(uParts, ";") end
            end
            local cityName = "none"
            if plot:IsCity() then
                local cOwner = plot:GetOwner()
                if cOwner >= 0 and cOwner ~= me then
                    pcall(function()
                        for _, c in Players[cOwner]:GetCities():Members() do
                            if c:GetX() == x and c:GetY() == y then
                                cityName = Locale.Lookup(c:GetName())
                                break
                            end
                        end
                    end)
                end
            end
            print("TILE|" .. x .. "," .. y .. "|" .. terrain .. "|" .. feature .. "|" .. resource .. "|" .. hills .. "|" .. camp .. "|" .. units .. "|" .. cityName)
        end
    end
end
print("{SENTINEL}")
"""


def parse_post_move_visibility(
    lines: list[str],
) -> list[tuple[int, int, dict]]:
    """Parse TILE| lines from post-move visibility query.

    Returns (x, y, metadata) tuples where metadata contains terrain, feature,
    resource, resource_class, hills, camp, units, and city fields.
    """
    results: list[tuple[int, int, dict]] = []
    for line in lines:
        if not line.startswith("TILE|"):
            continue
        parts = line.split("|")
        if len(parts) < 9:
            continue
        xy = parts[1].split(",")
        x, y = int(xy[0]), int(xy[1])
        # Parse resource into name + class
        resource = None
        resource_class = None
        if parts[4] != "none":
            rp = parts[4].split(":", 1)
            resource = rp[0]
            if len(rp) > 1 and rp[1]:
                resource_class = rp[1].replace("RESOURCECLASS_", "").lower()
        meta = {
            "terrain": parts[2],
            "feature": None if parts[3] == "none" else parts[3],
            "resource": resource,
            "resource_class": resource_class,
            "hills": parts[5] == "1",
            "camp": parts[6] == "1",
            "units": None if parts[7] == "none" else parts[7].split(";"),
            "city": None if parts[8] == "none" else parts[8],
        }
        results.append((x, y, meta))
    return results


def build_builder_tasks_query() -> str:
    """InGame context: scans all owned tiles for improvement tasks and all idle builders.

    Outputs TASK| lines for tiles needing work and BUILDER| lines for builder units.
    Uses hardcoded resource mapping and terrain heuristics for improvement recommendations.
    Strategic tiles at their stockpile cap get no task. A visible strategic or luxury
    resource under the wrong improvement (a farm on niter) gets a task with a 10th
    field, the current improvement to remove first; bonus resources, unrevealed ones,
    blocked tiles and tiles already on a valid improvement get none. Also prints ALT|
    lines for the alternative improvements per resource; GameState runs the GameCore
    placement check (build_placement_check_query) over these tasks. Does NOT use
    CanStartOperation with remote tiles (corrupts engine state → crash). ImprovementBuilder
    is nil in InGame. National Park tiles are skipped. Tasks are labeled with the tile's
    owning city (GetPlotPurchaseCity). Flooded tiles (needs a Flood Barrier,
    improvements can't be built or repaired) get priority "flooded" and
    submerged ones (lost to the sea) "submerged"; neither gets a builder match.
    """
    return """
local me = Game.GetLocalPlayer()
local pCities = Players[me]:GetCities()
local pRes = Players[me]:GetResources()

-- Gather all builders with charges
local builders = {}
for _, u in Players[me]:GetUnits():Members() do
    local entry = GameInfo.Units[u:GetType()]
    if entry and entry.UnitType == "UNIT_BUILDER" and u:GetBuildCharges() > 0 then
        local bx, by = u:GetX(), u:GetY()
        if bx ~= -9999 then
            table.insert(builders, {id=u:GetID(), idx=u:GetID() % 65536, x=bx, y=by, charges=u:GetBuildCharges(), moves=u:GetMovesRemaining()})
        end
    end
end

-- Resource -> improvement candidates from the ruleset, so modded resources resolve too
local resImpCands = {}
pcall(function()
    for row in GameInfo.Improvement_ValidResources() do
        local list = resImpCands[row.ResourceType]
        if not list then list = {}; resImpCands[row.ResourceType] = list end
        table.insert(list, row.ImprovementType)
    end
end)

-- Hardcoded fallback for resources missing from the ruleset table
local resImpFallback = {
    -- Strategic
    RESOURCE_HORSES="IMPROVEMENT_PASTURE", RESOURCE_IRON="IMPROVEMENT_MINE",
    RESOURCE_NITER="IMPROVEMENT_MINE", RESOURCE_COAL="IMPROVEMENT_MINE",
    RESOURCE_ALUMINUM="IMPROVEMENT_MINE", RESOURCE_URANIUM="IMPROVEMENT_MINE",
    RESOURCE_OIL="IMPROVEMENT_OIL_WELL",
    -- Luxury (mined/quarried)
    RESOURCE_DIAMONDS="IMPROVEMENT_MINE", RESOURCE_JADE="IMPROVEMENT_MINE",
    RESOURCE_MERCURY="IMPROVEMENT_MINE", RESOURCE_SALT="IMPROVEMENT_MINE",
    RESOURCE_SILVER="IMPROVEMENT_MINE", RESOURCE_AMBER="IMPROVEMENT_MINE",
    RESOURCE_GYPSUM="IMPROVEMENT_QUARRY", RESOURCE_MARBLE="IMPROVEMENT_QUARRY",
    -- Luxury (plantation)
    RESOURCE_CITRUS="IMPROVEMENT_PLANTATION", RESOURCE_COCOA="IMPROVEMENT_PLANTATION",
    RESOURCE_COFFEE="IMPROVEMENT_PLANTATION", RESOURCE_COTTON="IMPROVEMENT_PLANTATION",
    RESOURCE_DYES="IMPROVEMENT_PLANTATION", RESOURCE_INCENSE="IMPROVEMENT_PLANTATION",
    RESOURCE_OLIVES="IMPROVEMENT_PLANTATION", RESOURCE_SILK="IMPROVEMENT_PLANTATION",
    RESOURCE_SPICES="IMPROVEMENT_PLANTATION", RESOURCE_SUGAR="IMPROVEMENT_PLANTATION",
    RESOURCE_TEA="IMPROVEMENT_PLANTATION", RESOURCE_TOBACCO="IMPROVEMENT_PLANTATION",
    RESOURCE_WINE="IMPROVEMENT_PLANTATION",
    -- Luxury (camp)
    RESOURCE_FURS="IMPROVEMENT_CAMP", RESOURCE_IVORY="IMPROVEMENT_CAMP",
    RESOURCE_TRUFFLES="IMPROVEMENT_CAMP", RESOURCE_HONEY="IMPROVEMENT_CAMP",
    -- Bonus
    RESOURCE_BANANAS="IMPROVEMENT_PLANTATION", RESOURCE_CATTLE="IMPROVEMENT_PASTURE",
    RESOURCE_SHEEP="IMPROVEMENT_PASTURE", RESOURCE_DEER="IMPROVEMENT_CAMP",
    RESOURCE_COPPER="IMPROVEMENT_MINE", RESOURCE_STONE="IMPROVEMENT_QUARRY",
    RESOURCE_MAIZE="IMPROVEMENT_FARM", RESOURCE_RICE="IMPROVEMENT_FARM",
    RESOURCE_WHEAT="IMPROVEMENT_FARM",
    RESOURCE_FISH="IMPROVEMENT_FISHING_BOATS", RESOURCE_CRABS="IMPROVEMENT_FISHING_BOATS",
    RESOURCE_PEARLS="IMPROVEMENT_FISHING_BOATS", RESOURCE_TURTLES="IMPROVEMENT_FISHING_BOATS",
    RESOURCE_WHALES="IMPROVEMENT_FISHING_BOATS",
}
-- Alternate improvements per resource (ALT| lines for the placement check, and
-- candidates when the ruleset table lacks the resource).
local resImpAlt = {
    RESOURCE_OIL={"IMPROVEMENT_OFFSHORE_OIL_RIG"},
}

local function plotIsPark(plot)
    local ok, v = pcall(function() return plot:IsNationalPark() end)
    return ok and v == true
end
-- "submerged" (lost to the sea), "flooded" (needs a Flood Barrier) or nil
local function plotBlockedState(plot)
    local ok2, v2 = pcall(function() return TerrainManager.IsSubmerged(plot) end)
    if ok2 and v2 == true then return "submerged" end
    local ok, v = pcall(function() return TerrainManager.IsFlooded(plot) end)
    if ok and v == true then return "flooded" end
    return nil
end
local function clean(s) local r = tostring(s):gsub("|", "/") return r end
-- Antiquity sites and shipwrecks (RESOURCECLASS_ARTIFACT) are Archaeologist work
local function artifactAt(plot)
    local r = plot:GetResourceType()
    if r < 0 or not pRes:IsResourceVisible(r) then return nil end
    local info = GameInfo.Resources[r]
    if info and info.ResourceClassType == "RESOURCECLASS_ARTIFACT" then return info.ResourceType end
    return nil
end
local function techReady(impName)
    local info = GameInfo.Improvements[impName]
    local tech = info and info.PrereqTech and GameInfo.Technologies[info.PrereqTech]
    return not tech or Players[me]:GetTechs():HasTech(tech.Index)
end
local function atStockCap(resIdx)
    local okA, amt = pcall(function() return pRes:GetResourceAmount(resIdx) end)
    local okC, cap = pcall(function() return pRes:GetResourceStockpileCap(resIdx) end)
    return okA and okC and cap ~= nil and cap > 0 and amt >= cap
end

-- Candidate improvements for a resource, in preference order. seaDomain keeps sea
-- (true) or land (false) improvements; nil keeps all. The ruleset table is used when
-- it has the resource, else the fallback map and the static alternates.
local function resImpCandidates(resType, seaDomain)
    local raw = resImpCands[resType]
    if raw == nil then
        raw = {}
        if resImpFallback[resType] then table.insert(raw, resImpFallback[resType]) end
        for _, alt in ipairs(resImpAlt[resType] or {}) do table.insert(raw, alt) end
    end
    local list = {}
    for _, impType in ipairs(raw) do
        local impRow = GameInfo.Improvements[impType]
        local isSea = impRow ~= nil and impRow.Domain == "DOMAIN_SEA"
        if seaDomain == nil or isSea == seaDomain then table.insert(list, impType) end
    end
    return list
end

-- Builders embark onto water (Sailing), so a sea tile needs land next to it
local function isCoastal(px, py)
    for d = 0, 5 do
        local adj = Map.GetAdjacentPlot(px, py, d)
        if adj and not adj:IsWater() then return true end
    end
    return false
end

-- Scan city territory for tasks
local seen = {}
for _, city in pCities:Members() do
    local cx, cy = city:GetX(), city:GetY()
    local cityName = clean(Locale.Lookup(city:GetName()))
    for dy = -3, 3 do for dx = -3, 3 do
        local px, py = cx + dx, cy + dy
        local key = px .. "," .. py
        if not seen[key] then
            seen[key] = true
            local plot = Map.GetPlot(px, py)
            local state = plot and plotBlockedState(plot) or nil
            -- Candidate domain for this tile; nil keeps all (submerged tiles)
            local seaDomain = nil
            if plot and state ~= "submerged" then seaDomain = plot:IsWater() end
            local artifact = plot and plot:GetOwner() == me and artifactAt(plot) or nil
            if artifact then
                local okA, oa = pcall(function() return Cities.GetPlotPurchaseCity(plot) end)
                local aName = cityName
                if okA and oa ~= nil and oa:GetOwner() == me then aName = clean(Locale.Lookup(oa:GetName())) end
                print("TASK|archaeology|" .. px .. "," .. py .. "|ARCHAEOLOGIST|" .. artifact:gsub("RESOURCE_", "") .. "|artifact|" .. aName .. "|-1|999")
            elseif plot and plot:GetOwner() == me and (not plot:IsWater() or state == "submerged" or plot:GetResourceType() >= 0) and not plot:IsMountain() and not plotIsPark(plot) then
                local blocked = state ~= nil
                local ownerName = cityName
                local okC, oc = pcall(function() return Cities.GetPlotPurchaseCity(plot) end)
                if okC and oc ~= nil and oc:GetOwner() == me then
                    ownerName = clean(Locale.Lookup(oc:GetName()))
                end
                local distIdx = plot:GetDistrictType()
                local impIdx = plot:GetImprovementType()
                local resIdx = plot:GetResourceType()
                -- Unrevealed resources (e.g. aluminum before Radio) are hidden info:
                -- no resource task and no generic suggestion on that tile
                local hiddenRes = resIdx >= 0 and not pRes:IsResourceVisible(resIdx)
                if hiddenRes then resIdx = -1 end

                -- Skip tiles with districts
                if distIdx < 0 then
                    -- Check for pillaged improvements
                    if impIdx >= 0 then
                        local okP, pil = pcall(function() return plot:IsImprovementPillaged() end)
                        if okP and pil then
                            local impInfo = GameInfo.Improvements[impIdx]
                            local impName = impInfo and impInfo.ImprovementType or "UNKNOWN"
                            -- Find nearest builder
                            local nearId, nearDist = -1, 999
                            if not blocked then
                                for _, b in ipairs(builders) do
                                    local d = Map.GetPlotDistance(b.x, b.y, px, py)
                                    if d < nearDist then nearDist = d; nearId = b.id end
                                end
                            end
                            local pri = state or "urgent"
                            print("TASK|" .. pri .. "|" .. px .. "," .. py .. "|REPAIR|" .. impName:gsub("IMPROVEMENT_", "") .. "|pillaged|" .. ownerName .. "|" .. nearId .. "|" .. nearDist)
                        -- Strategic or luxury resource under the wrong improvement: remove it first
                        elseif resIdx >= 0 and not blocked then
                            local resInfo = GameInfo.Resources[resIdx]
                            local curInfo = GameInfo.Improvements[impIdx]
                            local resClass = resInfo and resInfo.ResourceClassType or ""
                            local strategic = resClass == "RESOURCECLASS_STRATEGIC"
                            local validImp = nil
                            if curInfo and (strategic or resClass == "RESOURCECLASS_LUXURY") and not (strategic and atStockCap(resIdx)) then
                                local wrong = true
                                for _, n in ipairs(resImpCandidates(resInfo.ResourceType, nil)) do
                                    if n == curInfo.ImprovementType then wrong = false end
                                end
                                if wrong then
                                    for _, n in ipairs(resImpCandidates(resInfo.ResourceType, seaDomain)) do
                                        if techReady(n) then validImp = n; break end
                                    end
                                end
                            end
                            if validImp then
                                local nearId, nearDist = -1, 999
                                for _, b in ipairs(builders) do
                                    local d = Map.GetPlotDistance(b.x, b.y, px, py)
                                    if d < nearDist then nearDist = d; nearId = b.id end
                                end
                                local resName = resInfo.ResourceType:gsub("RESOURCE_", "")
                                local pri = strategic and "urgent" or "high"
                                local classShort = strategic and "strategic" or "luxury"
                                print("TASK|" .. pri .. "|" .. px .. "," .. py .. "|" .. validImp .. "|" .. resName .. "|" .. classShort .. "|" .. ownerName .. "|" .. nearId .. "|" .. nearDist .. "|" .. curInfo.ImprovementType)
                            end
                        end
                    -- Check for unimproved resource tiles
                    elseif resIdx >= 0 and impIdx < 0 then
                        local resInfo = GameInfo.Resources[resIdx]
                        -- Candidates for this tile's domain; the first with its tech known wins
                        local names = resInfo and resImpCandidates(resInfo.ResourceType, seaDomain) or {}
                        local validImp = names[1] or "UNKNOWN"
                        for _, n in ipairs(names) do
                            if techReady(n) then validImp = n; break end
                        end
                        -- Water tiles need a sea improvement and land next to them (builders embark via Sailing)
                        if seaDomain == true and (validImp == "UNKNOWN" or not isCoastal(px, py)) then
                            resInfo = nil
                        end
                        -- No task for a strategic resource at its cap
                        local skip = resInfo and resInfo.ResourceClassType == "RESOURCECLASS_STRATEGIC" and not blocked and atStockCap(resIdx)
                        if resInfo and not skip then
                            local resClass = resInfo.ResourceClassType or ""
                            local resName = resInfo.ResourceType:gsub("RESOURCE_", "")
                            local priority = "normal"
                            if resClass == "RESOURCECLASS_STRATEGIC" then priority = "urgent"
                            elseif resClass == "RESOURCECLASS_LUXURY" then priority = "high"
                            elseif resClass == "RESOURCECLASS_BONUS" then priority = "high"
                            end
                            if blocked then priority = state end
                            -- Check tech prerequisite
                            if validImp ~= "UNKNOWN" then
                                local impInfo = GameInfo.Improvements[validImp]
                                if impInfo and impInfo.PrereqTech then
                                    local techInfo = GameInfo.Technologies[impInfo.PrereqTech]
                                    if techInfo and not Players[me]:GetTechs():HasTech(techInfo.Index) then
                                        validImp = validImp .. "_LOCKED"
                                    end
                                end
                            end
                            -- Find nearest builder
                            local nearId, nearDist = -1, 999
                            if not blocked then
                                for _, b in ipairs(builders) do
                                    local d = Map.GetPlotDistance(b.x, b.y, px, py)
                                    if d < nearDist then nearDist = d; nearId = b.id end
                                end
                            end
                            local classShort = "bonus"
                            if resClass == "RESOURCECLASS_STRATEGIC" then classShort = "strategic"
                            elseif resClass == "RESOURCECLASS_LUXURY" then classShort = "luxury"
                            end
                            print("TASK|" .. priority .. "|" .. px .. "," .. py .. "|" .. validImp .. "|" .. resName .. "|" .. classShort .. "|" .. ownerName .. "|" .. nearId .. "|" .. nearDist)
                        end
                    -- Check for empty tiles that could use standard improvements
                    -- Uses terrain heuristics instead of CanStartOperation (which corrupts
                    -- engine state when called with remote tile coordinates, causing
                    -- EXCEPTION_ACCESS_VIOLATION during end_turn)
                    elseif impIdx < 0 and resIdx < 0 and not hiddenRes and not blocked then
                        local featureIdx = plot:GetFeatureType()
                        local terrIdx = plot:GetTerrainType()
                        local terrInfo = terrIdx >= 0 and GameInfo.Terrains[terrIdx] or nil
                        local terrName = terrInfo and terrInfo.TerrainType or ""
                        local bestImp = nil
                        -- Mines go on bare hills only (a forest or jungle must go first)
                        if featureIdx < 0 and plot:IsHills() then
                            bestImp = "IMPROVEMENT_MINE"
                        elseif featureIdx >= 0 then
                            local fInfo = GameInfo.Features[featureIdx]
                            local fName = fInfo and fInfo.FeatureType or ""
                            if fName == "FEATURE_FOREST" then
                                bestImp = "IMPROVEMENT_LUMBER_MILL"
                            elseif fName:find("FEATURE_FLOODPLAINS", 1, true) then
                                bestImp = "IMPROVEMENT_FARM"
                            end
                            -- Jungle/marsh need removal first, skip
                        elseif terrName == "TERRAIN_DESERT" or terrName == "TERRAIN_SNOW" or terrName == "TERRAIN_TUNDRA" then
                            -- Low-yield terrain, skip
                        else
                            bestImp = "IMPROVEMENT_FARM"
                        end
                        if bestImp and techReady(bestImp) then
                            local nearId, nearDist = -1, 999
                            for _, b in ipairs(builders) do
                                local d = Map.GetPlotDistance(b.x, b.y, px, py)
                                if d < nearDist then nearDist = d; nearId = b.id end
                            end
                            print("TASK|normal|" .. px .. "," .. py .. "|" .. bestImp .. "||none|" .. ownerName .. "|" .. nearId .. "|" .. nearDist)
                        end
                    end
                end
            end
        end
    end end
end

-- Tech-ready alternatives per resource, for the GameCore placement check
for res, alts in pairs(resImpAlt) do
    for _, imp in ipairs(alts) do
        if techReady(imp) then print("ALT|" .. res:gsub("RESOURCE_", "") .. "|" .. imp) end
    end
end
-- Print builder info
for _, b in ipairs(builders) do
    print("BUILDER|" .. b.id .. "|" .. b.idx .. "|" .. b.x .. "," .. b.y .. "|" .. b.charges .. "|" .. string.format("%.1f", b.moves))
end
print("{SENTINEL}")
""".replace("{SENTINEL}", SENTINEL)


def parse_builder_tasks(
    lines: list[str],
) -> tuple[list[BuilderTask], list[BuilderInfo]]:
    """Parse TASK| and BUILDER| lines from build_builder_tasks_query."""
    tasks: list[BuilderTask] = []
    builders: list[BuilderInfo] = []

    for line in lines:
        try:
            if line.startswith("TASK|"):
                parts = line.split("|")
                if len(parts) < 9:
                    continue
                xy = parts[2].split(",")
                if len(xy) != 2:
                    continue
                imp = parts[3]
                # Skip tasks where tech prerequisite isn't met
                if imp.endswith("_LOCKED"):
                    if parts[1] not in UNWORKABLE_PRIORITIES:
                        continue
                    imp = imp[: -len("_LOCKED")]
                tasks.append(
                    BuilderTask(
                        priority=parts[1],
                        x=int(xy[0]),
                        y=int(xy[1]),
                        improvement=imp,
                        resource=parts[4],
                        resource_class=parts[5],
                        city_name=parts[6],
                        nearest_builder_id=int(parts[7]),
                        distance=int(parts[8]),
                        replaces=parts[9] if len(parts) > 9 else "",
                    )
                )
            elif line.startswith("BUILDER|"):
                parts = line.split("|")
                if len(parts) < 6:
                    continue
                xy = parts[3].split(",")
                if len(xy) != 2:
                    continue
                builders.append(
                    BuilderInfo(
                        unit_id=int(parts[1]),
                        unit_index=int(parts[2]),
                        x=int(xy[0]),
                        y=int(xy[1]),
                        charges=int(parts[4]),
                        moves=float(parts[5]),
                    )
                )
        except (ValueError, IndexError):
            continue

    return tasks, builders


def parse_resource_alternatives(lines: list[str]) -> dict[str, list[str]]:
    """Tech-ready alternative improvements per resource name, from ALT| lines."""
    alts: dict[str, list[str]] = {}
    for line in lines:
        parts = line.split("|")
        if line.startswith("ALT|") and len(parts) == 3:
            alts.setdefault(parts[1], []).append(parts[2])
    return alts


def build_placement_check_query(cands: list[tuple[int, int, list[str]]]) -> str:
    """GameCore: the first candidate improvement CanHaveImprovement accepts, per tile.

    ``cands`` is [(x, y, [improvement types in preference order])]. Prints
    PLACE|x|y|<type>, PLACE|x|y|NONE when the game accepts none, or PLACE|x|y|?
    when a call fails (the caller keeps the task). ImprovementBuilder is nil in
    InGame, so this runs in GameCore only.
    """
    rows = []
    for x, y, imps in cands:
        names = ",".join(
            f'"{n}"'
            for n in imps
            if n.startswith("IMPROVEMENT_") and n.replace("_", "").isalnum()
        )
        rows.append(f"{{x={int(x)},y={int(y)},imps={{{names}}}}}")
    return f"""
local me = Game.GetLocalPlayer()
local team = Players[me]:GetTeam()
local cands = {{{",".join(rows)}}}
for _, c in ipairs(cands) do
    local plot = Map.GetPlot(c.x, c.y)
    local verdict = "NONE"
    for _, imp in ipairs(c.imps) do
        local ok, v = pcall(function()
            return ImprovementBuilder.CanHaveImprovement(plot, GameInfo.Improvements[imp].Index, team)
        end)
        if not ok then verdict = "?"; break end
        if v then verdict = imp; break end
    end
    print("PLACE|" .. c.x .. "|" .. c.y .. "|" .. verdict)
end
print("{SENTINEL}")
"""


def parse_placement_check(lines: list[str]) -> dict[tuple[int, int], str]:
    """Verdict per tile from PLACE| lines: an improvement type, NONE or ?."""
    out: dict[tuple[int, int], str] = {}
    for line in lines:
        parts = line.split("|")
        if not line.startswith("PLACE|") or len(parts) != 4:
            continue
        try:
            out[(int(parts[1]), int(parts[2]))] = parts[3]
        except ValueError:
            continue
    return out
