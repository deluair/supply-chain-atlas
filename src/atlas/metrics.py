"""Quantitative supply-chain concentration, chokepoint, and Leontief metrics.

Pure, zero-dependency economic analytics built directly on `TraceResult`,
`BasketResult`, and `TradeSharesProvider`:

1. **Distribution-free sharp concentration bounds (`concentration_metrics`)**:
   Computes the Herfindahl-Hirschman Index (HHI), effective number of suppliers
   (inverse HHI / Hill order 2 and Shannon exponential / Hill order 1), and
   top-k concentration ratios (CR1, CR3, CR5) WITHOUT dropping or silently
   renormalising `unresolved` weight `u`. By convexity of x -> x^2 over the
   simplex {p >= s, sum(p) = 1}:

       HHI_lower = sum(s_c^2)                        (u infinitely fragmented)
       HHI_upper = sum(s_c^2) + 2*u*s_max + u^2      (all u on largest origin)

   Conditional (resolved-only) HHI is a feasible point of the simplex and
   always satisfies HHI_lower <= HHI_conditional <= HHI_upper. Threshold tiers
   follow the 2023 DOJ/FTC Merger Guidelines (1,000 / 1,800 on the 10,000-point
   scale), reporting `"ambiguous"` whenever unresolved weight straddles a
   threshold.

2. **Chokepoint transit exposure (`chokepoint_exposure`, `chokepoint_ranking`)**:
   Separates value-added origin from transit/processing bottleneck exposure.
   Walks the `TraceNode` tree top-down and stops at the highest occurrence of
   a target country on each branch so nested visits are never double-counted.
   Satisfies 0 <= origins[c] <= chokepoint_exposure(c) <= 1.0 for every c.

3. **Entrepot reallocation summary (`entrepot_comparison`)**:
   Quantifies hidden upstream exposure vs. customs country-of-shipment
   overstatement (per-country gaps, L1 and total-variation distance).

4. **Exact infinite-depth Leontief equilibrium (`leontief_equilibrium`)**:
   Solves the exact linear value-added system (I - A) X = B over the reachable
   (good, buyer) state space via Gaussian elimination with partial pivoting,
   serving as an analytical benchmark proving monotone convergence of the
   finite-depth walk in `provenance.py`.
"""

from __future__ import annotations

import math
from collections import deque
from collections.abc import Mapping
from dataclasses import dataclass

from .absorption import TivaAbsorption
from .provenance import TraceNode, TraceResult
from .recipe import Recipe
from .sources.base import TradeSharesProvider

#: DOJ/FTC 2023 Merger Guidelines concentration thresholds (10,000-point scale).
HHI_MODERATE_THRESHOLD = 1000.0
HHI_HIGH_THRESHOLD = 1800.0


@dataclass(frozen=True)
class ConcentrationProfile:
    """Supply-chain concentration profile with exact unresolved-weight bounds."""

    resolved_share: float
    unresolved_share: float
    n_origins: int
    hhi_lower: float
    hhi_upper: float
    hhi_conditional: float
    effective_suppliers_lower: float
    effective_suppliers_upper: float
    effective_suppliers_conditional: float
    shannon_entropy: float
    effective_suppliers_shannon: float
    cr1_lower: float
    cr1_upper: float
    cr3_lower: float
    cr3_upper: float
    cr5_lower: float
    cr5_upper: float
    tier: str
    """unconcentrated | moderately_concentrated | highly_concentrated | ambiguous | no_exposure"""

    @property
    def hhi_lower_10k(self) -> float:
        return self.hhi_lower * 10_000.0

    @property
    def hhi_upper_10k(self) -> float:
        return self.hhi_upper * 10_000.0

    @property
    def hhi_conditional_10k(self) -> float:
        return self.hhi_conditional * 10_000.0


def _tier_10k(hhi_10k: float) -> str:
    if hhi_10k > HHI_HIGH_THRESHOLD:
        return "highly_concentrated"
    if hhi_10k >= HHI_MODERATE_THRESHOLD:
        return "moderately_concentrated"
    return "unconcentrated"


