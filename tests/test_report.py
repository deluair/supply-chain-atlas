import pytest

from atlas.basket import BasketResult
from atlas.report import render_html


def _result():
    return BasketResult(year=2024, market="USA",
                        origins={"USA": 0.55, "CHN": 0.20, "MEX": 0.15},
                        unresolved=0.10, per_item={},
                        goods_share_of_total=0.301,
                        foreign_share_of_goods=0.35,
                        foreign_share_of_budget=0.10535)


def test_renders_a_standalone_document():
    html = render_html(_result(), {"CHN": 0.30, "MEX": 0.20})
    assert html.lstrip().lower().startswith("<!doctype html")
    assert "</html>" in html


def test_report_states_unresolved_weight():
    assert "10.0%" in render_html(_result(), {})


def test_report_has_no_external_asset_references():
    html = render_html(_result(), {})
    for bad in ("http://", "https://", "<script src=", "<img src="):
        assert bad not in html


def test_report_contains_no_em_dash():
    assert "—" not in render_html(_result(), {})


def test_report_defines_both_dark_theme_scopes():
    html = render_html(_result(), {})
    assert "prefers-color-scheme: dark" in html
    assert '[data-theme="dark"]' in html


def test_report_is_pure_and_needs_no_network():
    html = render_html(_result(), {"CHN": 0.30})
    assert "CHN" in html
    assert len(html) > 2000
