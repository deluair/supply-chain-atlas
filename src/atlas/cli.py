"""Command line interface."""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Annotated

import typer
from rich.console import Console
from rich.table import Table
from rich.tree import Tree

from .evidence import MARK, Grade
from .metrics import chokepoint_ranking, concentration_metrics, entrepot_comparison
from .provenance import ProvenanceTracer, TraceNode, TraceResult
from .recipe import index_by_hs6, load_all
from .reference import bec_end_use, country_name
from .sources import ComtradeProvider

app = typer.Typer(add_completion=False, help=__doc__)
console = Console()

REPO = Path(__file__).resolve().parents[2]
RECIPE_DIR = REPO / "data" / "recipes"
BASKET_DIR = REPO / "data" / "basket"

#: Published BLS Consumer Expenditure Survey annual mean total expenditures
#: per consumer unit (series CXUTOTALEXPLB1101M), keyed by survey year.
TOTALEXP_BY_YEAR: dict[int, float] = {
    2024: 78535.0,
}


def _render(node: TraceNode, tree: Tree, min_weight: float) -> None:
    for child in node.children:
        if child.weight < min_weight:
            continue
        mark = MARK[child.grade]
        if child.kind == "component":
            head = f"[cyan]{child.name}[/] {mark} [dim]{child.weight:.2%}[/]"
        elif child.kind == "unresolved":
            head = f"[yellow]unresolved[/] {mark} [dim]{child.weight:.2%} | {child.basis}[/]"
        elif child.kind == "tail":
            head = f"[dim]{child.basis} {mark} {child.weight:.2%}[/]"
        else:
            head = (
                f"[bold green]{child.iso3}[/] [dim]{country_name_safe(child.iso3)}[/] "
                f"{mark} [bold]{child.weight:.2%}[/]"
            )
        branch = tree.add(head)
        if child.basis and child.kind == "origin":
            branch.add(f"[dim italic]{child.basis}[/]")
        _render(child, branch, min_weight)


def _fmt_neff_upper(val: float) -> str:
    return f"{val:.2f}" if math.isfinite(val) else "unbounded"


def country_name_safe(iso3: str) -> str:
    from .reference import iso3_to_m49

    m = iso3_to_m49().get(iso3.strip().upper())
    return country_name(m) if m else iso3


def _summary(res: TraceResult, top: int) -> Table:
    t = Table(title=f"{res.product} (HS {res.hs6}) | value origin, market {res.market}, {res.year}")
    t.add_column("rank", justify="right", style="dim")
    t.add_column("country")
    t.add_column("name", style="dim")
    t.add_column("share of value", justify="right")
    for i, (iso, w) in enumerate(res.top(top), 1):
        t.add_row(str(i), f"[bold]{iso}[/]", country_name_safe(iso), f"{w:.2%}")
    t.add_section()
    t.add_row("", "[dim]resolved[/]", "", f"[green]{res.resolved:.2%}[/]")
    t.add_row("", "[dim]unresolved[/]", "", f"[yellow]{res.unresolved:.2%}[/]")
    return t


@app.command("list")
def list_recipes() -> None:
    """List available product recipes."""
    rs = load_all(RECIPE_DIR)
    t = Table(title="Recipes")
    t.add_column("slug")
    t.add_column("HS6")
    t.add_column("product")
    t.add_column("components", justify="right")
    for slug, r in sorted(rs.items()):
        t.add_row(slug, r.hs6, r.name, str(len(r.components)))
    console.print(t)


