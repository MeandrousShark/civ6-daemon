"""end_turn snapshot diff: charge units spent vs units actually killed."""

from __future__ import annotations

import civ_mcp.lua as lq
from civ_mcp.game_state import GameState


def _unit(uid: int, name: str, utype: str, charges: int = 0) -> lq.UnitInfo:
    return lq.UnitInfo(
        unit_id=uid,
        unit_index=uid,
        name=name,
        unit_type=utype,
        x=59,
        y=15,
        moves_remaining=2,
        max_moves=2,
        health=100,
        max_health=100,
        build_charges=charges,
    )


def _city(cid: int, name: str, x: int, y: int) -> lq.CitySnapshot:
    return lq.CitySnapshot(
        city_id=cid, name=name, population=1, currently_building="", x=x, y=y
    )


def _snap(
    *units: lq.UnitInfo, cities: tuple[lq.CitySnapshot, ...] = ()
) -> lq.TurnSnapshot:
    return lq.TurnSnapshot(
        turn=110,
        units={u.unit_id: u for u in units},
        cities={c.city_id: c for c in cities},
        current_research="",
        current_civic="",
    )


def _threat(x: int, y: int) -> lq.ThreatInfo:
    return lq.ThreatInfo(
        unit_type="UNIT_WARRIOR",
        x=x,
        y=y,
        hp=100,
        max_hp=100,
        combat_strength=20,
        ranged_strength=0,
        distance=3,
        owner_id=63,
        owner_name="Barbarian",
    )


def test_builder_with_last_charge_without_threat_data_is_hedged() -> None:
    before = _snap(_unit(1, "Builder", "UNIT_BUILDER", charges=1))
    events = GameState._diff_snapshots(before, _snap())
    assert len(events) == 1
    ev = events[0]
    assert "was killed" not in ev.message
    assert "likely used its last charge; verify it was not captured" in ev.message
    assert "(59,15)" in ev.message
    assert ev.priority == 2


def test_builder_with_last_charge_and_no_hostile_nearby_is_benign() -> None:
    before = _snap(_unit(1, "Builder", "UNIT_BUILDER", charges=1))
    events = GameState._diff_snapshots(before, _snap(), [_threat(70, 15)])
    assert events[0].priority == 3
    assert "no hostile nearby" in events[0].message


def test_builder_vanishing_near_a_threat_is_a_likely_loss() -> None:
    before = _snap(_unit(1, "Builder", "UNIT_BUILDER", charges=1))
    events = GameState._diff_snapshots(before, _snap(), [_threat(61, 15)])
    assert events[0].priority == 1
    assert "likely killed or captured" in events[0].message


def test_great_person_with_one_charge_vanishing_is_killed() -> None:
    before = _snap(_unit(4, "Great Scientist", "UNIT_GREAT_SCIENTIST", charges=1))
    events = GameState._diff_snapshots(before, _snap(), [_threat(70, 15)])
    assert "was killed!" in events[0].message
    assert events[0].priority == 1


def test_hex_distance_odd_r() -> None:
    from civ_mcp.game_state import _hex_distance

    assert _hex_distance(59, 15, 59, 15) == 0
    assert _hex_distance(59, 15, 60, 15) == 1
    # Odd row 15 is shifted right: its north neighbors are x=59 and x=60
    assert _hex_distance(59, 15, 59, 16) == 1
    assert _hex_distance(59, 15, 60, 16) == 1
    assert _hex_distance(59, 15, 58, 16) == 2


def test_unit_without_charges_is_still_reported_killed() -> None:
    before = _snap(_unit(2, "Warrior", "UNIT_WARRIOR"))
    events = GameState._diff_snapshots(before, _snap())
    assert len(events) == 1
    assert "was killed! Last seen at (59,15)" in events[0].message
    assert events[0].priority == 1


def test_builder_with_several_charges_vanishing_is_a_loss() -> None:
    before = _snap(_unit(3, "Builder", "UNIT_BUILDER", charges=2))
    events = GameState._diff_snapshots(before, _snap())
    assert "was killed" in events[0].message


def test_settler_that_founded_a_city_is_not_killed() -> None:
    settler = _unit(5, "Settler", "UNIT_SETTLER")
    after = _snap(cities=(_city(9, "Brundisium", 59, 15),))
    events = GameState._diff_snapshots(_snap(settler), after)
    unit_events = [e for e in events if e.category == "unit"]
    assert len(unit_events) == 1
    assert "founded Brundisium at (59,15)" in unit_events[0].message
    assert unit_events[0].priority == 3


