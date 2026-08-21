"""Recipes must reconcile and reference real HS codes."""

from pathlib import Path

import pytest

from atlas.recipe import load_all
from atlas.reference import hs6_labels

RECIPES = load_all(Path(__file__).resolve().parents[1] / "data" / "recipes")


def test_recipes_exist():
    assert RECIPES, "no recipes loaded"


@pytest.mark.parametrize("slug", sorted(RECIPES))
def test_shares_reconcile(slug):
    assert RECIPES[slug].consistency_warnings() == []


@pytest.mark.parametrize("slug", sorted(RECIPES))
def test_hs_codes_are_known(slug):
    """Every code must resolve to a description, or output shows a bare number."""
    labels = hs6_labels()
    r = RECIPES[slug]
    unknown = [c.hs6 for c in r.components if c.hs6 not in labels]
    assert not unknown, f"{slug}: unlabelled HS codes {unknown}"
    assert r.hs6 in labels, f"{slug}: product code {r.hs6} unlabelled"


def test_component_chain_is_connected():
    """Intermediate recipes must be reachable, or the chain silently stops."""
    by_hs6 = {r.hs6: r for r in RECIPES.values()}
    assert "600622" in by_hs6, "t-shirt fabric stage missing"
    assert "520512" in by_hs6, "yarn stage missing"
    tshirt = by_hs6["610910"]
    assert tshirt.components[0].hs6 in by_hs6, "t-shirt does not chain into fabric"
