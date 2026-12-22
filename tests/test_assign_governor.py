"""assign_governor must refuse a governor the player never appointed, and report success only once the game shows the city."""

from __future__ import annotations

import asyncio
import inspect

import pytest

import civ_mcp.lua as lq
from civ_mcp import server
from civ_mcp.city_ref import resolve_city_in
from civ_mcp.game_state import GameState
from civ_mcp.scripting.daemon import coerce_params
from civ_mcp.lua.governance import (
    build_assign_governor,
    build_assign_governor_check,
    parse_assigned_to,
)

# Moksha (Cardinal, hash 3003) and Pingala (Educator, hash 1001). HAS holds the
# hashes the player has appointed; ASSIGNED is the city the appointed governor
# reports (nil when unassigned).
FAKE = r"""
Locale = {Lookup = function(s) return s end}
Game = {GetLocalPlayer = function() return 0 end}
PlayerOperations = {ASSIGN_GOVERNOR = 7, PARAM_GOVERNOR_TYPE = "gov",
    PARAM_CITY_DEST = "dest", PARAM_PLAYER_ONE = "p1"}
REQUESTS = {}
UI = {RequestPlayerOperation = function(p, op, params)
    REQUESTS[#REQUESTS + 1] = {op = op, gov = params.gov, dest = params.dest}
end}
GameInfo = {Governors = {}}
local govs = {
    {Index = 0, Hash = 1001, GovernorType = "GOVERNOR_THE_EDUCATOR", Name = "Pingala"},
    {Index = 3, Hash = 3003, GovernorType = "GOVERNOR_THE_CARDINAL", Name = "Moksha"},
}
for _, g in ipairs(govs) do GameInfo.Governors[g.GovernorType] = g end
CITY_DELHI = {GetID = function() return 65540 end, GetName = function() return "Delhi" end}
CITY_OSTIA = {GetID = function() return 65537 end, GetName = function() return "Ostia" end}
CityManager = {GetCity = function(_, idx)
    if idx == 4 then return CITY_DELHI end
    if idx == 1 then return CITY_OSTIA end
    return nil
end}
local pGovs = {
    HasGovernor = function(_, h) return HAS[h] == true end,
    GetGovernor = function(_, h)
        if HAS[h] ~= true then return nil end
        return {GetAssignedCity = function() return ASSIGNED end}
    end,
}
Players = {[0] = {GetGovernors = function() return pGovs end}}
"""


def _runtime(has: str = "{}", assigned: str = "nil"):
    lupa = pytest.importorskip("lupa.lua51")
    lua = lupa.LuaRuntime(unpack_returned_tuples=True)
    lines: list[str] = []
    lua.globals().print = lambda *v: lines.append("\t".join(str(x) for x in v))
    lua.execute(f"HAS = {has}")
    lua.execute(FAKE)
    lua.execute(f"ASSIGNED = {assigned}")
    return lua, lines


def _assign(has: str = "{}", assigned: str = "nil"):
    lua, lines = _runtime(has, assigned)
    lua.execute(build_assign_governor("GOVERNOR_THE_CARDINAL", 65540))
    return lua, lines


def test_unappointed_governor_is_refused_and_nothing_is_requested():
    lua, lines = _assign(has="{[1001] = true}")
    assert lines[0] == (
        "ERR:NOT_APPOINTED|Moksha is not appointed; appoint it with appoint_governor first"
    )
    assert lua.eval("#REQUESTS") == 0


def test_appointed_governor_is_requested_to_the_city():
    lua, lines = _assign(has="{[3003] = true}")
    assert lines[0] == "OK:ASSIGNED|Moksha to Delhi"
    assert lua.eval("#REQUESTS") == 1
    assert lua.eval("REQUESTS[1].op") == 7
    assert lua.eval("REQUESTS[1].gov") == 3
    assert lua.eval("REQUESTS[1].dest") == 65540


def test_unknown_governor_type_is_not_found():
    lua, lines = _runtime(has="{[3003] = true}")
    lua.execute(build_assign_governor("GOVERNOR_NOPE", 65540))
    assert lines[0] == "ERR:GOVERNOR_NOT_FOUND|GOVERNOR_NOPE"
    assert lua.eval("#REQUESTS") == 0


def test_appointment_is_checked_before_the_request():
    src = build_assign_governor("GOVERNOR_THE_CARDINAL", 65540)
    assert src.index("HasGovernor(gov.Hash)") < src.index("UI.RequestPlayerOperation")


