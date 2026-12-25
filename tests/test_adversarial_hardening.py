"""Adversarial, property-based, and boundary-condition hardening tests."""

from __future__ import annotations

import json
import math
import random
from pathlib import Path

import pytest
from typer.testing import CliRunner

from atlas.absorption import ConstantAbsorption, Split
from atlas.basket import Basket, BasketItem, BasketResult, aggregate, load_basket, one_hop
from atlas.cli import app
from atlas.env import get_env
from atlas.evidence import Grade
from atlas.llm.agent import check_command
from atlas.llm.ox import _extract_json, _normalise, _parse_share, audit
from atlas.metrics import (
    LeontiefResult,
    chokepoint_exposure,
    chokepoint_ranking,
    concentration_metrics,
    entrepot_comparison,
    leontief_equilibrium,
)
from atlas.provenance import ProvenanceTracer, TraceNode, TraceResult
from atlas.recipe import Component, Recipe, index_by_hs6, load_all, load_recipe
from atlas.sources.base import ImportShare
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


def test_conservation_gates_reject_nan_and_inf_across_all_result_types():
    """IEEE-754 NaN comparisons evaluate False; conservation gates must still fail."""
    bad_root = TraceNode("090121", "USA", float("nan"), "market", Grade.MEASURED)
    nan_trace = TraceResult(
        product="Bad",
        hs6="090121",
        market="USA",
        year=2023,
        origins={"BRA": float("nan")},
        unresolved=0.0,
        root=bad_root,
    )
    with pytest.raises(AssertionError, match="non-finite"):
        nan_trace.check_conservation()
    with pytest.raises(AssertionError, match="invalid tree node"):
        nan_trace.check_tree_conservation()

    inf_trace = TraceResult(
        product="Inf",
        hs6="090121",
        market="USA",
        year=2023,
        origins={"BRA": 1.0},
        unresolved=float("inf"),
        root=TraceNode("090121", "USA", 1.0, "market", Grade.MEASURED, domestic_weight=1.0),
    )
    with pytest.raises(AssertionError, match="non-finite"):
        inf_trace.check_conservation()

    nan_basket = BasketResult(
        year=2024,
        market="USA",
        origins={"CHN": float("nan")},
        unresolved=0.0,
        per_item={},
        goods_share_of_total=0.3,
        foreign_share_of_goods=float("nan"),
        foreign_share_of_budget=float("nan"),
        domestic_supply=0.0,
    )
    with pytest.raises(AssertionError):
        nan_basket.check_conservation()

    nan_leontief = LeontiefResult(
        hs6="090121",
        market="USA",
        year=2023,
        origins={"BRA": 1.0},
        unresolved=float("nan"),
        states_count=1,
        max_row_sum=0.0,
    )
    with pytest.raises(AssertionError, match="invalid Leontief unresolved"):
        nan_leontief.check_conservation()


def test_concentration_metrics_preserves_ordering_under_rounded_simplex_drift():
    """Rounded JSON exports within tol=1e-3 must never invert HHI or N_eff bounds."""
    # Explicit boundary regressions where unnormalized sums previously inverted bounds.
    for origins, u in (
        ({"AAA": 0.9992}, 0.0),
        ({"AAA": 0.5004, "BBB": 0.5004}, 0.0),
        ({"AAA": 0.4996, "BBB": 0.4996}, 0.0),
    ):
        prof = concentration_metrics(origins, u)
        assert 0.0 <= prof.hhi_lower <= prof.hhi_conditional <= prof.hhi_upper <= 1.0
        assert (
            prof.effective_suppliers_lower
            <= prof.effective_suppliers_conditional
            <= prof.effective_suppliers_upper
        )
        assert prof.effective_suppliers_conditional <= prof.effective_suppliers_shannon + 1e-12
        assert prof.effective_suppliers_shannon <= prof.n_origins + 1e-12

    # Fully unresolved edge case.
    all_u = concentration_metrics({}, 1.0)
    assert all_u.tier == "ambiguous"
    assert all_u.hhi_lower == 0.0
    assert all_u.hhi_upper == 1.0
    assert all_u.effective_suppliers_lower == pytest.approx(1.0)
    assert math.isinf(all_u.effective_suppliers_upper)

    # Randomized rounded-to-4-decimals share vectors.
    rng = random.Random(2026122501)
    for _ in range(50):
        k = rng.randint(1, 12)
        u = rng.uniform(0.0, 0.3)
        raw = [rng.random() + 0.05 for _ in range(k)]
        scale = (1.0 - u) / sum(raw)
        rounded = {f"C{i:02d}": round(v * scale, 4) for i, v in enumerate(raw)}
        u_r = round(u, 4)
        if abs(sum(rounded.values()) + u_r - 1.0) > 1e-3:
            continue
        prof = concentration_metrics(rounded, u_r)
        assert 0.0 <= prof.hhi_lower <= prof.hhi_conditional <= prof.hhi_upper <= 1.0
        assert (
            prof.effective_suppliers_lower
            <= prof.effective_suppliers_conditional
            <= prof.effective_suppliers_upper
        )
        assert prof.effective_suppliers_conditional <= prof.effective_suppliers_shannon + 1e-12
        assert prof.effective_suppliers_shannon <= prof.n_origins + 1e-12


