"""Stacking guard: religious units share tiles with civilians and military, not with each other."""

from __future__ import annotations

import pytest

lupa = pytest.importorskip("lupa.lua51")

import civ_mcp.lua as lq  # noqa: E402

CIVILIAN = "FORMATION_CLASS_CIVILIAN"
LAND = "FORMATION_CLASS_LAND_COMBAT"

# Rows as in Base/Assets/Gameplay/Data/Units.xml
ROWS: dict[str, dict] = {
    "UNIT_BUILDER": {"FormationClass": CIVILIAN},
    "UNIT_TRADER": {"FormationClass": CIVILIAN},
    "UNIT_WARRIOR": {"FormationClass": LAND},
    "UNIT_MISSIONARY": {
        "FormationClass": CIVILIAN,
        "ReligiousStrength": 100,
        "SpreadCharges": 3,
    },
    "UNIT_APOSTLE": {
        "FormationClass": CIVILIAN,
        "ReligiousStrength": 110,
        "SpreadCharges": 3,
    },
    "UNIT_INQUISITOR": {
        "FormationClass": CIVILIAN,
        "ReligiousStrength": 75,
        "SpreadCharges": 3,
    },
    "UNIT_GURU": {
        "FormationClass": CIVILIAN,
        "ReligiousStrength": 90,
        "ReligiousHealCharges": 3,
    },
}


def _lua_value(v: object) -> str:
    return f'"{v}"' if isinstance(v, str) else str(v)


def _prelude(rows: dict[str, dict], mover: str, others: list[tuple[int, str]]) -> str:
    """Fake engine state: our mover on (5,4), `others` on the target (6,4), each (owner, type)."""
    names = list(rows)
    idx = {name: i for i, name in enumerate(names)}
    info_lua = ", ".join(
        "[{i}] = {{".format(i=i)
        + ", ".join(
            f"{k} = {_lua_value(v)}" for k, v in {"UnitType": n, **rows[n]}.items()
        )
        + "}"
        for i, n in enumerate(names)
    )
    target_lua = ", ".join(
        "{{GetOwner = function() return {o} end, GetType = function() return {t} end}}".format(
            o=owner, t=idx[name]
        )
        for owner, name in others
    )
    return f"""
Game = {{GetLocalPlayer = function() return 0 end}}
GameInfo = {{Units = {{{info_lua}}}}}
UnitOperationTypes = {{PARAM_X = "x", PARAM_Y = "y", PARAM_MODIFIERS = "m", MOVE_TO = "mv"}}
UnitOperationMoveModifiers = {{ATTACK = 1}}
Locale = {{Lookup = function(s) return s end}}
PlayerConfigurations = {{}}
local mover = {{
    GetOwner = function() return 0 end, GetType = function() return {idx[mover]} end,
    GetX = function() return 5 end, GetY = function() return 4 end,
    GetMovesRemaining = function() return 2 end,
}}
local tile = {{{target_lua}}}
local tileUnits = {{Units = function()
    local i = 0
    return function() i = i + 1 return tile[i] end
end}}
UnitManager = {{
    GetUnit = function() return mover end,
    CanStartOperation = function() return true end,
    GetMoveToPath = function(_, idx) return PATHS[idx] end,
    RequestOperation = function(_, op) REQ[#REQ + 1] = op end,
}}
Map = {{
    GetUnitsAt = function(x, y) if x == 6 and y == 4 then return tileUnits end return nil end,
    GetPlot = function(x, y) return {{GetIndex = function() return y * 100 + x end}} end,
    GetPlotByIndex = function(i)
        return {{GetX = function() return i % 100 end, GetY = function() return math.floor(i / 100) end}}
    end,
}}
"""


def _run(
    rows: dict[str, dict], mover: str, others: list[tuple[int, str]]
) -> tuple[list[str], list[str]]:
    lua = lupa.LuaRuntime(unpack_returned_tuples=True)
    lines: list[str] = []
    lua.globals().print = lambda *v: lines.append("\t".join(str(x) for x in v))
    lua.execute("REQ = {}")
    lua.execute("PATHS = {[406] = {406}}")
    lua.execute(_prelude(rows, mover, others))
    lua.execute(lq.build_move_unit(1, 6, 4))
    req = lua.globals().REQ
    return lines, [req[i] for i in range(1, len(req) + 1)]


