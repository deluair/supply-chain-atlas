"""Mathematical invariants, concentration bounds, Leontief cross-checks, and bug regressions."""

from __future__ import annotations

import csv
import json
import random
from pathlib import Path

import httpx
import pytest
from typer.testing import CliRunner

from atlas.absorption import ConstantAbsorption
from atlas.basket import Basket, BasketItem, aggregate, weights
from atlas.cli import app
from atlas.evidence import Grade
from atlas.llm.ox import _extract_json, _normalise, audit
from atlas.metrics import (
    chokepoint_exposure,
    chokepoint_ranking,
    concentration_metrics,
    entrepot_comparison,
    leontief_equilibrium,
)
from atlas.penetration import Penetration, PenetrationTable
from atlas.provenance import ProvenanceTracer
from atlas.recipe import Component, Recipe, index_by_hs6, load_all
from atlas.reference import REF_DIR, m49_to_iso3, m49_to_name
from atlas.sources.base import ImportShare
from atlas.sources.bls import BlsCeProvider
from atlas.sources.census import CensusProvider
from atlas.sources.comtrade import ComtradeProvider

REPO = Path(__file__).resolve().parents[1]
RECIPES = load_all(REPO / "data" / "recipes")
runner = CliRunner()


class _FakeProvider:
    def __init__(self, table: dict[tuple[str, str], list[tuple[str, float]]]):
        self.table = table

    def import_shares(self, reporter_iso3: str, hs6: str, year: int) -> list[ImportShare]:
        rows = self.table.get((reporter_iso3, hs6), [])
        return [
            ImportShare(partner_m49=0, partner_iso3=p, value_usd=s * 100.0, share=s)
            for p, s in rows
        ]


# ---------------------------------------------------------------------------
# 1. Sharp distribution-free HHI & Hill-number bounds under unresolved weight
# ---------------------------------------------------------------------------


def test_hhi_sharp_bounds_hold_across_random_simplex_completions():
    """Every feasible allocation of unresolved mass u must lie in [hhi_lower, hhi_upper]."""
    rng = random.Random(20261225)
    for _ in range(80):
        k = rng.randint(1, 10)
        u = rng.uniform(0.0, 0.45)
        raw = [rng.random() + 0.01 for _ in range(k)]
        scale = (1.0 - u) / sum(raw)
        origins = {f"C{i:02d}": v * scale for i, v in enumerate(raw)}

        prof = concentration_metrics(origins, u)
        assert 0.0 <= prof.hhi_lower <= prof.hhi_conditional + 1e-12
        assert prof.hhi_conditional <= prof.hhi_upper + 1e-12 <= 1.0 + 1e-12
        assert prof.effective_suppliers_lower <= prof.effective_suppliers_conditional + 1e-9
        assert prof.effective_suppliers_conditional <= prof.effective_suppliers_shannon + 1e-9
        assert prof.effective_suppliers_shannon <= prof.n_origins + 1e-9
        assert prof.cr1_lower <= prof.cr1_upper <= 1.0 + 1e-12
        assert prof.cr3_lower <= prof.cr3_upper <= 1.0 + 1e-12

        # Draw 15 random feasible completions of unresolved mass across existing + new nodes.
        for _ in range(15):
            extra_n = rng.randint(1, 6)
            draws = [rng.random() for _ in range(k + extra_n)]
            dsum = sum(draws)
            completed = [origins[f"C{i:02d}"] + u * draws[i] / dsum for i in range(k)]
            completed += [u * draws[k + j] / dsum for j in range(extra_n)]
            hhi_true = sum(p * p for p in completed)
            assert prof.hhi_lower - 1e-12 <= hhi_true <= prof.hhi_upper + 1e-12


