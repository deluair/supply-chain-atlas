# Supply Chain Atlas

Trace a product an American buys back through its bill of materials to the
countries where its value was actually created. Not the country on the label:
the countries at every tier behind it.

The project exists because the obvious answer is usually wrong. Here is the
single largest source of United States roasted-coffee imports in 2023, by the
country-of-shipment measure that customs data reports directly:

| One hop (country of shipment) | Share |
|---|---|
| Switzerland | 54.4% |
| Canada | 26.3% |
| Italy | 6.7% |
| Colombia | 3.4% |

Switzerland grows no coffee. Neither does Canada. What that table measures is
where the roasting happened, and roasting is the last step before the border.
Tracing the same product recursively, through Swiss and Canadian imports of
green beans, gives a different picture:

| Recursive (where value was created) | Share |
|---|---|
| Switzerland | 22.0% |
| **Brazil** | **14.8%** |
| **Colombia** | **13.0%** |
| Canada | 10.6% |
| Guatemala | 4.2% |
| Vietnam | 3.8% |

Brazil is the second largest contributor to American coffee and does not
appear in the one-hop table at all. Switzerland's remaining 22% is real: it is
roasting, packaging and brand value genuinely added in Switzerland. The
difference between the two tables is the entire point of this repository.

```
atlas trace roasted-coffee
```

## What is measured and what is not

This is the part that matters, and it is stated before the features on
purpose. The model has three layers and they do not have equal standing.

**The trade layer is measured.** Which countries a given country buys a given
six-digit HS good from, and in what proportion, comes from UN Comtrade. These
are reported customs statistics. When the model says 54.4% of US roasted
coffee imports came from Switzerland, that is a fact with a source.

**The recipe layer is estimated.** No open dataset publishes bills of
materials. They are commercial secrets. That a smartphone contains a
lithium-ion cell is common knowledge; that the cell is 5% of its ex-factory
value is an estimate, and this repository does not pretend otherwise. Every
component share is graded `ESTIMATED` in the data and rendered `[E]` in
output.

**The value-split layer is derived.** At each hop, incoming value splits into
domestic value added, where attribution stops, and embodied imports, where the
trace continues. Where a recipe exists its own split governs, because it is
product-specific. Otherwise the split comes from OECD TiVA `EXGR_FVA`, foreign
value added as a share of gross exports. That is a published measured
indicator, but it is an *industry* average: Swiss "food products" averages
coffee together with chocolate and dairy. Good on average for the industry,
not exact for the product.

Grades appear in every output:

```
[M] measured   [D] derived   [E] estimated   [?] unknown
```

### Value is conserved and gaps are visible

Every trace satisfies `resolved + unresolved == 1.0`, asserted in code on
every run. Weight that hits a depth cap, a cycle guard, a missing reporter or
an unresolvable partner aggregate is accumulated as `unresolved` rather than
quietly dropped or redistributed. A trace that only explains 90% of a product
says so:

| Product | Resolved | Unresolved |
|---|---|---|
| Roasted coffee | 99.0% | 1.0% |
| Smartphone | 98.0% | 2.0% |
| Cotton t-shirt | 90.5% | 9.5% |

An earlier version of the Comtrade reader normalised shares across the
partners it recognised, which silently handed unrecognised trade to the
countries it did know. That is fixed and there is a regression test for it
(`test_unresolvable_partners_are_not_redistributed`).

## How the recursion works

The walk alternates between the two layers:

```mermaid
flowchart TD
    BLS["BLS Consumer Expenditure 2024: 235 leaves (211 goods, 24 services)"]
    BASKET["Household Basket Layer (basket.py, ESTIMATED HS6 mappings)"]
    PEN["Import Penetration Split (Census AIES shipments + trade via hs_naics.csv)"]
    DOM["Domestic Supply Credit (57.61% of goods weight)"]
    WALK["Recursive Provenance Walk (provenance.py: cycle, depth, epsilon guards)"]
    BOM["Recipe / BOM Layer (recipe.py, ESTIMATED)"]
    TRADE["Bilateral Trade Layer (UN Comtrade HS6, MEASURED)"]
    TIVA["Value-Split Layer (OECD TiVA EXGR_FVA 2018, DERIVED)"]
    CONSERVE["Conservation Gate (resolved + unresolved == 1.0)"]
    OUT["Outputs (CLI tables, offline HTML report, TradeWeave JSON)"]

    BLS --> BASKET
    BASKET --> PEN
    PEN -->|"1 - penetration"| DOM
    PEN -->|"penetration (or 1.0 if agriculture)"| WALK
    WALK <--> BOM
    WALK <--> TRADE
    WALK <--> TIVA
    DOM --> CONSERVE
    WALK --> CONSERVE
    CONSERVE --> OUT
```