def concentration_metrics(
    origins: Mapping[str, float],
    unresolved: float = 0.0,
    *,
    exclude_iso3: str | None = None,
    tol: float = 1e-3,
) -> ConcentrationProfile:
    """Compute exact sharp concentration bounds on a conserved share vector.

    When `exclude_iso3` is set (for example `"USA"` on a US household basket),
    concentration is computed over the foreign-plus-unresolved supply portfolio,
    rescaling each foreign share and `unresolved` by `(sum(foreign) + unresolved)`.
    """
    if not (math.isfinite(unresolved) and unresolved >= -1e-9):
        raise ValueError(f"unresolved must be finite and >= 0, got {unresolved!r}")
    u_raw = max(0.0, float(unresolved))

    cleaned: dict[str, float] = {}
    for iso, w in origins.items():
        wf = float(w)
        if not (math.isfinite(wf) and wf >= -1e-9):
            raise ValueError(f"origin share for {iso!r} must be finite and >= 0, got {w!r}")
        key = iso.strip().upper()
        cleaned[key] = cleaned.get(key, 0.0) + max(0.0, wf)

    if exclude_iso3 is not None:
        excluded = exclude_iso3.strip().upper()
        cleaned.pop(excluded, None)
        denom = sum(cleaned.values()) + u_raw
        if denom <= 0.0:
            return ConcentrationProfile(
                resolved_share=0.0,
                unresolved_share=0.0,
                n_origins=0,
                hhi_lower=0.0,
                hhi_upper=0.0,
                hhi_conditional=0.0,
                effective_suppliers_lower=0.0,
                effective_suppliers_upper=0.0,
                effective_suppliers_conditional=0.0,
                shannon_entropy=0.0,
                effective_suppliers_shannon=0.0,
                cr1_lower=0.0,
                cr1_upper=0.0,
                cr3_lower=0.0,
                cr3_upper=0.0,
                cr5_lower=0.0,
                cr5_upper=0.0,
                tier="no_exposure",
            )
        shares = {k: v / denom for k, v in cleaned.items() if v > 0.0}
        u = u_raw / denom
    else:
        total = sum(cleaned.values()) + u_raw
        if abs(total - 1.0) > tol:
            raise ValueError(
                f"origins + unresolved must sum to 1.0 (got {total:.6f}); "
                "pass exclude_iso3 to evaluate a foreign sub-portfolio"
            )
        shares = {k: v for k, v in cleaned.items() if v > 0.0}
        u = u_raw

    vals = sorted(shares.values(), reverse=True)
    resolved = sum(vals)
    s_max = vals[0] if vals else 0.0

    # Exact sharp HHI bounds by convexity over {p >= s, sum(p) = 1}.
    hhi_lower = min(1.0, sum(v * v for v in vals))
    hhi_upper = min(1.0, hhi_lower + 2.0 * u * s_max + u * u)
    hhi_cond = min(1.0, sum((v / resolved) ** 2 for v in vals)) if resolved > 0.0 else 0.0

    neff_lower = (1.0 / hhi_upper) if hhi_upper > 0.0 else 0.0
    neff_upper = (1.0 / hhi_lower) if hhi_lower > 0.0 else float("inf")
    neff_cond = (1.0 / hhi_cond) if hhi_cond > 0.0 else 0.0

    if resolved > 0.0:
        entropy = -sum((v / resolved) * math.log(v / resolved) for v in vals if v > 0.0)
        neff_shannon = math.exp(entropy)
    else:
        entropy = 0.0
        neff_shannon = 0.0

    cr1_lo = sum(vals[:1])
    cr3_lo = sum(vals[:3])
    cr5_lo = sum(vals[:5])

    lo_tier = _tier_10k(hhi_lower * 10_000.0)
    hi_tier = _tier_10k(hhi_upper * 10_000.0)
    tier = lo_tier if lo_tier == hi_tier else "ambiguous"

    return ConcentrationProfile(
        resolved_share=resolved,
        unresolved_share=u,
        n_origins=len(vals),
        hhi_lower=hhi_lower,
        hhi_upper=hhi_upper,
        hhi_conditional=hhi_cond,
        effective_suppliers_lower=neff_lower,
        effective_suppliers_upper=neff_upper,
        effective_suppliers_conditional=neff_cond,
        shannon_entropy=entropy,
        effective_suppliers_shannon=neff_shannon,
        cr1_lower=cr1_lo,
        cr1_upper=min(1.0, cr1_lo + u),
        cr3_lower=cr3_lo,
        cr3_upper=min(1.0, cr3_lo + u),
        cr5_lower=cr5_lo,
        cr5_upper=min(1.0, cr5_lo + u),
        tier=tier,
    )


