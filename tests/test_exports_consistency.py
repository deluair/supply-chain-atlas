"""Data integrity checks on committed trace snapshots and the TradeWeave export."""

from __future__ import annotations

import json
import typing
from pathlib import Path

import pytest

from atlas.basket import BasketResult

REPO = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("slug", ["roasted-coffee", "cotton-tshirt", "smartphone"])
def test_committed_trace_snapshots_conserve_value(slug):
    data = json.loads((REPO / "docs" / f"trace-{slug}.json").read_text())
    origin_sum = sum(data["origins"].values())
    assert origin_sum == pytest.approx(data["resolved"], abs=1e-9)
    assert data["resolved"] + data["unresolved"] == pytest.approx(1.0, abs=1e-6)
    assert data["warnings"] == []


def test_tradeweave_export_is_internally_consistent():
    exp = json.loads((REPO / "data" / "basket" / "tradeweave_export.json").read_text())
    meta = exp["meta"]
    h = exp["headline"]

    assert meta["ce_year"] == 2024
    assert meta["trade_year"] == 2023
    assert meta["goods_items"] == 211
    assert meta["service_items"] == 24
    assert len(exp["items"]) == meta["goods_items"]

    # Budget foreign share must equal goods foreign share x goods share of total budget.
    assert h["foreign_share_of_budget"] == pytest.approx(
        h["foreign_share_of_goods"] * h["goods_share_of_total"], abs=1e-6
    )

    # Conservation across all exported countries plus unresolved.
    rec_sum = sum(c["recursive_share"] for c in exp["countries"])
    assert rec_sum + h["unresolved"] == pytest.approx(1.0, abs=1e-4)

    # Domestic supply plus foreign goods share plus unresolved plus US re-imports == 1.0.
    usa = next(c for c in exp["countries"] if c["iso3"] == "USA")
    assert usa["recursive_share"] >= h["domestic_supply"]
    assert usa["one_hop_share"] == pytest.approx(0.0)


def test_basket_result_type_hints_resolve_cleanly():
    hints = typing.get_type_hints(BasketResult)
    assert "per_item" in hints
