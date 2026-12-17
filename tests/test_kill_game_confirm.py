"""kill_game is refused without confirm=True, since restarts are the user's call."""

from __future__ import annotations

import asyncio

from civ_mcp import server


class _Game:
    def __init__(self) -> None:
        self.disarmed = 0

    def disarm_diplomacy_watch(self) -> None:
        self.disarmed += 1


def test_kill_game_refuses_without_confirm(monkeypatch) -> None:
    gs = _Game()
    killed: list[str] = []

    async def fake_kill():
        killed.append("kill")
        return "Game killed."

    monkeypatch.setattr(server, "_get_game", lambda ctx: gs)
    monkeypatch.setattr(server.game_launcher, "kill_game", fake_kill)
    out = asyncio.run(server.kill_game(None))
    assert out == "Error: Restarts and reloads are the user's call; ask them."
    assert killed == [] and gs.disarmed == 0


def test_kill_game_runs_with_confirm(monkeypatch) -> None:
    gs = _Game()

    async def fake_kill():
        return "Game killed."

    monkeypatch.setattr(server, "_get_game", lambda ctx: gs)
    monkeypatch.setattr(server.game_launcher, "kill_game", fake_kill)
    assert asyncio.run(server.kill_game(None, confirm=True)) == "Game killed."
    assert gs.disarmed == 1
