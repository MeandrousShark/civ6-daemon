import re

import pytest

from civ_mcp.lua.cities import build_purchase_item


@pytest.mark.parametrize("confirm", [False, True])
@pytest.mark.parametrize("yield_type", ["YIELD_GOLD", "YIELD_FAITH"])
@pytest.mark.parametrize(
    ("item_type", "item_name"),
    [
        ("UNIT", "UNIT_TRADER"),
        ("BUILDING", "BUILDING_MONUMENT"),
        ("DISTRICT", "DISTRICT_CAMPUS"),
    ],
)
def test_purchase_messages_never_contain_a_percent_sign(
    item_type: str, item_name: str, yield_type: str, confirm: bool
) -> None:
    lua = build_purchase_item(65536, item_type, item_name, yield_type, confirm=confirm)
    assert [t for t in re.findall(r'"[^"\n]*"', lua) if "%" in t] == []
