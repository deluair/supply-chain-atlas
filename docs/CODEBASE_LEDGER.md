# Codebase ledger

Standing map of what is true in this repository. Read this BEFORE any audit,
data-integrity check, or "is this right?" investigation, and write every new
finding back into it, dated. A fact rediscovered by a later audit means this
file failed.

Started 2026-08-21 from verified session findings. No boilerplate: everything
below was checked against a primary source or a passing test on the date given.

## Architecture truths

- The walk lives in `provenance.py` and alternates two layers: the recipe layer
  (what a good is made of, ESTIMATED) and the trade layer (where a country buys
  that input, MEASURED). `basket.py` is a CONSUMER of that walk, not a variant
  of it, and calls it through the same interface `trace` uses.
- `ProvenanceTracer.trace` takes a `Recipe`. A `Recipe` with `components=[]` is
  legitimate and traces correctly: the walk performs a trade hop on `recipe.hs6`
  and absorbs. This is how basket items with no curated bill of materials are
  traced. Verified 2026-08-21.
- `sources/base.py` defines the `TradeSharesProvider` protocol. A BACI-parquet
  backend implementing it drops in without the walk changing.
- Value conservation is enforced at two levels, both asserted in code:
  `TraceResult.check_conservation` per product and `BasketResult.check_conservation`
  per basket. Neither renormalises.

## Data and unit conventions

- Comtrade `primaryValue` is plain USD. BACI is thousands of USD. Never mix.
- Reference label tables are HS96 plus a patch file, while both Comtrade live
  data and the language model answer in HS2022. Codes created after 1996 are
  patched in explicitly. A model-proposed code that fails `hs6_labels()` is
  usually this vintage seam, not a hallucination: check before discarding.
- BLS Consumer Expenditure series id pattern is `CXU<item_code>LB1101M`, which
  is all consumer units, mean. In `cx.series` that decomposes as
  `demographics_code=LB11`, `characteristics_code=01`, `process_code=M`.
  The annual datapoint is the row whose `period` is `A01`.
- CE item hierarchy is implied by sort order, not by a parent column. Sort rows
  by `(subcategory_code, int(sort_sequence))`; a row is a leaf when the next
  row's `display_level` is less than or equal to its own. Verified 2026-08-21.
  An earlier attempt used `subcategory_code` as the parent key and produced
  identical child lists for `TVAUDIO` and `PETSPLAY`, which is the signature of
  this mistake.

## Verified figures, CE 2024, all consumer units, mean

Checked 2026-08-21 against the BLS API and independently against the
`cx.data.1.AllData` bulk file. Both agree.

| Quantity | Value |
|---|---:|
| Average annual expenditures (TOTALEXP) | 78,535 |
| 18 goods branch parents, summed | 23,668 |
| Goods leaves, 232 of them, summed | 23,433 |
| Goods share of total expenditure, branch level | 30.1% |
| Goods share of total expenditure, after services excluded | 28.4% |

Branch reconciliation: leaf sums match their parents within 2 dollars for
fifteen of eighteen branches. The three that do not are FOODHOME (-30),
MENBOYS (-101) and WMNSGRLS (-100), where BLS suppresses leaf detail. Total
gap -235. Carried as explicit residual items, never scaled across published
leaves.

Cross-check that passed: the published `APPAREL` aggregate (2,001) equals the
sum of its five component series (467 + 744 + 77 + 461 + 252).

## External service behaviour

- `www.bls.gov` returns **Access Denied** to automated retrieval. Never scrape it.
- `api.bls.gov/publicAPI/v2/timeseries/data/` works with **no API key**, POST
  JSON, maximum **25 series per request**. It has a daily request cap: roughly
  250 single-series requests in one afternoon returned `REQUEST_NOT_PROCESSED`
  on 2026-08-21. Always batch; never loop one code at a time.
- `download.bls.gov/pub/time.series/cx/` flat files require a `User-Agent`
  carrying a contact address. With one, they serve fine. These are the
  authoritative source for item and series codes and avoid the API cap entirely.
- Comtrade public preview needs no key and is throttled to 1 call per second in
  `comtrade.py`. Measured cost of tracing one basket item on 2026-08-21:
  **4.3 calls at max_depth=1, 20.3 calls at max_depth=2**. A full 211-item
  basket at depth 2 is roughly 4,300 calls and about 70 minutes cold, and is
  instant once cached.
- `stealth/ox-alpha` on OpenRouter: 1,048,576 context, zero price, and the only
  genuine "ox" match among 419 catalogue models as of 2026-08-21. It is a
  stealth model, so the provider logs prompts and completions. Public trade
  questions only.

## Known-intentional quirks

- `one_hop()` totals sum to LESS than 1.0. An item with no reported trade
  contributes nothing and is not renormalised. This is deliberate and mirrors
  `test_unresolvable_partners_are_not_redistributed`.
- The BEC end-use check in `llm/ox.audit` rejects components classed as
  `consumption`. That is correct for a bill of materials and **wrong** for a
  consumption basket, where final consumer goods are the entire point.
  `scripts/build_basket.py` deliberately applies no BEC check. Do not
  "harmonise" these two.
