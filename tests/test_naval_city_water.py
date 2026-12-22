"""A ship queued in a city warns when the water next to the city is a lake or a sea that is not the main ocean."""

from __future__ import annotations

import pytest

lupa = pytest.importorskip("lupa.lua51")

import civ_mcp.lua as lq  # noqa: E402

MAIN_OCEAN, LAKE, INLAND_SEA = 65536, 12, 7
MAIN_COUNT = 2044
DISTRICT_INDEX = {
    "DISTRICT_CAMPUS": 3,
    "DISTRICT_HARBOR": 7,
    "DISTRICT_ROYAL_NAVY_DOCKYARD": 8,
    "DISTRICT_COTHON": 9,
}

FAKE = r"""
Game = {GetLocalPlayer = function() return 0 end}
GameInfo = {Units = {
    UNIT_FRIGATE = {UnitType = "UNIT_FRIGATE", Domain = "DOMAIN_SEA"},
    UNIT_WARRIOR = {UnitType = "UNIT_WARRIOR", Domain = "DOMAIN_LAND"},
}, Districts = {DISTRICT_CAMPUS = {Index = 3}, DISTRICT_HARBOR = {Index = 7},
    DISTRICT_ROYAL_NAVY_DOCKYARD = {Index = 8}, DISTRICT_COTHON = {Index = 9}}}
DISTRICT_REPLACES = {
    {CivUniqueDistrictType = "DISTRICT_ROYAL_NAVY_DOCKYARD", ReplacesDistrictType = "DISTRICT_HARBOR"},
    {CivUniqueDistrictType = "DISTRICT_COTHON", ReplacesDistrictType = "DISTRICT_HARBOR"},
    {CivUniqueDistrictType = "DISTRICT_HANSA", ReplacesDistrictType = "DISTRICT_INDUSTRIAL_ZONE"},
}
GameInfo.DistrictReplaces = function()
    local i = 0
    return function() i = i + 1; return DISTRICT_REPLACES[i] end
end
HARBOR_CITY = false
CITY_DISTRICT = 0
LAUNCH = {water = true, area = 12}
LAUNCH_X, LAUNCH_Y = 11, 10
NUMERIC_AREAS = false
local CITY = {GetX = function() return 10 end, GetY = function() return 10 end}
CITY.GetDistricts = function()
    local list = {}
    if HARBOR_CITY then
        list[1] = {GetType = function() return CITY_DISTRICT end,
            GetX = function() return LAUNCH_X end, GetY = function() return LAUNCH_Y end}
    end
    return {Members = function()
        local i = 0
        return function()
            i = i + 1
            if list[i] then return i, list[i] end
        end
    end}
end
Players = {[0] = {GetCities = function()
    return {FindID = function() return CITY end}
end}}
local function area(id)
    return {GetID = function() return id end, GetPlotCount = function() return AREA_COUNT[id] end}
end
local function plotFromSpec(spec)
    return {
        IsWater = function() return spec.water == true end,
        GetArea = function()
            if NUMERIC_AREAS then return spec.area end
            return area(spec.area)
        end,
    }
end
Map = {
    GetAdjacentPlot = function(x, y, d)
        -- ADJ describes the city's neighbours; the launch tile's neighbours are land
        if x == LAUNCH_X and y == LAUNCH_Y then return plotFromSpec({water = false}) end
        local spec = ADJ[d] or {water = false}
        return plotFromSpec(spec)
    end,
    GetPlotCount = function() return #WORLD end,
    GetPlotByIndex = function(i) return plotFromSpec(WORLD[i + 1]) end,
    GetPlot = function(x, y)
        if x == LAUNCH_X and y == LAUNCH_Y then return plotFromSpec(LAUNCH) end
        return plotFromSpec({water = false})
    end,
}
"""


# The world has the real plot counts of each area, so a numeric area id is counted to the same totals
WORLD_BUILD = f"""
WORLD = {{}}
for i = 1, {MAIN_COUNT} do WORLD[#WORLD + 1] = {{water = true, area = {MAIN_OCEAN}}} end
for i = 1, 387 do WORLD[#WORLD + 1] = {{water = true, area = {INLAND_SEA}}} end
WORLD[#WORLD + 1] = {{water = true, area = {LAKE}}}
WORLD[#WORLD + 1] = {{water = false}}
"""


