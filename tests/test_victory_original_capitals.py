"""Domination section: original capitals of every major civ ever alive.

The generated query runs under the lua binary against a small stub of the
player and city objects. The result goes through the parser, the merge in
GameState.get_victory_progress and the narration.
"""

import asyncio

from civ_mcp import lua as lq
from civ_mcp import narrate as nr
from civ_mcp.game_state import GameState
from lua_stub import CAPTURE_PRINT, needs_lua, run_generated

# Me = India (0). America (2) keeps its capital; Egypt (3) is dead and its
# capital was taken by us; Sweden (4) is alive, unmet and has no capital left;
# Mauritania (8) is a city-state whose capital must never show up.
_PRELUDE = (
    CAPTURE_PRINT
    + """
local ME = 0
Game = {GetLocalPlayer = function() return ME end}
Locale = {Lookup = function(s) return tostring(s) end}
local NAMES = {[0] = "India", [2] = "America", [3] = "Egypt", [4] = "Sweden", [8] = "Mauritania"}
PlayerConfigurations = {}
for id, n in pairs(NAMES) do
    PlayerConfigurations[id] = {
        GetCivilizationShortDescription = function() return n end,
        GetPlayerName = function() return n end,
    }
end

local function city(id, name, x, y, owner, origOwner, isOrig)
    return {
        GetID = function() return id end,
        GetName = function() return name end,
        GetX = function() return x end,
        GetY = function() return y end,
        GetOwner = function() return owner end,
        GetOriginalOwner = function() return origOwner end,
        IsOriginalCapital = function() return isOrig end,
    }
end

local function player(id, major, alive, cities, met)
    return {
        GetID = function() return id end,
        IsMajor = function() return major end,
        IsAlive = function() return alive end,
        GetDiplomacy = function() return {HasMet = function(_, other) return met[other] == true end} end,
        GetCities = function()
            return {Members = function()
                local i = 0
                return function()
                    i = i + 1
                    if cities[i] then return i, cities[i] end
                end
            end}
        end,
    }
end

local MET = {[2] = true, [3] = true, [8] = true}
Players = {
    [0] = player(0, true, true, {
        city(65536, "Delhi", 10, 10, 0, 0, true),
        city(65537, "Mumbai", 11, 9, 0, 0, false),
        city(196610, "Thebes", 20, 12, 0, 3, true),
    }, MET),
    [2] = player(2, true, true, {
        city(131073, "Washington", 49, 29, 2, 2, true),
        city(131074, "New York", 50, 30, 2, 2, false),
    }, MET),
    [3] = player(3, true, false, {}, MET),
    [4] = player(4, true, true, {}, MET),
    [8] = player(8, false, true, {
        city(524290, "Chinguetti", 5, 5, 8, 8, true),
    }, MET),
}
PlayerManager = {GetWasEverAliveMajors = function()
    return {Players[0], Players[2], Players[3], Players[4]}
end}
"""
)


def _run(overrides: str = "") -> list[str]:
    body = lq.build_original_capitals_query().replace(lq.SENTINEL, "---END---")
    return run_generated(_PRELUDE + overrides, body)


@needs_lua
def test_lua_lists_each_ever_alive_major_once_and_no_city_states():
    lines = [line for line in _run() if line.startswith("ORIGCAP|")]
    assert lines == [
        "ORIGCAP|0|India|1|1|1|Delhi|10|10|0|India",
        "ORIGCAP|2|America|1|0|1|Washington|49|29|2|America",
        "ORIGCAP|3|Egypt|0|0|1|Thebes|20|12|0|India",
        "ORIGCAP|4|Sweden|1|0|0||-1|-1|-1|",
    ]


@needs_lua
def test_fallback_without_player_manager_uses_live_majors():
    # No PlayerManager: every living or dead major found in Players counts.
    lines = [
        line for line in _run("\nPlayerManager = nil\n") if line.startswith("ORIGCAP|")
    ]
    assert [line.split("|")[1] for line in lines] == ["0", "2", "3", "4"]


def _vp_with_players(*ids: int):
    rows = {
        0: "PLAYER|0|India|100|0|4|0|4|150|70|5|1|12|false|2|25.5|18.5|30.0",
        2: "PLAYER|2|America|100|0|4|0|4|151|70|5|1|12|false|2|25.5|18.5|30.0",
    }
    return lq.parse_victory_progress_response([rows[i] for i in ids])


