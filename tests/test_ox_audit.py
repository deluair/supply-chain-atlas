from atlas.llm.ox import audit

def _proposal(component_hs6):
    return {"slug": "power-bank", "name": "Power bank", "hs6": "850760",
            "assembly_value_share": 0.6,
            "components": [{"hs6": component_hs6, "name": "cells",
                            "value_share": 0.4, "reasoning": "teardown"}]}

def test_component_equal_to_product_is_flagged():
    notes = audit(_proposal("850760"))
    assert any("same HS6 as the finished product" in n for n in notes)

def test_distinct_component_is_not_flagged_for_self_reference():
    notes = audit(_proposal("850650"))
    assert not any("same HS6 as the finished product" in n for n in notes)
