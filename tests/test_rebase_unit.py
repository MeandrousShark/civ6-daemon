"""rebase validates the target against the bases the game lists for the unit, names the nearest ones when it is not one, and confirms the unit moved."""

from __future__ import annotations

import asyncio

import pytest

lupa = pytest.importorskip("lupa.lua51")

import civ_mcp.lua as lq  # noqa: E402
from civ_mcp.game_state import GameState  # noqa: E402

W = 74
FAKE = r"""
Game = {GetLocalPlayer = function() return 0 end}
GameInfo = {
    Units = {
        [0] = {UnitType = "UNIT_BIPLANE", Domain = "DOMAIN_AIR", Combat = 80, RangedCombat = 75, Range = 4},
        [1] = {UnitType = "UNIT_WARRIOR", Domain = "DOMAIN_LAND", Combat = 20, RangedCombat = 0, Range = 0},
    },
    Districts = {[9] = {DistrictType = "DISTRICT_AERODROME"}},
    Improvements = {[3] = {ImprovementType = "IMPROVEMENT_AIRSTRIP"}},
}
UnitOperationTypes = {PARAM_X = "x", PARAM_Y = "y", REBASE = "rb"}
UnitOperationResults = {PLOTS = "plots"}
Locale = {Lookup = function(s) return s end}
Map = {
    GetGridSize = function() return 74, 46 end,
    GetPlotDistance = function(x1, y1, x2, y2)
        return math.max(math.abs(x1 - x2), math.abs(y1 - y2))
    end,
}
-- Our tiles: cities by name, districts and airstrips
local CITY_NAMES = {["35,10"] = "SAMARKAND", ["49,29"] = "TERVANNA", ["40,21"] = "AVARICUM", ["49,12"] = "STOCKHOLM", ["46,25"] = "VASTERAS"}
local DISTRICT_AT = {["39,13"] = 9, ["40,15"] = 9}
local IMPROVEMENT_AT = {["27,26"] = 3}
Map.GetPlot = function(x, y)
    local key = x .. "," .. y
    return {
        GetX = function() return x end, GetY = function() return y end,
        IsCity = function() return CITY_NAMES[key] ~= nil end,
        GetOwner = function() return 0 end,
        GetDistrictType = function() return DISTRICT_AT[key] or -1 end,
        GetImprovementType = function() return IMPROVEMENT_AT[key] or -1 end,
    }
end
Cities = {
    GetPlotPurchaseCity = function(plot)
        local name = CITY_NAMES[plot:GetX() .. "," .. plot:GetY()]
        if name == nil then return nil end
        return {GetName = function() return name end}
    end,
}
local unit = {
    GetX = function() return UNIT_X end, GetY = function() return UNIT_Y end,
    GetType = function() return UNIT_TYPE end,
    GetMovesRemaining = function() return 10 end,
}
UnitManager = {
    GetUnit = function() return unit end,
    GetOperationTargets = function() return {[UnitOperationResults.PLOTS] = BASE_INDEXES} end,
    CanStartOperation = function(_, op, _, params)
        if op ~= "rb" then return false end
        return REBASE_OK
    end,
    RequestOperation = function(_, op, params)
        REQ[#REQ + 1] = op
        REQ_X = params[UnitOperationTypes.PARAM_X]
        REQ_Y = params[UnitOperationTypes.PARAM_Y]
    end,
}
"""

# Plot indexes (y * W + x) of the bases the game lists for the test fighter
BASES = [(35, 10), (49, 29), (40, 21), (49, 12), (46, 25), (39, 13), (40, 15), (27, 26)]


def _run(
    target: tuple[int, int],
    *,
    unit_type: int = 0,
    bases=BASES,
    rebase_ok: bool = True,
    targets_lua: str = "",
):
    lua = lupa.LuaRuntime(unpack_returned_tuples=True)
    lines: list[str] = []
    g = lua.globals()
    g.print = lambda *v: lines.append("\t".join(str(x) for x in v))
    g.UNIT_X, g.UNIT_Y = 40, 15
    g.UNIT_TYPE = unit_type
    g.BASE_INDEXES = lua.table(*[y * W + x for x, y in bases])
    g.REBASE_OK = rebase_ok
    lua.execute("REQ = {}")
    lua.execute(FAKE)
    if targets_lua:
        lua.execute(targets_lua)
    lua.execute(lq.build_rebase_unit(1, target[0], target[1]))
    req = lua.globals().REQ
    return lines, [req[i] for i in range(1, len(req) + 1)]