```
recipe layer   what a good is made of            ESTIMATED
trade layer    where a country buys that input   MEASURED
```

Roasted coffee (HS 090121) has a recipe saying it is mostly green coffee
(HS 090111). The United States imports roasted coffee from Switzerland; the
trade layer then asks where *Switzerland* imports green coffee from, and
Brazil appears. Without the recipe layer the trace would ask where Switzerland
imports *roasted* coffee from and would never reach a farm.

**Termination.** Trade networks contain cycles: the US imports a good from
China which imports it back from the US. Three guards, all enforced:

1. **Value decay**: each hop keeps only the foreign share, well under one, so
   weight falls geometrically.
2. **Cycle guard**: a `(good, country)` pair already on the current path is
   not expanded again.
3. **Depth and epsilon caps**, with anything they stop holding as
   `unresolved`.

**Terminal goods.** Raw materials (green coffee, raw cotton) stop the walk at
the producing country. A farm has no upstream HS6, and continuing past it
would invent a chain that does not exist.

## The three reference products

Chosen because they fail in different ways.

**Roasted coffee.** The entrepôt problem. The shipping country is a processor,
not a producer.

**Cotton t-shirt.** A genuine four-stage chain: garment, knitted fabric, yarn,
raw fibre. The result puts the **United States first at 10.7%**, ahead of
China at 8.5%, because American-grown cotton is spun abroad and returns
embodied in an imported garment. No one-hop method can see that. It is also
the messiest trace: 9.5% unresolved, mostly because the US reports
essentially zero raw-cotton imports (it is a major exporter), so that hop only
resolves once the trace has reached a spinning country.

**Smartphone.** The deepest. Six itemised components across semiconductors,
displays and cells.

| | Share |
|---|---|
| China | 44.9% |
| Taiwan | 14.6% |
| South Korea | 13.2% |
| Vietnam | 6.2% |
| Japan | 4.6% |

Taiwan at second place is the check that the pipeline is honest. Comtrade
files Taiwan under code 490, "Other Asia, nes". An early version of this code
carried a hand-written blacklist of non-country codes that included 490, so
Taiwan, the second largest source of US processor imports, was being dropped
and its share silently spread across everyone else. The same blacklist also
listed 251, which is France. Both were guesses and both were wrong. The
blacklist is gone; unresolvable codes now fail an explicit lookup and their
value is preserved as `unresolved`.

China's 44.9% should be read as an **upper bound**. The smartphone recipe's
25% residual covers final assembly together with components not itemised
(camera modules, enclosure, connectors, passives), and the model credits that
whole residual to the assembling country. Assembly labour proper is a low
single-digit share of ex-factory cost.

## The average American household

`atlas basket` builds a household basket from what Americans actually spend,
then traces every goods item in it. The weights come from the BLS Consumer
Expenditure Survey, 2024 vintage, all consumer units, mean (series pattern
`CXU<item>LB1101M`). Average annual expenditures per consumer unit are
$78,535.

The basket is built from the goods branches of that survey: 18 branches sum to
$23,668. Descending them gives 232 leaf items summing to $23,433, plus three
residual items whose leaf detail is suppressed (FOODHOME $30, MENBOYS $101,
WMNSGRLS $100). That is 235 basket items in total: 211 goods and 24 services.
Services are identified and excluded by construction, leaving $22,307 of
goods, which is 28.4% of the household budget.

Trace configuration: Comtrade 2023, max depth 2, at most 5 partners per hop.
All 211 goods items traced with zero failures. Every goods code is probed
against live Comtrade by `tests/test_basket_vintage.py`, because a code can
resolve in the HS96 label table and still be dead in the HS2022 data Comtrade
serves.

| Result | Share |
|---|---|
| Foreign value added in household goods spending | 39.76% |
| Foreign value added as a share of the total household budget | 11.29% |
| Made in the United States, measured by import penetration | 57.61% |
| Unresolved | 0.70% |

### The domestic share has to be measured, not assumed

The trade record only shows imports. A walk that starts there credits every
dollar of a good to foreign suppliers, which is right when the question is
"of the coffee America imports, where did the value come from" and badly wrong
when the question is "how much of what a household buys is foreign".

So each good is split before it is traced, by the import penetration of the
industry that makes it:

    penetration = imports / (shipments + imports - exports)

Shipments come from the Census Annual Integrated Economic Survey, imports and
exports from Census trade, both 2023, joined through an HS to NAICS
concordance in `data/reference/hs_naics.csv`. Only the imported part goes
through the walk; the rest is credited to domestic production. Penetration is
computed at the finest NAICS level where both shipments and trade exist,
walking up the hierarchy when a level is missing, and clamped into [0, 1]
because a few industries report more imports than apparent consumption.

