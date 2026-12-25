"""Bill-of-materials proposal via OpenRouter.

Why a language model is in this project at all: no open dataset publishes
bills of materials. Comtrade tells you that the United States imported
59.6 billion dollars of smartphones from particular countries. Nothing in it
says a smartphone contains a lithium-ion cell. That link has to come from
somewhere, and the options are a hand-written recipe or a model that has read
a great many teardowns.

What the model is NOT allowed to do:

  * invent trade shares. Country attribution comes from Comtrade, always.
  * produce a number this project will report as a fact. Everything it emits
    is graded ESTIMATED and is checked against the UN BEC end-use table by
    `atlas validate` before a human accepts it.

The output is written to a YAML file for review. It is deliberately not fed
straight into a trace.
"""

from __future__ import annotations

import json
import math
import re
from pathlib import Path

import httpx
import yaml

from ..env import get_env
from ..reference import bec_end_use, hs6_labels

API = "https://openrouter.ai/api/v1/chat/completions"
DEFAULT_MODEL = "stealth/ox-alpha"

SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": [
        "slug",
        "name",
        "hs6",
        "assembly_note",
        "assembly_value_share",
        "components",
    ],
    "properties": {
        "slug": {"type": "string"},
        "name": {"type": "string"},
        "hs6": {"type": "string", "description": "6-digit HS code of the product"},
        "description": {"type": "string"},
        "assembly_note": {"type": "string"},
        "assembly_value_share": {"type": "number", "minimum": 0, "maximum": 0.9},
        "components": {
            "type": "array",
            "minItems": 2,
            "maxItems": 10,
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["hs6", "name", "value_share", "reasoning"],
                "properties": {
                    "hs6": {"type": "string"},
                    "name": {"type": "string"},
                    "value_share": {"type": "number", "minimum": 0, "maximum": 1},
                    "terminal": {"type": "boolean"},
                    "reasoning": {"type": "string"},
                },
            },
        },
    },
}

PROMPT = """You are helping build a supply-chain provenance model.

Propose a bill of materials for: {product}

Return a single JSON object with EXACTLY these keys and no others:

{{
  "slug": "kebab-case-identifier",
  "name": "Human readable product name",
  "hs6": "6-digit HS2022 code of the finished product",
  "description": "one or two sentences",
  "assembly_note": "what happens at final assembly",
  "assembly_value_share": 0.25,
  "components": [
    {{"hs6": "850760", "name": "...", "value_share": 0.30,
      "terminal": false, "reasoning": "what this share is based on"}}
  ]
}}

Rules:
- Use HS2022. Every component must be a real, current 6-digit HS code. If you
  are unsure a code exists, choose a broader one you are sure of.
- Components must be INTERMEDIATE goods that physically go into the product,
  not the finished product itself and not retail accessories.
- value_share is the component's share of the product's EX-FACTORY value.
- assembly_value_share covers final assembly, test and anything not itemised.
- component value_shares plus assembly_value_share must sum to exactly 1.0.
- Set terminal true only for raw materials (ores, fibres, unprocessed crops)
  where tracing further upstream is meaningless.
- In "reasoning", say what your estimate is based on. If it is a guess, say so.
  Do not imply a precision you do not have.

Output the JSON object and nothing else."""


class OxClient:
    def __init__(self, api_key: str | None = None, model: str | None = None) -> None:
        self.api_key = api_key or get_env("OPENROUTER_API_KEY")
        if not self.api_key:
            raise RuntimeError(
                "No OPENROUTER_API_KEY. Set it in the environment or copy "
                ".env.example to .env."
            )
        self.model = model or get_env("ATLAS_MODEL") or DEFAULT_MODEL

    def propose(self, product: str, timeout: float = 300.0) -> dict:
        body = {
            "model": self.model,
            "messages": [{"role": "user", "content": PROMPT.format(product=product)}],
            "response_format": {
                "type": "json_schema",
                "json_schema": {"name": "bom", "strict": True, "schema": SCHEMA},
            },
            "reasoning": {"effort": "high"},
            "max_tokens": 8000,
        }
        r = httpx.post(
            API,
            headers={
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json",
            },
            json=body,
            timeout=timeout,
        )
        r.raise_for_status()
        payload = r.json()
        if "error" in payload:
            raise RuntimeError(payload["error"])
        content = payload["choices"][0]["message"].get("content") or ""
        if not content.strip():
            raise RuntimeError("model returned empty content")
        return _normalise(_extract_json(content))


