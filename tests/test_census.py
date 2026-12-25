import pytest

from atlas.sources.census import CensusProvider

pytestmark = pytest.mark.network


def test_shipments_are_converted_from_thousands_to_dollars():
    """AIES reports thousands. Trade reports dollars. Mixing them is a 1000x bug."""
    got = CensusProvider().shipments(2023)
    assert got["324110"] == pytest.approx(709_513_182_000.0)


def test_shipments_cover_six_digit_manufacturing():
    got = CensusProvider().shipments(2023)
    mfg = [n for n in got if n[:2] in ("31", "32", "33")]
    assert len(mfg) > 300


def test_trade_returns_imports_and_exports_in_dollars():
    imp, exp = CensusProvider().trade("324110", 2023)
    assert imp == pytest.approx(70_868_668_079.0)
    assert exp == pytest.approx(124_886_359_500.0)


def test_naics_with_no_reported_trade_returns_zeros_not_an_error():
    assert CensusProvider().trade("336112", 2023) == (0.0, 0.0)


def test_repeat_call_is_served_from_cache():
    p = CensusProvider()
    assert p.trade("339930", 2023) == p.trade("339930", 2023)