@dataclass(frozen=True)
class ChokepointRow:
    """Comparison between value-added origin and transit chokepoint exposure."""

    iso3: str
    value_added_share: float
    chokepoint_share: float
    transit_leverage: float
    """chokepoint_share / value_added_share (>= 1.0 when value_added_share > 0)."""


def chokepoint_exposure(root: TraceNode, target_iso3: str) -> float:
    """Share of product value whose supply path passes through `target_iso3`.

    Walks top-down from `root.children` (so the consuming market root itself is
    not trivially counted as 1.0) and stops at the first matching `origin` node
    on each branch to avoid double-counting nested visits. Also accounts for
    unexpanded `tail` leaves carrying `tail_weights`.

    Satisfies the invariant:
        0.0 <= result.origins.get(c, 0.0) <= chokepoint_exposure(result.root, c) <= 1.0
    """
    target = target_iso3.strip().upper()

    def walk(node: TraceNode) -> float:
        if node.kind == "origin" and node.iso3.upper() == target:
            return node.weight
        if node.kind == "tail":
            return node.tail_weights.get(target, 0.0)
        if node.kind == "unresolved":
            return 0.0
        return sum(walk(child) for child in node.children)

    return min(1.0, sum(walk(child) for child in root.children))


def chokepoint_ranking(result: TraceResult, top: int = 15) -> list[ChokepointRow]:
    """Rank countries by chokepoint transit exposure descending."""
    candidates: set[str] = {k.upper() for k in result.origins}

    def collect(node: TraceNode) -> None:
        if node.kind == "origin":
            candidates.add(node.iso3.upper())
        elif node.kind == "tail":
            candidates.update(k.upper() for k in node.tail_weights)
        for child in node.children:
            collect(child)

    for child in result.root.children:
        collect(child)

    rows: list[ChokepointRow] = []
    for iso in candidates:
        va = result.origins.get(iso, 0.0)
        cp = chokepoint_exposure(result.root, iso)
        if cp <= 0.0 and va <= 0.0:
            continue
        leverage = (cp / va) if va > 0.0 else float("inf")
        rows.append(
            ChokepointRow(
                iso3=iso,
                value_added_share=va,
                chokepoint_share=cp,
                transit_leverage=leverage,
            )
        )
    rows.sort(key=lambda r: (-r.chokepoint_share, -r.value_added_share, r.iso3))
    return rows[:top]


@dataclass(frozen=True)
class EntrepotSummary:
    """Reallocation between recursive value-added origins and one-hop shipments."""

    gaps: dict[str, float]
    """iso3 -> (recursive_share - one_hop_share). Positive = hidden upstream."""
    l1_distance: float
    total_variation: float
    total_upstream_hidden: float
    total_entrepot_overstatement: float

    def top_hidden_upstream(self, n: int = 10) -> list[tuple[str, float]]:
        pos = [(iso, g) for iso, g in self.gaps.items() if g > 0.0]
        return sorted(pos, key=lambda kv: (-kv[1], kv[0]))[:n]

    def top_entrepot_overstated(self, n: int = 10) -> list[tuple[str, float]]:
        neg = [(iso, g) for iso, g in self.gaps.items() if g < 0.0]
        return sorted(neg, key=lambda kv: (kv[1], kv[0]))[:n]


