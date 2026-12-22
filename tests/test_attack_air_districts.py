"""Air strikes on districts: a city held only by a support unit is struck on its plot, an empty district is pillaged, and a tile with only civilians and no district is refused."""

from __future__ import annotations

import asyncio

import pytest

lupa = pytest.importorskip("lupa.lua51")

import civ_mcp.lua as lq  # noqa: E402
from civ_mcp.game_state import GameState  # noqa: E402

BIPLANE, GREAT_GENERAL, BUILDER, ARMOR, ARCHER = 0, 1, 2, 3, 4
DISTRICT_INDEX = {
    "DISTRICT_CITY_CENTER": 5,
    "DISTRICT_INDUSTRIAL_ZONE": 6,
    "DISTRICT_ENCAMPMENT": 7,
}

FAKE = r"""
Game = {GetLocalPlayer = function() return 0 end}
GameInfo = {
    Units = {
        [0] = {UnitType = "UNIT_BIPLANE", Combat = 80, RangedCombat = 75, Range = 4, Domain = "DOMAIN_AIR", ZoneOfControl = false},
        [1] = {UnitType = "UNIT_GREAT_GENERAL", Combat = 0, RangedCombat = 0, Range = 0, Domain = "DOMAIN_LAND", ZoneOfControl = true},
        [2] = {UnitType = "UNIT_BUILDER", Combat = 0, RangedCombat = 0, Range = 0, Domain = "DOMAIN_LAND", ZoneOfControl = false},
        [3] = {UnitType = "UNIT_MODERN_ARMOR", Combat = 95, RangedCombat = 0, Range = 0, Domain = "DOMAIN_LAND", ZoneOfControl = true},
        [4] = {UnitType = "UNIT_ARCHER", Combat = 15, RangedCombat = 25, Range = 2, Domain = "DOMAIN_LAND", ZoneOfControl = true},
    },
    Districts = {
        DISTRICT_CITY_CENTER = {Index = 5, DistrictType = "DISTRICT_CITY_CENTER"},
        DISTRICT_INDUSTRIAL_ZONE = {Index = 6, DistrictType = "DISTRICT_INDUSTRIAL_ZONE"},
        DISTRICT_ENCAMPMENT = {Index = 7, DistrictType = "DISTRICT_ENCAMPMENT"},
    },
    Features = {},
    Civics = {},
}
GameInfo.Districts[5] = GameInfo.Districts.DISTRICT_CITY_CENTER
GameInfo.Districts[6] = GameInfo.Districts.DISTRICT_INDUSTRIAL_ZONE
GameInfo.Districts[7] = GameInfo.Districts.DISTRICT_ENCAMPMENT
BUILDING_ROWS = {
    {BuildingType = "BUILDING_FACTORY", PrereqDistrict = "DISTRICT_INDUSTRIAL_ZONE", Index = 10},
    {BuildingType = "BUILDING_COAL_POWER_PLANT", PrereqDistrict = "DISTRICT_INDUSTRIAL_ZONE", Index = 11},
    {BuildingType = "BUILDING_WORKSHOP", PrereqDistrict = "DISTRICT_INDUSTRIAL_ZONE", Index = 12},
    {BuildingType = "BUILDING_WALLS", PrereqDistrict = "DISTRICT_CITY_CENTER", Index = 20},
}
GameInfo.Buildings = function()
    local i = 0
    return function()
        i = i + 1
        return BUILDING_ROWS[i]
    end
end
DefenseTypes = {DISTRICT_OUTER = "outer", DISTRICT_GARRISON = "garrison"}
UnitOperationTypes = {PARAM_X = "x", PARAM_Y = "y", PARAM_MODIFIERS = "m",
                      RANGE_ATTACK = "ra", AIR_ATTACK = "aa", MOVE_TO = "mv", REBASE = "rb"}
UnitOperationMoveModifiers = {ATTACK = 1}
Locale = {Lookup = function(s) return s end}
PlayerConfigurations = {}
PlayersVisibility = {[0] = {IsVisible = function() return VISIBLE end}}
Players = {
    [0] = {GetDiplomacy = function() return {IsAtWarWith = function() return true end} end},
}

local W, H = 74, 46
Map = {
    GetPlotDistance = function(x1, y1, x2, y2)
        return math.max(math.abs(x1 - x2), math.abs(y1 - y2))
    end,
    GetGridSize = function() return W, H end,
}
local function plotAt(x, y)
    local here = (x == TARGET_X and y == TARGET_Y)
    return {
        GetX = function() return x end, GetY = function() return y end,
        GetIndex = function() return y * W + x end,
        IsCity = function() return here and IS_CITY end,
        GetOwner = function() return here and 4 or -1 end,
        GetDistrictType = function()
            if here and DISTRICT_IDX then return DISTRICT_IDX end
            return -1
        end,
        GetImprovementType = function() return -1 end,
        IsWater = function() return false end,
        IsMountain = function() return false end,
        IsHills = function() return false end,
        GetFeatureType = function() return -1 end,
        GetRouteType = function() return -1 end,
        IsRiverCrossingToPlot = function() return false end,
    }
end
Map.GetPlot = plotAt
Map.GetPlotByIndex = function(i) return plotAt(i % W, math.floor(i / W)) end
Map.GetAdjacentPlot = function(x, y, d)
    local dx = {1, 0, -1, -1, 0, 1}
    local dy = {0, 1, 1, 0, -1, -1}
    return plotAt(x + dx[d + 1], y + dy[d + 1])
end
Map.GetUnitsAt = function(x, y)
    if x ~= TARGET_X or y ~= TARGET_Y or #TILE_UNITS == 0 then return nil end
    return {Units = function()
        local i = 0
        return function()
            i = i + 1
            return TILE_UNITS[i]
        end
    end}
end

local function makeUnit(typeIdx)
    return {
        GetX = function() return TARGET_X end, GetY = function() return TARGET_Y end,
        GetOwner = function() return 2 end,
        GetType = function() return typeIdx end,
        GetMaxDamage = function() return 100 end, GetDamage = function() return 0 end,
        GetMovesRemaining = function() return 2 end,
        GetRange = function() return 1 end,
        HasMovedIntoZOC = function() return false end,
        GetExperience = function() return {HasPromotion = function() return false end} end,
    }
end
KIND_INDEX = {GG = 1, BUILDER = 2, ARMOR = 3}
TILE_UNITS = {}
for _, k in ipairs(UNIT_KINDS) do
    TILE_UNITS[#TILE_UNITS + 1] = makeUnit(KIND_INDEX[k])
end

local garrison = {max = GAR_MAX, dmg = 0}
local walls = {max = OUTER_MAX, dmg = 0}
local district = {
    GetX = function() return TARGET_X end, GetY = function() return TARGET_Y end,
    GetType = function() return DISTRICT_IDX or -1 end,
    GetMaxDamage = function(_, kind)
        if kind == DefenseTypes.DISTRICT_GARRISON then return garrison.max end
        return walls.max
    end,
    GetDamage = function(_, kind)
        if kind == DefenseTypes.DISTRICT_GARRISON then return garrison.dmg end
        return walls.dmg
    end,
    IsPillaged = function() return PILLAGED_DISTRICT end,
}
local pillagedBuildings = {}
for _, b in ipairs(PILLAGED_BUILDINGS) do pillagedBuildings[b] = true end
local city = {
    GetX = function() return TARGET_X end, GetY = function() return TARGET_Y end,
    GetName = function() return "JONKOPING" end,
    GetOwner = function() return 4 end,
    GetDistricts = function() return {Members = function() return ipairs({district}) end} end,
    GetBuildings = function()
        return {
            HasBuilding = function(_, idx) return idx ~= nil end,
            IsPillaged = function(_, idx)
                for _, row in ipairs(BUILDING_ROWS) do
                    if row.Index == idx then return pillagedBuildings[row.BuildingType] == true end
                end
                return false
            end,
        }
    end,
}
Cities = {
    GetPlotPurchaseCity = function(plot)
        if plot:GetOwner() == 4 and plot:GetDistrictType() >= 0 then return city end
        return nil
    end,
}

local attacker = {
    GetX = function() return ATT_X end, GetY = function() return ATT_Y end,
    GetType = function() return ATTACKER_TYPE end,
    GetMaxDamage = function() return 100 end, GetDamage = function() return 0 end,
    GetMovesRemaining = function() return 2 end,
    GetRange = function() return 4 end,
    HasMovedIntoZOC = function() return false end,
    GetExperience = function() return {HasPromotion = function() return false end} end,
}
UnitManager = {
    GetUnit = function() return attacker end,
    CanStartOperation = function(_, op, _, params)
        if op == "aa" then
            if type(params) == "table" then return AA_PLOT_OK end
            return AA_GENERIC
        end
        return false
    end,
    GetMoveToPath = function() return {} end,
    RequestOperation = function(_, op, params)
        REQ[#REQ + 1] = op
        REQ_PARAMS[#REQ] = params
    end,
}
"""


