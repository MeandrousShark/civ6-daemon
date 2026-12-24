"""Fake end_turn poll reads: the poll gets the turn and the diplomacy counter in one read."""

from __future__ import annotations


def with_counter(turn_number, counter: int | None = None):
    """Adapt a fake turn reader to the poll's ``(turn, counter)`` read."""

    async def read(gs):
        return await turn_number(gs), counter

    return read
