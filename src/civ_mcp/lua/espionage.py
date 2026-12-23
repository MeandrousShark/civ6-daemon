"""Espionage domain — Lua builders and parsers for spy operations."""

from __future__ import annotations

from civ_mcp.lua._helpers import (
    SENTINEL,
    _bail,
    _bail_lua,
    _int,
    _lua_get_unit,
    lua_ident,
    lua_str,
)
from civ_mcp.lua.models import SpyInfo

# Spy operation hashes — GameInfo.UnitOperations() returns 0 rows so we hardcode these.
# Verified live via UnitOperationTypes enum in InGame Lua context.
_SPY_OP_HASHES: dict[str, int] = {
    "TRAVEL": -1295211657,
    "COUNTERSPY": -2005926703,
    "GAIN_SOURCES": -311249027,
    "SIPHON_FUNDS": 574548564,
    "STEAL_TECH_BOOST": -664243095,
    "SABOTAGE_PRODUCTION": 163704001,
    "GREAT_WORK_HEIST": 485545794,
    "RECRUIT_PARTISANS": -713713573,
    "NEUTRALIZE_GOVERNOR": -1064658215,
    "FABRICATE_SCANDAL": -1766334630,
    # Targets the Spaceport district tile, not the city center.
    "DISRUPT_ROCKETRY": -1021949976,
    # Offensive ops from the expansion data, hashed like the rest (~CRC32 of the
    # UNITOPERATION_SPY_<NAME> row; the tests check the formula).
    "FOMENT_UNREST": -1512775255,
    "BREACH_DAM": -191750180,
    "LISTENING_POST": -955496600,
}

# Ops whose target is a district tile of the city (op name -> district type).
_DISTRICT_OPS: dict[str, str] = {
    "DISRUPT_ROCKETRY": "DISTRICT_SPACEPORT",
    "BREACH_DAM": "DISTRICT_DAM",
}


def _pick_district_lua(dist: str, city: str, unit: str, op_hash: int) -> str:
    """Lua: pickX, pickY = the first district of this type in the city the unit can target.

    A city can hold several districts of one type (Dams), so each one is tried. pickX
    stays nil when the engine accepts none.
    """
    return f"""local pickX, pickY = nil, nil
local pickIdx = GameInfo.Districts["{dist}"] and GameInfo.Districts["{dist}"].Index
if pickIdx and {city} then
    for _, d in {city}:GetDistricts():Members() do
        if d:GetType() == pickIdx and pickX == nil then
            local dp = {{[UnitOperationTypes.PARAM_X0]=d:GetX(), [UnitOperationTypes.PARAM_Y0]=d:GetY()}}
            local okD, canD = pcall(function() return UnitManager.CanStartOperation({unit}, {op_hash}, nil, dp) end)
            if okD and canD then pickX, pickY = d:GetX(), d:GetY() end
        end
    end
end"""


_RANK_NAMES = {1: "Recruit", 2: "Agent", 3: "Special Agent", 4: "Senior Agent"}


# Spy count and capacity the way EspionageOverview.lua counts them: spy units,
# spies travelling off map and our spies held captive.
# Prints SPYCAP|count|cap|complete.
_LUA_SPY_COUNT = """
pcall(function()
    local pMe = Players[me]
    local dip = pMe:GetDiplomacy()
    local cap = dip:GetSpyCapacity()
    local n = 0
    for _, u in pMe:GetUnits():Members() do
        local row = GameInfo.Units[u:GetType()]
        if row and (row.Spy or row.UnitType == "UNIT_SPY") then n = n + 1 end
    end
    local okOff = pcall(function()
        for i = 0, dip:GetNumSpiesOffMap() - 1 do
            local info = dip:GetNthOffMapSpy(me, i)
            if info and info.ReturnTurn ~= -1 then n = n + 1 end
        end
    end)
    local okCap = pcall(function()
        for _, p in ipairs(Game.GetPlayers()) do
            local d = p:GetDiplomacy()
            for i = 0, d:GetNumSpiesCaptured() - 1 do
                local info = d:GetNthCapturedSpy(p:GetID(), i)
                if info and info.OwningPlayer == me then n = n + 1 end
            end
        end
    end)
    -- Last field 0: the count may be missing travelling or captured spies.
    print("SPYCAP|" .. n .. "|" .. cap .. "|" .. ((okOff and okCap) and 1 or 0))
end)
"""


