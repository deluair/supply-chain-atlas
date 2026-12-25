# Supply Chain Atlas

Trace a consumer product back through its bill of materials and bilateral trade
network to the countries where its value was actually created, and measure
supply-chain concentration, transit chokepoints, and entrepot distortion with
exact value conservation.

The project exists because customs country-of-shipment statistics answer the
wrong question for global value chains. Here is the largest reported source of
United States roasted-coffee imports in 2023 by country of shipment (one hop):

| One hop (country of shipment) | Share |
|---|---:|
| Switzerland | 54.4% |
| Canada | 26.3% |
| Italy | 6.7% |
| Colombia | 3.4% |

Switzerland grows no coffee. Neither does Canada. One-hop customs data records
where roasting happened, the last border before arrival. Tracing the same
product recursively through Swiss and Canadian imports of green coffee beans
gives the value-added origin distribution:

| Recursive (where value was created) | Share |
|---|---:|
| Switzerland | 22.0% |
| **Brazil** | **14.8%** |
| **Colombia** | **13.0%** |
| Canada | 10.6% |
| Guatemala | 4.2% |
| Vietnam | 3.8% |

Brazil is the second largest value contributor to US roasted coffee imports and
does not appear in the one-hop table at all. Switzerland's remaining 22.0% is
real domestic value added from roasting, packaging, and margin, yet **54.4%**
of US roasted coffee still transits through Switzerland as a processing
chokepoint (a 2.47x transit-to-value-added leverage ratio).

```bash
uv run atlas trace roasted-coffee
uv run atlas risk docs/trace-roasted-coffee.json
```

## What is measured and what is not

The model separates three epistemic layers and attaches an explicit grade to
every record so estimates are never reported as official measurements.

**The trade layer is measured (`[M]`).** Bilateral HS6 import shares come from
UN Comtrade (and support a drop-in CEPII BACI backend via
`TradeSharesProvider`). When the model reports that 54.4% of US roasted coffee
imports shipped from Switzerland, that is a dated customs statistic.

**The recipe layer is estimated (`[E]`).** No open dataset publishes firm-level
bills of materials. That a smartphone contains a lithium-ion battery cell is
public knowledge; that the cell is 5% of ex-factory value is an engineering
estimate, graded `ESTIMATED` in data and rendered `[E]` in output.

**The value-split layer is derived (`[D]`).** At each hop without a curated
product recipe, incoming value splits into domestic value added (attribution
stops) and embodied foreign inputs (the trace continues) using OECD TiVA
`EXGR_FVA` (foreign value added as a percentage of gross exports, 2018 vintage,
76 covered economies). Longest-prefix HS6/HS4/HS2 overrides aligned to UN ISIC
Rev. 4 (`data/reference/hs4_tiva_activity.csv` + `hs2_tiva_activity.csv`) route
refined petroleum (`HS 2710`) to `C19` rather than crude extraction (`B05_06`)
and route computers, displays, telecoms, and semiconductors (`HS 8471`, `8473`,
`8517`-`8529`, `8534`, `8541`-`8542`) to `C26` rather than electrical equipment
(`C27`). For economies outside TiVA's 76-economy coverage, the fallback uses
the 76-economy median for that specific TiVA industry (`[E]`) before falling
back to the 76-economy merchandise-goods median (`27.55%`) for unmapped
chapters such as HS 97.

```
[M] measured   [D] derived   [E] estimated   [?] unknown
```

### Exact conservation and visible gaps

Every product trace and household basket enforces double-entry value
conservation (`resolved + unresolved == 1.0`) both globally and at every node
in the trace tree (`TraceResult.check_tree_conservation`). Weight that hits a
depth cap, epsilon cutoff, path cycle guard, missing reporter, or unresolvable
partner aggregate (including BACI regional placeholders such as `697`/`R20` and
`711`/`ZA1`) is explicitly booked as `unresolved` (`[?]`) rather than dropped
or renormalised across recognised partners.

| Reference product (2023 snapshot) | Resolved | Unresolved | HHI bounds (10k) | Effective suppliers | DOJ/FTC 2023 tier |
|---|---:|---:|---:|---:|---|
| Roasted coffee (`090121`) | 99.0% | 1.0% | `[1,087, 1,130]` | `8.85-9.20` | Moderately concentrated |
| Smartphone (`851713`) | 98.0% | 2.0% | `[2,486, 2,669]` | `3.75-4.02` | Highly concentrated |
| Cotton t-shirt (`610910`) | 90.5% | 9.5% | `[478, 774]` | `12.91-20.90` | Unconcentrated |

