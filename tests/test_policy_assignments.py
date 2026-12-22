"""set_policies accepts the comma form and a JSON object form."""

from __future__ import annotations

import pytest

import civ_mcp.lua as lq


@pytest.mark.parametrize(
    "text, expected",
    [
        (
            "0=POLICY_AGOGE,1=POLICY_URBAN_PLANNING",
            {0: "POLICY_AGOGE", 1: "POLICY_URBAN_PLANNING"},
        ),
        ('{"0": "POLICY_AGOGE"}', {0: "POLICY_AGOGE"}),
        ('{"0":"POLICY_AGOGE","2":"NONE"}', {0: "POLICY_AGOGE", 2: "NONE"}),
        ("  2=NONE , 3 = POLICY_DISCIPLINE  ", {2: "NONE", 3: "POLICY_DISCIPLINE"}),
        ('  {"1": " POLICY_GOD_KING "}  ', {1: "POLICY_GOD_KING"}),
        ("garbage, 1=POLICY_AGOGE", {1: "POLICY_AGOGE"}),
    ],
)
def test_accepted_forms(text, expected):
    assert lq.parse_policy_assignments(text) == expected


@pytest.mark.parametrize(
    "text, message",
    [
        ('{"0": "POLICY_AGOGE"', "not valid JSON"),
        ('["0", "POLICY_AGOGE"]', "must be an object"),
        ('{"first": "POLICY_AGOGE"}', "slot index must be an integer"),
        ('{"0": 5}', "must be a name like POLICY_AGOGE"),
        ("x=POLICY_AGOGE", "slot index must be an integer"),
    ],
)
def test_rejected_forms_name_the_problem(text, message):
    with pytest.raises(ValueError, match=message):
        lq.parse_policy_assignments(text)


def test_json_form_builds_the_same_lua_as_the_comma_form():
    from_json = lq.build_set_policies(
        lq.parse_policy_assignments('{"0": "POLICY_AGOGE"}')
    )
    from_comma = lq.build_set_policies(lq.parse_policy_assignments("0=POLICY_AGOGE"))
    assert from_json == from_comma