def _run(
    unit: str,
    adjacent: dict[int, tuple[bool, int]],
    *,
    numeric: bool = False,
    harbor: bool = False,
    district: str | None = None,
    launch: tuple[bool, int] = (True, LAKE),
    extra: str = "",
) -> list[str]:
    lua = lupa.LuaRuntime(unpack_returned_tuples=True)
    lines: list[str] = []
    g = lua.globals()
    g.print = lambda *v: lines.append("\t".join(str(x) for x in v))
    adj_rows = ", ".join(
        f"[{d}] = {{water = {str(w).lower()}, area = {a}}}"
        for d, (w, a) in adjacent.items()
    )
    lua.execute(
        f"AREA_COUNT = {{[{MAIN_OCEAN}] = {MAIN_COUNT}, [{LAKE}] = 1, [{INLAND_SEA}] = 387}}\n"
        f"ADJ = {{{adj_rows}}}\n" + WORLD_BUILD
    )
    lua.execute(FAKE)
    city_district = district or ("DISTRICT_HARBOR" if harbor else None)
    lua.execute(
        f"NUMERIC_AREAS = {str(numeric).lower()}"
        f"; HARBOR_CITY = {str(city_district is not None).lower()}"
        f"; CITY_DISTRICT = {DISTRICT_INDEX.get(city_district, 0)}"
        f"; LAUNCH = {{water = {str(launch[0]).lower()}, area = {launch[1]}}}"
    )
    if extra:
        lua.execute(extra)
    src = lq.build_city_naval_water_query(4, unit)
    lua.execute(src)
    return lines


def test_a_lake_next_to_the_city_warns_that_ships_cannot_leave() -> None:
    lines = _run("UNIT_FRIGATE", {0: (True, LAKE)})
    water = lq.parse_city_naval_water(lines)
    assert water == (1, LAKE, MAIN_COUNT, MAIN_OCEAN)
    assert lq.naval_water_warning(water) == (
        "Warning: this city's water is a lake/inland sea of 1 tiles; ships can't leave."
    )


def test_a_separate_inland_sea_warns_that_it_cannot_reach_the_main_ocean() -> None:
    lines = _run("UNIT_FRIGATE", {2: (True, INLAND_SEA)})
    water = lq.parse_city_naval_water(lines)
    assert lq.naval_water_warning(water) == (
        "Warning: this city's water is a separate sea of 387 tiles (the largest on the map is "
        "2044); a ship built here can't reach the main ocean."
    )


def test_a_city_on_the_main_ocean_gets_no_warning() -> None:
    lines = _run("UNIT_FRIGATE", {1: (True, MAIN_OCEAN)})
    assert lq.naval_water_warning(lq.parse_city_naval_water(lines)) == ""


def test_a_city_with_no_adjacent_water_warns_that_no_ship_can_leave() -> None:
    lines = _run("UNIT_FRIGATE", {})
    water = lq.parse_city_naval_water(lines)
    assert water == (0, -1, MAIN_COUNT, MAIN_OCEAN)
    assert "no water touches this city" in lq.naval_water_warning(water)


def test_a_land_unit_is_not_checked() -> None:
    lines = _run("UNIT_WARRIOR", {0: (True, LAKE)})
    assert lines[0] == "NAVAL|0"
    assert lq.parse_city_naval_water(lines) is None
    assert lq.naval_water_warning(None) == ""


def test_the_lake_threshold_is_forty_tiles() -> None:
    assert lq.naval_water_warning((40, 5, MAIN_COUNT, 5)).startswith(
        "Warning: this city's water is a lake"
    )
    assert lq.naval_water_warning((41, 5, MAIN_COUNT, 5)) == ""


def test_parse_reads_the_four_numbers_and_ignores_other_lines() -> None:
    assert lq.parse_city_naval_water(["noise", "NAVAL|1|12|3|2044|5"]) == (
        12,
        3,
        2044,
        5,
    )
    assert lq.parse_city_naval_water(["NAVAL|1|x|3|2044|5"]) is None
    assert lq.parse_city_naval_water([]) is None


class _Conn:
    def __init__(self, reply: list[str]):
        self.reply = reply
        self.reads: list[str] = []

    async def execute_read(self, lua: str, timeout: float = 5.0):
        self.reads.append(lua)
        return self.reply


def test_game_state_adds_the_warning_line_for_a_ship_on_a_lake() -> None:
    import asyncio

    from civ_mcp.game_state import GameState

    conn = _Conn(["NAVAL|1|1|12|2044|65536"])
    out = asyncio.run(GameState(conn).naval_city_warning(4, "UNIT_FRIGATE"))  # type: ignore[arg-type]
    assert out.startswith(
        "\nWarning: this city's water is a lake/inland sea of 1 tiles"
    )


def test_game_state_adds_nothing_for_a_land_unit_or_a_city_on_the_main_ocean() -> None:
    import asyncio

    from civ_mcp.game_state import GameState

    for reply in (["NAVAL|0"], ["NAVAL|1|2044|65536|2044|65536"]):
        conn = _Conn(reply)
        assert asyncio.run(GameState(conn).naval_city_warning(4, "UNIT_WARRIOR")) == ""  # type: ignore[arg-type]


def test_game_state_swallows_a_failed_water_read() -> None:
    import asyncio

    from civ_mcp.game_state import GameState

    class _Broken:
        async def execute_read(self, lua: str, timeout: float = 5.0):
            raise RuntimeError("tuner gone")

    assert asyncio.run(GameState(_Broken()).naval_city_warning(4, "UNIT_FRIGATE")) == ""  # type: ignore[arg-type]


