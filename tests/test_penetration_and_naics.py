"""Offline unit tests for HS-to-NAICS mapping and PenetrationTable arithmetic."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from atlas.basket import load_basket
from atlas.evidence import Grade
from atlas.naics import naics_for_hs6
from atlas.penetration import PenetrationTable

REPO = Path(__file__).resolve().parents[1]


class _FakeCensus:
    def __init__(
        self,
        shipments: dict[str, float],
        trade: dict[str, tuple[float, float]],
    ) -> None:
        self._shipments = shipments
        self._trade = trade

    def shipments(self, year: int) -> dict[str, float]:
        return dict(self._shipments)

    def trade(self, naics: str, year: int) -> tuple[float, float]:
        return self._trade.get(naics, (0.0, 0.0))


def test_naics_longest_prefix_overrides_chapter():
    # Chapter 04 has specific HS4 entries; 0407 is eggs (NAICS 112), 0401 is dairy (3115).
    assert naics_for_hs6("040711") == "112"
    assert naics_for_hs6("040120") == "3115"
    # Chapter 16 is prepared meat (3116), but HS4 1604 overrides to prepared fish (3117).
    assert naics_for_hs6("160100") == "3116"
    assert naics_for_hs6("160414") == "3117"
    assert naics_for_hs6("999999") is None


def test_basket_naics_concordance_matches_export_and_covers_over_99pct_of_weight():
    basket = load_basket(REPO / "data" / "basket" / "us_household_2024.yaml")
    exp = json.loads((REPO / "data" / "basket" / "tradeweave_export.json").read_text())
    exp_by_code = {row["item_code"]: row for row in exp["items"]}

    unmapped_weight = 0.0
    for item in basket.items:
        if not item.is_goods:
            continue
        got = naics_for_hs6(item.hs6)
        assert got == exp_by_code[item.item_code]["naics"], (
            f"{item.item_code} ({item.hs6}): concordance {got!r} != export "
            f"{exp_by_code[item.item_code]['naics']!r}"
        )
        if got is None:
            unmapped_weight += exp_by_code[item.item_code]["weight"]

    # Only three minor headings (2101, 8452, 9505; $12 = 0.05% of goods weight)
    # are unmapped; over 99.9% of goods spending resolves to a NAICS code.
    assert unmapped_weight < 0.001


def test_penetration_direct_six_digit_and_hierarchy_fallback():
    census = _FakeCensus(
        shipments={"324110": 1000.0, "3361": 500.0},
        trade={"324110": (200.0, 100.0), "3361": (300.0, 100.0)},
    )
    table = PenetrationTable(census, year=2023)

    direct = table.for_naics("324110")
    assert direct is not None
    assert direct.naics == "324110"
    assert direct.grade is Grade.MEASURED
    # 200 / (1000 + 200 - 100) = 200 / 1100
    assert direct.value == pytest.approx(200.0 / 1100.0)

    fallback = table.for_naics("336112")
    assert fallback is not None
    assert fallback.naics == "3361"
    assert fallback.grade is Grade.DERIVED
    # 300 / (500 + 300 - 100) = 300 / 700
    assert fallback.value == pytest.approx(300.0 / 700.0)


def test_penetration_clamps_reexport_ratio_above_one_and_handles_zero_imports():
    census = _FakeCensus(
        shipments={"339930": 100.0, "311111": 100.0},
        trade={
            "339930": (200.0, 150.0),  # apparent = 150, raw = 200/150 = 1.3333
            "311111": (0.0, 150.0),    # zero imports with exports > shipments
        },
    )
    table = PenetrationTable(census, year=2023)

    toys = table.for_naics("339930")
    assert toys is not None
    assert toys.raw == pytest.approx(200.0 / 150.0)
    assert toys.value == pytest.approx(1.0)

    exporter = table.for_naics("311111")
    assert exporter is not None
    assert exporter.raw == pytest.approx(0.0)
    assert exporter.value == pytest.approx(0.0)


def test_penetration_returns_none_for_uncovered_and_strips_punctuation():
    census = _FakeCensus(
        shipments={"324110": 1000.0},
        trade={"324110": (100.0, 0.0)},
    )
    table = PenetrationTable(census, year=2023)

    assert table.for_naics("111331") is None
    assert table.for_naics("11") is None
    cleaned = table.for_naics(" 324-110 ")
    assert cleaned is not None
    assert cleaned.naics == "324110"
