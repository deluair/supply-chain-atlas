"""How much of a good's value stays in the country that shipped it.

At every hop of the trace we must split incoming value into two parts:

  domestic value added  -- created in the shipping country, attribution stops
  foreign value added   -- embodied imports, the trace continues upstream

Guessing that split would make the whole model a guess. Instead it is read
from OECD TiVA, indicator EXGR_FVA: foreign value added as a percentage of
gross exports, by country and industry. That is a published, measured figure,
so the continuation parameter is DERIVED rather than invented.

HS-to-TiVA resolution uses longest-prefix matching: HS6/HS4 overrides in
`hs4_tiva_activity.csv` (aligned to UN ISIC Rev. 4) take precedence over
HS2 chapters in `hs2_tiva_activity.csv`. That keeps refined petroleum (HS 2710)
in `C19` rather than crude extraction (`B05_06`), and keeps computers,
smartphones, displays, and integrated circuits (HS 8471, 8517, 8524, 8542) in
`C26` rather than electrical equipment (`C27`) or industrial machinery (`C28`).

Two honest limitations, both restated in the README:

1. TiVA is industry-level. Swiss "food products" (C10T12) averages coffee
   roasting together with chocolate and dairy, so a product-specific import
   intensity is smoothed away. The split is right on average for the industry,
   not exact for the product.
2. Coverage is 76 economies (plus 18 regional aggregates in the raw extract) to
   2020. We default to 2018 to avoid the COVID distortion in 2020. For
   economies absent from TiVA, we fall back first to the 76-economy median for
   the matched TiVA merchandise activity, and only when the HS code has no
   mapped TiVA activity to the 76-economy merchandise-goods median
   `DEFAULT_FOREIGN_SHARE`.
"""

from __future__ import annotations

import csv
import math
import statistics
from dataclasses import dataclass
from functools import cache

from .evidence import Grade
from .reference import REF_DIR, m49_to_iso3

TIVA_YEAR = 2018

#: Upper clamp on foreign value added share. Even heavy entrepot / refining
#: industries retain positive domestic logistics and processing margins, and a
#: strict upper bound < 1 guarantees geometric value decay along every path.
MAX_FOREIGN_SHARE = 0.95

#: Used when TiVA covers neither the (country, activity) pair nor an activity
#: median (for instance, unmapped HS chapter 97 works of art). Equal to the
#: exact median EXGR_FVA across all 76 covered economies and 21 merchandise
#: goods TiVA activities in the reference year, excluding the 18 multi-country
#: regional aggregates and 48 services / macro-aggregate rows. Verified by
#: tests/test_absorption.py.
DEFAULT_FOREIGN_SHARE = 0.2755


@dataclass(frozen=True)
class Split:
    foreign_share: float
    domestic_share: float
    grade: Grade
    basis: str


@cache
def _hs2_activity() -> dict[str, str]:
    with open(REF_DIR / "hs2_tiva_activity.csv", encoding="utf-8") as f:
        return {
            r["hs2"].strip(): r["tiva_activity"].strip()
            for r in csv.DictReader(f)
            if r["tiva_activity"].strip()
        }


@cache
def _hs_prefix_overrides() -> dict[str, str]:
    path = REF_DIR / "hs4_tiva_activity.csv"
    if not path.exists():
        return {}
    with open(path, encoding="utf-8") as f:
        return {
            r["hs_prefix"].strip(): r["tiva_activity"].strip()
            for r in csv.DictReader(f)
            if r["hs_prefix"].strip() and r["tiva_activity"].strip()
        }


def tiva_activity_for_hs6(hs6: str) -> str | None:
    """Resolve an HS6 code to its OECD TiVA activity via longest-prefix match."""
    code = (hs6 or "").strip()
    overrides = _hs_prefix_overrides()
    for length in (6, 4):
        if len(code) >= length:
            hit = overrides.get(code[:length])
            if hit:
                return hit
    if len(code) >= 2:
        return _hs2_activity().get(code[:2])
    return None


