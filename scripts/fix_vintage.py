"""Fix vintage-dead HS6 mappings in data/basket/us_household_2024.yaml.

THE BUG this fixes: 15 of the 211 goods items are mapped to HS6 codes that
resolve fine in our HS96 reference label table but do not exist in the HS2022
data UN Comtrade actually serves. Comtrade returns zero partners for them, so
their whole basket weight is booked as unresolved. The audit that built the
basket asked "does the code appear in hs6_labels()", which was the wrong test.
The right test is "does Comtrade actually report US imports of this code".

What this script does:

1. Probes every goods item against live Comtrade (import_shares USA 2023) and
   collects every item returning an EMPTY partner list. Those are broken.
2. For each broken item asks stealth/ox-alpha for up to 5 candidate HS2022
   codes representing the same consumer item.
3. Verifies EVERY candidate against live Comtrade. A candidate is accepted
   only if import_shares returns a NON-EMPTY list. Among accepted candidates
   it picks the one with the largest total reported import value, because for
   a split heading that is the sub-heading carrying the bulk of the trade.
   The probe is the audit; the model's word is never sufficient.
4. Leaves an item unchanged when nothing verifies, and says so.
5. Writes accepted codes back into the basket YAML, updating both hs6 and
   mapping_note, and prints a repair table plus total weight repaired.

Country attribution is untouched throughout: it comes from UN Comtrade only.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import httpx
import yaml

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))

from atlas.basket import load_basket  # noqa: E402
from atlas.llm.ox import API, DEFAULT_MODEL, OxClient  # noqa: E402
from atlas.sources.comtrade import ComtradeProvider  # noqa: E402

BASKET_PATH = REPO / "data" / "basket" / "us_household_2024.yaml"
LEAVES_PATH = REPO / "data" / "basket" / "leaves_2024.json"
TRADE_YEAR = 2023


CANDIDATE_PROMPT = """A US Consumer Expenditure Survey basket item maps to an \
HS6 trade code that is dead in current data.

Consumer item label: "{label}"
Current HS6 code: {hs6}
That code resolves in the old HS96 nomenclature but returns zero US import \
records in UN Comtrade's HS2022 vintage, meaning it was retired, split into \
sub-headings, or renumbered in a later Harmonized System revision.

Give me up to 5 CANDIDATE six digit codes from the CURRENT HS2022 nomenclature \
that represent this same consumer item as it is actually reported in trade \
data today. Rules:

- Only real HS2022 six digit codes used in trade reporting. If the old heading \
was split, list the successor sub-headings separately.
- Do not guess codes you are unsure exist. Prefer broader headings you are sure of.
- Rank them by how likely each carries the bulk of US imports of this item.

Return ONLY a JSON array of objects with exactly these keys:
  [{{"hs6": "123456", "why": "one sentence"}}, ...]