def test_concentration_tiers_and_ambiguous_boundary():
    # Exact threshold boundaries: 1,000 moderate, 1,800 highly concentrated.
    unconc = concentration_metrics({f"C{i:02d}": 0.05 for i in range(20)}, 0.0)
    assert unconc.hhi_lower_10k == pytest.approx(500.0)
    assert unconc.tier == "unconcentrated"

    high = concentration_metrics({"CHN": 0.60, "TWN": 0.40}, 0.0)
    assert high.hhi_lower_10k == pytest.approx(5200.0)
    assert high.tier == "highly_concentrated"

    # Unresolved straddling the 1,800 boundary must be flagged "ambiguous".
    # Lower = 0.40^2 + 0.05^2*4 = 0.1700 (1700), Upper = 0.17 + 2*0.40*0.40 + 0.16 = 0.65 (6500).
    straddle = concentration_metrics(
        {"A": 0.40, "B": 0.05, "C": 0.05, "D": 0.05, "E": 0.05}, 0.40
    )
    assert straddle.hhi_lower_10k < 1800.0 < straddle.hhi_upper_10k
    assert straddle.tier == "ambiguous"

    # Zero foreign exposure when excluding domestic market on a 100% domestic basket.
    none_prof = concentration_metrics({"USA": 1.0}, 0.0, exclude_iso3="USA")
    assert none_prof.tier == "no_exposure"
    assert none_prof.hhi_lower == 0.0


def test_committed_traces_and_export_concentration_invariants():
    phone = json.loads((REPO / "docs" / "trace-smartphone.json").read_text())
    p_prof = concentration_metrics(phone["origins"], phone["unresolved"])
    assert p_prof.tier == "highly_concentrated"
    assert p_prof.hhi_lower_10k == pytest.approx(2486.0, abs=2.0)
    assert p_prof.hhi_upper_10k == pytest.approx(2669.0, abs=2.0)

    coffee = json.loads((REPO / "docs" / "trace-roasted-coffee.json").read_text())
    c_prof = concentration_metrics(coffee["origins"], coffee["unresolved"])
    assert c_prof.tier == "moderately_concentrated"
    assert 1080.0 < c_prof.hhi_lower_10k < c_prof.hhi_upper_10k < 1140.0

    shirt = json.loads((REPO / "docs" / "trace-cotton-tshirt.json").read_text())
    s_prof = concentration_metrics(shirt["origins"], shirt["unresolved"])
    assert s_prof.tier == "unconcentrated"
    assert s_prof.hhi_upper_10k < 800.0

    exp = json.loads((REPO / "data" / "basket" / "tradeweave_export.json").read_text())
    rec = {c["iso3"]: c["recursive_share"] for c in exp["countries"]}
    hop = {c["iso3"]: c["one_hop_share"] for c in exp["countries"]}
    b_prof = concentration_metrics(rec, exp["headline"]["unresolved"], exclude_iso3="USA")
    assert b_prof.tier == "unconcentrated"
    assert 730.0 < b_prof.hhi_lower_10k < b_prof.hhi_upper_10k < 810.0

    ent = entrepot_comparison(rec, hop, market="USA")
    assert ent.l1_distance == pytest.approx(0.0757, abs=0.001)
    assert ent.top_hidden_upstream(1)[0][0] == "CHN"
    assert ent.top_entrepot_overstated(1)[0][0] == "MEX"


# ---------------------------------------------------------------------------
# 2. Chokepoint transit exposure vs. value-added exposure
# ---------------------------------------------------------------------------