def _run(
    *,
    target: tuple[int, int] = (38, 8),
    attacker: int = BIPLANE,
    district: str | None = None,
    city_center: bool = False,
    units: tuple[str, ...] = (),
    garrison: tuple[int, int] = (0, 0),
    outer: int = 0,
    pillaged_district: bool = False,
    pillaged_buildings: tuple[str, ...] = (),
    plot_ok: bool = True,
    generic_ok: bool = True,
    visible: bool = True,
    extra_lua: str = "",
) -> tuple[list[str], list[str]]:
    lua = lupa.LuaRuntime(unpack_returned_tuples=True)
    lines: list[str] = []
    g = lua.globals()
    g.print = lambda *v: lines.append("\t".join(str(x) for x in v))
    g.TARGET_X, g.TARGET_Y = target
    g.ATT_X, g.ATT_Y = 36, 8
    g.ATTACKER_TYPE = attacker
    g.DISTRICT_IDX = DISTRICT_INDEX[district] if district else None
    g.IS_CITY = city_center
    g.UNIT_KINDS = lua.table(*units)
    g.GAR_MAX = garrison[1]
    g.OUTER_MAX = outer
    g.PILLAGED_DISTRICT = pillaged_district
    g.PILLAGED_BUILDINGS = lua.table(*pillaged_buildings)
    g.AA_PLOT_OK = plot_ok
    g.AA_GENERIC = generic_ok
    g.VISIBLE = visible
    lua.execute("REQ = {}; REQ_PARAMS = {}")
    lua.execute(FAKE)
    if extra_lua:
        lua.execute(extra_lua)
    lua.execute(lq.build_attack_unit(1, target[0], target[1]))
    req = lua.globals().REQ
    return lines, [req[i] for i in range(1, len(req) + 1)]


