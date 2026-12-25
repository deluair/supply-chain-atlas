from atlas.basket import BasketResult
from atlas.evidence import Grade
from atlas.provenance import TraceNode, TraceResult
from atlas.report import MAX_CATEGORY_ROWS, render_html


def _result(*, domestic_supply: float = 0.0, unmeasured_weight: float = 0.0):
    return BasketResult(
        year=2024,
        market="USA",
        origins={"USA": 0.55, "CHN": 0.20, "MEX": 0.15},
        unresolved=0.10,
        per_item={},
        goods_share_of_total=0.301,
        foreign_share_of_goods=0.35,
        foreign_share_of_budget=0.10535,
        domestic_supply=domestic_supply,
        unmeasured_weight=unmeasured_weight,
    )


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
    assert "—" not in render_html(
        _result(domestic_supply=0.576, unmeasured_weight=0.091), {}
    )


def test_report_defines_both_dark_theme_scopes():
    html = render_html(_result(), {})
    assert "prefers-color-scheme: dark" in html
    assert '[data-theme="dark"]' in html


def test_report_is_pure_and_needs_no_network():
    html = render_html(_result(), {"CHN": 0.30})
    assert "CHN" in html
    assert len(html) > 2000


def test_report_with_penetration_has_no_internal_contradiction():
    html = render_html(
        _result(domestic_supply=0.576, unmeasured_weight=0.091),
        {"CHN": 0.18},
    )
    assert "How the domestic share is measured." in html
    assert "Agriculture and mining lack an import penetration measure." in html
    assert "9.1%" in html
    assert "No import penetration layer" not in html


def test_report_without_penetration_states_upper_bound_consistently():
    html = render_html(_result(domestic_supply=0.0), {"CHN": 0.30})
    assert "Upper bound (penetration disabled)." in html
    assert "No import penetration layer applied in this run." in html
    assert "How the domestic share is measured." not in html


def test_per_category_sorts_worst_first_escapes_html_and_caps_rows():
    per_item = {}
    labels = {}
    for idx in range(MAX_CATEGORY_ROWS + 5):
        code = f"ITEM{idx:02d}"
        unres = idx / 100.0
        node = TraceNode("090121", "USA", 1.0, "market", Grade.MEASURED)
        per_item[code] = TraceResult(
            product=code,
            hs6="090121",
            market="USA",
            year=2023,
            origins={"BRA": 1.0 - unres},
            unresolved=unres,
            root=node,
        )
        labels[code] = f"Item <{idx}> & co"
    res = _result(domestic_supply=0.5)
    res.per_item = per_item
    html = render_html(res, {}, item_labels=labels)
    assert "5 row(s) omitted below the cap." in html
    assert "&lt;29&gt; &amp; co" in html
    assert "<script>" not in html


def test_report_renders_rdv_decomposition_and_foreign_concentration():
    # origins["USA"] = 0.55 vs domestic_supply = 0.50 -> RDV = 0.05 (5.0%).
    res = _result(domestic_supply=0.50, unmeasured_weight=0.091)
    html = render_html(res, {"CHN": 0.22, "MEX": 0.18})
    assert "Exact goods-spending decomposition:" in html
    assert "5.0% returned domestic value added" in html
    assert "Foreign supply concentration" in html
    assert "Foreign HHI (10,000-point scale)" in html
    assert "DOJ/FTC 2023 concentration tier:" in html
    assert "—" not in html

