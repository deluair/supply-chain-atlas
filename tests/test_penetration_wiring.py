"""The penetration split is what turns an upper bound into an estimate.

Without it the walk credits every dollar of a good to its import partners,
because the walk starts from the import record. These tests pin the split
itself, offline, with stub objects.
"""

import pytest

from atlas.basket import Basket, BasketItem, aggregate
from atlas.evidence import Grade
from atlas.penetration import Penetration
from atlas.provenance import TraceNode, TraceResult


def _basket():
    return Basket(year=2024, market="USA", items=[
        # 090121 is roasted coffee, chapter 09, mapped to food manufacturing.
        BasketItem(item_code="A", label="a", branch="X", is_goods=True,
                   hs6="090121", mapping_note="n", grade=Grade.ESTIMATED),
        # 999999 is deliberately unmapped, to exercise the unmeasured path.
        BasketItem(item_code="B", label="b", branch="X", is_goods=True,
                   hs6="999999", mapping_note="n", grade=Grade.ESTIMATED),
    ])


_MEANS = {"A": 50.0, "B": 50.0, "TOTALEXP": 200.0}


class _Tracer:
    def trace(self, recipe, market="USA"):
        node = TraceNode(recipe.hs6, market, 1.0, "market", Grade.MEASURED)
        r = TraceResult(product=recipe.name, hs6=recipe.hs6, market=market,
                        year=2023, origins={"CHN": 1.0}, unresolved=0.0,
                        root=node)
        r.check_conservation()
        return r


class _Table:
    """Half of the coffee industry's supply is imported; B has no measure."""

    def __init__(self, value=0.5):
        self.value = value

    def for_naics(self, naics):
        if naics is None:
            return None
        return Penetration(value=self.value, raw=self.value,
                           naics=naics, grade=Grade.MEASURED)


def test_without_penetration_everything_is_treated_as_imported():
    res = aggregate(_basket(), _MEANS, _Tracer(), {})
    assert res.origins["CHN"] == pytest.approx(1.0)
    assert res.domestic_supply == pytest.approx(0.0)


def test_penetration_credits_the_unimported_share_to_the_market():
    res = aggregate(_basket(), _MEANS, _Tracer(), {}, penetration=_Table(0.5))
    # A is 50% of goods weight and half of it is domestic.
    assert res.domestic_supply == pytest.approx(0.25)
    assert res.origins["USA"] == pytest.approx(0.25)
    assert res.origins["CHN"] == pytest.approx(0.75)


def test_split_still_conserves_value():
    aggregate(_basket(), _MEANS, _Tracer(), {},
              penetration=_Table(0.3)).check_conservation()


def test_unmeasured_industry_keeps_upper_bound_treatment_and_is_reported():
    res = aggregate(_basket(), _MEANS, _Tracer(), {}, penetration=_Table(0.5))
    # B (hs6 999999) has no NAICS, so its whole weight stays on the traced path.
    assert res.unmeasured_weight == pytest.approx(0.5)


def test_fully_domestic_industry_contributes_no_foreign_value():
    res = aggregate(_basket(), _MEANS, _Tracer(), {}, penetration=_Table(0.0))
    # A becomes entirely domestic; only unmeasured B reaches the walk.
    assert res.origins["USA"] == pytest.approx(0.5)
    assert res.origins["CHN"] == pytest.approx(0.5)
    res.check_conservation()


def test_goods_share_counts_domestic_goods_too():
    """A good made at home is still household goods spending."""
    res = aggregate(_basket(), _MEANS, _Tracer(), {}, penetration=_Table(0.0))
    assert res.goods_share_of_total == pytest.approx(0.5)


class _Provider:
    def import_shares(self, reporter_iso3, hs6, year):
        from atlas.sources.base import ImportShare
        return [ImportShare(0, "CHN", 0.0, 1.0)]


def test_one_hop_takes_the_same_penetration_split():
    """Otherwise the two series in the lead chart are not comparable."""
    from atlas.basket import one_hop
    plain = one_hop(_basket(), _MEANS, _Provider(), 2023)
    split = one_hop(_basket(), _MEANS, _Provider(), 2023, penetration=_Table(0.5))
    assert plain["CHN"] == pytest.approx(1.0)
    # A is halved by penetration; B has no measure so keeps its full weight.
    assert split["CHN"] == pytest.approx(0.75)