def _first(lines: list[str], prefix: str) -> str:
    return next(l for l in lines if l.startswith(prefix))


# ---------------------------------------------------------------------------
# City held only by a support unit
# ---------------------------------------------------------------------------


def test_city_held_only_by_a_great_general_is_struck_when_the_targeted_check_passes() -> (
    None
):
    lines, requests = _run(
        district="DISTRICT_CITY_CENTER",
        city_center=True,
        units=("GG",),
        garrison=(200, 200),
        outer=100,
        plot_ok=True,
        generic_ok=True,
        visible=True,
    )
    assert requests == ["aa"]
    attack = _first(lines, "OK:AIR_ATTACK|")
    assert attack == (
        "OK:AIR_ATTACK|target:CITY_CENTER (JONKOPING) at (38,8)|pre_hp:200/200"
        "|bomber HP:100|range:4 dist:2|from:36,8|city_owner:4"
    )


def test_city_held_only_by_a_great_general_is_refused_when_the_targeted_check_fails() -> (
    None
):
    # No fallback to the targetless check: a general's ability to strike does not make this city a legal target
    lines, requests = _run(
        district="DISTRICT_CITY_CENTER",
        city_center=True,
        units=("GG",),
        garrison=(200, 200),
        outer=100,
        plot_ok=False,
        generic_ok=True,
        visible=True,
    )
    assert requests == []
    assert any(
        l.startswith(
            "ERR:ATTACK_BLOCKED|Cannot air-attack CITY_CENTER (JONKOPING) at (38,8)."
        )
        for l in lines
    )


