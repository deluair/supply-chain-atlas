"""The walk must conserve value, terminate on cycles, and stay offline-safe."""

from pathlib import Path

import pytest

from atlas.absorption import ConstantAbsorption
from atlas.provenance import ProvenanceTracer
from atlas.recipe import index_by_hs6, load_all
from atlas.sources.base import ImportShare

RECIPES = load_all(Path(__file__).resolve().parents[1] / "data" / "recipes")


class FakeProvider:
    """Deterministic provider. No network."""

    def __init__(self, table):
        self.table = table
        self.calls = 0

    def import_shares(self, reporter_iso3, hs6, year):
        self.calls += 1
        rows = self.table.get((reporter_iso3, hs6), [])
        return [
            ImportShare(partner_m49=0, partner_iso3=p, value_usd=s * 100, share=s)
            for p, s in rows
        ]


def test_value_is_conserved():
    prov = FakeProvider({("USA", "090121"): [("CHE", 0.6), ("CAN", 0.4)],
                         ("CHE", "090111"): [("BRA", 0.7), ("COL", 0.3)],
                         ("CAN", "090111"): [("COL", 1.0)]})
    t = ProvenanceTracer(prov, index_by_hs6(RECIPES), absorption=ConstantAbsorption(0.3),
                         year=2023, max_depth=3)
    res = t.trace(RECIPES["roasted-coffee"], market="USA")
    res.check_conservation()
    assert res.resolved + res.unresolved == pytest.approx(1.0)


def test_growers_appear_that_one_hop_would_miss():
    """The point of the project: Brazil is invisible one hop out."""
    prov = FakeProvider({("USA", "090121"): [("CHE", 1.0)],
                         ("CHE", "090111"): [("BRA", 1.0)]})
    t = ProvenanceTracer(prov, index_by_hs6(RECIPES), absorption=ConstantAbsorption(0.3),
                         year=2023, max_depth=3)
    res = t.trace(RECIPES["roasted-coffee"], market="USA")
    assert res.origins.get("BRA", 0) > 0, "recursion failed to reach the grower"
    assert res.origins["BRA"] == pytest.approx(0.60, abs=0.01), (
        "grower should receive the recipe's 60% material share"
    )
    assert res.origins["CHE"] == pytest.approx(0.40, abs=0.01), (
        "roaster should keep the recipe's 40% assembly share"
    )


def test_cycle_does_not_hang():
    """A <-> B mutual trade must terminate, not recurse forever."""
    prov = FakeProvider({("USA", "090121"): [("CHE", 1.0)],
                         ("CHE", "090111"): [("CAN", 1.0)],
                         ("CAN", "090111"): [("CHE", 1.0)]})
    t = ProvenanceTracer(prov, index_by_hs6(RECIPES), absorption=ConstantAbsorption(0.3),
                         year=2023, max_depth=8)
    res = t.trace(RECIPES["roasted-coffee"], market="USA")
    res.check_conservation()


def test_missing_data_becomes_unresolved_not_zero():
    """No reported imports must never be silently treated as fully domestic."""
    prov = FakeProvider({("USA", "090121"): [("CHE", 1.0)]})  # CHE 090111 absent
    t = ProvenanceTracer(prov, index_by_hs6(RECIPES), absorption=ConstantAbsorption(0.3),
                         year=2023, max_depth=3)
    res = t.trace(RECIPES["roasted-coffee"], market="USA")
    assert res.unresolved > 0.5, "missing upstream data was not surfaced as unresolved"
    res.check_conservation()


def test_unresolvable_partners_are_not_redistributed():
    """Shares summing below one must become unresolved, never inflate others.

    This guards a real bug: normalising over recognised partners only silently
    handed an aggregate's trade to whichever countries happened to be mapped.
    """
    prov = FakeProvider({("USA", "090121"): [("CHE", 0.5)]})  # 50% unattributable
    t = ProvenanceTracer(prov, index_by_hs6(RECIPES), absorption=ConstantAbsorption(0.3),
                         year=2023, max_depth=2)
    res = t.trace(RECIPES["roasted-coffee"], market="USA")
    res.check_conservation()
    assert res.unresolved >= 0.5, "unattributable half was absorbed instead of flagged"
    assert res.origins.get("CHE", 0) <= 0.5, "CHE inflated by the unattributable half"


def test_taiwan_resolves():
    """Comtrade code 490 must reach TWN or every electronics chain is wrong."""
    from atlas.reference import iso3_to_m49, m49_to_iso3

    assert m49_to_iso3()[490] == "TWN"
    assert iso3_to_m49()["TWN"] == 490


def test_canonical_country_codes():
    """Historical duplicates must not win the reverse lookup."""
    from atlas.reference import iso3_to_m49

    assert iso3_to_m49()["DEU"] == 276, "picked the pre-1990 West Germany entry"