def test_chokepoint_exposure_separates_transit_from_value_added_without_double_count():
    prov = _FakeProvider(
        {
            ("USA", "090121"): [("CHE", 0.6), ("CAN", 0.4)],
            ("CHE", "090111"): [("BRA", 0.7), ("COL", 0.3)],
            ("CAN", "090111"): [("COL", 1.0)],
        }
    )
    tracer = ProvenanceTracer(
        prov, index_by_hs6(RECIPES), absorption=ConstantAbsorption(0.3), max_depth=3
    )
    res = tracer.trace(RECIPES["roasted-coffee"], market="USA")
    res.check_tree_conservation()

    # Switzerland adds 40% of 60% = 24% VA, yet 60% of US coffee transits through it (2.5x).
    assert res.origins["CHE"] == pytest.approx(0.24)
    assert chokepoint_exposure(res.root, "CHE") == pytest.approx(0.60)
    ranking = {r.iso3: r for r in chokepoint_ranking(res, top=10)}
    assert ranking["CHE"].transit_leverage == pytest.approx(2.5)
    assert ranking["BRA"].transit_leverage == pytest.approx(1.0)

    # Every country must satisfy origins[c] <= chokepoint_exposure(c) <= 1.0.
    for iso, va in res.origins.items():
        cp = chokepoint_exposure(res.root, iso)
        assert va - 1e-12 <= cp <= 1.0 + 1e-12


def test_chokepoint_exposure_counts_tail_partners_and_never_double_counts_nested():
    # Nested visit: USA <- CHE <- DEU <- CHE (cycle guard fires at depth 2).
    # Plus a tail partner ("BRA") under max_partners=1.
    bare = Recipe(slug="widget", name="Widget", hs6="847989", components=[])
    prov = _FakeProvider(
        {
            ("USA", "847989"): [("CHE", 0.8), ("BRA", 0.2)],
            ("CHE", "847989"): [("DEU", 1.0)],
            ("DEU", "847989"): [("CHE", 1.0)],
        }
    )
    tracer = ProvenanceTracer(
        prov, {}, absorption=ConstantAbsorption(0.5), max_depth=5, max_partners=1
    )
    res = tracer.trace(bare, market="USA")
    res.check_tree_conservation()

    # CHE appears at depth 0 (weight 0.8) and again under DEU; must NOT double-count above 0.8.
    assert chokepoint_exposure(res.root, "CHE") == pytest.approx(0.8)
    # Tail partner BRA must be visible in chokepoint exposure too.
    assert chokepoint_exposure(res.root, "BRA") == pytest.approx(0.2)
    assert res.origins["BRA"] == pytest.approx(0.2)


# ---------------------------------------------------------------------------
# 3. Exact Leontief equilibrium (I - A) X = B & walk convergence
# ---------------------------------------------------------------------------


def test_leontief_equilibrium_matches_closed_form_on_cyclic_network():
    """2-country cycle USA <- A <-> B with foreign share f=0.4 has exact solution (5/7, 2/7)."""
    prov = _FakeProvider(
        {
            ("USA", "847989"): [("AAA", 1.0)],
            ("AAA", "847989"): [("BBB", 1.0)],
            ("BBB", "847989"): [("AAA", 1.0)],
        }
    )
    eq = leontief_equilibrium(
        "847989", "USA", prov, {}, absorption=ConstantAbsorption(0.4)
    )
    eq.check_conservation()
    assert eq.origins["AAA"] == pytest.approx(5.0 / 7.0, abs=1e-12)
    assert eq.origins["BBB"] == pytest.approx(2.0 / 7.0, abs=1e-12)
    assert eq.unresolved == pytest.approx(0.0, abs=1e-12)
    assert eq.max_row_sum == pytest.approx(0.4)


