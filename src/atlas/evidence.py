"""Evidence grading.

Every fact in this system carries a grade. The grade is not decoration: it
determines whether a number may be reported as a finding or only as a
hypothesis. See README "What is measured and what is not".
"""

from __future__ import annotations

from enum import StrEnum


class Grade(StrEnum):
    """How much weight a value can bear."""

    MEASURED = "MEASURED"
    """Read directly from official statistics. Carries a source and a vintage.
    Example: US imports of HS 090121 by partner, UN Comtrade, 2023."""

    DERIVED = "DERIVED"
    """Computed from MEASURED inputs by a stated, published method. The method
    must be named in the record. Example: import shares normalised from
    Comtrade partner values."""

    ESTIMATED = "ESTIMATED"
    """Engineering judgement or language-model proposal. No primary source
    establishes the value. Must never be reported without its grade attached."""

    UNKNOWN = "UNKNOWN"
    """The chain is known to continue but this system cannot follow it.
    Recorded explicitly rather than dropped, so gaps stay visible."""

    @property
    def is_reportable_as_fact(self) -> bool:
        return self in (Grade.MEASURED, Grade.DERIVED)


#: Rendering marks, used by the CLI tree output.
MARK = {
    Grade.MEASURED: "[M]",
    Grade.DERIVED: "[D]",
    Grade.ESTIMATED: "[E]",
    Grade.UNKNOWN: "[?]",
}
