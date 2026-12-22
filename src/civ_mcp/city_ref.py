"""Resolve a city given by id or by name, for every tool that takes city_id."""

from __future__ import annotations

import re

_INT_RE = re.compile(r"^\s*-?\d+\s*$")
OUR_CITIES = "Our cities"


def as_city_id(ref: int | str | None) -> int | None:
    """The id when ``ref`` is already an id (int or digit string), else None."""
    if isinstance(ref, bool):
        return None
    if isinstance(ref, int):
        return ref
    if isinstance(ref, str) and _INT_RE.match(ref):
        return int(ref)
    return None


def _listing(
    cities: list[tuple[int, str]],
    matches: set[int] = frozenset(),
    label: str = OUR_CITIES,
) -> str:
    """All cities under ``label`` with ids; ``matches`` are marked with *."""
    if not cities:
        return "We have no cities." if label == OUR_CITIES else f"{label}: none."
    out = ", ".join(
        f"{name} (id {cid}){' *' if cid in matches else ''}" for cid, name in cities
    )
    return label + (" (* = matches)" if matches else "") + ": " + out


def resolve_city_ref(
    ref: str, cities: list[tuple[int, str]], label: str = OUR_CITIES
) -> int:
    """City id for a name: case-insensitive exact match first, then a unique prefix.

    ``cities`` is a list of (city_id, name). Raises ValueError listing the
    cities when the name is unknown or the prefix matches more than one.
    """
    key = str(ref).strip().casefold()
    if not key:
        raise ValueError(f"empty city name. {_listing(cities, label=label)}")
    exact = [cid for cid, name in cities if name.strip().casefold() == key]
    if len(exact) == 1:
        return exact[0]
    if len(exact) > 1:
        raise ValueError(
            f"city name {ref!r} matches several cities; use the id. "
            + _listing(cities, set(exact), label)
        )
    pref = [
        (cid, name) for cid, name in cities if name.strip().casefold().startswith(key)
    ]
    if len(pref) == 1:
        return pref[0][0]
    if len(pref) > 1:
        raise ValueError(
            f"city name {ref!r} is ambiguous; use more letters or the id. "
            + _listing(cities, {c for c, _ in pref}, label)
        )
    raise ValueError(f"no city named {ref!r}. {_listing(cities, label=label)}")


def resolve_city_in(ref: int | str, cities: list[tuple[int, str]], label: str) -> int:
    """City id for ``ref`` among ``cities`` (id, name) listed under ``label``.

    A numeric id must be one of the listed ids, so a number that belongs to
    another owner or to no city is refused instead of used as an index.
    """
    cid = as_city_id(ref)
    if cid is None:
        return resolve_city_ref(str(ref), cities, label)
    if any(listed == cid for listed, _ in cities):
        return cid
    raise ValueError(
        f"no city with id {cid} in {label}. " + _listing(cities, label=label)
    )
