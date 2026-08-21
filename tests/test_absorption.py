"""The TiVA fallback constant must be the documented median, not a guess."""

import csv
import statistics

from atlas.absorption import DEFAULT_FOREIGN_SHARE, TIVA_YEAR, TivaAbsorption
from atlas.evidence import Grade
from atlas.reference import REF_DIR


def _all_fva():
    with open(REF_DIR / f"tiva_exgr_fva_{TIVA_YEAR}.csv") as f:
        return [float(r["fva_pct_of_gross_exports"]) / 100.0 for r in csv.DictReader(f)]


def test_default_is_the_median_of_the_table():
    med = statistics.median(_all_fva())
    assert abs(med - DEFAULT_FOREIGN_SHARE) < 0.005, (
        f"DEFAULT_FOREIGN_SHARE={DEFAULT_FOREIGN_SHARE} but table median is "
        f"{med:.4f}. Update the constant and this test together."
    )


def test_known_lookup_is_graded_derived():
    s = TivaAbsorption().split("CHN", "854231")  # China, electronics
    assert s.grade is Grade.DERIVED
    assert 0.0 < s.foreign_share < 0.95
    assert "TiVA" in s.basis


def test_uncovered_country_falls_back_and_says_so():
    s = TivaAbsorption().split("ZZZ", "090111")
    assert s.grade is Grade.ESTIMATED
    assert s.foreign_share == DEFAULT_FOREIGN_SHARE
    assert "default" in s.basis
