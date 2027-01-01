"""Great works as trade items: parsing, deal Lua, term keys and the listing."""

from __future__ import annotations

import pytest

import civ_mcp.lua as lq
from civ_mcp import narrate
from civ_mcp.lua.trade_deal import _lua_deal_item
from civ_mcp.server import _parse_trade_great_works


def test_numbers_parse_with_or_without_the_hash():
    assert _parse_trade_great_works("8, #10") == [
        {"type": "GREAT_WORK", "index": 8},
        {"type": "GREAT_WORK", "index": 10},
    ]
    assert _parse_trade_great_works("") == []


@pytest.mark.parametrize("bad", ["Odyssey", "-1", "4:2"])
def test_anything_but_a_number_is_refused(bad):
    with pytest.raises(ValueError, match="get_trade_options"):
        _parse_trade_great_works(bad)


def test_deal_item_sets_subtype_and_value():
    lua = _lua_deal_item("target", {"type": "GREAT_WORK", "index": 8})
    assert "AddItemOfType(DealItemTypes.GREATWORK, target)" in lua
    assert "SetSubType(Game.GetGreatWorkTypeFromIndex(8))" in lua
    assert "SetValueType(8)" in lua


def test_term_keys_name_the_work():
    keys = lq.term_keys(
        [{"type": "GOLD", "amount": 90}], [{"type": "GREAT_WORK", "index": 8}]
    )
    assert keys == ["THEM|GREAT_WORK|0|8|0", "US|GOLD|90||0"]


def test_options_list_works_with_their_numbers():
    opts = lq.parse_deal_options_response(
        [
            "CIV|4|Egypt",
            "GW|OURS|1|Silk Texts|RELIC|8",
            "GW|THEIRS|8|St. Mark|SCULPTURE|2",
        ]
    )
    assert opts.our_great_works == ["#1 Silk Texts (relic, tourism 8)"]
    text = narrate.narrate_deal_options(opts)
    assert "Their great works: #8 St. Mark (sculpture, tourism 2)" in text
