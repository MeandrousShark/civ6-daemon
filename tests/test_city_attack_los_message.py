from civ_mcp.lua.cities import build_city_attack


def test_no_los_message_has_the_target_coordinates() -> None:
    lua = build_city_attack(65536, 11, 21)
    assert "{target_x}" not in lua
    assert "{target_y}" not in lua
    assert 'Line of sight to (" .. 11 .. "," .. 21 .. ")' in lua