def entrepot_comparison(
    recursive: Mapping[str, float],
    one_hop: Mapping[str, float],
    *,
    market: str | None = None,
) -> EntrepotSummary:
    """Compare recursive value-added origins against one-hop shipment shares.

    Pass `market` (e.g., `"USA"`) to exclude the domestic market and compare
    foreign trading partners cleanly.
    """
    exclude = market.strip().upper() if market else None
    rec = {k.strip().upper(): float(v) for k, v in recursive.items()}
    hop = {k.strip().upper(): float(v) for k, v in one_hop.items()}
    countries = sorted((set(rec) | set(hop)) - ({exclude} if exclude else set()))

    gaps = {iso: rec.get(iso, 0.0) - hop.get(iso, 0.0) for iso in countries}
    l1 = sum(abs(g) for g in gaps.values())
    hidden = sum(g for g in gaps.values() if g > 0.0)
    overstated = sum(-g for g in gaps.values() if g < 0.0)
    return EntrepotSummary(
        gaps=gaps,
        l1_distance=l1,
        total_variation=0.5 * l1,
        total_upstream_hidden=hidden,
        total_entrepot_overstatement=overstated,
    )


@dataclass(frozen=True)
class LeontiefResult:
    """Exact infinite-depth value-added equilibrium of the recursive trade graph."""

    hs6: str
    market: str
    year: int
    origins: dict[str, float]
    unresolved: float
    states_count: int
    max_row_sum: float
    """Infinity-norm upper bound on spectral radius rho(A) of the transition matrix."""

    @property
    def resolved(self) -> float:
        return sum(self.origins.values())

    def check_conservation(self, tol: float = 1e-9) -> None:
        total = self.resolved + self.unresolved
        if abs(total - 1.0) > tol:
            raise AssertionError(
                f"Leontief equilibrium not conserved: resolved {self.resolved:.12f} + "
                f"unresolved {self.unresolved:.12f} = {total:.12f}"
            )


def _solve_linear_system(
    matrix: list[list[float]], rhs_cols: list[list[float]]
) -> list[list[float]]:
    """Solve M X = B for multiple RHS columns using partial-pivoting Gaussian elimination."""
    n = len(matrix)
    m = len(rhs_cols)
    aug = [list(matrix[i]) + [rhs_cols[c][i] for c in range(m)] for i in range(n)]

    for col in range(n):
        pivot_row = max(range(col, n), key=lambda r: abs(aug[r][col]))
        pivot_val = aug[pivot_row][col]
        if abs(pivot_val) < 1e-14:
            raise ValueError(
                "singular Leontief matrix (I - A): trade graph contains a closed "
                "zero-value-added cycle"
            )
        if pivot_row != col:
            aug[col], aug[pivot_row] = aug[pivot_row], aug[col]

        inv_pivot = 1.0 / aug[col][col]
        row_c = aug[col]
        for j in range(col, n + m):
            row_c[j] *= inv_pivot

        for r in range(n):
            if r == col:
                continue
            factor = aug[r][col]
            if factor == 0.0:
                continue
            row_r = aug[r]
            for j in range(col, n + m):
                row_r[j] -= factor * row_c[j]

    return [[aug[i][n + c] for i in range(n)] for c in range(m)]


