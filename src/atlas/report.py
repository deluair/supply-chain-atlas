"""Standalone HTML report for a household basket result.

One public function, `render_html`. It is pure: no network, no file reads,
and imports limited to the standard library plus `atlas.basket` and
`atlas.metrics`. All styling and all charts are inline, so the document works
offline from a single file.

The point of the report is the disagreement between the recursive trace
(where value was created) and the one-hop view (country of shipment). Every
design choice serves that comparison.
"""

from __future__ import annotations

import html
import math
from collections.abc import Iterable

from .basket import BasketResult
from .metrics import concentration_metrics

#: How many rows the per-category section shows before it is capped.
MAX_CATEGORY_ROWS = 25


def _esc(text: str) -> str:
    return html.escape(str(text))


def _pct(value: float) -> str:
    """Percentages: one decimal place, everywhere, consistently."""
    return f"{value * 100:.1f}%"


def _sorted_origins(origins: dict[str, float]) -> list[tuple[str, float]]:
    return sorted(origins.items(), key=lambda kv: (-kv[1], kv[0]))


_CSS = """
:root {
  /* Light theme tokens. Marks reference these roles, never a raw hex. */
  --surface-1:#fcfcfb;
  --text-primary:#0b0b0b;
  --text-secondary:#52514e;
  --series-1:#2a78d6;
  --series-2:#eb6834;
  --neutral:#c9c8c2;
}
@media (prefers-color-scheme: dark) {
  :root:where(:not([data-theme="light"])) {
    --surface-1:#1a1a19;
    --text-primary:#ffffff;
    --text-secondary:#c3c2b7;
    --series-1:#3987e5;
    --series-2:#d95926;
    --neutral:#4a4a46;
  }
}
:root[data-theme="dark"] {
  --surface-1:#1a1a19;
  --text-primary:#ffffff;
  --text-secondary:#c3c2b7;
  --series-1:#3987e5;
  --series-2:#d95926;
  --neutral:#4a4a46;
}
* { box-sizing:border-box; }
body {
  margin:0;
  padding:48px 24px 80px;
  background:var(--surface-1);
  color:var(--text-primary);
  font-family:-apple-system, BlinkMacSystemFont, "Segoe UI", Helvetica, Arial, sans-serif;
  font-size:15px;
  line-height:1.55;
}
main { max-width:860px; margin:0 auto; }
h1 { font-size:30px; line-height:1.2; margin:0 0 10px; }
h2 { font-size:19px; margin:56px 0 6px; }
.standfirst {
  color:var(--text-secondary);
  font-size:17px;
  max-width:44em;
  margin:0 0 8px;
}
.meta { color:var(--text-secondary); font-size:13px; margin-bottom:8px; }
.tiles { display:flex; gap:16px; flex-wrap:wrap; margin-top:28px; }
.tile {
  flex:1 1 200px;
  border:1px solid var(--neutral);
  border-radius:8px;
  padding:18px 18px 14px;
}
.tile .big { font-size:34px; font-weight:700; letter-spacing:-0.5px; }
.tile .lab { color:var(--text-secondary); font-size:13px; margin-top:2px; }
.chip {
  display:inline-block;
  margin-top:10px;
  font-size:10px;
  letter-spacing:0.08em;
  text-transform:uppercase;
  color:var(--text-secondary);
  border:1px solid var(--neutral);
  border-radius:999px;
  padding:2px 9px;
}
.legend { display:flex; gap:22px; flex-wrap:wrap; margin:14px 0 18px; font-size:13px; }
.legend .key { display:flex; align-items:center; gap:7px; color:var(--text-secondary); }
.swatch { width:18px; height:8px; border-radius:0 4px 4px 0; flex:none; }
.swatch.s1 { background:var(--series-1); }
.swatch.s2 { background:var(--series-2); }
.swatch.nt { background:var(--neutral); }
.chart { margin-top:8px; }
.crow { display:flex; align-items:center; gap:12px; margin-bottom:8px; }
.clabel {
  width:150px; flex:none;
  font-size:13px; color:var(--text-primary);
  white-space:nowrap; overflow:hidden; text-overflow:ellipsis;
}
.cbars { flex:1; min-width:0; }
.brow { display:flex; align-items:center; gap:8px; }
.brow + .brow { margin-top:2px; } /* 2px gap between the two bars of a group */
.track {
  flex:1; display:flex; align-items:center; gap:8px; min-height:12px;
  border-left:1px solid color-mix(in srgb, var(--neutral) 70%, transparent);
}
.fill { height:8px; border-radius:0 4px 4px 0; flex:none; } /* rounded on the data end only */
.fill.s1 { background:var(--series-1); }
.fill.s2 { background:var(--series-2); }
.fill.nt { background:var(--neutral); }
.val { font-size:11px; color:var(--text-secondary); white-space:nowrap; }
.note { color:var(--text-secondary); font-size:13px; margin-top:10px; }
.caveat {
  border:1px solid var(--series-2);
  border-left-width:4px;
  border-radius:6px;
  padding:14px 16px;
  margin:28px 0 0;
  font-size:14px;
  color:var(--text-secondary);
}
.caveat strong { color:var(--text-primary); }
.catrow { display:flex; align-items:center; gap:12px; margin-bottom:8px; }
.compbar {
  flex:1; min-width:0; height:10px;
  display:flex; gap:2px;      /* 2px surface gap between the two parts */
}
.part { height:100%; }
.part.res { background:var(--series-1); border-radius:0 4px 4px 0; }
.part.unres { background:var(--neutral); border-radius:4px 0 0 4px; }
table { border-collapse:collapse; width:100%; font-size:13px; margin-top:12px; }
th, td {
  text-align:left;
  padding:6px 10px;
  border-bottom:1px solid color-mix(in srgb, var(--neutral) 55%, transparent);
}
th {
  color:var(--text-secondary);
  font-weight:600;
  font-size:11px;
  letter-spacing:0.05em;
  text-transform:uppercase;
}
td.num, th.num { text-align:right; font-variant-numeric:tabular-nums; }
ul.limits { color:var(--text-secondary); font-size:14px; padding-left:20px; }
ul.limits li { margin-bottom:6px; }
dl.grades dt { font-weight:600; font-size:13px; margin-top:10px; }
dl.grades dd { margin:2px 0 0; color:var(--text-secondary); font-size:13px; }
footer { margin-top:64px; color:var(--text-secondary); font-size:12px; }
"""


