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

import math
from dataclasses import dataclass
from pathlib import Path

import yaml
from pydantic import BaseModel, Field, field_validator, model_validator

from .evidence import Grade
from .naics import naics_for_hs6
from .provenance import TraceResult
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
    def _goods_need_hs6(self) -> BasketItem:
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

    @field_validator("market")
    @classmethod
    def _normalize_market(cls, v: str) -> str:
        code = v.strip().upper()
        if not (len(code) == 3 and code.isalpha()):
            raise ValueError(f"market must be a 3-letter ISO3 code, got {v!r}")
        return code

    @model_validator(mode="after")
    def _unique_item_codes(self) -> Basket:
        seen: set[str] = set()
        for item in self.items:
            if item.item_code in seen:
                raise ValueError(f"duplicate item_code in basket: {item.item_code!r}")
            seen.add(item.item_code)
        return self


def load_basket(path: Path) -> Basket:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"expected a YAML mapping in {path}, got {type(data).__name__}")
    return Basket(**data)


def weights(basket: Basket, means: dict[str, float]) -> dict[str, float]:
    """item_code -> share of total GOODS spending.

    Only goods items count, and only items present in `means` count: an item
    with no observed mean expenditure is dropped rather than zeroed, so its
    absence does not distort the shares of the items that remain.

    Raises ValueError if any observed goods expenditure is negative/non-finite
    or if the goods total across those items is non-positive.
    """
    observed: list[tuple[str, float]] = []
    for item in basket.items:
        if not item.is_goods or item.item_code not in means:
            continue
        val = float(means[item.item_code])
        if not math.isfinite(val) or val < 0.0:
            raise ValueError(
                f"invalid mean expenditure for {item.item_code!r}: {val!r}"
            )
        observed.append((item.item_code, val))

    goods_total = sum(v for _, v in observed)
    if goods_total <= 0.0:
        raise ValueError("goods total is zero; cannot compute basket weights")
    return {code: val / goods_total for code, val in observed}