def test_city_held_only_by_a_great_general_is_refused_when_the_tile_is_not_visible() -> (
    None
):
    lines, requests = _run(
        district="DISTRICT_CITY_CENTER",
        city_center=True,
        units=("GG",),
        garrison=(200, 200),
        outer=100,
        plot_ok=False,
        generic_ok=True,
        visible=False,
    )
    assert requests == []
    assert any(
        l.startswith(
            "ERR:ATTACK_BLOCKED|Cannot air-attack CITY_CENTER (JONKOPING) at (38,8)."
        )
        for l in lines
    )


def test_support_only_tile_without_a_district_is_refused_as_a_wasted_strike() -> None:
    lines, requests = _run(units=("BUILDER",), plot_ok=True)
    assert requests == []
    refusal = _first(lines, "ERR:NO_AIR_TARGET|")
    assert refusal.startswith(
        "ERR:NO_AIR_TARGET|Only UNIT_BUILDER (support or civilian, no combat strength) at (38,8)"
    )
    assert "would be wasted" in refusal


def test_military_unit_on_a_plain_tile_still_gets_the_unit_strike() -> None:
    lines, requests = _run(units=("ARMOR",), plot_ok=True)
    assert requests == ["aa"]
    assert _first(lines, "OK:AIR_ATTACK|").startswith(
        "OK:AIR_ATTACK|target:UNIT_MODERN_ARMOR at (38,8)"
    )


# ---------------------------------------------------------------------------
# Districts
# ---------------------------------------------------------------------------


def test_empty_industrial_zone_is_struck_for_pillage() -> None:
    lines, requests = _run(district="DISTRICT_INDUSTRIAL_ZONE", units=(), plot_ok=True)
    assert requests == ["aa"]
    attack = _first(lines, "OK:AIR_ATTACK|")
    assert attack == (
        "OK:AIR_ATTACK|target:DISTRICT_INDUSTRIAL_ZONE (JONKOPING) at (38,8)|pre_hp:0/0"
        "|bomber HP:100|range:4 dist:2|from:36,8|district_owner:4"
    )
    assert "PRE_STATE|GARRISON|0|0" in lines
    assert "PRE_STATE|OUTER|0|0" in lines
    assert not any(l.startswith("PRE_STATE|PILLAGED|") for l in lines)


def test_pre_strike_state_lists_buildings_that_are_already_pillaged() -> None:
    lines, requests = _run(
        district="DISTRICT_INDUSTRIAL_ZONE",
        units=(),
        plot_ok=True,
        pillaged_buildings=("BUILDING_WORKSHOP",),
    )
    assert requests == ["aa"]
    assert "PRE_STATE|PILLAGED|BUILDING_WORKSHOP" in lines


def test_empty_industrial_zone_is_refused_when_the_engine_refuses_the_strike() -> None:
    lines, requests = _run(district="DISTRICT_INDUSTRIAL_ZONE", units=(), plot_ok=False)
    assert requests == []
    assert any(
        l.startswith(
            "ERR:ATTACK_BLOCKED|Cannot air-attack DISTRICT_INDUSTRIAL_ZONE (JONKOPING)"
        )
        for l in lines
    )


def test_encampment_with_a_military_unit_strikes_the_district_and_its_garrison() -> (
    None
):
    lines, requests = _run(
        district="DISTRICT_ENCAMPMENT",
        units=("ARMOR",),
        garrison=(100, 100),
        plot_ok=True,
    )
    assert requests == ["aa"]
    assert _first(lines, "OK:AIR_ATTACK|").startswith(
        "OK:AIR_ATTACK|target:DISTRICT_ENCAMPMENT (JONKOPING) at (38,8)|pre_hp:100/100|"
    )
    assert "PRE_STATE|GARRISON|100|100" in lines