def test_tracer_merges_duplicate_and_unsorted_mixed_case_partners_and_honors_override_recipe():
    """Provider rows that are unsorted, mixed-case, or duplicated must still trace cleanly."""
    # Unsorted with duplicate CHE ("che" + "CHE" = 0.90) after smaller " bra " (0.10).
    # With max_partners=1, CHE MUST be expanded as head and BRA relegated to tail.
    prov = _FakeProvider(
        {
            ("USA", "847989"): [(" bra ", 0.10), ("che", 0.45), ("CHE", 0.45)],
            ("CHE", "847989"): [("deu", 1.0)],
            ("DEU", "847989"): [(" che ", 1.0)],  # mixed-case cycle back to CHE
        }
    )
    bare = Recipe(slug="widget", name="Widget", hs6="847989", components=[])
    tracer = ProvenanceTracer(
        prov, {}, absorption=ConstantAbsorption(0.5), max_depth=5, max_partners=1
    )
    res = tracer.trace(bare, market=" usa ")
    res.check_conservation()
    res.check_tree_conservation()

    assert res.market == "USA"
    assert set(res.origins) == {"CHE", "DEU", "BRA"}
    # CHE head: 0.90 * 0.5 = 0.45; DEU: 0.45 * 0.5 = 0.225; cycle back to CHE: 0.225 unresolved.
    assert res.origins["CHE"] == pytest.approx(0.45)
    assert res.origins["DEU"] == pytest.approx(0.225)
    assert res.origins["BRA"] == pytest.approx(0.10)
    assert res.unresolved == pytest.approx(0.225)
    assert chokepoint_exposure(res.root, "che") == pytest.approx(0.90)
    assert chokepoint_exposure(res.root, "bra") == pytest.approx(0.10)

    ranked = {r.iso3: r for r in chokepoint_ranking(res, top=10)}
    assert ranked["CHE"].transit_leverage == pytest.approx(2.0)
    assert ranked["BRA"].transit_leverage == pytest.approx(1.0)

    # Custom curated recipe for an HS6 already present in recipes_by_hs6 must be honored.
    custom_coffee = Recipe(
        slug="custom-coffee",
        name="Custom roasted coffee",
        hs6="090121",
        assembly_value_share=0.55,
        components=[
            Component(hs6="090111", name="Green coffee", value_share=0.45, terminal=True)
        ],
    )
    coffee_prov = _FakeProvider(
        {("USA", "090121"): [("CHE", 1.0)], ("CHE", "090111"): [("BRA", 1.0)]}
    )
    coffee_res = ProvenanceTracer(
        coffee_prov, index_by_hs6(RECIPES), absorption=ConstantAbsorption(0.3)
    ).trace(custom_coffee, market="USA")
    coffee_res.check_tree_conservation()
    assert coffee_res.origins["CHE"] == pytest.approx(0.55)
    assert coffee_res.origins["BRA"] == pytest.approx(0.45)


def test_comtrade_consolidates_historical_m49_codes_and_strips_inputs(tmp_path):
    """Historical M49 duplicates (276 & 280 -> DEU) must consolidate to canonical M49 276."""
    (tmp_path / "842_854231_2023.json").write_text(
        json.dumps(
            {
                "data": [
                    {"partnerCode": 280, "cmdCode": "854231", "primaryValue": 30.0},
                    {"partnerCode": 276, "cmdCode": "854231", "primaryValue": 50.0},
                    {"partnerCode": 697, "cmdCode": "854231", "primaryValue": 20.0},
                ]
            }
        ),
        encoding="utf-8",
    )
    shares = ComtradeProvider(cache_dir=tmp_path).import_shares(" usa ", " 854231 ", 2023)
    assert len(shares) == 1
    assert shares[0].partner_iso3 == "DEU"
    assert shares[0].partner_m49 == 276
    assert shares[0].value_usd == pytest.approx(80.0)
    assert shares[0].share == pytest.approx(0.80)


