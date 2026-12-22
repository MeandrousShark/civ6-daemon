import pytest

from civ_mcp.lua.models import GameOverview
from civ_mcp.narrate import narrate_overview
from civ_mcp.scripting.snapshot import _balance


def test_overview_floors_gold_and_faith_like_the_game() -> None:
    ov = GameOverview(
        turn=121,
        player_id=0,
        civ_name="England",
        leader_name="Elizabeth",
        gold=648.8,
        gold_per_turn=424.2,
        science_yield=165.5,
        culture_yield=93.6,
        faith=327.9,
        current_research="",
        current_civic="",
        num_cities=14,
        num_units=42,
    )
    text = narrate_overview(ov)
    assert "Gold: 648 (+424/turn)" in text
    assert "Faith: 327 |" in text


@pytest.mark.parametrize(
    ("value", "shown"), [(648.8, "648"), ("648.8", "648"), (-0.5, "-1"), (None, "?")]
)
def test_snapshot_balance(value: object, shown: str) -> None:
    assert _balance(value) == shown
