"""Export the converged household basket result as JSON.

TradeWeave cannot recompute this: it has no Census, BLS or Comtrade client and
no penetration layer. So the result crosses the repository boundary as a dated,
provenance-stamped JSON artifact, which TradeWeave turns into parquet.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

from atlas.basket import aggregate, load_basket, one_hop, weights
from atlas.naics import naics_for_hs6
from atlas.penetration import PenetrationTable
from atlas.provenance import ProvenanceTracer
from atlas.recipe import index_by_hs6, load_all
from atlas.reference import country_name, iso3_to_m49
from atlas.sources.census import CensusProvider
from atlas.sources.comtrade import ComtradeProvider

REPO = Path(__file__).resolve().parents[1]
CE_YEAR, TRADE_YEAR = 2024, 2023
TOTAL_EXPENDITURES = 78535.0


def _name(iso3: str) -> str:
    m49 = iso3_to_m49().get(iso3)
    return country_name(m49) if m49 else iso3


def main() -> None:
    basket = load_basket(REPO / "data" / "basket" / f"us_household_{CE_YEAR}.yaml")
    leaves = json.loads((REPO / "data" / "basket" / f"leaves_{CE_YEAR}.json").read_text())
    means = {r["item_code"]: float(r["dollars"]) for r in leaves}
    means["TOTALEXP"] = TOTAL_EXPENDITURES

    recipes = index_by_hs6(load_all(REPO / "data" / "recipes"))
    provider = ComtradeProvider()
    tracer = ProvenanceTracer(provider, recipes, year=TRADE_YEAR,
                              max_depth=2, max_partners=5)
    table = PenetrationTable(CensusProvider(), TRADE_YEAR)

    result = aggregate(basket, means, tracer, recipes, penetration=table)
    result.check_conservation()
    shipped = one_hop(basket, means, provider, TRADE_YEAR, penetration=table)
    w = weights(basket, means)

    countries = []
    for iso3 in sorted(set(result.origins) | set(shipped)):
        countries.append({
            "iso3": iso3,
            "name": _name(iso3),
            "recursive_share": round(result.origins.get(iso3, 0.0), 8),
            "one_hop_share": round(shipped.get(iso3, 0.0), 8),
        })

    items = []
    for i in basket.items:
        if not i.is_goods:
            continue
        naics = naics_for_hs6(i.hs6)
        pen = table.for_naics(naics) if naics else None
        trace = result.per_item.get(i.item_code)
        items.append({
            "item_code": i.item_code,
            "label": i.label,
            "branch": i.branch,
            "hs6": i.hs6,
            "naics": naics,
            "dollars": means.get(i.item_code, 0.0),
            "weight": round(w.get(i.item_code, 0.0), 8),
            "penetration": None if pen is None else round(pen.value, 6),
            "penetration_naics": None if pen is None else pen.naics,
            "penetration_grade": None if pen is None else pen.grade.name,
            "unresolved": None if trace is None else round(trace.unresolved, 6),
        })

    commit = subprocess.run(
        ["git", "rev-parse", "--short", "HEAD"],
        check=False,
        capture_output=True,
        text=True,
        cwd=REPO,
    ).stdout.strip()

    out = {
        "meta": {
            "source_repo": "github.com/deluair/supply-chain-atlas",
            "source_commit": commit,
            "ce_year": CE_YEAR,
            "trade_year": TRADE_YEAR,
            "market": basket.market,
            "total_annual_expenditures_usd": TOTAL_EXPENDITURES,
            "goods_items": len([i for i in basket.items if i.is_goods]),
            "service_items": len([i for i in basket.items if not i.is_goods]),
            "max_depth": 2,
            "max_partners": 5,
        },
        "headline": {
            "foreign_share_of_goods": round(result.foreign_share_of_goods, 8),
            "foreign_share_of_budget": round(result.foreign_share_of_budget, 8),
            "domestic_supply": round(result.domestic_supply, 8),
            "returned_domestic_value_added": round(
                result.returned_domestic_value_added, 8
            ),
            "unresolved": round(result.unresolved, 8),
            "unmeasured_weight": round(result.unmeasured_weight, 8),
            "goods_share_of_total": round(result.goods_share_of_total, 8),
        },
        "countries": countries,
        "items": items,
    }
    dest = REPO / "data" / "basket" / "tradeweave_export.json"
    dest.write_text(json.dumps(out, indent=1))
    h = out["headline"]
    print(f"wrote {dest}")
    print(f"  countries {len(countries)}  items {len(items)}  commit {commit}")
    print(f"  foreign goods {h['foreign_share_of_goods']:.4%}  "
          f"budget {h['foreign_share_of_budget']:.4%}  "
          f"domestic {h['domestic_supply']:.4%}  unresolved {h['unresolved']:.4%}")


if __name__ == "__main__":
    main()