@app.command()
def trace(
    slug: Annotated[str, typer.Argument(help="Recipe slug, see `atlas list`")],
    market: Annotated[str, typer.Option(help="ISO3 of the consuming market")] = "USA",
    year: Annotated[int, typer.Option(help="Trade reference year")] = 2023,
    depth: Annotated[int, typer.Option(help="Maximum recursion depth")] = 3,
    top: Annotated[int, typer.Option(help="Rows in the origin table")] = 15,
    show_tree: Annotated[bool, typer.Option("--tree/--no-tree")] = True,
    min_display: Annotated[
        float, typer.Option(help="Hide tree branches below this weight")
    ] = 0.005,
    json_out: Annotated[
        Path | None, typer.Option("--json", help="Write the full result to JSON")
    ] = None,
) -> None:
    """Trace a product's value back to origin countries."""
    market_iso = market.strip().upper()
    if not (len(market_iso) == 3 and market_iso.isalpha() and market_iso.isascii()):
        console.print(f"[red]market must be a 3-letter ISO3 code, got {market!r}[/]")
        raise typer.Exit(1)
    if depth < 0:
        console.print(f"[red]depth must be >= 0, got {depth}[/]")
        raise typer.Exit(1)
    if top < 1:
        console.print(f"[red]top must be >= 1, got {top}[/]")
        raise typer.Exit(1)
    if not (math.isfinite(min_display) and min_display >= 0.0):
        console.print(f"[red]min_display must be finite and >= 0, got {min_display}[/]")
        raise typer.Exit(1)

    rs = load_all(RECIPE_DIR)
    if slug not in rs:
        console.print(f"[red]unknown recipe {slug!r}[/]. Try: {', '.join(sorted(rs))}")
        raise typer.Exit(1)

    tracer = ProvenanceTracer(
        ComtradeProvider(), index_by_hs6(rs), year=year, max_depth=depth
    )
    with console.status(f"tracing {slug} (Comtrade lookups are cached on disk)…"):
        res = tracer.trace(rs[slug], market=market_iso)
    res.check_conservation()
    prof = concentration_metrics(res.origins, res.unresolved)
    chokepoints = chokepoint_ranking(res, top=5)

    if show_tree:
        root = Tree(
            f"[bold]{res.product}[/] HS {res.hs6} | bought in {res.market}, {res.year}"
        )
        _render(res.root, root, min_display)
        console.print(root)
        console.print()

    console.print(_summary(res, top))
    console.print(
        f"[dim]HHI (10k): [{prof.hhi_lower_10k:.0f}, {prof.hhi_upper_10k:.0f}] "
        f"({prof.tier.replace('_', ' ')})  |  "
        f"N_eff: [{prof.effective_suppliers_lower:.2f}, "
        f"{_fmt_neff_upper(prof.effective_suppliers_upper)}]  |  "
        f"CR3: [{prof.cr3_lower:.1%}, {prof.cr3_upper:.1%}][/]"
    )
    if chokepoints:
        top_cp = ", ".join(
            f"{c.iso3} {c.chokepoint_share:.1%} ({c.transit_leverage:.2f}x VA)"
            for c in chokepoints[:3]
        )
        console.print(f"[dim]Top transit chokepoints: {top_cp}[/]")
    console.print(
        f"[dim]{MARK[Grade.MEASURED]} measured  {MARK[Grade.DERIVED]} derived  "
        f"{MARK[Grade.ESTIMATED]} estimated  {MARK[Grade.UNKNOWN]} unknown   |   "
        f"{res.api_calls} trade lookups[/]"
    )
    for w in res.warnings:
        console.print(f"[yellow]warning:[/] {w}")

    if json_out:
        json_out.parent.mkdir(parents=True, exist_ok=True)
        json_out.write_text(
            json.dumps(
                {
                    "product": res.product,
                    "hs6": res.hs6,
                    "market": res.market,
                    "year": res.year,
                    "origins": res.origins,
                    "resolved": res.resolved,
                    "unresolved": res.unresolved,
                    "concentration": {
                        "hhi_lower_10k": round(prof.hhi_lower_10k, 2),
                        "hhi_upper_10k": round(prof.hhi_upper_10k, 2),
                        "hhi_conditional_10k": round(prof.hhi_conditional_10k, 2),
                        "effective_suppliers_lower": round(prof.effective_suppliers_lower, 4),
                        "effective_suppliers_upper": (
                            round(prof.effective_suppliers_upper, 4)
                            if math.isfinite(prof.effective_suppliers_upper)
                            else None
                        ),
                        "cr1_lower": round(prof.cr1_lower, 6),
                        "cr1_upper": round(prof.cr1_upper, 6),
                        "cr3_lower": round(prof.cr3_lower, 6),
                        "cr3_upper": round(prof.cr3_upper, 6),
                        "tier": prof.tier,
                    },
                    "warnings": res.warnings,
                },
                indent=2,
                sort_keys=True,
                allow_nan=False,
            ),
            encoding="utf-8",
        )
        console.print(f"[dim]wrote {json_out}[/]")


