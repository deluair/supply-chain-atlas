"""Offline unit tests for the Comtrade, BLS, and Census data providers.

Every test uses isolated cache directories and monkeypatched HTTP responses so
it runs cleanly without network access or API keys.
"""

from __future__ import annotations

import json

import httpx
import pytest

from atlas.env import get_env
from atlas.llm.ox import OxClient
from atlas.sources.bls import BlsCeProvider
from atlas.sources.census import CensusProvider, census_api_key
from atlas.sources.comtrade import ComtradeProvider


class _FakeResponse:
    def __init__(self, payload=None, *, text: str = "", status_code: int = 200):
        self._payload = payload
        if payload is not None and not text:
            text = json.dumps(payload)
        self.text = text
        self.content = text.encode("utf-8")
        self.status_code = status_code

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise httpx.HTTPStatusError(
                f"HTTP {self.status_code}",
                request=httpx.Request("GET", "https://example.invalid"),
                response=httpx.Response(self.status_code),
            )

    def json(self):
        return self._payload


def test_comtrade_excludes_world_preserves_unresolvable_and_maps_taiwan(tmp_path):
    provider = ComtradeProvider(cache_dir=tmp_path)
    cache_file = tmp_path / "842_854231_2023.json"
    cache_file.write_text(
        json.dumps(
            {
                "data": [
                    # World aggregate (both int and string forms must be excluded).
                    {"partnerCode": 0, "cmdCode": "854231", "primaryValue": 999.0},
                    {"partnerCode": "0", "cmdCode": "854231", "primaryValue": 999.0},
                    # Taiwan (Comtrade M49 490 -> TWN).
                    {"partnerCode": 490, "cmdCode": "854231", "primaryValue": 50.0},
                    # France (M49 251 -> FRA, previously blacklisted by mistake).
                    {"partnerCode": 251, "cmdCode": "854231", "primaryValue": 25.0},
                    # Unresolvable partner aggregate: stays in denominator, not redistributed.
                    {"partnerCode": 899, "cmdCode": "854231", "primaryValue": 25.0},
                    # Wrong cmdCode must be ignored.
                    {"partnerCode": 156, "cmdCode": "999999", "primaryValue": 100.0},
                ]
            }
        )
    )

    shares = provider.import_shares("USA", "854231", 2023)
    by_iso = {s.partner_iso3: s for s in shares}
    assert list(by_iso) == ["TWN", "FRA"]
    assert by_iso["TWN"].share == pytest.approx(0.50)
    assert by_iso["FRA"].share == pytest.approx(0.25)
    assert sum(s.share for s in shares) == pytest.approx(0.75)


def test_comtrade_returns_empty_on_unknown_reporter_or_http_error(tmp_path, monkeypatch):
    provider = ComtradeProvider(cache_dir=tmp_path)
    assert provider.import_shares("ZZZ", "090121", 2023) == []

    def boom(*args, **kwargs):
        raise httpx.ConnectError("offline")

    monkeypatch.setattr(httpx, "get", boom)
    assert provider.import_shares("USA", "090121", 2023) == []


def test_bls_chunks_over_25_and_caches_only_successful_responses(tmp_path, monkeypatch):
    calls: list[list[str]] = []

    def fake_post(url, json, timeout):
        sids = json["seriesid"]
        calls.append(sids)
        return _FakeResponse(
            {
                "status": "REQUEST_SUCCEEDED",
                "Results": {
                    "series": [
                        {
                            "seriesID": sid,
                            "data": [
                                {"year": "2024", "period": "A01", "value": "123.5"}
                            ],
                        }
                        for sid in sids
                        if sid != "CXUMISSINGLB1101M"
                    ]
                },
            }
        )

    monkeypatch.setattr(httpx, "post", fake_post)
    provider = BlsCeProvider(cache_dir=tmp_path)
    provider._last_call = -10.0

    codes = [f"ITEM{i:02d}" for i in range(26)] + ["MISSING", "ITEM00"]
    first = provider.annual_means(codes, 2024)
    assert len(calls) == 2
    assert len(calls[0]) == 25
    assert len(calls[1]) == 2
    assert "MISSING" not in first
    assert first["ITEM00"] == pytest.approx(123.5)

    # Repeat call must hit disk cache with zero additional HTTP calls.
    second = provider.annual_means(codes, 2024)
    assert second == first
    assert len(calls) == 2


