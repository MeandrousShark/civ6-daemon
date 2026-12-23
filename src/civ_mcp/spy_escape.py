"""Choose a caught spy's escape route by pressing the EspionageEscape popup's own button.

Every step is its own Lua call. None of them calls GetNextEscapingSpyID,
PlayerOperations.SET_ESCAPE_ROUTE or SetHide from our code: the popup opens
through the notification's LuaEvent, and its OnButtonN function makes the choice.
"""

from __future__ import annotations

import asyncio
import logging

from civ_mcp import lua as lq
from civ_mcp import tuner_client

log = logging.getLogger(__name__)

ESCAPE_BLOCKER = "ENDTURN_BLOCKING_SPY_CHOOSE_ESCAPE_ROUTE"
# Seconds to let the game apply the choice before the blockers are read again.
SETTLE_S = 1.0
_ROUTES = ", ".join(lq.ESCAPE_ROUTE_BUTTONS)


def _stop(reason: str) -> str:
    return f"Error: {reason}. Nothing was chosen."


def _wrong_state(fields: list[str]) -> str:
    found = fields[0] if fields else "unknown"
    return f"the EspionageEscape state did not match (found {found})"


async def choose_escape_route(conn, route: str) -> str:
    """Choose ``route`` for the caught spy, or say why nothing was chosen."""
    key = route.strip().upper() if isinstance(route, str) else ""
    if key not in lq.ESCAPE_ROUTE_BUTTONS:
        return f"Error: unknown escape route {route!r}. Use one of: {_ROUTES}."
    if not await _escape_blocker_pending(conn):
        return "No spy needs an escape route right now. Nothing was chosen."

    status, fields = await _run_in_popup(conn, lq.build_escape_popup_probe())
    if status == "NO_STATE":
        return _stop("the EspionageEscape popup state is not loaded")
    if status == "WRONG_STATE":
        return _stop(_wrong_state(fields))
    if status not in ("VISIBLE", "HIDDEN"):
        return _stop(f"no clear reply from the escape popup ({status})")
    if status == "HIDDEN":
        open_status, _ = lq.parse_escape_popup(
            await conn.execute_write(lq.build_escape_popup_open())
        )
        if open_status != "OPENED":
            return _stop(f"the escape popup could not be opened ({open_status})")

    status, fields = await _run_in_popup(conn, lq.build_escape_route_press(key))
    if status == "PRESSED":
        await asyncio.sleep(SETTLE_S)
        if await _escape_blocker_pending(conn):
            return (
                f"Pressed {key} in the escape popup, but the escape-route blocker is "
                "still there. Another spy may be waiting for a route, or the choice "
                "did not register. Not retried; check the game UI."
            )
        return (
            f"Chose {key} as the spy's escape route. The blocker is gone; "
            "call end_turn again."
        )
    if status == "DISABLED":
        enabled = fields[0].replace(",", ", ") if fields and fields[0] else "none"
        return _stop(f"{key} is not available for this city (enabled: {enabled})")
    if status == "HIDDEN":
        return _stop("the escape popup did not show")
    if status == "WRONG_STATE":
        return _stop(_wrong_state(fields))
    if status == "ERROR":
        detail = fields[0] if fields else ""
        return (
            f"Error: the escape popup raised an error while choosing {key} ({detail}). "
            "Nothing was retried; check the game UI."
        )
    return (
        f"Error: no clear reply from the escape popup while choosing {key} ({status}). "
        "Nothing was retried; check the game UI."
    )


async def _escape_blocker_pending(conn) -> bool:
    lines = await conn.execute_write(lq.build_end_turn_blocking_query())
    return any(bt == ESCAPE_BLOCKER for bt, _ in lq.parse_end_turn_blocking(lines))


async def _run_in_popup(conn, lua: str) -> tuple[str, list[str]]:
    """Run ``lua`` in the popup's Lua state, looking the index up again once if it moved.

    Retrying is safe: a WRONG_STATE reply means the chunk returned before it
    touched the game.
    """
    await conn.ensure_game_states()
    status, fields = "NO_STATE", []
    for _ in range(2):
        idx = tuner_client.find_lua_state(conn.lua_states, lq.ESCAPE_POPUP_STATE)
        if idx is None:
            return "NO_STATE", []
        status, fields = lq.parse_escape_popup(await conn.execute_in_state(idx, lua))
        if status != "WRONG_STATE":
            break
        log.info("EspionageEscape state %s did not match; looking it up again", idx)
    return status, fields