@app.command()
def validate() -> None:
    """Check every recipe: share sums, HS codes, and BEC end-use plausibility.

    A component should classify as an intermediate good under the UN Broad
    Economic Categories. One that classifies as final consumption is not
    necessarily wrong, but it is worth a human look. Exits non-zero when any
    recipe fails share reconciliation or self-reference/duplicate checks.
    """
    rs = load_all(RECIPE_DIR)
    bec = bec_end_use()
    hard_errors = 0
    bec_flags = 0

    t = Table(title="Recipe validation")
    t.add_column("recipe")
    t.add_column("component")
    t.add_column("HS6")
    t.add_column("BEC end use")
    t.add_column("verdict")

    for slug, r in sorted(rs.items()):
        for w in r.consistency_warnings():
            console.print(f"[red]{w}[/]")
            hard_errors += 1
        for c in r.components:
            eu = bec.get(c.hs6)
            if eu is None:
                verdict, style = "no BEC entry (post-HS96 code)", "dim"
            elif eu in ("intermediate", "mixed"):
                verdict, style = "plausible", "green"
            else:
                verdict, style = f"check: classified {eu}", "yellow"
                bec_flags += 1
            t.add_row(slug, c.name[:34], c.hs6, eu or "-", f"[{style}]{verdict}[/]")

    console.print(t)
    if hard_errors:
        console.print(f"[red]{hard_errors} hard recipe consistency error(s)[/]")
        raise typer.Exit(1)
    if bec_flags:
        console.print(f"[yellow]{bec_flags} BEC item(s) need a human look[/]")
    else:
        console.print("[green]all recipes reconcile and all components look intermediate[/]")


