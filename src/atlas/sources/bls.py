"""BLS Consumer Expenditure Survey as the measured source of spending weights.

Mean annual dollars per consumer unit, by CE item code, from the public BLS
v2 API. No API key is needed. Responses are cached to disk so repeated runs
are offline and reproducible, the same convention the Comtrade reader uses.

Series id convention: "CXU" + item_code + "LB1101M", the all-consumer-units
mean. The annual figure is the entry whose "period" is "A01".

A series that does not exist comes back with an empty data list and a note in
the top level message array. Such an item is omitted from the result. It is
never defaulted to zero: zero is a measured value here, absence is absence.
"""

from __future__ import annotations

import hashlib
import json
import math
import tempfile
import time
from pathlib import Path

import httpx

API = "https://api.bls.gov/publicAPI/v2/timeseries/data/"
CACHE_DIR = Path(__file__).resolve().parents[3] / "data" / "cache" / "bls"

#: The API accepts at most 25 series ids per request. Longer lists are chunked.
MAX_SERIES_PER_REQUEST = 25

ANNUAL_PERIOD = "A01"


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


class BlsCeProvider:
    """CE item code to mean dollars per consumer unit, cached on disk."""

    def __init__(self, cache_dir: Path | None = None, timeout: float = 60.0) -> None:
        self.cache_dir = cache_dir or CACHE_DIR
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.timeout = timeout
        self._last_call = 0.0

    @staticmethod
    def _series_id(item_code: str) -> str:
        return f"CXU{item_code}LB1101M"

    def _cache_path(self, series_ids: list[str], year: int) -> Path:
        # One cache file per chunk. A 25-series chunk name is far longer than
        # any filesystem allows, so the key is a digest of the exact series
        # ids in it rather than the ids themselves.
        key = "-".join(series_ids)
        digest = hashlib.sha256(key.encode()).hexdigest()[:16]
        return self.cache_dir / f"{digest}_{year}.json"

    def _fetch_chunk(self, series_ids: list[str], year: int) -> dict:
        path = self._cache_path(series_ids, year)
        if path.exists():
            return json.loads(path.read_text(encoding="utf-8"))

        # Be polite to a free public endpoint.
        gap = time.monotonic() - self._last_call
        if gap < 1.0:
            time.sleep(1.0 - gap)

        body = {
            "seriesid": series_ids,
            "startyear": str(year),
            "endyear": str(year),
        }
        r = httpx.post(API, json=body, timeout=self.timeout)
        self._last_call = time.monotonic()
        r.raise_for_status()
        payload = r.json()
        # Only cache succeeded responses. BLS returns HTTP 200 even on
        # REQUEST_NOT_PROCESSED (daily rate limit); caching that would poison
        # future offline runs.
        if payload.get("status") == "REQUEST_SUCCEEDED":
            _atomic_write_text(path, json.dumps(payload))
        return payload

    def annual_means(self, item_codes: list[str], year: int) -> dict[str, float]:
        """Mean dollars per consumer unit for each item code found for the year.

        Item codes with no series on the API, or suppressed datapoints such as
        "-", are omitted rather than zeroed. An HTTP or API level failure
        raises rather than inventing a value.
        """
        # Deduplicate before chunking so one code never lands in two requests.
        codes = list(dict.fromkeys(item_codes))
        series_of = {self._series_id(c): c for c in codes}

        out: dict[str, float] = {}
        for i in range(0, len(codes), MAX_SERIES_PER_REQUEST):
            chunk_codes = codes[i : i + MAX_SERIES_PER_REQUEST]
            chunk_ids = [self._series_id(c) for c in chunk_codes]
            payload = self._fetch_chunk(chunk_ids, year)
            if payload.get("status") != "REQUEST_SUCCEEDED":
                raise RuntimeError(
                    f"BLS request failed: {payload.get('status')}"
                )
            for entry in payload.get("Results", {}).get("series") or []:
                sid = entry.get("seriesID")
                code = series_of.get(sid)
                if code is None:
                    continue
                for point in entry.get("data") or []:
                    if point.get("period") != ANNUAL_PERIOD:
                        continue
                    if str(point.get("year")) != str(year):
                        continue
                    value = point.get("value")
                    if value in (None, "", "-"):
                        continue
                    try:
                        parsed = float(value)
                    except (TypeError, ValueError):
                        continue
                    if not math.isfinite(parsed):
                        continue
                    # A series can legitimately appear in the response with
                    # an empty data list and a note in the top level message
                    # array. Only a real finite annual datapoint counts.
                    out[code] = parsed
                    break
        return out
