"""Melee approach refuses tiles in enemy zone of control (engine list and districts) and STOPPED_SHORT names the real tile."""

from __future__ import annotations

import asyncio

import pytest

lupa = pytest.importorskip("lupa.lua51")

import civ_mcp.lua as lq  # noqa: E402
from civ_mcp.game_state import GameState  # noqa: E402
from test_melee_approach_reach import FAKE  # noqa: E402

SETTLER = 1  # target without zone of control of its own

EXTRA = r"""
if ZOC_PLOTS then
    UnitManager.GetReachableZonesOfControl = function() return ZOC_PLOTS end
end
if DISTRICT_ZOC then
    GameInfo.Districts = {[5] = {ZOC = true}, [6] = {ZOC = false}}
    local getPlot, getByIndex, getAdj = Map.GetPlot, Map.GetPlotByIndex, Map.GetAdjacentPlot
    local function wrap(p)
        if p:GetX() == 6 and p:GetY() == 4 then
            p.GetOwner = function() return 2 end
            p.GetDistrictType = function() return DISTRICT_TYPE end
        end
        return p
    end
    Map.GetPlot = function(x, y) return wrap(getPlot(x, y)) end
    Map.GetPlotByIndex = function(i) return wrap(getByIndex(i)) end
    Map.GetAdjacentPlot = function(x, y, d) return wrap(getAdj(x, y, d)) end
end
"""


def _run(
    *, zoc_plots: list[int] | None = None, district: int | None = None
) -> tuple[list[str], list[str]]:
    lua = lupa.LuaRuntime(unpack_returned_tuples=True)
    lines: list[str] = []
    g = lua.globals()
    g.print = lambda *v: lines.append("\t".join(str(x) for x in v))
    g.START_X, g.START_Y = 4, 4
    g.TARGET_TYPE = SETTLER
    g.MOVES = 2
    g.DISTRICT_ZOC = district is not None
    g.DISTRICT_TYPE = district
    g.ZOC_PLOTS = lua.table_from(zoc_plots) if zoc_plots is not None else None
    lua.execute(
        "REQ = {}; PATHS = {[405] = {405}}; HILLS = {}; FOREST = {}; RIVER = {}"
    )
    lua.execute(FAKE)
    lua.execute(EXTRA)
    lua.execute(lq.build_attack_unit(1, 6, 4))
    req = lua.globals().REQ
    return lines, [req[i] for i in range(1, len(req) + 1)]


def test_flat_approach_is_allowed_with_no_zoc_information() -> None:
    lines, requests = _run()
    assert requests == ["mv"]
    assert any(l.startswith("OK:MELEE_ATTACK|") for l in lines)


def test_engine_zoc_plot_beside_the_target_refuses_before_moving() -> None:
    lines, requests = _run(zoc_plots=[405])
    assert requests == []
    err = next(l for l in lines if l.startswith("ERR:NOT_REACHABLE|"))
    # Only (5,4) is reachable by path, and the engine says it is in ZOC
    assert "no tile next to it is reachable this turn with a move to spare" in err
    assert "Unit keeps its moves" in err


def test_engine_zoc_list_that_misses_the_approach_tile_allows_it() -> None:
    _, requests = _run(zoc_plots=[999])
    assert requests == ["mv"]


def test_enemy_city_center_or_encampment_exerts_zoc() -> None:
    lines, requests = _run(district=5)
    assert requests == []
    assert any(
        l.startswith("ERR:NOT_REACHABLE|") and "zone of control" in l for l in lines
    )


def test_district_without_zoc_does_not() -> None:
    _, requests = _run(district=6)
    assert requests == ["mv"]


# --- STOPPED_SHORT readback --------------------------------------------------

STOPPED = (
    "ERR:STOPPED_SHORT|Unit was sent from (14,10) toward the target at (16,10) and "
    "did not end next to it (read back 2 tiles away at (14,10)). from:14,10"
)


class StopConn:
    def __init__(self, stops: list[str]):
        self.stops = stops
        self.stop_reads = 0

    async def execute_write(self, lua: str) -> list[str]:
        if "STOP|" in lua:
            i = min(self.stop_reads, len(self.stops) - 1)
            self.stop_reads += 1
            return [self.stops[i]]
        if "ESTIMATE|" in lua:
            return []
        return [STOPPED]


@pytest.fixture
def no_sleep(monkeypatch):
    async def fast(_s):
        return None

    monkeypatch.setattr(asyncio, "sleep", fast)


def _attack(conn: StopConn) -> str:
    gs = GameState(conn)  # type: ignore[arg-type]

    async def nop() -> str:
        return ""

    gs.dismiss_popup = nop  # type: ignore[method-assign]
    return asyncio.run(gs.attack_unit(1, 16, 10))


def test_zoc_stop_next_to_the_target_reports_the_real_tile_and_cause(no_sleep) -> None:
    out = _attack(StopConn(["STOP|15|10|0|1|1"]))
    assert out.startswith("Error: STOPPED_SHORT|")
    assert "moved to (15,10), next to the target at (16,10)" in out
    assert "enemy zone of control" in out
    assert "no moves left" in out
    assert "(14,10)" not in out
    assert "terrain" not in out


def test_stale_first_read_is_polled_until_the_unit_has_moved(no_sleep) -> None:
    conn = StopConn(["STOP|14|10|2|0|2", "STOP|15|10|0|1|1"])
    out = _attack(conn)
    assert conn.stop_reads == 2
    assert "moved to (15,10)" in out


def test_zoc_entry_short_of_the_target_says_so() -> None:
    text = lq.describe_stopped_short((12, 10), (16, 10), (14, 10, 0.0, True, 2))
    assert "entered enemy zone of control at (14,10), 2 tiles from the target" in text


def test_running_out_of_movement_without_zoc_blames_terrain() -> None:
    text = lq.describe_stopped_short((12, 10), (16, 10), (14, 10, 0.0, False, 2))
    assert "ran out of movement" in text


def test_unit_that_never_moved_is_reported_as_such() -> None:
    text = lq.describe_stopped_short((14, 10), (16, 10), (14, 10, 2.0, False, 2))
    assert "did not leave (14,10)" in text


def test_unreadable_stop_keeps_the_original_message(no_sleep) -> None:
    conn = StopConn(["garbage"])
    out = _attack(conn)
    assert out.startswith("Error: STOPPED_SHORT|Unit was sent from (14,10)")
