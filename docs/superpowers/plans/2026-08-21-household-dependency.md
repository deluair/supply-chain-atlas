# Household Dependency Basket Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Measure what share of an average American household's goods spending
is foreign value added, by weighting the existing recursive trace with BLS
Consumer Expenditure Survey spending, and render it as a standalone HTML report.

**Architecture:** A new measured weight layer (`sources/bls.py`) feeds a basket
of CE leaf items (`basket.py`), each mapped to an HS6 good. Each goods leaf is
traced through the existing `ProvenanceTracer` and the per-item country
distributions are folded into one spending-weighted distribution. A pure
renderer (`report.py`) turns the aggregate into HTML. Nothing in the existing
engine changes shape.

**Tech Stack:** Python 3.14, pydantic, httpx, PyYAML, typer, rich, pytest, uv.

**Spec:** `docs/superpowers/specs/2026-08-21-household-dependency-design.md`

## Global Constraints

- No em-dashes in any output, code comment, docstring or document. En-dashes
  are acceptable in numeric ranges.
- No mock, invented or placeholder data. Every number traces to a primary
  source. If a value cannot be obtained, it is recorded as unresolved, never
  guessed.
- Value conservation is absolute: `resolved + unresolved == 1.0` at product
  level and at basket level. Never redistribute unexplained weight.
- Every reported figure carries an evidence grade from `atlas.evidence.Grade`.
- BLS access rules, established by testing on 2026-08-21:
  - `www.bls.gov` HTML returns Access Denied to automated retrieval. Never scrape it.
  - `https://api.bls.gov/publicAPI/v2/timeseries/data/` works without a key,
    POST JSON, maximum 25 series per request.
  - `https://download.bls.gov/pub/time.series/cx/` flat files require a
    `User-Agent` header carrying a contact address.
- CE vintage for this work is **2024**, series pattern `CXU<item_code>LB1101M`
  (all consumer units, mean).
- Run tests with `pytest -q` from the repository root inside `.venv`.

---

### Task 1: BLS Consumer Expenditure client

**Files:**
- Create: `src/atlas/sources/bls.py`
- Create: `tests/test_bls.py`

**Interfaces:**
- Consumes: nothing from earlier tasks.
- Produces: `BlsCeProvider(cache_dir: Path | None = None, timeout: float = 60.0)`
  with method `annual_means(item_codes: list[str], year: int) -> dict[str, float]`
  mapping item code to mean dollars per consumer unit. Missing series are
  omitted from the returned mapping rather than defaulted to zero.

- [ ] **Step 1: Write the failing test**

```python
# tests/test_bls.py
import pytest
from atlas.sources.bls import BlsCeProvider

@pytest.mark.network
def test_total_expenditures_2024_matches_published_figure():
    """Regression against a figure BLS publishes, not a fixture we invented.

    Average annual expenditures per consumer unit, all consumer units, 2024.
    """
    got = BlsCeProvider().annual_means(["TOTALEXP"], 2024)
    assert got["TOTALEXP"] == pytest.approx(78535.0)


@pytest.mark.network
def test_missing_series_is_omitted_not_zeroed():
    got = BlsCeProvider().annual_means(["TOTALEXP", "NOTAREALCODE"], 2024)
    assert "TOTALEXP" in got
    assert "NOTAREALCODE" not in got


@pytest.mark.network
def test_batches_beyond_the_twenty_five_series_limit():
    codes = ["TOTALEXP", "FOODHOME", "FOODAWAY", "APPAREL", "HOUSING"] * 6
    got = BlsCeProvider().annual_means(codes, 2024)
    assert got["FOODHOME"] == pytest.approx(6224.0)
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/test_bls.py -q`
Expected: FAIL, `ModuleNotFoundError: No module named 'atlas.sources.bls'`

- [ ] **Step 3: Write minimal implementation**

