import json
from pathlib import Path

from atlas.basket import load_basket
from atlas.reference import hs6_labels

REPO = Path(__file__).resolve().parents[1]
BASKET = REPO / "data" / "basket" / "us_household_2024.yaml"
LEAVES = REPO / "data" / "basket" / "leaves_2024.json"


def test_basket_loads():
    b = load_basket(BASKET)
    assert b.year == 2024
    assert b.market == "USA"
    assert len(b.items) > 200


def test_every_goods_item_has_a_resolvable_hs6():
    labels = hs6_labels()
    unknown = [i.item_code for i in load_basket(BASKET).items
               if i.is_goods and i.hs6 not in labels]
    assert unknown == []


def test_mapping_notes_are_substantive():
    for i in load_basket(BASKET).items:
        if i.is_goods:
            assert len(i.mapping_note) >= 25
            assert i.mapping_note.strip().lower() != i.label.strip().lower()


def test_every_item_has_a_dollar_figure():
    dollars = {r["item_code"] for r in json.loads(LEAVES.read_text())}
    missing = [i.item_code for i in load_basket(BASKET).items
               if i.item_code not in dollars]
    assert missing == []


def test_residual_items_are_present():
    codes = {i.item_code for i in load_basket(BASKET).items}
    for c in ("FOODHOME_RESIDUAL", "MENBOYS_RESIDUAL", "WMNSGRLS_RESIDUAL"):
        assert c in codes


def test_vehicle_lines_use_spark_ignition_codes():
    by = {i.item_code: i.hs6 for i in load_basket(BASKET).items}
    assert by["450110"] == "870323"
    assert by["460110"] == "870323"
    assert by["450210"] == "870324"
    assert by["460901"] == "870324"


def test_known_services_are_not_traced_as_goods():
    goods = {i.label.lower() for i in load_basket(BASKET).items if i.is_goods}
    for s in ("cable and satellite television services", "vet services"):
        assert s not in goods
