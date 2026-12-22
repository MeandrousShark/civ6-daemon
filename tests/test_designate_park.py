"""unit_action designate_park: a Naturalist designates a National Park on its tile.

The loose UI check and the strict check (no exclusion test, with results) must both pass.
A refusal names the game's reasons, or says the game gave none, gives the placement rule,
and names the problem tile of the closest park diamond when one is found. A valid tile
sends the order.
"""

from __future__ import annotations

import asyncio

import pytest

lupa = pytest.importorskip("lupa.lua51")

from civ_mcp import server  # noqa: E402
from civ_mcp.lua.units import build_designate_park  # noqa: E402

PARK_HASH = 555
RULE = (
    "A park is four contiguous tiles in one vertical diamond inside one city, with no "
    "improvements or districts, each a mountain, a natural wonder or Charming appeal or better."
)
PASSES = (
    " The closest park diamond (bottom at (6,4)) passes these checks, so the game's reason "
    "is all we know."
)

# A square lattice stands in for the hex grid: NE=(+1,0), NW=(0,+1), SE=(0,-1), SW=(-1,0).
# Opposite directions are inverses and NE(NW(x)) equals NW(NE(x)), as on the real grid.
WORLD = r"""
PLOTS, RAW, CITY_OF, LOC = {}, {}, {}, {}
FR_KEY = "__failure_reasons"
DX = {[0] = 1, [1] = 0, [2] = 0, [3] = -1}
DY = {[0] = 0, [1] = 1, [2] = -1, [3] = 0}
DirectionTypes = {DIRECTION_NORTHEAST = 0, DIRECTION_NORTHWEST = 1, DIRECTION_SOUTHEAST = 2, DIRECTION_SOUTHWEST = 3}
OperationResultsTypes = {NO_TARGETS = 7}
Locale = {Lookup = function(s) return LOC[s] or s end}
Game = {GetLocalPlayer = function() return 0 end}
GameInfo = {UnitOperations = {}, Features = {[7] = {NaturalWonder = true}, [1] = {NaturalWonder = false}}}
GameInfo.UnitOperations["UNITOPERATION_DESIGNATE_PARK"] = {Hash = 555}
if CHARMING then
    GameInfo.AppealHousingChanges = setmetatable({}, {__call = function()
        local rows = {
            {Description = "LOC_TOOLTIP_APPEAL_AVERAGE", MinimumValue = -1},
            {Description = "LOC_TOOLTIP_APPEAL_CHARMING", MinimumValue = 2},
        }
        local i = 0
        return function() i = i + 1; return rows[i] end
    end})
end
local function mkplot(x, y, p)
    return {
        GetX = function() return x end,
        GetY = function() return y end,
        GetOwner = function() return p.owner end,
        GetImprovementType = function() return p.imp end,
        GetDistrictType = function() return p.dt end,
        IsNationalPark = function() return p.park end,
        IsMountain = function() return p.mountain end,
        GetFeatureType = function() return p.feature end,
        GetAppeal = function() return p.appeal end,
    }
end
function city_named(n) return {GetName = function() return n end} end
for x = 3, 9 do
    for y = 1, 7 do
        local k = x .. "," .. y
        RAW[k] = {owner = 0, imp = -1, dt = -1, park = false, mountain = false, feature = -1, appeal = 3}
        PLOTS[k] = mkplot(x, y, RAW[k])
        CITY_OF[k] = city_named("Canberra")
    end
end
Map = {
    GetPlot = function(x, y) return PLOTS[x .. "," .. y] end,
    GetAdjacentPlot = function(x, y, d)
        if ADJ_ERROR then error("adjacency unavailable") end
        return PLOTS[(x + DX[d]) .. "," .. (y + DY[d])]
    end,
}
Cities = {GetPlotPurchaseCity = function(plot) return CITY_OF[plot:GetX() .. "," .. plot:GetY()] end}
"""

FAKE = r"""
local unit = {GetX = function() return 6 end, GetY = function() return 4 end}
CHECKS, REQ = {}, {}
UnitManager = {
    GetUnit = function(_, idx) if idx == 1 then return unit end return nil end,
    CanStartOperation = function(u, op, plot, a4, a5)
        CHECKS[#CHECKS + 1] = tostring(op) .. "|" .. tostring(plot) .. "|" .. tostring(a4) .. "|" .. tostring(a5)
        if a4 == true then return LOOSE_OK, LOOSE_RES end
        return STRICT_OK, STRICT_RES
    end,
    RequestOperation = function(u, op) REQ[#REQ + 1] = op end,
}
"""


def _lb(value: bool) -> str:
    return "true" if value else "false"


def _lua_list(items: list[str]) -> str:
    return "{" + ", ".join(f'"{i}"' for i in items) + "}"


def _res(reasons: list[str] | None, results_key: bool) -> str:
    if reasons is None:
        return "nil"
    field = "[FR_KEY]" if results_key else "FailureReasons"
    return "{" + field + " = " + _lua_list(reasons) + "}"


