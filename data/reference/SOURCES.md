# Reference tables: provenance

All files here are static lookup tables, vendored so the repository runs
standalone. None of them are estimates.

| File | Rows | Source | Extracted / Verified |
|---|---:|---|---|
| `countries_m49.csv` | 238 | UN M49 numeric codes to ISO3, from the local TradeWeave BACI HS96 V202601 build (`countries.parquet`). Four double-encoded UTF-8 names (Côte d'Ivoire, Curaçao, Saint Barthélemy, Türkiye) normalized 2026-12-25. Non-country regional placeholders (`697`/`R20`, `711`/`ZA1`) are excluded from `m49_to_iso3()` in `reference.py` so regional aggregates surface as `unresolved`. | 2026-08-21, normalized 2026-12-25 |
| `hs6_labels.csv` | 5,115 | HS96 six-digit descriptions, same BACI V202601 build (`products.parquet`). Includes one legacy non-WCO catch-all row (`9999AA`). | 2026-08-21 |
| `hs6_labels_extra.csv` | 31 | HS2002 through HS2022 codes absent from the HS96 base table, verified against the WCO Harmonized System 2022 nomenclature. Needed because live Comtrade data is filed under HS2022 while the BACI base build is HS96. Rows 14 to 31 patch codes probed against live UN Comtrade US import data for 2023 during the basket vintage repair (`scripts/fix_vintage.py`). Several garbled descriptions in rows 8 and 14-31 were corrected against official WCO HS2022 text on 2026-12-25. | 2026-08-21, WCO HS2022 audit 2026-12-25 |
| `hs_bec.csv` | 5,018 | UN Broad Economic Categories end-use classification (`intermediate` / `consumption` / `capital` / `mixed`), same BACI build (`hs_bec.parquet`). | 2026-08-21 |
| `hs2_tiva_activity.csv` | 96 | HS chapter to ISIC Rev. 4 to OECD TiVA activity concordance. Built from `hs2_isic2_bridge.parquet` plus an explicit ISIC-to-TiVA map. HS chapter 97 (works of art) is deliberately unmapped. | 2026-08-21 |
| `hs4_tiva_activity.csv` | 27 | Longest-prefix HS4/HS6 overrides over `hs2_tiva_activity.csv` aligned to the UN HS-to-ISIC Rev. 4 concordance: routes refined petroleum and coke (`2704`, `2706`-`2708`, `2710`, `2712`-`2713`) to `C19` rather than crude extraction (`B05_06`), routes computers, telecoms, displays, printed circuits, and integrated circuits (`8471`, `8473`, `8517`-`8529`, `8534`, `8541`-`8542`) to `C26` rather than electrical equipment (`C27`) or machinery (`C28`), and routes roasted coffee (`090121`, `090122`) and tea (`0902`) to food processing (`C10T12`). | 2026-12-25 |
| `tiva_exgr_fva_2018.csv` | 6,486 | OECD TiVA indicator `EXGR_FVA`: foreign value added as a percentage of gross exports, by reporter and activity, partner World, reference year 2018. Contains **76 covered economies** plus **18 regional/country-group aggregates** (94 reporter codes total across 69 activities). Economy-level medians in `absorption.py` filter strictly to the 76 economies and 21 merchandise goods activities. | 2026-08-21, audited 2026-12-25 |
| `hs_naics.csv` | 155 | Hand-curated HS2/HS4 prefix to US NAICS industry concordance used by `src/atlas/naics.py` to join traded consumer goods to Census AIES shipments and trade. Agriculture headings map honestly to NAICS 111/112 so the penetration layer reports them as unmeasured rather than fabricating a manufacturing match. | 2026-08-21 |
| `apparel_policy_2026_12_25.json` | 20 series | Verified primary-source trade-policy and apparel demand calibration (`19 VERIFIED`, `1 COULD_NOT_CONFIRM`) covering UNGA `A/RES/81/8` (`2029-11-24` LDC graduation deferral for Bangladesh and Nepal; 2026 CDP `E/2026/33` criteria), WTO MC14 & TRIPS waivers, EU Reg. `(EU) 2026/1395` (`~2032-11-24` EBA cliff and Art. 33 `37%/6%` textile safeguard), UK DCTS single-stage RoO (`2026-01-01`), Japan statutory GSP + `2026-02-06` EPA, Canada `SOR/2023-207`, Australia `COULD_NOT_CONFIRM` (`null` post-grad duration), active U.S. Sec. 301 Forced Labor (`FR 2026-15181`, post-expired Sec. 122), Jan-Oct 2026 U.S. Census/Comtrade & Eurostat Comext `DS-045409` HS 61-62 demand, and IMF PortWatch / Drewry / EIA / World Bank chokepoint and input benchmarks. | 2026-12-25 |

## Why TiVA 2018 and not 2020

The local TiVA extract runs 1995-2020. 2020 is distorted by the pandemic
collapse in trade, so the model defaults to 2018 as the most recent
representative year.

## Known vintage seam

`hs6_labels.csv` is HS96. Comtrade serves recent years under HS2022 (`H6`).
Codes valid in one and not the other are the seam; `hs6_labels_extra.csv`
patches the specific codes this project's recipes and basket use. A code that
resolves to `HS <code>` in output is one that neither file covers.
