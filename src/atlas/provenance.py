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

  1. Value decay. Each hop keeps only the foreign share, which is well under
     one, so weight falls geometrically.
  2. Path cycle guard. A (good, country) pair already on the current path is
     not expanded again.
  3. Depth and epsilon caps.

Weight that hits a guard is never silently discarded. It is accumulated as
`unresolved` so that attributed + unresolved == 1.0 always holds, and the
caller can see exactly how much of the product was genuinely traced. A trace
that resolves 60% of value says so.
"""

from __future__ import annotations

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
    """origin | component | tail | unresolved"""
    grade: Grade
    basis: str = ""
    domestic_weight: float = 0.0
    children: list["TraceNode"] = field(default_factory=list)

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
        return sorted(self.origins.items(), key=lambda kv: -kv[1])[:n]

    def check_conservation(self, tol: float = 1e-6) -> None:
        total = self.resolved + self.unresolved
        if abs(total - 1.0) > tol:
            raise AssertionError(
                f"value not conserved: resolved {self.resolved:.9f} + "
                f"unresolved {self.unresolved:.9f} = {total:.9f}"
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
        self._origins: dict[str, float] = {}
        self._unresolved = 0.0
        self._warnings: list[str] = list(recipe.consistency_warnings())
        self._calls = 0

        root = TraceNode(
            hs6=recipe.hs6,
            iso3=market,
            weight=1.0,
            kind="market",
            grade=Grade.MEASURED,
            basis=f"final market {market}",
        )
        # The market imports the finished good: hop one is a trade hop, so the
        # assembling countries come from measured import shares, not assumption.
        self._expand_good(recipe.hs6, market, 1.0, 0, frozenset(), root)

        result = TraceResult(
            product=recipe.name,
            hs6=recipe.hs6,
            market=market,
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
        if weight < self.min_weight or depth > self.max_depth:
            self._unresolved += weight
            parent.children.append(
                TraceNode(hs6, buyer, weight, "unresolved", Grade.UNKNOWN,
                          basis="depth or weight cap")
            )
            return

        self._calls += 1
        shares = self.provider.import_shares(buyer, hs6, self.year)
        if not shares:
            # No reported imports. The good is domestically supplied, or the
            # reporter does not file. Either way we cannot follow it.
            self._unresolved += weight
            parent.children.append(
                TraceNode(hs6, buyer, weight, "unresolved", Grade.UNKNOWN,
                          basis=f"no reported {buyer} imports of {hs6} in {self.year}")
            )
            return

        head = shares[: self.max_partners]
        tail = shares[self.max_partners :]

        for s in head:
            w = weight * s.share
            if w < self.min_weight:
                self._credit(s.partner_iso3, w)
                continue
            node = TraceNode(
                hs6=hs6,
                iso3=s.partner_iso3,
                weight=w,
                kind="origin",
                grade=Grade.MEASURED,
                basis=f"{s.share:.1%} of {buyer} imports, Comtrade {self.year}",
            )
            parent.children.append(node)
            self._absorb_and_recurse(hs6, s.partner_iso3, w, depth, path, node)

        if tail:
            tw = weight * sum(s.share for s in tail)
            parent.children.append(
                TraceNode(hs6, buyer, tw, "tail", Grade.DERIVED,
                          basis=f"{len(tail)} smaller partners, attributed but not traced")
            )
            for s in tail:
                self._credit(s.partner_iso3, weight * s.share)

        # Partner rows the provider could not resolve to a country (regional
        # aggregates, "areas nes"). Their share is real trade, so it is booked
        # as unresolved rather than redistributed across recognised countries.
        covered = sum(s.share for s in shares)
        if covered < 1.0 - 1e-9:
            gap = weight * (1.0 - covered)
            self._unresolved += gap
            parent.children.append(
                TraceNode(hs6, buyer, gap, "unresolved", Grade.UNKNOWN,
                          basis=f"{1 - covered:.1%} of {buyer} imports of {hs6} "
                                "reported against unresolvable partner aggregates")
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
            # Cycle. Stop here and credit the supplier rather than looping.
            self._credit(supplier, weight)
            node.kind = "origin"
            node.basis += " | cycle guard: not expanded further"
            node.domestic_weight = weight
            return

        if hs6 in self.terminal_goods:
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
        recipe = self.recipes.get(hs6)
        if recipe and recipe.components:
            domestic_share = recipe.assembly_value_share
            basis = f"recipe {recipe.slug}: {domestic_share:.0%} assembly/non-material"
            split_grade = Grade.ESTIMATED
        else:
            split = self.absorption.split(supplier, hs6)
            domestic_share = split.domestic_share
            basis = split.basis
            split_grade = split.grade

        domestic = weight * domestic_share
        foreign = weight - domestic

        self._credit(supplier, domestic)
        node.domestic_weight = domestic
        node.basis += f" | {basis}: {domestic_share:.1%} domestic [{split_grade.value[0]}]"

        if foreign < self.min_weight or depth + 1 > self.max_depth:
            self._unresolved += foreign
            if foreign > 0:
                node.children.append(
                    TraceNode(hs6, supplier, foreign, "unresolved", Grade.UNKNOWN,
                              basis="embodied foreign content beyond depth cap")
                )
            return

        new_path = path | {key}

        if recipe and recipe.components:
            # Route the foreign content across the bill of materials.
            total = recipe.component_share_total
            if total <= 0:
                self._unresolved += foreign
                return
            for comp in recipe.components:
                w = foreign * (comp.value_share / total)
                if w < self.min_weight:
                    self._unresolved += w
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
