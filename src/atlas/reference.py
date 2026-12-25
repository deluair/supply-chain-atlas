"""Lookup tables shipped with the repo.

countries_m49.csv, hs_bec.csv and hs6_labels.csv were exported from the local
TradeWeave BACI HS96 V202601 build (data/reference/SOURCES.md records the
provenance). They are small, static, and vendored so the repo stands alone.
"""

from __future__ import annotations

import csv
from functools import cache
from pathlib import Path

REF_DIR = Path(__file__).resolve().parents[2] / "data" / "reference"

#: Comtrade reports Taiwan under M49 490, "Other Asia, nes"; the BACI country
#: table carries it as the placeholder S19. Mapping it to TWN is standard
#: practice in trade economics (CEPII BACI does the same) and is required for
#: any electronics chain to be meaningful: 490 is the second largest source of
#: US processor imports.
PARTNER_OVERRIDES: dict[int, str] = {490: "TWN"}

#: Non-country regional/customs-union aggregates present in the BACI country
#: table with placeholder codes (R20 = Europe EFTA nes, ZA1 = Southern African
#: Customs Union ...1999). Excluding them from m49_to_iso3() ensures Comtrade
#: partner rows for these aggregates remain unattributed (`unresolved`) rather
#: than appearing as synthetic country codes in `origins`.
EXCLUDED_AGGREGATE_M49: frozenset[int] = frozenset({697, 711})

#: Display names for codes whose reference-table name is a Comtrade artefact.
NAME_OVERRIDES: dict[int, str] = {490: "Taiwan (Comtrade: Other Asia, nes)"}


def _is_valid_iso3(code: str) -> bool:
    return len(code) == 3 and code.isalpha() and code.isascii() and code.isupper()


@cache
def m49_to_iso3() -> dict[int, str]:
    out: dict[int, str] = {}
    with open(REF_DIR / "countries_m49.csv", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            m49 = int(row["m49"])
            iso = row["iso3"].strip().upper()
            if m49 in EXCLUDED_AGGREGATE_M49:
                continue
            if _is_valid_iso3(iso):
                out[m49] = iso
    out.update(PARTNER_OVERRIDES)
    return out


@cache
def m49_to_name() -> dict[int, str]:
    with open(REF_DIR / "countries_m49.csv", encoding="utf-8") as f:
        out = {int(r["m49"]): r["name"] for r in csv.DictReader(f)}
    out.update(NAME_OVERRIDES)
    return out


@cache
def iso3_to_m49() -> dict[str, int]:
    """ISO3 to M49, preferring the canonical (lowest) code.

    Several ISO3 codes have more than one M49 entry, because the table keeps
    historical territories: DEU appears as both 276 (Germany) and 280 (Fed.
    Rep. of Germany, pre-1990). The lower code is the current one.
    """
    out: dict[str, int] = {}
    for m49, iso in sorted(m49_to_iso3().items()):
        out.setdefault(iso, m49)
    return out


@cache
def hs6_labels() -> dict[str, str]:
    """HS6 descriptions.

    The base file is HS96 (the BACI vintage). Live Comtrade data is filed under
    HS2022, so codes created after 1996 (smartphones, lithium-ion cells,
    flat panel display modules) are absent there and are patched in from
    hs6_labels_extra.csv. See data/reference/SOURCES.md.
    """
    out: dict[str, str] = {}
    with open(REF_DIR / "hs6_labels.csv", encoding="utf-8") as f:
        out.update({r["hs6"]: r["name"] for r in csv.DictReader(f) if r["name"]})
    with open(REF_DIR / "hs6_labels_extra.csv", encoding="utf-8") as f:
        out.update({r["hs6"]: r["name"] for r in csv.DictReader(f)})
    return out


@cache
def bec_end_use() -> dict[str, str]:
    """HS6 -> UN BEC end-use class: intermediate / consumption / capital / mixed.

    Used to sanity-check language-model bill-of-materials proposals: a claimed
    component of another good ought to classify as intermediate (or mixed).
    """
    with open(REF_DIR / "hs_bec.csv", encoding="utf-8") as f:
        return {r["hs6"]: r["end_use"] for r in csv.DictReader(f)}


def label(hs6: str) -> str:
    return hs6_labels().get(hs6, f"HS {hs6}")


def country(m49: int) -> str:
    return m49_to_iso3().get(m49) or f"M49-{m49}"


def country_name(m49: int) -> str:
    return m49_to_name().get(m49, f"M49-{m49}")