def test_military_unit_on_a_district_without_garrison_hp_is_still_the_unit_target() -> (
    None
):
    lines, requests = _run(
        district="DISTRICT_INDUSTRIAL_ZONE",
        units=("ARMOR",),
        garrison=(0, 0),
        plot_ok=True,
    )
    assert requests == ["aa"]
    assert _first(lines, "OK:AIR_ATTACK|").startswith(
        "OK:AIR_ATTACK|target:UNIT_MODERN_ARMOR at (38,8)"
    )
    assert not any(l.startswith("PRE_STATE|") for l in lines)


def test_ranged_attackers_do_not_strike_empty_districts() -> None:
    lines, requests = _run(
        attacker=ARCHER, district="DISTRICT_INDUSTRIAL_ZONE", units=()
    )
    assert requests == []
    assert any(l.startswith("ERR:NO_ENEMY|No hostile unit at (38,8)") for l in lines)


# ---------------------------------------------------------------------------
# Python side: the district report after the strike
# ---------------------------------------------------------------------------


class _Conn:
    """Scripted game for one strike on a district: the attack line, then state reads in order."""

    def __init__(self, attack_lines: list[str], states: list[list[str]]):
        self.attack_lines = attack_lines
        self.states = states
        self.state_reads = 0

    async def execute_write(self, lua: str, timeout: float = 5.0):
        if 'civmcpPrintDistrictState("STATE"' in lua:
            idx = min(self.state_reads, len(self.states) - 1)
            self.state_reads += 1
            return self.states[idx]
        if "ESTIMATE|" in lua:
            return []
        return self.attack_lines


@pytest.fixture
def no_wait(monkeypatch):
    async def no_popup(*a, **k):
        return ""

    async def fast(_s):
        return None

    monkeypatch.setattr(asyncio, "sleep", fast)
    return no_popup


PRE = ["STATE|GARRISON|0|0", "STATE|OUTER|0|0"]
PRE_LINES = ["PRE_STATE|GARRISON|0|0", "PRE_STATE|OUTER|0|0"]
DISTRICT_ATTACK = (
    "OK:AIR_ATTACK|target:DISTRICT_INDUSTRIAL_ZONE (JONKOPING) at (38,8)|pre_hp:0/0"
    "|bomber HP:100|range:4 dist:2|from:36,8|district_owner:4"
)


def _strike(conn: _Conn, monkeypatch, no_popup) -> str:
    gs = GameState(conn)  # type: ignore[arg-type]
    monkeypatch.setattr(gs, "dismiss_popup", no_popup)
    return asyncio.run(gs.attack_unit(1, 38, 8))


def test_strike_on_a_district_reports_what_got_pillaged(no_wait, monkeypatch) -> None:
    conn = _Conn(
        PRE_LINES + [DISTRICT_ATTACK],
        [
            PRE
            + [
                "STATE|PILLAGED|BUILDING_FACTORY",
                "STATE|PILLAGED|BUILDING_COAL_POWER_PLANT",
            ]
        ],
    )
    out = _strike(conn, monkeypatch, no_wait)
    assert out.startswith("AIR_ATTACK|target:DISTRICT_INDUSTRIAL_ZONE (JONKOPING)")
    assert (
        "\n  Post-combat: pillaged: BUILDING_COAL_POWER_PLANT, BUILDING_FACTORY" in out
    )
    assert "no change seen" not in out
    assert conn.state_reads == 1


def test_strike_report_waits_for_the_pillage_to_show_up(no_wait, monkeypatch) -> None:
    conn = _Conn(
        PRE_LINES + [DISTRICT_ATTACK],
        [PRE, PRE, PRE + ["STATE|PILLAGED|BUILDING_WORKSHOP"]],
    )
    out = _strike(conn, monkeypatch, no_wait)
    assert "pillaged: BUILDING_WORKSHOP" in out
    assert conn.state_reads == 3


def test_strike_reports_no_change_when_nothing_moves(no_wait, monkeypatch) -> None:
    conn = _Conn(PRE_LINES + [DISTRICT_ATTACK], [PRE])
    out = _strike(conn, monkeypatch, no_wait)
    assert "pillaged: nothing new" in out
    assert "no change seen in ~1s" in out