Mirror `sources/comtrade.py`: cache each response as JSON on disk under
`data/cache/bls/`, so a repeated run is offline and reproducible. Deduplicate
item codes, chunk them into groups of 25, POST each chunk, and merge. Series
id is `f"CXU{item_code}LB1101M"`. Read the annual value from the entry whose
`period` is `A01`. A series with an empty `data` list is omitted.

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/test_bls.py -q`
Expected: 3 passed

- [ ] **Step 5: Register the network marker**

Add to `pyproject.toml` under `[tool.pytest.ini_options]`:

```toml
markers = ["network: test performs live network access"]
```

- [ ] **Step 6: Commit**

```bash
git add src/atlas/sources/bls.py tests/test_bls.py pyproject.toml
git commit -m "add BLS consumer expenditure client with on-disk cache"
```

---

### Task 2: Basket schema and loader

**Files:**
- Create: `src/atlas/basket.py`
- Create: `tests/test_basket.py`

**Interfaces:**
- Consumes: `BlsCeProvider.annual_means` from Task 1.
- Produces:
  - `BasketItem` pydantic model: fields `item_code: str`, `label: str`,
    `branch: str`, `is_goods: bool`, `hs6: str | None`, `mapping_note: str`,
    `grade: Grade`.
  - `Basket` pydantic model: fields `year: int`, `market: str`,
    `items: list[BasketItem]`, `sources: list[str]`.
  - `load_basket(path: Path) -> Basket`
  - `weights(basket: Basket, means: dict[str, float]) -> dict[str, float]`
    returning item_code to share of **goods** spending, summing to 1.0 over
    goods items only.

- [ ] **Step 1: Write the failing test**

```python
# tests/test_basket.py
import pytest
from atlas.basket import Basket, BasketItem, weights
from atlas.evidence import Grade

def _basket():
    return Basket(year=2024, market="USA", items=[
        BasketItem(item_code="A", label="a", branch="X", is_goods=True,
                   hs6="090121", mapping_note="n", grade=Grade.ESTIMATED),
        BasketItem(item_code="B", label="b", branch="X", is_goods=True,
                   hs6="610910", mapping_note="n", grade=Grade.ESTIMATED),
        BasketItem(item_code="C", label="c", branch="X", is_goods=False,
                   hs6=None, mapping_note="service", grade=Grade.ESTIMATED),
    ])

def test_weights_sum_to_one_over_goods():
    w = weights(_basket(), {"A": 30.0, "B": 70.0, "C": 900.0})
    assert sum(w.values()) == pytest.approx(1.0)
    assert w["A"] == pytest.approx(0.30)
    assert w["B"] == pytest.approx(0.70)

def test_services_are_excluded_from_weights():
    w = weights(_basket(), {"A": 30.0, "B": 70.0, "C": 900.0})
    assert "C" not in w

def test_item_missing_from_means_is_dropped_not_zeroed():
    w = weights(_basket(), {"A": 30.0})
    assert w == {"A": pytest.approx(1.0)}

def test_goods_item_requires_an_hs6():
    with pytest.raises(ValueError):
        BasketItem(item_code="A", label="a", branch="X", is_goods=True,
                   hs6=None, mapping_note="n", grade=Grade.ESTIMATED)
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/test_basket.py -q`
Expected: FAIL, `ModuleNotFoundError: No module named 'atlas.basket'`

- [ ] **Step 3: Write minimal implementation**

`BasketItem` uses a pydantic `model_validator` to reject `is_goods=True` with
`hs6=None`. `weights` filters to goods items present in `means`, sums them,
and divides. Raise `ValueError` if the goods total is zero.

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/test_basket.py -q`
Expected: 4 passed

- [ ] **Step 5: Commit**

```bash
git add src/atlas/basket.py tests/test_basket.py
git commit -m "add basket schema and goods-share weighting"
```

---

### Task 3: Build the basket data file

**Files:**
- Create: `data/basket/us_household_2024.yaml`
- Create: `data/basket/SOURCES.md`
- Create: `scripts/build_basket.py`
- Create: `tests/test_basket_data.py`

**Interfaces:**
- Consumes: `Basket`, `BasketItem`, `load_basket` from Task 2.
- Produces: the populated basket file that Task 4 aggregates over.

