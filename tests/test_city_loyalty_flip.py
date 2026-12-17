"""get_cities loyalty line: "flips in N turns" only when loyalty is falling."""

from civ_mcp import lua as lq
from civ_mcp import narrate as nr


def _city(loyalty: float, per_turn: float) -> lq.CityInfo:
    return lq.CityInfo(
        city_id=65536,
        name="Testville",
        x=3,
        y=4,
        population=5,
        food=2.0,
        production=3.0,
        gold=1.0,
        science=1.0,
        culture=1.0,
        faith=0.0,
        housing=4.0,
        amenities=2,
        turns_to_grow=8,
        food_surplus=2.0,
        food_stored=10.0,
        growth_threshold=20,
        loyalty=loyalty,
        loyalty_max=100.0,
        loyalty_per_turn=per_turn,
    )


def _loyalty_line(loyalty: float, per_turn: float) -> str:
    text = nr.narrate_cities([_city(loyalty, per_turn)])
    return next(line for line in text.splitlines() if "Loyalty" in line)


def test_rising_loyalty_has_no_flip_countdown() -> None:
    line = _loyalty_line(50.0, 18.0)
    assert "!! Loyalty: 50/100 (+18.0/turn)" in line
    assert "flips" not in line


def test_falling_loyalty_shows_ceiling_countdown() -> None:
    line = _loyalty_line(50.0, -18.0)
    assert "!! Loyalty: 50/100 (-18.0/turn, flips in 3 turns)" in line


def test_countdown_rounds_up_partial_turns() -> None:
    line = _loyalty_line(10.0, -4.0)
    assert "flips in 3 turns" in line


def test_zero_change_has_no_countdown() -> None:
    line = _loyalty_line(60.0, 0.0)
    assert "flips" not in line


def test_loyalty_at_zero_with_falling_change_reports_one_turn() -> None:
    line = _loyalty_line(0.0, -2.0)
    assert "flips in 1 turns" in line


def test_countdown_comes_from_loyalty_and_change_not_engine_field() -> None:
    city = _city(50.0, -18.0)
    city.turns_to_loyalty_flip = 9
    text = nr.narrate_cities([city])
    assert "flips in 3 turns" in text