def test_a_listed_base_is_requested_and_reported() -> None:
    lines, requests = _run((35, 10))
    assert requests == ["rb"]
    assert lines[0] == "OK:REBASE|UNIT_BIPLANE from (40,15) to (35,10)|from:40,15"


def test_a_base_that_is_not_listed_is_refused_with_the_nearest_valid_bases() -> None:
    lines, requests = _run((44, 22))
    assert requests == []
    refusal = lines[0]
    assert refusal.startswith(
        "ERR:NOT_A_BASE|(44,22) is not a base UNIT_BIPLANE can rebase to. Nearest valid bases: "
    )
    assert refusal.count(";") == 4
    # Nearest to (44,22): VASTERAS 3, AVARICUM 4, then 7 (two), then 9 and 10; the airstrip at 17 is cut
    assert refusal.split("Nearest valid bases: ", 1)[1].startswith(
        "VASTERAS (46,25) 3 tiles; AVARICUM (40,21) 4 tiles; "
    )
    assert "(27,26)" not in refusal


def test_the_nearest_list_names_cities_districts_and_airstrips() -> None:
    lines, requests = _run((30, 30), bases=[(40, 21), (40, 15), (39, 13), (27, 26)])
    assert requests == []
    tail = lines[0].split("Nearest valid bases: ", 1)[1]
    assert tail == (
        "IMPROVEMENT_AIRSTRIP (27,26) 4 tiles; AVARICUM (40,21) 10 tiles; "
        "DISTRICT_AERODROME (40,15) 15 tiles; DISTRICT_AERODROME (39,13) 17 tiles."
    )


def test_with_no_valid_base_the_refusal_says_so() -> None:
    lines, requests = _run((30, 30), bases=[])
    assert requests == []
    assert lines[0].endswith("Nearest valid bases: none in reach of this unit.")


def test_a_ground_unit_is_not_rebased() -> None:
    lines, requests = _run((35, 10), unit_type=1)
    assert requests == []
    assert (
        lines[0]
        == "ERR:NOT_AIR|UNIT_WARRIOR is not an air unit; only air units rebase."
    )


def test_a_listed_base_the_engine_refuses_now_is_not_requested() -> None:
    lines, requests = _run((35, 10), rebase_ok=False)
    assert requests == []
    assert lines[0] == (
        "ERR:REBASE_BLOCKED|UNIT_BIPLANE cannot rebase to (35,10) now; the game refuses it "
        "(no moves left, or the base is full)."
    )


def test_the_target_is_matched_on_the_plot_index() -> None:
    lines, requests = _run((39, 13))
    assert requests == ["rb"]


# An unreadable base list is not an empty one: the targeted check decides
UNREADABLE_THROWS = (
    "UnitManager.GetOperationTargets = function() error('no targets') end"
)
UNREADABLE_NIL = "UnitManager.GetOperationTargets = function() return nil end"
UNREADABLE_NO_PLOTS = "UnitManager.GetOperationTargets = function() return {} end"


@pytest.mark.parametrize(
    "unreadable", [UNREADABLE_THROWS, UNREADABLE_NIL, UNREADABLE_NO_PLOTS]
)
def test_an_unreadable_base_list_lets_the_targeted_check_accept_the_base(
    unreadable: str,
) -> None:
    lines, requests = _run((44, 22), targets_lua=unreadable, rebase_ok=True)
    assert requests == ["rb"]
    assert lines[0] == "OK:REBASE|UNIT_BIPLANE from (40,15) to (44,22)|from:40,15"


@pytest.mark.parametrize(
    "unreadable", [UNREADABLE_THROWS, UNREADABLE_NIL, UNREADABLE_NO_PLOTS]
)
def test_an_unreadable_base_list_with_a_refused_target_is_not_reported_as_not_a_base(
    unreadable: str,
) -> None:
    lines, requests = _run((44, 22), targets_lua=unreadable, rebase_ok=False)
    assert requests == []
    assert lines[0].startswith(
        "ERR:REBASE_BLOCKED|UNIT_BIPLANE cannot rebase to (44,22) now;"
    )
    assert "did not list its bases" in lines[0]
    assert "NOT_A_BASE" not in lines[0]


