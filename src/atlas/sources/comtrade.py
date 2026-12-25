"""UN Comtrade as the measured source of bilateral HS6 trade.

Uses the free public preview endpoint, which needs no API key and returns up
to 500 rows: enough for one reporter x one HS6 x all partners. Responses are
cached to disk so a trace is reproducible and re-runnable offline.

Convention note: Comtrade primaryValue is plain USD. BACI is thousands of USD.
Do not mix them.
"""

from __future__ import annotations

import json
import math
import tempfile
import time
from pathlib import Path

import httpx

from ..reference import iso3_to_m49, m49_to_iso3
from .base import ImportShare

API = "https://comtradeapi.un.org/public/v1/preview/C/A/HS"
CACHE_DIR = Path(__file__).resolve().parents[3] / "data" / "cache" / "comtrade"

#: The only code that must be excluded by hand: 0 is the "World" aggregate and
#: would double-count every partner. Every other non-country code (regional
#: aggregates, "areas nes", bunkers) fails the ISO3 lookup and is dropped
#: there, with its value preserved in the unattributed residual below.
#:
#: An earlier version of this file carried a hand-written blacklist. It was
#: wrong: it listed 251, which is France.
WORLD_M49 = 0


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


class ComtradeProvider:
    """Partner-resolved import shares, cached on disk."""

    def __init__(self, cache_dir: Path | None = None, timeout: float = 60.0) -> None:
        self.cache_dir = cache_dir or CACHE_DIR
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.timeout = timeout
        self._last_call = 0.0

    def _cache_path(self, reporter_m49: int, hs6: str, year: int) -> Path:
        return self.cache_dir / f"{reporter_m49}_{hs6}_{year}.json"

    def _fetch(self, reporter_m49: int, hs6: str, year: int) -> dict:
        path = self._cache_path(reporter_m49, hs6, year)
        if path.exists():
            return json.loads(path.read_text(encoding="utf-8"))

        # Be polite to a free public endpoint.
        gap = time.monotonic() - self._last_call
        if gap < 1.0:
            time.sleep(1.0 - gap)

        params = {
            "reporterCode": str(reporter_m49),
            "period": str(year),
            "partnerCode": "",       # all partners
            "cmdCode": hs6,
            "flowCode": "M",         # imports
            "partner2Code": "0",
            "customsCode": "C00",
            "motCode": "0",
        }
        r = httpx.get(API, params=params, timeout=self.timeout)
        self._last_call = time.monotonic()
        r.raise_for_status()
        payload = r.json()
        _atomic_write_text(path, json.dumps(payload))
        return payload

    def import_shares(
        self, reporter_iso3: str, hs6: str, year: int
    ) -> list[ImportShare]:
        reporter_clean = (reporter_iso3 or "").strip().upper()
        hs6_clean = (hs6 or "").strip()
        reporter_m49 = iso3_to_m49().get(reporter_clean)
        if reporter_m49 is None or not hs6_clean:
            return []

        try:
            payload = self._fetch(reporter_m49, hs6_clean, year)
        except httpx.HTTPError:
            return []

        iso = m49_to_iso3()
        by_iso: dict[str, float] = {}
        canonical_m49: dict[str, int] = {}
        denominator = 0.0

        for r in payload.get("data") or []:
            raw_pc = r.get("partnerCode")
            raw_val = r.get("primaryValue")
            if raw_pc is None or raw_val is None:
                continue
            if str(r.get("cmdCode", "")).strip() != hs6_clean:
                continue
            try:
                pc, val = int(raw_pc), float(raw_val)
            except (TypeError, ValueError):
                continue
            if pc == WORLD_M49 or not math.isfinite(val) or val <= 0.0:
                continue
            # The denominator counts every genuine partner row, including ones
            # we cannot resolve to a country. Normalising over resolved rows
            # only would silently redistribute an aggregate's value across the
            # countries we happen to recognise, inflating all of them. The
            # returned shares therefore sum to less than one, and the caller
            # books the gap as unresolved.
            denominator += val
            partner_iso = iso.get(pc)
            if partner_iso is not None:
                by_iso[partner_iso] = by_iso.get(partner_iso, 0.0) + val
                prev = canonical_m49.get(partner_iso)
                if prev is None or pc < prev:
                    canonical_m49[partner_iso] = pc

        if denominator <= 0.0:
            return []

        rows = sorted(by_iso.items(), key=lambda t: (-t[1], canonical_m49[t[0]]))
        return [
            ImportShare(
                partner_m49=canonical_m49[partner_iso],
                partner_iso3=partner_iso,
                value_usd=val,
                share=val / denominator,
            )
            for partner_iso, val in rows
        ]