def _legend(keys: Iterable[tuple[str, str]]) -> str:
    """keys: (css class, label) pairs rendered as swatches."""
    items = "".join(
        f'<span class="key"><span class="swatch {cls}"></span>{_esc(lab)}</span>'
        for cls, lab in keys
    )
    return f'<div class="legend">{items}</div>'


def _grouped_row(label: str, rec: float, hop: float, scale: float) -> str:
    def bar(cls: str, v: float) -> str:
        w = 0.0 if scale <= 0 else max(0.0, min(100.0, v / scale * 100.0))
        return (
            '<div class="brow">'
            f'<div class="track"><div class="fill {cls}" style="width:{w:.3f}%"></div>'
            f'<span class="val">{_pct(v)}</span></div>'
            "</div>"
        )

    return (
        '<div class="crow">'
        f'<div class="clabel" title="{_esc(label)}">{_esc(label)}</div>'
        '<div class="cbars">'
        f'{bar("s1", rec)}'
        f'{bar("s2", hop)}'
        "</div>"
        "</div>"
    )


def _single_row(label: str, value: float, scale: float) -> str:
    w = 0.0 if scale <= 0 else max(0.0, min(100.0, value / scale * 100.0))
    return (
        '<div class="crow">'
        f'<div class="clabel" title="{_esc(label)}">{_esc(label)}</div>'
        '<div class="cbars">'
        '<div class="brow">'
        f'<div class="track"><div class="fill s1" style="width:{w:.3f}%"></div>'
        f'<span class="val">{_pct(value)}</span></div>'
        "</div>"
        "</div>"
        "</div>"
    )