def leontief_equilibrium(
    hs6: str,
    market: str,
    provider: TradeSharesProvider,
    recipes_by_hs6: dict[str, Recipe],
    absorption=None,
    *,
    year: int = 2023,
    max_states: int = 500,
) -> LeontiefResult:
    """Compute the exact infinite-depth Leontief/Ghosh value-added equilibrium.

    Solves (I - A) X = B over all reachable (good, buyer) states without
    depth-cap, min_weight, max_partners, or cycle-guard truncation. Only
    genuine missing-reporter gaps and unresolvable partner aggregates remain in
    `unresolved`.

    Intended for closed/synthetic trade networks and analytical cross-checks
    against `ProvenanceTracer`. Raises ValueError if the reachable state space
    exceeds `max_states` or if (I - A) is singular.
    """
    abs_model = absorption or TivaAbsorption()
    market_iso = market.strip().upper()
    terminal_goods = {
        c.hs6
        for r in recipes_by_hs6.values()
        for c in r.components
        if c.terminal
    }

    start_state = (hs6.strip(), market_iso)
    state_index: dict[tuple[str, str], int] = {start_state: 0}
    states: list[tuple[str, str]] = [start_state]
    queue: deque[tuple[str, str]] = deque([start_state])

    transitions: list[dict[int, float]] = []
    direct_origins: list[dict[str, float]] = []
    direct_unresolved: list[float] = []
    all_countries: set[str] = set()

    while queue:
        g, buyer = queue.popleft()
        shares = provider.import_shares(buyer, g, year)
        row_a: dict[int, float] = {}
        row_b: dict[str, float] = {}

        if not shares:
            transitions.append(row_a)
            direct_origins.append(row_b)
            direct_unresolved.append(1.0)
            continue

        covered = 0.0
        for s in shares:
            if not (math.isfinite(s.share) and s.share >= 0.0):
                raise ValueError(f"invalid share {s.share!r} for {buyer}/{g}")
            covered += s.share
        if covered > 1.0 + 1e-6:
            raise ValueError(f"import shares for {buyer}/{g} sum to {covered:.6f} > 1.0")

        u_direct = max(0.0, 1.0 - covered)
        recipe = recipes_by_hs6.get(g)

        for s in shares:
            if s.share <= 0.0:
                continue
            supplier = s.partner_iso3.strip().upper()
            all_countries.add(supplier)

            if g in terminal_goods:
                dom_share = 1.0
            elif recipe and recipe.components:
                dom_share = recipe.assembly_value_share
            else:
                dom_share = abs_model.split(supplier, g).domestic_share

            for_share = 1.0 - dom_share
            if dom_share > 0.0:
                row_b[supplier] = row_b.get(supplier, 0.0) + s.share * dom_share

            if for_share > 0.0:
                if recipe and recipe.components:
                    comp_total = recipe.component_share_total
                    if comp_total <= 0.0:
                        u_direct += s.share * for_share
                        continue
                    next_items = [
                        (c.hs6, s.share * for_share * (c.value_share / comp_total))
                        for c in recipe.components
                    ]
                else:
                    next_items = [(g, s.share * for_share)]

                for next_hs6, coeff in next_items:
                    if coeff <= 0.0:
                        continue
                    nxt = (next_hs6, supplier)
                    if nxt not in state_index:
                        if len(states) >= max_states:
                            raise ValueError(
                                f"reachable state space exceeded max_states={max_states}"
                            )
                        state_index[nxt] = len(states)
                        states.append(nxt)
                        queue.append(nxt)
                    idx = state_index[nxt]
                    row_a[idx] = row_a.get(idx, 0.0) + coeff

        transitions.append(row_a)
        direct_origins.append(row_b)
        direct_unresolved.append(u_direct)

    n = len(states)
    countries = sorted(all_countries)
    max_row_sum = max((sum(r.values()) for r in transitions), default=0.0)

    # Build (I - A) and right-hand side columns [country_0, ..., country_k, unresolved].
    mat = [
        [(1.0 if i == j else 0.0) - transitions[i].get(j, 0.0) for j in range(n)]
        for i in range(n)
    ]
    rhs_cols = [
        [direct_origins[i].get(iso, 0.0) for i in range(n)]
        for iso in countries
    ]
    rhs_cols.append(list(direct_unresolved))

    sol_cols = _solve_linear_system(mat, rhs_cols)

    origins: dict[str, float] = {}
    for c_idx, iso in enumerate(countries):
        val = sol_cols[c_idx][0]
        if val > 1e-15:
            origins[iso] = val
    unresolved_eq = max(0.0, sol_cols[-1][0])

    res = LeontiefResult(
        hs6=hs6.strip(),
        market=market_iso,
        year=year,
        origins=origins,
        unresolved=unresolved_eq,
        states_count=n,
        max_row_sum=max_row_sum,
    )
    res.check_conservation()
    return res