def build_spy_capacity_query() -> str:
    """InGame: SPYCAP|count|capacity only (cheap, for the snapshot)."""
    return f"""
local me = Game.GetLocalPlayer()
{_LUA_SPY_COUNT}
print("{SENTINEL}")
"""


def parse_spy_capacity(lines: list[str]) -> tuple[int, int] | None:
    """SPYCAP line -> (spies, capacity); None when missing or incomplete."""
    for line in lines:
        p = line.split("|")
        if p[0] == "SPYCAP" and len(p) >= 4:
            if p[3] != "1":
                return None  # a lookup failed: the count is unknown
            try:
                return int(p[1]), int(p[2])
            except ValueError:
                return None
    return None


def build_get_spies_query() -> str:
    """InGame context: list all spy units with rank, position, city, and available ops."""
    # Build the op table literal for Lua (key=name, value=hash)
    op_entries = ", ".join(
        f"{name}={hash_val}"
        for name, hash_val in _SPY_OP_HASHES.items()
        if name not in _DISTRICT_OPS
    )
    district_lua = "\n".join(
        f"""                if pCity then
                    {_pick_district_lua(dist, "pCity", "u", _SPY_OP_HASHES[name])}
                    if pickX then table.insert(availOps, "{name}") end
                end"""
        for name, dist in _DISTRICT_OPS.items()
    )
    sentinel = SENTINEL
    return f"""
local me = Game.GetLocalPlayer()
local SPY_OPS = {{{op_entries}}}
for i, u in Players[me]:GetUnits():Members() do
    local entry = GameInfo.Units[u:GetType()]
    if entry and entry.UnitType == "UNIT_SPY" then
        local ok_spy, err_spy = pcall(function()
            local x, y = u:GetX(), u:GetY()
            local name = Locale.Lookup(u:GetName())
            local uid = u:GetID() + me * 65536
            local rank = 1
            local xp = 0
            local exp = u:GetExperience()
            if exp then
                local ok_r, lv = pcall(function() return exp:GetLevel() end)
                if ok_r and lv then rank = lv end
                local ok_x, ep = pcall(function() return exp:GetExperiencePoints() end)
                if ok_x and ep then xp = ep end
            end
            local moves = u:GetMovesRemaining()
            local cityName = "none"
            local cityOwner = -1
            local opStr = ""
            local currentOp = "none"
            local status = "idle"
            if x == -9999 then
                status = "in_transit"
            else
                local pCity = CityManager.GetCityAt(x, y)
                if pCity then
                    cityName = Locale.Lookup(pCity:GetName())
                    cityOwner = pCity:GetOwner()
                end
                local params = {{[UnitOperationTypes.PARAM_X0]=x, [UnitOperationTypes.PARAM_Y0]=y}}
                local availOps = {{}}
                for opName, opHash in pairs(SPY_OPS) do
                    local ok, can = pcall(function() return UnitManager.CanStartOperation(u, opHash, nil, params) end)
                    if ok and can then
                        table.insert(availOps, opName)
                    end
                end
{district_lua}
                opStr = table.concat(availOps, ",")
                local ok_op, opIdx = pcall(function() return u:GetSpyOperation() end)
                if ok_op and opIdx and opIdx >= 0 then
                    for row in GameInfo.UnitOperations() do
                        if row.Index == opIdx then
                            currentOp = row.OperationType:gsub("UNITOPERATION_SPY_", ""):gsub("UNITOPERATION_", "")
                            break
                        end
                    end
                    status = "on_mission"
                end
            end
            print(uid.."|"..name.."|"..x.."|"..y.."|"..rank.."|"..xp.."|"..moves.."|"..cityName.."|"..cityOwner.."|"..opStr.."|"..currentOp.."|"..status)
        end)
        if not ok_spy then
            print("0|ERROR_SPY|0|0|1|0|0|none|-1||none|idle")
        end
    end
end
{_LUA_SPY_COUNT}
print("{sentinel}")
"""


