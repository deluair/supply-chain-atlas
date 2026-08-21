# Average American dependency on global supply chains

Design, 2026-08-21.

## Problem

The repository traces one product at a time. `atlas trace roasted-coffee`
answers "where does the value in American coffee come from". It cannot answer
"how much of what an American household buys is foreign value added", because
nothing weights products by what households actually spend. README limitation
7 records this gap: the average American is not modelled.

This design closes it, and adds the first visual output the project has had.

## What gets measured

Three figures, each labelled with its evidence grade.

1. **Goods dependency (primary).** Foreign value added as a share of household
   spending on goods, computed by running the existing recursive walk over a
   spending-weighted basket.
2. **Budget dependency (secondary).** The same figure rescaled by the goods
   share of total household expenditure, answering "of every dollar a
   household spends, how much is foreign value added in goods". It is strictly
   derived from (1); it is not a second measurement, and services are excluded
   by construction rather than assumed to be domestic.
3. **The one-hop contrast.** The same basket measured by country of shipment,
   which is what customs data reports directly, against the recursive result.
   This is the founding insight of the repository applied to a household
   instead of a single product, and it is the lead chart.

The engine invariant carries through to the aggregate: weighted
`resolved + unresolved == 1.0` across the whole basket, asserted in code.
Categories the walk cannot explain stay visible as unresolved weight and are
never redistributed across the countries the model happens to know.

## Verified data anchors

Established 2026-08-21 against the BLS public API, series IDs validated
against `download.bls.gov/pub/time.series/cx/cx.series`.

Consumer Expenditure Survey, 2024, all consumer units, mean, table 1101
(series pattern `CXU<item>LB1101M`):

| Item code | Category | 2024 USD | Share of goods |
|---|---|---:|---:|
| FOODHOME | Food at home | 6,224 | 26.3% |
| VEHPURCH | Vehicle purchases (net outlay) | 5,337 | 22.5% |
| GASFUEL | Gasoline and other fuels | 2,645 | 11.2% |
| HHFURNSH | Household furnishings and equipment | 2,414 | 10.2% |
| PETSPLAY | Pets, toys, hobbies, playground equipment | 1,069 | 4.5% |
| TVAUDIO | Audio and visual equipment and services | 965 | 4.1% |
| HKPGSUPP | Housekeeping supplies | 877 | 3.7% |
| WMNSGRLS | Women and girls apparel | 744 | 3.1% |
| DRUGS | Drugs | 658 | 2.8% |
| PERSPROD | Personal care products | 499 | 2.1% |
| MENBOYS | Men and boys apparel | 467 | 2.0% |
| FOOTWEAR | Footwear | 461 | 1.9% |
| TOBACCO | Tobacco products and smoking supplies | 352 | 1.5% |
| ALCHOME | Alcoholic beverages at home | 269 | 1.1% |
| OTHAPPRL | Other apparel products and services | 252 | 1.1% |
| MEDSUPPL | Medical supplies | 233 | 1.0% |
| READING | Reading | 125 | 0.5% |
| INFANT | Children under 2 apparel | 77 | 0.3% |
| | **Goods total** | **23,668** | 100.0% |
| TOTALEXP | Average annual expenditures | 78,535 | |

Goods share of total expenditure: **30.1%**. The share column sums to
99.9%, not 100.0%: each row is rounded to one decimal independently, and
the rounding is not redistributed to force a total.

### Basket granularity: leaves, not aggregates

The eighteen category aggregates above are the weight *frame*, not the basket
itself. Several of them mix goods with services and would overstate goods
dependency if traced as units. Measured 2026-08-21 from the CE hierarchy:

- `TVAUDIO` (965) is mostly services: cable and satellite television 454,
  video rental and streaming 185, audio streaming 35, satellite radio 20,
  online gaming 11. Roughly 260 is goods.
- `OTHAPPRL` (252) is about 58% goods: jewelry 90, watches 26, sewing
  materials 30, with the balance laundry, tailoring and repair services.

The basket is therefore built from **leaf items**, each classified goods or
service, and only goods leaves are traced. Descending the eighteen branches to
their leaves yields **232 leaf items totalling 23,433 USD**, against the
category-aggregate total of 23,668.

Leaf sums reconcile to their parents within rounding (delta of 2 USD or less)
for sixteen of the eighteen branches. Two do not:

| Branch | Parent | Leaf sum | Delta |
|---|---:|---:|---:|
| MENBOYS | 467 | 366 | -101 |
| WMNSGRLS | 744 | 644 | -100 |

BLS suppresses some apparel leaf detail. That shortfall is **not** scaled away
across the published leaves, because redistributing unexplained weight is the
exact failure this project exists to avoid. Each of those two branches carries
an explicit residual item, graded, mapped to the branch's dominant HS heading,
and visible in the report as such.

