"""Why a unit vanished between two snapshots: merged into a corps/army or used up.

Works on both the dataclass units of end_turn snapshots and the dict rows of
the daemon snapshot.
"""

from __future__ import annotations

from collections import Counter
from typing import Any, Iterable, Mapping

from civ_mcp.nukes import hex_distance

# Religious units that are consumed by their last charge.
RELIGIOUS_UNITS = frozenset({"UNIT_MISSIONARY", "UNIT_APOSTLE", "UNIT_INQUISITOR"})

# A hostile unit this close to where a unit vanished may have killed it.
KILL_RANGE = 2

_FORMATION_RANK = {"": 0, "Corps": 1, "Army": 2}


def _get(obj: Any, key: str, default: Any = None) -> Any:
    if isinstance(obj, dict):
        return obj.get(key, default)
    return getattr(obj, key, default)


def _pos(u: Any) -> tuple[int, int]:
    return int(_get(u, "x")), int(_get(u, "y"))


def _rank(u: Any) -> int:
    return _FORMATION_RANK.get(_get(u, "formation", "") or "", 0)


def merged_survivor(
    gone: Any,
    before: Mapping[int, Any],
    after: Mapping[int, Any],
    claimed: set[int],
    map_info: dict | None = None,
) -> int | None:
    """Id of the unit ``gone`` merged into, or None.

    A survivor of the same type whose formation rose (single -> corps -> army)
    and that stood on the same or an adjacent tile, before or after. Each
    survivor absorbs one vanished unit (``claimed`` tracks the ones taken).
    """
    utype = _get(gone, "unit_type")
    gpos = _pos(gone)
    best: tuple[int, int] | None = None
    for uid, was in before.items():
        now = after.get(uid)
        if now is None or uid in claimed or _get(was, "unit_type") != utype:
            continue
        if _get(now, "unit_type") != utype:
            continue
        if _rank(now) <= _rank(was):
            continue
        d = min(
            hex_distance(gpos, _pos(was), map_info),
            hex_distance(gpos, _pos(now), map_info),
        )
        if d <= 1 and (best is None or d < best[0]):
            best = (d, uid)
    if best is None:
        return None
    claimed.add(best[1])
    return best[1]


def used_last_charge(gone: Any) -> bool:
    """True for a religious unit that had at most one charge left."""
    return _get(gone, "unit_type") in RELIGIOUS_UNITS and (
        (_get(gone, "build_charges", 0) or 0) <= 1
    )


def hostile_near(gone: Any, hostiles: Iterable[tuple[int, int]]) -> bool:
    gpos = _pos(gone)
    return any(hex_distance(gpos, h) <= KILL_RANGE for h in hostiles)


def reused_by(before_u: Any, now: Any) -> bool:
    """True when a remembered unit id now names a unit of another type (the id was recycled)."""
    return now is not None and _get(now, "unit_type") != _get(before_u, "unit_type")


def _is_military(u: Any) -> bool:
    mil = _get(u, "military")
    if mil is not None:
        return bool(mil)
    return (_get(u, "combat_strength", 0) or 0) > 0 or (
        _get(u, "ranged_strength", 0) or 0
    ) > 0


def unexplained_losses(
    before: Mapping[int, Any],
    after: Mapping[int, Any],
    merged: Iterable[Any],
) -> list[tuple[str, int, int, int]]:
    """Military types whose count fell with no merge or upgrade to explain it.

    Returns (unit_type, before_count, after_count, unexplained) per type. ``merged``
    holds the vanished units already matched to a survivor by merged_survivor.
    A vanished unit is explained by a new military unit of another type on its tile
    (an upgrade, or a recycled id on the same tile); each such unit explains one loss.
    """
    before_n = Counter(_get(u, "unit_type") for u in before.values() if _is_military(u))
    after_n = Counter(_get(u, "unit_type") for u in after.values() if _is_military(u))
    merged_ids = {id(u) for u in merged}
    explained: Counter = Counter(_get(u, "unit_type") for u in merged)
    fresh = [
        n
        for uid, n in after.items()
        if _is_military(n) and (uid not in before or reused_by(before[uid], n))
    ]
    claimed: set[int] = set()
    for uid, g in before.items():
        if not _is_military(g) or id(g) in merged_ids:
            continue
        now = after.get(uid)
        if now is not None and not reused_by(g, now):
            continue
        for n in fresh:
            if id(n) in claimed or _get(n, "unit_type") == _get(g, "unit_type"):
                continue
            if _pos(n) == _pos(g):
                claimed.add(id(n))
                explained[_get(g, "unit_type")] += 1
                break
    out = []
    for t in sorted(set(before_n) | set(after_n)):
        lost = (before_n[t] - after_n[t]) - explained[t]
        if lost > 0:
            out.append((t, before_n[t], after_n[t], lost))
    return out