The 232 goods leaves come from the CE hierarchy: descend each of the eighteen
goods branches (`FOODHOME`, `ALCHOME`, `HKPGSUPP`, `HHFURNSH`, `MENBOYS`,
`WMNSGRLS`, `INFANT`, `FOOTWEAR`, `OTHAPPRL`, `VEHPURCH`, `GASFUEL`, `DRUGS`,
`MEDSUPPL`, `TVAUDIO`, `PETSPLAY`, `PERSPROD`, `READING`, `TOBACCO`) to its
leaves using `cx.item`, ordering rows by `(subcategory_code, sort_sequence)`
and treating a row as a leaf when the next row's `display_level` is less than
or equal to its own.

Each leaf is classified goods or service and, if goods, assigned an HS6. That
classification is drafted by `stealth/ox-alpha` and audited in code against
`atlas.reference.hs6_labels()` and `atlas.reference.bec_end_use()`, reusing the
pattern in `atlas.llm.ox.audit`. A draft that fails audit is corrected before
it enters the file, never accepted on the model's assurance.

- [ ] **Step 1: Write the failing test**

```python
# tests/test_basket_data.py
from pathlib import Path
import pytest
from atlas.basket import load_basket
from atlas.reference import hs6_labels

REPO = Path(__file__).resolve().parents[1]
BASKET = REPO / "data" / "basket" / "us_household_2024.yaml"

def test_basket_loads():
    b = load_basket(BASKET)
    assert b.year == 2024
    assert b.market == "USA"
    assert len(b.items) > 200

def test_every_goods_item_has_a_resolvable_hs6():
    labels = hs6_labels()
    unknown = [i.item_code for i in load_basket(BASKET).items
               if i.is_goods and i.hs6 not in labels]
    assert unknown == [], f"unresolvable HS6 on: {unknown}"

def test_mapping_notes_are_substantive():
    """A note that merely restates the label explains nothing."""
    for i in load_basket(BASKET).items:
        if i.is_goods:
            assert len(i.mapping_note) >= 25
            assert i.mapping_note.strip().lower() != i.label.strip().lower()

def test_apparel_residual_items_are_present_and_labelled():
    codes = {i.item_code for i in load_basket(BASKET).items}
    assert "MENBOYS_RESIDUAL" in codes
    assert "WMNSGRLS_RESIDUAL" in codes
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/test_basket_data.py -q`
Expected: FAIL, the basket file does not exist

- [ ] **Step 3: Write `scripts/build_basket.py`**

The script downloads `cx.item` with the contact User-Agent, walks the eighteen
branches to leaves, calls ox-alpha in batches to classify and map, audits every
returned row, and writes the YAML. It also emits the two residual items:
`MENBOYS_RESIDUAL` (467 minus published leaf sum 366, so 101) and
`WMNSGRLS_RESIDUAL` (744 minus 644, so 100), each carrying
`mapping_note` stating that BLS suppresses the underlying leaf detail and that
the residual is mapped to the branch's dominant HS heading rather than scaled
away across published leaves.

- [ ] **Step 4: Run the script and the test**

Run: `python scripts/build_basket.py && pytest tests/test_basket_data.py -q`
Expected: 4 passed

- [ ] **Step 5: Write `data/basket/SOURCES.md`**

Record: CE vintage 2024, the `CXU<item>LB1101M` series pattern, retrieval date,
the three BLS access rules from Global Constraints, the leaf-derivation method,
the two residual items and why they exist, and the statement that HS6 mappings
are ESTIMATED and model-drafted but code-audited.

- [ ] **Step 6: Commit**

```bash
git add data/basket scripts/build_basket.py tests/test_basket_data.py
git commit -m "build CE goods basket with audited HS6 mappings"
```

---

### Task 4: Aggregation and the basket-level invariant

**Files:**
- Modify: `src/atlas/basket.py`
- Modify: `tests/test_basket.py`

**Interfaces:**
- Consumes: `weights` from Task 2, `ProvenanceTracer.trace` and `TraceResult`
  from `atlas.provenance`, `Recipe` from `atlas.recipe`.
- Produces:
  - `BasketResult` dataclass: `year: int`, `market: str`,
    `origins: dict[str, float]`, `unresolved: float`,
    `per_item: dict[str, TraceResult]`, `goods_share_of_total: float`,
    `foreign_share_of_goods: float`, `foreign_share_of_budget: float`,
    with `check_conservation(tol: float = 1e-6)` mirroring `TraceResult`.
  - `aggregate(basket, means, tracer, recipes_by_hs6) -> BasketResult`