Integrity check that passed during verification: the published `APPAREL`
aggregate (2,001) equals the sum of its five component series (MENBOYS 467,
WMNSGRLS 744, INFANT 77, FOOTWEAR 461, OTHAPPRL 252). The category tree is
internally consistent, so summing selected leaves is a sound way to build the
goods total.

### Access constraints, discovered by testing

- `www.bls.gov` HTML returns **Access Denied** to automated retrieval. Do not
  scrape it.
- `api.bls.gov/publicAPI/v2/timeseries/data/` works **without a key** for this
  purpose (25 series per request, POST JSON). This is the intended path.
- `download.bls.gov` flat files work when a `User-Agent` carrying a contact
  address is sent, and are the authoritative source for item and series codes.

## Layers and grades

| Layer | Source | Grade |
|---|---|---|
| Category spending | BLS CE 2024, `CXU*LB1101M` | `[M]` measured |
| Category to representative HS6 | curated, per-item note | `[E]` estimated |
| Import shares per HS6 | UN Comtrade | `[M]` measured |
| Bills of materials | existing recipes | `[E]` estimated |
| Value split per hop | OECD TiVA `EXGR_FVA` | `[D]` derived |

The curated mapping is the weakest joint in the chain and is treated as such.
Every basket item states, in one sentence, why its HS6 represents its spending
category. That sentence is the reviewable artefact. No item may carry a
mapping note that merely restates the category name.

## Components

```
src/atlas/sources/bls.py   CE series client, cached on disk like Comtrade
src/atlas/basket.py        basket load, weight computation, aggregation
src/atlas/report.py        standalone HTML render
data/basket/us_household_2024.yaml   232 leaves, goods flag, HS6, note
data/basket/SOURCES.md
```

Each has one job and a stated dependency:

- `sources/bls.py` turns a list of CE series IDs into `{item_code: dollars}`
  for a given year. Depends on the network and a cache directory. Knows
  nothing about baskets, HS codes or tracing.
- `basket.py` loads the YAML, attaches measured weights from `sources/bls.py`,
  calls the existing walk once per item, and folds the per-item country
  distributions into one weighted distribution. Depends on `provenance` through
  the same interface `trace` already uses. Emits a plain result object.
- `report.py` turns that result object into HTML. Depends on nothing but the
  result object, so it is testable without network or model access.

Nothing in the existing engine changes shape. `basket.py` is a consumer of the
current walk, not a modification of it.

## CLI

```
atlas basket                      table output, both headline figures
atlas basket --html report.html   standalone HTML report
atlas basket --refresh            re-fetch CE weights rather than use cache
```

## Visualization

One self-contained HTML file: no server, no external assets, theme-aware,
diffable in git. Sections:

1. Headline figures with grades attached.
2. One-hop versus recursive, side by side. The lead chart.
3. Source-country ranking for the whole basket.
4. Per-category breakdown, each with its resolved and unresolved split.
5. Evidence legend and the limitations, carried from the README rather than
   rewritten, so the two cannot drift apart.

The report is additionally published as an Artifact so the result has a link.

## Testing

- CE client returns 78,535 for `CXUTOTALEXPLB1101M` in 2024. This is a real
  regression test against a published figure, not a fixture invented here.
- Basket weights sum to 1.0 within tolerance.
- Aggregate `resolved + unresolved == 1.0`, the existing invariant lifted to
  the basket level.
- A basket item whose trace fails contributes its full weight to unresolved
  and does not silently vanish, mirroring
  `test_unresolvable_partners_are_not_redistributed`.
- `report.py` renders from a fixture result object with no network access.

## Build method

Implementation is carried out by `stealth/ox-alpha` through the existing
`atlas agent` harness, in staged briefs rather than one long run. Each stage
is narrow, ends in a passing test, and is reviewed before the next begins:

1. `sources/bls.py` plus its cache and the 78,535 regression test.
2. Basket schema and loader, with the weight-sum test.
3. Aggregation and the value-conservation invariant.
4. One-hop comparison path.
5. `report.py` and the HTML.

The model writes the code. The quality gate is held outside the model: no
stage is accepted on the model's own assurance that it works.

## Folded-in fixes

- `llm/ox.py` `audit()` does not check whether a proposed component's HS6
  equals the finished product's HS6. Found 2026-08-21 when ox-alpha proposed a
  lithium-ion power bank as HS 850760 containing lithium-ion cells as HS
  850760, a self-referential recipe worth 40% of the product that the audit
  passed silently. Add the check.
- Record the BLS access constraints above in `data/basket/SOURCES.md`.

## Out of scope

Services, which are roughly 70% of household expenditure and mostly have no HS
code. Firm-level attribution. Physical mass or material accounting. Income
quintiles or regional baskets, both of which the CE publishes and either of
which is a later, easy extension once the basket layer exists.
