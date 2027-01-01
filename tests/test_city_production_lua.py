"""Production Lua under a stub engine: CANNOT_START reasons and faith prices.

The generated build_produce_item and build_city_production_query run against
a small stub of CityManager, the build queue and GameInfo rows. Results go
back through the Python parsers and narration.
"""

import asyncio

from civ_mcp import lua as lq
from civ_mcp import narrate as nr
from civ_mcp.game_state import GameState, _game_reason_text
from lua_stub import CAPTURE_PRINT, needs_lua, run_generated

# Items: musketman (gold only), apostle (faith only), warrior (gold, but the
# per-unit faith flag is on), a unit the city can't start, and a faith building.
_PRELUDE = (
    CAPTURE_PRINT
    + """
local ME = 0
local LOCALE = {LOC_REQ_NITER = "Requires 20 Niter"}
Game = {GetLocalPlayer = function() return ME end}
Locale = {Lookup = function(s) return LOCALE[s] or tostring(s) end}

local function registry(list, keyField)
    local t = {}
    for _, row in ipairs(list) do t[row[keyField]] = row end
    return setmetatable(t, {__call = function()
        local i = 0
        return function() i = i + 1; return list[i] end
    end})
end

local UNITS = {
    {UnitType = "UNIT_MUSKETMAN", Hash = 101, Cost = 100, PurchaseYield = "YIELD_GOLD"},
    {UnitType = "UNIT_APOSTLE", Hash = 102, Cost = 200, PurchaseYield = "YIELD_FAITH"},
    {UnitType = "UNIT_WARRIOR", Hash = 103, Cost = 20, PurchaseYield = "YIELD_GOLD"},
    {UnitType = "UNIT_NOPE", Hash = 104, Cost = 50, PurchaseYield = "YIELD_FAITH"},
}
local BUILDINGS = {
    {BuildingType = "BUILDING_SHRINE", Hash = 201, Index = 1, Cost = 90,
     PurchaseYield = "YIELD_FAITH", IsWonder = false},
}
GameInfo = {
    Units = registry(UNITS, "UnitType"),
    Buildings = registry(BUILDINGS, "BuildingType"),
    Districts = registry({}, "DistrictType"),
    Projects = registry({}, "ProjectType"),
    Yields = {YIELD_GOLD = {Index = 0}, YIELD_FAITH = {Index = 5}},
}

CityOperationTypes = {BUILD = "BUILD", PARAM_UNIT_TYPE = "OP_UNIT",
    PARAM_BUILDING_TYPE = "OP_BLDG", PARAM_DISTRICT_TYPE = "OP_DIST",
    PARAM_X = "OP_X", PARAM_Y = "OP_Y", PARAM_INSERT_MODE = "OP_MODE", VALUE_EXCLUSIVE = 1}
CityOperationResults = {FAILURE_REASONS = "FAILURE_REASONS"}
CityCommandTypes = {PURCHASE = "PURCHASE", PARAM_UNIT_TYPE = "CP_UNIT",
    PARAM_BUILDING_TYPE = "CP_BLDG", PARAM_YIELD_TYPE = "CP_YIELD",
    PARAM_MILITARY_FORMATION_TYPE = "CP_FORM"}
MilitaryFormationTypes = {STANDARD_MILITARY_FORMATION = 0}

-- Scenario knobs (tests append overrides after this chunk)
local NOT_STARTABLE = {[104] = true}
local START_FAIL = {}
local START_REASONS = {}
local GOLD_COST = {[101] = 300, [103] = 20}
local FAITH_COST = {[102] = 580, [103] = 60, [201] = 120}
local FAITH_FLAG = {[103] = true}
local NOBUY_FAITH = {}

local GOLD = {
    GetPurchaseCost = function(self, yidx, hash)
        if yidx == 0 then return GOLD_COST[hash] or 0 end
        return FAITH_COST[hash] or 0
    end,
    IsUnitFaithPurchaseEnabled = function(self, hash) return FAITH_FLAG[hash] == true end,
    IsBuildingFaithPurchaseEnabled = function() return false end,
}
local BQ = {
    CanProduce = function() return true end,
    GetTurnsLeft = function() return 3 end,
    GetProductionCost = function() return 0 end,
    CurrentlyBuilding = function() return "NONE" end,
}
local OWNED = {HasBuilding = function() return false end, IsPillaged = function() return false end}
local NOTHING = {Members = function() return function() return nil end end}
local CITY = {
    GetX = function() return 10 end,
    GetY = function() return 10 end,
    GetName = function() return "LOC_CITY" end,
    GetPopulation = function() return 3 end,
    GetBuildQueue = function() return BQ end,
    GetGold = function() return GOLD end,
    GetBuildings = function() return OWNED end,
    GetDistricts = function() return NOTHING end,
}
CityManager = {
    GetCity = function() return CITY end,
    CanStartOperation = function(_, _, params)
        local hash = params.OP_UNIT or params.OP_BLDG or params.OP_DIST
        if NOT_STARTABLE[hash] or START_FAIL[hash] then
            return false, {FAILURE_REASONS = START_REASONS[hash] or {}}
        end
        return true, {}
    end,
    RequestOperation = function() end,
    CanStartCommand = function(_, _, isCanStart, tp)
        if isCanStart then return true, {} end
        local yidx = tp.CP_YIELD
        local hash = tp.CP_UNIT or tp.CP_BLDG
        if yidx == 5 and NOBUY_FAITH[hash] then return false, {} end
        return true, {}
    end,
    RequestCommand = function() end,
}
local TRADE = {GetOutgoingRouteCapacity = function() return 3 end}
local PLAYER = {
    GetCities = function() return {Members = function() return function() return nil end end} end,
    GetUnits = function() return NOTHING end,
    GetTrade = function() return TRADE end,
    GetTechs = function() return {HasTech = function() return true end} end,
}
Players = {[0] = PLAYER}
"""
)


