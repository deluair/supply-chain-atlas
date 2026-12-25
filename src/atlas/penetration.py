"""Import penetration per NAICS industry.

The basket walk assumes every good is entirely imported, which makes its
foreign share an upper bound. Import penetration is the missing factor: the
share of American consumption of an industry's output that actually comes
from abroad.

    apparent domestic consumption = shipments + imports - exports
    penetration                   = imports / apparent domestic consumption

Both numbers must come from the SAME NAICS level. Census trade has no data
for some six digit codes (336112) and AIES reports zero or no shipments for
some shorter levels (33611). So walk UP the hierarchy, dropping one digit at
a time from 6 down to 3, and use the FIRST level where BOTH are available.
Mixing six digit shipments with four digit trade would be meaningless.

When no level from 6 down to 3 has both numbers the answer is None. None
means UNKNOWN. The caller must not substitute a default: an industry we
cannot measure is not an industry with zero imports, nor one with average
imports. A missing measurement stays missing so the gap remains visible in
the report, exactly as `unresolved` weight does in a trace.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from atlas.evidence import Grade
from atlas.sources.census import CensusProvider


@dataclass(frozen=True)
class Penetration:
    """Import penetration for one NAICS code at one year."""

    value: float  # clamped into [0.0, 1.0]
    raw: float  # before clamping
    naics: str  # the NAICS level actually used
    grade: Grade  # MEASURED at level 6, DERIVED at a shorter level


class PenetrationTable:
    """Import penetration lookups over a CensusProvider, cached per NAICS."""

    def __init__(self, provider: CensusProvider, year: int = 2023) -> None:
        self._provider = provider
        self._year = year
        # Loaded ONCE here and reused by every lookup. The AIES payload holds
        # all NAICS levels, so no per-code request is ever needed for it.
        self._shipments = provider.shipments(year)
        self._cache: dict[str, Penetration | None] = {}

    def for_naics(self, naics: str) -> Penetration | None:
        """Penetration for one NAICS code, or None when unmeasurable."""
        code = _digits_only(naics)
        if code in self._cache:
            return self._cache[code]

        result = self._resolve(code)
        self._cache[code] = result
        return result

    def _resolve(self, code: str) -> Penetration | None:
        """First level from 6 digits down to 3 where BOTH numbers exist."""
        level = min(len(code), 6)
        while level >= 3:
            candidate = code[:level]
            shipments = self._shipments.get(candidate)
            # Check shipments BEFORE hitting the trade API so AIES-uncovered
            # sectors (agriculture, mining) trigger zero wasted trade requests.
            if not shipments or not math.isfinite(shipments) or shipments <= 0.0:
                level -= 1
                continue
            imports, exports = self._provider.trade(candidate, self._year)
            if (
                isinstance(imports, bool)
                or isinstance(exports, bool)
                or not (math.isfinite(imports) and math.isfinite(exports))
                or imports < 0.0
                or exports < 0.0
            ):
                raise ValueError(
                    f"invalid trade inputs for NAICS {candidate}: "
                    f"imports={imports!r}, exports={exports!r}"
                )
            if imports > 0.0 or exports > 0.0:
                return self._compute(candidate, shipments, imports, exports)
            level -= 1
        return None

    def _compute(
        self, naics: str, shipments: float, imports: float, exports: float
    ) -> Penetration:
        if (
            not (math.isfinite(shipments) and math.isfinite(imports) and math.isfinite(exports))
            or shipments <= 0.0
            or imports < 0.0
            or exports < 0.0
        ):
            raise ValueError(
                f"invalid penetration inputs for NAICS {naics}: "
                f"shipments={shipments}, imports={imports}, exports={exports}"
            )
        apparent = shipments + imports - exports
        if imports <= 0.0:
            raw = 0.0
        elif apparent > 0.0:
            raw = imports / apparent
        else:
            raw = float("inf")
        # A penetration ratio can exceed 1.0. It happens when domestic
        # shipments are small next to re-exports, which shrinks apparent
        # domestic consumption below imports: NAICS 339930 (dolls, toys and
        # games) computes to 1.066 this way. Imports cannot exceed American
        # consumption of domestically consumed output; the excess reflects
        # goods imported and shipped straight back out. Report the clamped
        # share but KEEP the raw number, so the report can say the industry
        # is effectively fully imported rather than pretending it sits at
        # exactly 1.0.
        value = min(max(raw, 0.0), 1.0)
        grade = Grade.MEASURED if len(naics) == 6 else Grade.DERIVED
        return Penetration(value=value, raw=raw, naics=naics, grade=grade)


def _digits_only(naics: str) -> str:
    """Digits only, so surrounding punctuation or space still resolves."""
    return "".join(ch for ch in (naics or "") if ch.isdigit())