def test_leontief_equilibrium_matches_deep_acyclic_walk_and_proves_monotone_convergence():
    # Multi-stage garment chain with US cotton returning home (RDV).
    prov = _FakeProvider(
        {
            ("USA", "610910"): [("BGD", 0.6), ("HND", 0.4)],
            ("BGD", "600622"): [("CHN", 0.7), ("IND", 0.3)],
            ("HND", "600622"): [("USA", 0.8), ("MEX", 0.2)],
            ("CHN", "520512"): [("IND", 0.5), ("VNM", 0.5)],
            ("IND", "520512"): [("IND", 0.0), ("PAK", 1.0)],
            ("USA", "520512"): [("MEX", 1.0)],
            ("MEX", "520512"): [("USA", 1.0)],
            ("VNM", "520100"): [("USA", 0.6), ("BRA", 0.4)],
            ("PAK", "520100"): [("USA", 0.5), ("BRA", 0.5)],
            ("MEX", "520100"): [("USA", 1.0)],
        }
    )
    by_hs6 = index_by_hs6(RECIPES)
    abs_m = ConstantAbsorption(0.3)

    eq = leontief_equilibrium("610910", "USA", prov, by_hs6, absorption=abs_m)
    eq.check_conservation()

    # Exact match when depth exceeds chain length (4 stages) and min_weight=0.
    deep = ProvenanceTracer(
        prov, by_hs6, absorption=abs_m, max_depth=8, min_weight=0.0, max_partners=50
    ).trace(RECIPES["cotton-tshirt"], market="USA")
    deep.check_tree_conservation()

    for iso in set(eq.origins) | set(deep.origins):
        assert deep.origins.get(iso, 0.0) == pytest.approx(
            eq.origins.get(iso, 0.0), abs=1e-12
        )
    assert deep.unresolved == pytest.approx(eq.unresolved, abs=1e-12)

    # Monotone convergence from below across depths 1 -> 2 -> 3 -> 5.
    prev_resolved = 0.0
    for d in (1, 2, 3, 5):
        tr = ProvenanceTracer(
            prov, by_hs6, absorption=abs_m, max_depth=d, min_weight=0.0, max_partners=50
        ).trace(RECIPES["cotton-tshirt"], market="USA")
        tr.check_tree_conservation()
        assert tr.resolved >= prev_resolved - 1e-12
        for iso, val in tr.origins.items():
            assert val <= eq.origins.get(iso, 0.0) + 1e-12
        prev_resolved = tr.resolved


def test_leontief_rejects_singular_zero_value_added_cycle():
    prov = _FakeProvider(
        {
            ("USA", "847989"): [("AAA", 1.0)],
            ("AAA", "847989"): [("BBB", 1.0)],
            ("BBB", "847989"): [("AAA", 1.0)],
        }
    )
    with pytest.raises(ValueError, match="singular"):
        leontief_equilibrium(
            "847989", "USA", prov, {}, absorption=ConstantAbsorption(1.0)
        )


# ---------------------------------------------------------------------------
# 4. Bug-fix regressions across provenance, reference, penetration, basket,
#    recipes, providers, ox, and CLI
# ---------------------------------------------------------------------------


def test_real_non_terminal_cycle_books_cycle_weight_as_unresolved():
    """Weight hitting the path cycle guard must become unresolved, not domestic VA."""
    bare = Recipe(slug="machinery", name="Machinery", hs6="847989", components=[])
    prov = _FakeProvider(
        {
            ("USA", "847989"): [("CHE", 1.0)],
            ("CHE", "847989"): [("CAN", 1.0)],
            ("CAN", "847989"): [("CHE", 1.0)],
        }
    )
    tracer = ProvenanceTracer(
        prov, {}, absorption=ConstantAbsorption(0.4), max_depth=8
    )
    res = tracer.trace(bare, market="USA")
    res.check_conservation()
    res.check_tree_conservation()

    # Depth 0: CHE keeps 0.60, forwards 0.40.
    # Depth 1: CAN keeps 0.40 * 0.60 = 0.24, forwards 0.16.
    # Depth 2: CHE is already on path -> cycle guard books 0.16 as unresolved!
    assert res.origins["CHE"] == pytest.approx(0.60)
    assert res.origins["CAN"] == pytest.approx(0.24)
    assert res.unresolved == pytest.approx(0.16)


def test_tree_conservation_holds_with_min_weight_cutoffs_and_gaps():
    recipe = Recipe(
        slug="multi",
        name="Multi",
        hs6="851713",
        assembly_value_share=0.20,
        components=[
            Component(hs6="854231", name="Big", value_share=0.799),
            Component(hs6="850760", name="Tiny", value_share=0.001),
        ],
    )
    prov = _FakeProvider(
        {
            ("USA", "851713"): [("CHN", 0.80), ("VNM", 0.0005)],  # 0.1995 unresolvable
            ("CHN", "854231"): [("TWN", 0.90), ("KOR", 0.05), ("JPN", 0.05)],
        }
    )
    tracer = ProvenanceTracer(
        prov,
        {recipe.hs6: recipe},
        absorption=ConstantAbsorption(0.3),
        max_depth=3,
        min_weight=0.002,
        max_partners=2,
    )
    res = tracer.trace(recipe, market="USA")
    res.check_conservation()
    res.check_tree_conservation()