def test_settler_vanishing_away_from_any_city_is_killed() -> None:
    settler = _unit(5, "Settler", "UNIT_SETTLER")
    after = _snap(cities=(_city(9, "Elsewhere", 40, 15),))
    events = GameState._diff_snapshots(_snap(settler), after)
    assert "was killed!" in [e for e in events if e.category == "unit"][0].message


def _at(u: lq.UnitInfo, x: int, y: int, formation: str = "") -> lq.UnitInfo:
    u.x, u.y, u.formation = x, y, formation
    return u


def test_unit_merged_into_a_corps_is_not_reported_killed() -> None:
    a = _at(_unit(1, "Varu", "UNIT_INDIAN_VARU"), 59, 15)
    b = _at(_unit(2, "Varu", "UNIT_INDIAN_VARU"), 60, 15)
    before = _snap(a, b)
    after = _snap(_at(_unit(1, "Varu", "UNIT_INDIAN_VARU"), 59, 15, "Corps"))
    events = GameState._diff_snapshots(before, after)
    assert [e.message for e in events] == [
        "Your Varu (UNIT_INDIAN_VARU) at (60,15) merged into a corps/army."
    ]
    assert all("killed" not in e.message for e in events)


def test_merge_into_an_army_needs_a_formation_change_and_adjacency() -> None:
    a = _at(_unit(1, "Sowar", "UNIT_MUGHAL_SOWAR"), 59, 15, "Corps")
    b = _at(_unit(2, "Sowar", "UNIT_MUGHAL_SOWAR"), 59, 15, "Corps")
    far = _at(_unit(3, "Sowar", "UNIT_MUGHAL_SOWAR"), 70, 15)
    before = _snap(a, b, far)
    after = _snap(_at(_unit(1, "Sowar", "UNIT_MUGHAL_SOWAR"), 59, 15, "Army"))
    msgs = sorted(e.message for e in GameState._diff_snapshots(before, after))
    assert any("(59,15) merged into a corps/army" in m for m in msgs)
    assert any(
        "killed" in m and "(70,15)" in m for m in msgs
    )  # too far to be the merge


def test_one_survivor_explains_one_vanished_unit() -> None:
    a = _at(_unit(1, "Varu", "UNIT_INDIAN_VARU"), 59, 15)
    b = _at(_unit(2, "Varu", "UNIT_INDIAN_VARU"), 60, 15)
    c = _at(_unit(3, "Varu", "UNIT_INDIAN_VARU"), 58, 15)
    before = _snap(a, b, c)
    after = _snap(_at(_unit(1, "Varu", "UNIT_INDIAN_VARU"), 59, 15, "Corps"))
    msgs = [e.message for e in GameState._diff_snapshots(before, after)]
    assert sum("merged" in m for m in msgs) == 1
    assert sum("killed" in m for m in msgs) == 1


def test_a_different_unit_type_is_not_a_merge() -> None:
    a = _at(_unit(1, "Varu", "UNIT_INDIAN_VARU"), 59, 15)
    b = _at(_unit(2, "Archer", "UNIT_ARCHER"), 60, 15)
    before = _snap(a, b)
    after = _snap(_at(_unit(1, "Varu", "UNIT_INDIAN_VARU"), 59, 15, "Corps"))
    msgs = [e.message for e in GameState._diff_snapshots(before, after)]
    assert len(msgs) == 1 and "killed" in msgs[0]


def test_missionary_with_last_charge_is_used_up_not_killed() -> None:
    before = _snap(_unit(1, "Missionary", "UNIT_MISSIONARY", charges=1))
    events = GameState._diff_snapshots(before, _snap(), threats=[])
    assert len(events) == 1
    assert events[0].priority == 3
    assert "used up" in events[0].message and "killed!" not in events[0].message


def test_apostle_with_last_charge_and_no_threat_data_is_used_up() -> None:
    before = _snap(_unit(1, "Apostle", "UNIT_APOSTLE", charges=1))
    events = GameState._diff_snapshots(before, _snap())
    assert "used up" in events[0].message


def test_missionary_with_last_charge_next_to_an_enemy_may_be_killed() -> None:
    before = _snap(_unit(1, "Missionary", "UNIT_MISSIONARY", charges=1))
    events = GameState._diff_snapshots(before, _snap(), threats=[_threat(60, 15)])
    assert events[0].priority == 1
    assert "likely killed or captured" in events[0].message


def test_missionary_with_charges_left_is_still_reported_killed() -> None:
    before = _snap(_unit(1, "Missionary", "UNIT_MISSIONARY", charges=3))
    events = GameState._diff_snapshots(before, _snap())
    assert events[0].priority == 1 and "was killed" in events[0].message