@pytest.mark.parametrize(
    ("assigned", "expected"),
    [
        ("CITY_DELHI", "ASSIGNED_TO|1|Delhi"),
        ("CITY_OSTIA", "ASSIGNED_TO|0|Ostia"),
        ("nil", "ASSIGNED_TO|0|Unassigned"),
    ],
)
def test_check_reads_back_the_assigned_city(assigned, expected):
    lua, lines = _runtime(has="{[3003] = true}", assigned=assigned)
    lua.execute(build_assign_governor_check("GOVERNOR_THE_CARDINAL", 65540))
    assert lines[0] == expected
    assert lines[-1] == lq.SENTINEL


def test_parse_assigned_to():
    assert parse_assigned_to(["ASSIGNED_TO|1|Delhi", lq.SENTINEL]) == (True, "Delhi")
    assert parse_assigned_to(["ASSIGNED_TO|0|Unassigned"]) == (False, "Unassigned")
    assert parse_assigned_to(["ERR:GOVERNOR_NOT_FOUND|X"]) is None
    assert parse_assigned_to([]) is None


# ---------------------------------------------------------------------------
# GameState: request, then read the city back
# ---------------------------------------------------------------------------


class FakeConn:
    """Replies to the assign request, then to each read-back in order (last one repeats)."""

    def __init__(self, reply: list[str], checks: list[list[str]]):
        self.reply = reply
        self.checks = checks
        self.writes: list[str] = []

    async def execute_write(self, lua: str, timeout: float = 5.0):
        self.writes.append(lua)
        if "GetAssignedCity" in lua:
            return self.checks.pop(0) if len(self.checks) > 1 else self.checks[0]
        return self.reply


@pytest.fixture
def no_sleep(monkeypatch):
    async def fast(_s):
        return None

    monkeypatch.setattr(asyncio, "sleep", fast)


OK = ["OK:ASSIGNED|Moksha to Delhi"]


def _assign_via_state(conn: FakeConn) -> str:
    gs = GameState(conn)  # type: ignore[arg-type]
    return asyncio.run(gs.assign_governor("GOVERNOR_THE_CARDINAL", 65540))


def test_success_only_after_the_city_reads_back(no_sleep):
    conn = FakeConn(OK, [["ASSIGNED_TO|0|Ostia"], ["ASSIGNED_TO|1|Delhi"]])
    assert _assign_via_state(conn) == "ASSIGNED|Moksha to Delhi"
    assert len(conn.writes) == 3


def test_slow_assignment_still_succeeds(no_sleep):
    checks = [["ASSIGNED_TO|0|Unassigned"]] * 3 + [["ASSIGNED_TO|1|Delhi"]]
    conn = FakeConn(OK, checks)
    assert _assign_via_state(conn) == "ASSIGNED|Moksha to Delhi"
    assert len(conn.writes) == 5


def test_assignment_that_never_lands_is_reported(no_sleep):
    conn = FakeConn(OK, [["ASSIGNED_TO|0|Ostia"]])
    result = _assign_via_state(conn)
    assert result.startswith("Error: ASSIGN_FAILED|Moksha to Delhi did not take effect")
    assert "Ostia" in result
    assert len(conn.writes) == 1 + 6


def test_unreadable_readback_is_reported(no_sleep):
    conn = FakeConn(OK, [["ERR:GOVERNOR_NOT_FOUND|GOVERNOR_THE_CARDINAL"]])
    result = _assign_via_state(conn)
    assert result.startswith(
        "Error: ASSIGN_UNVERIFIED|Could not read back Moksha to Delhi"
    )


def test_not_appointed_is_passed_through_without_a_readback(no_sleep):
    reply = [
        "ERR:NOT_APPOINTED|Moksha is not appointed; appoint it with appoint_governor first"
    ]
    conn = FakeConn(reply, [["ASSIGNED_TO|1|Delhi"]])
    assert _assign_via_state(conn) == (
        "Error: NOT_APPOINTED|Moksha is not appointed; appoint it with appoint_governor first"
    )
    assert len(conn.writes) == 1


def test_request_errors_pass_through_without_a_readback(no_sleep):
    conn = FakeConn(["ERR:CITY_NOT_FOUND"], [["ASSIGNED_TO|1|Delhi"]])
    assert _assign_via_state(conn) == "Error: CITY_NOT_FOUND"
    assert len(conn.writes) == 1


# ---------------------------------------------------------------------------
# City-state cities (player_id): Rapa Nui is player 9, city composite 589826
# (owner 9, local index 2). Local index 9 of ours is Chennai, printed id 65545.
# ---------------------------------------------------------------------------