def test_leontief_and_entrepot_adversarial_inputs_and_permutation_invariance():
    """Leontief and entrepot analytics reject invalid inputs and remain order-invariant."""
    prov = _FakeProvider({("USA", "847989"): [("AAA", 1.0)], ("AAA", "847989"): [("AAA", 1.0)]})
    with pytest.raises(ValueError, match="max_states"):
        leontief_equilibrium("847989", "USA", prov, {}, max_states=0)
    with pytest.raises(ValueError, match="6 digits"):
        leontief_equilibrium("8479", "USA", prov, {})
    with pytest.raises(ValueError, match="non-empty"):
        leontief_equilibrium("847989", "   ", prov, {})
    with pytest.raises(ValueError, match="singular"):
        leontief_equilibrium("847989", "USA", prov, {}, absorption=ConstantAbsorption(1.0))

    class _BadAbsorption:
        def split(self, iso3: str, hs6: str) -> Split:
            return Split(foreign_share=float("nan"), domestic_share=float("nan"),
                         grade=Grade.ESTIMATED, basis="bad")

    with pytest.raises(ValueError, match="invalid domestic_share"):
        leontief_equilibrium("847989", "USA", prov, {}, absorption=_BadAbsorption())
    with pytest.raises(ValueError, match="invalid domestic_share"):
        ProvenanceTracer(prov, {}, absorption=_BadAbsorption()).trace(
            Recipe(slug="x", name="X", hs6="847989", components=[])
        )

    # Entrepot comparison accumulates mixed-case keys and rejects non-finite/negative shares.
    ent = entrepot_comparison(
        {"chn": 0.15, "CHN": 0.10, "mex": 0.10, "usa": 0.65},
        {"CHN": 0.15, "MEX": 0.20},
        market="USA",
    )
    assert ent.gaps["CHN"] == pytest.approx(0.10)
    assert ent.gaps["MEX"] == pytest.approx(-0.10)
    assert ent.l1_distance == pytest.approx(2.0 * ent.total_variation)
    assert ent.l1_distance == pytest.approx(
        ent.total_upstream_hidden + ent.total_entrepot_overstatement
    )
    with pytest.raises(ValueError, match="invalid recursive share"):
        entrepot_comparison({"CHN": float("nan")}, {"CHN": 0.5})
    with pytest.raises(ValueError, match="n must be >= 0"):
        ent.top_hidden_upstream(-1)


def test_basket_one_hop_and_yaml_loaders_reject_corrupt_and_non_finite_inputs(tmp_path):
    """Basket aggregation, one_hop, and YAML loaders fail safely on malformed inputs."""
    basket = Basket(
        year=2024,
        market="USA",
        items=[
            BasketItem(
                item_code="A",
                label="Coffee",
                branch="FOODHOME",
                is_goods=True,
                hs6="090121",
                mapping_note="roasted coffee",
            )
        ],
    )
    means = {"A": 100.0, "TOTALEXP": 1000.0}

    # Lowercase domestic market key from a custom tracer must still count as domestic, not foreign.
    class _LowerTracer:
        def trace(self, recipe, market="USA"):
            return TraceResult(
                product=recipe.name,
                hs6=recipe.hs6,
                market=market,
                year=2023,
                origins={"usa": 0.4, "bra": 0.6},
                unresolved=0.0,
                root=TraceNode(recipe.hs6, market, 1.0, "market", Grade.MEASURED),
            )

    res = aggregate(basket, means, _LowerTracer(), {})
    res.check_conservation()
    assert res.domestic_total == pytest.approx(0.4)
    assert res.foreign_share_of_goods == pytest.approx(0.6)

    # one_hop normalizes partner ISO3 and rejects NaN / > 1.0 provider outputs.
    norm_hop = one_hop(
        basket, means, _FakeProvider({("USA", "090121"): [(" che ", 0.6), ("CHE", 0.2)]}), 2023
    )
    assert norm_hop == {"CHE": pytest.approx(0.8)}

    with pytest.raises(ValueError, match="invalid import share"):
        one_hop(basket, means, _FakeProvider({("USA", "090121"): [("CHE", float("nan"))]}), 2023)
    with pytest.raises(ValueError, match="sum to"):
        one_hop(
            basket, means, _FakeProvider({("USA", "090121"): [("CHE", 0.7), ("CAN", 0.5)]}), 2023
        )

    # Empty / non-mapping YAML files and duplicate recipe slugs raise diagnostic ValueErrors.
    empty_yaml = tmp_path / "empty.yaml"
    empty_yaml.write_text("", encoding="utf-8")
    with pytest.raises(ValueError, match="YAML mapping"):
        load_recipe(empty_yaml)
    with pytest.raises(ValueError, match="YAML mapping"):
        load_basket(empty_yaml)

    rec_dir = tmp_path / "recipes"
    rec_dir.mkdir()
    (rec_dir / "a.yaml").write_text("slug: dup\nname: A\nhs6: '090121'\n", encoding="utf-8")
    (rec_dir / "b.yaml").write_text("slug: dup\nname: B\nhs6: '610910'\n", encoding="utf-8")
    with pytest.raises(ValueError, match="duplicate recipe slug"):
        load_all(rec_dir)


