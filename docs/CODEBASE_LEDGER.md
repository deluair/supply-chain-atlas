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
| med | 2026-08-21 | The Census AIES frame excludes agriculture (NAICS 11) and mining (21), so fresh produce, nuts and eggs have no penetration measure. 9.1% of goods weight keeps the entirely-imported assumption, which biases the foreign share upward. Closing it needs a USDA or Census of Agriculture output series. |
| low | 2026-08-21 | The HS to NAICS concordance is held at HS2 and HS4 level, not per HS6. That matches the granularity at which penetration itself resolves, but it means two HS6 lines in the same heading always share an industry. |
| low | 2026-08-21 | Household pickups are mapped to `870324` (spark-ignition passenger vehicles over 3000cc) along with SUVs and vans. Pickups proper are `870431`. The CE truck lines bundle all three and cannot be split, so one code must stand for the bundle. Recorded in `data/basket/SOURCES.md`. |
| low | 2026-08-21 | CE item "Books, digital books, or book subscriptions" (45 USD) is classified as a service. Physical books are traded goods under heading 4901; the CE line bundles them with digital subscriptions. Defensible either way, currently costing the goods basket 45 USD. |
| low | 2026-08-21 | Leaves plus the three residuals total 23,664 against a parent sum of 23,668. The missing 4 USD sits in branches whose individual shortfall is 2 USD or less, below the residual threshold. Documented, not padded. |
| low | 2026-08-21 | Eggs map to `040711`, which in HS2022 is fertilised eggs for incubation rather than table eggs (`040721`). The correct code carries almost no US trade and is absent from the label table, and US egg consumption is domestically supplied, so the 0.5% weight is parked here rather than churned. |
| low | 2026-08-21 | "Video game software" maps to `950450`, which is consoles and machines rather than software. 0.1% of weight. |
| low | 2026-08-21 | `BlsCeProvider` caches per chunk, keyed by a digest of the exact series ids in that chunk. Asking for a different set of codes refetches codes already held. Correct but not maximally efficient. |
| low | 2026-12-24 | Three minor basket goods headings (`210120` frozen juices $3, `845210` sewing machines $5, `950590` boys' costumes $4; $12 total, 0.05% of goods weight) have no entry in `data/reference/hs_naics.csv`, so they sit in `unmeasured_weight`. Left aligned with the committed `tradeweave_export.json` until the next full basket export. |
| low | 2026-12-25 | WCO HS2022 audit of `data/reference/hs6_labels_extra.csv` showed three basket lines are mapped to narrow HS2022 subheadings (`180320` Nuts -> `080292` shelled pine nuts; `320221` Lamps/fixtures -> `940541` photovoltaic LED luminaires; `370110` Boys' coats -> `620120` wool overcoats). Labels in `hs6_labels_extra.csv` now reflect exact official WCO HS2022 text; remapping those basket HS6 codes awaits the next live Comtrade probe pass. |

## Resolved

| Date | Item |
|---|---|
| 2026-12-25 | **Wave 11 Part 14 LDC graduation, preferential tariff-cliff & RMG demand calibration + deep core solver hardening.** Vendored primary-source policy pack (`data/reference/apparel_policy_2026_12_25.json`, `19 VERIFIED` / `1 COULD_NOT_CONFIRM`) and pure calibration/tariff-stack evaluator (`src/atlas/policy.py`) reflecting UNGA `A/RES/81/8` (`2029-11-24` Bangladesh/Nepal LDC deferral, 43 LDCs, 2026 CDP `E/2026/33` scores, automatic TRIPS pharma/Art. 66.1 waiver extension despite WTO MC14 non-adoption), Regulation (EU) `2026/1395` (`~2032-11-24` EBA cliff, abolished `7.4%` GSP+ cap, Art. 33 `37%/6%` automatic textile safeguard stripping Standard GSP & GSP+), UK DCTS `2026-01-01` single-stage RoO + 18-country Asia cumulation, Japan statutory 3-yr GSP (`WT/COMTD/N/2/Add.20`) + `2026-02-06` EPA (`7,379` lines / `97%` duty-free), Canada `SOR/2023-207`, Australia `COULD_NOT_CONFIRM` (`null` codified post-grad duration), expired Sec. 122 (`2026-07-24`) vs. active U.S. Sec. 301 Forced Labor (`FR 2026-15181`: BGD/IND `+10.0%` vs. VNM/CHN `+12.5%`, Dec 3 excess-capacity proposals `in_force=false`), and Jan-Oct 2026 U.S. (`$6.67B` / `10.37%`) & EU-27 (`EUR 15.13B` / `19.02%`) HS 61-62 demand plus Part 12 Hormuz/Drewry/cotton/Brent benchmarks. Fixed verified core defects across `metrics.py`, `provenance.py`, `basket.py`, `penetration.py`, and `cli.py`: `tol=NaN`/out-of-range conservation bypass and `ZeroDivisionError` guards, `hhi_lower <= hhi_cond <= hhi_upper` ordering fix, sub-`1e-6` upward rounding-drift normalization in `leontief_equilibrium` and `ProvenanceTracer`, `BasketResult.check_conservation` `domestic_supply <= domestic_total` and `foreign_share_of_goods` consistency assertions, `PenetrationTable` `NaN`/negative trade rejection before level fallback, penetration value bounds validation in `basket.py`, and malformed basket JSON validation in `atlas risk`. Added 5 targeted invariant tests (`tests/test_policy_calibration_2026.py`; 126 offline / 141 total). |
| 2026-12-25 | **Wave 6A deep edge-case hardening & benchmark showcase pass.** Closed IEEE-754 `NaN`/`Inf` bypasses across all four conservation gates (`TraceResult.check_conservation`, `TraceResult.check_tree_conservation`, `BasketResult.check_conservation`, `LeontiefResult.check_conservation`). Eliminated HHI bound inversions on rounded JSON exports (`|sum - 1| <= tol`) and 1-ULP single-origin cancellation in `metrics.concentration_metrics` by normalizing sub-`tol` drift and computing `HHI_upper = (s_max + u)^2 + sum(s_i^2 for i>=2)`. Hardened `ProvenanceTracer` to merge duplicate/mixed-case partners, sort descending before `max_partners` slicing, validate `market` and custom `domestic_share`, and honor customized curated recipes passed to `trace()`. Consolidated historical M49 duplicates by ISO3 in `ComtradeProvider`, switched cache `_atomic_write_text` helpers across all three providers to unique `NamedTemporaryFile` writes, normalized mixed-case keys and validated shares in `basket.py` and `metrics.py`, guarded YAML loaders against non-mapping inputs and duplicate recipe slugs, hardened `atlas risk`/`trace`/`basket` CLI error paths and `"unbounded"` N_eff formatting, fixed `ox._parse_share` double-division on `">100%"` strings, boolean share rejection, empty-component audit, multi-fence JSON extraction, `.env` UTF-8 BOM / last-assignment support, and `agent.py` `git ... push` / `rm --recursive` guardrails. Added 8 adversarial/property tests (`tests/test_adversarial_hardening.py`; 121 offline / 136 total) and verified 2026-12-25 trade benchmarks plus BibTeX citation in `README.md`. |
| 2026-12-25 | **Public-showcase reproducibility & security polish.** Added a zero-dependency `.env` loader (`src/atlas/env.py`) so copying `.env.example` to `.env` works out of the box for `CENSUS_API_KEY`, `OPENROUTER_API_KEY`, and `ATLAS_MODEL` while ignoring `.env.example` placeholders, and scrubbed personal shell/dotfiles fallbacks from `census.py` and `ox.py`. Fixed three edge cases: `llm/ox.py` `audit()` now validates finished-product HS6 shape; `ProvenanceTracer.trace()` now honors a standalone curated `Recipe` even if not pre-registered in `recipes_by_hs6`; and `atlas trace --json` serializes infinite `effective_suppliers_upper` (when `unresolved == 1.0`) as strict JSON `null` with `allow_nan=False`. Hardened `scripts/verify.sh` leak regexes and recursive `docs/` link scanning, and tightened the SR 26-2 citation in `README.md` (`SR 11-7 and SR 21-8`). |
| 2026-12-25 | **Deep quantitative economics, data-integrity & concentration upgrade.** Fixed cycle-guard accounting in `provenance.py` so cycle-terminated weight is booked as `unresolved` (`Grade.UNKNOWN`) rather than falsely credited as 100% supplier domestic value added, and enforced double-entry tree conservation (`TraceResult.check_tree_conservation`) across head cutoffs, component cutoffs, and tail nodes. Fixed two major HS-to-TiVA ISIC Rev. 4 misclassifications via `data/reference/hs4_tiva_activity.csv` (refined petroleum `2710` -> `C19` instead of crude extraction `B05_06`; semiconductors/computers/displays `8471`, `8473`, `8517`-`8529`, `8534`, `8541`-`8542` -> `C26` instead of `C27`/`C28`; roasted coffee & tea -> `C10T12`). Filtered OECD TiVA economy medians strictly to the **76 covered economies** (excluding 18 multi-country regional blocs previously miscounted as economies) with 2-tier industry-median fallback and updated `DEFAULT_FOREIGN_SHARE` to the 76-economy merchandise-goods median (`0.2755`). Fixed double-encoded UTF-8 mojibake for Côte d'Ivoire, Curaçao, Saint Barthélemy, and Türkiye in `countries_m49.csv` and `tradeweave_export.json`; excluded non-country BACI aggregate placeholders (`697`/`R20`, `711`/`ZA1`) from `m49_to_iso3()`; corrected garbled WCO HS2022 labels in `hs6_labels_extra.csv`. Hardened `penetration.py` (skip trade calls when shipments are absent, canonicalize cache keys), `basket.py` (Koopman-Wang-Wei four-way accounting identity exposing `1.94%` US returned domestic value added, duplicate/negative/TOTALEXP validation), `recipe.py` (HS6 validation, self-reference warning, zero spurious warnings on bare recipes), `sources/*.py` (Census `D`/`S`/`X`/`N` and BLS `-` suppression handling, `math.isfinite` guards, atomic cache writes), `llm/ox.py` (`assembly_value_share` normalization, multi-brace JSON extraction), and `cli.py` (hard-error exit code on `validate`, year-keyed `TOTALEXP`, offline `atlas risk` diagnostics). Added `src/atlas/metrics.py` with sharp distribution-free HHI bounds under unresolved weight, chokepoint transit exposure, entrepot L1/TV reallocation, and an exact Gaussian-elimination Leontief equilibrium solver `(I - A) X = B`. |
| 2026-12-24 | **Repo audit & hardening pass.** Fixed internal contradiction in `report.py` (limitations claimed "No import penetration layer" even when penetration was active); made `recipe.load_all` skip underscore-prefixed drafts like `_draft.yaml`; prevented `BlsCeProvider._fetch_chunk` from caching `REQUEST_NOT_PROCESSED` failures; fixed `ox.py` JSON extraction for braces inside string literals and string decimal shares (`"0.30"` was divided by 100); imported missing `TraceResult` in `basket.py`; guarded `ComtradeProvider` against string `"0"` World partner codes and `PenetrationTable` against zero-import net-export `inf`; removed personal gmail address from `scripts/build_leaves.py` `USER_AGENT`; marked 15 live-API tests `@pytest.mark.network`, added 27 offline unit/integrity tests (87 offline, 102 total), added `scripts/verify.sh` local CI gate, and brought `ruff check` to zero errors. |
| 2026-08-21 | **The missing import penetration layer, previously the one HIGH issue, is now built.** The walk starts from the import record and so credited every dollar of every good to foreign suppliers, making the basket a 93.4% ceiling rather than a measure. Each good is now split before tracing by the import penetration of the industry that makes it: imports over apparent domestic consumption, from Census AIES shipments and Census trade for 2023, joined by `data/reference/hs_naics.csv`. Result: foreign value added is 39.76% of household goods spending and 11.29% of the total budget, with 57.61% made at home and 0.70% unresolved. The 11.29% agrees closely with the SF Fed estimate of about 11% of PCE (FRBSF Economic Letter 2019-01) from wholly independent inputs. |
| 2026-08-21 | `one_hop` did not take the penetration split, so after the layer landed the lead chart compared a penetration-adjusted recursive series against an unadjusted shipment series. Canada showed 2.6% against 14.9%, a gap that was mostly penetration rather than the entrepot effect the chart claims to show. Both series now take the same split. |
| 2026-08-21 | **The basket build audited HS6 codes against the wrong vintage.** It checked that each code resolved in `hs6_labels()`, which is HS96. Live Comtrade serves HS2022. Fifteen goods items carrying 15.6% of basket weight were mapped to retired or split HS96 headings (`271000` gasoline, `950370` toys, `040700` eggs, `852812` televisions and others), returned zero partners, and were booked as unresolved. That was about 92% of all unresolved weight, and it silently understated every country, China worst because toys were among the dead codes. Remapped with every replacement probed against live Comtrade before acceptance. Unresolved fell from 17.01% to 1.37%. Guarded by `test_basket_vintage.py`. |
| 2026-08-21 | Selecting a replacement code by largest reported import value picked `271019` for gasoline, the residual subheading for kerosene, gas oil and fuel oils. Motor gasoline is a light oil under `271012`. Volume is not correctness, and this was the heaviest line in the basket. Corrected by hand. |
| 2026-08-21 | `llm/ox.audit` did not check whether a proposed component's HS6 equalled the finished product's HS6. ox-alpha proposed a power bank as HS 850760 containing lithium-ion cells also as HS 850760, a self-referential recipe worth 40% of the product, and the audit passed it silently. Check added, `tests/test_ox_audit.py`. |
| 2026-08-21 | Both car lines were mapped to `870332` and both truck lines to `870421`, the compression-ignition diesel codes, misrepresenting 23.7% of goods weight for a fleet that is overwhelmingly petrol. Corrected to `870323` and `870324`, pinned by `test_vehicle_lines_use_spark_ignition_codes`. |

## Verified clean

| Date | Scope | Method |
|---|---|---|
| 2026-08-21 | CE 2024 weights | Reproduced 23,668 and 78,535 through `BlsCeProvider` and independently from the bulk flat file. Apparel aggregate cross-check exact. |
| 2026-08-21 | Basket HS6 mappings | Every goods item resolves in `hs6_labels()`, asserted by `test_every_goods_item_has_a_resolvable_hs6`. All 24 service classifications reviewed by hand and correct. |
| 2026-08-21 | Import penetration | Petroleum refineries 0.108115, motor vehicles 0.389602 via hierarchy fallback, toys 1.066009 clamped to 1.0, all pinned as tests. Weighted mean across the basket 36.6%. Budget figure 11.29% cross-checks against FRBSF Economic Letter 2019-01. |
| 2026-08-21 | Report palette | `validate_palette.js` passes all six checks in both light and dark. Worst adjacent CVD separation 24.7 light, 26.8 dark, against a target of 8. |