## Mathematical formulation

### Recursive value-added operator and exact Leontief equilibrium

For each good $g \in \mathcal{G}$ and importing economy $i \in \mathcal{C}$,
let $M_{ij}^{(g)} \ge 0$ denote country $i$'s import share of good $g$ from
partner $j$, with $\sum_j M_{ij}^{(g)} = c_i^{(g)} \le 1$ (so $1 - c_i^{(g)}$
is unresolvable partner trade). At supplier $j$, incoming value splits into
domestic value added $v_j^{(g)} \in [0, 1]$ and embodied foreign input share
$f_j^{(g)} = 1 - v_j^{(g)}$ (with $v_j^{(g)} = 1$ for terminal raw materials,
$v_j^{(g)} = a_g$ when a curated recipe $R_g$ governs, and
$f_j^{(g)} = \text{EXGR\_FVA}_{j, s(g)} \le 0.95$ otherwise).

In infinite-depth equilibrium, the origin-share vector $x(g, i)$ solves the
linear Leontief / Ghosh value-added system (Koopman, Wang, and Wei 2014):

$$x(g, i) = \sum_j M_{ij}^{(g)} \left[ v_j^{(g)} \mathbf{e}_j + f_j^{(g)} \sum_k \tilde{\alpha}_{g,k} \, x(g_k, j) \right] \iff (I - A) X = B$$

Because every non-recipe transition satisfies $\|A\|_\infty \le 0.95 < 1$, the
Neumann series $\sum_{d=0}^{\infty} A^d B$ converges unconditionally.
`atlas.metrics.leontief_equilibrium` solves $(I - A) X = B$ directly via
partial-pivoting Gaussian elimination on finite trade graphs, proving monotone
convergence from below of the finite-depth walk in `provenance.py`
($0 \le x^{(D)}_c \le X_c^*$, with the exact truncation remainder tracked in
`unresolved`).

### Sharp concentration bounds under unresolved weight

Dropping or renormalising `unresolved` weight $u > 0$ biases Herfindahl-Hirschman
concentration indexes. Over the feasible simplex
$\{p_c \ge s_c \ge 0 : \sum_c (p_c - s_c) = u\}$, strict convexity of
$x \mapsto x^2$ yields exact distribution-free sharp bounds implemented in
`atlas.metrics.concentration_metrics`:

$$\text{HHI}_{\text{lower}} = \sum_c s_c^2 \;\le\; \text{HHI}_{\text{conditional}} = \sum_c \left(\frac{s_c}{1 - u}\right)^2 \;\le\; \text{HHI}_{\text{upper}} = \sum_c s_c^2 + 2 u s_{\max} + u^2$$

The lower bound corresponds to infinite fragmentation of $u$ across distinct
upstream suppliers; the upper bound loads all unresolved mass onto the single
largest origin $s_{\max}$. Effective supplier counts invert these bounds
($N_{\text{eff}} = 1 / \text{HHI}$), and regulatory tiers apply the 2023
DOJ/FTC Merger Guidelines thresholds (`1,000` moderate, `1,800` highly
concentrated), flagging `"ambiguous"` whenever `[HHI_lower, HHI_upper]`
straddles a threshold.

### Chokepoint transit exposure vs. value-added exposure

Value-added shares measure where income is created; chokepoint exposure
measures what fraction of a product's physical supply chain passes through a
country at any tier (Baldwin and Freeman 2022). `atlas.metrics.chokepoint_exposure`
walks the trace tree top-down, stopping at the highest occurrence of country
$c$ on each branch so nested visits are never double-counted, satisfying the
exact inequality $0 \le \text{VA}_c \le \text{Chokepoint}_c \le 1$.

```mermaid
flowchart TD
    BLS["BLS Consumer Expenditure 2024: 235 leaves (211 goods, 24 services)"]
    BASKET["Household Basket Layer (basket.py, ESTIMATED HS6 mappings)"]
    PEN["Import Penetration Split (Census AIES shipments + trade via hs_naics.csv)"]
    DOM["Direct Domestic Production (57.61% of goods spending)"]
    WALK["Recursive Provenance Walk (provenance.py: cycle, depth, epsilon guards)"]
    BOM["Recipe / BOM Layer (recipe.py, ESTIMATED)"]
    TRADE["Bilateral Trade Layer (UN Comtrade HS6, MEASURED)"]
    TIVA["Value-Split Layer (OECD TiVA 2018, 76 economies, ISIC Rev. 4 overrides)"]
    CONSERVE["Double-Entry Conservation Gate (resolved + unresolved == 1.0)"]
    RISK["Risk & Concentration Layer (metrics.py: sharp HHI bounds, chokepoints, Leontief)"]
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
    CONSERVE --> RISK
    RISK --> OUT
```