Without this split the same basket returns 93.4% foreign, which is not a
dependency measure at all. It is very nearly one minus the small share that
recursion happens to route back to the United States.

The measured weighted mean penetration is 36.6% across measured goods (90.9%
of goods weight; 33.3% across all goods including unmeasured agriculture).

**External check.** The San Francisco Fed puts about 11% of US personal
consumption expenditures on imported goods and services for 2017
([FRBSF Economic Letter 2019-01](https://www.frbsf.org/research-and-insights/publications/economic-letter/2019/01/how-much-do-we-spend-on-imports/)).
This project gets 11.29% of the household budget from entirely different
inputs: BLS Consumer Expenditure weights rather than BEA PCE, and a recursive
Comtrade walk plus Census penetration rather than an input-output table. The
agreement is reassuring but it is not proof, and the two denominators are not
identical: the CE total excludes imputed rent and employer-paid healthcare,
which would push this figure up, while the numerator here excludes imported
services, which pushes it down.

### Recursive versus one-hop

Both series carry the same penetration split, so they are comparable. The
recursive column says where value was created; the one-hop column says only
what customs records, the country each good shipped from.

| Source | Recursive | One-hop | Gap |
|---|---|---|---|
| China | 7.47% | 6.83% | +0.64 pp |
| Mexico | 5.68% | 7.20% | -1.52 pp |
| Canada | 2.64% | 4.04% | -1.41 pp |
| Japan | 2.34% | 2.43% | -0.09 pp |
| Italy | 1.81% | 1.45% | +0.36 pp |
| Germany | 1.81% | 1.58% | +0.23 pp |
| Vietnam | 1.29% | 2.43% | -1.13 pp |

Gap values are computed from unrounded shares in `data/basket/tradeweave_export.json`
before rounding to two decimal places.

China is the one large source that customs UNDERSTATES: Chinese value reaches
American households embodied in goods shipped from somewhere else. Mexico,
Canada and Vietnam run the other way, because goods shipped from them carry
value created elsewhere. This is the roasted-coffee entrepot effect measured
across a whole household rather than one product.

### What is still missing

The Census survey frame does not cover agriculture, so fresh produce, nuts and
eggs have no penetration measure. That is 9.1% of goods weight, and those
items keep the old treatment of being counted as entirely imported, which
makes the foreign share slightly too high. The figure is reported on the
report page rather than buried.

### Cache warm-up

A cold run understates the foreign share and overstates unresolved until the
Comtrade cache saturates, because each newly resolved partner opens recursion
paths that were previously dead ends. Run it until the numbers stop moving.
The converged cache for this basket is about 2,040 Comtrade responses.

```bash
atlas basket
atlas basket --html report.html
atlas basket --no-penetration    # the old upper bound, for comparison
```

## Usage

```bash
uv sync                             # installs runtime + dev tools (pytest, ruff)
cp .env.example .env                # optional: CENSUS_API_KEY / OPENROUTER_API_KEY

uv run atlas list                   # available recipes
uv run atlas trace roasted-coffee   # trace, with an evidence-graded tree
uv run atlas trace smartphone --depth 3 --json out.json
uv run atlas validate               # check every recipe
uv run atlas propose "a stainless steel kitchen knife"
```

Comtrade, BLS, and Census responses are cached under `data/cache/`, so a
repeated trace or basket run is offline and reproducible. A cold smartphone
trace makes about 250 lookups against a rate-limited public Comtrade endpoint
and takes a few minutes. Cold `atlas basket` runs require a free
`CENSUS_API_KEY` (see `.env.example`) for Census AIES and trade lookups unless
`--no-penetration` is passed.

### The language model

`atlas propose` drafts a bill of materials using **`stealth/ox-alpha`** via
OpenRouter, resolved by querying the model catalogue rather than assumed. It
is the only genuine "ox" match among 419 models; 1M context, free, with
reasoning.

Three things to know:

- It is a **stealth model**: the provider logs prompts and completions. Do not
  route anything confidential through it. Public trade questions are fine.
- Despite advertising `response_format`, it does **not** enforce the JSON
  schema and wraps replies in markdown fences with its own field names. The
  client parses defensively and normalises aliases.
- **It never touches country attribution.** It proposes what a product is made
  of. Where those inputs come from is always Comtrade.

Every draft is audited against data the model does not control: whether the HS
code resolves, and whether the UN Broad Economic Categories classify it as an
intermediate good. Drafts land in `_draft.yaml` for review, not into a trace.

## Where ground truth runs out

Honest limits, in rough order of severity.

1. **Bills of materials are not open data.** This is the binding constraint.
   Everything else is downstream of it. Firm-level truth would need customs
   bill-of-lading records (Panjiva, ImportGenius), SEC conflict-minerals
   filings, or published supplier lists.
2. **Value shares are not measured.** A teardown gives a cost structure for
   one model of one product in one year, not an industry average.
3. **TiVA is an industry average**, and only 94 economies to 2020. The model
   defaults to 2018 to avoid the pandemic distortion.
4. **Comtrade reports the country of shipment**, not origin. Transshipment
   through Hong Kong, Singapore or the Netherlands attributes value to the
   entrepôt. Recursion mitigates this but does not eliminate it.
5. **Classification vintage seam.** BACI reference tables are HS96; live
   Comtrade is HS2022. Codes created after 1996 (smartphones, lithium-ion
   cells, flat panel display modules) are patched in explicitly. See
   `data/reference/SOURCES.md`.
6. **No mass or physical accounting.** Everything is value. A trace cannot
   currently answer how many kilograms of cobalt are in a phone.
7. **The basket layer is goods only, and agriculture has no import
   penetration measure.** A household basket weighted by BLS Consumer Expenditure
   Survey 2024 exists (`atlas basket`), but it covers goods only: services are
   excluded by construction. The HS6 mapping per survey item is ESTIMATED,
   drafted by the model and audited in code. Import penetration now splits
   each good into an imported and a domestic part, but the Census survey frame
   excludes agriculture, so 9.1% of goods weight still carries the old
   assumption of being entirely imported. See "The average American household"
   above.

## Layout

```
src/atlas/
  evidence.py      the grading scheme every fact carries
  recipe.py        bill-of-materials model, with share reconciliation (skips _draft.yaml)
  provenance.py    the recursive walk, cycle guards, value conservation
  absorption.py    domestic/foreign split, from OECD TiVA
  reference.py     HS labels, country codes, BEC end use
  naics.py         longest-prefix HS2/HS4 to US NAICS concordance
  penetration.py   Census import penetration with 6->3 digit hierarchy fallback
  basket.py        CE household basket weights, penetration split, and one-hop contrast
  report.py        pure offline standalone HTML report generator
  cli.py           Typer CLI (`atlas list|trace|validate|propose|agent|basket`)
  sources/         measured data providers (Comtrade, BLS CE, US Census; BACI protocol)
  llm/             ox-alpha bill-of-materials proposer, audit, and scoped agent loop
data/
  recipes/         one YAML per curated product (five recipes across three chains)
  basket/          BLS CE 2024 leaves, HS6-mapped basket YAML, TradeWeave JSON export
  reference/       vendored lookup tables, provenance in SOURCES.md
  cache/           Comtrade, BLS, and Census API responses (gitignored)
scripts/
  build_leaves.py          extracts CE 2024 leaf expenditures from BLS bulk flat files
  build_basket.py          classifies leaves and audits HS6 mappings into basket YAML
  fix_vintage.py           probes HS96->HS2022 dead codes against live Comtrade
  export_for_tradeweave.py writes dated JSON artifact for TradeWeave consumption
  verify.sh                local CI gate: lint, recipe check, offline tests, leak scan
docs/
  CODEBASE_LEDGER.md       verified truths, external API quirks, open/resolved issues
  trace-*.json             saved 2023 trace snapshots for the three reference products
```

`sources/base.py` defines a `TradeSharesProvider` protocol. A BACI-parquet
backend implementing it would drop in without the walk changing, which is the
intended path once a full exporter x importer x HS6 matrix is available.

## Verification and tests

Run the full local verification suite (lint, recipe validation, offline tests,
privacy/path-leak scan, relative-link check, and zero-hosted-CI check):

```bash
bash scripts/verify.sh
```

The test suite contains **102 tests**:

- **87 offline tests** (`uv run pytest -m "not network" -q`): value
  conservation, cycle termination, missing data surfacing as `unresolved`,
  Taiwan (490) and canonical Germany (276) country-code regressions, TiVA
  median fallback check, offline provider/cache/unit-conversion tests
  (Comtrade, BLS, Census), NAICS concordance and penetration hierarchy tests,
  HTML report consistency and escaping, LLM JSON extraction/audit and agent
  guardrails, CLI commands, and committed export/trace snapshot integrity.
- **15 network/cache tests** (`uv run pytest -m network -q`): live probes
  against BLS CE 2024, Census AIES/trade 2023 (requires `CENSUS_API_KEY` when
  cold), and UN Comtrade 2023 across all 211 goods codes.