def _lead_chart(result: BasketResult, one_hop_shares: dict[str, float]) -> str:
    """Grouped horizontal bars, top 12 countries by recursive share.

    Both series share ONE x scale, so the eye compares lengths honestly.
    """
    ranked = _sorted_origins(result.origins)[:12]
    # Countries appearing only in the one-hop series stay visible if they
    # belong to a shown country row; they never add rows of their own here.
    scale = max(
        [w for _, w in ranked]
        + [one_hop_shares.get(iso, 0.0) for iso, _ in ranked]
        + [1e-9]
    )
    rows = "".join(
        _grouped_row(iso, rec, one_hop_shares.get(iso, 0.0), scale)
        for iso, rec in ranked
    )
    legend = _legend([
        ("s1", "Recursive, where value was created"),
        ("s2", "One-hop, country of shipment"),
    ])
    if result.domestic_supply > 0.0:
        caveat = (
            '<div class="caveat"><strong>How the domestic share is measured.</strong> '
            "The trade record only shows imports, so a walk that starts there credits "
            "every dollar of a good to foreign suppliers. Each good is therefore split "
            "before tracing, by the import penetration of the industry that makes it: "
            "imports over apparent domestic consumption, which is shipments plus imports "
            "minus exports, from the Census Annual Integrated Economic Survey and Census "
            "trade for 2023. Only the imported part goes through the walk. One gap "
            "remains: the Census survey frame does not cover agriculture, so "
            f"{_pct(result.unmeasured_weight)} of goods weight (fresh produce, nuts and "
            "eggs) has no penetration measure and keeps the old treatment of being "
            "counted as entirely imported. That weight is stated on this page rather "
            "than hidden, and it makes the foreign share slightly too high.</div>"
        )
    else:
        caveat = (
            '<div class="caveat"><strong>Upper bound (penetration disabled).</strong> '
            "No import penetration split was applied to this run. Because the trade "
            "record only shows imports, every good is treated as entirely imported and "
            "the foreign shares below are ceilings rather than consumption shares.</div>"
        )
    return (
        f"{caveat}"
        "<h2>Where the value comes from, two ways</h2>"
        '<p class="note">Top 12 countries by recursive share of goods value. '
        "The two bars rarely agree: customs records the country of shipment, "
        "the recursive walk follows the inputs. The gap between them is the finding.</p>"
        '<p class="note">The domestic row has no one-hop bar, and that is not '
        "missing data. One-hop reads the import record, and a country does not "
        "import from itself, so the shipment view is structurally blind to value "
        "added at home. Only the recursive walk can see it.</p>"
        f"{legend}"
        f'<div class="chart">{rows}</div>'
    )


