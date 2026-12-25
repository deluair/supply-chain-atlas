"""Apparel trade-policy, LDC graduation, and tariff-stack calibration (Dec 25, 2026).

Loads verified primary-source parameters from
`data/reference/apparel_policy_2026_12_25.json` and provides mathematically
bounded tariff-stack, EU textile safeguard, and value-added tariff-incidence
evaluators without dropping or renormalising `unresolved` trace weight.

Key calibrated legal baselines (checked 2026-12-25):
1. UNGA Resolution A/RES/81/8 (adopted 2026-10-29): Bangladesh and Nepal LDC
   graduation deferred 3 years from 2026-11-24 to 2029-11-24 (43 LDCs remain;
   only Lao PDR graduated on 2026-11-24). Automatically extends Bangladesh's
   WTO TRIPS pharma (2033 ceiling) and Art. 66.1 (2034 ceiling) waivers to
   2029-11-24 despite WTO MC14 (Mar 2026) adopting no post-graduation package.
2. Regulation (EU) 2026/1395 (eff. 2027-01-01): Art. 17(2) extends EBA (0%,
   single-stage RoO) to ~2032-11-24; Annex V abolishes the 7.4% GSP+ import-
   share cap, while Art. 33 + Annex IV point 3 automatically strips BOTH
   Standard GSP and GSP+ on textiles/apparel exceeding 37% of GSP-beneficiary
   EU imports and 6% of total extra-EU imports (~12% MFN risk absent an FTA).
3. UK DCTS: 3-year Comprehensive transition (~2032-11-24) into 0% Enhanced
   Preferences, with double-stage apparel RoO abolished on 2026-01-01 and an
   18-country Asia regional cumulation group.
4. Japan: 3-year statutory GSP transition (WT/COMTD/N/2/Add.20, ~2032-11-24)
   paired with the 2026-02-06 Japan-Bangladesh EPA (7,379 tariff lines / ~97%
   duty-free). Canada: SOR/2023-207 (to 2034-12-31, single-stage RoO eff.
   2025-01-01, discretionary 3-year transition intent). Australia: active 100%
   DFQF LDC listing verified, codified post-graduation duration explicitly left
   as None (COULD_NOT_CONFIRM).
5. U.S. tariff stack: Section 122 10% expired 2026-07-24 (FR 2026-03824),
   replaced immediately by active Section 301 Forced Labor tariffs
   (FR 2026-15181): Bangladesh +10.0% (~25% stack + 3-year U.S.-cotton TRQ
   directive) and India +10.0% vs. Vietnam +12.5% and China +12.5% (atop List
   4A). Dec 3, 2026 excess-capacity proposals (comments due 2027-01-05) are not
   yet in force.
"""

from __future__ import annotations

import json
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from functools import cache
from typing import Any

from .reference import REF_DIR

POLICY_CALIBRATION_FILE = REF_DIR / "apparel_policy_2026_12_25.json"

_PARTNER_ALIASES: dict[str, str] = {
    "EU": "EU",
    "EU27": "EU",
    "EU-27": "EU",
    "UK": "GBR",
    "GB": "GBR",
    "GBR": "GBR",
    "JP": "JPN",
    "JPN": "JPN",
    "JAPAN": "JPN",
    "CA": "CAN",
    "CAN": "CAN",
    "CANADA": "CAN",
    "AU": "AUS",
    "AUS": "AUS",
    "AUSTRALIA": "AUS",
}