CITY_STATE_FAKE = r"""
GameInfo.Governors["GOVERNOR_THE_AMBASSADOR"] = {Index = 5, Hash = 4004, Name = "Amani"}
CS_CAN_GOVERN = true
CS_MINOR = true
RAPA = {GetID = function() return 589826 end, GetName = function() return "Rapa Nui" end}
CHENNAI = {GetID = function() return 65545 end, GetName = function() return "Chennai" end}
local ours = CityManager.GetCity
CityManager.GetCity = function(owner, idx)
    if owner == 9 then
        if idx == 2 then return RAPA end
        return nil
    end
    if owner == 0 and idx == 9 then return CHENNAI end
    return ours(owner, idx)
end
Players[9] = {IsAlive = function() return true end, IsMinor = function() return CS_MINOR end}
local csGovs = {
    HasGovernor = function(_, h) return HAS[h] == true end,
    GetGovernor = function(_, h)
        if HAS[h] ~= true then return nil end
        return {
            GetAssignedCity = function() return ASSIGNED end,
            IsGovernCityState = function() return CS_CAN_GOVERN end,
        }
    end,
}
Players[0].GetGovernors = function() return csGovs end
UI.RequestPlayerOperation = function(p, op, params)
    REQUESTS[#REQUESTS + 1] = {op = op, gov = params.gov, dest = params.dest, p1 = params.p1}
end
"""


def _city_state_runtime(
    *, can_govern: bool = True, minor: bool = True, assigned: str = "nil"
):
    lupa = pytest.importorskip("lupa.lua51")
    lua = lupa.LuaRuntime(unpack_returned_tuples=True)
    lines: list[str] = []
    lua.globals().print = lambda *v: lines.append("\t".join(str(x) for x in v))
    lua.execute("HAS = {[3003] = true, [4004] = true}")
    lua.execute(FAKE)
    lua.execute(CITY_STATE_FAKE)
    lua.execute(
        f"CS_CAN_GOVERN = {str(can_govern).lower()}; CS_MINOR = {str(minor).lower()}; "
        f"ASSIGNED = {assigned}"
    )
    return lua, lines


def test_own_city_request_names_us_as_owner():
    lua, lines = _city_state_runtime()
    lua.execute(build_assign_governor("GOVERNOR_THE_CARDINAL", 65540))
    assert lines[0] == "OK:ASSIGNED|Moksha to Delhi"
    assert lua.eval("REQUESTS[1].p1") == 0


def test_bare_local_index_is_not_taken_for_one_of_our_cities():
    lua, lines = _city_state_runtime()
    lua.execute(build_assign_governor("GOVERNOR_THE_CARDINAL", 9))
    assert (
        lines[0]
        == "ERR:CITY_NOT_FOUND|9 is not one of our cities; check get_cities for ids"
    )
    assert lua.eval("#REQUESTS") == 0


def test_city_state_request_names_the_owner_and_city():
    lua, lines = _city_state_runtime()
    lua.execute(build_assign_governor("GOVERNOR_THE_AMBASSADOR", 589826, player_id=9))
    assert lines[0] == "OK:ASSIGNED|Amani to Rapa Nui"
    assert lua.eval("#REQUESTS") == 1
    assert lua.eval("REQUESTS[1].op") == 7
    assert lua.eval("REQUESTS[1].gov") == 5
    assert lua.eval("REQUESTS[1].dest") == 589826
    assert lua.eval("REQUESTS[1].p1") == 9


def test_governor_that_cannot_govern_a_city_state_is_refused():
    lua, lines = _city_state_runtime(can_govern=False)
    lua.execute(build_assign_governor("GOVERNOR_THE_AMBASSADOR", 589826, player_id=9))
    assert lines[0] == "ERR:NOT_CITY_STATE_GOVERNOR|Amani cannot govern a city-state"
    assert lua.eval("#REQUESTS") == 0


def test_player_that_is_not_a_city_state_is_refused():
    lua, lines = _city_state_runtime(minor=False)
    lua.execute(build_assign_governor("GOVERNOR_THE_AMBASSADOR", 589826, player_id=9))
    assert lines[0] == "ERR:NOT_CITY_STATE|Player 9 is not a city-state"
    assert lua.eval("#REQUESTS") == 0


def test_city_state_city_must_belong_to_that_player():
    lua, lines = _city_state_runtime()
    lua.execute(build_assign_governor("GOVERNOR_THE_AMBASSADOR", 589827, player_id=9))
    assert lines[0] == "ERR:CITY_NOT_FOUND|589827 is not a city of player 9"
    assert lua.eval("#REQUESTS") == 0


