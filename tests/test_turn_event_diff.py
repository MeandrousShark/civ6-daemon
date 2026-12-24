"""end_turn snapshot diff: charge units spent vs units actually killed."""

from __future__ import annotations

import pytest

import civ_mcp.lua as lq
from civ_mcp.game_state import GameState, _intact_items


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


def _built(
    cid: int,
    name: str,
    building: str,
    intact: tuple[str, ...] = (),
    pillaged: tuple[str, ...] = (),
) -> lq.CitySnapshot:
    return lq.CitySnapshot(
        city_id=cid,
        name=name,
        population=1,
        currently_building=building,
        x=59,
        y=15,
        intact=frozenset(intact),
        pillaged=frozenset(pillaged),
    )


def _info(**kw) -> lq.CityInfo:
    base = dict(
        city_id=7,
        name="Stirling",
        x=59,
        y=15,
        population=3,
        food=0.0,
        production=0.0,
        gold=0.0,
        science=0.0,
        culture=0.0,
        faith=0.0,
        housing=0.0,
        amenities=0,
        turns_to_grow=0,
    )
    base.update(kw)
    return lq.CityInfo(**base)


def _city_messages(before: lq.TurnSnapshot, after: lq.TurnSnapshot) -> list[str]:
    events = GameState._diff_snapshots(before, after)
    return [e.message for e in events if e.category == "city"]


def test_mid_turn_swap_without_a_completion_is_not_finished() -> None:
    # Gov Science at turn start, switched to a Factory repair; nothing completed
    before = _snap(cities=(_built(7, "Stirling", "BUILDING_GOV_SCIENCE"),))
    after = _snap(cities=(_built(7, "Stirling", "BUILDING_FACTORY"),))
    assert _city_messages(before, after) == []


def test_idle_city_given_a_unit_is_not_finished_nothing() -> None:
    before = _snap(cities=(_built(8, "Edinburgh", "nothing"),))
    after = _snap(cities=(_built(8, "Edinburgh", "UNIT_BUILDER"),))
    assert _city_messages(before, after) == []


def test_completed_building_with_an_empty_queue_says_now_nothing() -> None:
    before = _snap(cities=(_built(7, "Stirling", "BUILDING_GRANARY"),))
    after = _snap(cities=(_built(7, "Stirling", "nothing", ("BUILDING_GRANARY",)),))
    assert _city_messages(before, after) == [
        "Stirling finished building BUILDING_GRANARY. Now: nothing."
    ]


def test_completed_building_names_the_next_item() -> None:
    before = _snap(cities=(_built(7, "Stirling", "BUILDING_GRANARY"),))
    after = _snap(
        cities=(_built(7, "Stirling", "BUILDING_LIBRARY", ("BUILDING_GRANARY",)),)
    )
    assert _city_messages(before, after) == [
        "Stirling finished building BUILDING_GRANARY. Now: BUILDING_LIBRARY."
    ]


def test_pillaged_repair_switched_and_finished_mid_turn_is_repaired() -> None:
    # The Factory was pillaged at turn start; the repair finished after a swap
    before = _snap(
        cities=(
            _built(
                7,
                "Stirling",
                "BUILDING_GOV_SCIENCE",
                pillaged=("BUILDING_FACTORY",),
            ),
        )
    )
    after = _snap(cities=(_built(7, "Stirling", "nothing", ("BUILDING_FACTORY",)),))
    assert _city_messages(before, after) == [
        "Stirling repaired BUILDING_FACTORY. Now: nothing."
    ]


def test_a_new_building_is_finished_not_repaired() -> None:
    before = _snap(cities=(_built(7, "Stirling", "BUILDING_FACTORY"),))
    after = _snap(cities=(_built(7, "Stirling", "nothing", ("BUILDING_FACTORY",)),))
    assert _city_messages(before, after) == [
        "Stirling finished building BUILDING_FACTORY. Now: nothing."
    ]


def test_a_placed_district_is_reported_once_it_is_finished() -> None:
    placed = _info(
        districts=["DISTRICT_CAMPUS@59,15"],
        incomplete_districts=["DISTRICT_CAMPUS@59,15"],
    )
    done = _info(districts=["DISTRICT_CAMPUS@59,15"])
    before = _snap(
        cities=(
            _built(7, "Stirling", "DISTRICT_CAMPUS", tuple(_intact_items(placed))),
        )
    )
    still = _snap(
        cities=(
            _built(7, "Stirling", "DISTRICT_CAMPUS", tuple(_intact_items(placed))),
        )
    )
    assert _city_messages(before, still) == []
    finished = _snap(
        cities=(_built(7, "Stirling", "nothing", tuple(_intact_items(done))),)
    )
    assert _city_messages(still, finished) == [
        "Stirling finished building DISTRICT_CAMPUS. Now: nothing."
    ]