def parse_spies_response(lines: list[str]) -> list[SpyInfo]:
    """Parse pipe-delimited spy rows into SpyInfo list."""
    spies = []
    for line in lines:
        if not line or line == SENTINEL:
            continue
        parts = line.split("|")
        if len(parts) < 10:
            continue
        try:
            uid = int(parts[0])
            name = parts[1]
            x = int(parts[2])
            y = int(parts[3])
            rank = int(parts[4])
            xp = int(parts[5])
            moves = _int(parts[6])
            city_name = parts[7]
            city_owner = int(parts[8])
            ops_str = parts[9].strip()
            available_ops = [op for op in ops_str.split(",") if op]
            current_mission = parts[10].strip() if len(parts) > 10 else "none"
            status_str = parts[11].strip() if len(parts) > 11 else "idle"
            is_escaping = status_str == "escaping"
            spies.append(
                SpyInfo(
                    unit_id=uid,
                    unit_index=uid % 65536,
                    name=name,
                    x=x,
                    y=y,
                    rank=rank,
                    xp=xp,
                    moves=moves,
                    city_name=city_name,
                    city_owner=city_owner,
                    available_ops=available_ops,
                    current_mission=current_mission,
                    is_escaping=is_escaping,
                    status=status_str,
                )
            )
        except (ValueError, IndexError):
            continue
    return spies


def _travel_refusal_lua(target_x: int, target_y: int) -> str:
    """Lua: pick the travel refusal that matches the target, then bail with it.

    The game takes any city except an ally's; two of our spies can share a city.
    Expects ``me`` in scope (from _lua_get_unit).
    """
    return f"""
local tx, ty = {target_x}, {target_y}
local tcity = CityManager.GetCityAt(tx, ty)
local allied = false
if tcity and tcity:GetOwner() ~= me then
    local okS, st = pcall(function() return Players[tcity:GetOwner()]:GetDiplomaticAI():GetDiplomaticStateIndex(me) end)
    allied = okS and st == 0
end
local errMsg = "ERR:CANNOT_TRAVEL|Cannot send spy to (" .. tx .. "," .. ty .. "): "
if tcity == nil then
    errMsg = errMsg .. "there is no city on that tile."
elseif allied then
    errMsg = errMsg .. "it belongs to an ally. Any other city is a valid target."
else
    errMsg = errMsg .. "the game refused and gave no reason. The spy may be busy: check its mission in get_spies."
end
{_bail_lua("errMsg")}"""


def build_spy_travel(unit_index: int, target_x: int, target_y: int) -> str:
    """InGame context: send spy to a target city tile.

    Valid targets: any city except an ally's (ours, rivals' and city-states).
    Travel is queued end-of-turn; the spy does not appear at the destination until then.
    """
    travel_hash = _SPY_OP_HASHES["TRAVEL"]
    sentinel = SENTINEL
    return " ".join(
        [
            _lua_get_unit(unit_index),
            "local entry = GameInfo.Units[unit:GetType()]",
            f'if not entry or entry.UnitType ~= "UNIT_SPY" then {_bail("ERR:NOT_A_SPY")} end',
            f"local params = {{[UnitOperationTypes.PARAM_X0]={target_x}, [UnitOperationTypes.PARAM_Y0]={target_y}}}",
            f"local ok, can = pcall(function() return UnitManager.CanStartOperation(unit, {travel_hash}, nil, params) end)",
            f"if not ok or not can then",
            _travel_refusal_lua(target_x, target_y),
            "end",
            f"UnitManager.RequestOperation(unit, {travel_hash}, params)",
            f'print("OK:SPY_TRAVEL|Spy en route to ({target_x},{target_y}). Travel completes at end of turn.")',
            f'print("{sentinel}")',
        ]
    )