def test_bls_does_not_cache_rate_limit_failure(tmp_path, monkeypatch):
    def rate_limited(url, json, timeout):
        return _FakeResponse({"status": "REQUEST_NOT_PROCESSED", "message": ["daily limit"]})

    monkeypatch.setattr(httpx, "post", rate_limited)
    provider = BlsCeProvider(cache_dir=tmp_path)
    with pytest.raises(RuntimeError, match="REQUEST_NOT_PROCESSED"):
        provider.annual_means(["TOTALEXP"], 2024)
    assert list(tmp_path.glob("*.json")) == []


def test_census_shipments_converts_thousands_and_filters_seven_digit_codes(
    tmp_path, monkeypatch
):
    # Pre-populated cache must work even when CENSUS_API_KEY is unset.
    monkeypatch.delenv("CENSUS_API_KEY", raising=False)
    monkeypatch.setattr("atlas.env._default_env_paths", lambda: ())
    (tmp_path / "aies_basic_2023.json").write_text(
        json.dumps(
            [
                ["NAICS", "RCPT_TOT_VAL", "YEAR", "us"],
                ["324110", "709513182", "2023", "1"],
                ["3241101", "999999", "2023", "1"],  # 7-digit kind-of-business ignored
                ["31-33", "500", "2023", "1"],  # non-numeric ignored
                ["339930", "", "2023", "1"],  # empty ignored
            ]
        )
    )

    got = CensusProvider(cache_dir=tmp_path).shipments(2023)
    assert got == {"324110": pytest.approx(709_513_182_000.0)}


def test_census_trade_caches_empty_204_body_and_requires_key_on_cache_miss(
    tmp_path, monkeypatch
):
    monkeypatch.delenv("CENSUS_API_KEY", raising=False)
    monkeypatch.setattr("atlas.env._default_env_paths", lambda: ())

    provider = CensusProvider(cache_dir=tmp_path)
    with pytest.raises(RuntimeError, match="No CENSUS_API_KEY"):
        provider.trade("336112", 2023)

    monkeypatch.setenv("CENSUS_API_KEY", "test-key")
    http_calls = 0

    def fake_get(url, params, timeout):
        nonlocal http_calls
        http_calls += 1
        return _FakeResponse(None, text="", status_code=204)

    monkeypatch.setattr(httpx, "get", fake_get)
    provider._last_call = -10.0
    assert provider.trade("336112", 2023) == (0.0, 0.0)
    assert http_calls == 2

    # Second call uses cached empty files with no HTTP requests.
    assert provider.trade("336112", 2023) == (0.0, 0.0)
    assert http_calls == 2


def test_dotenv_loader_supports_quotes_exports_comments_precedence_and_placeholders(
    tmp_path, monkeypatch
):
    env_file = tmp_path / ".env"
    env_file.write_text(
        "# comment line\n"
        "CENSUS_API_KEY=your-census-api-key-here\n"
        "OPENROUTER_API_KEY=sk-or-v1-...\n"
        'export CUSTOM_QUOTED="abc # not comment" # trailing comment\n'
        "CUSTOM_UNQUOTED=plain-token # trailing comment\n",
        encoding="utf-8",
    )
    for var in ("CENSUS_API_KEY", "OPENROUTER_API_KEY", "CUSTOM_QUOTED", "CUSTOM_UNQUOTED"):
        monkeypatch.delenv(var, raising=False)

    # .env.example placeholders are ignored rather than treated as live credentials.
    assert get_env("CENSUS_API_KEY", env_paths=[env_file]) is None
    assert get_env("OPENROUTER_API_KEY", env_paths=[env_file]) is None
    assert get_env("CUSTOM_QUOTED", env_paths=[env_file]) == "abc # not comment"
    assert get_env("CUSTOM_UNQUOTED", env_paths=[env_file]) == "plain-token"

    # Explicit environment variable overrides .env.
    monkeypatch.setenv("CUSTOM_UNQUOTED", "from-env")
    assert get_env("CUSTOM_UNQUOTED", env_paths=[env_file]) == "from-env"


def test_census_and_ox_clients_read_credentials_from_dotenv(tmp_path, monkeypatch):
    env_file = tmp_path / ".env"
    env_file.write_text(
        "CENSUS_API_KEY=census-demo-key\n"
        "OPENROUTER_API_KEY=openrouter-demo-key\n"
        "ATLAS_MODEL=custom/test-model\n",
        encoding="utf-8",
    )
    for var in ("CENSUS_API_KEY", "OPENROUTER_API_KEY", "ATLAS_MODEL"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setattr("atlas.env._default_env_paths", lambda: (env_file,))

    assert census_api_key() == "census-demo-key"
    client = OxClient()
    assert client.api_key == "openrouter-demo-key"
    assert client.model == "custom/test-model"