def _extract_json(text: str) -> dict:
    """Pull a JSON object out of a reply.

    This model is served without enforced structured output despite advertising
    response_format, and wraps its answer in markdown fences. Parse defensively
    rather than trusting the contract.
    """
    text = text.strip()
    decoder = json.JSONDecoder()

    def _decode_first_dict(src: str) -> dict | None:
        try:
            parsed = json.loads(src)
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError:
            pass
        idx = 0
        while True:
            start = src.find("{", idx)
            if start == -1:
                return None
            try:
                obj, _ = decoder.raw_decode(src, start)
            except json.JSONDecodeError:
                idx = start + 1
                continue
            if isinstance(obj, dict):
                return obj
            idx = start + 1

    # Check every fenced block first so a non-JSON preamble fence does not hide
    # a subsequent ```json ... ``` block.
    for match in re.finditer(r"```(?:json)?\s*(.+?)```", text, re.DOTALL):
        hit = _decode_first_dict(match.group(1).strip())
        if hit is not None:
            return hit

    hit = _decode_first_dict(text)
    if hit is not None:
        return hit

    if "{" not in text:
        raise ValueError(f"no JSON object in reply: {text[:200]!r}")
    raise ValueError("unterminated or malformed JSON object in reply")


#: The model does not reliably use our field names, so accept its synonyms.
_ALIASES = {
    "hs_code": "hs6",
    "hsCode": "hs6",
    "hs": "hs6",
    "code": "hs6",
    "component": "name",
    "component_name": "name",
    "product": "name",
    "share": "value_share",
    "value_share_pct": "value_share",
    "rationale": "reasoning",
    "basis": "reasoning",
    "note": "reasoning",
}


def _parse_share(raw_share: object) -> float:
    """Parse a decimal or percentage share into [0, 1] scale."""
    if isinstance(raw_share, bool):
        raise ValueError(f"boolean share is not numeric: {raw_share!r}")
    was_percent = False
    if isinstance(raw_share, str):
        s = raw_share.strip()
        if s.endswith("%"):
            was_percent = True
            val = float(s.rstrip("%").strip()) / 100.0
        else:
            val = float(s)
    else:
        val = float(raw_share)
    # A model asked for shares sometimes answers in bare percent (e.g. 30 or
    # "30"). Only rescale when an explicit "%" sign was not already applied, so
    # an invalid "150%" surfaces as 1.5 and is caught by audit() rather than
    # silently becoming 1.5%.
    if not was_percent and val > 1.0:
        val = val / 100.0
    return val


def _normalise(obj: dict) -> dict:
    """Map the model's field names onto ours and fill required gaps."""

    def fix(d: dict) -> dict:
        out = {}
        for k, v in d.items():
            out[_ALIASES.get(k, k)] = v
        return out

    obj = fix(obj)
    obj["components"] = [
        fix(c) for c in obj.get("components", []) if isinstance(c, dict)
    ]

    for c in obj["components"]:
        c.setdefault("reasoning", "no rationale given by the model")
        c.setdefault("terminal", False)
        if "value_share" in c and c["value_share"] is not None:
            c["value_share"] = _parse_share(c["value_share"])

    if "name" not in obj:
        obj["name"] = obj.get("slug", "unnamed product")
    if "slug" not in obj or not str(obj["slug"]).strip():
        obj["slug"] = (
            re.sub(r"[^a-z0-9]+", "-", str(obj["name"]).lower()).strip("-")
            or "unnamed-product"
        )
    if "assembly_value_share" in obj and obj["assembly_value_share"] is not None:
        obj["assembly_value_share"] = _parse_share(obj["assembly_value_share"])
    else:
        listed = sum(c.get("value_share", 0.0) for c in obj["components"])
        obj["assembly_value_share"] = max(0.0, round(1.0 - listed, 4))
    obj.setdefault("hs6", "")
    obj.setdefault("assembly_note", "")
    return obj