def _assert_allowed(
    mover: str, others: list[tuple[int, str]], rows: dict[str, dict] = ROWS
) -> None:
    lines, requests = _run(rows, mover, others)
    assert requests == ["mv"], lines
    assert "OK:MOVING_TO|6,4|from:5,4" in lines


def _assert_blocked(
    mover: str,
    others: list[tuple[int, str]],
    blocker: str,
    rows: dict[str, dict] = ROWS,
) -> None:
    lines, requests = _run(rows, mover, others)
    assert requests == [], lines
    assert (
        f"ERR:STACKING_CONFLICT|Friendly {blocker} already on (6,4). Cannot stack same formation class."
        in lines
    )


@pytest.mark.parametrize(
    "mover", ["UNIT_MISSIONARY", "UNIT_APOSTLE", "UNIT_INQUISITOR", "UNIT_GURU"]
)
def test_religious_unit_shares_a_tile_with_a_friendly_builder(mover: str) -> None:
    _assert_allowed(mover, [(0, "UNIT_BUILDER")])


@pytest.mark.parametrize("mover", ["UNIT_BUILDER", "UNIT_TRADER"])
@pytest.mark.parametrize("blocker", ["UNIT_MISSIONARY", "UNIT_APOSTLE", "UNIT_GURU"])
def test_non_religious_civilian_shares_a_tile_with_a_friendly_religious_unit(
    mover: str, blocker: str
) -> None:
    _assert_allowed(mover, [(0, blocker)])


def test_military_unit_shares_a_tile_with_a_friendly_missionary() -> None:
    _assert_allowed("UNIT_WARRIOR", [(0, "UNIT_MISSIONARY")])


@pytest.mark.parametrize(
    ("mover", "blocker"),
    [
        ("UNIT_MISSIONARY", "UNIT_MISSIONARY"),
        ("UNIT_APOSTLE", "UNIT_MISSIONARY"),
        ("UNIT_MISSIONARY", "UNIT_GURU"),
        ("UNIT_INQUISITOR", "UNIT_APOSTLE"),
    ],
)
def test_religious_unit_is_blocked_by_a_friendly_religious_unit(
    mover: str, blocker: str
) -> None:
    _assert_blocked(mover, [(0, blocker)], blocker)


def test_religious_unit_is_blocked_by_a_religious_unit_when_a_civilian_also_stands_there() -> (
    None
):
    _assert_blocked(
        "UNIT_MISSIONARY",
        [(0, "UNIT_BUILDER"), (0, "UNIT_MISSIONARY")],
        "UNIT_MISSIONARY",
    )


def test_builder_still_blocked_by_a_friendly_builder() -> None:
    _assert_blocked("UNIT_BUILDER", [(0, "UNIT_BUILDER")], "UNIT_BUILDER")


def test_warrior_still_blocked_by_a_friendly_warrior() -> None:
    _assert_blocked("UNIT_WARRIOR", [(0, "UNIT_WARRIOR")], "UNIT_WARRIOR")


def test_enemy_religious_unit_does_not_trigger_the_stacking_guard() -> None:
    # Hostile target: the move takes the capture path, not the stacking refusal
    lines, requests = _run(ROWS, "UNIT_BUILDER", [(63, "UNIT_MISSIONARY")])
    assert requests == ["mv"]
    assert any(l.startswith("OK:CAPTURE_MOVE|6,4") for l in lines)


def test_guru_is_religious_by_name_even_without_religious_columns() -> None:
    rows = {**ROWS, "UNIT_GURU": {"FormationClass": CIVILIAN}}
    _assert_blocked("UNIT_MISSIONARY", [(0, "UNIT_GURU")], "UNIT_GURU", rows)
    _assert_allowed("UNIT_GURU", [(0, "UNIT_BUILDER")], rows)


@pytest.mark.parametrize(
    "column", ["SpreadCharges", "ReligiousHealCharges", "ReligiousStrength"]
)
def test_any_one_religious_column_marks_a_unit_religious(column: str) -> None:
    rows = {**ROWS, "UNIT_TEST_RELIGIOUS": {"FormationClass": CIVILIAN, column: 2}}
    _assert_allowed("UNIT_TEST_RELIGIOUS", [(0, "UNIT_BUILDER")], rows)
    _assert_allowed("UNIT_BUILDER", [(0, "UNIT_TEST_RELIGIOUS")], rows)
    _assert_blocked(
        "UNIT_TEST_RELIGIOUS", [(0, "UNIT_MISSIONARY")], "UNIT_MISSIONARY", rows
    )