def build_spy_mission(
    unit_index: int, mission_type: str, target_x: int, target_y: int
) -> str:
    """InGame context: launch a spy mission at a target city tile.

    Offensive missions (anything except COUNTERSPY) require the spy to be physically
    IN the target city. CanStartOperation will return false until arrival.
    """
    op_hash = _SPY_OP_HASHES.get(mission_type.upper())
    sentinel = SENTINEL
    if op_hash is None:
        valid = ", ".join(k for k in _SPY_OP_HASHES if k != "TRAVEL")
        # Echo the unrecognised mission back as a properly serialised literal
        msg = (
            f"ERR:UNKNOWN_MISSION|Unknown mission type {mission_type}. "
            f"Valid missions: {valid}"
        )
        return " ".join([f"print({lua_str(msg)})", f'print("{sentinel}")'])
    # Known mission (case-insensitive match above) — still require a plain
    # identifier before it is interpolated into the literals below.
    lua_ident(mission_type, "mission")
    err_lua = (
        f'"ERR:CANNOT_MISSION|{mission_type} not available at (" .. '
        f"{target_x} .. ',' .. {target_y} .. "
        '"). Spy must be in the target city first (use spy_action travel)."'
    )
    district_lua: list[str] = []
    dist = _DISTRICT_OPS.get(mission_type.upper())
    if dist:
        # Aim at the first district of that type the engine accepts; refuse when none is.
        label = dist.removeprefix("DISTRICT_").title()
        no_target = lua_str(
            f"ERR:CANNOT_MISSION|{mission_type.upper()}: no {label} in the city at "
            f"({target_x},{target_y}) can be targeted."
        )
        # A tile that is not a city is used as given.
        district_lua = [
            f"local tx, ty = {target_x}, {target_y}",
            f"local tcity = CityManager.GetCityAt({target_x}, {target_y})",
            "if tcity then",
            _pick_district_lua(dist, "tcity", "unit", op_hash),
            f"if pickX == nil then {_bail_lua(no_target)} end",
            "tx, ty = pickX, pickY",
            "end",
        ]
    px, py = ("tx", "ty") if dist else (str(target_x), str(target_y))
    return " ".join(
        [
            _lua_get_unit(unit_index),
            "local entry = GameInfo.Units[unit:GetType()]",
            f'if not entry or entry.UnitType ~= "UNIT_SPY" then {_bail("ERR:NOT_A_SPY")} end',
            *district_lua,
            f"local params = {{[UnitOperationTypes.PARAM_X0]={px}, [UnitOperationTypes.PARAM_Y0]={py}}}",
            f"local ok, can = pcall(function() return UnitManager.CanStartOperation(unit, {op_hash}, nil, params) end)",
            f"if not ok or not can then",
            f"  {_bail_lua(err_lua)}",
            "end",
            f"UnitManager.RequestOperation(unit, {op_hash}, params)",
            f'print("OK:SPY_MISSION|{mission_type} mission launched at ({target_x},{target_y}).")',
            f'print("{sentinel}")',
        ]
    )


# Escape route popup (Base/Assets/UI/Popups/EspionageEscape.lua). Button N in that
# popup picks the route named here; button 4 is the city center, on foot.
ESCAPE_POPUP_STATE = "EspionageEscape"
ESCAPE_ROUTE_BUTTONS: dict[str, int] = {
    "AERODROME": 1,
    "HARBOR": 2,
    "COMMERCIAL_HUB": 3,
    "FOOT": 4,
}
# The game's notification passes this placeholder to the open event (NotificationPanel.lua).
_ESCAPE_OPEN_PARAM = 23
_ESCAPE_ROUTE_NAMES_LUA = (
    "{"
    + ", ".join(lua_str(r) for r in sorted(ESCAPE_ROUTE_BUTTONS, key=ESCAPE_ROUTE_BUTTONS.get))
    + "}"
)