def _run(query: str, overrides: str = "") -> list[str]:
    body = query.replace(lq.SENTINEL, "---END---")
    return run_generated(_PRELUDE + overrides, body)


def _produce(overrides: str = "") -> list[str]:
    return _run(lq.build_produce_item(65536, "UNIT", "UNIT_MUSKETMAN"), overrides)


def _listing(overrides: str = "") -> list[str]:
    return _run(lq.build_city_production_query(65536), overrides)


class _StubConn:
    def __init__(self, write_lines: list[list[str]], read_lines: list[list[str]]):
        self._write = list(write_lines)
        self._read = list(read_lines)

    async def execute_write(self, lua: str) -> list[str]:
        return self._write.pop(0)

    async def execute_read(self, lua: str) -> list[str]:
        return self._read.pop(0)


@needs_lua
def test_cannot_start_passes_game_failure_reasons_through() -> None:
    lines = _produce("START_FAIL[101] = true; START_REASONS[101] = {'LOC_REQ_NITER'}")
    assert "REASONS|Requires 20 Niter" in lines
    assert "MAYBE:PRODUCING|UNIT_MUSKETMAN|canStart=false" in lines


@needs_lua
def test_set_city_production_reports_the_game_reason() -> None:
    lines = _produce("START_FAIL[101] = true; START_REASONS[101] = {'LOC_REQ_NITER'}")
    gs = GameState.__new__(GameState)
    gs.conn = _StubConn(
        write_lines=[lines],
        read_lines=[["NOT_SET|current=nil|expected=UNIT_MUSKETMAN"]],
    )
    result = asyncio.run(gs.set_city_production(65536, "UNIT", "UNIT_MUSKETMAN"))
    assert result.startswith("Error: CANNOT_START|UNIT_MUSKETMAN cannot start.")
    assert "Game says: Requires 20 Niter." in result


def test_game_reason_text_drops_trailing_periods_per_reason() -> None:
    assert _game_reason_text("This building requires a Library building.") == (
        "This building requires a Library building"
    )
    assert _game_reason_text("Requires 20 Niter") == "Requires 20 Niter"
    assert (
        _game_reason_text("Needs a Campus.; Needs 2 Iron.  ")
        == "Needs a Campus; Needs 2 Iron"
    )
    assert _game_reason_text(" . ") == ""


def test_cannot_start_hint_has_one_period_after_game_reason() -> None:
    lines = [
        "MAYBE:PRODUCING|BUILDING_UNIVERSITY|canStart=false",
        "REASONS|This building requires a Library building.",
    ]
    gs = GameState.__new__(GameState)
    gs.conn = _StubConn(
        write_lines=[lines],
        read_lines=[["NOT_SET|current=nil|expected=BUILDING_UNIVERSITY"]],
    )
    result = asyncio.run(
        gs.set_city_production(65536, "BUILDING", "BUILDING_UNIVERSITY")
    )
    assert result.startswith("Error: CANNOT_START|BUILDING_UNIVERSITY cannot start.")
    assert (
        "Game says: This building requires a Library building. Hint: UNIVERSITY may require"
        in result
    )
    assert ".." not in result


@needs_lua
def test_production_without_reasons_has_no_reason_line() -> None:
    lines = _produce()
    assert "OK:PRODUCING|UNIT_MUSKETMAN|3 turns" in lines
    assert not any(line.startswith("REASONS|") for line in lines)


@needs_lua
def test_faith_price_listed_for_faith_only_unit() -> None:
    lines = _listing()
    assert "FAITH|UNIT_APOSTLE|580" in lines
    assert "UNIT|UNIT_APOSTLE|200|3|-1" in lines


