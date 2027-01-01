"""The set_policies mismatch warning names an open diplomacy screen."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

from civ_mcp.game_state import GameState


def _set(current, sessions) -> tuple[str, GameState]:
    conn = SimpleNamespace(execute_write=AsyncMock(return_value=["OK:POLICIES_SET|x"]))
    gs = GameState(conn)  # type: ignore[arg-type]
    slot = SimpleNamespace(slot_index=0, current_policy=current)
    gs.get_policies = AsyncMock(return_value=SimpleNamespace(slots=[slot]))
    gs.get_diplomacy_sessions = AsyncMock(**sessions)
    return asyncio.run(gs.set_policies({0: "POLICY_AGOGE"})), gs


def test_names_the_open_screen():
    session = SimpleNamespace(
        other_player_id=4, other_leader_name="Cleopatra", other_civ_name="Egypt"
    )
    out, _ = _set(None, {"return_value": [session]})
    assert "SILENT_FAILURE" in out and "Cleopatra of Egypt (player 4)" in out
    assert "respond_to_diplomacy" in out


def test_general_advice_without_a_screen_or_when_the_check_fails():
    for sessions in ({"return_value": []}, {"side_effect": RuntimeError("tuner")}):
        out, _ = _set(None, sessions)
        assert "Try a different policy" in out


def test_success_asks_nothing_more():
    out, gs = _set("POLICY_AGOGE", {"return_value": []})
    assert "WARN" not in out
    gs.get_diplomacy_sessions.assert_not_called()