@app.command()
def risk(
    path: Annotated[
        Path,
        typer.Argument(
            help="Path to a trace JSON (docs/trace-*.json) or basket export JSON"
        ),
    ],
    exclude_market: Annotated[
        bool,
        typer.Option(
            "--exclude-market/--include-market",
            help="For basket exports, compute concentration over foreign suppliers only.",
        ),
    ] = True,
) -> None:
    """Offline supply-chain concentration and entrepot diagnostics for saved JSON outputs."""
    if not path.is_file():
        console.print(f"[red]file not found: {path}[/]")
        raise typer.Exit(1)

    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        console.print(f"[red]could not parse JSON in {path}: {exc}[/]")
        raise typer.Exit(1) from exc

    if not isinstance(payload, dict):
        console.print(f"[red]expected a JSON object in {path}, got {type(payload).__name__}[/]")
        raise typer.Exit(1)

    if "countries" in payload and "headline" in payload:
        # TradeWeave household basket export format.
        try:
            meta = payload.get("meta") if isinstance(payload.get("meta"), dict) else {}
            market = str(meta.get("market", "USA")).strip().upper()
            countries = payload["countries"]
            h = payload["headline"]
            if not isinstance(countries, list) or not isinstance(h, dict):
                raise TypeError("countries must be a list and headline must be an object")
            rec: dict[str, float] = {}
            hop: dict[str, float] = {}
            for c in countries:
                if not isinstance(c, dict):
                    raise TypeError("each country entry must be an object")
                iso = str(c["iso3"]).strip().upper()
                rec[iso] = rec.get(iso, 0.0) + float(c["recursive_share"])
                hop[iso] = hop.get(iso, 0.0) + float(c["one_hop_share"])
            u = float(h["unresolved"])
            dom_total = rec.get(market, 0.0)
            dom_supply = float(h["domestic_supply"])
            foreign_goods = float(h["foreign_share_of_goods"])
            if not (
                math.isfinite(dom_supply)
                and math.isfinite(foreign_goods)
                and dom_supply >= 0.0
                and foreign_goods >= 0.0
            ):
                raise ValueError("headline shares must be finite and non-negative")
            rdv = max(0.0, dom_total - dom_supply)

            prof = concentration_metrics(
                rec, u, exclude_iso3=market if exclude_market else None
            )
            entrepot = entrepot_comparison(rec, hop, market=market)
        except (AttributeError, KeyError, TypeError, ValueError) as exc:
            console.print(f"[red]invalid basket JSON in {path}: {exc}[/]")
            raise typer.Exit(1) from exc

        t = Table(
            title=(
                f"Basket supply-chain risk ({market}, CE {meta.get('ce_year')}, "
                f"Comtrade {meta.get('trade_year')})"
            ),
            show_header=False,
        )
        t.add_column("metric")
        t.add_column("value", justify="right")
        t.add_row("Direct domestic production", f"{dom_supply:.2%}")
        t.add_row("Returned domestic value added (RDV)", f"{rdv:.2%}")
        t.add_row("Foreign value added (goods)", f"{foreign_goods:.2%}")
        t.add_row("Unresolved", f"{u:.2%}")
        t.add_section()
        scope = "Foreign" if exclude_market else "Total"
        t.add_row(
            f"{scope} HHI (10,000 scale)",
            f"[{prof.hhi_lower_10k:.0f}, {prof.hhi_upper_10k:.0f}] "
            f"(cond {prof.hhi_conditional_10k:.0f})",
        )
        t.add_row(
            f"{scope} effective suppliers (1/HHI)",
            f"[{prof.effective_suppliers_lower:.2f}, "
            f"{_fmt_neff_upper(prof.effective_suppliers_upper)}]",
        )
        t.add_row(f"{scope} CR1", f"[{prof.cr1_lower:.1%}, {prof.cr1_upper:.1%}]")
        t.add_row(f"{scope} CR3", f"[{prof.cr3_lower:.1%}, {prof.cr3_upper:.1%}]")
        t.add_row("DOJ/FTC 2023 tier", prof.tier.replace("_", " "))
        t.add_section()
        t.add_row(
            "Entrepot L1 / TV reallocation",
            f"{entrepot.l1_distance * 100:.2f} pp / {entrepot.total_variation * 100:.2f} pp",
        )
        console.print(t)
        return

    if "origins" in payload and "unresolved" in payload:
        try:
            origins = payload["origins"]
            if not isinstance(origins, dict):
                raise TypeError("origins must be an object mapping ISO3 codes to shares")
            prof = concentration_metrics(origins, float(payload["unresolved"]))
        except (KeyError, TypeError, ValueError) as exc:
            console.print(f"[red]invalid trace JSON in {path}: {exc}[/]")
            raise typer.Exit(1) from exc
        t = Table(
            title=(
                f"Product supply-chain risk: {payload.get('product', path.name)} "
                f"(HS {payload.get('hs6', '?')}, {payload.get('year', '?')})"
            ),
            show_header=False,
        )
        t.add_column("metric")
        t.add_column("value", justify="right")
        t.add_row(
            "Resolved / Unresolved",
            f"{prof.resolved_share:.2%} / {prof.unresolved_share:.2%}",
        )
        t.add_row(
            "HHI (10,000 scale)",
            f"[{prof.hhi_lower_10k:.0f}, {prof.hhi_upper_10k:.0f}] "
            f"(cond {prof.hhi_conditional_10k:.0f})",
        )
        t.add_row(
            "Effective suppliers (1/HHI)",
            f"[{prof.effective_suppliers_lower:.2f}, "
            f"{_fmt_neff_upper(prof.effective_suppliers_upper)}]",
        )
        t.add_row("Shannon effective suppliers", f"{prof.effective_suppliers_shannon:.2f}")
        t.add_row("CR1", f"[{prof.cr1_lower:.1%}, {prof.cr1_upper:.1%}]")
        t.add_row("CR3", f"[{prof.cr3_lower:.1%}, {prof.cr3_upper:.1%}]")
        t.add_row("CR5", f"[{prof.cr5_lower:.1%}, {prof.cr5_upper:.1%}]")
        t.add_row("DOJ/FTC 2023 tier", prof.tier.replace("_", " "))
        console.print(t)
        return

    console.print(f"[red]unrecognized JSON schema in {path}[/]")
    raise typer.Exit(1)


@app.command()
def propose(
    product: Annotated[
        str, typer.Argument(help='Product to draft, e.g. "a stainless steel kitchen knife"')
    ],
    out: Annotated[Path | None, typer.Option(help="Where to write the draft YAML")] = None,
    model: Annotated[str | None, typer.Option(help="OpenRouter model slug")] = None,
) -> None:
    """Draft a bill of materials with the language model, then audit it.

    The draft is written for review, not used. Nothing it produces is a
    measured quantity; read the notes before moving the file into
    data/recipes/.
    """
    from .llm import propose_recipe

    dest = out or (REPO / "data" / "recipes" / "_draft.yaml")
    with console.status(f"asking the model about {product!r}…"):
        recipe, notes = propose_recipe(product, dest, model=model)

    t = Table(title=f"Proposed: {recipe['name']} (HS {recipe['hs6']}) | ESTIMATED, unreviewed")
    t.add_column("HS6")
    t.add_column("component")
    t.add_column("share", justify="right")
    for c in recipe["components"]:
        t.add_row(c["hs6"], c["name"][:40], f"{c['value_share']:.0%}")
    t.add_section()
    t.add_row("", "[dim]assembly / unlisted[/]", f"{recipe['assembly_value_share']:.0%}")
    console.print(t)

    if notes:
        console.print("[yellow]audit notes | resolve before trusting this draft:[/]")
        for n in notes:
            console.print(f"  [yellow]•[/] {n}")
    else:
        console.print("[green]audit clean: codes resolve and all components look intermediate[/]")
    console.print(f"[dim]draft written to {dest}[/]")
    console.print(
        "[dim]Country attribution is unaffected by this step: it comes from Comtrade.[/]"
    )