## The three reference products

**Roasted coffee (`090121`).** The entrepot problem. One-hop customs shows
HHI above 3,700 (54.4% Switzerland, 26.3% Canada). Recursive tracing lowers
value-added HHI to `[1,087, 1,130]` (`8.85-9.20` effective suppliers) as green
bean producers (Brazil 14.8%, Colombia 13.0%, Guatemala 4.2%, Vietnam 3.8%)
emerge, while Switzerland retains 54.4% chokepoint transit exposure.

**Cotton t-shirt (`610910`).** A four-stage chain (garment, knitted fabric,
yarn, raw fibre) putting the **United States first at 10.7%**, ahead of China
(8.5%) and Vietnam (7.2%), because US-grown cotton and spun inputs return
embodied in imported garments (returned domestic value added). Its 9.5%
unresolved weight keeps its HHI interval wide (`[478, 774]`, still
unconcentrated even at the worst-case bound).

**Smartphone (`851713`).** Six itemised components across processors, displays,
memory, RF front-end, PCBs, and lithium-ion cells: China 44.9%, Taiwan 14.6%,
South Korea 13.2%, Vietnam 6.2%, Japan 4.6%. HHI is `[2,486, 2,669]` (`3.75-4.02`
effective suppliers, `CR3 = [72.7%, 74.7%]`), firmly highly concentrated.
Taiwan's second-place share depends on explicitly mapping Comtrade M49 code 490
("Other Asia, nes") to `TWN`. China's 44.9% is an upper bound because the 25%
recipe residual combines final assembly with unitemised components (camera
modules, enclosure, connectors, passives).

## The average American household

`atlas basket` weights goods spending from the BLS Consumer Expenditure Survey
2024 (all consumer units, mean, `CXU<item>LB1101M`; total annual expenditures
$78,535). Eighteen goods branches sum to $23,668; descending them yields 232
leaves ($23,433) plus three explicit BLS suppression residuals (`FOODHOME` $30,
`MENBOYS` $101, `WMNSGRLS` $100). Excluding 24 services leaves 211 goods items
summing to $22,307 (28.40% of the household budget).

Each good is split before tracing by US Census import penetration for 2023
(AIES domestic shipments converted from thousands to dollars, paired at the
finest matching 6-to-3 digit NAICS level with Census general imports and total
exports via `data/reference/hs_naics.csv`):

$$\text{penetration}_k = \operatorname{clip}_{[0,1]}\!\left(\frac{\text{imports}_k}{\text{shipments}_k + \text{imports}_k - \text{exports}_k}\right)$$

### Exact four-way Koopman-Wang-Wei goods decomposition (2024 CE / 2023 trade)

| Component of US household goods spending | Share of goods | Share of total budget | Grade |
|---|---:|---:|---|
| Direct US domestic production (`domestic_supply`) | 57.61% | 16.36% | Derived |
| Returned US domestic value added via imports (`RDV`) | 1.94% | 0.55% | Derived |
| Foreign value added (`foreign_share_of_goods`) | 39.76% | 11.29% | Derived |
| Unresolved | 0.70% | 0.20% | Unknown |
| **Total (exact conservation)** | **100.00%** | **28.40%** | Verified |

Total US value added in household goods spending is **59.54%** (`57.61%` direct
domestic production plus `1.94%` US components and raw materials exported and
re-imported in foreign-assembled consumer goods). Without the import
penetration split, the walk returns an upper bound of 93.4% foreign. Across
measured industries (90.9% of goods weight), weighted mean import penetration
is 36.6%.