def _concentration_section(result: BasketResult) -> str:
    """Foreign supplier concentration bounds (HHI, N_eff, CR3) without dropping unresolved."""
    prof = concentration_metrics(
        result.origins, result.unresolved, exclude_iso3=result.market
    )
    if prof.tier == "no_exposure":
        return ""
    neff_hi = (
        f"{prof.effective_suppliers_upper:.2f}"
        if math.isfinite(prof.effective_suppliers_upper)
        and prof.effective_suppliers_upper < 1e6
        else "unbounded"
    )
    tier_label = prof.tier.replace("_", " ")
    return (
        "<h2>Foreign supply concentration</h2>"
        '<p class="note">Computed over the foreign-plus-unresolved import portfolio '
        f"(excluding {_esc(result.market)}). Sharp bounds hold unresolved weight "
        "explicitly rather than renormalising it away: lower HHI assumes unresolved "
        "trade is dispersed across distinct partners, upper HHI loads it onto the "
        "largest foreign origin.</p>"
        "<table>"
        "<thead><tr>"
        "<th>metric</th>"
        '<th class="num">lower bound</th>'
        '<th class="num">conditional</th>'
        '<th class="num">upper bound</th>'
        "</tr></thead>"
        "<tbody>"
        "<tr><td>Foreign HHI (10,000-point scale)</td>"
        f'<td class="num">{prof.hhi_lower_10k:.0f}</td>'
        f'<td class="num">{prof.hhi_conditional_10k:.0f}</td>'
        f'<td class="num">{prof.hhi_upper_10k:.0f}</td></tr>'
        "<tr><td>Effective foreign suppliers (1 / HHI)</td>"
        f'<td class="num">{prof.effective_suppliers_lower:.2f}</td>'
        f'<td class="num">{prof.effective_suppliers_conditional:.2f}</td>'
        f'<td class="num">{neff_hi}</td></tr>'
        "<tr><td>Top-1 foreign share (CR1)</td>"
        f'<td class="num">{_pct(prof.cr1_lower)}</td>'
        '<td class="num">-</td>'
        f'<td class="num">{_pct(prof.cr1_upper)}</td></tr>'
        "<tr><td>Top-3 foreign share (CR3)</td>"
        f'<td class="num">{_pct(prof.cr3_lower)}</td>'
        '<td class="num">-</td>'
        f'<td class="num">{_pct(prof.cr3_upper)}</td></tr>'
        "</tbody></table>"
        f'<p class="note">DOJ/FTC 2023 concentration tier: <strong>{_esc(tier_label)}</strong> '
        "(thresholds: 1,000 moderate, 1,800 highly concentrated).</p>"
    )


def _ranking_chart(result: BasketResult) -> str:
    ranked = _sorted_origins(result.origins)[:15]
    scale = max([w for _, w in ranked] + [1e-9])
    rows = "".join(_single_row(iso, w, scale) for iso, w in ranked)
    return (
        "<h2>Source country ranking</h2>"
        '<p class="note">Recursive shares of total goods value, top 15, '
        "values direct-labelled at the end of each bar.</p>"
        f'<div class="chart">{rows}</div>'
    )


def _per_category(result: BasketResult, item_labels: dict[str, str] | None) -> str:
    if not result.per_item:
        return (
            "<h2>Per category</h2>"
            '<p class="note">No per-item traces are present in this result, '
            "so there is nothing to break down by category.</p>"
        )
    labels = item_labels or {}
    rows_data = []
    for code, trace in result.per_item.items():
        resolved = trace.resolved
        unresolved = trace.unresolved
        total = resolved + unresolved
        unres_share = (unresolved / total) if total > 0 else 1.0
        rows_data.append((code, resolved, unresolved, unres_share))
    # Worst-explained categories first: the gaps lead the section.
    rows_data.sort(key=lambda r: (-r[3], r[0]))
    shown = rows_data[:MAX_CATEGORY_ROWS]
    omitted = len(rows_data) - len(shown)

    parts = []
    for code, resolved, unresolved, _ in shown:
        name = labels.get(code, code)
        total = resolved + unresolved
        res_w = max(0.0, min(100.0, (resolved / total * 100.0))) if total > 0 else 0.0
        parts.append(
            '<div class="catrow">'
            f'<div class="clabel" title="{_esc(name)}">{_esc(name)}</div>'
            '<div class="compbar">'
            f'<div class="part res" style="width:{res_w:.3f}%"></div>'
            f'<div class="part unres" style="flex:1"></div>'
            "</div>"
            f'<span class="val">{_pct(unresolved)} unresolved</span>'
            "</div>"
        )
    cap_note = (
        f"Showing {len(shown)} of {len(rows_data)} traced categories, sorted by "
        "unresolved share descending. "
        f"{omitted} row(s) omitted below the cap."
        if omitted
        else f"All {len(shown)} traced categories are shown."
    )
    legend = _legend([
        ("s1", "Resolved, attributed by the recursive walk"),
        ("nt", "Unresolved, not attributed to any country"),
    ])
    return (
        "<h2>Per category</h2>"
        '<p class="note">Each traced household item, resolved against unresolved. '
        "The least explained categories are at the top on purpose.</p>"
        f"{legend}"
        f'<div class="chart">{"".join(parts)}</div>'
        f'<p class="note">{_esc(cap_note)}</p>'
    )