@app.command()
def agent(
    task: Annotated[str, typer.Argument(help="What ox-alpha should do in this repo")],
    steps: Annotated[int, typer.Option(help="Step budget")] = 40,
    model: Annotated[str | None, typer.Option(help="OpenRouter model slug")] = None,
) -> None:
    """Hand the repository to the model and let it work.

    The model gets read, write and shell tools scoped to this repository. It
    decides what to do; this command only relays and prints the transcript.
    """
    from .llm import run_agent

    console.print(f"[bold]task:[/] {task}")
    console.print("[dim]tools: run, read_file, write_file, done[/]\n")

    n = 0

    def show(step) -> None:
        nonlocal n
        n += 1
        if step.tool == "done":
            return
        detail = step.args.get("cmd") or step.args.get("path") or ""
        flag = "[green]ok[/]" if step.ok else "[red]fail[/]"
        console.print(f"[dim]{n:>3}[/] {flag} [cyan]{step.tool}[/] {detail}")
        for line in (step.result or "").strip().splitlines()[:4]:
            console.print(f"      [dim]{line[:150]}[/]")

    run = run_agent(task, max_steps=steps, model=model, on_step=show)

    console.print(f"\n[bold]stopped:[/] {run.stopped_reason}")
    if run.summary:
        console.print(f"[bold]summary:[/] {run.summary}")
    failed = [s for s in run.steps if not s.ok]
    console.print(f"[dim]{len(run.steps)} tool calls, {len(failed)} failed[/]")


