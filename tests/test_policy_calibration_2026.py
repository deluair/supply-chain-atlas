"""Invariant tests for Dec 25, 2026 Part 14 LDC graduation, tariff-stack, RMG demand
calibrations, and Wave 11 core solver/conservation edge-case fixes.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from atlas.absorption import ConstantAbsorption
from atlas.basket import Basket, BasketItem, BasketResult, aggregate, one_hop
from atlas.cli import app
from atlas.evidence import Grade
from atlas.metrics import concentration_metrics, leontief_equilibrium
from atlas.penetration import Penetration, PenetrationTable
from atlas.policy import (
    bangladesh_preference_status,
    effective_tariff_burden,
    effective_tariff_stack,
    eu_textile_safeguard_triggered,
    load_apparel_policy_calibration,
    us_active_sec301_rate,
)
from atlas.provenance import ProvenanceTracer, TraceNode, TraceResult
from atlas.recipe import Recipe
from atlas.sources.base import ImportShare

REPO = Path(__file__).resolve().parents[1]
runner = CliRunner()


def test_ldc_graduation_ares_81_8_and_trips_deferral_invariants():
    """UNGA A/RES/81/8 deferred Bangladesh and Nepal to 2029-11-24 and extended TRIPS."""
    cal = load_apparel_policy_calibration()
    assert cal["metadata"]["checked_date"] == "2026-12-25"
    assert cal["metadata"]["verified_series_count"] == 19
    assert cal["metadata"]["unconfirmed_series_count"] == 1

    ldc = cal["ldc_graduation"]
    assert ldc["unga_resolution"] == "A/RES/81/8"
    assert ldc["unga_adoption_date"] == "2026-10-29"
    assert ldc["active_un_ldc_count"] == 43
    assert ldc["bangladesh"]["original_graduation_date"] == "2026-11-24"
    assert ldc["bangladesh"]["new_graduation_date"] == "2029-11-24"
    assert ldc["bangladesh"]["extension_years"] == 3
    assert ldc["nepal"]["new_graduation_date"] == "2029-11-24"
    assert ldc["lao_pdr"]["status"] == "Graduated"
    assert ldc["lao_pdr"]["graduation_date"] == "2026-11-24"

    # Re-derive 2026 CDP E/2026/33 graduation margins directly from raw scores.
    cdp = ldc["cdp_2026_criteria"]
    assert cdp["gni_per_capita_usd"] == 2921
    assert cdp["gni_threshold_usd"] == 1346
    gni_margin = (
        (cdp["gni_per_capita_usd"] - cdp["gni_threshold_usd"])
        / cdp["gni_threshold_usd"]
        * 100.0
    )
    assert round(gni_margin, 2) == pytest.approx(cdp["gni_margin_pct"])
    assert cdp["hai_score"] - cdp["hai_threshold"] == pytest.approx(cdp["hai_margin_pts"])
    assert cdp["evi_threshold_max"] - cdp["evi_score"] == pytest.approx(
        cdp["evi_buffer_below_max_pts"]
    )

    # WTO MC14 failed to extend post-grad TRIPS, but A/RES/81/8 extends BGD waivers to 2029-11-24.
    trips = cal["wto_trips"]
    assert trips["mc14_post_graduation_ldc_package_adopted"] is False
    assert trips["pharma_waiver_ldc_ceiling_date"] == "2033-01-01"
    assert trips["general_art66_1_ldc_ceiling_date"] == "2034-07-01"
    assert trips["bangladesh_effective_expiry_date"] == "2029-11-24"
    assert trips["extra_years_gained_via_unga_deferral"] == 3


def test_eu_reg_2026_1395_safeguard_uk_dcts_japan_epa_canada_and_australia_null():
    """Verify EU 37%/6% safeguard, UK single-stage RoO, Japan EPA, and unconfirmed Australia."""
    cal = load_apparel_policy_calibration()
    eu_raw = cal["preferential_regimes"]["EU"]
    assert eu_raw["regulation_id"] == "Regulation (EU) 2026/1395"
    assert eu_raw["import_share_7_4_pct_threshold_abolished"] is True
    assert eu_raw["textile_apparel_safeguard_gsp_share_threshold_pct"] == pytest.approx(37.0)
    assert eu_raw["safeguard_total_eu_import_de_minimis_pct"] == pytest.approx(6.0)
    assert eu_raw["eu_mfn_avg_apparel_tariff_pct"] == pytest.approx(12.0)

    eu = bangladesh_preference_status("EU")
    assert eu.post_graduation_transition_years == 3
    assert eu.projected_expiry_date == "2032-11-24"
    assert eu.verification_status == "VERIFIED"

    # EU Art. 33 safeguard: EBA is exempt; GSP+ and Standard GSP strip RMG above 37% & 6%.
    assert eu_textile_safeguard_triggered(55.0, 19.02, regime="eba") is False
    assert eu_textile_safeguard_triggered(55.0, 19.02, regime="gsp_plus") is True
    assert eu_textile_safeguard_triggered(55.0, 19.02, regime="standard_gsp") is True
    assert eu_textile_safeguard_triggered(37.0, 19.02, regime="gsp_plus") is False
    assert eu_textile_safeguard_triggered(55.0, 6.0, regime="gsp_plus") is False
    with pytest.raises(ValueError):
        eu_textile_safeguard_triggered(float("nan"), 10.0)
    with pytest.raises(ValueError):
        eu_textile_safeguard_triggered(50.0, 10.0, regime="unknown")

    # UK DCTS single-stage RoO reform (2026-01-01) and ~2032-11-24 Comprehensive cliff.
    uk = bangladesh_preference_status("UK")
    uk_raw = cal["preferential_regimes"]["GBR"]
    assert uk.projected_expiry_date == "2032-11-24"
    assert uk_raw["roo_reform_effective_date"] == "2026-01-01"
    assert uk_raw["double_stage_transformation_removed"] is True
    assert uk_raw["asia_regional_cumulation_group_size"] == 18

    # Japan statutory 3-yr GSP transition + Feb 6, 2026 Japan-Bangladesh EPA.
    jpn = bangladesh_preference_status("JPN")
    jpn_raw = cal["preferential_regimes"]["JPN"]
    assert jpn.post_graduation_transition_years == 3
    assert jpn.projected_expiry_date == "2032-11-24"
    assert jpn_raw["epa_signed_date"] == "2026-02-06"
    assert jpn_raw["epa_duty_free_tariff_lines"] == 7379
    assert jpn_raw["epa_bgd_export_basket_duty_free_share_pct"] == pytest.approx(97.0)

    # Canada discretionary 3-yr LDCT intent; Australia codified duration MUST remain None.
    can = bangladesh_preference_status("CAN")
    assert can.post_graduation_transition_years == 3
    assert can.statutory_automatic is False

    aus = bangladesh_preference_status("AUS")
    assert aus.post_graduation_transition_years is None
    assert aus.projected_expiry_date is None
    assert aus.verification_status == "COULD_NOT_CONFIRM"


def test_us_sec122_expired_sec301_active_stack_and_compounding_bounds():
    """Verify Sec. 122 expiry, active Sec. 301 +10% vs +12.5%, TRQ, and burden bounds."""
    cal = load_apparel_policy_calibration()
    us = cal["us_tariff_stack"]
    assert us["section_122"]["expiration_date"] == "2026-07-24"
    assert us["section_122"]["active_on_2026_12_25"] is False
    assert us["proposed_section_301_excess_capacity"]["in_force_on_2026_12_25"] is False
    assert us["proposed_section_301_excess_capacity"]["public_comments_due_date"] == "2027-01-05"

    # Active FR 2026-15181 Section 301 rates: BGD/IND +10.0% vs VNM/CHN +12.5%.
    bgd_301 = us_active_sec301_rate("BGD")
    ind_301 = us_active_sec301_rate("IND")
    vnm_301 = us_active_sec301_rate("VNM")
    chn_301 = us_active_sec301_rate("CHN")
    assert bgd_301 == pytest.approx(10.0)
    assert ind_301 == pytest.approx(10.0)
    assert vnm_301 == pytest.approx(12.5)
    assert chn_301 == pytest.approx(12.5)
    assert bgd_301 - vnm_301 == pytest.approx(-2.5)

    # Proposed excess-capacity caps are kept separate from active rates.
    assert us_active_sec301_rate("BGD", include_proposed_max=True) == pytest.approx(18.0)
    assert us_active_sec301_rate("IND", include_proposed_max=True) == pytest.approx(25.0)
    assert us_active_sec301_rate("VNM", include_proposed_max=True) == pytest.approx(35.0)

    # Tariff-stack compounding bounds: MFN <= additive <= multiplicative; TRQ lowers stack.
    stack_bgd = effective_tariff_stack(15.0, [bgd_301])
    assert stack_bgd.effective_additive_pct == pytest.approx(25.0)
    assert stack_bgd.effective_multiplicative_pct == pytest.approx(26.5)
    assert (
        stack_bgd.mfn_pct
        <= stack_bgd.effective_additive_pct
        <= stack_bgd.effective_multiplicative_pct
    )

    stack_trq = effective_tariff_stack(15.0, [bgd_301], trq_exempt_fraction=1.0)
    assert stack_trq.effective_pct == pytest.approx(15.0)
    assert stack_trq.effective_pct < stack_bgd.effective_pct

    # Value-added tariff incidence on committed cotton-tshirt snapshot keeps unresolved bounded.
    shirt = json.loads((REPO / "docs" / "trace-cotton-tshirt.json").read_text(encoding="utf-8"))
    active_rates = us["active_section_301_forced_labor"]["additional_rates_pct"]
    burden = effective_tariff_burden(shirt["origins"], active_rates, shirt["unresolved"])
    assert burden.weighted_tariff_conditional_pct is not None
    assert (
        0.0
        <= burden.weighted_tariff_lower_pct
        <= burden.weighted_tariff_conditional_pct
        <= burden.weighted_tariff_upper_pct
        <= 12.5
    )

    # Fully unresolved vector must return conditional=None without ZeroDivisionError.
    ghost = effective_tariff_burden({}, active_rates, unresolved=1.0)
    assert ghost.weighted_tariff_conditional_pct is None
    assert ghost.weighted_tariff_lower_pct == pytest.approx(0.0)
    assert ghost.weighted_tariff_upper_pct == pytest.approx(12.5)

    # Reject NaN, Inf, negative, and boolean tariff inputs.
    for bad in (float("nan"), float("inf"), -1.0, True):
        with pytest.raises(ValueError):
            effective_tariff_stack(bad, [10.0])  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        effective_tariff_stack(15.0, [10.0], trq_exempt_fraction=1.5)


def test_us_and_eu27_rmg_demand_2026_ytd_shares_and_yoy_math():
    """Independently verify Jan-Oct 2026 US (Census/Comtrade) and EU-27 (Eurostat) RMG math."""
    cal = load_apparel_policy_calibration()
    rmg = cal["rmg_demand_2026_ytd"]
    assert rmg["period"] == "2026-01 to 2026-10"

    # U.S. HS 61-62 FOB (Jan-Oct 2026)
    us = rmg["usa_hs61_62_fob"]["suppliers"]
    us_world_26 = us["WORLD"]["ytd_2026_fob_usd"]
    us_world_25 = us["WORLD"]["ytd_2025_fob_usd"]
    assert us["WORLD"]["ytd_2026_fob_usd_bn"] == pytest.approx(64.3568)
    assert round((us_world_26 - us_world_25) / us_world_25 * 100.0, 2) == pytest.approx(-4.30)
    assert us["BGD"]["ytd_2026_fob_usd_bn"] == pytest.approx(6.6709)
    assert us["BGD"]["market_share_2026_pct"] == pytest.approx(10.37)
    assert us["BGD"]["oct_2026_yoy_pct"] == pytest.approx(21.45)

    for iso in ("VNM", "CHN", "BGD", "KHM", "IDN", "IND"):
        row = us[iso]
        assert row["hs61_2026_fob_usd"] + row["hs62_2026_fob_usd"] == pytest.approx(
            row["ytd_2026_fob_usd"], abs=1.0
        )
        share_calc = round(row["ytd_2026_fob_usd"] / us_world_26 * 100.0, 2)
        yoy_calc = round(
            (row["ytd_2026_fob_usd"] - row["ytd_2025_fob_usd"]) / row["ytd_2025_fob_usd"] * 100.0,
            2,
        )
        assert share_calc == pytest.approx(row["market_share_2026_pct"])
        assert yoy_calc == pytest.approx(row["yoy_pct"])

    # EU-27 HS 61-62 Eurostat Comext DS-045409 (Jan-Oct 2026)
    eu = rmg["eu27_hs61_62_comext"]["suppliers"]
    eu_tot_26 = eu["EXT_EU27"]["ytd_2026_eur"]
    eu_tot_25 = eu["EXT_EU27"]["ytd_2025_eur"]
    assert eu["EXT_EU27"]["ytd_2026_eur_bn"] == pytest.approx(79.5408)
    assert round((eu_tot_26 - eu_tot_25) / eu_tot_25 * 100.0, 2) == pytest.approx(-3.38)
    assert eu["BGD"]["ytd_2026_eur_bn"] == pytest.approx(15.1310)
    assert eu["BGD"]["market_share_2026_pct"] == pytest.approx(19.02)
    assert eu["BGD"]["yoy_pct"] == pytest.approx(-9.25)
    bgd_eu_bps = round(
        (eu["BGD"]["market_share_2026_pct"] - eu["BGD"]["market_share_2025_pct"]) * 100
    )
    assert bgd_eu_bps == -124

    for iso in ("CHN", "BGD", "TUR", "VNM", "KHM", "IND"):
        row = eu[iso]
        assert row["hs61_2026_eur"] + row["hs62_2026_eur"] == pytest.approx(
            row["ytd_2026_eur"], abs=1.0
        )
        share_calc = round(row["ytd_2026_eur"] / eu_tot_26 * 100.0, 2)
        yoy_calc = round(
            (row["ytd_2026_eur"] - row["ytd_2025_eur"]) / row["ytd_2025_eur"] * 100.0,
            2,
        )
        assert share_calc == pytest.approx(row["market_share_2026_pct"])
        assert yoy_calc == pytest.approx(row["yoy_pct"])


def test_wave11_solver_conservation_penetration_and_cli_edge_case_fixes(tmp_path):
    """Regression suite for tolerance/NaN bypasses, rounded Leontief drift, and penetration."""
    # 1. concentration_metrics rejects NaN/negative/>=1 tol (preventing 0-div) and bools.
    for bad_tol in (float("nan"), -0.1, 1.0, True):
        with pytest.raises(ValueError):
            concentration_metrics({"CHN": 1.0}, 0.0, tol=bad_tol)  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        concentration_metrics({"CHN": True}, 0.0)  # type: ignore[dict-item]

    # 2. Sub-1e-6 upward rounding drift in provider shares stays conserved in Leontief & tracer.
    class _SlightlyOverProvider:
        def import_shares(self, reporter_iso3: str, hs6: str, year: int) -> list[ImportShare]:
            if reporter_iso3 == "USA":
                return [
                    ImportShare(0, "BGD", 50.0, 0.5000003),
                    ImportShare(0, "VNM", 50.0, 0.5000003),
                ]
            return []

    prov = _SlightlyOverProvider()
    eq = leontief_equilibrium("610910", "USA", prov, {}, absorption=ConstantAbsorption(0.3))
    eq.check_conservation()
    bare = Recipe(slug="bare", name="Bare", hs6="610910", components=[])
    tr = ProvenanceTracer(prov, {}, absorption=ConstantAbsorption(0.3), max_depth=2).trace(bare)
    tr.check_conservation()
    tr.check_tree_conservation()

    # 3. Conservation gates reject NaN/negative tolerances and inconsistent BasketResult splits.
    with pytest.raises(ValueError):
        tr.check_conservation(tol=float("nan"))
    with pytest.raises(ValueError):
        eq.check_conservation(tol=-1e-9)

    inconsistent_basket = BasketResult(
        year=2024,
        market="USA",
        origins={"USA": 0.50, "CHN": 0.50},
        unresolved=0.0,
        per_item={},
        goods_share_of_total=0.28,
        foreign_share_of_goods=0.20,  # disagrees with CHN=0.50
        foreign_share_of_budget=0.056,
        domestic_supply=0.80,  # exceeds origins["USA"]=0.50
    )
    with pytest.raises(AssertionError, match="domestic_supply"):
        inconsistent_basket.check_conservation()

    # 4. PenetrationTable raises on NaN/negative trade instead of silently falling back.
    class _NanTradeCensus:
        def shipments(self, year: int) -> dict[str, float]:
            return {"315210": 1000.0, "3152": 5000.0}

        def trade(self, naics: str, year: int) -> tuple[float, float]:
            if naics == "315210":
                return (float("nan"), 0.0)
            return (100.0, 10.0)

    with pytest.raises(ValueError, match="invalid trade inputs"):
        PenetrationTable(_NanTradeCensus(), year=2023).for_naics("315210")

    # Out-of-range penetration values are rejected by aggregate() and one_hop().
    class _BadPen:
        def for_naics(self, naics: str):
            return Penetration(
                value=float("nan"), raw=float("nan"), naics="3152", grade=Grade.DERIVED
            )

    b = Basket(
        year=2024,
        market="USA",
        items=[
            BasketItem(
                item_code="A",
                label="Shirt",
                branch="MENBOYS",
                is_goods=True,
                hs6="610910",
                mapping_note="t-shirt",
            )
        ],
    )
    dummy_trace = TraceResult(
        product="Shirt",
        hs6="610910",
        market="USA",
        year=2023,
        origins={"BGD": 1.0},
        unresolved=0.0,
        root=TraceNode("610910", "USA", 1.0, "market", Grade.MEASURED),
    )

    class _StubTracer:
        def trace(self, recipe, market="USA"):
            return dummy_trace

    with pytest.raises(ValueError, match="invalid penetration value"):
        aggregate(b, {"A": 50.0, "TOTALEXP": 1000.0}, _StubTracer(), {}, penetration=_BadPen())
    with pytest.raises(ValueError, match="invalid penetration value"):
        one_hop(b, {"A": 50.0, "TOTALEXP": 1000.0}, prov, 2023, penetration=_BadPen())

    # 5. CLI `atlas risk` exits cleanly (exit 1) on malformed basket JSON.
    bad_basket = tmp_path / "bad_basket.json"
    bad_basket.write_text(json.dumps({"countries": "not-a-list", "headline": {}}), encoding="utf-8")
    res_cli = runner.invoke(app, ["risk", str(bad_basket)])
    assert res_cli.exit_code == 1
    assert "invalid basket JSON" in res_cli.stdout