def test_city_strike_keeps_the_city_report_not_the_district_one(
    no_wait, monkeypatch
) -> None:
    attack = (
        "OK:AIR_ATTACK|target:CITY_CENTER (JONKOPING) at (38,8)|pre_hp:200/200"
        "|bomber HP:100|range:4 dist:2|from:36,8|city_owner:4"
    )
    followup = [
        "ATTACKER|100/100|36,8",
        "UNIT|UNIT_GREAT_GENERAL|0/100|owner:4",
        "CITY_OWNER|4",
        "CITY_DEF|wall:50/100|garrison:150/200",
    ]

    class _CityConn:
        async def execute_write(self, lua: str, timeout: float = 5.0):
            if "ATTACKER|" in lua:
                return followup
            if "ESTIMATE|" in lua:
                return []
            return [attack]

    gs = GameState(_CityConn())  # type: ignore[arg-type]
    gs._local_player_id = 0
    monkeypatch.setattr(gs, "dismiss_popup", no_wait)
    out = asyncio.run(gs.attack_unit(1, 38, 8))
    assert "city walls: 50/100, garrison: 150/200" in out
    assert "Post-combat: pillaged" not in out


# ---------------------------------------------------------------------------
# Parsers and the state query
# ---------------------------------------------------------------------------


def test_state_query_reads_the_district_through_the_plot_owner() -> None:
    src = lq.build_district_state_query(38, 8)
    assert 'civmcpPrintDistrictState("STATE", 38, 8)' in src
    assert "Cities.GetPlotPurchaseCity" in src
    assert "IsPillaged" in src
    assert "GameInfo.Buildings()" in src


def test_parse_district_state_reads_garrison_walls_and_pillage() -> None:
    state = lq.parse_district_state(
        [
            "noise",
            "STATE|GARRISON|150|200",
            "STATE|OUTER|40|100",
            "STATE|PILLAGED|BUILDING_FACTORY",
        ]
    )
    assert state == lq.DistrictState(
        (150, 200), (40, 100), frozenset({"BUILDING_FACTORY"})
    )


def test_parse_district_state_without_a_garrison_line_is_none() -> None:
    assert lq.parse_district_state(["STATE|OUTER|0|0"]) is None
    assert lq.parse_district_state([]) is None


def test_parse_district_state_uses_the_prefix() -> None:
    lines = ["PRE_STATE|GARRISON|1|2", "STATE|GARRISON|9|9"]
    assert lq.parse_district_state(lines, "PRE_STATE") == lq.DistrictState(
        (1, 2), (0, 0), frozenset()
    )


# ---------------------------------------------------------------------------
# Melee and ranged attacks on a district with garrison HP and no unit on it
# (the tile move refuses as DEFENDED_DISTRICT). The engine answers the range, move-attack and path checks.
# ---------------------------------------------------------------------------


def _ground(*, ranged_ok: bool, move_ok: bool) -> str:
    return f"""
RA_OK = {"true" if ranged_ok else "false"}
MV_OK = {"true" if move_ok else "false"}
local baseCan = UnitManager.CanStartOperation
UnitManager.CanStartOperation = function(u, op, x, params)
    if op == "ra" then return RA_OK end
    if op == "mv" then return MV_OK end
    return baseCan(u, op, x, params)
end
UnitManager.GetMoveToPath = function(_, idx) return {{idx}} end
local baseRequest = UnitManager.RequestOperation
UnitManager.RequestOperation = function(u, op, params)
    baseRequest(u, op, params)
    if op == "mv" then ATT_X = 37 end
end
"""


def test_melee_attack_on_an_empty_district_with_garrison_hp_is_sent_as_a_move_attack() -> (
    None
):
    lines, requests = _run(
        attacker=ARMOR,
        district="DISTRICT_ENCAMPMENT",
        units=(),
        garrison=(100, 100),
        plot_ok=False,
        extra_lua=_ground(ranged_ok=False, move_ok=True),
    )
    assert requests == ["mv"]
    assert _first(lines, "OK:MELEE_ATTACK|") == (
        "OK:MELEE_ATTACK|target:DISTRICT_ENCAMPMENT (JONKOPING) at (38,8)|enemy HP:100 -> ?/100"
        "|your HP:100 -> ? CS:95|from:37,8|district_owner:4"
    )
    assert "PRE_STATE|GARRISON|100|100" in lines


