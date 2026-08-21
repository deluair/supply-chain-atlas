"""The consumption-basket layer.

A Basket is a list of US Consumer Expenditure Survey leaf items: the things
households actually buy. Each leaf is either a good, traceable to an HS6 code
and therefore to the trade layer, or a service, which is not traceable and is
excluded from weighting here.

Weights are each goods item's share of total GOODS spending, not of total
spending. Services are real expenditure but they have no bill of materials,
so letting them into the denominator would dilute every goods weight.

The mapping from a CE item to an HS6 is not measured; it is a judgement call
recorded in `mapping_note` and graded accordingly. Keep that distinction
visible.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import yaml
from pydantic import BaseModel, Field, field_validator, model_validator

from .evidence import Grade
from .recipe import Recipe


class BasketItem(BaseModel):
    """One CE leaf item and, if it is a good, the HS6 it maps to."""

    item_code: str = Field(description="CE item code, e.g. FOODHOME or 610310")
    label: str = Field(description="CE item text")
    branch: str = Field(description="the CE goods branch this item descends from")
    is_goods: bool
    hs6: str | None = Field(
        default=None,
        description="HS6 the item maps to; required when is_goods is True",
    )
    mapping_note: str = Field(description="why this hs6 represents this CE item")
    grade: Grade = Grade.ESTIMATED

    @field_validator("hs6")
    @classmethod
    def _hs6_shape(cls, v: str | None) -> str | None:
        if v is None:
            return None
        v = v.strip()
        if not (v.isdigit() and len(v) == 6):
            raise ValueError(f"hs6 must be 6 digits, got {v!r}")
        return v

    @model_validator(mode="after")
    def _goods_need_hs6(self) -> "BasketItem":
        if self.is_goods and self.hs6 is None:
            raise ValueError(
                f"goods item {self.item_code!r} requires an hs6 code"
            )
        return self


class Basket(BaseModel):
    """A year of consumer spending leaves for one market."""

    year: int
    market: str
    items: list[BasketItem] = Field(default_factory=list)
    sources: list[str] = Field(default_factory=list)


def load_basket(path: Path) -> Basket:
    data = yaml.safe_load(path.read_text())
    return Basket(**data)


def weights(basket: Basket, means: dict[str, float]) -> dict[str, float]:
    """item_code -> share of total GOODS spending.

    Only goods items count, and only items present in `means` count: an item
    with no observed mean expenditure is dropped rather than zeroed, so its
    absence does not distort the shares of the items that remain.

    Raises ValueError if the goods total across those items is zero.
    """
    goods_total = sum(
        means[i.item_code]
        for i in basket.items
        if i.is_goods and i.item_code in means
    )
    if goods_total == 0:
        raise ValueError("goods total is zero; cannot compute basket weights")
    return {
        i.item_code: means[i.item_code] / goods_total
        for i in basket.items
        if i.is_goods and i.item_code in means
    }


@dataclass
class BasketResult:
    """Weighted provenance for a whole basket of consumer spending.

    `origins` and `unresolved` are shares of total GOODS value, so they sum
    to one. The budget-level figures scale that by how much of household
    spending the goods actually represent.
    """

    year: int
    market: str
    origins: dict[str, float]
    """iso3 -> weighted share of goods value."""
    unresolved: float
    per_item: dict[str, TraceResult]
    goods_share_of_total: float
    foreign_share_of_goods: float
    foreign_share_of_budget: float

    def check_conservation(self, tol: float = 1e-6) -> None:
        total = sum(self.origins.values()) + self.unresolved
        if abs(total - 1.0) > tol:
            raise AssertionError(
                f"value not conserved: resolved {sum(self.origins.values()):.9f} + "
                f"unresolved {self.unresolved:.9f} = {total:.9f}"
            )


def aggregate(
    basket: Basket,
    means: dict[str, float],
    tracer,
    recipes_by_hs6: dict[str, Recipe],
) -> BasketResult:
    """Trace every weighted goods item and pool the results.

    Each goods item is traced with its curated recipe when one exists, else
    with a bare recipe whose only content is the hs6 code: the walk then does
    a trade hop on that code and absorbs, which is the honest default when no
    bill of materials is known. An item whose trace fails for any reason
    contributes its entire weight to `unresolved` rather than disappearing.
    """
    w = weights(basket, means)
    items_by_code = {i.item_code: i for i in basket.items}

    origins: dict[str, float] = {}
    unresolved = 0.0
    per_item: dict[str, TraceResult] = {}
    weighted_spend = 0.0

    for code, weight in w.items():
        item = items_by_code[code]
        if item.hs6 in recipes_by_hs6:
            recipe = recipes_by_hs6[item.hs6]
        else:
            recipe = Recipe(slug=item.item_code, name=item.label,
                             hs6=item.hs6, components=[])
        try:
            result = tracer.trace(recipe, market=basket.market)
        except Exception:
            unresolved += weight
            continue
        per_item[code] = result
        weighted_spend += means[code]
        for iso3, share in result.origins.items():
            origins[iso3] = origins.get(iso3, 0.0) + weight * share
        unresolved += weight * result.unresolved

    goods_share_of_total = weighted_spend / means["TOTALEXP"]
    foreign_share_of_goods = sum(
        v for k, v in origins.items() if k != basket.market
    )
    return BasketResult(
        year=basket.year,
        market=basket.market,
        origins=origins,
        unresolved=unresolved,
        per_item=per_item,
        goods_share_of_total=goods_share_of_total,
        foreign_share_of_goods=foreign_share_of_goods,
        foreign_share_of_budget=foreign_share_of_goods * goods_share_of_total,
    )


def one_hop(
    basket: Basket,
    means: dict[str, float],
    provider,
    year: int,
) -> dict[str, float]:
    """Spending-weighted country-of-shipment shares for the basket.

    This is the contrast to `aggregate`: the recursive walk says where value
    was CREATED, while one_hop reports only what customs data states directly,
    the country each good was SHIPPED from. The two numbers are different on
    purpose, and comparing them across a whole basket is the headline result.

    An item whose import_shares returns an empty list (or raises) contributes
    NOTHING. Its weight is not renormalised and not redistributed across the
    partners we do know: no data is not zero trade. Totals therefore may sum
    to less than 1.0, and that gap is the honest, intended result.
    """
    w = weights(basket, means)
    hs6_by_code = {i.item_code: i.hs6 for i in basket.items}

    shipped_from: dict[str, float] = {}
    for code, weight in w.items():
        hs6 = hs6_by_code[code]
        if hs6 is None:
            continue
        try:
            shares = provider.import_shares(basket.market, hs6, year)
        except Exception:
            continue
        for share in shares:
            shipped_from[share.partner_iso3] = (
                shipped_from.get(share.partner_iso3, 0.0) + weight * share.share
            )
    return shipped_from
