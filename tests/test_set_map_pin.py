"""set_map_pin names the pin at a tile with the icon, and refuses to rename another name's pin unless overwrite is set."""

from __future__ import annotations

import pytest

lupa = pytest.importorskip("lupa.lua51")

import civ_mcp.lua as lq  # noqa: E402

FAKE = r"""
Game = {GetLocalPlayer = function() return 0 end}
ChatTargetTypes = {CHATTARGET_ALL = 1}
Network = {BroadcastPlayerInfo = function() BROADCASTS = BROADCASTS + 1 end}
Map = {GetPlot = function(x, y) if x < 0 or y < 0 or x > 99 or y > 99 then return nil end return {x = x, y = y} end}
LOG = {}
local function mkPin(x, y, name, icon)
    local pin = {name = name, icon = icon}
    pin.GetHexX = function() return x end
    pin.GetHexY = function() return y end
    pin.GetName = function() return pin.name end
    pin.GetIconName = function() return pin.icon end
    pin.SetName = function(_, n) pin.name = n; LOG[#LOG + 1] = "name:" .. n end
    pin.SetIconName = function(_, i) pin.icon = i; LOG[#LOG + 1] = "icon:" .. i end
    pin.SetVisibility = function(_, v) LOG[#LOG + 1] = "vis:" .. v end
    return pin
end
PINS = {}
for _, row in ipairs(EXISTING) do PINS[#PINS + 1] = mkPin(row[1], row[2], row[3], "ICON_MAP_PIN_STRENGTH") end
BROADCASTS = 0
PlayerConfigurations = {[0] = {
    GetMapPins = function() return PINS end,
    GetMapPin = function(_, x, y)
        for _, p in ipairs(PINS) do
            if p:GetHexX() == x and p:GetHexY() == y then return p end
        end
        local p = mkPin(x, y, "", "ICON_MAP_PIN_STRENGTH")
        PINS[#PINS + 1] = p
        return p
    end,
}}
"""


def _run(
    name: str,
    *,
    x: int = 3,
    y: int = 4,
    icon: str = "ICON_MAP_PIN_STRENGTH",
    overwrite: bool = False,
    existing: tuple[tuple[int, int, str], ...] = (),
    read_error: bool = False,
) -> tuple[list[str], list[str], int]:
    lua = lupa.LuaRuntime(unpack_returned_tuples=True)
    lines: list[str] = []
    g = lua.globals()
    g.print = lambda *v: lines.append("\t".join(str(v_) for v_ in v))
    rows = ", ".join(f'{{{ex}, {ey}, "{nm}"}}' for ex, ey, nm in existing)
    lua.execute(f"EXISTING = {{{rows}}}")
    lua.execute(FAKE)
    if read_error:
        lua.execute(
            "PlayerConfigurations[0].GetMapPins = function() error('tuner gone') end"
        )
    lua.execute(lq.build_set_map_pin(x, y, name, icon, overwrite))
    log = [lua.globals().LOG[i] for i in range(1, len(lua.globals().LOG) + 1)]
    return lines, log, lua.globals().BROADCASTS


def test_new_pin_is_named_with_the_icon_and_broadcast() -> None:
    lines, log, broadcasts = _run(
        "Settle: fresh water", icon="ICON_DISTRICT_CITY_CENTER"
    )
    assert "OK:PIN|3,4|Settle: fresh water" in lines
    assert log == [
        "name:Settle: fresh water",
        "icon:ICON_DISTRICT_CITY_CENTER",
        "vis:1",
    ]
    assert broadcasts == 1


def test_existing_pin_with_another_name_is_refused_without_overwrite() -> None:
    lines, log, broadcasts = _run("New", existing=((3, 4, "Old"),))
    assert (
        "ERR:PIN_EXISTS|A pin at (3,4) is already named Old. Pass overwrite=True to rename it to New."
    ) in lines
    assert log == []
    assert broadcasts == 0


def test_existing_pin_is_renamed_with_overwrite() -> None:
    lines, log, _ = _run("New", existing=((3, 4, "Old"),), overwrite=True)
    assert "OK:PIN|3,4|New" in lines
    assert "name:New" in log


def test_existing_pin_with_the_same_name_is_fine_without_overwrite() -> None:
    lines, log, _ = _run("Old", existing=((3, 4, "Old"),))
    assert "OK:PIN|3,4|Old" in lines
    assert not any(l.startswith("ERR:") for l in lines)


def test_a_pin_on_another_tile_does_not_block() -> None:
    lines, log, _ = _run("New", existing=((9, 9, "Old"),))
    assert "OK:PIN|3,4|New" in lines


def test_quotes_in_the_name_reach_the_pin_intact() -> None:
    lines, log, _ = _run('Attack "Tervanna"')
    assert 'OK:PIN|3,4|Attack "Tervanna"' in lines
    assert 'name:Attack "Tervanna"' in log


def test_an_icon_that_is_not_an_identifier_is_rejected_before_any_lua_runs() -> None:
    with pytest.raises(ValueError):
        lq.build_set_map_pin(3, 4, "x", 'ICON"; os.exit()', False)


def test_an_unnamed_pin_is_named_in_the_refusal() -> None:
    lines, log, _ = _run("New", existing=((3, 4, ""),))
    assert any(
        l.startswith("ERR:PIN_EXISTS|A pin at (3,4) is already named (no name).")
        for l in lines
    )
    assert log == []


def test_an_unreadable_pin_list_refuses_the_write_without_overwrite() -> None:
    lines, log, broadcasts = _run("New", existing=((3, 4, "Old"),), read_error=True)
    assert any(l.startswith("ERR:PIN_UNREADABLE|") for l in lines)
    assert log == []
    assert broadcasts == 0


def test_an_unreadable_pin_list_is_written_with_overwrite() -> None:
    lines, log, _ = _run(
        "New", existing=((3, 4, "Old"),), read_error=True, overwrite=True
    )
    assert "OK:PIN|3,4|New" in lines
    assert "name:New" in log


def test_a_tile_off_the_map_is_refused_even_with_overwrite() -> None:
    lines, log, broadcasts = _run("New", x=-1, y=4, overwrite=True)
    assert any(l.startswith("ERR:BAD_PLOT|(-1,4) is not on the map") for l in lines)
    assert log == []
    assert broadcasts == 0