@needs_lua
def test_faith_price_listed_for_gold_unit_with_faith_flag() -> None:
    lines = _listing()
    assert "UNIT|UNIT_WARRIOR|20|3|20" in lines
    assert "FAITH|UNIT_WARRIOR|60" in lines


@needs_lua
def test_gold_only_unit_gets_no_faith_price() -> None:
    lines = _listing()
    assert "UNIT|UNIT_MUSKETMAN|100|3|300" in lines
    assert not any(line.startswith("FAITH|UNIT_MUSKETMAN") for line in lines)


@needs_lua
def test_faith_building_priced_and_gold_skipped() -> None:
    lines = _listing()
    assert "BUILDING|BUILDING_SHRINE|90|3|-1" in lines
    assert "FAITH|BUILDING_SHRINE|120" in lines


@needs_lua
def test_no_faith_price_when_the_purchase_gate_refuses() -> None:
    lines = _listing("NOBUY_FAITH[102] = true")
    assert not any(line.startswith("FAITH|UNIT_APOSTLE") for line in lines)


@needs_lua
def test_unstartable_unit_is_not_listed_with_a_faith_price() -> None:
    lines = _listing()
    assert not any("UNIT_NOPE" in line for line in lines)


@needs_lua
def test_listing_parses_faith_and_narrates_it() -> None:
    gs = GameState.__new__(GameState)
    gs.conn = _StubConn(write_lines=[_listing()], read_lines=[])
    options = asyncio.run(gs.list_city_production(65536))
    by_name = {o.item_name: o for o in options}
    assert by_name["UNIT_APOSTLE"].faith_cost == 580
    assert by_name["UNIT_APOSTLE"].gold_cost == -1
    assert by_name["UNIT_MUSKETMAN"].faith_cost == -1
    assert by_name["BUILDING_SHRINE"].faith_cost == 120
    text = nr.narrate_city_production(options)
    assert "UNIT_APOSTLE (cost 200, 3 turns, buy: 580 faith)" in text
    assert "buy: 300g" in text


def _wonder_overrides(placed: bool = True, done: bool = False) -> str:
    """Map stub: city plot 1 holds wonder 7 at (63,14) (unfinished unless done); plot 2 is empty."""
    wonder = 7 if placed else -1
    return f"""
GameInfo.Buildings.BUILDING_STATUE_LIBERTY = {{BuildingType = "BUILDING_STATUE_LIBERTY", Hash = 301, Index = 7, Cost = 1000, PurchaseYield = "YIELD_GOLD", IsWonder = true}}
GameInfo.Districts.DISTRICT_CAMPUS = {{DistrictType = "DISTRICT_CAMPUS", Hash = 401, Index = 3}}
local function plot(x, y, wonder, done)
    return {{GetX = function() return x end, GetY = function() return y end,
        GetWonderType = function() return wonder end, IsWonderComplete = function() return done end}}
end
local PLOTS = {{[1] = plot(63, 14, {wonder}, {str(done).lower()}), [2] = plot(64, 14, -1, true)}}
Map = {{
    GetCityPlots = function() return {{GetPurchasedPlots = function() return {{1, 2}} end}} end,
    GetPlotByIndex = function(i) return PLOTS[i] end,
}}
CityManager.RequestOperation = function(_, _, tp)
    print("REQ|" .. tostring(tp.OP_X) .. "|" .. tostring(tp.OP_Y))
end
"""


_LIBERTY_NOTE = "|already placed at (63,14), resumed"


def _produce_item(item_type: str, item_name: str, x=None, y=None, overrides="") -> list[str]:
    return _run(lq.build_produce_item(65536, item_type, item_name, x, y), overrides)


@needs_lua
def test_placed_wonder_resumes_without_coordinates() -> None:
    lines = _produce_item("BUILDING", "BUILDING_STATUE_LIBERTY", overrides=_wonder_overrides())
    assert "REQ|nil|nil" in lines
    assert f"OK:PRODUCING|BUILDING_STATUE_LIBERTY|3 turns{_LIBERTY_NOTE}" in lines
    assert not any(line.startswith("ERR:") for line in lines)


@needs_lua
def test_placed_wonder_ignores_other_coordinates_and_names_its_tile() -> None:
    lines = _produce_item(
        "BUILDING", "BUILDING_STATUE_LIBERTY", 70, 20, _wonder_overrides()
    )
    assert "REQ|nil|nil" in lines
    assert f"OK:PRODUCING|BUILDING_STATUE_LIBERTY|3 turns{_LIBERTY_NOTE}" in lines


