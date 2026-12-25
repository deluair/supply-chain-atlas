import pytest

from atlas.evidence import Grade
from atlas.penetration import PenetrationTable
from atlas.sources.census import CensusProvider

pytestmark = pytest.mark.network


@pytest.fixture(scope="module")
def table():
    return PenetrationTable(CensusProvider(), 2023)


def test_six_digit_industry_resolves_directly(table):
    p = table.for_naics("324110")
    assert p.value == pytest.approx(0.108115, abs=1e-6)
    assert p.naics == "324110"
    assert p.grade is Grade.MEASURED


def test_missing_level_falls_back_up_the_hierarchy(table):
    """336112 has no NAICS level trade; 33611 has no shipments; 3361 has both."""
    p = table.for_naics("336112")
    assert p.naics == "3361"
    assert p.value == pytest.approx(0.389602, abs=1e-6)
    assert p.grade is Grade.DERIVED


def test_ratio_above_one_is_clamped_but_the_raw_value_is_kept(table):
    p = table.for_naics("339930")
    assert p.raw == pytest.approx(1.066009, abs=1e-6)
    assert p.value == pytest.approx(1.0)


def test_unmeasurable_industry_returns_none_not_a_default(table):
    """Agriculture is outside AIES. Unknown must stay unknown."""
    assert table.for_naics("111331") is None


def test_penetration_is_always_a_share(table):
    for naics in ("324110", "3361", "339930", "334220", "315220"):
        p = table.for_naics(naics)
        if p is not None:
            assert 0.0 <= p.value <= 1.0