def _check_finite_nonneg(value: object, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise ValueError(f"{name} must be a real number, got {value!r}")
    vf = float(value)
    if not math.isfinite(vf) or vf < 0.0:
        raise ValueError(f"{name} must be finite and >= 0, got {value!r}")
    return vf


@cache
def load_apparel_policy_calibration() -> dict[str, Any]:
    """Load the vendored 2026-12-25 LDC graduation, tariff, and RMG demand pack."""
    data = json.loads(POLICY_CALIBRATION_FILE.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("apparel policy calibration JSON must be an object")
    return data


@dataclass(frozen=True)
class PreferenceRegime:
    """Verified preferential market-access parameters for Bangladesh exports."""

    partner: str
    scheme: str
    post_graduation_transition_years: int | None
    projected_expiry_date: str | None
    statutory_automatic: bool | None
    verification_status: str
    primary_url: str


def bangladesh_preference_status(partner: str) -> PreferenceRegime:
    """Return calibrated DFQF/LDC transition rules for a destination market."""
    key = _PARTNER_ALIASES.get((partner or "").strip().upper())
    if key is None:
        raise ValueError(
            f"unsupported partner {partner!r}; expected one of EU, GBR, JPN, CAN, AUS"
        )
    rec = load_apparel_policy_calibration()["preferential_regimes"][key]
    return PreferenceRegime(
        partner=key,
        scheme=str(rec["scheme"]),
        post_graduation_transition_years=rec["post_graduation_transition_years"],
        projected_expiry_date=rec["projected_expiry_date"],
        statutory_automatic=rec["statutory_automatic"],
        verification_status=str(rec["verification_status"]),
        primary_url=str(rec["primary_url"]),
    )


def eu_textile_safeguard_triggered(
    gsp_beneficiary_share_pct: float,
    extra_eu_import_share_pct: float,
    *,
    regime: str = "gsp_plus",
) -> bool:
    """Evaluate EU Reg. (EU) 2026/1395 Art. 33 & Annex IV point 3 textile safeguard.

    Returns True when Section XI textile/apparel imports from a beneficiary
    strictly exceed both 37.0% of GSP-beneficiary EU imports AND 6.0% of total
    extra-EU imports under Standard GSP or GSP+. EBA is statutorily exempt
    until its post-graduation transition expires (~2032-11-24 for Bangladesh).
    """
    gsp_share = _check_finite_nonneg(gsp_beneficiary_share_pct, "gsp_beneficiary_share_pct")
    eu_share = _check_finite_nonneg(extra_eu_import_share_pct, "extra_eu_import_share_pct")
    if gsp_share > 100.0:
        raise ValueError(f"gsp_beneficiary_share_pct must be <= 100, got {gsp_share!r}")
    if eu_share > 100.0:
        raise ValueError(f"extra_eu_import_share_pct must be <= 100, got {eu_share!r}")

    norm_regime = (regime or "").strip().lower()
    if norm_regime not in ("eba", "standard_gsp", "gsp_plus"):
        raise ValueError(
            f"regime must be 'eba', 'standard_gsp', or 'gsp_plus', got {regime!r}"
        )
    eu = load_apparel_policy_calibration()["preferential_regimes"]["EU"]
    if norm_regime == "eba" and eu["safeguard_exempts_eba"]:
        return False

    gsp_threshold = float(eu["textile_apparel_safeguard_gsp_share_threshold_pct"])
    eu_threshold = float(eu["safeguard_total_eu_import_de_minimis_pct"])
    return gsp_share > gsp_threshold and eu_share > eu_threshold


def us_active_sec301_rate(
    iso3: str,
    *,
    include_proposed_max: bool = False,
) -> float | None:
    """Return active U.S. Section 301 Forced Labor additional tariff (% ad valorem).

    Reflects FR 2026-15181 (effective 2026-07-24, in force 2026-12-25) after
    Section 122 (FR 2026-03824) expired on 2026-07-24. Dec 3, 2026 excess-
    capacity proposals (comments due 2027-01-05) are excluded unless
    `include_proposed_max=True` is explicitly requested to inspect proposed
    upper-bound ceilings (which are stated net of existing Section 301 duties).
    """
    code = (iso3 or "").strip().upper()
    if not code:
        raise ValueError("iso3 must be a non-empty ISO3 code")
    us = load_apparel_policy_calibration()["us_tariff_stack"]
    if include_proposed_max:
        proposed = us["proposed_section_301_excess_capacity"]["proposed_caps_pct"]
        entry = proposed.get(code)
        return float(entry["max_pct"]) if entry is not None else None
    active = us["active_section_301_forced_labor"]["additional_rates_pct"]
    rate = active.get(code)
    return float(rate) if rate is not None else None


@dataclass(frozen=True)
class TariffStackResult:
    """Exact ad valorem tariff-stack accounting under additive and multiplicative bounds."""

    mfn_pct: float
    additional_pct: float
    trq_exempt_fraction: float
    effective_additive_pct: float
    effective_multiplicative_pct: float
    effective_pct: float
    compounding: str


def effective_tariff_stack(
    mfn_pct: float,
    additional_duties_pct: Sequence[float] = (),
    *,
    compounding: str = "additive",
    trq_exempt_fraction: float = 0.0,
) -> TariffStackResult:
    """Compute bounded ad valorem tariff stack with optional TRQ exemption.

    U.S. HTS Chapter 99 Section 301 duties stack additively atop MFN duty
    rates (`mfn + sum(additional)`). The multiplicative bound
    `((1 + mfn/100) * prod(1 + d/100) - 1) * 100` is also returned and always
    satisfies `mfn_pct <= effective_additive_pct <= effective_multiplicative_pct`
    for non-negative duties.
    """
    mfn = _check_finite_nonneg(mfn_pct, "mfn_pct")
    exempt = _check_finite_nonneg(trq_exempt_fraction, "trq_exempt_fraction")
    if exempt > 1.0:
        raise ValueError(f"trq_exempt_fraction must be in [0, 1], got {trq_exempt_fraction!r}")

    mode = (compounding or "").strip().lower()
    if mode not in ("additive", "multiplicative"):
        raise ValueError(
            f"compounding must be 'additive' or 'multiplicative', got {compounding!r}"
        )

    cleaned_add = [
        _check_finite_nonneg(d, "additional_duty_pct") * (1.0 - exempt)
        for d in additional_duties_pct
    ]
    add_sum = sum(cleaned_add)
    eff_add = mfn + add_sum

    factor = 1.0 + mfn / 100.0
    for d in cleaned_add:
        factor *= 1.0 + d / 100.0
        if not math.isfinite(factor):
            raise ValueError("multiplicative tariff stack overflowed float range")
    eff_mult = max(eff_add, (factor - 1.0) * 100.0)
    if not (math.isfinite(eff_add) and math.isfinite(eff_mult)):
        raise ValueError("computed tariff stack is non-finite")

    eff = eff_add if mode == "additive" else eff_mult
    return TariffStackResult(
        mfn_pct=mfn,
        additional_pct=add_sum,
        trq_exempt_fraction=exempt,
        effective_additive_pct=eff_add,
        effective_multiplicative_pct=eff_mult,
        effective_pct=eff,
        compounding=mode,
    )


@dataclass(frozen=True)
class TariffBurdenBounds:
    """Distribution-free bounds on share-weighted tariff incidence under unresolved mass."""

    resolved_share: float
    unresolved_share: float
    weighted_tariff_lower_pct: float
    weighted_tariff_conditional_pct: float | None
    weighted_tariff_upper_pct: float


def effective_tariff_burden(
    origins: Mapping[str, float],
    tariff_by_iso3: Mapping[str, float],
    unresolved: float = 0.0,
    *,
    unresolved_min_pct: float = 0.0,
    unresolved_max_pct: float | None = None,
    tol: float = 1e-3,
) -> TariffBurdenBounds:
    """Compute exact lower/upper bounds on weighted tariff exposure under unresolved weight.

    Mirrors `metrics.concentration_metrics`: never drops `unresolved` weight,
    normalizes sub-`tol` simplex rounding drift so bounds never invert, and
    returns `weighted_tariff_conditional_pct=None` (avoiding division by zero)
    when `resolved_share == 0.0`.
    """
    if isinstance(tol, bool) or not (math.isfinite(tol) and 0.0 <= tol < 1.0):
        raise ValueError(f"tol must be finite and in [0, 1), got {tol!r}")
    if isinstance(unresolved, bool) or not (math.isfinite(unresolved) and unresolved >= -1e-9):
        raise ValueError(f"unresolved must be finite and >= 0, got {unresolved!r}")
    u_raw = max(0.0, float(unresolved))

    min_rate = _check_finite_nonneg(unresolved_min_pct, "unresolved_min_pct")
    tariff_norm: dict[str, float] = {}
    for iso, rate in tariff_by_iso3.items():
        key = iso.strip().upper()
        if not key:
            raise ValueError("blank ISO3 key in tariff_by_iso3")
        tariff_norm[key] = _check_finite_nonneg(rate, f"tariff_by_iso3[{iso!r}]")

    if unresolved_max_pct is None:
        max_rate = max(tariff_norm.values(), default=min_rate)
        max_rate = max(max_rate, min_rate)
    else:
        max_rate = _check_finite_nonneg(unresolved_max_pct, "unresolved_max_pct")
        if max_rate < min_rate:
            raise ValueError(
                f"unresolved_max_pct ({max_rate}) must be >= unresolved_min_pct ({min_rate})"
            )

    cleaned: dict[str, float] = {}
    for iso, w in origins.items():
        if isinstance(w, bool) or not isinstance(w, int | float):
            raise ValueError(f"origin share for {iso!r} must be a real number, got {w!r}")
        wf = float(w)
        if not (math.isfinite(wf) and wf >= -1e-9):
            raise ValueError(f"origin share for {iso!r} must be finite and >= 0, got {w!r}")
        key = iso.strip().upper()
        cleaned[key] = cleaned.get(key, 0.0) + max(0.0, wf)

    total = sum(cleaned.values()) + u_raw
    if abs(total - 1.0) > tol:
        raise ValueError(f"origins + unresolved must sum to 1.0 (got {total:.6f})")

    shares = {k: v / total for k, v in cleaned.items() if v > 0.0}
    u = u_raw / total
    resolved = sum(shares.values())

    known = sum(sh * tariff_norm.get(iso, 0.0) for iso, sh in shares.items())
    lower = known + u * min_rate
    upper = max(lower, known + u * max_rate)
    conditional = (known / resolved) if resolved > 0.0 else None

    return TariffBurdenBounds(
        resolved_share=resolved,
        unresolved_share=u,
        weighted_tariff_lower_pct=lower,
        weighted_tariff_conditional_pct=conditional,
        weighted_tariff_upper_pct=upper,
    )
