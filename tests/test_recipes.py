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


def test_load_all_skips_underscore_draft_files(tmp_path):
    """Unreviewed drafts like _draft.yaml must never enter traces automatically."""
    (tmp_path / "good.yaml").write_text(
        "slug: good\nname: Good\nhs6: '090121'\nassembly_value_share: 0.4\n"
        "components:\n  - hs6: '090111'\n    name: Beans\n    value_share: 0.6\n"
    )
    (tmp_path / "_draft.yaml").write_text(
        "slug: draft\nname: Draft\nhs6: '821192'\nassembly_value_share: 0.5\n"
        "components: []\n"
    )
    loaded = load_all(tmp_path)
    assert list(loaded) == ["good"]