@needs_lua
def test_placed_wonder_with_matching_coordinates_resumes_too() -> None:
    lines = _produce_item(
        "BUILDING", "BUILDING_STATUE_LIBERTY", 63, 14, _wonder_overrides()
    )
    assert "REQ|nil|nil" in lines
    assert f"OK:PRODUCING|BUILDING_STATUE_LIBERTY|3 turns{_LIBERTY_NOTE}" in lines


@needs_lua
def test_unplaced_wonder_without_coordinates_is_refused() -> None:
    lines = _produce_item(
        "BUILDING", "BUILDING_STATUE_LIBERTY", overrides=_wonder_overrides(placed=False)
    )
    assert any(
        line.startswith("ERR:MISSING_COORDS|BUILDING_STATUE_LIBERTY is a wonder")
        for line in lines
    )
    assert not any(line.startswith("REQ|") for line in lines)


@needs_lua
def test_finished_wonder_is_not_resumed() -> None:
    lines = _produce_item(
        "BUILDING", "BUILDING_STATUE_LIBERTY", overrides=_wonder_overrides(done=True)
    )
    assert any(line.startswith("ERR:MISSING_COORDS|") for line in lines)
    assert not any(line.startswith("REQ|") for line in lines)


@needs_lua
def test_unplaced_wonder_with_coordinates_is_placed_there() -> None:
    lines = _produce_item(
        "BUILDING", "BUILDING_STATUE_LIBERTY", 70, 20, _wonder_overrides(placed=False)
    )
    assert "REQ|70|20" in lines
    assert "OK:PRODUCING|BUILDING_STATUE_LIBERTY|3 turns" in lines


@needs_lua
def test_ordinary_building_is_unchanged() -> None:
    lines = _produce_item("BUILDING", "BUILDING_SHRINE", overrides=_wonder_overrides())
    assert "REQ|nil|nil" in lines
    assert "OK:PRODUCING|BUILDING_SHRINE|3 turns" in lines
    lines = _produce_item("BUILDING", "BUILDING_SHRINE", 70, 20, _wonder_overrides())
    assert "REQ|70|20" in lines
    assert "OK:PRODUCING|BUILDING_SHRINE|3 turns" in lines


@needs_lua
def test_district_keeps_its_coordinates_and_no_note() -> None:
    lines = _produce_item("DISTRICT", "DISTRICT_CAMPUS", 70, 20, _wonder_overrides())
    assert "REQ|70|20" in lines
    assert "OK:PRODUCING|DISTRICT_CAMPUS|3 turns" in lines
    assert not any(line.startswith("ERR:") for line in lines)


@needs_lua
def test_placed_wonder_result_reaches_the_caller_with_its_tile() -> None:
    lines = _produce_item("BUILDING", "BUILDING_STATUE_LIBERTY", 70, 20, _wonder_overrides())
    gs = GameState.__new__(GameState)
    gs.conn = _StubConn(
        write_lines=[lines],
        read_lines=[["CONFIRMED|3 turns"]],
    )
    result = asyncio.run(
        gs.set_city_production(65536, "BUILDING", "BUILDING_STATUE_LIBERTY", 70, 20)
    )
    assert result == f"PRODUCING|BUILDING_STATUE_LIBERTY|3 turns{_LIBERTY_NOTE}"


@needs_lua
def test_failed_plot_scan_falls_back_to_the_old_rules() -> None:
    broken = (
        _wonder_overrides(placed=True)
        + "Map = {GetCityPlots = function() error('no plots') end}\n"
    )
    lines = _produce_item("BUILDING", "BUILDING_STATUE_LIBERTY", 70, 20, broken)
    assert "REQ|70|20" in lines
    assert "OK:PRODUCING|BUILDING_STATUE_LIBERTY|3 turns" in lines
    lines = _produce_item("BUILDING", "BUILDING_STATUE_LIBERTY", overrides=broken)
    assert any(line.startswith("ERR:MISSING_COORDS|") for line in lines)


# A Landsknecht went into six build queues live (Ludwig T146): the engine takes a
# MustPurchase unit in the queue, but the game's own screen never offers it.
MUST_BUY = "UNITS[1].MustPurchase = true\n"


def test_a_purchase_only_unit_is_refused_as_production():
    out = _produce(MUST_BUY)
    assert any(l.startswith("ERR:BUY_ONLY|UNIT_MUSKETMAN") for l in out), out


def test_a_purchase_only_unit_is_marked_in_the_listing():
    options = lq.parse_city_production_response(_listing(MUST_BUY))
    by_name = {o.item_name: o for o in options}
    assert by_name["UNIT_MUSKETMAN"].buy_only
    assert not by_name["UNIT_WARRIOR"].buy_only
    text = nr.narrate_city_production(options)
    assert "UNIT_MUSKETMAN (cost 100, BUY ONLY, buy: 300g" in text
