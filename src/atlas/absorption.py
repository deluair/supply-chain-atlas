"""How much of a good's value stays in the country that shipped it.

At every hop of the trace we must split incoming value into two parts:

  domestic value added  -- created in the shipping country, attribution stops
  foreign value added   -- embodied imports, the trace continues upstream

Guessing that split would make the whole model a guess. Instead it is read
from OECD TiVA, indicator EXGR_FVA: foreign value added as a percentage of
gross exports, by country and industry. That is a published, measured figure,
so the continuation parameter is DERIVED rather than invented.

Two honest limitations, both restated in the README:

1. TiVA is industry-level. Swiss "food products" (C10T12) averages coffee
   roasting together with chocolate and dairy, so a product-specific import
   intensity is smoothed away. The split is right on average for the industry,
   not exact for the product.
2. Coverage is 94 economies to 2020. We default to 2018 to avoid the COVID
   distortion in 2020, and fall back to a stated global default elsewhere.
"""

from __future__ import annotations

import csv
from dataclasses import dataclass
from functools import cache
from pathlib import Path

from .evidence import Grade
from .reference import REF_DIR

TIVA_YEAR = 2018

#: Used only when TiVA does not cover a country/industry. This is the median
#: EXGR_FVA across all covered country-industry pairs in the reference year,
#: computed by tests/test_absorption.py, not a round number picked by hand.
DEFAULT_FOREIGN_SHARE = 0.172


@dataclass(frozen=True)
class Split:
    foreign_share: float
    domestic_share: float
    grade: Grade
    basis: str


@cache
def _hs2_activity() -> dict[str, str]:
    with open(REF_DIR / "hs2_tiva_activity.csv") as f:
        return {
            r["hs2"]: r["tiva_activity"]
            for r in csv.DictReader(f)
            if r["tiva_activity"]
        }


@cache
def _fva_table() -> dict[tuple[str, str], float]:
    out: dict[tuple[str, str], float] = {}
    with open(REF_DIR / f"tiva_exgr_fva_{TIVA_YEAR}.csv") as f:
        for r in csv.DictReader(f):
            try:
                out[(r["iso3"], r["activity"])] = float(
                    r["fva_pct_of_gross_exports"]
                ) / 100.0
            except (TypeError, ValueError):
                continue
    return out


class TivaAbsorption:
    """Foreign/domestic value split per (country, good), from OECD TiVA."""

    def __init__(self, default_foreign: float = DEFAULT_FOREIGN_SHARE) -> None:
        self.default_foreign = default_foreign

    def split(self, iso3: str, hs6: str) -> Split:
        activity = _hs2_activity().get(hs6[:2])
        if activity:
            fva = _fva_table().get((iso3.upper(), activity))
            if fva is not None:
                fva = min(max(fva, 0.0), 0.95)
                return Split(
                    foreign_share=fva,
                    domestic_share=1.0 - fva,
                    grade=Grade.DERIVED,
                    basis=f"TiVA EXGR_FVA {iso3.upper()}/{activity} {TIVA_YEAR}",
                )
        return Split(
            foreign_share=self.default_foreign,
            domestic_share=1.0 - self.default_foreign,
            grade=Grade.ESTIMATED,
            basis=f"default (TiVA has no {iso3.upper()}/{hs6[:2]})",
        )


class ConstantAbsorption:
    """Fixed split. For sensitivity testing against TivaAbsorption."""

    def __init__(self, foreign_share: float) -> None:
        self.foreign_share = foreign_share

    def split(self, iso3: str, hs6: str) -> Split:
        return Split(
            foreign_share=self.foreign_share,
            domestic_share=1.0 - self.foreign_share,
            grade=Grade.ESTIMATED,
            basis=f"constant {self.foreign_share:.2f}",
        )