def _run(
    *,
    loose_ok: bool = True,
    strict_ok: bool = True,
    loose_reasons: list[str] | None = None,
    strict_reasons: list[str] | None = None,
    results_key: bool = True,
    locale: dict[str, str] | None = None,
    plots: dict[tuple[int, int], dict] | None = None,
    cities: dict[tuple[int, int], str] | None = None,
    adj_error: bool = False,
    charming: bool = True,
    has_op: bool = True,
    unit_index: int = 1,
) -> tuple[list[str], list, list[str]]:
    lua = lupa.LuaRuntime(unpack_returned_tuples=True)
    lines: list[str] = []
    lua.globals().print = lambda *v: lines.append("\t".join(str(x) for x in v))
    lua.execute(f"ADJ_ERROR = {_lb(adj_error)}; CHARMING = {_lb(charming)}")
    lua.execute(WORLD)
    for (x, y), fields in (plots or {}).items():
        for key, value in fields.items():
            lua.execute(
                f'RAW["{x},{y}"].{key} = {_lb(value) if isinstance(value, bool) else value}'
            )
    for (x, y), name in (cities or {}).items():
        lua.execute(f'CITY_OF["{x},{y}"] = city_named("{name}")')
    for key, text in (locale or {}).items():
        lua.execute(f'LOC["{key}"] = "{text}"')
    lua.execute(
        f"""
LOOSE_OK = {_lb(loose_ok)}
STRICT_OK = {_lb(strict_ok)}
LOOSE_RES = {_res(loose_reasons, results_key)}
STRICT_RES = {_res(strict_reasons, results_key)}
UnitOperationResults = {"{FAILURE_REASONS = FR_KEY}" if results_key else "nil"}
"""
    )
    if not has_op:
        lua.execute('GameInfo.UnitOperations["UNITOPERATION_DESIGNATE_PARK"] = nil')
    lua.execute(FAKE)
    lua.execute(build_designate_park(unit_index))
    g = lua.globals()
    req, checks = g.REQ, g.CHECKS
    return (
        lines,
        [req[i] for i in range(1, len(req) + 1)],
        [checks[i] for i in range(1, len(checks) + 1)],
    )


# --- sending and the two checks -----------------------------------------------------------


def test_a_valid_tile_sends_the_designate_order() -> None:
    lines, requests, checks = _run()
    assert requests == [PARK_HASH]
    assert checks == [f"{PARK_HASH}|nil|true|nil", f"{PARK_HASH}|nil|false|7"]
    assert lines[0] == "OK:PARK_DESIGNATED|6,4"


def test_the_strict_check_must_pass_even_when_the_loose_one_does() -> None:
    lines, requests, checks = _run(strict_ok=False, strict_reasons=None)
    assert requests == []
    assert len(checks) == 2
    assert lines[0].startswith("ERR:CANNOT_DESIGNATE_PARK|")


def test_a_failed_loose_check_skips_the_strict_check() -> None:
    lines, requests, checks = _run(loose_ok=False, loose_reasons=["LOC_NOPE"])
    assert requests == []
    assert checks == [f"{PARK_HASH}|nil|true|nil"]
    assert lines[0].startswith(
        "ERR:CANNOT_DESIGNATE_PARK|No National Park can be designated at (6,4): LOC_NOPE. "
    )


# --- reasons ------------------------------------------------------------------------------


def test_strict_reasons_are_read_from_the_results_key_and_translated() -> None:
    lines, requests, _ = _run(
        strict_ok=False,
        strict_reasons=["LOC_MUST_BE_NP_TILE"],
        locale={"LOC_MUST_BE_NP_TILE": "Must be on a valid National Park tile"},
    )
    assert requests == []
    assert lines[0] == (
        "ERR:CANNOT_DESIGNATE_PARK|No National Park can be designated at (6,4): "
        "Must be on a valid National Park tile. " + PASSES.strip() + " " + RULE
    )


def test_reasons_fall_back_to_failure_reasons_without_the_results_key() -> None:
    lines, _, _ = _run(strict_ok=False, strict_reasons=["LOC_X"], results_key=False)
    assert lines[0].startswith(
        "ERR:CANNOT_DESIGNATE_PARK|No National Park can be designated at (6,4): LOC_X. "
    )


def test_a_refusal_without_reasons_says_the_game_gave_none() -> None:
    lines, requests, _ = _run(strict_ok=False, strict_reasons=None)
    assert requests == []
    assert lines[0].startswith(
        "ERR:CANNOT_DESIGNATE_PARK|No National Park can be designated at (6,4): "
        "the game gave no reason. "
    )
    assert lines[0].endswith(RULE)


def test_a_missing_operation_row_is_refused_before_any_check() -> None:
    lines, requests, checks = _run(has_op=False)
    assert requests == [] and checks == []
    assert lines[0] == "ERR:OP_NOT_FOUND|UNITOPERATION_DESIGNATE_PARK not available"


def test_a_missing_unit_is_refused() -> None:
    lines, requests, _ = _run(unit_index=2)
    assert requests == []
    assert lines[0] == "ERR:UNIT_NOT_FOUND"


# --- the problem tile in the closest park diamond ---------------------------------------
# The Naturalist stands on (6,4). Its four candidate diamonds all contain that tile.


