"""UNIMPROVED_TILES: worked tiles a builder could improve now."""

from __future__ import annotations

import civ_mcp.lua as lq
from civ_mcp.lua.cities import build_worked_tiles_query, parse_worked_tiles
from civ_mcp.narrate import MAX_NORMAL_TASKS, narrate_builder_tasks
from civ_mcp.scripting import snapshot as sn
from test_citizen_management import _rt


def _task(x, y, imp="IMPROVEMENT_FARM", res="", **kw):
    base = dict(priority="normal", resource_class="none", city_name="Rome", distance=x)
    base.update(kw)
    return lq.BuilderTask(x=x, y=y, improvement=imp, resource=res, **base)


def _wire(improve, units=()):
    return sn._unimproved_wire({"improve": improve, "units": list(units)})


def test_query_lists_worked_unimproved_tiles_only():
    lua, lines = _rt()
    # Plot 2 is worked and improved, 3 and 4 are free, 5 is a district.
    lua.execute("""
        for i = 1, 5 do
            local p = Map.GetPlotByIndex(i)
            p.GetImprovementType = function() return i == 2 and 1 or -1 end
        end
        CITYNAME = "Ro|me"
    """)
    lua.execute(build_worked_tiles_query())
    assert parse_worked_tiles(lines) == {(1, 0): (3, "Ro/me")}


def test_unfinished_scan_is_none():
    assert parse_worked_tiles(["WTILE|3|1|0|Rome"]) is None
    assert parse_worked_tiles(["WTILES_END|1"]) == {}


def test_summary_keeps_jobs_doable_now():
    worked = {(x, 0): (3, "Rome") for x in range(8)}
    got = sn.improve_summary(
        worked,
        [
            _task(0, 0),
            _task(1, 0, "IMPROVEMENT_MINE", "IRON", resource_class="strategic"),
            _task(2, 0, "IMPROVEMENT_MINE_LOCKED", "NITER"),
            _task(3, 0, priority="flooded"),
            _task(4, 0, "REPAIR", "FARM", resource_class="pillaged"),
            _task(5, 0, "IMPROVEMENT_MINE", "IRON", replaces="IMPROVEMENT_FARM"),
            _task(6, 0, "UNKNOWN", "ODD"),
            _task(40, 0),
        ],
    )
    assert got["open"] == 3
    assert [(t["x"], t["resource"]) for t in got["tiles"]] == [(1, "IRON"), (0, "")]


def test_wire_threshold_and_builder_charges():
    worked = {(x, 0): (x % 2, f"City{x % 2}") for x in range(5)}
    improve = sn.improve_summary(worked, [_task(x, 0) for x in range(5)])
    two = {**improve, "tiles": improve["tiles"][:2]}
    assert _wire(two) == [] and _wire(None) == []
    w = _wire(improve, [{"unit_type": "UNIT_BUILDER", "build_charges": 3}])[0]
    assert w["count"] == 5 and "City0 3, City1 2" in w["msg"]
    assert "2 short: queue or buy Builders" in w["msg"]
    w = _wire(improve, [{"unit_type": "UNIT_BUILDER", "build_charges": 6}])[0]
    assert "send them" in w["msg"]


def test_report_carries_the_wire():
    from test_scripting_snapshot import _snap, _wires

    snap = _snap()
    worked = {(x, 0): (1, "Rome") for x in range(4)}
    snap["improve"] = sn.improve_summary(worked, [_task(x, 0) for x in range(4)])
    assert _wires(sn.build_report(snap, None, None), "UNIMPROVED_TILES")


def test_long_normal_list_says_how_many_are_hidden():
    builder = lq.BuilderInfo(unit_id=1, unit_index=1, x=0, y=0, charges=3, moves=2)
    text = narrate_builder_tasks([_task(x, 0) for x in range(50)], [builder])
    assert "50 tasks" in text and f"(+{50 - MAX_NORMAL_TASKS} more)" in text
    assert text.count("build FARM") == MAX_NORMAL_TASKS