def test_a_district_placed_mid_turn_is_not_reported() -> None:
    placed = _info(
        districts=["DISTRICT_CAMPUS@59,15"],
        incomplete_districts=["DISTRICT_CAMPUS@59,15"],
    )
    before = _snap(cities=(_built(7, "Stirling", "nothing"),))
    after = _snap(
        cities=(_built(7, "Stirling", "DISTRICT_CAMPUS", tuple(_intact_items(placed))),)
    )
    assert _city_messages(before, after) == []


def test_a_project_swapped_by_us_this_turn_is_not_reported() -> None:
    before = _snap(cities=(_built(7, "Stirling", "PROJECT_LAUNCH_EARTH_SATELLITE"),))
    after = _snap(cities=(_built(7, "Stirling", "BUILDING_FACTORY"),))
    events = GameState._diff_snapshots(before, after, None, {7})
    assert [e.message for e in events if e.category == "city"] == []


def test_finished_district_is_reported() -> None:
    before = _snap(cities=(_built(7, "Stirling", "DISTRICT_CAMPUS"),))
    after = _snap(cities=(_built(7, "Stirling", "nothing", ("DISTRICT_CAMPUS",)),))
    assert _city_messages(before, after) == [
        "Stirling finished building DISTRICT_CAMPUS. Now: nothing."
    ]


def test_finished_project_is_still_reported_from_the_queue() -> None:
    before = _snap(cities=(_built(7, "Stirling", "PROJECT_LAUNCH_EARTH_SATELLITE"),))
    after = _snap(cities=(_built(7, "Stirling", "nothing"),))
    assert _city_messages(before, after) == [
        "Stirling finished building PROJECT_LAUNCH_EARTH_SATELLITE. Now: nothing."
    ]


def test_corrupted_queue_after_a_completion_says_so() -> None:
    before = _snap(cities=(_built(7, "Stirling", "BUILDING_GRANARY"),))
    after = _snap(
        cities=(_built(7, "Stirling", "CORRUPTED_QUEUE", ("BUILDING_GRANARY",)),)
    )
    assert _city_messages(before, after) == [
        "Stirling finished building BUILDING_GRANARY. "
        "Now: nothing (queue invalidated - set new production)."
    ]


def test_completed_unit_is_reported_only_as_a_new_unit() -> None:
    before = _snap(cities=(_built(8, "Edinburgh", "UNIT_BUILDER"),))
    after = _snap(
        _unit(9, "Builder", "UNIT_BUILDER"),
        cities=(_built(8, "Edinburgh", "nothing"),),
    )
    events = GameState._diff_snapshots(before, after)
    assert [e.message for e in events] == [
        "New unit: Builder (UNIT_BUILDER) at (59,15)."
    ]


def test_a_placed_district_and_a_wonder_district_are_not_intact() -> None:
    city = _info(
        buildings=["PYRAMIDS"],
        districts=["DISTRICT_CAMPUS@59,15", "DISTRICT_WONDER@59,15"],
        incomplete_districts=["DISTRICT_CAMPUS@59,15"],
    )
    assert _intact_items(city) == {"BUILDING_PYRAMIDS"}


def test_intact_items_skip_pillaged_and_strip_district_coordinates() -> None:
    city = lq.CityInfo(
        city_id=7,
        name="Stirling",
        x=59,
        y=15,
        population=3,
        food=0.0,
        production=0.0,
        gold=0.0,
        science=0.0,
        culture=0.0,
        faith=0.0,
        housing=0.0,
        amenities=0,
        turns_to_grow=0,
        buildings=["GRANARY", "FACTORY"],
        pillaged_buildings=["BUILDING_FACTORY"],
        districts=["DISTRICT_CAMPUS@59,15", "DISTRICT_THEATER_SQUARE@60,16"],
        pillaged_districts=["DISTRICT_THEATER_SQUARE"],
    )
    assert _intact_items(city) == {"BUILDING_GRANARY", "DISTRICT_CAMPUS"}


@pytest.mark.parametrize("rocket", ["SMALL_ROCKET", "MEDIUM_ROCKET", "LARGE_ROCKET"])
def test_a_space_project_placeholder_is_not_intact(rocket: str) -> None:
    assert _intact_items(_info(buildings=[rocket, "GRANARY"])) == {"BUILDING_GRANARY"}


def test_a_space_project_finishing_is_reported_as_the_project() -> None:
    # The placeholder appears on completion; the project's queue change is the report
    before = _snap(cities=(_built(7, "Stirling", "PROJECT_LAUNCH_EARTH_SATELLITE"),))
    done = _info(buildings=["SMALL_ROCKET"])
    after = _snap(
        cities=(_built(7, "Stirling", "nothing", tuple(_intact_items(done))),)
    )
    assert _city_messages(before, after) == [
        "Stirling finished building PROJECT_LAUNCH_EARTH_SATELLITE. Now: nothing."
    ]
