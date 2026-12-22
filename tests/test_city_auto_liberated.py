"""Keep/liberate with no pending decision: a city the game already gave back to a city-state.

The generated resolver runs under the lua binary against a stub where Chinguetti,
a city-state capital, belongs to Mauritania again and we are its suzerain.
"""

import pytest

from civ_mcp import lua as lq
from civ_mcp.game_state import _action_result
from lua_stub import CAPTURE_PRINT, needs_lua, run_generated

CHINGUETTI_ID = 8 * 65536 + 2  # city id = owner * 65536 + local index

_PRELUDE = (
    CAPTURE_PRINT
    + """
local ME = 0
Game = {GetLocalPlayer = function() return ME end}
Locale = {Lookup = function(s) return tostring(s) end}
PlayerConfigurations = {
    [0] = {GetCivilizationShortDescription = function() return "India" end, GetPlayerName = function() return "Gandhi" end},
    [2] = {GetCivilizationShortDescription = function() return "America" end, GetPlayerName = function() return "Washington" end},
    [8] = {GetCivilizationShortDescription = function() return "Mauritania" end, GetPlayerName = function() return "Mauritania" end},
}
CityDestroyDirectives = {KEEP = 1, REJECT = 2, RAZE = 3, LIBERATE_FOUNDER = 4, LIBERATE_PREVIOUS_OWNER = 5}
UnitOperationTypes = {PARAM_FLAGS = "FLAGS"}
CityCommandTypes = {DESTROY = "DESTROY"}
CityManager = {
    CanStartCommand = function() return true end,
    RequestCommand = function() end,
}

local function city(id, name, owner, origOwner, isCapital)
    return {
        GetID = function() return id end,
        GetName = function() return name end,
        GetOwner = function() return owner end,
        GetOriginalOwner = function() return origOwner end,
        IsOriginalCapital = function() return isCapital end,
        GetPopulation = function() return 4 end,
    }
end

local function player(id, major, cities, influence)
    return {
        IsMajor = function() return major end,
        GetCities = function()
            return {
                Members = function()
                    local i = 0
                    return function()
                        i = i + 1
                        if cities[i] then return i, cities[i] end
                    end
                end,
                GetNextCapturedCity = function() return nil end,
            }
        end,
        GetInfluence = function() return influence end,
    }
end

local INFLUENCE = {GetSuzerain = function() return ME end, GetTokensReceived = function() return 3 end}
Players = {
    [0] = player(0, true, {city(65538, "Delhi", 0, 0, true)}, {}),
    [2] = player(2, true, {city(131073, "Washington", 2, 2, true)}, {}),
    [8] = player(8, false, {
        city(@CITY_ID@, "Chinguetti", 8, 8, true),
        city(524291, "Tichit", 8, 8, false),
    }, INFLUENCE),
}
"""
)


def _run(
    prelude: str, action: str = "liberate_founder", city_id: int | None = CHINGUETTI_ID
):
    body = lq.build_resolve_city_capture(action, city_id).replace(
        lq.SENTINEL, "---END---"
    )
    return run_generated(prelude, body)


def _prelude(suzerain: int = 0, envoys: int = 3, city_id: int = CHINGUETTI_ID) -> str:
    text = _PRELUDE.replace("@CITY_ID@", str(city_id))
    text = text.replace(
        "local INFLUENCE = {GetSuzerain = function() return ME end, GetTokensReceived = function() return 3 end}",
        f"local INFLUENCE = {{GetSuzerain = function() return {suzerain} end, GetTokensReceived = function() return {envoys} end}}",
    )
    return text


@needs_lua
def test_city_back_with_city_state_reports_auto_liberated():
    lines = _run(_prelude())
    assert lines[0] == (
        "OK:AUTO_LIBERATED|Chinguetti (id 524290) auto-liberated to Mauritania; "
        "suzerain: India (us), our envoys 3"
    )
    assert _action_result(lines) == (
        "AUTO_LIBERATED|Chinguetti (id 524290) auto-liberated to Mauritania; "
        "suzerain: India (us), our envoys 3"
    )


@needs_lua
def test_other_suzerain_is_named_and_no_suzerain_reads_none():
    assert "suzerain: America, our envoys 3" in _run(_prelude(suzerain=2))[0]
    assert "suzerain: none, our envoys 0" in _run(_prelude(suzerain=63, envoys=0))[0]


@needs_lua
@pytest.mark.parametrize(
    "city_id",
    [None, 65538, 131073, 524291, 999999],
    ids=["no id", "our city", "major's city", "city-state's other city", "unknown id"],
)
def test_no_auto_liberation_keeps_the_no_pending_error(city_id):
    lines = _run(_prelude(), city_id=city_id)
    assert lines == [
        "ERR:NO_PENDING_CITY|No rebelled or captured city pending decision",
        "---END---",
    ]


@needs_lua
def test_pending_decision_still_wins_over_the_lookup():
    # With a pending captured city, the resolver acts on it and never reports auto-liberation.
    prelude = _prelude().replace(
        "GetNextCapturedCity = function() return nil end",
        "GetNextCapturedCity = function() return {GetID = function() return 65538 end, GetName = function() return 'Delhi' end, GetPopulation = function() return 4 end, GetOwner = function() return 0 end} end",
    )
    lines = _run(prelude, action="keep", city_id=CHINGUETTI_ID)
    assert not any(line.startswith("OK:AUTO_LIBERATED") for line in lines)
