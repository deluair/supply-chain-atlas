"""US Census Bureau as the measured source of domestic supply.

Import penetration needs a denominator, and the denominator is apparent
domestic consumption: shipments plus imports minus exports. Three endpoints
feed that:

1. Annual Integrated Economic Survey (AIES) "basic" timeseries: NAICS to
   "Sales, value of shipments, or revenue" (RCPT_TOT_VAL). UNIT TRAP: this
   endpoint reports THOUSANDS OF DOLLARS, while the two trade endpoints below
   report PLAIN DOLLARS. The conversion happens exactly once, in shipments(),
   at the marked point.
2. Imports by NAICS (intltrade/imports/naics): GEN_VAL_YR, calendar year to
   date total in dollars.
3. Exports by NAICS (intltrade/exports/naics): ALL_VAL_YR, same units.

Responses are cached to disk so repeated runs are offline and reproducible,
the same convention the Comtrade and BLS readers use. A NAICS code Census
reports no trade for is returned as zeros, never guessed: the caller decides
what an absent measurement means.
"""

from __future__ import annotations

import json
import math
import tempfile
import time
from pathlib import Path

import httpx

from ..env import get_env

AIES_API = "https://api.census.gov/data/timeseries/aies/basic"
IMPORTS_API = "https://api.census.gov/data/timeseries/intltrade/imports/naics"
EXPORTS_API = "https://api.census.gov/data/timeseries/intltrade/exports/naics"

CACHE_DIR = Path(__file__).resolve().parents[3] / "data" / "cache" / "census"


def _atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=path.parent,
            prefix=f".{path.name}.",
            suffix=".tmp",
            delete=False,
        ) as fh:
            tmp_path = Path(fh.name)
            fh.write(text)
        tmp_path.replace(path)
    except BaseException:
        if tmp_path is not None:
            tmp_path.unlink(missing_ok=True)
        raise


def _parse_nonneg_float(raw: object) -> float | None:
    """Parse a Census numeric field, ignoring disclosure/suppression flags.

    Census AIES and trade endpoints emit tokens such as "D" (disclosure
    withheld), "S" (does not meet publication standards), "X", "N", or "Z".
    Returning None keeps suppressed industries unmeasured rather than crashing.
    """
    if raw in (None, ""):
        return None
    try:
        val = float(raw)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(val) or val < 0.0:
        return None
    return val


def census_api_key() -> str | None:
    """The key from `CENSUS_API_KEY` in the environment or local `.env`."""
    return get_env("CENSUS_API_KEY")


class CensusProvider:
    """NAICS level domestic shipments and trade, cached on disk."""

    def __init__(self, cache_dir: Path | None = None, timeout: float = 60.0) -> None:
        self.cache_dir = cache_dir or CACHE_DIR
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.timeout = timeout
        self._last_call = 0.0

    def _cache_path(self, name: str) -> Path:
        return self.cache_dir / f"{name}.json"

    @staticmethod
    def _rows(payload) -> list[list]:
        """Census returns [header_row, data_row, ...]; drop the header.

        An empty body is a valid Census answer meaning "no data for this
        query", so it parses as no rows rather than raising.
        """
        if isinstance(payload, list) and payload and isinstance(payload[0], list):
            return payload[1:]
        return []

    def _fetch_json(self, name: str, url: str, params: dict[str, str]) -> list | None:
        """GET with cache and rate limit; None when the API returns no data."""
        path = self._cache_path(name)
        if path.exists():
            text = path.read_text(encoding="utf-8")
            # A cached empty body means the API reported no data.
            return json.loads(text) if text else None

        key = census_api_key()
        if not key:
            raise RuntimeError(
                "No CENSUS_API_KEY. Set it in the environment or copy "
                ".env.example to .env."
            )

        params = dict(params, key=key)

        # Be polite to a free public endpoint.
        gap = time.monotonic() - self._last_call
        if gap < 1.0:
            time.sleep(1.0 - gap)

        r = httpx.get(url, params=params, timeout=self.timeout)
        self._last_call = time.monotonic()
        r.raise_for_status()
        # Census signals "no data" with a 204 and an empty body. Cache the
        # empty body too, so absence is as reproducible as presence: a code
        # with no trade today must still have no trade tomorrow, offline.
        _atomic_write_text(path, r.text if r.content else "")
        return r.json() if r.content else None

    def shipments(self, year: int) -> dict[str, float]:
        """NAICS code to domestic value of shipments in DOLLARS.

        Every NAICS level the AIES reports, 2 through 6 digits, so callers
        can pair shipments and trade at the SAME level. Converts the AIES
        thousands to dollars. Suppressed cells (D/S/X/N) are omitted.
        """
        payload = self._fetch_json(
            f"aies_basic_{year}",
            AIES_API,
            {"get": "NAICS,RCPT_TOT_VAL", "for": "us:*", "YEAR": str(year)},
        )
        out: dict[str, float] = {}
        for row in self._rows(payload or []):
            if len(row) < 2:
                continue
            naics, raw_val = row[0], row[1]
            if not naics:
                continue
            naics = str(naics).strip()
            if len(naics) > 6 or not naics.isdigit():
                # AIES also reports 7 digit "kind of business" codes; those
                # are outside the NAICS hierarchy this project walks.
                continue
            parsed = _parse_nonneg_float(raw_val)
            if parsed is None:
                continue
            # UNIT TRAP: RCPT_TOT_VAL is THOUSANDS of dollars. The trade
            # endpoints below report plain DOLLARS. This x1000 is the only
            # place the conversion may happen; dropping it understates
            # domestic supply a thousandfold, and the resulting import
            # penetration would still read like a plausible percentage.
            out[naics] = parsed * 1000.0
        return out

    def trade(self, naics: str, year: int) -> tuple[float, float]:
        """(imports, exports) in dollars for one NAICS code.

        Returns (0.0, 0.0) when Census reports neither, which happens for
        some 6 digit codes. The caller decides what to do about that; this
        method never invents a value.
        """
        imp_payload = self._fetch_json(
            f"imports_naics_{naics}_{year}",
            IMPORTS_API,
            {
                "get": "NAICS,GEN_VAL_YR",
                "time": f"{year}-12",
                "NAICS": naics,
            },
        )
        exp_payload = self._fetch_json(
            f"exports_naics_{naics}_{year}",
            EXPORTS_API,
            {
                "get": "NAICS,ALL_VAL_YR",
                "time": f"{year}-12",
                "NAICS": naics,
            },
        )

        def total(payload) -> float:
            rows = self._rows(payload or [])
            vals = []
            for row in rows:
                if len(row) > 1:
                    parsed = _parse_nonneg_float(row[1])
                    if parsed is not None:
                        vals.append(parsed)
            # Multiple data rows would be multiple detail levels of the same
            # measure, not additive parts of it. The calendar-year total is
            # the largest; a single row returns itself.
            return max(vals) if vals else 0.0

        # GEN_VAL_YR and ALL_VAL_YR are both plain DOLLARS. No conversion.
        return total(imp_payload), total(exp_payload)