def test_cli_adversarial_error_handling_and_unbounded_formatting(tmp_path, monkeypatch):
    """CLI commands exit cleanly with diagnostic errors on malformed files and bad flags."""
    # Directory, invalid JSON, list JSON, and unconserved trace JSON all exit 1 cleanly.
    assert runner.invoke(app, ["risk", str(tmp_path)]).exit_code == 1

    bad_json = tmp_path / "bad.json"
    bad_json.write_text("{broken", encoding="utf-8")
    r_bad = runner.invoke(app, ["risk", str(bad_json)])
    assert r_bad.exit_code == 1
    assert "could not parse JSON" in r_bad.stdout

    list_json = tmp_path / "list.json"
    list_json.write_text("[1, 2, 3]", encoding="utf-8")
    assert runner.invoke(app, ["risk", str(list_json)]).exit_code == 1

    unconserved = tmp_path / "unconserved.json"
    unconserved.write_text(json.dumps({"origins": {"CHN": 0.2}, "unresolved": 0.0}),
                           encoding="utf-8")
    r_unc = runner.invoke(app, ["risk", str(unconserved)])
    assert r_unc.exit_code == 1
    assert "invalid trace JSON" in r_unc.stdout

    # Fully unresolved trace JSON formats infinite N_eff upper bound as "unbounded".
    all_unres = tmp_path / "unres.json"
    all_unres.write_text(
        json.dumps({"product": "Ghost", "hs6": "090121", "year": 2023,
                    "origins": {}, "unresolved": 1.0}),
        encoding="utf-8",
    )
    r_unres = runner.invoke(app, ["risk", str(all_unres)])
    assert r_unres.exit_code == 0, r_unres.stdout
    assert "unbounded" in r_unres.stdout

    # Invalid trace CLI options exit cleanly instead of crashing.
    assert runner.invoke(app, ["trace", "roasted-coffee", "--market", "US"]).exit_code == 1
    assert runner.invoke(app, ["trace", "roasted-coffee", "--depth", "-1"]).exit_code == 1
    assert runner.invoke(app, ["trace", "roasted-coffee", "--top", "0"]).exit_code == 1

    # Nested --json path creates parent directories automatically.
    class _EmptyProvider:
        def import_shares(self, reporter_iso3: str, hs6: str, year: int):
            return []

    monkeypatch.setattr("atlas.cli.ComtradeProvider", _EmptyProvider)
    nested_out = tmp_path / "nested" / "sub" / "trace.json"
    r_nested = runner.invoke(
        app, ["trace", "roasted-coffee", "--no-tree", "--json", str(nested_out)]
    )
    assert r_nested.exit_code == 0, r_nested.stdout
    assert nested_out.is_file()
    assert "unbounded" in r_nested.stdout


def test_ox_env_and_agent_adversarial_unicode_and_guardrail_edge_cases(tmp_path, monkeypatch):
    """LLM parser, .env UTF-8 BOM loader, and agent command guardrails handle edge cases."""
    # _parse_share rejects booleans and does not double-divide explicit "%" above 100%.
    with pytest.raises(ValueError, match="boolean"):
        _parse_share(True)
    assert _parse_share("150%") == pytest.approx(1.5)

    # audit flags empty components and boolean shares.
    empty_notes = audit({"slug": "x", "name": "X", "hs6": "851713",
                         "assembly_value_share": 0.99, "components": []})
    assert any("no components" in n for n in empty_notes)

    bool_notes = audit(
        {
            "slug": "x",
            "name": "X",
            "hs6": "851713",
            "assembly_value_share": False,
            "components": [{"hs6": "854231", "name": "chip", "value_share": True}],
        }
    )
    assert any("invalid value_share" in n for n in bool_notes)
    assert any("invalid assembly_value_share" in n for n in bool_notes)

    # Multi-fence reply where the first fence is plain text and the second holds JSON.
    multi = (
        "Notes:\n```text\nHS2022 summary\n```\n"
        '```json\n{"slug": "kettle", "hs6": "851679", "components": []}\n```'
    )
    assert _extract_json(multi)["slug"] == "kettle"
    assert _normalise({"name": "!!!", "components": []})["slug"] == "unnamed-product"

    # .env with UTF-8 BOM, tab after export, and later override in the same file.
    bom_env = tmp_path / ".env"
    bom_env.write_bytes(
        b"\xef\xbb\xbfCENSUS_API_KEY=first-key\n"
        b"export\tCENSUS_API_KEY=second-key\n"
        b"CENSUS_API_KEY=your-census-api-key-here\n"
    )
    monkeypatch.delenv("CENSUS_API_KEY", raising=False)
    assert get_env("CENSUS_API_KEY", env_paths=[bom_env]) == "second-key"

    # Agent guardrails catch git flags before push and GNU --recursive delete.
    assert check_command("git -C . push origin main") is not None
    assert check_command("rm --recursive data/") is not None