def test_an_unreadable_list_still_requests_a_listed_base_with_the_targeted_check() -> (
    None
):
    lines, requests = _run((35, 10), targets_lua=UNREADABLE_THROWS, rebase_ok=True)
    assert requests == ["rb"]


# ---------------------------------------------------------------------------
# GameState: confirm the unit moved
# ---------------------------------------------------------------------------


class FakeConn:
    def __init__(self, write_reply: list[str], positions: list[list[str]]):
        self.write_reply = write_reply
        self.positions = positions
        self.reads = 0

    async def execute_write(self, lua: str, timeout: float = 5.0):
        return self.write_reply

    async def execute_read(self, lua: str, timeout: float = 5.0):
        idx = min(self.reads, len(self.positions) - 1)
        self.reads += 1
        return self.positions[idx]


@pytest.fixture
def no_sleep(monkeypatch):
    async def fast(_s):
        return None

    monkeypatch.setattr(asyncio, "sleep", fast)


OK_LINE = ["OK:REBASE|UNIT_BIPLANE from (40,15) to (35,10)|from:40,15"]


def test_rebase_reports_the_new_position_when_the_unit_moved(no_sleep) -> None:
    conn = FakeConn(OK_LINE, [["POS|40|15"], ["POS|35|10"]])
    out = asyncio.run(GameState(conn).rebase_unit(1, 35, 10))  # type: ignore[arg-type]
    assert out == "REBASE|UNIT_BIPLANE from (40,15) to (35,10)|from:40,15|now_at:35,10"


def test_rebase_says_so_when_the_unit_did_not_move(no_sleep) -> None:
    conn = FakeConn(OK_LINE, [["POS|40|15"]])
    out = asyncio.run(GameState(conn).rebase_unit(1, 35, 10))  # type: ignore[arg-type]
    assert out.startswith("Error: REBASE_NOT_APPLIED|")
    assert "still at (40,15)" in out


def test_rebase_flags_a_unit_that_ends_somewhere_else(no_sleep) -> None:
    conn = FakeConn(OK_LINE, [["POS|39|13"]])
    out = asyncio.run(GameState(conn).rebase_unit(1, 35, 10))  # type: ignore[arg-type]
    assert out.startswith("Error: REBASE_WRONG_BASE|")
    assert "(39,13)" in out


def test_refused_rebase_passes_the_error_through(no_sleep) -> None:
    conn = FakeConn(["ERR:NOT_A_BASE|(44,22) is not a base"], [["POS|40|15"]])
    out = asyncio.run(GameState(conn).rebase_unit(1, 44, 22))  # type: ignore[arg-type]
    assert out == "Error: NOT_A_BASE|(44,22) is not a base"


def test_position_parser() -> None:
    assert lq.parse_unit_position(["POS|3|4"]) == (3, 4)
    assert lq.parse_unit_position(["POS|GONE"]) is None
    assert lq.parse_unit_position([]) is None


def test_builder_validates_against_the_game_list_in_ingame_context() -> None:
    src = lq.build_rebase_unit(1, 35, 10)
    assert "UnitManager.GetOperationTargets, unit, UnitOperationTypes.REBASE" in src
    assert "UnitOperationResults.PLOTS" in src
    assert "local tIdx = 10 * W + 35" in src
    assert "RequestOperation(unit, UnitOperationTypes.REBASE, params)" in src


def test_unit_action_rebase_forwards_the_base_and_needs_a_target(monkeypatch) -> None:
    from civ_mcp import server

    calls: list[tuple[int, int, int]] = []

    class _Game:
        async def rebase_unit(
            self, unit_index: int, target_x: int, target_y: int
        ) -> str:
            calls.append((unit_index, target_x, target_y))
            return "REBASE|ok"

    async def _logged(ctx, name, params, run):
        return await run()

    monkeypatch.setattr(server, "_get_game", lambda ctx: _Game())
    monkeypatch.setattr(server, "_logged", _logged)
    assert (
        asyncio.run(server.unit_action(None, 65562, "rebase", target_x=35, target_y=10))
        == "REBASE|ok"
    )
    assert calls == [(26, 35, 10)]
    refusal = asyncio.run(server.unit_action(None, 65562, "rebase"))
    assert refusal.startswith("Error: rebase requires target_x and target_y")
    assert calls == [(26, 35, 10)]
