"""Classify every CE leaf item as good or service, map goods to HS6, and
write the basket file the tracer consumes.

The dollar values in data/basket/leaves_2024.json are MEASURED (BLS Consumer
Expenditure Survey, 2024 annual means). Everything this script adds on top,
the good/service split and every HS6 mapping, is a judgement call drafted by
stealth/ox-alpha and audited in code against the vendored HS6 label tables.
Those mappings are graded ESTIMATED, never MEASURED, and SOURCES.md next to
the output says so in plain language.

Two deliberate departures from the bill-of-materials pipeline:

* `atlas.llm.ox.audit` rejects components whose UN BEC end-use class is
  "consumption". That rule is correct for intermediates and WRONG here:
  basket items ARE final consumption, so no BEC check is applied anywhere in
  this script.
* The model is asked for a JSON OBJECT wrapping an "items" array, because the
  defensive extractor in atlas.llm.ox (_extract_json) scans for balanced
  braces and cannot return a bare top-level array.

Batch results are checkpointed to data/basket/.classification_cache.json after
every batch, so a rerun resumes instead of paying for completed batches again.
Audit retries pass skip_cache so a cached bad answer is actually re-asked
rather than echoed back.

Output: data/basket/us_household_2024.yaml, loadable via atlas.basket.load_basket,
plus data/basket/SOURCES.md.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import httpx
import yaml

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))

from atlas.llm.ox import API, OxClient, _extract_json  # noqa: E402
from atlas.reference import hs6_labels  # noqa: E402

LEAVES_PATH = REPO / "data" / "basket" / "leaves_2024.json"
OUT_PATH = REPO / "data" / "basket" / "us_household_2024.yaml"
SOURCES_PATH = REPO / "data" / "basket" / "SOURCES.md"
CACHE_PATH = REPO / "data" / "basket" / ".classification_cache.json"

BATCH_SIZE = 20
YEAR = 2024
MARKET = "USA"

#: Branch shortfalls where BLS suppresses leaf detail below the published
#: level. Carried explicitly rather than scaled across published leaves.
#: These mappings are fixed here, not asked of the model: the note must state
#: plainly what the residual is, and the HS6 must resolve in the reference
#: tables before this script ever runs.
RESIDUALS = [
    {
        "item_code": "FOODHOME_RESIDUAL",
        "label": "Suppressed food-at-home detail",
        "branch": "FOODHOME",
        "dollars": 30.0,
        "hs6": "210690",
        "mapping_note": (
            "BLS suppresses the underlying leaf detail for part of the "
            "food-at-home branch, so this residual carries the unattributed "
            "spending explicitly rather than scaling it across the published "
            "leaves; HS 210690 (food preparations n.e.s.) stands in for the "
            "mixed suppressed detail."
        ),
    },
    {
        "item_code": "MENBOYS_RESIDUAL",
        "label": "Suppressed men's and boys' apparel detail",
        "branch": "MENBOYS",
        "dollars": 101.0,
        "hs6": "620342",
        "mapping_note": (
            "BLS suppresses the underlying leaf detail for part of the "
            "men's and boys' apparel branch, so this residual carries the "
            "unattributed spending explicitly rather than scaling it across "
            "the published leaves; HS 620342 (men's or boys' cotton trousers) "
            "is representative of the branch."
        ),
    },
    {
        "item_code": "WMNSGRLS_RESIDUAL",
        "label": "Suppressed women's and girls' apparel detail",
        "branch": "WMNSGRLS",
        "dollars": 100.0,
        "hs6": "620429",
        "mapping_note": (
            "BLS suppresses the underlying leaf detail for part of the "
            "women's and girls' apparel branch, so this residual carries the "
            "unattributed spending explicitly rather than scaling it across "
            "the published leaves; HS 620429 (women's or girls' ensembles of "
            "textile materials) is representative of the branch."
        ),
    },
]
RESIDUAL_CODES = {r["item_code"] for r in RESIDUALS}

PROMPT = """You are classifying items from the US Consumer Expenditure Survey.
Each item is something an American household buys. For each one decide:

1. is_goods: true ONLY if the household is buying a physical product that
   crosses borders as a traded good. FALSE for services: repair labour,
   installation, subscriptions, streaming or downloading, cable television,
   laundry and dry cleaning, personal care services, veterinary care,
   postage and delivery, rental of goods, admissions, and anything else
   where the household is paying for work or access rather than acquiring a
   physical product. A household buying cable television is not importing
   anything.
2. hs6: for goods only, the 6-digit HS2022 code that best represents what
   the household actually buys. Every code you give must be a REAL current
   HS code. If unsure, choose a broader code you are sure exists. Never
   invent a code. Use null for services.
3. mapping_note: ONE sentence saying why that HS6 represents that CE item.
   It must NOT merely restate the label. At least 25 characters. Use plain
   ASCII punctuation, no em dashes.

Items:

{items}

Reply with a single JSON object and nothing else:

{{"items": [{{"item_code": "...", "is_goods": true, "hs6": "230910",
"mapping_note": "..."}}, ...]}}

Include every item_code exactly once."""

KEY_ALIASES = {
    "itemCode": "item_code", "code": "item_code", "id": "item_code",
    "isGoods": "is_goods", "goods": "is_goods",
    "hs_code": "hs6", "hsCode": "hs6", "hs": "hs6",
    "note": "mapping_note", "rationale": "mapping_note",
    "reasoning": "mapping_note", "mapping": "mapping_note",
}


def _clean(text: str) -> str:
    """No em-dashes anywhere in generated content."""
    for ch in ("\u2014", "\u2013"):
        text = text.replace(ch, "-")
    return text


def _normalise_row(raw: dict) -> dict:
    out = {KEY_ALIASES.get(k, k): v for k, v in raw.items()}
    ig = out.get("is_goods")
    if isinstance(ig, str):
        out["is_goods"] = ig.strip().lower() in ("true", "yes", "1")
    hs = out.get("hs6")
    if isinstance(hs, str):
        out["hs6"] = hs.strip()
    elif hs is not None:
        out["hs6"] = str(hs).strip() if str(hs).strip().isdigit() else None
    return out


def classify_batch(client: OxClient, batch: list[dict],
                   hint: str = "") -> dict[str, dict]:
    """item_code -> raw classification row. Raises on failure.

    `hint` carries extra instructions for audit retries: the rejected code and
    a list of real codes from our reference table to choose from instead.
    """
    listing = "\n".join(
        f'- item_code: {leaf["item_code"]} | label: {leaf["label"]}'
        for leaf in batch
    )
    body = {
        "model": client.model,
        "messages": [
            {"role": "user",
             "content": PROMPT.format(items=listing) + hint}
        ],
        "reasoning": {"effort": "medium"},
        "max_tokens": 8000,
    }
    r = httpx.post(
        API,
        headers={
            "Authorization": f"Bearer {client.api_key}",
            "Content-Type": "application/json",
        },
        json=body,
        timeout=300.0,
    )
    r.raise_for_status()
    payload = r.json()
    if "error" in payload:
        raise RuntimeError(payload["error"])
    content = payload["choices"][0]["message"].get("content") or ""
    if not content.strip():
        raise RuntimeError("model returned empty content")
    obj = _extract_json(content)
    rows = obj.get("items") if isinstance(obj, dict) else None
    if not isinstance(rows, list):
        raise ValueError("reply had no items array")
    out: dict[str, dict] = {}
    for raw in rows:
        if isinstance(raw, dict):
            row = _normalise_row(raw)
            code = row.get("item_code")
            if code:
                code = str(code).strip()
                out[code] = row
                # The model drops leading zeros on numeric CE codes; index the
                # zero-padded form too so the lookup still hits.
                if code.isdigit():
                    out.setdefault(code.zfill(6), row)
    return out


def unknown_item(leaf: dict, note: str) -> dict:
    return {
        "leaf": leaf,
        "is_goods": False,
        "hs6": None,
        "grade": "UNKNOWN",
        "mapping_note": _clean(note),
    }


def _load_cache() -> dict[str, dict]:
    if CACHE_PATH.exists():
        return json.loads(CACHE_PATH.read_text())
    return {}


def _save_cache(cache: dict[str, dict]) -> None:
    CACHE_PATH.write_text(json.dumps(cache, indent=2))


_RETRY_HINTS: dict[str, str] = {}


def classify_all(client: OxClient, leaves: list[dict],
                 skip_cache: set[str] | None = None) -> dict[str, dict]:
    """Classify every leaf, one batch at a time, with per-batch checkpoints.

    A batch that fails twice leaves its leaves UNKNOWN rather than guessed.
    Codes in skip_cache are re-asked even if a cached answer exists; the audit
    pass uses that to force a genuine retry of a rejected answer.
    """
    skip = skip_cache or set()
    cache = _load_cache()
    results: dict[str, dict] = {}
    batches = [leaves[i : i + BATCH_SIZE] for i in range(0, len(leaves), BATCH_SIZE)]
    for n, batch in enumerate(batches, 1):
        pending = [
            leaf
            for leaf in batch
            if leaf["item_code"] not in cache or leaf["item_code"] in skip
        ]
        if not pending:
            print(f"batch {n}/{len(batches)} cached ({len(batch)} leaves)")
        else:
            hint = "".join(_RETRY_HINTS.get(leaf["item_code"], "") for leaf in pending)
            try:
                rows = classify_batch(client, pending, hint=hint)
            except Exception as exc:
                print(f"batch {n}/{len(batches)} failed ({exc}); retrying once")
                try:
                    rows = classify_batch(client, pending, hint=hint)
                except Exception as exc2:
                    print(
                        f"batch {n}/{len(batches)} failed again ({exc2}); "
                        "marking UNKNOWN"
                    )
                    rows = {}
                    for leaf in pending:
                        cache[leaf["item_code"]] = unknown_item(
                            leaf,
                            "Classification failed twice for this leaf; the "
                            "model could not be asked whether it is a good or "
                            "a service, so it is carried as UNKNOWN rather "
                            "than guessed.",
                        )
                    _save_cache(cache)
            else:
                for leaf in pending:
                    row = rows.get(leaf["item_code"])
                    if row is None:
                        cache[leaf["item_code"]] = unknown_item(
                            leaf,
                            "The model omitted this leaf from its reply, so it "
                            "is carried as UNKNOWN rather than guessed.",
                        )
                    else:
                        cache[leaf["item_code"]] = {
                            "leaf": leaf,
                            "is_goods": bool(row.get("is_goods")),
                            "hs6": row.get("hs6") or None,
                            "grade": "ESTIMATED",
                            "mapping_note": _clean(
                                str(row.get("mapping_note") or "")
                            ),
                        }
                _save_cache(cache)
                print(f"batch {n}/{len(batches)} ok ({len(pending)} leaves)")
        for leaf in batch:
            results[leaf["item_code"]] = cache[leaf["item_code"]]
    return results


def _hs6_ok(hs: object, labels: dict) -> bool:
    return (
        isinstance(hs, str) and hs.isdigit() and len(hs) == 6 and hs in labels
    )


def _chapter_candidates(rejected: str, labels: dict, limit: int = 80) -> list[str]:
    """Real codes from the same HS2 chapter as a rejected code.

    The reference tables are HS96 while the model answers from HS2022, so a
    plausible code is often one that was split or renumbered after 1996.
    Codes sharing the rejected code's first four digits come first, then the
    rest of the chapter. Offering codes we actually hold keeps the retry
    inside auditable space.
    """
    chapter = rejected[:2]
    heading = rejected[:4]
    cands = [k for k in labels if k.startswith(chapter)]
    cands.sort(key=lambda k: (0 if k.startswith(heading) else 1, k))
    return cands[:limit]


def _retry_hint(rejected: str, labels: dict) -> str:
    cands = _chapter_candidates(rejected, labels)
    listing = ", ".join(cands) if cands else "(none)"
    return (
        f"\n\nIMPORTANT CORRECTION for this run: HS {rejected} does not exist "
        f"in our reference tables, which follow HS96. Do not use it. Pick a "
        f"code that DOES exist. Real codes from the same HS chapter you may "
        f"use if any fits: {listing}. If none of those fits, pick the "
        f"broadest real code elsewhere that does describe the item."
    )


def audit_and_repair(client: OxClient, results: dict[str, dict],
                     cache: dict[str, dict]) -> dict[str, dict]:
    """Apply the code audit to every row before it is written.

    Note: NO BEC check here. Basket items are final consumer goods, so a BEC
    end-use class of "consumption" is expected and correct. The BOM audit rule
    that rejects consumption-classified components does not apply.
    """
    labels = hs6_labels()
    fixed: dict[str, dict] = {}
    for code, res in results.items():
        leaf = res["leaf"]
        if res["grade"] == "UNKNOWN":
            fixed[code] = res
            continue
        note_ok = (
            len(res["mapping_note"]) >= 25
            and res["mapping_note"].strip() != leaf["label"].strip()
        )
        if res["is_goods"]:
            if not _hs6_ok(res["hs6"], labels):
                # Ask again for this single item before giving up on the HS6.
                # skip_cache forces a real retry, not a cached echo, and the
                # hint names the rejected code plus real alternatives.
                rejected = res["hs6"] if isinstance(res["hs6"], str) else "none"
                _RETRY_HINTS[code] = _retry_hint(rejected, labels)
                retry = classify_all(
                    client, [leaf], skip_cache={code}
                ).get(code, {})
                hs = retry.get("hs6")
                hs_ok = (
                    retry.get("grade") != "UNKNOWN"
                    and _hs6_ok(hs, labels)
                )
                if hs_ok:
                    res["hs6"] = hs
                    if len(str(retry.get("mapping_note") or "")) >= 25:
                        res["mapping_note"] = _clean(retry["mapping_note"])
                        note_ok = True
                cache[code] = res
                _save_cache(cache)
            else:
                hs_ok = True
            if not hs_ok:
                fixed[code] = {
                    "leaf": leaf,
                    "is_goods": False,
                    "hs6": None,
                    "grade": "UNKNOWN",
                    "mapping_note": _clean(
                        "No valid HS6 could be resolved for this leaf: the "
                        "proposed code was rejected by the reference table "
                        "audit, so it is carried as UNKNOWN rather than "
                        "mapped to an invented code."
                    ),
                }
                continue
            if not note_ok:
                fixed[code] = _fix_note(client, code, res, labels, cache)
                continue
            fixed[code] = res
        else:
            res["hs6"] = None
            if not note_ok:
                res["mapping_note"] = _clean(
                    "Classified as a service: the household pays for work or "
                    "access, not a physical product crossing a border, so "
                    "there is nothing to trace through the trade layer."
                )
                cache[code] = res
                _save_cache(cache)
            fixed[code] = res
    return fixed


def _fix_note(client: OxClient, code: str, res: dict, labels: dict,
              cache: dict[str, dict]) -> dict:
    """One more single-item ask for a usable note; otherwise record honestly."""
    leaf = res["leaf"]
    retry = classify_all(client, [leaf], skip_cache={code}).get(code, {})
    note = _clean(str(retry.get("mapping_note") or ""))
    if (
        retry.get("grade") != "UNKNOWN"
        and len(note) >= 25
        and note.strip() != leaf["label"].strip()
    ):
        res["mapping_note"] = note
    else:
        hs_label = labels.get(res.get("hs6") or "", "")
        res["mapping_note"] = _clean(
            f"Mapped to HS {res['hs6']} ({hs_label}) by stealth/ox-alpha; the "
            f"model's own rationale was unusable, so this placeholder records "
            f"that the mapping is ESTIMATED, not measured."
        )
    cache[code] = res
    _save_cache(cache)
    return res


def append_residuals(leaves: list[dict]) -> list[dict]:
    """Add the three residual items to the leaves file so the weighting layer
    sees their dollars, unless they are already there."""
    existing = {leaf["item_code"] for leaf in leaves}
    added = [r for r in RESIDUALS if r["item_code"] not in existing]
    if added:
        leaves.extend(
            {
                "item_code": r["item_code"],
                "label": r["label"],
                "branch": r["branch"],
                "dollars": r["dollars"],
            }
            for r in added
        )
        LEAVES_PATH.write_text(json.dumps(leaves, indent=2) + "\n")
        print(f"appended {len(added)} residual items to {LEAVES_PATH.name}")
    return leaves


def residual_results(leaves: list[dict]) -> dict[str, dict]:
    """Fixed classifications for the residual items. Not asked of the model."""
    leaf_of = {leaf["item_code"]: leaf for leaf in leaves}
    return {
        r["item_code"]: {
            "leaf": leaf_of[r["item_code"]],
            "is_goods": True,
            "hs6": r["hs6"],
            "grade": "ESTIMATED",
            "mapping_note": _clean(r["mapping_note"]),
        }
        for r in RESIDUALS
        if r["item_code"] in leaf_of
    }


SOURCES_TEXT = """# Sources: US household consumption basket, 2024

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
"""


def write_sources() -> None:
    SOURCES_PATH.write_text(SOURCES_TEXT)


def main() -> None:
    leaves = json.loads(LEAVES_PATH.read_text())
    leaves = append_residuals(leaves)

    model_leaves = [leaf for leaf in leaves if leaf["item_code"] not in RESIDUAL_CODES]

    client = OxClient()
    print(f"classifying {len(model_leaves)} leaves with {client.model}")

    results = classify_all(client, model_leaves)
    results.update(residual_results(leaves))
    results = audit_and_repair(
        client, results, json.loads(CACHE_PATH.read_text())
    )

    # Coverage check: every input leaf appears exactly once.
    assert set(results) == {leaf["item_code"] for leaf in leaves}, "coverage mismatch"
    assert len(results) == len(leaves), "duplicate item codes in output"

    items = []
    for leaf in leaves:
        r = results[leaf["item_code"]]
        items.append(
            {
                "item_code": leaf["item_code"],
                "label": leaf["label"],
                "branch": leaf["branch"],
                "is_goods": r["is_goods"],
                "hs6": r["hs6"],
                "mapping_note": r["mapping_note"],
                "grade": r["grade"],
            }
        )

    basket = {
        "year": YEAR,
        "market": MARKET,
        "sources": [
            (
                "CE vintage 2024, CXU<item>LB1101M annual means, from the "
                "cx.data.1.AllData bulk file retrieved 2026-08-21. See "
                "data/basket/SOURCES.md."
            ),
            (
                "Good/service split and HS6 mappings are ESTIMATED, drafted by "
                "stealth/ox-alpha and audited in code against the vendored HS6 "
                "reference tables. They are not measured."
            ),
        ],
        "items": items,
    }
    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUT_PATH.write_text(
        yaml.safe_dump(basket, sort_keys=False, allow_unicode=True, width=100)
    )
    write_sources()

    goods = [i for i in items if i["is_goods"]]
    services = [i for i in items if not i["is_goods"] and i["grade"] == "ESTIMATED"]
    unknown = [i for i in items if i["grade"] == "UNKNOWN"]
    dollars_of = {leaf["item_code"]: leaf["dollars"] for leaf in leaves}
    goods_dollars = sum(
        dollars_of[i["item_code"]] for i in items if i["is_goods"]
    )
    print()
    print(f"total items:        {len(items)}")
    print(f"goods:              {len(goods)}")
    print(f"services:           {len(services)}")
    print(f"unknown:            {len(unknown)}")
    print(f"goods dollar total: {goods_dollars:>10.0f}")
    print(f"wrote {OUT_PATH}")
    print(f"wrote {SOURCES_PATH}")


if __name__ == "__main__":
    main()