**External benchmark.** Hale, Hobijn, Nechio, and Wilson (2019,
[FRBSF Economic Letter 2019-01](https://www.frbsf.org/research-and-insights/publications/economic-letter/2019/01/how-much-do-we-spend-on-imports/))
estimate that roughly 11% of US personal consumption expenditures go to
imported goods and services via BEA input-output tables. This independent
bottom-up build (BLS CE weights + Census import penetration + recursive
Comtrade/TiVA walk) lands at **11.29%** of the household budget. Differences in
scope partially offset: the CE denominator excludes imputed rent and
employer-paid health care (pushing the share up), while this numerator excludes
imported services (pushing it down).

### Recursive versus one-hop across the household basket

Both series apply the same Census penetration split. Over the foreign supply
portfolio (excluding USA), one-hop customs ranks Mexico #1 (16.98% of foreign
imports) ahead of China (16.12%, foreign HHI 803); recursive tracing flips
China back to #1 (18.46% of foreign+unresolved) ahead of Mexico (14.05%), with
foreign HHI `[736, 803]` (`12.46-13.60` effective foreign suppliers) and
**7.57 pp** total L1 reallocation (**3.78 pp** total-variation distance).

| Source | Recursive (% of goods) | One-hop (% of goods) | Gap (unrounded) |
|---|---:|---:|---:|
| China | 7.47% | 6.83% | +0.64 pp |
| Mexico | 5.68% | 7.20% | -1.52 pp |
| Canada | 2.64% | 4.04% | -1.41 pp |
| Japan | 2.34% | 2.43% | -0.09 pp |
| Italy | 1.81% | 1.45% | +0.36 pp |
| Germany | 1.81% | 1.58% | +0.23 pp |
| Vietnam | 1.29% | 2.43% | -1.13 pp |

China, Italy, and Germany are understated by customs because their inputs enter
US households embedded in third-country exports; Mexico, Canada, and Vietnam
are overstated because final assembly shipped from them embodies foreign value.

## Live trade and value-chain benchmarks (checked 2026-12-25)

The model's bundled snapshots anchor to **2023 UN Comtrade** and **2024 BLS CE**
vintages for exact reproducibility. To situate the reference chains
(`cotton-tshirt`, `smartphone`) and maritime chokepoint diagnostics against
current trade conditions, the primary-source benchmarks below were verified on
**2026-12-25**:

| Benchmark | Latest primary figure | Vintage / Checked | Primary source |
|---|---:|---|---|
| Global merchandise trade signal (WTO Goods Trade Barometer) | **103.2** (Container shipping `104.0`, Electronic components `103.3`, Raw materials `102.2`) | Q4 2026 (`2026-12-11`) / `2026-12-25` | [WTO Dec 11 Release](https://www.wto.org/english/news_e/news26_e/wtoi_11dec26_584_e.htm) |
| Global merchandise volume forecast & AI electronics surge | **+3.9%** (2026), **+4.1%** (2027); AI-enabling goods **+67% YoY** (H1 2026) | Oct 2026 GTOS (`2026-10-08`) / `2026-12-25` | [WTO Oct 8 Release](https://www.wto.org/english/news_e/news26_e/stat_08oct26_510_e.htm) |
| Chittagong Port Authority (CPA) container & cargo throughput | **3,531,118 TEUs** (`+7.13%` YoY); **138.07M MT** cargo; **4,336** vessels | FY 2025-26 final (`2026-07-13`) / `2026-12-25` | [CPA Annual Statistics](https://cpa.gov.bd/pages/static-pages/6922dc23933eb65569e0e979) |
| BEPZA export processing zones (9 zones) | **$8,405.91M** exports (`+2.22%` YoY, `17.51%` of national exports, `49%` non-RMG); **558,691** workers | FY 2025-26 AR (`2026-11-26`) / `2026-12-25` | [BEPZA Annual Report 2025-26](https://bepza.gov.bd/public/storage/upload/annual_report/261126035421-5331Annual%20Report%202025-26.pdf) |
| Bangladesh RMG exports & upstream cotton/yarn linkages | FY26 exports **$48,001.91M** (RMG `HS 61-62` **$38,701.15M**, `80.62%`; US `$9,048.05M`); Jul-Nov FY27 **$21,092.14M** (`+5.31%`); FY26 raw cotton imports **$3,062.3M**, yarn **$3,310.1M** | FY26 / Nov 2026 (`2026-12-23`) / `2026-12-25` | [Bangladesh Bank MEI Dec 2026](https://www.bb.org.bd/pub/monthly/selectedecooind/mon_selectedecooind_dec2026_tqhesu.pdf) |
| Upstream input & maritime freight benchmarks (World Bank / EIA / IMF PortWatch / Drewry) | Cotton (Cotlook A) **$1.99/kg** (`+19.88%` YoY); Brent EIA 2026f **$96.44/bbl** (Dec 22 spot `$93.05`, WB Nov `$95.30` `+49.84%`); Copper **$13,109/mt** (`+21.24%`); Hormuz transits **-96.26%** Dec (`3.2/day`, `-81.29%` YTD); Drewry WCI **$4,609/FEU** | Nov-Dec 2026 / `2026-12-25` | [World Bank Pink Sheet](https://thedocs.worldbank.org/en/doc/74e8be41ceb20fa0da750cda2f6b9e4e-0050012026/related/CMO-Historical-Data-Monthly.xlsx) / [EIA STEO](https://www.eia.gov/outlooks/steo/tables/pdf/2tab.pdf) / [IMF PortWatch](https://services9.arcgis.com/weJ1QsnbMYJlCHdG/arcgis/rest/services/Daily_Chokepoints_Data/FeatureServer/0) / [Drewry WCI](https://www.drewry.co.uk/supply-chain-advisors/world-container-index-assessed-by-drewry) |
| UN LDC graduation deferral (`A/RES/81/8`) & WTO TRIPS waiver | **Bangladesh & Nepal deferred 3 years to `2029-11-24`** (only Lao PDR graduated `2026-11-24`; **43 LDCs** remain; 2026 CDP `E/2026/33`: GNI `$2,921` vs `$1,346`, HAI `79.4` vs `66.0`, EVI `23.7` vs `<=32.0`). WTO MC14 (Mar 2026) adopted no post-grad extension, but `A/RES/81/8` extends BGD TRIPS pharma (`2033` ceiling) & Art. 66.1 (`2034` ceiling) waivers to **`2029-11-24`** | Oct-Dec 2026 / `2026-12-25` | [UN LDC Portal](https://www.un.org/ldcportal/en/content/bangladesh-graduation-status) / [UNGA A/RES/81/8](https://docs.un.org/en/A/RES/81/8) / [CDP Assessment PDF](https://policy.desa.un.org/sites/default/files/2026-06/bangladesh-cdp-crisis-assessment.pdf) / [WTO TRIPS LDC](https://www.wto.org/english/tratop_e/trips_e/ldc_e.htm) |
| Post-graduation apparel preferences: EU, UK, Japan, Canada & Australia | **EU Reg. `(EU) 2026/1395`** (eff. `2027-01-01`): Art. 17(2) extends 0% single-stage EBA to **`~2032-11-24`**; Annex V abolished the `7.4%` GSP+ cap, but **Art. 33 + Annex IV pt. 3 strips BOTH Standard GSP & GSP+ above `37%` GSP-share & `6%` extra-EU share** (`~12%` MFN risk absent an FTA). **UK DCTS**: 3-yr transition (`~2032-11-24`) into 0% Enhanced Preferences + **double-stage RoO abolished `2026-01-01`** (18-country Asia cumulation). **Japan**: 3-yr statutory GSP (`WT/COMTD/N/2/Add.20`) + **Feb 6, 2026 EPA** (`7,379` lines / `~97%` duty-free). **Canada**: `SOR/2023-207` (to `2034`, single-stage RoO eff. `2025-01-01`, discretionary 3-yr intent). **Australia**: active 100% DFQF LDC verified; codified post-grad duration `COULD_NOT_CONFIRM` (`null`) | Jan-Dec 2026 / `2026-12-25` | [EUR-Lex 2026/1395](https://eur-lex.europa.eu/legal-content/EN/TXT/HTML/?uri=OJ:L_202601395) / [GOV.UK DCTS RoO](https://www.gov.uk/government/publications/rules-of-origin-under-the-developing-countries-trading-scheme-dcts-are-improving/rules-of-origin-under-the-developing-countries-trading-scheme-dcts-are-improving-july-2025) / [Japan Customs 1503](https://www.customs.go.jp/english/c-answer_e/imtsukan/1503_e.htm) / [Canada Gazette SOR/2023-207](https://gazette.gc.ca/rp-pr/p2/2023/2023-10-25/html/sor-dors207-eng.html) / [ABF Schedule 1](https://www.abf.gov.au/importing-exporting-and-manufacturing/tariff-classification/current-tariff/schedule-1) |
| Active US Section 301 apparel tariff stack & TRQ linkage | **Sec. 122 10% expired `2026-07-24`** (`FR 2026-03824`), replaced immediately by active **Sec. 301 Forced Labor** (`FR 2026-15181`): **Bangladesh `+10.0%`** (`~25%` effective stack + 3-yr US-cotton TRQ directive) & **India `+10.0%`** vs. **Vietnam `+12.5%`** & China `+12.5%` (atop List 4A). Dec 3 *proposed* excess-capacity caps (comments due `2027-01-05`, **not yet in force**): BD up to `18%/20%` (Feb 9 ART `19%` cap), India `25%/17%`, Vietnam `35%/20%` | Jul & Dec 2026 / `2026-12-25` | [FR 2026-03824](https://www.federalregister.gov/documents/2026/02/25/2026-03824/imposing-a-temporary-import-surcharge-to-address-fundamental-international-payments-problems) / [FR 2026-15181](https://www.federalregister.gov/documents/2026/07/28/2026-15181/notice-of-actions-in-section-301-investigations-of-acts-policies-and-practices-of-various-economies) / [FR 2026-24548](https://www.federalregister.gov/documents/2026/12/03/2026-24548/notice-of-determination-and-request-for-comments-concerning-proposed-action-in-the-section-301) |
| US & EU-27 apparel import demand (`HS 61-62`, Jan-Oct 2026 YTD) | **US (Census/Comtrade FOB):** Total `-4.30%` YoY to **`$64.36B`**; **Bangladesh (#3) `$6.67B` (`-1.82%`, Oct `+21.45%`, `10.37%` share)** (OTEXA MFA `$6.92B`, `-2.29%`, `10.88%` of `$63.61B`), vs. Vietnam `$14.06B` (`+0.77%`), China `$8.27B` (`-16.56%`), Cambodia `$4.34B` (`+5.88%`), Indonesia `$4.17B` (`+4.28%`), India `$3.41B` (`-22.97%`). **EU-27 (Eurostat Comext `DS-045409`):** Extra-EU `-3.38%` to **`EUR 79.54B`**; **Bangladesh (#2) `EUR 15.13B` (`-9.25%`, `19.02%` share, `-124 bps`)** vs. China `#1` `EUR 27.42B` (`-1.11%`, `34.47%`), Türkiye `#3` `EUR 6.55B` (`-7.46%`), Vietnam `#4` `EUR 3.92B` (`+4.94%`), Cambodia `EUR 3.84B` (`+0.78%`), India `EUR 3.63B` (`-9.61%`) | Jan-Oct 2026 (Dec 8 & Dec 16 releases) / `2026-12-25` | [UN Comtrade US HS 61-62](https://comtradeapi.un.org/public/v1/preview/C/M/HS?reporterCode=842&period=202610&partnerCode=0,50,704,156,699,360,116&cmdCode=61,62&flowCode=M&partner2Code=0&customsCode=C00&motCode=0) / [Eurostat Comext DS-045409](https://ec.europa.eu/eurostat/api/comext/dissemination/statistics/1.0/data/DS-045409?format=JSON&freq=M&reporter=EU27_2020&flow=1&indicators=VALUE_IN_EUROS&product=61&product=62&partner=EXT_EU27_2020&partner=BD&partner=CN&partner=TR&partner=IN&partner=VN&partner=KH&sinceTimePeriod=2025-01) |

The cotton-apparel policy linkage underscores why recursive value-added
accounting matters in practice: Bangladesh's FY 2025-26 apparel exports
(`$38.70B`, routed primarily through Chittagong Port's `3.531M TEU` chokepoint
and BEPZA's `$8.41B` industrial zones) rely on multi-billion-dollar imports of
raw cotton (`$3.06B`) and yarn (`$3.31B`), making returned US domestic value
added (`10.7%` in `cotton-tshirt`) central to US-cotton TRQ exemptions,
single-stage vs. double-stage rules of origin (UK DCTS vs. post-2032 EU GSP+),
and tariff-incidence bounds (`src/atlas/policy.py`,
`data/reference/apparel_policy_2026_12_25.json`).

## Model risk governance (Federal Reserve SR 26-2 alignment)

Following the interagency principles in Federal Reserve **SR 26-2** (*Revised
Guidance on Model Risk Management*, April 17, 2026, superseding SR 11-7 and
SR 21-8), the codebase enforces three operational controls:

1. **Segregation of generative AI from statistical estimation.** Consistent
   with SR 26-2 explicitly scoping generative and agentic AI tools outside its
   quantitative model guidance, `stealth/ox-alpha` (`atlas propose` and
   `scripts/build_basket.py`) is strictly confined to drafting reviewable BOM
   and HS6 proposals (`_draft.yaml`, excluded by `recipe.load_all`). It never
   alters country attribution, trade shares, or penetration calculations.
2. **Independent effective challenge.** Every LLM proposal is challenged
   deterministically against data the model does not control: WCO HS6 existence,
   UN BEC intermediate end-use, self-reference/duplicate checks, and live
   Comtrade probes (`test_basket_vintage.py`). The recursive walk is challenged
   against the closed-form Leontief equilibrium solver `(I - A) X = B`.
3. **Materiality-proportional transparency.** Data gaps (`unresolved`),
   unmeasured Census frames (`9.14%` agriculture/mining), and estimation grades
   (`[M]`/`[D]`/`[E]`/`[?]`) propagate explicitly into headline outputs and
   sharp concentration bounds rather than being smoothed away.

## Usage

```bash
uv sync                                        # runtime + dev tools (pytest, ruff)
cp .env.example .env                           # optional: CENSUS_API_KEY / OPENROUTER_API_KEY

uv run atlas list                              # list curated recipes
uv run atlas validate                          # recipe consistency & BEC audit (exits 1 on hard errors)
uv run atlas risk docs/trace-smartphone.json   # offline concentration & risk bounds
uv run atlas risk data/basket/tradeweave_export.json
uv run atlas trace roasted-coffee              # recursive value-added walk + chokepoints
uv run atlas trace smartphone --depth 3 --json out.json
uv run atlas basket --html report.html         # household basket + standalone offline HTML report
uv run atlas basket --no-penetration           # upper bound without domestic penetration split
uv run atlas propose "a stainless steel kitchen knife"
```

Comtrade, BLS, and Census responses are atomically cached under `data/cache/`,
so repeated runs are offline and reproducible. Cold `atlas basket` runs require
a free `CENSUS_API_KEY` unless `--no-penetration` is passed.

## Where ground truth runs out

1. **Bills of materials are commercial secrets.** Curated recipes and LLM
   drafts carry engineering shares (`[E]`), not firm-level customs manifests.
2. **TiVA is industry-averaged and lags trade years.** The 2018 extract covers
   76 economies (avoiding 2020 pandemic distortion); HS4/HS6 ISIC Rev. 4
   overrides mitigate chapter-level mixing (`C19`, `C26`, `C10T12`), but
   firm-level heterogeneity remains.
3. **Comtrade reports country of shipment.** Recursion mitigates transshipment
   through entrepots (Switzerland, Hong Kong, Singapore, Netherlands) without
   eliminating it.
4. **HS96-to-HS2022 vintage seam.** Base label tables originate in BACI HS96;
   post-1996 codes are patched in `data/reference/hs6_labels_extra.csv` with
   WCO HS2022 descriptions. Three minor basket lines (`080292`, `940541`,
   `620120`) and eggs (`040711`) carry narrow HS2022 subheadings documented in
   `docs/CODEBASE_LEDGER.md`.
5. **Census AIES excludes agriculture and mining.** `9.14%` of household goods
   spending (fresh produce, nuts, eggs) lacks an import penetration denominator
   and retains the upper-bound imported treatment until paired with USDA or
   Census of Agriculture output series.
6. **Value accounting only.** All flows are USD value shares, not physical
   tonnage or mineral mass.

## Layout

```
src/atlas/
  env.py           zero-dependency .env loader for optional API credentials
  evidence.py      epistemic grading ([M], [D], [E], [?])
  recipe.py        bill-of-materials schema, HS6 & self-reference validation
  provenance.py    recursive walk, cycle/depth/epsilon guards, tree conservation
  absorption.py    OECD TiVA 2018 (76 economies), HS4/HS6 ISIC Rev. 4 overrides, industry medians
  metrics.py       sharp HHI bounds, chokepoint exposure, entrepot L1/TV, Leontief solver
  policy.py        Dec 25, 2026 LDC graduation, EU 37%/6% safeguard, Sec. 301 stack & tariff bounds
  reference.py     M49/ISO3 (UTF-8 normalized, aggregates excluded), HS6 labels, BEC
  naics.py         longest-prefix HS2/HS4 to US NAICS concordance
  penetration.py   Census import penetration with 6->3 digit hierarchy fallback
  basket.py        CE household basket weights, penetration split, KWW four-way identity, one-hop
  report.py        pure offline standalone HTML report with concentration bounds
  cli.py           Typer CLI (`atlas list|trace|validate|risk|propose|agent|basket`)
  sources/         measured data providers (Comtrade, BLS CE, US Census; BACI protocol)
  llm/             ox-alpha bill-of-materials proposer, audit, and scoped agent loop
data/
  recipes/         curated product recipes (five recipes across three chains)
  basket/          BLS CE 2024 leaves, HS6-mapped basket YAML, TradeWeave JSON export
  reference/       vendored lookup tables and provenance (`SOURCES.md`)
scripts/
  build_leaves.py          extracts CE 2024 leaf expenditures from BLS bulk flat files
  build_basket.py          classifies leaves and audits HS6 mappings into basket YAML
  fix_vintage.py           probes HS96->HS2022 dead codes against live Comtrade
  export_for_tradeweave.py writes dated JSON artifact for TradeWeave consumption
  verify.sh                local CI gate: lint, recipe check, offline tests, leak & link scans
docs/
  CODEBASE_LEDGER.md       verified truths, API quirks, open and resolved issues
  trace-*.json             saved 2023 trace snapshots for the three reference products
```

## Verification and tests

Run the full local verification pipeline (Ruff lint, `atlas validate`, offline
unit and invariant tests, privacy/path/secret leak scan, markdown relative-link
check, and zero-hosted-CI check):

```bash
bash scripts/verify.sh
```

The test suite contains **141 tests**:

- **126 offline tests** (`uv run pytest -m "not network" -q`): double-entry
  value and tree conservation (including IEEE-754 `NaN`/`Inf` rejection and
  tolerance/rounding-drift guards),
  cycle-guard unresolved accounting, exact sharp HHI bounds verified over
  randomized simplex completions and rounded JSON exports, Hill-number
  monotonicity, chokepoint vs. value-added invariants, exact Gaussian-elimination
  Leontief equilibrium `(I - A) X = B` convergence, OECD TiVA 76-economy
  filtering and ISIC Rev. 4 `C19`/`C26`/`C10T12` overrides, UTF-8 country-name
  hygiene, historical M49 consolidation, and regional-aggregate exclusion,
  Census/BLS suppression resilience, NAICS/penetration hierarchy and zero-waste
  lookup tests, Koopman-Wang-Wei four-way basket accounting, standalone HTML
  report checks, LLM normalization, `.env` UTF-8 BOM handling, and agent
  guardrails, Dec 25, 2026 LDC graduation (`A/RES/81/8`), EU Reg. `2026/1395`
  `37%/6%` textile safeguard, UK DCTS / Japan-BD EPA / Australia
  `COULD_NOT_CONFIRM` nullability, active U.S. Sec. 301 tariff-stack bounds,
  and US/EU-27 RMG demand math invariants, CLI commands (`list`, `validate`,
  `risk`, `trace`) including malformed-input error handling, and committed
  export/trace consistency.
- **15 network/cache tests** (`uv run pytest -m network -q`): live probes
  against BLS CE 2024, Census AIES/trade 2023 (`CENSUS_API_KEY` when cold), and
  UN Comtrade 2023 across all 211 goods codes.

## Citation

If you use Supply Chain Atlas, its recursive value-added bounds, or the US
household basket dataset in research or policy work, cite it as:

```bibtex
@software{hossen2026supplychainatlas,
  author  = {Hossen, Md Deluair},
  title   = {Supply Chain Atlas: Recursive Value-Added Provenance and Concentration Diagnostics},
  year    = {2026},
  url     = {https://github.com/deluair/supply-chain-atlas}
}
```

## References

- Antras, P., & Chor, D. (2022). Global Value Chains. In *Handbook of
  International Economics*, Vol. 5, Elsevier.
- Baldwin, R., & Freeman, R. (2022). Risks and Global Supply Chains: What We
  Know and What We Need to Know. *Annual Review of Economics*, 14, 153-180.
- Board of Governors of the Federal Reserve System, OCC, & FDIC (2026).
  *SR 26-2: Revised Guidance on Model Risk Management* (April 17, 2026).
- Gaulier, G., & Zignago, S. (2010). BACI: International Trade Database at the
  Product-Level. *CEPII Working Paper* 2010-23.
- Hale, G., Hobijn, B., Nechio, F., & Wilson, D. (2019). How Much Do We Spend
  on Imports? *FRBSF Economic Letter* 2019-01.
- Koopman, R., Wang, Z., & Wei, S.-J. (2014). Tracing Value-Added and Double
  Counting in Gross Exports. *American Economic Review*, 104(2), 459-494.
- U.S. Department of Justice & Federal Trade Commission (2023). *Merger
  Guidelines* (December 18, 2023).