def _tiles(result: BasketResult) -> str:
    def tile(value: float, label: str, grade: str) -> str:
        return (
            '<div class="tile">'
            f'<div class="big">{_pct(value)}</div>'
            f'<div class="lab">{_esc(label)}</div>'
            f'<span class="chip">{_esc(grade)}</span>'
            "</div>"
        )

    domestic_label = (
        "made at home, measured by import penetration"
        if result.domestic_supply > 0.0
        else "domestic supply (penetration disabled)"
    )
    rdv = result.returned_domestic_value_added
    reconcile_note = ""
    if rdv > 5e-4:
        reconcile_note = (
            '<p class="note">Exact goods-spending decomposition: '
            f"{_pct(result.domestic_supply)} direct domestic production + "
            f"{_pct(rdv)} returned domestic value added via imports "
            f"(total {_esc(result.market)} {_pct(result.domestic_total)}) + "
            f"{_pct(result.foreign_share_of_goods)} foreign value added + "
            f"{_pct(result.unresolved)} unresolved = 100.0%.</p>"
        )
    return (
        '<div class="tiles">'
        + tile(
            result.foreign_share_of_goods,
            "of household goods spending is foreign value added",
            "derived",
        )
        + tile(
            result.foreign_share_of_budget,
            "of the total household budget",
            "derived",
        )
        + tile(result.domestic_supply, domestic_label, "derived")
        + tile(result.unresolved, "unresolved, not attributed to any country", "unknown")
        + "</div>"
        + reconcile_note
    )


def _evidence_legend() -> str:
    return (
        "<h2>Evidence grades</h2>"
        '<dl class="grades">'
        "<dt>Measured</dt><dd>The Comtrade partner shares behind every country bar. "
        "Read from official statistics, cached and dated.</dd>"
        "<dt>Derived</dt><dd>The basket weights from Consumer Expenditure Survey "
        "means, import penetration ratios from Census shipments and trade, and "
        "the derived headline figures computed from them by stated arithmetic.</dd>"
        "<dt>Estimated</dt><dd>The mapping from each survey item to an HS6 code. "
        "A judgement call, recorded per item with its reasoning, never a measurement.</dd>"
        "<dt>Unknown</dt><dd>The unresolved share, and the unresolved slice of every "
        "category bar. Value the walk could not attribute, kept visible rather than dropped.</dd>"
        "</dl>"
    )


def _limitations(result: BasketResult) -> str:
    if result.domestic_supply > 0.0:
        penetration_note = (
            "<li><strong>Agriculture and mining lack an import penetration measure.</strong> "
            "The Census Annual Integrated Economic Survey frame excludes agriculture "
            "(NAICS 11) and mining (NAICS 21), so "
            f"{_pct(result.unmeasured_weight)} of goods weight (fresh produce, nuts "
            "and eggs) keeps the upper-bound assumption of being entirely imported, "
            "nudging the foreign share slightly high.</li>"
        )
    else:
        penetration_note = (
            "<li><strong>No import penetration layer applied in this run.</strong> "
            "The first hop distributes each good entirely across the countries the "
            "United States imports it from, with no share left for domestic "
            "production, so the foreign shares are upper bounds and the domestic "
            "share is far too low.</li>"
        )
    return (
        "<h2>Limitations</h2>"
        '<ul class="limits">'
        f"{penetration_note}"
        "<li>Services are excluded. Only goods are traced; rent, health care, "
        "education and other services have no bill of materials.</li>"
        "<li>The HS6 mapping is estimated. Which trade code represents a survey "
        "item is an engineering judgement, graded accordingly.</li>"
        "<li>Comtrade reports the country of shipment, not origin. Transshipment "
        "through entrepots attributes value to intermediaries; recursion mitigates "
        "this but does not eliminate it.</li>"
        "<li>TiVA is an industry average. The domestic and foreign split of each "
        "industry's output is not firm-specific and predates the trade year.</li>"
        "</ul>"
    )


