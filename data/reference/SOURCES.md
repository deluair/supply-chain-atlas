# Reference tables: provenance

All files here are static lookup tables, vendored so the repository runs
standalone. None of them are estimates.

| File | Rows | Source | Extracted |
|---|---|---|---|
| `countries_m49.csv` | 238 | UN M49 numeric codes to ISO3, from the local TradeWeave BACI HS96 V202601 build (`countries.parquet`) | 2026-08-21 |
| `hs6_labels.csv` | 5,115 | HS96 six-digit descriptions, same BACI V202601 build (`products.parquet`) | 2026-08-21 |
| `hs6_labels_extra.csv` | 31 | HS2002 through HS2022 codes that do not exist in the HS96 nomenclature, transcribed from the WCO Harmonized System. Needed because live Comtrade data is filed under HS2022 while the BACI base build is HS96. Rows 14 to 31 (added 2026-08-21) patch codes verified against live UN Comtrade US import data for 2023 during the basket vintage repair; see scripts/fix_vintage.py. | 2026-08-21, rows 14-31 2026-08-21 |
| `hs_bec.csv` | 5,018 | UN Broad Economic Categories end-use classification (intermediate / consumption / capital / mixed), same BACI build (`hs_bec.parquet`) | 2026-08-21 |
| `hs2_tiva_activity.csv` | 96 | HS chapter to ISIC to OECD TiVA activity concordance. Built from `hs2_isic2_bridge.parquet` plus an explicit ISIC-to-TiVA map recorded in the build script. HS chapter 97 (works of art) is deliberately unmapped. | 2026-08-21 |
| `tiva_exgr_fva_2018.csv` | 6,486 | OECD TiVA indicator `EXGR_FVA`: foreign value added as a percentage of gross exports, by economy and activity, partner World, reference year 2018. 94 economies. | 2026-08-21 |
| `hs_naics.csv` | 155 | Hand-curated HS2/HS4 prefix to US NAICS industry concordance used by `src/atlas/naics.py` to join traded consumer goods to Census AIES shipments and trade. Agriculture headings map honestly to NAICS 111/112 so the penetration layer reports them as unmeasured rather than fabricating a manufacturing match. | 2026-08-21 |

## Why TiVA 2018 and not 2020

The local TiVA extract runs 1995-2020. 2020 is distorted by the pandemic
collapse in trade, so the model defaults to 2018 as the most recent
representative year. Override with `--tiva-year` once other years are
extracted.

## Known vintage seam

`hs6_labels.csv` is HS96. Comtrade serves recent years under HS2022 (`H6`).
Codes valid in one and not the other are the seam; `hs6_labels_extra.csv`
patches the specific codes this project's recipes use. A code that resolves to
`HS <code>` in output is one that neither file covers.
