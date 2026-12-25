"""Extract the US Consumer Expenditure Survey goods leaf items and their 2024
mean expenditures.

The item hierarchy comes from the BLS cx.item file (measured structure). The
dollar values come from the BLS bulk flat file cx.data.1.AllData, already
cached on disk. This script makes no network calls and does not touch the BLS
API at all: the per-series API calls exceeded the daily request cap.

Nothing here is estimated: a leaf without a usable 2024 annual mean is
dropped, never substituted.

Both flat files are TAB separated with a header row. Header names in cx.data
carry trailing spaces and every field is space padded, so strip every header
key and every value after reading. Line endings are CRLF.

Output: data/basket/leaves_2024.json plus a per-branch reconciliation table.
"""

from __future__ import annotations

import csv
import json
import os
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]

ITEM_PATH = REPO / "data" / "cache" / "bls" / "cx.item"
DATA_PATH = REPO / "data" / "cache" / "bls" / "cx.data.1.AllData"
OUT_PATH = REPO / "data" / "basket" / "leaves_2024.json"

BULK_BASE = "https://download.bls.gov/pub/time.series/cx"
USER_AGENT = os.environ.get(
    "ATLAS_USER_AGENT",
    "supply-chain-atlas/0.1 "
    "(https://github.com/deluair/supply-chain-atlas; deluair@users.noreply.github.com)",
)

YEAR = "2024"
PERIOD = "A01"

#: The 18 goods branches, in this order.
BRANCHES = [
    "FOODHOME",
    "ALCHOME",
    "HKPGSUPP",
    "HHFURNSH",
    "MENBOYS",
    "WMNSGRLS",
    "INFANT",
    "FOOTWEAR",
    "OTHAPPRL",
    "VEHPURCH",
    "GASFUEL",
    "DRUGS",
    "MEDSUPPL",
    "TVAUDIO",
    "PETSPLAY",
    "PERSPROD",
    "READING",
    "TOBACCO",
]


def _ensure_file(path: Path, name: str) -> None:
    """Download a bulk flat file if it is not already cached."""
    if path.exists():
        return
    import httpx

    url = f"{BULK_BASE}/{name}"
    path.parent.mkdir(parents=True, exist_ok=True)
    # download.bls.gov denies requests without a contact address in User-Agent.
    with httpx.stream(
        "GET", url, headers={"User-Agent": USER_AGENT}, timeout=120.0
    ) as r:
        r.raise_for_status()
        with open(path, "wb") as f:
            f.writelines(r.iter_bytes())


def load_item_rows(path: Path = ITEM_PATH) -> list[dict]:
    """Read all rows of cx.item and sort by (subcategory_code, sort_sequence)."""
    rows: list[dict] = []
    with open(path, newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f, delimiter="\t")
        for raw in reader:
            row = {k.strip(): v.strip() for k, v in raw.items()}
            row["sort_sequence"] = int(row["sort_sequence"])
            row["display_level"] = int(row["display_level"])
            rows.append(row)
    rows.sort(key=lambda r: (r["subcategory_code"], r["sort_sequence"]))
    return rows


def descendants(rows: list[dict], code: str) -> list[dict]:
    """Rows after `code` until one whose display_level is <= its level."""
    idx = next(i for i, r in enumerate(rows) if r["item_code"] == code)
    lvl = rows[idx]["display_level"]
    out = []
    for r in rows[idx + 1:]:
        if r["display_level"] <= lvl:
            break
        out.append(r)
    return out


def leaves(rows: list[dict], code: str) -> list[str]:
    """Leaf item codes under `code`, per the validated algorithm.

    A descendant is a leaf when it is the last descendant or the next
    descendant's display_level is <= its own. If the code has no descendants,
    the code itself is its only leaf.
    """
    desc = descendants(rows, code)
    if not desc:
        return [code]
    out = []
    for i, r in enumerate(desc):
        last = i == len(desc) - 1
        if last or desc[i + 1]["display_level"] <= r["display_level"]:
            out.append(r["item_code"])
    return out


def load_annual_means(
    codes_wanted: set[str],
    year: str = YEAR,
    period: str = PERIOD,
    path: Path = DATA_PATH,
) -> dict[str, float]:
    """One streaming pass over cx.data: item_code -> annual mean value.

    The wanted series are the all-consumer-units means whose ids end in
    LB1101M, so series_id is f"CXU{item_code}LB1101M". Only rows matching
    year and period are kept.
    """
    prefix = "CXU"
    suffix = "LB1101M"
    out: dict[str, float] = {}
    with open(path, newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f, delimiter="\t")
        # The header names in cx.data carry trailing spaces.
        if reader.fieldnames:
            reader.fieldnames = [fn.strip() for fn in reader.fieldnames]
        for raw in reader:
            sid = raw["series_id"].strip()
            if not (sid.startswith(prefix) and sid.endswith(suffix)):
                continue
            code = sid[len(prefix):-len(suffix)]
            if code not in codes_wanted or code in out:
                continue
            if raw["year"].strip() != year:
                continue
            if raw["period"].strip() != period:
                continue
            value = raw["value"].strip()
            if value in ("", "-"):
                continue
            out[code] = float(value)
    return out


def main() -> None:
    _ensure_file(ITEM_PATH, ITEM_PATH.name)
    _ensure_file(DATA_PATH, DATA_PATH.name)

    rows = load_item_rows()
    branch_leaves = {b: leaves(rows, b) for b in BRANCHES}
    needed = {"TOTALEXP", *BRANCHES}
    for b in BRANCHES:
        needed.update(branch_leaves[b])

    means = load_annual_means(needed)

    label_of = {}
    seen = set()
    for r in rows:
        if r["item_code"] not in seen:
            seen.add(r["item_code"])
            label_of[r["item_code"]] = r["item_text"]

    records = []
    for branch in BRANCHES:
        for code in branch_leaves[branch]:
            value = means.get(code)
            if value is None:
                continue
            records.append(
                {
                    "item_code": code,
                    "label": label_of.get(code, code),
                    "branch": branch,
                    "dollars": value,
                }
            )

    records.sort(key=lambda r: (r["branch"], -r["dollars"]))

    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUT_PATH.write_text(json.dumps(records, indent=2) + "\n")

    print(f"{'branch':<10} {'parent':>8} {'leaf sum':>9} {'delta':>7}")
    parent_total = 0.0
    leaf_total = 0.0
    for branch in BRANCHES:
        parent = means.get(branch)
        leaf_sum = sum(r["dollars"] for r in records if r["branch"] == branch)
        if parent is None:
            print(f"{branch:<10} {'missing':>8} {leaf_sum:>9.0f}")
            continue
        delta = leaf_sum - parent
        parent_total += parent
        leaf_total += leaf_sum
        print(f"{branch:<10} {parent:>8.0f} {leaf_sum:>9.0f} {delta:>7.0f}")
    print()
    print(f"branches parent total: {parent_total:.0f}")
    print(f"leaf grand total:      {leaf_total:.0f}")
    print(f"leaf count:            {len(records)}")
    totalexp = means.get("TOTALEXP")
    print(f"TOTALEXP:              {totalexp:.0f}" if totalexp is not None
          else "TOTALEXP:              missing")


if __name__ == "__main__":
    main()