@pytest.mark.parametrize(
    ("assigned", "expected"),
    [("RAPA", "ASSIGNED_TO|1|Rapa Nui"), ("nil", "ASSIGNED_TO|0|Unassigned")],
)
def test_city_state_check_reads_back_the_owner_city(assigned, expected):
    lua, lines = _city_state_runtime(assigned=assigned)
    lua.execute(
        build_assign_governor_check("GOVERNOR_THE_AMBASSADOR", 589826, player_id=9)
    )
    assert lines[0] == expected


def test_owner_listing_reads_that_players_cities():
    lupa = pytest.importorskip("lupa.lua51")
    lua = lupa.LuaRuntime(unpack_returned_tuples=True)
    lines: list[str] = []
    lua.globals().print = lambda *v: lines.append("\t".join(str(x) for x in v))
    lua.execute(
        """
        Locale = {Lookup = function(s) return s end}
        Game = {GetLocalPlayer = function() return 0 end}
        local function city(id, name) return {GetID = function() return id end, GetName = function() return name end} end
        local mine = {city(65536, "Rome")}
        local theirs = {city(589826, "Rapa Nui")}
        Players = {
            [0] = {GetCities = function() return {Members = function() return ipairs(mine) end} end},
            [9] = {GetCities = function() return {Members = function() return ipairs(theirs) end} end},
        }
        """
    )
    lua.execute(lq.build_city_names_query(owner=9))
    assert lq.parse_city_names(lines) == [(589826, "Rapa Nui")]


def test_city_state_name_resolves_to_its_city(no_sleep):
    conn = CityStateConn(CS_CITIES, ["ASSIGNED_TO|1|Rapa Nui"])
    result = asyncio.run(
        GameState(conn).assign_governor("GOVERNOR_THE_AMBASSADOR", "rapa", 9)
    )
    assert result == "ASSIGNED|Amani to Rapa Nui"
    assert "CityManager.GetCity(9, 589826 % 65536)" in conn.writes[1]


def test_city_state_numeric_id_must_be_one_of_its_cities(no_sleep):
    conn = CityStateConn(CS_CITIES, ["ASSIGNED_TO|1|Rapa Nui"])
    with pytest.raises(ValueError, match="no city with id 9 in Player 9's cities"):
        asyncio.run(GameState(conn).assign_governor("GOVERNOR_THE_AMBASSADOR", 9, 9))
    assert len(conn.writes) == 1  # the listing only; nothing was requested


def test_city_state_unknown_name_lists_its_cities(no_sleep):
    conn = CityStateConn(CS_CITIES, ["ASSIGNED_TO|1|Rapa Nui"])
    with pytest.raises(ValueError, match="Player 9's cities: Rapa Nui"):
        asyncio.run(
            GameState(conn).assign_governor("GOVERNOR_THE_AMBASSADOR", "Ostia", 9)
        )


def test_resolve_city_in_accepts_only_listed_ids():
    cities = [(589826, "Rapa Nui")]
    assert resolve_city_in(589826, cities, "X") == 589826
    assert resolve_city_in("589826", cities, "X") == 589826
    assert resolve_city_in("rapa", cities, "X") == 589826
    with pytest.raises(ValueError, match="no city with id 2 in X"):
        resolve_city_in(2, cities, "X")


def test_assign_governor_tool_takes_an_optional_player_id():
    param = inspect.signature(server.assign_governor).parameters["player_id"]
    assert param.default is None
    args = coerce_params(
        server.assign_governor,
        {
            "governor_type": "GOVERNOR_THE_AMBASSADOR",
            "city_id": "rapa",
            "player_id": "9",
        },
    )
    assert args["player_id"] == 9
    assert args["city_id"] == "rapa"


class CityStateConn:
    """Lists the cities of ``cities``, accepts the request, reads back ``check``."""

    def __init__(self, cities, check):
        self.cities = cities
        self.check = check
        self.writes: list[str] = []

    async def execute_write(self, lua: str, timeout: float = 5.0):
        self.writes.append(lua)
        if "Members()" in lua:
            return [f"CITYNAME|{cid}|{name}" for cid, name in self.cities] + [
                lq.SENTINEL
            ]
        if "GetAssignedCity" in lua:
            return self.check
        return ["OK:ASSIGNED|Amani to Rapa Nui"]


CS_CITIES = [(589826, "Rapa Nui")]
