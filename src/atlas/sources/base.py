"""Interface for the measured trade layer.

Swapping in a BACI-parquet backend later means implementing this protocol; the
provenance walk does not care which one it gets.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class ImportShare:
    """One partner's share of a reporter's imports of one HS6 good."""

    partner_m49: int
    partner_iso3: str
    value_usd: float
    share: float
    """Fraction of the reporter's total imports of this good, from all partners."""


class TradeSharesProvider(Protocol):
    """Where does country X buy good G, and in what proportions?"""

    def import_shares(
        self, reporter_iso3: str, hs6: str, year: int
    ) -> list[ImportShare]:
        """Partner shares of reporter's imports of hs6, descending by value.

        Returns an empty list when the reporter does not report the good, which
        the caller must treat as UNKNOWN rather than as zero trade.
        """
        ...