def test_provider_invalid_shares_rejected():
    bare = Recipe(slug="bad", name="Bad", hs6="847989", components=[])
    bad_sum = _FakeProvider({("USA", "847989"): [("CHN", 0.7), ("MEX", 0.6)]})
    with pytest.raises(ValueError, match="sum to"):
        ProvenanceTracer(bad_sum, {}).trace(bare)

    neg_share = _FakeProvider({("USA", "847989"): [("CHN", -0.1), ("MEX", 1.0)]})
    with pytest.raises(ValueError, match="invalid import share"):
        ProvenanceTracer(neg_share, {}).trace(bare)


def test_reference_data_has_zero_mojibake_and_excludes_regional_aggregates():
    names = m49_to_name()
    assert names[384] == "Côte d'Ivoire"
    assert names[531] == "Curaçao"
    assert names[652] == "Saint Barthélemy"
    assert names[792] == "Türkiye"

    with open(REF_DIR / "countries_m49.csv", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            assert "Ã" not in row["name"], f"mojibake in countries_m49.csv: {row}"

    exp = json.loads((REPO / "data" / "basket" / "tradeweave_export.json").read_text())
    by_iso = {c["iso3"]: c["name"] for c in exp["countries"]}
    assert by_iso["CIV"] == "Côte d'Ivoire"
    assert by_iso["CUW"] == "Curaçao"
    assert by_iso["BLM"] == "Saint Barthélemy"
    assert by_iso["TUR"] == "Türkiye"

    iso_map = m49_to_iso3()
    assert 697 not in iso_map  # Europe EFTA, nes (R20)
    assert 711 not in iso_map  # Southern African Customs Union (ZA1)
    assert iso_map[490] == "TWN"


def test_penetration_skips_trade_calls_when_shipments_absent_and_canonicalizes_cache():
    trade_calls: list[str] = []

    class _SpyCensus:
        def shipments(self, year: int) -> dict[str, float]:
            return {"324110": 1000.0}

        def trade(self, naics: str, year: int) -> tuple[float, float]:
            trade_calls.append(naics)
            return (100.0, 0.0) if naics == "324110" else (0.0, 0.0)

    table = PenetrationTable(_SpyCensus(), year=2023)
    # Agriculture (NAICS 11) has no AIES shipments: must trigger ZERO trade calls.
    assert table.for_naics("111331") is None
    assert trade_calls == []

    # Punctuated duplicate lookup must reuse canonical cache entry.
    p1 = table.for_naics("324110")
    p2 = table.for_naics(" 324-110 ")
    assert p1 == p2
    assert trade_calls == ["324110"]


def test_basket_four_way_kww_decomposition_and_input_validation():
    b = Basket(
        year=2024,
        market="usa",  # lower-case normalized to USA
        items=[
            BasketItem(
                item_code="A",
                label="a",
                branch="X",
                is_goods=True,
                hs6="610910",
                mapping_note="tshirt mapping",
            )
        ],
    )
    assert b.market == "USA"

    class _StubPen:
        def for_naics(self, naics):
            return Penetration(value=0.4, raw=0.4, naics="3152", grade=Grade.DERIVED)

    prov = _FakeProvider({("USA", "610910"): [("HND", 1.0)], ("HND", "600622"): [("USA", 1.0)]})
    tracer = ProvenanceTracer(prov, index_by_hs6(RECIPES), max_depth=2)
    res = aggregate(
        b, {"A": 100.0, "TOTALEXP": 1000.0}, tracer, index_by_hs6(RECIPES), penetration=_StubPen()
    )
    res.check_conservation()
    assert res.domestic_supply == pytest.approx(0.60)
    assert res.returned_domestic_value_added > 0.0
    assert (
        res.domestic_supply
        + res.returned_domestic_value_added
        + res.foreign_share_of_goods
        + res.unresolved
    ) == pytest.approx(1.0)

    # Duplicate item codes rejected.
    with pytest.raises(ValueError, match="duplicate item_code"):
        Basket(
            year=2024,
            market="USA",
            items=[
                BasketItem(
                    item_code="DUP", label="a", branch="X", is_goods=True,
                    hs6="090121", mapping_note="m",
                ),
                BasketItem(
                    item_code="DUP", label="b", branch="X", is_goods=True,
                    hs6="090121", mapping_note="m",
                ),
            ],
        )

    # Negative expenditure rejected.
    with pytest.raises(ValueError, match="invalid mean expenditure"):
        weights(b, {"A": -5.0})

    # Missing or non-positive TOTALEXP rejected.
    with pytest.raises(ValueError, match="TOTALEXP"):
        aggregate(b, {"A": 10.0}, tracer, {})
    with pytest.raises(ValueError, match="TOTALEXP"):
        aggregate(b, {"A": 10.0, "TOTALEXP": 0.0}, tracer, {})


def test_recipe_validation_and_bare_recipe_has_no_spurious_warnings():
    with pytest.raises(ValueError, match="6 digits"):
        Recipe(slug="bad", name="Bad", hs6="12345")

    bare = Recipe(slug="bare", name="Bare", hs6="090121", components=[])
    assert bare.consistency_warnings() == []

    self_ref = Recipe(
        slug="self",
        name="Self",
        hs6="850760",
        assembly_value_share=0.5,
        components=[Component(hs6="850760", name="Same", value_share=0.5)],
    )
    assert any("matches the finished product" in w for w in self_ref.consistency_warnings())


def test_providers_handle_suppression_flags_and_non_finite_values(tmp_path, monkeypatch):
    # CensusProvider skips disclosure/suppression flags D, S, X, N.
    monkeypatch.delenv("CENSUS_API_KEY", raising=False)
    monkeypatch.setattr("atlas.env._default_env_paths", lambda: ())
    (tmp_path / "aies_basic_2023.json").write_text(
        json.dumps(
            [
                ["NAICS", "RCPT_TOT_VAL", "YEAR", "us"],
                ["324110", "500", "2023", "1"],
                ["311111", "D", "2023", "1"],
                ["311119", "S", "2023", "1"],
                ["311211", "N", "2023", "1"],
            ]
        )
    )
    assert CensusProvider(cache_dir=tmp_path).shipments(2023) == {
        "324110": pytest.approx(500_000.0)
    }

    # BlsCeProvider omits "-" suppressed values without raising ValueError.
    def fake_post(url, json, timeout):
        return httpx.Response(
            200,
            request=httpx.Request("POST", url),
            json={
                "status": "REQUEST_SUCCEEDED",
                "Results": {
                    "series": [
                        {
                            "seriesID": "CXUSUPPLB1101M",
                            "data": [{"year": "2024", "period": "A01", "value": "-"}],
                        },
                        {
                            "seriesID": "CXUOKLB1101M",
                            "data": [{"year": "2024", "period": "A01", "value": "42.0"}],
                        },
                    ]
                },
            },
        )

    monkeypatch.setattr(httpx, "post", fake_post)
    bls = BlsCeProvider(cache_dir=tmp_path / "bls")
    bls._last_call = -10.0
    assert bls.annual_means(["SUPP", "OK"], 2024) == {"OK": pytest.approx(42.0)}

    # ComtradeProvider ignores NaN/inf and treats regional aggregate 697 (R20) as unresolved.
    ct_dir = tmp_path / "ct"
    ct_dir.mkdir()
    (ct_dir / "842_854231_2023.json").write_text(
        json.dumps(
            {
                "data": [
                    {"partnerCode": 490, "cmdCode": "854231", "primaryValue": 60.0},
                    {"partnerCode": 697, "cmdCode": "854231", "primaryValue": 40.0},
                    {"partnerCode": 251, "cmdCode": "854231", "primaryValue": "NaN"},
                ]
            }
        )
    )
    shares = ComtradeProvider(cache_dir=ct_dir).import_shares("USA", "854231", 2023)
    assert len(shares) == 1
    assert shares[0].partner_iso3 == "TWN"
    assert shares[0].share == pytest.approx(0.60)


def test_ox_normalise_and_extract_json_edge_cases():
    # Preamble containing non-JSON braces must not break extraction.
    reply = 'Using {HS2022} taxonomy: {"slug": "cup", "hs6": "691200", "components": []}'
    assert _extract_json(reply)["slug"] == "cup"

    # assembly_value_share percent strings are normalised cleanly.
    norm = _normalise(
        {
            "name": "Kettle",
            "hs6": "851679",
            "assembly_value_share": "30%",
            "components": [{"hs6": "722020", "name": "steel", "value_share": "70%"}],
        }
    )
    assert norm["assembly_value_share"] == pytest.approx(0.30)

    # Duplicate components and non-positive value_share are flagged by audit.
    notes = audit(
        {
            "slug": "x",
            "name": "X",
            "hs6": "851713",
            "assembly_value_share": 0.2,
            "components": [
                {"hs6": "854231", "name": "c1", "value_share": 0.4},
                {"hs6": "854231", "name": "c2", "value_share": 0.4},
                {"hs6": "850760", "name": "bad", "value_share": 0.0},
            ],
        }
    )
    assert any("duplicate component HS6" in n for n in notes)
    assert any("invalid value_share" in n for n in notes)


def test_cli_risk_command_runs_offline_on_committed_artifacts():
    for rel in (
        "docs/trace-smartphone.json",
        "docs/trace-roasted-coffee.json",
        "data/basket/tradeweave_export.json",
    ):
        res = runner.invoke(app, ["risk", str(REPO / rel)])
        assert res.exit_code == 0, res.stdout
        assert "HHI" in res.stdout

    missing = runner.invoke(app, ["risk", str(REPO / "does-not-exist.json")])
    assert missing.exit_code == 1


def test_standalone_curated_recipe_is_honored_without_preregistration():
    """Passing a curated Recipe directly to trace() must use its BOM even if recipes_by_hs6={}."""
    prov = _FakeProvider(
        {
            ("USA", "090121"): [("CHE", 1.0)],
            ("CHE", "090111"): [("BRA", 1.0)],
        }
    )
    res = ProvenanceTracer(prov, {}, absorption=ConstantAbsorption(0.3)).trace(
        RECIPES["roasted-coffee"], market="USA"
    )
    res.check_conservation()
    res.check_tree_conservation()
    assert res.origins["CHE"] == pytest.approx(0.40)
    assert res.origins["BRA"] == pytest.approx(0.60)


def test_cli_trace_json_emits_strict_json_when_fully_unresolved(tmp_path, monkeypatch):
    """Unresolved=1.0 produces infinite N_eff upper bound, which must serialize as null."""
    class _EmptyProvider:
        def import_shares(self, reporter_iso3: str, hs6: str, year: int):
            return []

    monkeypatch.setattr("atlas.cli.ComtradeProvider", _EmptyProvider)
    out = tmp_path / "empty_trace.json"
    res = runner.invoke(app, ["trace", "roasted-coffee", "--no-tree", "--json", str(out)])
    assert res.exit_code == 0, res.stdout
    raw = out.read_text(encoding="utf-8")
    assert "Infinity" not in raw
    parsed = json.loads(raw)
    assert parsed["unresolved"] == pytest.approx(1.0)
    assert parsed["concentration"]["effective_suppliers_upper"] is None
