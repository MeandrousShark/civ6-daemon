"""get_pathing_estimate reports the moves left on arrival at the final turn (step costs along the engine path)."""

from __future__ import annotations

import pytest

lupa = pytest.importorskip("lupa.lua51")

import civ_mcp.lua as lq  # noqa: E402

START = 11 * 100 + 48

FAKE = r"""
Game = {GetLocalPlayer = function() return 0 end}
GameInfo = {Units = {}, Features = {}}
local function plotAt(idx)
    local x, y = idx % 100, math.floor(idx / 100)
    return {
        GetX = function() return x end, GetY = function() return y end,
        GetIndex = function() return idx end,
        IsHills = function() return HILLS[idx] == true end,
        GetFeatureType = function() return -1 end,
        GetRouteType = function() return -1 end,
    }
end
Map = {
    GetPlot = function(x, y) return plotAt(y * 100 + x) end,
    GetPlotByIndex = plotAt,
}
local unit = {
    GetX = function() return 48 end, GetY = function() return 11 end,
    GetType = function() return 0 end,
    GetMovesRemaining = function() return MOVES_LEFT end,
    GetMaxMoves = function() return 4 end,
}
UnitManager = {
    GetUnit = function() return unit end,
    GetMoveToPath = function() return PATH end,
    GetReachableMovement = function() return REACH end,
}
if WITH_EX then
    UnitManager.GetMoveToPathEx = function() return {plots = EX_PLOTS, turns = EX_TURNS} end
end
"""


def _run(
    path: list[int],
    *,
    reach: list[int] | None = None,
    moves_left: int = 4,
    hills: tuple[int, ...] = (),
    ex_plots: list[int] | None = None,
    ex_turns: list[int] | None = None,
    with_ex: bool = True,
) -> list[str]:
    lua = lupa.LuaRuntime(unpack_returned_tuples=True)
    lines: list[str] = []
    g = lua.globals()
    g.print = lambda *v: lines.append("\t".join(str(x) for x in v))
    g.WITH_EX = with_ex
    lua.execute(
        "PATH = {"
        + ", ".join(str(i) for i in path)
        + "}"
        + "\nREACH = {"
        + ", ".join(str(i) for i in (reach if reach is not None else path))
        + "}"
        + "\nMOVES_LEFT = "
        + str(moves_left)
        + "\nHILLS = {"
        + ", ".join(f"[{i}] = true" for i in hills)
        + "}"
        + "\nEX_PLOTS = {"
        + ", ".join(str(i) for i in (ex_plots or path))
        + "}"
        + "\nEX_TURNS = {"
        + ", ".join(str(t) for t in (ex_turns or [1] * len(path)))
        + "}"
    )
    lua.execute(FAKE)
    last = path[-1]
    lua.execute(lq.build_pathing_estimate_query(1, last % 100, last // 100))
    return lines


def _arrival(lines: list[str]) -> float | None:
    return lq.parse_pathing_arrival_moves(lines)


def test_two_flat_steps_this_turn_leave_two_moves() -> None:
    lines = _run([START, START + 1, START + 2], moves_left=4)
    assert _arrival(lines) == 2


def test_a_hills_step_costs_two_so_one_move_is_left() -> None:
    lines = _run([START, START + 1, START + 2], hills=(START + 1,))
    assert _arrival(lines) == 1


def test_final_turn_counts_only_the_steps_taken_on_that_turn_from_full_moves() -> None:
    path = [START, START + 1, START + 2, START + 3]
    lines = _run(path, reach=[START, START + 1], moves_left=1, ex_turns=[1, 1, 2, 2])
    assert _arrival(lines) == 2


def test_arriving_with_no_moves_left_is_zero_not_unknown() -> None:
    lines = _run([START, START + 1], moves_left=1)
    assert _arrival(lines) == 0


def test_overspending_clamps_at_zero() -> None:
    lines = _run([START, START + 1], moves_left=1, hills=(START + 1,))
    assert _arrival(lines) == 0


def test_a_path_that_opens_with_the_next_step_is_counted_in_full() -> None:
    lines = _run(
        [START + 1, START + 2],
        ex_plots=[START + 1, START + 2],
        ex_turns=[1, 1],
        moves_left=4,
    )
    assert _arrival(lines) == 2


def test_no_engine_path_function_means_no_arrival_figure() -> None:
    lines = _run([START, START + 1, START + 2], with_ex=False)
    assert _arrival(lines) is None
    assert any(l.startswith("PATH|0|3|3|") for l in lines)


def test_the_path_line_keeps_the_old_fields_in_front() -> None:
    lines = _run([START, START + 1, START + 2], moves_left=4)
    assert "PATH|0|3|3|2" in lines


def test_parse_arrival_reads_field_five_and_treats_minus_one_as_unknown() -> None:
    assert lq.parse_pathing_arrival_moves(["PATH|0|3|3|2", "WAYPOINTS|a;b"]) == 2.0
    assert lq.parse_pathing_arrival_moves(["PATH|0|3|3|-1"]) is None
    assert lq.parse_pathing_arrival_moves(["PATH|-1|0|0"]) is None
    assert lq.parse_pathing_arrival_moves(["PATH|0|3|3|0"]) == 0.0