- The report's domestic row has no one-hop bar. A country does not import from
  itself, so the shipment view is structurally blind to domestic value added.
  Captioned in the report rather than hidden.

## Open issues

| Sev | Date | Issue |
|---|---|---|
| **HIGH** | 2026-08-21 | **No import penetration layer, and it dominates every basket figure.** `_expand_good` starts the walk by asking where the market IMPORTS a good from and distributes the entire weight across import partners. Nothing reserves a share for domestic production. A single-product trace is meant to answer "of what America imports, where did the value come from", so this is correct there. Applied to a spending-weighted basket it silently assumes 100% import penetration for every good, so `foreign_share_of_goods` is an UPPER BOUND, not an estimate. After the vintage repair the converged run gives foreign 93.38%, USA 5.25%, unresolved 1.37%. With unresolved down to 1.4% there is nowhere for domestic supply to hide, which makes the artifact unmistakable: the headline is very nearly one minus the small share recursion routes back to the US. A domestic share of 3.70% for American household goods is not credible on its face, which is how the issue surfaced. Compounding it, a good the USA reports no imports of is booked UNKNOWN rather than domestic, so the unresolved share hides real domestic supply. Closing this needs imports over apparent domestic consumption per HS6, which needs a domestic output source the repository does not carry. Reports are labelled UPPER BOUND until then. |
| low | 2026-08-21 | Household pickups are mapped to `870324` (spark-ignition passenger vehicles over 3000cc) along with SUVs and vans. Pickups proper are `870431`. The CE truck lines bundle all three and cannot be split, so one code must stand for the bundle. Recorded in `data/basket/SOURCES.md`. |
| low | 2026-08-21 | CE item "Books, digital books, or book subscriptions" (45 USD) is classified as a service. Physical books are traded goods under heading 4901; the CE line bundles them with digital subscriptions. Defensible either way, currently costing the goods basket 45 USD. |
| low | 2026-08-21 | Leaves plus the three residuals total 23,664 against a parent sum of 23,668. The missing 4 USD sits in branches whose individual shortfall is 2 USD or less, below the residual threshold. Documented, not padded. |
| low | 2026-08-21 | Eggs map to `040711`, which in HS2022 is fertilised eggs for incubation rather than table eggs (`040721`). The correct code carries almost no US trade and is absent from the label table, and US egg consumption is domestically supplied, so the 0.5% weight is parked here rather than churned. |
| low | 2026-08-21 | "Video game software" maps to `950450`, which is consoles and machines rather than software. 0.1% of weight. |
| low | 2026-08-21 | `BlsCeProvider` caches per chunk, keyed by a digest of the exact series ids in that chunk. Asking for a different set of codes refetches codes already held. Correct but not maximally efficient. |

## Resolved

| Date | Item |
|---|---|
| 2026-08-21 | **The basket build audited HS6 codes against the wrong vintage.** It checked that each code resolved in `hs6_labels()`, which is HS96. Live Comtrade serves HS2022. Fifteen goods items carrying 15.6% of basket weight were mapped to retired or split HS96 headings (`271000` gasoline, `950370` toys, `040700` eggs, `852812` televisions and others), returned zero partners, and were booked as unresolved. That was about 92% of all unresolved weight, and it silently understated every country, China worst because toys were among the dead codes. Remapped with every replacement probed against live Comtrade before acceptance. Unresolved fell from 17.01% to 1.37%. Guarded by `test_basket_vintage.py`. |
| 2026-08-21 | Selecting a replacement code by largest reported import value picked `271019` for gasoline, the residual subheading for kerosene, gas oil and fuel oils. Motor gasoline is a light oil under `271012`. Volume is not correctness, and this was the heaviest line in the basket. Corrected by hand. |
| 2026-08-21 | `llm/ox.audit` did not check whether a proposed component's HS6 equalled the finished product's HS6. ox-alpha proposed a power bank as HS 850760 containing lithium-ion cells also as HS 850760, a self-referential recipe worth 40% of the product, and the audit passed it silently. Check added, `tests/test_ox_audit.py`. |
| 2026-08-21 | Both car lines were mapped to `870332` and both truck lines to `870421`, the compression-ignition diesel codes, misrepresenting 23.7% of goods weight for a fleet that is overwhelmingly petrol. Corrected to `870323` and `870324`, pinned by `test_vehicle_lines_use_spark_ignition_codes`. |

## Verified clean

| Date | Scope | Method |
|---|---|---|
| 2026-08-21 | CE 2024 weights | Reproduced 23,668 and 78,535 through `BlsCeProvider` and independently from the bulk flat file. Apparel aggregate cross-check exact. |
| 2026-08-21 | Basket HS6 mappings | Every goods item resolves in `hs6_labels()`, asserted by `test_every_goods_item_has_a_resolvable_hs6`. All 24 service classifications reviewed by hand and correct. |
| 2026-08-21 | Report palette | `validate_palette.js` passes all six checks in both light and dark. Worst adjacent CVD separation 24.7 light, 26.8 dark, against a target of 8. |
