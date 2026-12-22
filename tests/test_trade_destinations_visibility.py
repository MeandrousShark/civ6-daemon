"""get_trade_destinations hides foreign cities we have not met or cannot see.

The builder runs under lupa against a stub game: our trader stands at (0, 0), and each
test chooses which owners are met, which plots are revealed and what the engine says
about route slots. Own cities are always listed.
"""

from __future__ import annotations

import pytest

import civ_mcp.lua as lq
from civ_mcp import narrate as nr

lupa = pytest.importorskip("lupa.lua51")

FAKE = r"""
local me = 0
Game = {
    GetLocalPlayer = function() return me end,
    GetTradeManager = function() return {} end,
    GetQuestsManager = function() return {} end,
}
UnitOperationTypes = {PARAM_X0 = "x0", PARAM_Y0 = "y0", PARAM_X1 = "x1", PARAM_Y1 = "y1"}
GameInfo = {UnitOperations = {UNITOPERATION_MAKE_TRADE_ROUTE = {Hash = 7}}, Quests = {}}
UnitManager = {
    GetUnit = function() return {GetX = function() return 0 end, GetY = function() return 0 end} end,
    CanStartOperation = function(_, _, _, params)
        CALLS[#CALLS + 1] = params.x0 .. "," .. params.y0
        return CAN_START
    end,
}
CityManager = {GetCityAt = function() return nil end}
PlayerConfigurations = setmetatable({}, {__index = function()
    return {GetCivilizationShortDescription = function() return "CIV" end}
end})
Locale = {Lookup = function(s) return s end}
PlayersVisibility = {[0] = {IsRevealed = function(_, x, y) return REVEALED[x .. "," .. y] == true end}}
CALLS = {}
local function city(c)
    return {
        GetX = function() return c.x end,
        GetY = function() return c.y end,
        GetName = function() return c.name end,
        GetID = function() return c.x * 100 + c.y end,
        GetReligion = function() return {GetMajorityReligion = function() return -1 end} end,
        GetTrade = function() return {HasActiveTradingPost = function() return false end} end,
    }
end
Players = {}
for i = 0, 62 do
    local owned = CITIES[i] or {}
    Players[i] = {
        IsAlive = function() return i <= 7 end,
        GetCities = function()
            return {Members = function()
                local k = 0
                return function()
                    k = k + 1
                    if owned[k] then return k, city(owned[k]) end
                end
            end}
        end,
        GetDiplomacy = function() return {
            HasMet = function(_, other) return MET[other] == true end,
            IsAtWarWith = function() return false end,
        } end,
        GetTrade = function() return {
            GetNumOutgoingRoutes = function() return ACTIVE end,
            GetOutgoingRouteCapacity = function() return CAP end,
        } end,
    }
end
"""


def _run(
    *,
    cities: dict[int, list[tuple[str, int, int]]],
    met: tuple[int, ...] = (),
    revealed: tuple[tuple[int, int], ...] = (),
    can_start: bool = True,
    cap: int = 3,
    active: int = 1,
) -> tuple[lq.TradeDestinations, list[str], list[str]]:
    lua = lupa.LuaRuntime(unpack_returned_tuples=True)
    lines: list[str] = []
    lua.globals().print = lambda *v: lines.append("\t".join(str(x) for x in v))
    owned = "\n".join(
        f"CITIES[{owner}] = {{"
        + ", ".join(f'{{name = "{n}", x = {x}, y = {y}}}' for n, x, y in items)
        + "}"
        for owner, items in cities.items()
    )
    met_src = ", ".join(f"[{p}] = true" for p in met)
    rev_src = ", ".join(f'["{x},{y}"] = true' for x, y in revealed)
    lua.execute(
        "CITIES = {}\n"
        + owned
        + f"\nMET = {{{met_src}}}\nREVEALED = {{{rev_src}}}\n"
        + f"CAN_START = {'true' if can_start else 'false'}\n"
        + f"CAP = {cap}\nACTIVE = {active}\n"
    )
    lua.execute(FAKE)
    body = lq.build_trade_destinations_query(0).replace(lq.SENTINEL, "---END---")
    lua.execute(body)
    calls = [str(c) for c in lua.eval("CALLS").values()]
    return lq.parse_trade_destinations_response(lines), lines, calls


_CITIES = {
    0: [("Rome", 10, 10)],  # own, plot not revealed: still listed
    2: [("Athens", 20, 20)],  # met, revealed: listed
    3: [("Thebes", 30, 30)],  # unmet, revealed: hidden
    4: [("Persepolis", 40, 40)],  # met, plot hidden: hidden
}
_SETUP = {
    "cities": _CITIES,
    "met": (0, 2, 4),
    "revealed": ((20, 20), (30, 30)),
}


def _names(result: lq.TradeDestinations) -> list[str]:
    return [d.city_name for d in result.destinations]


def test_unmet_and_hidden_cities_are_not_listed_or_queried() -> None:
    result, _, calls = _run(**_SETUP)
    assert _names(result) == ["Rome", "Athens"]
    assert [d.is_domestic for d in result.destinations] == [True, False]
    assert "30,30" not in calls and "40,40" not in calls
    assert "20,20" in calls and "10,10" in calls


def test_fallback_listing_applies_the_same_filter() -> None:
    result, lines, _ = _run(**_SETUP, can_start=False)
    assert _names(result) == ["Rome", "Athens"]
    assert any(l.startswith("WARN:CANNOT_START") for l in lines)


def test_capacity_line_reports_slots_before_the_destinations() -> None:
    result, lines, _ = _run(**_SETUP, cap=2, active=2)
    assert lines[0] == "TDCAP|2|2"
    assert (result.capacity, result.active_count) == (2, 2)
    out = nr.narrate_trade_destinations(
        result.destinations, result.capacity, result.active_count
    )
    assert out.splitlines()[0] == "No free trade route slots: 2/2 in use."


def test_zero_capacity_is_one_line_even_with_no_destinations() -> None:
    result, _, _ = _run(cities={}, cap=0, active=0)
    assert result.destinations == []
    out = nr.narrate_trade_destinations(
        result.destinations, result.capacity, result.active_count
    )
    assert out.splitlines() == [
        "No trade route capacity (0 slots): no route can start.",
        "No valid trade route destinations. Check that your trader is in a city and has moves.",
    ]


def test_free_slots_add_no_capacity_line() -> None:
    result, _, _ = _run(**_SETUP, cap=3, active=1)
    out = nr.narrate_trade_destinations(
        result.destinations, result.capacity, result.active_count
    )
    assert out.startswith("2 trade route destinations:")
    assert "slots" not in out
