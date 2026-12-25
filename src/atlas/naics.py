"""HS6 goods to US NAICS industry, for the import penetration layer.

Penetration is an industry statistic: the Census reports domestic shipments
by NAICS, not by HS heading. To ask how much of American consumption of a
good is made at home, each traded good has to be attached to the industry
that makes it.

The concordance is held at HS chapter and HS4 heading level rather than per
HS6 line, because that is the granularity at which the relationship is
actually stable, and because penetration itself frequently resolves at a
4 digit NAICS. Pretending to a 6 digit mapping would be false precision.

Matching is longest prefix: an HS4 entry beats the HS2 entry above it.

Agriculture, fishing and mining are mapped to their real NAICS sectors even
though the Census Annual Integrated Economic Survey does not cover them.
That is deliberate. The lookup returns the honest industry and the
penetration layer then reports it as unmeasurable, which is different from
pretending the good has no industry at all.
"""

from __future__ import annotations

import csv
from functools import cache
from pathlib import Path

REFERENCE = Path(__file__).resolve().parents[2] / "data" / "reference"


@cache
def _concordance() -> dict[str, str]:
    out: dict[str, str] = {}
    with open(REFERENCE / "hs_naics.csv", newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            prefix = row["hs_prefix"].strip()
            if prefix:
                out[prefix] = row["naics"].strip()
    return out


def naics_for_hs6(hs6: str) -> str | None:
    """The NAICS industry that makes this good, or None if unmapped.

    Longest prefix wins, so a 4 digit heading overrides its chapter.
    """
    table = _concordance()
    code = (hs6 or "").strip()
    for length in (6, 4, 2):
        if len(code) >= length:
            hit = table.get(code[:length])
            if hit:
                return hit
    return None
