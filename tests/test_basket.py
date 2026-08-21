import pytest
from atlas.basket import Basket, BasketItem, weights
from atlas.evidence import Grade


def _basket():
    return Basket(year=2024, market="USA", items=[
        BasketItem(item_code="A", label="a", branch="X", is_goods=True,
                   hs6="090121", mapping_note="n", grade=Grade.ESTIMATED),
        BasketItem(item_code="B", label="b", branch="X", is_goods=True,
                   hs6="610910", mapping_note="n", grade=Grade.ESTIMATED),
        BasketItem(item_code="C", label="c", branch="X", is_goods=False,
                   hs6=None, mapping_note="service", grade=Grade.ESTIMATED),
    ])


def test_weights_sum_to_one_over_goods():
    w = weights(_basket(), {"A": 30.0, "B": 70.0, "C": 900.0})
    assert sum(w.values()) == pytest.approx(1.0)
    assert w["A"] == pytest.approx(0.30)
    assert w["B"] == pytest.approx(0.70)


def test_services_are_excluded_from_weights():
    w = weights(_basket(), {"A": 30.0, "B": 70.0, "C": 900.0})
    assert "C" not in w


def test_item_missing_from_means_is_dropped_not_zeroed():
    w = weights(_basket(), {"A": 30.0})
    assert w == {"A": pytest.approx(1.0)}


def test_goods_item_requires_an_hs6():
    with pytest.raises(ValueError):
        BasketItem(item_code="A", label="a", branch="X", is_goods=True,
                   hs6=None, mapping_note="n", grade=Grade.ESTIMATED)


def test_hs6_must_be_six_digits():
    with pytest.raises(ValueError):
        BasketItem(item_code="A", label="a", branch="X", is_goods=True,
                   hs6="09012", mapping_note="n", grade=Grade.ESTIMATED)


def test_zero_goods_total_raises():
    with pytest.raises(ValueError):
        weights(_basket(), {"C": 900.0})


def test_round_trip_yaml(tmp_path):
    from atlas.basket import load_basket
    import yaml
    b = _basket()
    p = tmp_path / "b.yaml"
    p.write_text(yaml.safe_dump(b.model_dump(mode="json")))
    got = load_basket(p)
    assert got.year == 2024
    assert len(got.items) == 3
    assert got.items[0].hs6 == "090121"