"""


def ask_candidates(client: OxClient, item_code: str, label: str, hs6: str) -> list[dict]:
    """Ask ox-alpha for candidate HS2022 codes. Returns [{hs6, why}, ...].

    Parsed defensively: the model wraps replies in markdown fences despite
    advertising structured output, and sometimes uses 'code' instead of 'hs6'.
    """
    body = {
        "model": client.model,
        "messages": [{
            "role": "user",
            "content": CANDIDATE_PROMPT.format(label=label, hs6=hs6),
        }],
        "reasoning": {"effort": "high"},
        "max_tokens": 4000,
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
    text = content.strip()
    fence = re.search(r"```(?:json)?\s*(.+?)```", text, re.S)
    if fence:
        text = fence.group(1).strip()
    start = text.find("[")
    end = text.rfind("]")
    if start == -1 or end == -1:
        raise ValueError(f"{item_code}: no JSON array in reply: {text[:200]!r}")
    arr = json.loads(text[start : end + 1])

    out = []
    for c in arr:
        if not isinstance(c, dict):
            continue
        code = c.get("hs6") or c.get("code") or c.get("hs_code") or c.get("hsCode")
        why = c.get("why") or c.get("reasoning") or c.get("note") or ""
        if not isinstance(code, str):
            continue
        code = code.strip()
        if not (code.isdigit() and len(code) == 6):
            continue
        out.append({"hs6": code, "why": str(why)})
    return out


def main() -> None:
    basket = load_basket(BASKET_PATH)
    provider = ComtradeProvider()
    means = {
        row["item_code"]: float(row["dollars"])
        for row in json.loads(LEAVES_PATH.read_text())
    }

    # ---- Step 1: probe every goods item against live Comtrade -------------
    print(f"Probing {sum(1 for i in basket.items if i.is_goods)} goods items "
          f"against Comtrade {TRADE_YEAR} (cached where possible)...", flush=True)
    broken = []
    for item in basket.items:
        if not item.is_goods:
            continue
        shares = provider.import_shares(basket.market, item.hs6, TRADE_YEAR)
        if not shares:
            broken.append(item)

    print(f"\n{len(broken)} of "
          f"{sum(1 for i in basket.items if i.is_goods)} goods items return an "
          f"EMPTY partner list from Comtrade {TRADE_YEAR}:")
    for it in broken:
        w = means.get(it.item_code, 0.0)
        print(f"  {it.item_code:<10} {it.hs6}  {it.label}  (${w:,.0f})")

    if not broken:
        print("\nNothing to fix.")
        return

    # ---- Steps 2 and 3: propose candidates, verify against the probe ------
    client = OxClient()
    repairs: dict[str, dict] = {}     # item_code -> accepted repair record
    unrepairable: list[tuple[str, str, str]] = []   # (code, hs6, reason)

    for it in broken:
        print(f"\n--- {it.item_code}  '{it.label}'  current {it.hs6}", flush=True)
        try:
            candidates = ask_candidates(client, it.item_code, it.label, it.hs6)
        except Exception as e:
            unrepairable.append((it.item_code, it.hs6, f"model call failed: {e}"))
            continue
        print(f"    model proposed {[c['hs6'] for c in candidates]}")

        verified = []
        for c in candidates:
            code = c["hs6"]
            if code == it.hs6:
                continue  # the dead code itself is never a candidate
            shares = provider.import_shares(basket.market, code, TRADE_YEAR)
            if shares:
                total = sum(s.value_usd for s in shares)
                partners = len(shares)
                print(f"    VERIFY {code}: OK, {partners} partners, "
                      f"${total:,.0f} total imports ({c['why'][:60]})")
                verified.append((code, total, partners))
            else:
                print(f"    VERIFY {code}: EMPTY, rejected ({c['why'][:60]})")

        if not verified:
            unrepairable.append((it.item_code, it.hs6,
                                 "no candidate returned any US import data"))
            continue

        best_code, best_val, best_n = max(verified, key=lambda t: t[1])
        best_why = next(c["why"] for c in candidates if c["hs6"] == best_code)
        repairs[it.item_code] = {
            "old_hs6": it.hs6,
            "new_hs6": best_code,
            "value_usd": best_val,
            "partners": best_n,
            "weight": means.get(it.item_code, 0.0),
            "label": it.label,
            "model_why": best_why,
        }
        print(f"    ACCEPTED {best_code} "
              f"(largest reported value among verified candidates)")

    # ---- Step 5: write accepted codes back into the YAML ------------------
    if repairs:
        raw = yaml.safe_load(BASKET_PATH.read_text())
        changed = 0
        for entry in raw["items"]:
            rec = repairs.get(str(entry.get("item_code")))
            if not rec:
                continue
            old, new = rec["old_hs6"], rec["new_hs6"]
            entry["mapping_note"] = (
                f"Mapped first to HS6 {old}, a retired HS96-era heading that "
                f"returns no US import records from UN Comtrade in its HS2022 "
                f"vintage. Re-mapped to HS6 {new}, which Comtrade reports "
                f"against {rec['partners']} partner countries in {TRADE_YEAR}. "
                f"Candidate codes were drafted by stealth/ox-alpha and every "
                f"one was verified against live Comtrade before acceptance; "
                f"the accepted code carried the largest reported import value. "
                f"The CE-item-to-HS6 mapping itself remains ESTIMATED."
            )
            entry["hs6"] = new
            changed += 1
        assert changed == len(repairs), "not every repair found its YAML entry"
        BASKET_PATH.write_text(
            yaml.safe_dump(raw, sort_keys=False, allow_unicode=True, width=88)
        )
        print(f"\nWrote {changed} repaired mappings back to {BASKET_PATH}")

    # ---- Step 6: report ---------------------------------------------------
    print("\n=== Repaired mappings ===")
    header = (f"{'item_code':<10} {'label':<44} {'old':<8} {'new':<8} "
              f"{'partners':>8} {'weight $':>12}")
    print(header)
    print("-" * len(header))
    total_weight = 0.0
    for code in sorted(repairs):
        rec = repairs[code]
        total_weight += rec["weight"]
        lbl = rec["label"][:43]
        print(f"{code:<10} {lbl:<44} {rec['old_hs6']:<8} {rec['new_hs6']:<8} "
              f"{rec['partners']:>8} {rec['weight']:>12,.0f}")
    print("-" * len(header))
    goods_total = sum(
        means[i.item_code] for i in basket.items
        if i.is_goods and i.item_code in means
    )
    print(f"Total basket weight repaired: ${total_weight:,.0f} "
          f"= {total_weight / goods_total:.2%} of goods spending "
          f"(${goods_total:,.0f}).")

    if unrepairable:
        print("\n=== LEFT UNCHANGED (no candidate verified against Comtrade) ===")
        for code, hs6, why in unrepairable:
            w = means.get(code, 0.0)
            print(f"  {code:<10} {hs6}  ${w:,.0f}  {why}")


if __name__ == "__main__":
    main()