def build_escape_popup_probe() -> str:
    """EspionageEscape state, read only: is this the popup, and is it showing?

    Prints ``ESC|VISIBLE``, ``ESC|HIDDEN`` or ``ESC|WRONG_STATE|<context id>``.
    """
    return f"""
if type(OnButton4) ~= "function" or Controls == nil or Controls.Button4 == nil or ContextPtr:GetID() ~= "{ESCAPE_POPUP_STATE}" then {_bail_lua('"ESC|WRONG_STATE|" .. tostring(ContextPtr:GetID())')} end
if ContextPtr:IsHidden() then {_bail("ESC|HIDDEN")} end
{_bail("ESC|VISIBLE")}
"""


def build_escape_popup_open() -> str:
    """InGame context: open the escape popup through its notification's LuaEvent."""
    return f"""
local ok, err = pcall(function() LuaEvents.NotificationPanel_OpenEspionageEscape({_ESCAPE_OPEN_PARAM}) end)
if ok then print("ESC|OPENED") else print("ESC|OPEN_FAILED|" .. (tostring(err):gsub("|", "/"))) end
print("{SENTINEL}")
"""


def build_escape_route_press(route: str) -> str:
    """EspionageEscape state: press the button for ``route`` if the game enables it.

    An unknown route prints ``ERR:UNKNOWN_ROUTE`` and nothing else. Otherwise it
    checks the state and visibility first, then the wanted button. A wrong
    state, a hidden popup or a disabled button returns without pressing. The
    press calls the popup's own OnButtonN function. Prints ``ESC|PRESSED``,
    ``ESC|DISABLED|<enabled routes>``, ``ESC|HIDDEN``, ``ESC|WRONG_STATE|<id>``
    or ``ESC|ERROR|<message>``.
    """
    button = ESCAPE_ROUTE_BUTTONS.get(route)
    if button is None:
        return _bail(
            f"ERR:UNKNOWN_ROUTE|Unknown escape route {route}. "
            f"Use one of: {', '.join(ESCAPE_ROUTE_BUTTONS)}"
        )
    return f"""
if type(OnButton{button}) ~= "function" or Controls == nil or Controls.Button{button} == nil or ContextPtr:GetID() ~= "{ESCAPE_POPUP_STATE}" then {_bail_lua('"ESC|WRONG_STATE|" .. tostring(ContextPtr:GetID())')} end
if ContextPtr:IsHidden() then {_bail("ESC|HIDDEN")} end
local buttons = {{Controls.Button1, Controls.Button2, Controls.Button3, Controls.Button4}}
local names = {_ESCAPE_ROUTE_NAMES_LUA}
local enabled = {{}}
for i = 1, 4 do
    if buttons[i] ~= nil and not buttons[i]:IsDisabled() then enabled[#enabled + 1] = names[i] end
end
if buttons[{button}] == nil or buttons[{button}]:IsDisabled() then {_bail_lua('"ESC|DISABLED|" .. table.concat(enabled, ",")')} end
local ok, err = pcall(OnButton{button})
if not ok then {_bail_lua('"ESC|ERROR|" .. (tostring(err):gsub("|", "/"))')} end
print("ESC|PRESSED")
print("{SENTINEL}")
"""


def parse_escape_popup(lines: list[str]) -> tuple[str, list[str]]:
    """Return (status, fields) from the last ``ESC|`` line, or ("NO_REPLY", []) if none."""
    rows = [line.split("|")[1:] for line in lines if line.startswith("ESC|")]
    if not rows:
        return "NO_REPLY", []
    return rows[-1][0], rows[-1][1:]
