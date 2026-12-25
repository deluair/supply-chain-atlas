from pathlib import Path

import pytest

from atlas.basket import load_basket
from atlas.sources.comtrade import ComtradeProvider

pytestmark = pytest.mark.network

REPO = Path(__file__).resolve().parents[1]


def test_every_goods_code_is_reported_by_comtrade():
    """An HS6 that resolves in our HS96 labels can still be dead in HS2022.

    This is the audit the basket build should have used: the label table is
    not the trade record.
    """
    basket = load_basket(REPO / "data" / "basket" / "us_household_2024.yaml")
    provider = ComtradeProvider()
    dead = [
        f"{i.item_code} {i.hs6} {i.label}"
        for i in basket.items
        if i.is_goods and not provider.import_shares("USA", i.hs6, 2023)
    ]
    assert dead == [], f"HS6 codes with no reported US imports: {dead}"
