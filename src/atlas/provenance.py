"""The recursive provenance walk.

Question answered: for one dollar of ex-factory value of a product bought in
a given market, in which countries was that value actually created?

The walk alternates between two layers:

  recipe layer  what a good is made of              (ESTIMATED, see recipe.py)
  trade layer   where a country buys that input     (MEASURED, see sources/)

and at every hop splits value into domestic (attribution stops) and foreign
(the trace continues) using OECD TiVA (see absorption.py).

Termination. Trade networks contain cycles: the United States imports a good
from China which imports it back from the United States. Three guards, all of
which must hold, make the recursion finite:

  1. Value decay. Each hop keeps only the foreign share, which is strictly
     less than one for TiVA splits, so weight falls geometrically.
  2. Path cycle guard. A (good, country) pair already on the current path is
     not expanded again.
  3. Depth and epsilon caps.

Weight that hits a guard is never silently discarded or reassigned to domestic
production. It is accumulated as `unresolved` so that attributed + unresolved
== 1.0 always holds, and the caller can see exactly how much of the product
was genuinely traced. A trace that resolves 60% of value says so.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

from .absorption import TivaAbsorption
from .evidence import Grade
from .recipe import Recipe
from .reference import label
from .sources.base import TradeSharesProvider


@dataclass
class TraceNode:
    """One step of the walk, kept for display and audit."""

    hs6: str
    iso3: str
    weight: float
    kind: str
    """market | origin | component | tail | unresolved"""
    grade: Grade
    basis: str = ""
    domestic_weight: float = 0.0
    children: list[TraceNode] = field(default_factory=list)
    tail_weights: dict[str, float] = field(default_factory=dict)
    """For `tail` nodes, iso3 -> attributed weight of each unexpanded partner."""

    @property
    def name(self) -> str:
        return label(self.hs6)


@dataclass
class TraceResult:
    product: str
    hs6: str
    market: str
    year: int
    origins: dict[str, float]
    """iso3 -> share of total product value created there."""
    unresolved: float
    root: TraceNode
    warnings: list[str] = field(default_factory=list)
    api_calls: int = 0

    @property
    def resolved(self) -> float:
        return sum(self.origins.values())

    def top(self, n: int = 15) -> list[tuple[str, float]]:
        if n < 0:
            raise ValueError(f"n must be >= 0, got {n}")
        return sorted(self.origins.items(), key=lambda kv: (-kv[1], kv[0]))[:n]

    def check_conservation(self, tol: float = 1e-6) -> None:
        if isinstance(tol, bool) or not (math.isfinite(tol) and tol >= 0.0):
            raise ValueError(f"tol must be finite and >= 0, got {tol!r}")
        if not math.isfinite(self.unresolved):
            raise AssertionError(f"non-finite unresolved weight: {self.unresolved!r}")
        if self.unresolved < -tol:
            raise AssertionError(f"negative unresolved weight: {self.unresolved:.9f}")
        for iso, w in self.origins.items():
            if not math.isfinite(w):
                raise AssertionError(f"non-finite origin weight for {iso}: {w!r}")
            if w < -tol:
                raise AssertionError(f"negative origin weight for {iso}: {w:.9f}")
        total = self.resolved + self.unresolved
        if not math.isfinite(total) or abs(total - 1.0) > tol:
            raise AssertionError(
                f"value not conserved: resolved {self.resolved:.9f} + "
                f"unresolved {self.unresolved:.9f} = {total:.9f}"
            )

    def check_tree_conservation(self, tol: float = 1e-6) -> None:
        """Verify double-entry conservation at every node in the trace tree.

        Every non-unresolved node must satisfy:
            node.domestic_weight + sum(c.weight for c in node.children) == node.weight
        And globally across the tree, domestic_weight totals must equal
        `self.resolved` while unresolved-node weights must equal `self.unresolved`.
        """
        if isinstance(tol, bool) or not (math.isfinite(tol) and tol >= 0.0):
            raise ValueError(f"tol must be finite and >= 0, got {tol!r}")
        tree_resolved = 0.0
        tree_unresolved = 0.0

        def walk(node: TraceNode) -> None:
            nonlocal tree_resolved, tree_unresolved
            if not math.isfinite(node.weight) or node.weight < -tol:
                raise AssertionError(
                    f"invalid tree node weight ({node.kind} {node.hs6}/{node.iso3}): "
                    f"{node.weight!r}"
                )
            if not math.isfinite(node.domestic_weight) or node.domestic_weight < -tol:
                raise AssertionError(
                    f"invalid tree node domestic_weight ({node.kind} {node.hs6}/{node.iso3}): "
                    f"{node.domestic_weight!r}"
                )
            if node.kind == "unresolved":
                if node.children:
                    raise AssertionError("unresolved leaf node must not have children")
                tree_unresolved += node.weight
                return
            child_sum = sum(c.weight for c in node.children)
            if (
                not math.isfinite(child_sum)
                or abs((node.domestic_weight + child_sum) - node.weight) > tol
            ):
                raise AssertionError(
                    f"tree node ({node.kind} {node.hs6}/{node.iso3}) weight "
                    f"{node.weight:.9f} != domestic {node.domestic_weight:.9f} + "
                    f"children {child_sum:.9f}"
                )
            tree_resolved += node.domestic_weight
            for child in node.children:
                walk(child)

        walk(self.root)
        if not math.isfinite(tree_resolved) or abs(tree_resolved - self.resolved) > tol:
            raise AssertionError(
                f"tree resolved {tree_resolved:.9f} != result.resolved {self.resolved:.9f}"
            )
        if not math.isfinite(tree_unresolved) or abs(tree_unresolved - self.unresolved) > tol:
            raise AssertionError(
                f"tree unresolved {tree_unresolved:.9f} != "
                f"result.unresolved {self.unresolved:.9f}"
            )


class ProvenanceTracer:
    def __init__(
        self,
        provider: TradeSharesProvider,
        recipes_by_hs6: dict[str, Recipe],
        absorption=None,
        *,
        year: int = 2023,
        max_depth: int = 4,
        min_weight: float = 1e-4,
        max_partners: int = 8,
    ) -> None:
        if max_depth < 0:
            raise ValueError(f"max_depth must be >= 0, got {max_depth}")
        if not (math.isfinite(min_weight) and min_weight >= 0.0):
            raise ValueError(f"min_weight must be finite and >= 0.0, got {min_weight}")
        if max_partners < 1:
            raise ValueError(f"max_partners must be >= 1, got {max_partners}")

        self.provider = provider
        self.recipes = recipes_by_hs6
        self.absorption = absorption or TivaAbsorption()
        self.year = year
        self.max_depth = max_depth
        self.min_weight = min_weight
        self.max_partners = max_partners
        #: Goods flagged terminal in any recipe: raw materials where the trace
        #: stops at the producing country. A coffee farm has no upstream HS6,
        #: so continuing past it would invent a chain that does not exist.
        self.terminal_goods = {
            c.hs6
            for r in recipes_by_hs6.values()
            for c in r.components
            if c.terminal
        }

    def trace(self, recipe: Recipe, market: str = "USA") -> TraceResult:
        market_iso = (market or "").strip().upper()
        if not market_iso:
            raise ValueError("market must be a non-empty ISO3 code")
        self._origins: dict[str, float] = {}
        self._unresolved = 0.0
        self._warnings: list[str] = list(recipe.consistency_warnings())
        self._calls = 0

        # Ensure a standalone or customized curated recipe passed directly to
        # trace() is honored even if recipes_by_hs6 omits or holds another copy.
        if recipe.components and self.recipes.get(recipe.hs6) is not recipe:
            self._active_recipes = {**self.recipes, recipe.hs6: recipe}
            self._active_terminal_goods = {
                c.hs6
                for r in self._active_recipes.values()
                for c in r.components
                if c.terminal
            }
        else:
            self._active_recipes = self.recipes
            self._active_terminal_goods = self.terminal_goods

        root = TraceNode(
            hs6=recipe.hs6,
            iso3=market_iso,
            weight=1.0,
            kind="market",
            grade=Grade.MEASURED,
            basis=f"final market {market_iso}",
        )
        # The market imports the finished good: hop one is a trade hop, so the
        # assembling countries come from measured import shares, not assumption.
        self._expand_good(recipe.hs6, market_iso, 1.0, 0, frozenset(), root)

        result = TraceResult(
            product=recipe.name,
            hs6=recipe.hs6,
            market=market_iso,
            year=self.year,
            origins=dict(self._origins),
            unresolved=self._unresolved,
            root=root,
            warnings=self._warnings,
            api_calls=self._calls,
        )
        result.check_conservation()
        return result

    # -- internals ---------------------------------------------------------

    def _credit(self, iso3: str, weight: float) -> None:
        self._origins[iso3] = self._origins.get(iso3, 0.0) + weight

    def _expand_good(
        self,
        hs6: str,
        buyer: str,
        weight: float,
        depth: int,
        path: frozenset[tuple[str, str]],
        parent: TraceNode,
    ) -> None:
        """`buyer` needs `weight` worth of `hs6`. Find who supplied it."""
        if depth > self.max_depth or weight < self.min_weight:
            reason = "beyond max_depth cap" if depth > self.max_depth else "below min_weight cap"
            self._unresolved += weight
            parent.children.append(
                TraceNode(hs6, buyer, weight, "unresolved", Grade.UNKNOWN, basis=reason)
            )
            return

        self._calls += 1
        shares = self.provider.import_shares(buyer, hs6, self.year)
        if not shares:
            # No reported imports. The good is domestically supplied, or the
            # reporter does not file. Either way we cannot follow it.
            self._unresolved += weight
            parent.children.append(
                TraceNode(
                    hs6,
                    buyer,
                    weight,
                    "unresolved",
                    Grade.UNKNOWN,
                    basis=f"no reported {buyer} imports of {hs6} in {self.year}",
                )
            )
            return

        covered = 0.0
        merged_shares: dict[str, float] = {}
        for s in shares:
            if isinstance(s.share, bool) or not (math.isfinite(s.share) and s.share >= 0.0):
                raise ValueError(
                    f"invalid import share {s.share!r} for {buyer}/{hs6} "
                    f"partner {s.partner_iso3}"
                )
            partner = (s.partner_iso3 or "").strip().upper()
            if not partner:
                raise ValueError(f"blank partner_iso3 for {buyer}/{hs6}")
            covered += s.share
            if s.share > 0.0:
                merged_shares[partner] = merged_shares.get(partner, 0.0) + s.share
        if covered > 1.0 + 1e-6:
            raise ValueError(
                f"import shares for {buyer}/{hs6} sum to {covered:.6f} > 1.0"
            )
        if covered > 1.0:
            inv_cov = 1.0 / covered
            merged_shares = {p: sh * inv_cov for p, sh in merged_shares.items()}
            covered = 1.0

        # Sort descending by share so max_partners always expands the largest
        # suppliers even if a custom TradeSharesProvider returns unsorted rows.
        ordered = sorted(merged_shares.items(), key=lambda kv: -kv[1])
        head = ordered[: self.max_partners]
        tail = ordered[self.max_partners :]

        for partner, share_val in head:
            w = weight * share_val
            if w <= 0.0:
                continue
            if w < self.min_weight:
                self._credit(partner, w)
                parent.children.append(
                    TraceNode(
                        hs6=hs6,
                        iso3=partner,
                        weight=w,
                        kind="origin",
                        grade=Grade.MEASURED,
                        basis=(
                            f"{share_val:.1%} of {buyer} imports, Comtrade {self.year} "
                            "| below min_weight cutoff, attributed without recursion"
                        ),
                        domestic_weight=w,
                    )
                )
                continue
            node = TraceNode(
                hs6=hs6,
                iso3=partner,
                weight=w,
                kind="origin",
                grade=Grade.MEASURED,
                basis=f"{share_val:.1%} of {buyer} imports, Comtrade {self.year}",
            )
            parent.children.append(node)
            self._absorb_and_recurse(hs6, partner, w, depth, path, node)

        if tail:
            tail_weights: dict[str, float] = {}
            tw = 0.0
            for partner, share_val in tail:
                w = weight * share_val
                if w <= 0.0:
                    continue
                tw += w
                tail_weights[partner] = tail_weights.get(partner, 0.0) + w
                self._credit(partner, w)
            if tw > 0.0:
                parent.children.append(
                    TraceNode(
                        hs6=hs6,
                        iso3=buyer,
                        weight=tw,
                        kind="tail",
                        grade=Grade.DERIVED,
                        basis=f"{len(tail)} smaller partners, attributed but not traced",
                        domestic_weight=tw,
                        tail_weights=tail_weights,
                    )
                )

        # Partner rows the provider could not resolve to a country (regional
        # aggregates, "areas nes"). Their share is real trade, so it is booked
        # as unresolved rather than redistributed across recognised countries.
        if covered < 1.0 - 1e-9:
            gap = max(0.0, weight * (1.0 - covered))
            self._unresolved += gap
            parent.children.append(
                TraceNode(
                    hs6,
                    buyer,
                    gap,
                    "unresolved",
                    Grade.UNKNOWN,
                    basis=(
                        f"{1 - covered:.1%} of {buyer} imports of {hs6} "
                        "reported against unresolvable partner aggregates"
                    ),
                )
            )

    def _absorb_and_recurse(
        self,
        hs6: str,
        supplier: str,
        weight: float,
        depth: int,
        path: frozenset[tuple[str, str]],
        node: TraceNode,
    ) -> None:
        """Split `weight` at `supplier` into domestic and embodied-foreign."""
        key = (hs6, supplier)
        if key in path:
            # Cycle guard: stop expanding and preserve weight as unresolved
            # rather than attributing circular trade as 100% domestic value.
            self._unresolved += weight
            node.kind = "unresolved"
            node.grade = Grade.UNKNOWN
            node.domestic_weight = 0.0
            node.basis += " | cycle guard: booked as unresolved"
            return

        if hs6 in self._active_terminal_goods:
            # Raw material at its producing country. Attribution stops here by
            # construction, not by running out of data.
            self._credit(supplier, weight)
            node.domestic_weight = weight
            node.basis += " | terminal raw material, trace ends at producer"
            return

        # Which split governs at this hop?
        #
        # If a recipe exists for this good, its own assembly share is
        # product-specific and beats an industry average: roasted coffee is
        # mostly bean cost, whether or not Swiss "food products" as an
        # industry averages 23.5% foreign content. Where no recipe exists we
        # fall back to TiVA, which is measured but industry-wide.
        recipe = self._active_recipes.get(hs6)
        if recipe and recipe.components:
            domestic_share = recipe.assembly_value_share
            basis = f"recipe {recipe.slug}: {domestic_share:.0%} assembly/non-material"
            split_grade = Grade.ESTIMATED
        else:
            split = self.absorption.split(supplier, hs6)
            domestic_share = split.domestic_share
            basis = split.basis
            split_grade = split.grade

        if not (math.isfinite(domestic_share) and 0.0 <= domestic_share <= 1.0):
            raise ValueError(
                f"invalid domestic_share {domestic_share!r} for {supplier}/{hs6}"
            )

        domestic = weight * domestic_share
        foreign = weight - domestic

        self._credit(supplier, domestic)
        node.domestic_weight = domestic
        node.basis += f" | {basis}: {domestic_share:.1%} domestic [{split_grade.value[0]}]"

        if foreign <= 0.0:
            return

        if depth + 1 > self.max_depth or foreign < self.min_weight:
            reason = (
                "embodied foreign content beyond depth cap"
                if depth + 1 > self.max_depth
                else "embodied foreign content below min_weight cap"
            )
            self._unresolved += foreign
            node.children.append(
                TraceNode(hs6, supplier, foreign, "unresolved", Grade.UNKNOWN, basis=reason)
            )
            return

        new_path = path | {key}

        if recipe and recipe.components:
            # Route the foreign content across the bill of materials.
            total = recipe.component_share_total
            if total <= 0:
                self._unresolved += foreign
                node.children.append(
                    TraceNode(
                        hs6,
                        supplier,
                        foreign,
                        "unresolved",
                        Grade.UNKNOWN,
                        basis="recipe component share total is non-positive",
                    )
                )
                return
            for comp in recipe.components:
                w = foreign * (comp.value_share / total)
                if w < self.min_weight:
                    self._unresolved += w
                    node.children.append(
                        TraceNode(
                            comp.hs6,
                            supplier,
                            w,
                            "unresolved",
                            Grade.UNKNOWN,
                            basis="component weight below min_weight cap",
                        )
                    )
                    continue
                comp_node = TraceNode(
                    hs6=comp.hs6,
                    iso3=supplier,
                    weight=w,
                    kind="component",
                    grade=comp.grade,
                    basis=f"{comp.name}: {comp.value_share:.0%} of BOM"
                    + (f" | {comp.source}" if comp.source else " | ESTIMATED, no primary source"),
                )
                node.children.append(comp_node)
                # The trade hop always runs: we still need to know which
                # countries supplied the material. Terminality is enforced one
                # level down, at the producing country.
                self._expand_good(comp.hs6, supplier, w, depth + 1, new_path, comp_node)
        else:
            # No recipe: follow the same good upstream. This is the
            # processing / re-export channel, and it is what turns
            # "roasted coffee from Switzerland" into Brazil and Colombia.
            self._expand_good(hs6, supplier, foreign, depth + 1, new_path, node)
