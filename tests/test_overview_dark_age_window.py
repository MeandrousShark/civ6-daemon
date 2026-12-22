from civ_mcp.lua.models import GameOverview
from civ_mcp.narrate import narrate_overview


def _ov(**kw) -> GameOverview:
    base = dict(
        turn=56,
        player_id=0,
        civ_name="England",
        leader_name="Elizabeth",
        gold=50,
        gold_per_turn=64,
        science_yield=14,
        culture_yield=23,
        faith=240,
        current_research="",
        current_civic="",
        num_cities=7,
        num_units=20,
        era_name="Classical Era",
        era_score=38,
        era_dark_threshold=63,
        era_golden_threshold=77,
    )
    base.update(kw)
    return GameOverview(**base)


def test_early_era_deficit_is_not_a_warning() -> None:
    text = narrate_overview(_ov(era_turns_left=0, era_min_turns_left=None))
    assert "short of avoiding Dark Age" not in text
    assert "(25 to Normal)" in text


def test_far_era_end_is_not_a_warning() -> None:
    text = narrate_overview(_ov(era_turns_left=40, era_min_turns_left=30))
    assert "short of avoiding Dark Age" not in text


def test_warns_when_the_era_can_end_within_ten_turns() -> None:
    text = narrate_overview(_ov(era_turns_left=12, era_min_turns_left=8))
    assert "!! 25 short of avoiding Dark Age" in text


def test_golden_unchanged() -> None:
    assert "-> GOLDEN AGE" in narrate_overview(_ov(era_score=80))