@cache
def goods_activities() -> frozenset[str]:
    """Every TiVA activity mapped to at least one merchandise HS prefix."""
    return frozenset(_hs2_activity().values()) | frozenset(_hs_prefix_overrides().values())


@cache
def covered_economies() -> frozenset[str]:
    """Individual economies present in TiVA (excluding multi-country aggregates)."""
    valid_isos = set(m49_to_iso3().values())
    return frozenset(iso for iso, _ in _fva_table() if iso in valid_isos)


@cache
def _fva_table() -> dict[tuple[str, str], float]:
    out: dict[tuple[str, str], float] = {}
    with open(REF_DIR / f"tiva_exgr_fva_{TIVA_YEAR}.csv", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            try:
                val = float(r["fva_pct_of_gross_exports"]) / 100.0
            except (TypeError, ValueError):
                continue
            if math.isfinite(val):
                out[(r["iso3"].strip().upper(), r["activity"].strip())] = val
    return out


@cache
def _activity_medians() -> dict[str, float]:
    """Cross-economy median EXGR_FVA per TiVA activity over covered economies."""
    economies = covered_economies()
    grouped: dict[str, list[float]] = {}
    for (iso, act), fva in _fva_table().items():
        if iso in economies:
            grouped.setdefault(act, []).append(fva)
    return {
        act: min(max(statistics.median(vals), 0.0), MAX_FOREIGN_SHARE)
        for act, vals in grouped.items()
        if vals
    }


class TivaAbsorption:
    """Foreign/domestic value split per (country, good), from OECD TiVA."""

    def __init__(
        self,
        default_foreign: float | None = None,
        *,
        use_activity_median: bool = True,
    ) -> None:
        if default_foreign is not None:
            if not (math.isfinite(default_foreign) and 0.0 <= default_foreign <= MAX_FOREIGN_SHARE):
                raise ValueError(
                    f"default_foreign must be in [0.0, {MAX_FOREIGN_SHARE}], "
                    f"got {default_foreign!r}"
                )
        self._custom_default = default_foreign is not None
        self.default_foreign = (
            DEFAULT_FOREIGN_SHARE if default_foreign is None else default_foreign
        )
        self.use_activity_median = use_activity_median

    def split(self, iso3: str, hs6: str) -> Split:
        iso = (iso3 or "").strip().upper()
        code = (hs6 or "").strip()
        activity = tiva_activity_for_hs6(code)
        if activity:
            fva = _fva_table().get((iso, activity))
            if fva is not None:
                fva = min(max(fva, 0.0), MAX_FOREIGN_SHARE)
                return Split(
                    foreign_share=fva,
                    domestic_share=1.0 - fva,
                    grade=Grade.DERIVED,
                    basis=f"TiVA EXGR_FVA {iso}/{activity} {TIVA_YEAR}",
                )
            if self.use_activity_median and not self._custom_default:
                act_med = _activity_medians().get(activity)
                if act_med is not None:
                    return Split(
                        foreign_share=act_med,
                        domestic_share=1.0 - act_med,
                        grade=Grade.ESTIMATED,
                        basis=(
                            f"default {activity} median "
                            f"(TiVA has no {iso}/{activity}, {TIVA_YEAR})"
                        ),
                    )
        return Split(
            foreign_share=self.default_foreign,
            domestic_share=1.0 - self.default_foreign,
            grade=Grade.ESTIMATED,
            basis=f"default (TiVA has no {iso}/{code[:2]})",
        )


class ConstantAbsorption:
    """Fixed split. For sensitivity testing against TivaAbsorption."""

    def __init__(self, foreign_share: float) -> None:
        if not (math.isfinite(foreign_share) and 0.0 <= foreign_share <= 1.0):
            raise ValueError(
                f"foreign_share must be finite and in [0.0, 1.0], got {foreign_share!r}"
            )
        self.foreign_share = foreign_share

    def split(self, iso3: str, hs6: str) -> Split:
        return Split(
            foreign_share=self.foreign_share,
            domestic_share=1.0 - self.foreign_share,
            grade=Grade.ESTIMATED,
            basis=f"constant {self.foreign_share:.2f}",
        )