@dataclass
class BasketResult:
    """Weighted provenance for a whole basket of consumer spending.

    `origins` and `unresolved` are shares of total GOODS value, so they sum
    to one. The budget-level figures scale that by how much of household
    spending the goods actually represent.

    Exact Koopman-Wang-Wei (2014) four-way goods-spending identity:
        domestic_supply + returned_domestic_value_added
        + foreign_share_of_goods + unresolved == 1.0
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
    domestic_supply: float = 0.0
    """Weight credited to home production because penetration measured it.

    Zero when no penetration table was supplied, in which case every good is
    treated as entirely imported and the foreign figures are upper bounds.
    """
    unmeasured_weight: float = 0.0
    """Goods weight whose industry has no penetration measure, mostly
    agriculture, which the Census AIES frame does not cover. That weight keeps
    the upper-bound treatment, so it is stated rather than buried."""

    @property
    def resolved(self) -> float:
        return sum(self.origins.values())

    @property
    def domestic_total(self) -> float:
        """Total market value added: direct domestic production plus RDV."""
        return self.origins.get(self.market, 0.0)

    @property
    def returned_domestic_value_added(self) -> float:
        """Domestic value exported as intermediates and re-imported in goods (RDV).

        In Koopman, Wang and Wei (2014) accounting, this is domestic value
        added returned home embedded in foreign imports:
            RDV = origins[market] - domestic_supply
        """
        return max(0.0, self.domestic_total - self.domestic_supply)

    def check_conservation(self, tol: float = 1e-6) -> None:
        if isinstance(tol, bool) or not (math.isfinite(tol) and tol >= 0.0):
            raise ValueError(f"tol must be finite and >= 0, got {tol!r}")
        if not math.isfinite(self.unresolved) or self.unresolved < -tol:
            raise AssertionError(f"invalid unresolved weight: {self.unresolved!r}")
        if not math.isfinite(self.domestic_supply) or self.domestic_supply < -tol:
            raise AssertionError(f"invalid domestic_supply: {self.domestic_supply!r}")
        if not math.isfinite(self.foreign_share_of_goods) or self.foreign_share_of_goods < -tol:
            raise AssertionError(
                f"invalid foreign_share_of_goods: {self.foreign_share_of_goods!r}"
            )
        for iso, w in self.origins.items():
            if not math.isfinite(w) or w < -tol:
                raise AssertionError(f"invalid origin weight for {iso}: {w!r}")
        if self.domestic_supply > self.domestic_total + tol:
            raise AssertionError(
                f"domestic_supply ({self.domestic_supply:.9f}) exceeds "
                f"origins[{self.market!r}] ({self.domestic_total:.9f})"
            )
        market_norm = self.market.strip().upper()
        expected_foreign = sum(
            v for k, v in self.origins.items() if k.strip().upper() != market_norm
        )
        if abs(self.foreign_share_of_goods - expected_foreign) > tol:
            raise AssertionError(
                f"foreign_share_of_goods ({self.foreign_share_of_goods:.9f}) != "
                f"non-market origin sum ({expected_foreign:.9f})"
            )
        total = self.resolved + self.unresolved
        if not math.isfinite(total) or abs(total - 1.0) > tol:
            raise AssertionError(
                f"value not conserved: resolved {self.resolved:.9f} + "
                f"unresolved {self.unresolved:.9f} = {total:.9f}"
            )
        four_way = (
            self.domestic_supply
            + self.returned_domestic_value_added
            + self.foreign_share_of_goods
            + self.unresolved
        )
        if not math.isfinite(four_way) or abs(four_way - 1.0) > tol:
            raise AssertionError(
                f"four-way value decomposition not conserved: {four_way:.9f}"
            )


def aggregate(
    basket: Basket,
    means: dict[str, float],
    tracer,
    recipes_by_hs6: dict[str, Recipe],
    penetration=None,
) -> BasketResult:
    """Trace every weighted goods item and pool the results.

    Each goods item is traced with its curated recipe when one exists, else
    with a bare recipe whose only content is the hs6 code: the walk then does
    a trade hop on that code and absorbs, which is the honest default when no
    bill of materials is known. An item whose trace fails for any reason
    contributes its entire weight to `unresolved` rather than disappearing.

    When `penetration` is given (a PenetrationTable), each good is split before
    it is traced: the share of American consumption of that industry's output
    that is actually imported goes through the walk, and the remainder is
    credited to the market itself as domestic production. Without that split
    the walk assumes every good is entirely imported, which is right for a
    single-product import trace and badly wrong as a consumption measure.

    A good whose industry has no penetration measure keeps the old treatment,
    entirely traced, and its weight is reported in `unmeasured_weight` so the
    residual upper bound stays visible.
    """
    if "TOTALEXP" not in means:
        raise ValueError("means must include 'TOTALEXP' to compute budget shares")
    total_exp = float(means["TOTALEXP"])
    if not (math.isfinite(total_exp) and total_exp > 0.0):
        raise ValueError(f"TOTALEXP must be finite and positive, got {total_exp!r}")

    w = weights(basket, means)
    items_by_code = {i.item_code: i for i in basket.items}

    origins: dict[str, float] = {}
    unresolved = 0.0
    per_item: dict[str, TraceResult] = {}
    weighted_spend = 0.0

    domestic_supply = 0.0
    unmeasured_weight = 0.0

    for code, weight in w.items():
        item = items_by_code[code]
        weighted_spend += means[code]

        # Split the good into an imported part and a made-at-home part BEFORE
        # anything is traced. The walk only ever sees the imported part.
        traced_weight = weight
        if penetration is not None:
            naics = naics_for_hs6(item.hs6)
            measure = penetration.for_naics(naics) if naics else None
            if measure is None:
                # No measure is not the same as no imports. Keep the whole
                # weight on the traced path and report it as unmeasured.
                unmeasured_weight += weight
            else:
                if (
                    isinstance(measure.value, bool)
                    or not (math.isfinite(measure.value) and 0.0 <= measure.value <= 1.0)
                ):
                    raise ValueError(
                        f"invalid penetration value {measure.value!r} for {item.item_code}"
                    )
                traced_weight = weight * measure.value
                home = weight - traced_weight
                if home > 0.0:
                    origins[basket.market] = origins.get(basket.market, 0.0) + home
                    domestic_supply += home

        if traced_weight <= 0.0:
            continue

        if item.hs6 in recipes_by_hs6:
            recipe = recipes_by_hs6[item.hs6]
        else:
            recipe = Recipe(
                slug=item.item_code,
                name=item.label,
                hs6=item.hs6,
                components=[],
            )
        try:
            result = tracer.trace(recipe, market=basket.market)
        except Exception:
            unresolved += traced_weight
            continue
        per_item[code] = result
        for iso3, share in result.origins.items():
            key = iso3.strip().upper()
            origins[key] = origins.get(key, 0.0) + traced_weight * share
        unresolved += traced_weight * result.unresolved

    goods_share_of_total = weighted_spend / total_exp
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
        domestic_supply=domestic_supply,
        unmeasured_weight=unmeasured_weight,
    )


def one_hop(
    basket: Basket,
    means: dict[str, float],
    provider,
    year: int,
    penetration=None,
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

    Pass the same `penetration` table used for `aggregate`. Without it the two
    series are not comparable: the recursive result would carry a measured
    domestic share while this one still assumed every good was imported, and
    the gap between the bars would be mostly penetration rather than the
    entrepot effect the comparison exists to show.
    """
    w = weights(basket, means)
    hs6_by_code = {i.item_code: i.hs6 for i in basket.items}

    shipped_from: dict[str, float] = {}
    for code, weight in w.items():
        hs6 = hs6_by_code[code]
        if hs6 is None:
            continue
        if penetration is not None:
            naics = naics_for_hs6(hs6)
            measure = penetration.for_naics(naics) if naics else None
            # An industry with no measure keeps its full weight here, exactly
            # as aggregate does, so the two series stay on the same footing.
            if measure is not None:
                if (
                    isinstance(measure.value, bool)
                    or not (math.isfinite(measure.value) and 0.0 <= measure.value <= 1.0)
                ):
                    raise ValueError(
                        f"invalid penetration value {measure.value!r} for {code}"
                    )
                weight = weight * measure.value
                if weight <= 0.0:
                    continue
        try:
            shares = provider.import_shares(basket.market, hs6, year)
        except Exception:
            continue
        covered = 0.0
        validated: list[tuple[str, float]] = []
        for share in shares:
            if not (math.isfinite(share.share) and share.share >= 0.0):
                raise ValueError(
                    f"invalid import share {share.share!r} for {basket.market}/{hs6}"
                )
            partner = (share.partner_iso3 or "").strip().upper()
            if not partner:
                raise ValueError(f"blank partner_iso3 for {basket.market}/{hs6}")
            covered += share.share
            if share.share > 0.0:
                validated.append((partner, share.share))
        if covered > 1.0 + 1e-6:
            raise ValueError(
                f"import shares for {basket.market}/{hs6} sum to {covered:.6f} > 1.0"
            )
        for partner, sh in validated:
            shipped_from[partner] = shipped_from.get(partner, 0.0) + weight * sh
    return shipped_from
