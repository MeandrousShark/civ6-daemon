"""Unit ids are recycled: a vanished unit's id can name a new unit in the next snapshot.

Covers the end_turn diff (GameState._diff_snapshots), the daemon diff
(scripting.snapshot._diff) and the shared helpers in civ_mcp.unit_fate.
"""

from __future__ import annotations

import civ_mcp.lua as lq
from civ_mcp.game_state import GameState
from civ_mcp.scripting.snapshot import _diff
from civ_mcp.unit_fate import merged_survivor, reused_by, unexplained_losses


def _unit(
    uid: int,
    utype: str,
    x: int = 59,
    y: int = 15,
    health: int = 100,
    cs: int = 0,
    rs: int = 0,
    formation: str = "",
) -> lq.UnitInfo:
    return lq.UnitInfo(
        unit_id=uid,
        unit_index=uid,
        name=utype.replace("UNIT_", "").title(),
        unit_type=utype,
        x=x,
        y=y,
        moves_remaining=2,
        max_moves=2,
        health=health,
        max_health=100,
        combat_strength=cs,
        ranged_strength=rs,
        formation=formation,
    )


def _snap(*units: lq.UnitInfo) -> lq.TurnSnapshot:
    return lq.TurnSnapshot(
        turn=232,
        units={u.unit_id: u for u in units},
        cities={},
        current_research="",
        current_civic="",
    )


def _events(before, after):
    return [e.message for e in GameState._diff_snapshots(before, after)]


def _levels(before, after):
    return {e.message: e.priority for e in GameState._diff_snapshots(before, after)}


TANK = "UNIT_TANK"
BOMBER = "UNIT_BOMBER"


def test_recycled_id_counts_the_old_unit_as_lost():
    before = _snap(_unit(101, TANK, cs=28), _unit(102, TANK, cs=28))
    after = _snap(_unit(101, BOMBER, x=40, y=20, rs=0))
    msgs = _levels(before, after)
    lost = "Your Tank #101 at (59,15) was lost (id reused by Bomber): likely killed."
    assert msgs[lost] == 1
    assert not any("took" in m or "healed" in m for m in msgs)
    assert any("Tank" in m and "was killed" in m and "(59,15)" in m for m in msgs)


def test_recycled_id_loss_is_counted_per_type():
    before = _snap(_unit(101, TANK, cs=28), _unit(102, TANK, cs=28))
    after = _snap(_unit(101, BOMBER, x=40, y=20))
    msgs = _events(before, after)
    assert (
        "Military count: UNIT_TANK 2 -> 0, 2 lost with no upgrade or merge to explain it."
        in msgs
    )


def test_recycled_id_on_the_same_tile_reads_as_a_replacement():
    before = _snap(_unit(401, TANK, cs=28))
    after = _snap(_unit(401, "UNIT_SWORDSMAN", cs=35))
    msgs = _levels(before, after)
    replaced = (
        "Your Tank #401 at (59,15) was replaced by Swordsman on the same tile "
        "(upgrade or id reuse)."
    )
    assert msgs[replaced] == 3
    assert not any("count" in m for m in msgs)


def test_upgrade_with_a_new_id_gets_no_count_line():
    before = _snap(_unit(201, "UNIT_WARRIOR", cs=20))
    after = _snap(_unit(202, "UNIT_SWORDSMAN", cs=35))
    assert not any("Military count" in m for m in _events(before, after))


def test_merge_gets_no_count_line():
    before = _snap(_unit(301, "UNIT_WARRIOR", cs=20), _unit(302, "UNIT_WARRIOR", cs=20))
    after = _snap(_unit(301, "UNIT_WARRIOR", cs=20, formation="Corps"))
    msgs = _events(before, after)
    assert any("merged into a corps/army" in m for m in msgs)
    assert not any("Military count" in m for m in msgs)


def test_same_id_same_type_still_reports_damage_only():
    before = _snap(_unit(501, TANK, cs=28, health=100))
    after = _snap(_unit(501, TANK, cs=28, health=60))
    msgs = _levels(before, after)
    assert msgs == {"Your Tank (UNIT_TANK) took 40 damage! HP: 60/100 at (59,15).": 2}


def test_civilians_do_not_feed_the_military_count():
    before = _snap(_unit(601, "UNIT_BUILDER"))
    after = _snap()
    msgs = _events(before, after)
    assert not any("Military count" in m for m in msgs)


def test_reused_by_needs_a_different_type_and_a_unit():
    assert reused_by(_unit(1, TANK), None) is False
    assert reused_by(_unit(1, TANK), _unit(1, TANK)) is False
    assert reused_by(_unit(1, TANK), _unit(1, BOMBER)) is True


def test_reused_by_works_on_daemon_rows():
    assert reused_by({"unit_type": TANK}, {"unit_type": BOMBER}) is True
    assert reused_by({"unit_type": TANK}, {"unit_type": TANK}) is False


def test_merged_survivor_skips_a_recycled_id():
    gone = _unit(2, "UNIT_WARRIOR", cs=20)
    before = {1: _unit(1, "UNIT_WARRIOR", cs=20), 2: gone}
    after = {1: _unit(1, BOMBER, formation="Corps")}
    assert merged_survivor(gone, before, after, set()) is None


def test_unexplained_losses_respects_merged_units():
    gone = _unit(1, "UNIT_WARRIOR", cs=20)
    before = {1: gone, 2: _unit(2, "UNIT_WARRIOR", cs=20)}
    after = {2: _unit(2, "UNIT_WARRIOR", cs=20, formation="Corps")}
    assert unexplained_losses(before, after, [gone]) == []
    assert unexplained_losses(before, after, []) == [("UNIT_WARRIOR", 2, 1, 1)]


def test_daemon_diff_flags_a_recycled_id():
    def row(uid, utype, x=59, y=15, health=100, cs=28):
        return {
            "unit_id": uid,
            "unit_type": utype,
            "name": utype.replace("UNIT_", "").title(),
            "x": x,
            "y": y,
            "health": health,
            "military": cs > 0,
            "combat_strength": cs,
        }

    prev = {"units": [row(101, TANK), row(102, TANK)], "cities": [], "threats": []}
    cur = {"units": [row(101, BOMBER, x=40, y=20, cs=0)], "cities": [], "threats": []}
    out = _diff(cur, prev)
    kinds = [d["kind"] for d in out]
    assert "UNIT_LOST" in kinds
    lost = next(d for d in out if d["kind"] == "UNIT_LOST" and d["unit_id"] == 101)
    assert (
        lost["msg"]
        == "Tank #101 at (59,15) was lost (id reused by Bomber): likely killed"
    )


def test_daemon_diff_same_tile_recycle_is_a_replacement():
    row = lambda uid, t, cs: {  # noqa: E731
        "unit_id": uid,
        "unit_type": t,
        "name": t,
        "x": 59,
        "y": 15,
        "health": 100,
        "military": True,
        "combat_strength": cs,
    }
    prev = {"units": [row(7, "UNIT_TANK", 28)], "cities": [], "threats": []}
    cur = {"units": [row(7, "UNIT_SWORDSMAN", 35)], "cities": [], "threats": []}
    out = _diff(cur, prev)
    assert [d["kind"] for d in out] == ["UNIT_REPLACED"]
