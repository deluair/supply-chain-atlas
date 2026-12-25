import pytest

from atlas.llm.ox import _extract_json, _normalise, audit


def _proposal(component_hs6):
    return {
        "slug": "power-bank",
        "name": "Power bank",
        "hs6": "850760",
        "assembly_value_share": 0.6,
        "components": [
            {
                "hs6": component_hs6,
                "name": "cells",
                "value_share": 0.4,
                "reasoning": "teardown",
            }
        ],
    }


def test_component_equal_to_product_is_flagged():
    notes = audit(_proposal("850760"))
    assert any("same HS6 as the finished product" in n for n in notes)


def test_distinct_component_is_not_flagged_for_self_reference():
    notes = audit(_proposal("850650"))
    assert not any("same HS6 as the finished product" in n for n in notes)


def test_audit_flags_share_sum_and_bad_code_and_consumption_bec():
    prop = {
        "slug": "widget",
        "name": "Widget",
        "hs6": "851713",
        "assembly_value_share": 0.1,
        "components": [
            {"hs6": "12345", "name": "short code", "value_share": 0.2},
            {"hs6": "610910", "name": "t-shirt", "value_share": 0.2},
        ],
    }
    notes = audit(prop)
    assert any("shares sum to" in n for n in notes)
    assert any("not a 6-digit code" in n for n in notes)
    assert any("BEC classes this as consumption" in n for n in notes)


def test_extract_json_handles_fences_prose_and_braces_in_strings():
    raw = (
        'Here is the JSON:\n```json\n'
        '{"slug": "knife", "note": "alloy {Cr-Ni} steel"}\n'
        '```\nTrailing commentary.'
    )
    assert _extract_json(raw) == {"slug": "knife", "note": "alloy {Cr-Ni} steel"}

    unwrapped = 'Lead text {"slug": "cup", "formula": "{a} + {b}"} trailing text'
    assert _extract_json(unwrapped) == {"slug": "cup", "formula": "{a} + {b}"}


def test_normalise_handles_decimal_and_percent_string_shares():
    norm = _normalise(
        {
            "product": "Kitchen Knife",
            "hs_code": "821192",
            "components": [
                {"code": "722020", "component": "steel", "share": "0.35"},
                {"code": "392690", "component": "handle", "share": "25%"},
                {"code": "731815", "component": "rivets", "share": 10},
            ],
        }
    )
    assert norm["slug"] == "kitchen-knife"
    assert norm["hs6"] == "821192"
    shares = [c["value_share"] for c in norm["components"]]
    assert shares == pytest.approx([0.35, 0.25, 0.10])
    assert norm["assembly_value_share"] == pytest.approx(0.30)


def test_audit_flags_malformed_product_hs6():
    bad = _proposal("850650")
    bad["hs6"] = "8507"
    notes = audit(bad)
    assert any("product hs6" in n and "not a 6-digit code" in n for n in notes)