A goods leaf with no curated recipe is traced as a bare `Recipe(slug=item_code,
name=label, hs6=hs6, components=[])`. The walk then performs a trade hop on
that HS6 and absorbs, which is correct. Where a curated recipe exists for the
HS6, pass it instead so the bill of materials is used.

`foreign_share_of_goods` is `1.0 - origins["USA"]` restricted to resolved
weight, stated alongside `unresolved` rather than net of it.
`foreign_share_of_budget` is `foreign_share_of_goods * goods_share_of_total`.

- [ ] **Step 1: Write the failing test**

```python
# append to tests/test_basket.py
from atlas.basket import aggregate, BasketResult
from atlas.provenance import TraceResult, TraceNode
from atlas.evidence import Grade

class _StubTracer:
    """Returns a fixed distribution per HS6 so aggregation is testable offline."""
    def __init__(self, table): self.table = table
    def trace(self, recipe, market="USA"):
        origins, unresolved = self.table[recipe.hs6]
        node = TraceNode(recipe.hs6, market, 1.0, "market", Grade.MEASURED)
        r = TraceResult(product=recipe.name, hs6=recipe.hs6, market=market,
                        year=2023, origins=dict(origins),
                        unresolved=unresolved, root=node)
        r.check_conservation()
        return r

def test_aggregate_conserves_value():
    b = _basket()
    tracer = _StubTracer({"090121": ({"BRA": 0.6, "USA": 0.3}, 0.1),
                          "610910": ({"CHN": 0.5, "USA": 0.5}, 0.0)})
    res = aggregate(b, {"A": 30.0, "B": 70.0, "C": 900.0, "TOTALEXP": 1000.0}, tracer, {})
    res.check_conservation()
    assert res.unresolved == pytest.approx(0.03)

def test_aggregate_weights_by_spending():
    b = _basket()
    tracer = _StubTracer({"090121": ({"BRA": 1.0}, 0.0),
                          "610910": ({"CHN": 1.0}, 0.0)})
    res = aggregate(b, {"A": 30.0, "B": 70.0, "C": 900.0, "TOTALEXP": 1000.0}, tracer, {})
    assert res.origins["BRA"] == pytest.approx(0.30)
    assert res.origins["CHN"] == pytest.approx(0.70)

def test_failed_item_contributes_full_weight_to_unresolved():
    """Mirrors test_unresolvable_partners_are_not_redistributed."""
    class _Failing(_StubTracer):
        def trace(self, recipe, market="USA"):
            if recipe.hs6 == "610910":
                raise RuntimeError("no data")
            return super().trace(recipe, market)
    b = _basket()
    tracer = _Failing({"090121": ({"BRA": 1.0}, 0.0)})
    res = aggregate(b, {"A": 30.0, "B": 70.0, "C": 900.0, "TOTALEXP": 1000.0}, tracer, {})
    res.check_conservation()
    assert res.unresolved == pytest.approx(0.70)
    assert res.origins["BRA"] == pytest.approx(0.30)

def test_budget_figure_is_derived_from_goods_figure():
    b = _basket()
    tracer = _StubTracer({"090121": ({"BRA": 1.0}, 0.0),
                          "610910": ({"USA": 1.0}, 0.0)})
    res = aggregate(b, {"A": 30.0, "B": 70.0, "C": 900.0, "TOTALEXP": 1000.0}, tracer, {})
    assert res.goods_share_of_total == pytest.approx(0.1)
    assert res.foreign_share_of_budget == pytest.approx(
        res.foreign_share_of_goods * res.goods_share_of_total)
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/test_basket.py -q`
Expected: FAIL, `ImportError: cannot import name 'aggregate'`

- [ ] **Step 3: Write minimal implementation**