def test_parse_and_narrate_domination_section():
    caps = lq.parse_original_capitals(
        [
            "ORIGCAP|0|India|1|1|1|Delhi|10|10|0|India",
            "ORIGCAP|2|America|1|0|1|Washington|49|29|2|America",
            "ORIGCAP|3|Egypt|0|0|1|Thebes|20|12|0|India",
            "ORIGCAP|4|Sweden|1|0|0||-1|-1|-1|",
            "garbage",
        ]
    )
    assert [c.player_id for c in caps] == [0, 2, 3, 4]
    assert caps[3].city_name == "" and caps[3].owner_id == -1 and not caps[3].met
    assert caps[2].alive is False and caps[0].is_us

    vp = _vp_with_players(0, 2)
    vp.original_capitals = caps
    vp.capitals_held = lq.original_capital_holders(caps)
    out = nr.narrate_victory_progress(vp)
    start = out.index("DOMINATION")
    section = out[start : out.index("CULTURE (", start)].splitlines()
    assert section == [
        "DOMINATION (own all original capitals)",
        "  India (you): Delhi (10,10) owned by us | military 150 <--",
        "  America: Washington (49,29) owned by America | military 151",
        "  Egypt (eliminated): Thebes (20,12) owned by us",
        "  Sweden (not met): original capital not found",
        "  Original capitals held: 0/1; remaining: Washington (49,29) owned by America"
        " (no capital found for: Sweden)",
        "",
    ]


def test_summary_counts_capitals_we_hold():
    caps = lq.parse_original_capitals(
        [
            "ORIGCAP|0|India|1|1|1|Delhi|10|10|0|India",
            "ORIGCAP|2|America|1|0|1|Washington|49|29|0|India",
            "ORIGCAP|3|Egypt|1|0|1|Thebes|20|12|3|Egypt",
        ]
    )
    vp = _vp_with_players(0)
    vp.original_capitals = caps
    out = nr.narrate_victory_progress(vp)
    assert "  America: Washington (49,29) owned by us" in out
    assert (
        "  Original capitals held: 1/2; remaining: Thebes (20,12) owned by Egypt" in out
    )


def test_no_capital_data_says_so():
    out = nr.narrate_victory_progress(_vp_with_players(0))
    assert "  Original capital data unavailable this turn." in out


class _Conn:
    """Answers the two victory queries; the capitals query can be made to fail."""

    def __init__(self, capitals_fail: bool) -> None:
        self.capitals_fail = capitals_fail

    async def execute_write(self, code: str, timeout: float = 5.0) -> list[str]:
        if "GetWasEverAliveMajors" in code:
            if self.capitals_fail:
                raise RuntimeError("tuner dropped")
            return [
                "ORIGCAP|0|India|1|1|1|Delhi|10|10|0|India",
                "ORIGCAP|2|America|1|0|1|Washington|49|29|2|America",
                "ORIGCAP|3|Egypt|0|0|1|Thebes|20|12|0|India",
            ]
        return [
            "PLAYER|0|India|100|0|4|0|4|150|70|5|1|12|false|2|25.5|18.5|30.0",
            "PLAYER|2|America|100|0|4|0|4|151|70|5|1|12|false|2|25.5|18.5|30.0",
            "CAPITAL|India|true",
            "CAPITAL|America|true",
        ]


class _GS(GameState):
    async def get_space_race(self) -> list[dict]:
        return []


def test_game_state_merges_capitals_and_holders():
    vp = asyncio.run(_GS(_Conn(capitals_fail=False)).get_victory_progress())
    assert [c.civ_name for c in vp.original_capitals] == ["India", "America", "Egypt"]
    assert vp.capitals_held == {"India": True, "America": True, "Egypt": False}


def test_game_state_keeps_old_capital_lines_when_query_fails(caplog):
    vp = asyncio.run(_GS(_Conn(capitals_fail=True)).get_victory_progress())
    assert vp.original_capitals == []
    assert vp.capitals_held == {"India": True, "America": True}
    assert "Original capitals read failed" in caplog.text
