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

from pathlib import Path

import yaml
from pydantic import BaseModel, Field, field_validator, model_validator

from .evidence import Grade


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
