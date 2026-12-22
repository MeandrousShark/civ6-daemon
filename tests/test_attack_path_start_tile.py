"""Melee approach: the engine path may list the tile the unit stands on first. Leaving that tile costs nothing and its zone of control is not checked; ignore-ZOC units ignore districts too."""

from __future__ import annotations

import pytest

lupa = pytest.importorskip("lupa.lua51")

import civ_mcp.lua as lq  # noqa: E402
from test_attack_ignore_zoc import CUIRASSIER, FAKE, SPEARMAN  # noqa: E402

TANK = 3
APPROACH = (39, 10)  # beside the target at (40,10)

# A Tank as the game defines it: heavy cavalry, so it ignores zone of control
TANK_ROWS = r"""
GameInfo.Units[3] = {UnitType = "UNIT_TANK", Combat = 85, RangedCombat = 0, Range = 0, Domain = "DOMAIN_LAND", FormationClass = "FORMATION_CLASS_LAND_COMBAT", ZoneOfControl = true}
TAGS[#TAGS + 1] = {Type = "UNIT_TANK", Tag = "CLASS_HEAVY_CAVALRY"}
"""

# The target's own zone of control does not matter to these tests
TARGET_NO_ZOC = "GameInfo.Units[2].ZoneOfControl = false"

# Enemy Encampment on (39,11), which is beside the approach tile (39,10)
ENCAMPMENT_AT_39_11 = r"""
GameInfo.Districts[5] = {ZOC = true, Index = 5}
local getPlot, getByIndex, getAdj = Map.GetPlot, Map.GetPlotByIndex, Map.GetAdjacentPlot
local function wrap(p)
    if p:GetX() == 39 and p:GetY() == 11 then
        p.GetOwner = function() return 2 end
        p.GetDistrictType = function() return 5 end
    end
    return p
end
Map.GetPlot = function(x, y) return wrap(getPlot(x, y)) end
Map.GetPlotByIndex = function(i) return wrap(getByIndex(i)) end
Map.GetAdjacentPlot = function(x, y, d) return wrap(getAdj(x, y, d)) end
"""


def _i(x: int, y: int) -> int:
    return y * 100 + x


def _run(
    attacker: int,
    *,
    start: tuple[int, int],
    path: list[tuple[int, int]],
    moves: int,
    zoc: tuple[tuple[int, int], ...] = (),
    extra: str = "",
) -> tuple[list[str], list[str]]:
    lua = lupa.LuaRuntime(unpack_returned_tuples=True)
    lines: list[str] = []
    g = lua.globals()
    g.print = lambda *v: lines.append("\t".join(str(x) for x in v))
    g.ATTACKER_TYPE = attacker
    g.START_X, g.START_Y = start
    g.MOVES = moves
    path_lua = ", ".join(str(_i(x, y)) for x, y in path)
    zoc_lua = ", ".join(str(_i(x, y)) for x, y in zoc)
    lua.execute("REQ = {}")
    lua.execute(f"PATHS = {{[{_i(*APPROACH)}] = {{{path_lua}}}}}")
    lua.execute(f"ZOC_TILES = {{{zoc_lua}}}")
    lua.execute(FAKE)
    lua.execute(TANK_ROWS)
    lua.execute(
        "UnitManager.GetUnit(0, 1).GetMovesRemaining = function() return MOVES end"
    )
    if extra:
        lua.execute(extra)
    lua.execute(lq.build_attack_unit(1, 40, 10))
    req = lua.globals().REQ
    return lines, [req[i] for i in range(1, len(req) + 1)]


# Straight east along y = 10: (36,10) start, (37,10), (38,10) flat, then the approach (39,10)
EAST_RUN = [(36, 10), (37, 10), (38, 10), APPROACH]


def test_tank_is_not_charged_for_the_tile_it_leaves() -> None:
    # 3 flat steps with 4 moves: arrives with 1 move left, so the attack is allowed
    lines, requests = _run(TANK, start=(36, 10), path=EAST_RUN, moves=4)
    assert requests == ["mv"]
    assert any(
        l.startswith("OK:MELEE_ATTACK|target:UNIT_WARRIOR at (40,10)") for l in lines
    )


def test_path_without_the_start_tile_gives_the_same_answer() -> None:
    lines, requests = _run(TANK, start=(36, 10), path=EAST_RUN[1:], moves=4)
    assert requests == ["mv"]
    assert not any(l.startswith("ERR:NOT_REACHABLE|") for l in lines)


@pytest.mark.parametrize("with_start", [True, False])
def test_approach_that_leaves_no_move_to_spare_is_still_refused(
    with_start: bool,
) -> None:
    path = EAST_RUN if with_start else EAST_RUN[1:]
    lines, requests = _run(TANK, start=(36, 10), path=path, moves=3)
    assert requests == []
    assert any(
        l.startswith("ERR:NOT_REACHABLE|Target at (40,10) is 4 tiles away")
        for l in lines
    )


def test_normal_unit_starting_in_zone_of_control_is_not_stopped_by_the_tile_it_leaves() -> (
    None
):
    # Start (38,10) is in enemy ZOC; the approach (39,10) is not
    lines, requests = _run(
        SPEARMAN,
        start=(38, 10),
        path=[(38, 10), APPROACH],
        moves=3,
        zoc=((38, 10),),
        extra=TARGET_NO_ZOC,
    )
    assert requests == ["mv"]
    assert not any(l.startswith("ERR:NOT_REACHABLE|") for l in lines)


def test_heavy_cavalry_is_not_stopped_by_an_enemy_encampment_beside_the_approach() -> (
    None
):
    lines, requests = _run(
        CUIRASSIER,
        start=(36, 10),
        path=EAST_RUN[1:],
        moves=4,
        extra=ENCAMPMENT_AT_39_11,
    )
    assert requests == ["mv"]
    assert not any(l.startswith("ERR:NOT_REACHABLE|") for l in lines)


def test_normal_unit_is_still_stopped_by_an_enemy_encampment_beside_the_approach() -> (
    None
):
    lines, requests = _run(
        SPEARMAN,
        start=(36, 10),
        path=EAST_RUN[1:],
        moves=4,
        extra=TARGET_NO_ZOC + "\n" + ENCAMPMENT_AT_39_11,
    )
    assert requests == []
    assert any(
        l.startswith("ERR:NOT_REACHABLE|") and "zone of control" in l for l in lines
    )