def _table_view(result: BasketResult, one_hop_shares: dict[str, float]) -> str:
    ranked = _sorted_origins(result.origins)[:12]
    body = []
    for i, (iso, rec) in enumerate(ranked, 1):
        hop = one_hop_shares.get(iso)
        hop_s = _pct(hop) if hop is not None else "-"
        diff = f"{(rec - hop) * 100:+.1f} pp" if hop is not None else "-"
        body.append(
            "<tr>"
            f"<td>{i}</td>"
            f"<td>{_esc(iso)}</td>"
            f'<td class="num">{_pct(rec)}</td>'
            f'<td class="num">{hop_s}</td>'
            f'<td class="num">{diff}</td>'
            "</tr>"
        )
    body.append(
        "<tr>"
        "<td></td><td>unresolved</td>"
        f'<td class="num">{_pct(result.unresolved)}</td>'
        '<td class="num">-</td><td class="num">-</td>'
        "</tr>"
    )
    return (
        "<h2>Table view</h2>"
        '<p class="note">The lead chart as plain data. Identity never depends '
        "on colour alone.</p>"
        "<table>"
        "<thead><tr>"
        "<th>rank</th><th>country</th>"
        '<th class="num">recursive</th>'
        '<th class="num">one-hop</th>'
        '<th class="num">difference</th>'
        "</tr></thead>"
        f"<tbody>{''.join(body)}</tbody>"
        "</table>"
    )


def render_html(
    result: BasketResult,
    one_hop_shares: dict[str, float],
    item_labels: dict[str, str] | None = None,
) -> str:
    """Render a complete standalone HTML document for a basket result.

    Pure function: no network, no file reads. All CSS and charts are inline.
    Set `item_labels` (item_code to human label) to name the per-category rows;
    item codes are used when a label is missing.
    """
    head = (
        "<h1>Where the average American household's goods come from</h1>"
        f'<p class="meta">Market {_esc(result.market)}, '
        f"Consumer Expenditure Survey year {result.year}</p>"
        '<p class="standfirst">This report traces an average American household\'s '
        "goods spending back to where the value was created, weighted by the "
        "Consumer Expenditure Survey. Each good is followed recursively through "
        "its bill of materials and the trade record until the value lands in a "
        "country. Alongside it runs a one-hop view that stops where customs "
        "stops: the country each good was shipped from. The two answers differ, "
        "and the difference is the story.</p>"
    )
    sections = [
        head,
        _tiles(result),
        _lead_chart(result, one_hop_shares),
        _concentration_section(result),
        _ranking_chart(result),
        _per_category(result, item_labels),
        _evidence_legend(),
        _limitations(result),
        _table_view(result, one_hop_shares),
        (
            "<footer>Built offline in one file. Country attribution from UN Comtrade; "
            "weights from the BLS Consumer Expenditure Survey. See the evidence grades "
            "above before quoting any figure.</footer>"
        ),
    ]
    return (
        "<!doctype html>\n"
        '<html lang="en">\n<head>\n<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
        "<title>Household goods: where the value comes from</title>\n"
        f"<style>{_CSS}</style>\n"
        "</head>\n<body>\n<main>\n"
        + "\n".join(s for s in sections if s)
        + "\n</main>\n</body>\n</html>\n"
    )