def audit(proposal: dict) -> list[str]:
    """Check a proposal against data the model does not control.

    Two independent checks: does the HS code exist in our label tables, and
    does the UN BEC classify it as an intermediate good. A model that invents
    a plausible-looking code fails the first; one that proposes a finished
    consumer good as a component fails the second.
    """
    notes: list[str] = []
    labels, bec = hs6_labels(), bec_end_use()
    components = proposal.get("components") or []
    if not components:
        notes.append("proposal contains no components")

    comp_sum = 0.0
    for c in components:
        share = c.get("value_share")
        if (
            isinstance(share, bool)
            or not isinstance(share, int | float)
            or not math.isfinite(share)
            or share <= 0.0
            or share > 1.0
        ):
            notes.append(
                f"{c.get('hs6', '?')} ({c.get('name', 'unnamed')}): "
                f"invalid value_share {share!r}, expected (0, 1]"
            )
            continue
        comp_sum += float(share)

    assembly = proposal.get("assembly_value_share", 0.0)
    if (
        isinstance(assembly, bool)
        or not isinstance(assembly, int | float)
        or not math.isfinite(assembly)
        or assembly < 0.0
        or assembly >= 1.0
    ):
        notes.append(f"invalid assembly_value_share {assembly!r}, expected [0, 1)")
        assembly = 0.0

    total = comp_sum + float(assembly)
    if abs(total - 1.0) > 0.02:
        notes.append(f"shares sum to {total:.3f}, not 1.000")

    product_hs6 = str(proposal.get("hs6") or "").strip()
    if not (product_hs6.isdigit() and len(product_hs6) == 6):
        notes.append(f"product hs6 {product_hs6!r}: not a 6-digit code")
    seen: set[str] = set()
    for c in components:
        code = str(c.get("hs6") or "").strip()
        name = c.get("name", "unnamed")
        if not (code.isdigit() and len(code) == 6):
            notes.append(f"{code}: not a 6-digit code")
            continue
        if code in seen:
            notes.append(f"{code} ({name}): duplicate component HS6")
        seen.add(code)
        if code == product_hs6:
            notes.append(
                f"{code} ({name}): same HS6 as the finished product, "
                "a component cannot be the product itself"
            )
        if code not in labels:
            notes.append(f"{code} ({name}): not in our HS96 or patch tables, verify it exists")
        eu = bec.get(code)
        if eu in ("consumption", "capital"):
            notes.append(f"{code} ({name}): BEC classes this as {eu}, not intermediate")
    return notes


def propose_recipe(
    product: str, out_path: Path, model: str | None = None
) -> tuple[dict, list[str]]:
    """Propose a recipe, audit it, and write it for human review."""
    client = OxClient(model=model)
    proposal = client.propose(product)
    notes = audit(proposal)

    recipe = {
        "slug": proposal["slug"],
        "name": proposal["name"],
        "hs6": proposal["hs6"],
        "description": proposal.get("description", ""),
        "assembly_note": proposal.get("assembly_note", ""),
        "assembly_value_share": proposal["assembly_value_share"],
        "components": [
            {
                "hs6": c["hs6"],
                "name": c["name"],
                "value_share": c["value_share"],
                "grade": "ESTIMATED",
                "terminal": bool(c.get("terminal", False)),
                "note": c["reasoning"],
            }
            for c in proposal["components"]
        ],
        "sources": [
            f"Proposed by {client.model} via OpenRouter. NOT REVIEWED.",
            (
                "Every value_share here is ESTIMATED. Country attribution is not "
                "affected: that comes from UN Comtrade."
            ),
        ],
    }
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(
        yaml.safe_dump(recipe, sort_keys=False, allow_unicode=True),
        encoding="utf-8",
    )
    return recipe, notes