@app.command()
def basket(
    html: Annotated[Path | None, typer.Option(help="Write a standalone HTML report here")] = None,
    year: Annotated[int, typer.Option(help="Consumer Expenditure Survey year")] = 2024,
    depth: Annotated[int, typer.Option(help="Maximum recursion depth")] = 2,
    partners: Annotated[int, typer.Option(help="Maximum partners expanded per hop")] = 5,
    trade_year: Annotated[int, typer.Option(help="Comtrade trade year")] = 2023,
    penetration: Annotated[
        bool,
        typer.Option(
            "--penetration/--no-penetration",
            help="Split each good by measured import penetration. Without it every "
            "good is assumed entirely imported and the figures are upper bounds.",
        ),
    ] = True,
) -> None:
    """Average American household dependency on foreign value added."""
    if depth < 0:
        console.print(f"[red]depth must be >= 0, got {depth}[/]")
        raise typer.Exit(1)
    if partners < 1:
        console.print(f"[red]partners must be >= 1, got {partners}[/]")
        raise typer.Exit(1)

    from .basket import aggregate, load_basket, one_hop
    from .penetration import PenetrationTable
    from .report import render_html
    from .sources.census import CensusProvider

    basket_path = BASKET_DIR / f"us_household_{year}.yaml"
    leaves_path = BASKET_DIR / f"leaves_{year}.json"
    if not basket_path.exists() or not leaves_path.exists():
        console.print(f"[red]no basket data for CE year {year}[/] in {BASKET_DIR}")
        raise typer.Exit(1)

    bk = load_basket(basket_path)
    means = {
        row["item_code"]: float(row["dollars"])
        for row in json.loads(leaves_path.read_text(encoding="utf-8"))
    }
    if "TOTALEXP" not in means:
        if year not in TOTALEXP_BY_YEAR:
            console.print(
                f"[red]no TOTALEXP baseline configured for CE year {year}[/]"
            )
            raise typer.Exit(1)
        means["TOTALEXP"] = TOTALEXP_BY_YEAR[year]

    recipes = index_by_hs6(load_all(RECIPE_DIR))
    provider = ComtradeProvider()
    # The CE vintage and the trade vintage are different things. `year` is the
    # Consumer Expenditure Survey year the weights come from; `trade_year` is
    # the Comtrade year the shares come from. Conflating them asks Comtrade for
    # a year it has barely reported and misses every cached lookup.
    tracer = ProvenanceTracer(
        provider, recipes, year=trade_year, max_depth=depth, max_partners=partners
    )

    table = None
    if penetration:
        table = PenetrationTable(CensusProvider(), trade_year)

    with console.status("tracing the basket (lookups are cached on disk)…"):
        result = aggregate(bk, means, tracer, recipes, penetration=table)
        result.check_conservation()
        shipped_from = one_hop(bk, means, provider, trade_year, penetration=table)

    t = Table(
        title=(
            f"US household goods basket, CE {year} weights, "
            f"Comtrade {trade_year} | share of goods value"
        )
    )
    t.add_column("rank", justify="right", style="dim")
    t.add_column("country")
    t.add_column("name", style="dim")
    t.add_column("recursive", justify="right")
    t.add_column("one-hop", justify="right")
    for i, (iso, w) in enumerate(
        sorted(result.origins.items(), key=lambda kv: (-kv[1], kv[0]))[:15], 1
    ):
        hop = shipped_from.get(iso)
        hop_s = f"{hop:.2%}" if hop is not None else "-"
        t.add_row(
            str(i),
            f"[bold]{iso}[/]",
            country_name_safe(iso),
            f"[bold]{w:.2%}[/]",
            hop_s,
        )
    t.add_section()
    t.add_row("", "[dim]unresolved[/]", "", f"[yellow]{result.unresolved:.2%}[/]", "")
    console.print(t)

    prof = concentration_metrics(result.origins, result.unresolved, exclude_iso3=result.market)
    head = Table(title="Headline figures", show_header=False)
    head.add_column("figure")
    head.add_column("value", justify="right")
    tag = "" if penetration else ", UPPER BOUND"
    head.add_row(
        f"[dim]foreign share of goods spending{tag}[/]",
        f"[bold]{result.foreign_share_of_goods:.2%}[/]",
    )
    head.add_row(
        f"[dim]foreign share of total budget{tag}[/]",
        f"[bold]{result.foreign_share_of_budget:.2%}[/]",
    )
    if penetration:
        head.add_row(
            "[dim]domestic supply, measured by import penetration[/]",
            f"[bold]{result.domestic_supply:.2%}[/]",
        )
        head.add_row(
            "[dim]returned domestic value added via imports (RDV)[/]",
            f"[bold]{result.returned_domestic_value_added:.2%}[/]",
        )
        head.add_row(
            "[dim]weight with no penetration measure (agriculture)[/]",
            f"[yellow]{result.unmeasured_weight:.2%}[/]",
        )
    head.add_row(
        "[dim]unresolved, not attributed to any country[/]",
        f"[yellow]{result.unresolved:.2%}[/]",
    )
    head.add_row(
        "[dim]foreign HHI (10k scale) / N_eff[/]",
        f"[{prof.hhi_lower_10k:.0f}, {prof.hhi_upper_10k:.0f}] / "
        f"[{prof.effective_suppliers_lower:.2f}, "
        f"{_fmt_neff_upper(prof.effective_suppliers_upper)}]",
    )
    console.print(head)
    console.print(
        f"[dim]{MARK[Grade.MEASURED]} measured  {MARK[Grade.DERIVED]} derived  "
        f"{MARK[Grade.ESTIMATED]} estimated  {MARK[Grade.UNKNOWN]} unknown   |   "
        "HS6 mappings are ESTIMATED; country attribution is Comtrade[/]"
    )
    if penetration:
        console.print(
            f"[dim]Each good is split by measured import penetration (Census AIES "
            f"shipments with Census trade, {trade_year}) before tracing. "
            f"{result.unmeasured_weight:.1%} of goods weight sits in industries the "
            f"Census frame does not cover, mostly agriculture, and keeps the "
            f"upper-bound treatment.[/]"
        )
    else:
        console.print(
            "[yellow]Upper bound.[/] Penetration is disabled, so every good is "
            "treated as entirely imported and the foreign share is a ceiling."
        )

    if html:
        labels = {i.item_code: i.label for i in bk.items}
        html.parent.mkdir(parents=True, exist_ok=True)
        html.write_text(
            render_html(result, shipped_from, item_labels=labels),
            encoding="utf-8",
        )
        console.print(f"[dim]wrote {html}[/]")


if __name__ == "__main__":
    app()