`aggregate` computes weights, traces each goods item, multiplies each item's
`origins` by its weight into a running total, adds `weight * item.unresolved`
to the running unresolved, and adds the **entire** weight to unresolved when a
trace raises. `goods_share_of_total` is goods dollars divided by the `TOTALEXP`
mean, which must be present in `means`.

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/test_basket.py -q`
Expected: 8 passed

- [ ] **Step 5: Commit**

```bash
git add src/atlas/basket.py tests/test_basket.py
git commit -m "aggregate weighted traces with basket-level value conservation"
```

---

### Task 5: One-hop comparison

**Files:**
- Modify: `src/atlas/basket.py`
- Modify: `tests/test_basket.py`

**Interfaces:**
- Consumes: `TradeSharesProvider.import_shares` from `atlas.sources.base`.
- Produces: `one_hop(basket, means, provider, year) -> dict[str, float]`,
  the spending-weighted country-of-shipment distribution, for contrast with
  the recursive result.

- [ ] **Step 1: Write the failing test**

```python
# append to tests/test_basket.py
from atlas.basket import one_hop
from atlas.sources.base import ImportShare

class _StubProvider:
    def __init__(self, table): self.table = table
    def import_shares(self, reporter_iso3, hs6, year):
        return [ImportShare(0, iso, 0.0, sh) for iso, sh in self.table.get(hs6, [])]

def test_one_hop_uses_country_of_shipment_only():
    b = _basket()
    p = _StubProvider({"090121": [("CHE", 1.0)], "610910": [("CHN", 1.0)]})
    got = one_hop(b, {"A": 30.0, "B": 70.0, "C": 900.0}, p, 2023)
    assert got["CHE"] == pytest.approx(0.30)
    assert got["CHN"] == pytest.approx(0.70)

def test_one_hop_item_with_no_reported_trade_is_not_redistributed():
    b = _basket()
    p = _StubProvider({"090121": [("CHE", 1.0)]})
    got = one_hop(b, {"A": 30.0, "B": 70.0, "C": 900.0}, p, 2023)
    assert got["CHE"] == pytest.approx(0.30)
    assert sum(got.values()) == pytest.approx(0.30)
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/test_basket.py -q`
Expected: FAIL, `ImportError: cannot import name 'one_hop'`

- [ ] **Step 3: Write minimal implementation**

For each goods item, call `import_shares(basket.market, item.hs6, year)` and
add `weight * share.share` per partner. An empty list contributes nothing and
is not renormalised, matching the recursive path's treatment of missing data.

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/test_basket.py -q`
Expected: 10 passed

- [ ] **Step 5: Commit**

```bash
git add src/atlas/basket.py tests/test_basket.py
git commit -m "add one-hop country-of-shipment comparison over the basket"
```

---

### Task 6: HTML report and CLI

**Files:**
- Create: `src/atlas/report.py`
- Create: `tests/test_report.py`
- Modify: `src/atlas/cli.py`

**Interfaces:**
- Consumes: `BasketResult` from Task 4, `one_hop` from Task 5.
- Produces: `render_html(result: BasketResult, one_hop_shares: dict[str, float]) -> str`,
  a complete standalone HTML document. Pure: no network, no file access.

- [ ] **Step 1: Write the failing test**

```python
# tests/test_report.py
import pytest
from atlas.basket import BasketResult
from atlas.report import render_html

def _result():
    return BasketResult(year=2024, market="USA",
        origins={"USA": 0.55, "CHN": 0.20, "MEX": 0.15}, unresolved=0.10,
        per_item={}, goods_share_of_total=0.301,
        foreign_share_of_goods=0.35, foreign_share_of_budget=0.10535)

def test_renders_a_standalone_document():
    html = render_html(_result(), {"CHN": 0.30, "MEX": 0.20})
    assert html.lstrip().startswith("<!doctype html")
    assert "</html>" in html

def test_report_states_unresolved_weight():
    assert "10.0%" in render_html(_result(), {})

def test_report_has_no_external_asset_references():
    html = render_html(_result(), {})
    for bad in ("http://", "https://cdn", "<script src=", "<link rel=\"stylesheet\" href=\"http"):
        assert bad not in html

def test_report_contains_no_em_dash():
    assert "—" not in render_html(_result(), {})
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/test_report.py -q`
Expected: FAIL, `ModuleNotFoundError: No module named 'atlas.report'`