def _refused(**kwargs) -> str:
    lines, requests, _ = _run(
        strict_ok=False, strict_reasons=["LOC_NOT_PARK"], **kwargs
    )
    assert requests == []
    return lines[0]


def test_a_split_diamond_names_both_cities_and_the_swap_tool() -> None:
    # (7,5) is in Oslo; (6,3), (7,3), (5,4), (5,5) are too. The best diamond is the one
    # with (6,4) as its bottom and a single outsider.
    out = _refused(
        cities={
            (7, 5): "Oslo",
            (6, 3): "Oslo",
            (7, 3): "Oslo",
            (5, 4): "Oslo",
            (5, 5): "Oslo",
        }
    )
    assert (
        " Closest park diamond (bottom at (6,4)): (7,5) is in Oslo but the other tiles are in "
        "Canberra; all four must be in one city (swap_tile can move a tile)." in out
    )


def test_an_improved_tile_is_named() -> None:
    out = _refused(plots={(6, 4): {"imp": 5}})
    assert " Closest park diamond (bottom at (6,4)): (6,4) has an improvement." in out


def test_a_district_is_named() -> None:
    out = _refused(plots={(6, 4): {"dt": 9}})
    assert "(6,4) has a district." in out


def test_a_tile_outside_our_borders_is_named() -> None:
    out = _refused(plots={(6, 4): {"owner": -1}})
    assert "(6,4) is not ours." in out


def test_an_existing_park_tile_is_named() -> None:
    out = _refused(plots={(6, 4): {"park": True}})
    assert "(6,4) is already in a National Park." in out


def test_low_appeal_is_named_with_the_number_and_the_charming_threshold() -> None:
    out = _refused(plots={(6, 4): {"appeal": 1}})
    assert "(6,4) has appeal 1, below Charming (2)." in out


def test_charming_appeal_exactly_at_the_threshold_passes() -> None:
    out = _refused(plots={(6, 4): {"appeal": 2}})
    assert PASSES.strip() in out


def test_a_mountain_or_natural_wonder_is_exempt_from_the_appeal_check() -> None:
    assert "has appeal" not in _refused(plots={(6, 4): {"appeal": 0, "mountain": True}})
    assert "has appeal" not in _refused(plots={(6, 4): {"appeal": 0, "feature": 7}})


def test_without_the_game_table_the_appeal_check_is_skipped() -> None:
    out = _refused(plots={(6, 4): {"appeal": 0}}, charming=False)
    assert "has appeal" not in out


def test_the_game_reason_still_comes_first_and_the_diagnosis_follows_it() -> None:
    out = _refused(plots={(6, 4): {"imp": 5}})
    assert out.startswith(
        "ERR:CANNOT_DESIGNATE_PARK|No National Park can be designated at (6,4): LOC_NOT_PARK. "
        "Closest park diamond"
    )


def test_a_diagnosis_failure_falls_back_to_the_plain_reason() -> None:
    lines, requests, _ = _run(
        strict_ok=False, strict_reasons=["LOC_NOT_PARK"], adj_error=True
    )
    assert requests == []
    assert lines[0] == (
        "ERR:CANNOT_DESIGNATE_PARK|No National Park can be designated at (6,4): LOC_NOT_PARK. "
        + RULE
    )


# --- server dispatch ----------------------------------------------------------------------


class _Conn:
    def __init__(self, lines: list[str]) -> None:
        self.lines = lines
        self.writes: list[str] = []

    async def execute_write(self, code: str, timeout: float = 5.0) -> list[str]:
        self.writes.append(code)
        return self.lines


class _Game:
    def __init__(self, conn: _Conn) -> None:
        self.conn = conn


def _patch(monkeypatch, conn: _Conn) -> None:
    async def _logged(ctx, name, params, run):
        return await run()

    monkeypatch.setattr(server, "_get_game", lambda ctx: _Game(conn))
    monkeypatch.setattr(server, "_logged", _logged)


def test_unit_action_designate_park_sends_the_park_builder(monkeypatch) -> None:
    conn = _Conn(["OK:PARK_DESIGNATED|6,4"])
    _patch(monkeypatch, conn)
    out = asyncio.run(server.unit_action(None, 65562, "designate_park"))
    assert out == "PARK_DESIGNATED|6,4"
    assert "UNITOPERATION_DESIGNATE_PARK" in conn.writes[0]


def test_unit_action_designate_park_passes_a_refusal_through(monkeypatch) -> None:
    refusal = (
        "ERR:CANNOT_DESIGNATE_PARK|No National Park can be designated at (6,4): the game gave no reason. "
        + RULE
    )
    _patch(monkeypatch, _Conn([refusal]))
    out = asyncio.run(server.unit_action(None, 65562, "designate_park"))
    assert (
        out
        == "Error: CANNOT_DESIGNATE_PARK|No National Park can be designated at (6,4): the game gave no reason. "
        + RULE
    )


def test_unit_action_docstring_documents_designate_park() -> None:
    doc = server.unit_action.__doc__ or ""
    assert "designate_park" in doc
    assert "Naturalist" in doc
    assert "charming" in doc.lower() or "Charming" in doc
