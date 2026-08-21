# Sources: US household consumption basket, 2024

## What is measured here

The dollar values in `leaves_2024.json` are MEASURED. They are annual mean
expenditures per consumer unit for calendar year 2024 from the US Bureau of
Labor Statistics Consumer Expenditure Survey (CE), vintage 2024.

## Series pattern and bulk file

Each leaf's value is the all-consumer-units annual mean for one CE item code,
read from the time series with id `CXU<item>LB1101M`: the `CXU` prefix (all
consumer units), the item code, and the `LB1101M` suffix (annual mean
expenditure). Values come from the `cx.data.1.AllData` bulk flat file,
retrieved 2026-08-21 from `https://download.bls.gov/pub/time.series/cx/`.
The item hierarchy comes from the `cx.item` file in the same directory.

## BLS access notes

`download.bls.gov` denies requests whose User-Agent header does not contain a
contact address, so every request carries a contact User-Agent. The
per-series API on `api.bls.gov` is subject to a daily request cap that this
project hit, which is why the bulk file is used instead. `www.bls.gov` blocks
automated clients outright; only the `download.bls.gov` and `api.bls.gov`
endpoints are usable.

## Leaf derivation algorithm

The 18 goods branches are the top-level CE item codes listed in
`scripts/build_leaves.py`. For each branch, descendants are read from
`cx.item` in `(subcategory_code, sort_sequence)` order. A descendant is a
leaf when it is the last descendant, or when the next descendant's
`display_level` is less than or equal to its own. A code with no descendants
is its own leaf. Each leaf keeps its 2024 annual mean if one exists; a leaf
without a usable value is dropped, never substituted.

## Residual items

The published leaves do not sum to their branch parents, because BLS
suppresses detail below the published level. Three branches have shortfalls
above 2 dollars, and each is carried as an explicit residual item rather than
silently lost or scaled across the published leaves:

| item_code | branch | shortfall (dollars) |
|---|---|---|
| FOODHOME_RESIDUAL | FOODHOME | 30 |
| MENBOYS_RESIDUAL | MENBOYS | 101 |
| WMNSGRLS_RESIDUAL | WMNSGRLS | 100 |

With these residuals the basket carries 23664 of the measured parent sum
of 23668 dollars per consumer unit. The remaining 4 dollars sit in branches
whose shortfall from parent is 2 dollars or less, below the residual
threshold, so they are left out rather than given residual items of their own.

## What is estimated

The good/service split and every HS6 mapping in
`us_household_2024.yaml` are ESTIMATED. They are judgement calls drafted by
stealth/ox-alpha via OpenRouter and audited in code against the vendored HS6
label tables in `data/reference/`. They are not measured, and no BLS or
customs publication states which HS6 code a CE item corresponds to. Every
goods item carries grade ESTIMATED and a mapping_note saying what the
mapping is based on. Items the pipeline could not classify carry grade
UNKNOWN and are excluded from goods weighting.

Country attribution is not affected by any of this: it comes from UN
Comtrade, always.

## Review corrections applied after the model pass

2026-08-21. Four vehicle mappings were reassigned during review. The model had
mapped both car lines to 870332 and both truck lines to 870421, which are the
compression-ignition (diesel) codes. The US household fleet is overwhelmingly
spark-ignition petrol, so those codes misrepresent 23.7% of goods weight.

| CE item | Was | Now | 2024 USD |
|---|---|---|---:|
| New cars (450110) | 870332 | 870323 | 670 |
| Used cars (460110) | 870332 | 870323 | 710 |
| New trucks (450210) | 870421 | 870324 | 1,800 |
| Used trucks (460901) | 870421 | 870324 | 2,108 |

BLS counts pickups, SUVs and vans in its truck lines. Most of those are
classified as passenger vehicles under heading 8703 with large petrol engines,
so 870324 represents the category better than a goods-vehicle code. Pickups
proper fall under 870431, which is a known simplification recorded here rather
than hidden.
