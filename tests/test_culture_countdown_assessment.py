"""VICTORY ASSESSMENT: our running game culture countdown lifts the Culture score.

When the countdown is positive the score is at least 95 for 5 turns or less, 85 for 10 or
less and 70 for 20 or less. It never drops below the gap-based score, and the text stays as it was.
"""

from __future__ import annotations

import pytest

from civ_mcp import narrate as nr
from test_victory_culture_totals import _assessment, _t, _vp


def _out(turns: int, visiting: int, rival_domestic: int) -> str:
    totals = [
        _t(0, "Rome", visiting, 40, turns=turns, us=True),
        _t(4, "Persia", visiting, rival_domestic),
    ]
    return nr.narrate_victory_progress(_vp(totals))


def _score(line: str) -> int:
    return int(line.split("]")[1].split("%")[0].strip())


def test_countdown_of_five_turns_or_less_scores_95() -> None:
    for turns in (1, 2, 5):
        line = _assessment(_out(turns, 145, 291), "Culture")
        assert _score(line) == 95
        assert "Large tourism gap (gap: 147) (game countdown %d turns)" % turns in line


def test_countdown_of_ten_turns_or_less_scores_85() -> None:
    for turns in (6, 10):
        assert _score(_assessment(_out(turns, 145, 291), "Culture")) == 85


def test_countdown_of_twenty_turns_or_less_scores_70() -> None:
    for turns in (11, 20):
        assert _score(_assessment(_out(turns, 145, 291), "Culture")) == 70


def test_a_countdown_beyond_twenty_turns_keeps_the_gap_score() -> None:
    line = _assessment(_out(21, 145, 291), "Culture")
    assert _score(line) == 15
    assert "(game countdown 21 turns)" in line


def test_no_countdown_keeps_the_gap_score_and_text() -> None:
    line = _assessment(_out(-1, 145, 291), "Culture")
    assert _score(line) == 15
    assert "countdown" not in line


def test_the_countdown_never_lowers_a_higher_gap_score() -> None:
    # Gap 1 is a 70 by the gap; a 3-turn countdown raises it to 95, not below
    line = _assessment(_out(3, 291, 291), "Culture")
    assert _score(line) == 95
    assert "Close to cultural victory (gap: 1) (game countdown 3 turns)" in line


def test_a_dominant_position_with_a_countdown_stays_at_95() -> None:
    line = _assessment(_out(15, 292, 291), "Culture")
    assert _score(line) == 95
    assert "CULTURALLY DOMINANT over all civs! (game countdown 15 turns)" in line


def test_a_zero_countdown_is_not_a_countdown() -> None:
    line = _assessment(_out(0, 145, 291), "Culture")
    assert _score(line) == 15


def _out_without_rivals(turns: int) -> str:
    return nr.narrate_victory_progress(
        _vp([_t(0, "Rome", 145, 40, turns=turns, us=True)])
    )


@pytest.mark.parametrize(
    ("turns", "score"),
    [(3, 95), (8, 85), (15, 70), (25, 20), (-1, 20)],
)
def test_the_countdown_floor_applies_when_rival_totals_are_missing(
    turns: int, score: int
) -> None:
    line = _assessment(_out_without_rivals(turns), "Culture")
    assert _score(line) == score
    assert "No tourism data" in line
