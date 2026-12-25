"""OECD TiVA absorption lookups, ISIC Rev. 4 overrides, and fallback medians."""

import csv
import statistics

import pytest

from atlas.absorption import (
    DEFAULT_FOREIGN_SHARE,
    TIVA_YEAR,
    ConstantAbsorption,
    TivaAbsorption,
    covered_economies,
    goods_activities,
    tiva_activity_for_hs6,
)
from atlas.evidence import Grade
from atlas.reference import REF_DIR


def _goods_economy_fva() -> list[float]:
    economies = covered_economies()
    acts = goods_activities()
    with open(REF_DIR / f"tiva_exgr_fva_{TIVA_YEAR}.csv", encoding="utf-8") as f:
        return [
            float(r["fva_pct_of_gross_exports"]) / 100.0
            for r in csv.DictReader(f)
            if r["iso3"].strip().upper() in economies and r["activity"].strip() in acts
        ]


def test_tiva_separates_76_economies_from_regional_aggregates():
    economies = covered_economies()
    assert len(economies) == 76
    assert "TWN" in economies
    for bloc in ("OECD", "EU27_2020", "G20", "ASEAN", "NAFTA"):
        assert bloc not in economies


def test_default_is_the_76_economy_merchandise_goods_median():
    med = statistics.median(_goods_economy_fva())
    assert abs(med - DEFAULT_FOREIGN_SHARE) < 0.001, (
        f"DEFAULT_FOREIGN_SHARE={DEFAULT_FOREIGN_SHARE} but 76-economy goods "
        f"median is {med:.4f}. Update the constant and this test together."
    )


def test_hs4_isic4_overrides_route_refined_petroleum_and_electronics_correctly():
    # Refined petroleum (HS 2710) is ISIC C19, NOT crude extraction B05_06.
    assert tiva_activity_for_hs6("271012") == "C19"
    assert tiva_activity_for_hs6("270900") == "B05_06"

    sgp_fuel = TivaAbsorption().split("SGP", "271012")
    assert sgp_fuel.grade is Grade.DERIVED
    assert "C19" in sgp_fuel.basis
    assert sgp_fuel.foreign_share == pytest.approx(0.866, abs=1e-3)

    # Integrated circuits (8542) and computers (8471) are ISIC C26, not C27/C28.
    assert tiva_activity_for_hs6("854231") == "C26"
    assert tiva_activity_for_hs6("847130") == "C26"
    # Lithium-ion batteries (8507) remain in C27 electrical equipment.
    assert tiva_activity_for_hs6("850760") == "C27"

    chn_chips = TivaAbsorption().split("CHN", "854231")
    assert chn_chips.grade is Grade.DERIVED
    assert "C26" in chn_chips.basis
    assert chn_chips.foreign_share == pytest.approx(0.267, abs=1e-3)

    # Roasted coffee (090121) and tea (090210) route to C10T12; green beans stay A01_02.
    assert tiva_activity_for_hs6("090121") == "C10T12"
    assert tiva_activity_for_hs6("090210") == "C10T12"
    assert tiva_activity_for_hs6("090111") == "A01_02"


def test_uncovered_country_uses_activity_median_then_goods_default():
    # Known goods activity (C19) -> 76-economy median for C19 (0.440), graded ESTIMATED.
    s_fuel = TivaAbsorption().split("ZZZ", "271012")
    assert s_fuel.grade is Grade.ESTIMATED
    assert s_fuel.foreign_share == pytest.approx(0.440, abs=1e-3)
    assert "default" in s_fuel.basis and "C19" in s_fuel.basis

    # Unmapped chapter (HS 97 works of art) -> global goods median DEFAULT_FOREIGN_SHARE.
    s_art = TivaAbsorption().split("ZZZ", "970110")
    assert s_art.grade is Grade.ESTIMATED
    assert s_art.foreign_share == pytest.approx(DEFAULT_FOREIGN_SHARE)
    assert "default" in s_art.basis

    # Explicit custom default_foreign overrides the activity median fallback.
    s_custom = TivaAbsorption(default_foreign=0.25).split("ZZZ", "271012")
    assert s_custom.foreign_share == pytest.approx(0.25)


def test_invalid_absorption_parameters_raise():
    with pytest.raises(ValueError):
        TivaAbsorption(default_foreign=1.2)
    with pytest.raises(ValueError):
        TivaAbsorption(default_foreign=-0.1)
    with pytest.raises(ValueError):
        ConstantAbsorption(1.5)
    with pytest.raises(ValueError):
        ConstantAbsorption(float("nan"))