def test_melee_attack_on_a_district_the_engine_refuses_is_attack_blocked() -> None:
    lines, requests = _run(
        attacker=ARMOR,
        district="DISTRICT_ENCAMPMENT",
        units=(),
        garrison=(100, 100),
        plot_ok=False,
        extra_lua=_ground(ranged_ok=False, move_ok=False),
    )
    assert requests == []
    assert any(
        l.startswith(
            "ERR:ATTACK_BLOCKED|Cannot attack DISTRICT_ENCAMPMENT (JONKOPING) at (38,8)"
        )
        for l in lines
    )


def test_ranged_attack_on_a_district_with_garrison_hp_is_sent_to_the_district() -> None:
    lines, requests = _run(
        attacker=ARCHER,
        district="DISTRICT_ENCAMPMENT",
        units=(),
        garrison=(100, 100),
        extra_lua=_ground(ranged_ok=True, move_ok=False),
    )
    assert requests == ["ra"]
    assert _first(lines, "OK:RANGE_ATTACK|") == (
        "OK:RANGE_ATTACK|target:DISTRICT_ENCAMPMENT (JONKOPING) at (38,8)|pre_hp:100/100"
        "|your HP:100|range:4 dist:2|from:36,8|district_owner:4"
    )


def test_ground_attack_on_a_district_without_garrison_hp_is_still_no_enemy() -> None:
    lines, requests = _run(
        attacker=ARMOR,
        district="DISTRICT_INDUSTRIAL_ZONE",
        units=(),
        garrison=(0, 0),
        plot_ok=False,
        extra_lua=_ground(ranged_ok=False, move_ok=True),
    )
    assert requests == []
    assert any(l.startswith("ERR:NO_ENEMY|No hostile unit at (38,8)") for l in lines)


class _GroundConn:
    """A melee strike on an empty district: the strike lines, district reads, then our unit's read."""

    def __init__(
        self, strike_lines: list[str], states: list[list[str]], attacker: list[str]
    ):
        self.strike_lines = strike_lines
        self.states = states
        self.attacker = attacker
        self.state_reads = 0

    async def execute_write(self, lua: str, timeout: float = 5.0):
        if 'civmcpPrintDistrictState("STATE"' in lua:
            idx = min(self.state_reads, len(self.states) - 1)
            self.state_reads += 1
            return self.states[idx]
        if "ESTIMATE|" in lua:
            return []
        if "ATTACKER|" in lua:
            return self.attacker
        return self.strike_lines


MELEE_DISTRICT = (
    "OK:MELEE_ATTACK|target:DISTRICT_ENCAMPMENT (JONKOPING) at (38,8)|enemy HP:100 -> ?/100"
    "|your HP:100 -> ? CS:95|from:37,8|district_owner:4"
)
ENCAMPMENT_PRE = ["PRE_STATE|GARRISON|100|100", "PRE_STATE|OUTER|0|0"]


@pytest.mark.parametrize(
    "header",
    [MELEE_DISTRICT, MELEE_DISTRICT.replace("OK:MELEE_ATTACK", "OK:RANGE_ATTACK")],
)
def test_ground_strike_on_a_district_reports_the_garrison_and_our_unit_not_a_kill(
    no_wait, monkeypatch, header: str
) -> None:
    conn = _GroundConn(
        ENCAMPMENT_PRE + [header],
        [["STATE|GARRISON|60|100", "STATE|OUTER|0|0"]],
        ["ATTACKER|95/100|37,8", "CITY_OWNER|4"],
    )
    out = _strike(conn, monkeypatch, no_wait)
    assert out.startswith(
        header[3:].split("|", 1)[0] + "|target:DISTRICT_ENCAMPMENT (JONKOPING)"
    )
    assert (
        "Post-combat: garrison 60/100 (was 100/100); pillaged: nothing new; your HP now 95/100"
        in out
    )
    assert "killed" not in out and "eliminated" not in out.lower()
