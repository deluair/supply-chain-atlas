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


from atlas.basket import aggregate, BasketResult
from atlas.provenance import TraceResult, TraceNode
from atlas.recipe import Recipe


class _StubTracer:
    def __init__(self, table):
        self.table = table

    def trace(self, recipe, market="USA"):
        origins, unresolved = self.table[recipe.hs6]
        node = TraceNode(recipe.hs6, market, 1.0, "market", Grade.MEASURED)
        r = TraceResult(product=recipe.name, hs6=recipe.hs6, market=market,
                        year=2023, origins=dict(origins),
                        unresolved=unresolved, root=node)
        r.check_conservation()
        return r


_MEANS = {"A": 30.0, "B": 70.0, "C": 900.0, "TOTALEXP": 1000.0}


def test_aggregate_conserves_value():
    tracer = _StubTracer({"090121": ({"BRA": 0.6, "USA": 0.3}, 0.1),
                          "610910": ({"CHN": 0.5, "USA": 0.5}, 0.0)})
    res = aggregate(_basket(), _MEANS, tracer, {})
    res.check_conservation()
    assert res.unresolved == pytest.approx(0.03)


def test_aggregate_weights_by_spending():
    tracer = _StubTracer({"090121": ({"BRA": 1.0}, 0.0),
                          "610910": ({"CHN": 1.0}, 0.0)})
    res = aggregate(_basket(), _MEANS, tracer, {})
    assert res.origins["BRA"] == pytest.approx(0.30)
    assert res.origins["CHN"] == pytest.approx(0.70)


def test_failed_item_contributes_full_weight_to_unresolved():
    class _Failing(_StubTracer):
        def trace(self, recipe, market="USA"):
            if recipe.hs6 == "610910":
                raise RuntimeError("no data")
            return super().trace(recipe, market)
    tracer = _Failing({"090121": ({"BRA": 1.0}, 0.0)})
    res = aggregate(_basket(), _MEANS, tracer, {})
    res.check_conservation()
    assert res.unresolved == pytest.approx(0.70)
    assert res.origins["BRA"] == pytest.approx(0.30)


def test_budget_figure_is_derived_from_goods_figure():
    tracer = _StubTracer({"090121": ({"BRA": 1.0}, 0.0),
                          "610910": ({"USA": 1.0}, 0.0)})
    res = aggregate(_basket(), _MEANS, tracer, {})
    assert res.goods_share_of_total == pytest.approx(0.1)
    assert res.foreign_share_of_goods == pytest.approx(0.30)
    assert res.foreign_share_of_budget == pytest.approx(0.03)


def test_curated_recipe_is_preferred_over_a_bare_one():
    seen = {}

    class _Recording(_StubTracer):
        def trace(self, recipe, market="USA"):
            seen[recipe.hs6] = recipe.name
            return super().trace(recipe, market)

    curated = Recipe(slug="coffee", name="Roasted coffee", hs6="090121",
                     assembly_value_share=0.2)
    tracer = _Recording({"090121": ({"BRA": 1.0}, 0.0),
                         "610910": ({"CHN": 1.0}, 0.0)})
    aggregate(_basket(), _MEANS, tracer, {"090121": curated})
    assert seen["090121"] == "Roasted coffee"
    assert seen["610910"] == "b"


from atlas.basket import one_hop
from atlas.sources.base import ImportShare


class _StubProvider:
    def __init__(self, table):
        self.table = table

    def import_shares(self, reporter_iso3, hs6, year):
        return [ImportShare(0, iso, 0.0, sh) for iso, sh in self.table.get(hs6, [])]


def test_one_hop_uses_country_of_shipment_only():
    p = _StubProvider({"090121": [("CHE", 1.0)], "610910": [("CHN", 1.0)]})
    got = one_hop(_basket(), _MEANS, p, 2023)
    assert got["CHE"] == pytest.approx(0.30)
    assert got["CHN"] == pytest.approx(0.70)


def test_one_hop_item_with_no_reported_trade_is_not_redistributed():
    p = _StubProvider({"090121": [("CHE", 1.0)]})
    got = one_hop(_basket(), _MEANS, p, 2023)
    assert got["CHE"] == pytest.approx(0.30)
    assert sum(got.values()) == pytest.approx(0.30)


def test_one_hop_provider_error_is_treated_as_no_data():
    class _Boom(_StubProvider):
        def import_shares(self, reporter_iso3, hs6, year):
            if hs6 == "610910":
                raise RuntimeError("upstream down")
            return super().import_shares(reporter_iso3, hs6, year)
    p = _Boom({"090121": [("CHE", 1.0)]})
    got = one_hop(_basket(), _MEANS, p, 2023)
    assert got == {"CHE": pytest.approx(0.30)}


def test_one_hop_sums_partners_within_an_item():
    p = _StubProvider({"090121": [("CHE", 0.6), ("CAN", 0.4)],
                       "610910": [("CHN", 1.0)]})
    got = one_hop(_basket(), _MEANS, p, 2023)
    assert got["CHE"] == pytest.approx(0.18)
    assert got["CAN"] == pytest.approx(0.12)
    assert sum(got.values()) == pytest.approx(1.0)
