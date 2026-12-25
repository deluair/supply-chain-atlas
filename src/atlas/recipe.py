"""The bill-of-materials layer.

A Recipe says what physically goes into a product and roughly what share of
the product's ex-factory value each input accounts for. No open dataset
publishes real bills of materials; they are commercial secrets. So every
recipe here is either hand-curated from a cited teardown or disclosure, or
proposed by a language model. Both are ESTIMATED unless a source pins them.

The trade layer (sources/) is where measured data enters. Keep the two apart.
"""

from __future__ import annotations

from pathlib import Path

import yaml
from pydantic import BaseModel, Field, field_validator

from .evidence import Grade


def _validate_hs6(v: str) -> str:
    v = v.strip()
    if not (v.isdigit() and len(v) == 6):
        raise ValueError(f"hs6 must be 6 digits, got {v!r}")
    return v


class Component(BaseModel):
    """One input to a product: an HS6 good and its share of parent value."""

    hs6: str = Field(description="HS6 code of the input good")
    name: str
    value_share: float = Field(
        gt=0.0, le=1.0, description="Fraction of the parent's ex-factory value"
    )
    grade: Grade = Grade.ESTIMATED
    source: str | None = Field(
        default=None, description="Citation if the share is documented, else None"
    )
    note: str | None = None
    terminal: bool = Field(
        default=False,
        description="True for raw materials where the BOM recursion should stop "
        "and a mine/farm production split takes over.",
    )

    @field_validator("hs6")
    @classmethod
    def _hs6_shape(cls, v: str) -> str:
        return _validate_hs6(v)


class Recipe(BaseModel):
    """A product and its inputs."""

    slug: str
    name: str
    hs6: str
    description: str = ""
    assembly_note: str = ""
    #: Share of ex-factory value added at final assembly (labour, overhead,
    #: margin) rather than embodied in traded inputs. Explicit, because the
    #: components below will not sum to 1.
    assembly_value_share: float = Field(default=0.0, ge=0.0, lt=1.0)
    components: list[Component] = Field(default_factory=list)
    sources: list[str] = Field(default_factory=list)

    @field_validator("hs6")
    @classmethod
    def _hs6_shape(cls, v: str) -> str:
        return _validate_hs6(v)

    @property
    def component_share_total(self) -> float:
        return sum(c.value_share for c in self.components)

    def consistency_warnings(self) -> list[str]:
        """Shares must reconcile. Silence here is part of the quality gate.

        A bare recipe (`components=[]`, `assembly_value_share=0.0`) is the
        standard representation of a good without a curated bill of materials
        (for example, basket items traced via OECD TiVA), so it carries no
        share-sum warning.
        """
        out: list[str] = []
        if not self.components:
            if self.assembly_value_share > 0.0:
                out.append(
                    f"{self.slug}: assembly_value_share={self.assembly_value_share:.3f} "
                    "is ignored when components is empty (TiVA split applies instead)"
                )
            return out

        total = self.component_share_total + self.assembly_value_share
        if abs(total - 1.0) > 0.02:
            out.append(
                f"{self.slug}: component shares + assembly = {total:.3f}, "
                f"expected 1.000 (tolerance 0.02)"
            )
        seen: set[str] = set()
        for c in self.components:
            if c.hs6 == self.hs6:
                out.append(
                    f"{self.slug}: component {c.hs6} matches the finished product hs6"
                )
            if c.hs6 in seen:
                out.append(f"{self.slug}: duplicate component hs6 {c.hs6}")
            seen.add(c.hs6)
        return out


def load_recipe(path: Path) -> Recipe:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"expected a YAML mapping in {path}, got {type(data).__name__}")
    return Recipe(**data)


def load_all(directory: Path) -> dict[str, Recipe]:
    """Load every recipe in a directory, keyed by slug.

    Underscore-prefixed files (such as `_draft.yaml` from `atlas propose`) are
    skipped so unreviewed drafts are never fed straight into a trace.
    """
    out: dict[str, Recipe] = {}
    for p in sorted(directory.glob("*.yaml")):
        if p.name.startswith("_"):
            continue
        r = load_recipe(p)
        if r.slug in out:
            raise ValueError(f"duplicate recipe slug {r.slug!r} in {p}")
        out[r.slug] = r
    return out


def index_by_hs6(recipes: dict[str, Recipe]) -> dict[str, Recipe]:
    """Recipes keyed by the HS6 they produce, for recursive lookup."""
    return {r.hs6: r for r in recipes.values()}
