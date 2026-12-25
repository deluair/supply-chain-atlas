import pytest

from atlas.sources.bls import BlsCeProvider

pytestmark = pytest.mark.network


def test_total_expenditures_2024_matches_published_figure():
    got = BlsCeProvider().annual_means(["TOTALEXP"], 2024)
    assert got["TOTALEXP"] == pytest.approx(78535.0)


def test_missing_series_is_omitted_not_zeroed():
    got = BlsCeProvider().annual_means(["TOTALEXP", "NOTAREALCODE"], 2024)
    assert "TOTALEXP" in got
    assert "NOTAREALCODE" not in got


def test_batches_beyond_the_twenty_five_series_limit():
    codes = ["TOTALEXP", "FOODHOME", "FOODAWAY", "APPAREL", "HOUSING",
             "TRANS", "HEALTH", "ENTRTAIN", "PERSCARE", "READING",
             "EDUCATN", "TOBACCO", "MISC", "CASHCONT", "INSPENSN",
             "FOODTOTL", "ALCBEVG", "SHELTER", "UTILS", "HHOPER",
             "HKPGSUPP", "HHFURNSH", "MENBOYS", "WMNSGRLS", "INFANT",
             "FOOTWEAR", "OTHAPPRL", "VEHPURCH", "GASFUEL", "DRUGS"]
    got = BlsCeProvider().annual_means(codes, 2024)
    assert len(codes) > 25
    assert got["FOODHOME"] == pytest.approx(6224.0)
    assert got["TOTALEXP"] == pytest.approx(78535.0)


def test_repeat_call_is_served_from_cache():
    p = BlsCeProvider()
    first = p.annual_means(["TOTALEXP"], 2024)
    second = p.annual_means(["TOTALEXP"], 2024)
    assert first == second