def test_numeric_area_ids_are_counted_over_the_map() -> None:
    lines = _run("UNIT_FRIGATE", {0: (True, LAKE)}, numeric=True)
    water = lq.parse_city_naval_water(lines)
    assert water == (1, LAKE, MAIN_COUNT, MAIN_OCEAN)
    assert lq.naval_water_warning(water).startswith(
        "Warning: this city's water is a lake"
    )


def test_numeric_area_ids_find_a_separate_inland_sea() -> None:
    lines = _run("UNIT_FRIGATE", {2: (True, INLAND_SEA)}, numeric=True)
    assert lq.parse_city_naval_water(lines) == (387, INLAND_SEA, MAIN_COUNT, MAIN_OCEAN)


def test_numeric_area_ids_on_the_main_ocean_give_no_warning() -> None:
    lines = _run("UNIT_FRIGATE", {1: (True, MAIN_OCEAN)}, numeric=True)
    assert lq.naval_water_warning(lq.parse_city_naval_water(lines)) == ""


def test_a_failing_area_read_reports_an_error_line() -> None:
    lines = _run(
        "UNIT_FRIGATE",
        {0: (True, LAKE)},
        extra="Map.GetAdjacentPlot = function() error('bad plot|x') end",
    )
    assert lines[0].startswith("NAVAL|ERR|")
    assert "|" not in lines[0][len("NAVAL|ERR|") :]
    assert lq.parse_city_naval_water(lines) is None


def test_game_state_logs_and_skips_a_lua_failure() -> None:
    import asyncio

    from civ_mcp.game_state import GameState

    conn = _Conn(["NAVAL|ERR|bad plot"])
    assert asyncio.run(GameState(conn).naval_city_warning(4, "UNIT_FRIGATE")) == ""  # type: ignore[arg-type]


def test_a_regular_harbor_on_an_isolated_lake_warns() -> None:
    lines = _run("UNIT_FRIGATE", {}, harbor=True, launch=(True, LAKE))
    water = lq.parse_city_naval_water(lines)
    assert water == (1, LAKE, MAIN_COUNT, MAIN_OCEAN)
    assert lq.naval_water_warning(water).startswith(
        "Warning: this city's water is a lake"
    )


def test_a_harbor_on_a_lake_warns_even_when_the_city_touches_the_ocean() -> None:
    lines = _run(
        "UNIT_FRIGATE", {1: (True, MAIN_OCEAN)}, harbor=True, launch=(True, LAKE)
    )
    assert lq.parse_city_naval_water(lines) == (1, LAKE, MAIN_COUNT, MAIN_OCEAN)


def test_a_harbor_on_the_main_ocean_is_not_judged_by_a_lake_next_to_the_city() -> None:
    lines = _run(
        "UNIT_FRIGATE", {0: (True, LAKE)}, harbor=True, launch=(True, MAIN_OCEAN)
    )
    assert lq.naval_water_warning(lq.parse_city_naval_water(lines)) == ""


def test_a_harbor_on_a_separate_sea_warns_that_it_cannot_reach_the_main_ocean() -> None:
    lines = _run("UNIT_FRIGATE", {}, harbor=True, launch=(True, INLAND_SEA))
    water = lq.parse_city_naval_water(lines)
    assert water == (387, INLAND_SEA, MAIN_COUNT, MAIN_OCEAN)
    assert "separate sea of 387 tiles" in lq.naval_water_warning(water)


def test_royal_navy_dockyard_and_cothon_on_a_lake_warn() -> None:
    for district in ("DISTRICT_ROYAL_NAVY_DOCKYARD", "DISTRICT_COTHON"):
        lines = _run("UNIT_FRIGATE", {}, district=district, launch=(True, LAKE))
        assert lq.parse_city_naval_water(lines) == (1, LAKE, MAIN_COUNT, MAIN_OCEAN), (
            district
        )


def test_royal_navy_dockyard_and_cothon_on_the_main_ocean_give_no_warning() -> None:
    for district in ("DISTRICT_ROYAL_NAVY_DOCKYARD", "DISTRICT_COTHON"):
        lines = _run("UNIT_FRIGATE", {}, district=district, launch=(True, MAIN_OCEAN))
        assert lq.naval_water_warning(lq.parse_city_naval_water(lines)) == "", district


def test_a_non_harbor_district_on_a_lake_does_not_change_the_launch_water() -> None:
    lines = _run(
        "UNIT_FRIGATE",
        {1: (True, MAIN_OCEAN)},
        district="DISTRICT_CAMPUS",
        launch=(True, LAKE),
    )
    assert lq.naval_water_warning(lq.parse_city_naval_water(lines)) == ""


def test_numeric_area_ids_warn_for_a_harbor_on_a_lake() -> None:
    lines = _run("UNIT_FRIGATE", {}, harbor=True, launch=(True, LAKE), numeric=True)
    assert lq.parse_city_naval_water(lines) == (1, LAKE, MAIN_COUNT, MAIN_OCEAN)