- [ ] **Step 3: Write minimal implementation**

Inline CSS, inline SVG bars, no external assets. Sections in order: headline
figures with grades, one-hop against recursive as paired bars, source-country
ranking, per-category breakdown with resolved and unresolved split, evidence
legend, and the limitations carried from `README.md` rather than retyped.
Define light-theme colours on `:root` and dark-theme overrides under
`@media (prefers-color-scheme: dark)`.

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/test_report.py -q`
Expected: 4 passed

- [ ] **Step 5: Add the CLI command**

Add to `src/atlas/cli.py`, following the existing `trace` and `propose` command
style with `typer` and `rich`:

```python
@app.command()
def basket(
    html: Path = typer.Option(None, help="Write a standalone HTML report here"),
    year: int = typer.Option(2024, help="Consumer Expenditure Survey year"),
    refresh: bool = typer.Option(False, help="Re-fetch CE weights"),
) -> None:
    """Average American household dependency on foreign value added."""
```

It prints both headline figures with their grades and the top source countries,
and writes the HTML when `--html` is given.

- [ ] **Step 6: Run the full suite**

Run: `pytest -q`
Expected: all tests pass, including the original 22

- [ ] **Step 7: Commit**

```bash
git add src/atlas/report.py tests/test_report.py src/atlas/cli.py
git commit -m "add standalone HTML basket report and atlas basket command"
```

---

### Task 7: Close the self-referential recipe audit gap

**Files:**
- Modify: `src/atlas/llm/ox.py`
- Create: `tests/test_ox_audit.py`

**Interfaces:**
- Consumes: `atlas.llm.ox.audit`.
- Produces: no new names. `audit` gains one check.

Found 2026-08-21: ox-alpha proposed a lithium-ion power bank as HS 850760
containing lithium-ion cells as HS 850760. The component is the product. That
recipe is self-referential and worth 40% of the product, and `audit` passed it
silently because it checks share sums, digit shape, label resolution and BEC
class, but never compares a component's HS6 to the product's.

- [ ] **Step 1: Write the failing test**

```python
# tests/test_ox_audit.py
from atlas.llm.ox import audit

def _proposal(component_hs6):
    return {"slug": "power-bank", "name": "Power bank", "hs6": "850760",
            "assembly_value_share": 0.6,
            "components": [{"hs6": component_hs6, "name": "cells",
                            "value_share": 0.4, "reasoning": "teardown"}]}

def test_component_equal_to_product_is_flagged():
    notes = audit(_proposal("850760"))
    assert any("same HS6 as the finished product" in n for n in notes)

def test_distinct_component_is_not_flagged_for_self_reference():
    notes = audit(_proposal("850650"))
    assert not any("same HS6 as the finished product" in n for n in notes)
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/test_ox_audit.py -q`
Expected: FAIL, both assertions on the first test

- [ ] **Step 3: Write minimal implementation**

In `audit`, inside the component loop, after the digit-shape check:

```python
if code == proposal.get("hs6"):
    notes.append(
        f"{code} ({c['name']}): same HS6 as the finished product, so this "
        "recipe is self-referential and the walk would recurse into itself"
    )
```

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/test_ox_audit.py -q`
Expected: 2 passed

- [ ] **Step 5: Commit**

```bash
git add src/atlas/llm/ox.py tests/test_ox_audit.py
git commit -m "flag self-referential components in proposed recipes"
```

---

### Task 8: Documentation

**Files:**
- Modify: `README.md`

- [ ] **Step 1: Replace README limitation 7**

Limitation 7 currently reads that basket weighting does not exist and that the
average American is not modelled. Replace it with what the basket layer does
and does not cover: goods only, CE 2024 vintage, services excluded by
construction, HS6 mappings estimated and model-drafted but code-audited.

- [ ] **Step 2: Add a Household dependency section**

Show the `atlas basket` usage, both headline figures with the numbers the run
actually produced, and the one-hop against recursive contrast. Every figure
quoted here must come from a real run, never from this plan.

- [ ] **Step 3: Commit**

```bash
git add README.md
git commit -m "document the household dependency basket"
```
