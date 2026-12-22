"""get_cities "Needs builder": each tile keeps its x,y through the CITYTILES parser."""

from civ_mcp.lua.cities import parse_cities_response
from civ_mcp.narrate import narrate_cities

CITY_LINE = (
    "0|Delhi|10,24|4|8.0|5.0|3.0|2.0|1.5|0.0|"
    "6.0|3|12|BUILDING_GRANARY|5|"
    "15|200/200|0/0|"
    "||DISTRICT_CITY_CENTER@10,24|"
    "100.0|100.0|5.0|0|3.5|20.0|36||Warrior"
)


def test_needs_builder_keeps_coordinates_together():
    cities, _ = parse_cities_response(
        [CITY_LINE, "CITYTILES|0|BANANAS@22,21;DEER@23,22;MAIZE@22,23|"]
    )
    assert cities[0].unimproved_resources == [
        "BANANAS@22,21",
        "DEER@23,22",
        "MAIZE@22,23",
    ]
    assert (
        "Needs builder: BANANAS (22,21), DEER (23,22), MAIZE (22,23) (unimproved)"
        in narrate_cities(cities)
    )


def test_pillaged_tiles_list_one_entry_per_improvement():
    cities, _ = parse_cities_response([CITY_LINE, "CITYTILES|0||MINE@6,11;FARM@7,12|"])
    assert cities[0].pillaged_improvements == ["MINE@6,11", "FARM@7,12"]
    assert cities[0].unimproved_resources == []
    assert "PILLAGED TILES: MINE, FARM (send builder to repair)" in narrate_cities(
        cities
    )
