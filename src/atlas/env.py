"""Minimal zero-dependency .env loader for optional API credentials.

Process environment variables always take precedence. When a variable is unset
or empty, `.env` in the current working directory and then the repository root
is consulted so `cp .env.example .env` works out of the box without extra
runtime dependencies or shell-profile scraping.
"""

from __future__ import annotations

import os
import re
from collections.abc import Iterable
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]

#: Example placeholders shipped in `.env.example` that must never be treated as
#: live credentials when a user copies `.env.example` and fills only one key.
_PLACEHOLDERS = frozenset(
    {
        "sk-or-v1-...",
        "your-census-api-key-here",
    }
)


def _default_env_paths() -> tuple[Path, ...]:
    candidates = [Path.cwd() / ".env", REPO / ".env"]
    seen: set[Path] = set()
    out: list[Path] = []
    for path in candidates:
        resolved = path.resolve()
        if resolved not in seen:
            seen.add(resolved)
            out.append(path)
    return tuple(out)


def _parse_value(raw: str) -> str:
    val = raw.strip()
    if not val:
        return ""
    if val[0] in ('"', "'"):
        quote = val[0]
        end = val.find(quote, 1)
        if end != -1:
            return val[1:end].strip()
        return val[1:].strip()
    # Unquoted value: strip trailing inline comment preceded by whitespace.
    for idx, ch in enumerate(val):
        if ch == "#" and idx > 0 and val[idx - 1].isspace():
            return val[:idx].strip()
    return val


def _read_dotenv(path: Path, name: str) -> str | None:
    if not path.is_file():
        return None
    found: str | None = None
    # Use utf-8-sig so Windows UTF-8 BOM files still match the first key.
    for raw_line in path.read_text(encoding="utf-8-sig").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        line = re.sub(r"^export\s+", "", line)
        if "=" not in line:
            continue
        key, raw_val = line.split("=", 1)
        if key.strip() != name:
            continue
        val = _parse_value(raw_val)
        if val and val not in _PLACEHOLDERS:
            found = val
    return found


def get_env(name: str, *, env_paths: Iterable[Path] | None = None) -> str | None:
    """Return `name` from `os.environ`, falling back to `.env` files."""
    direct = os.environ.get(name)
    if direct is not None:
        cleaned = direct.strip()
        if cleaned and cleaned not in _PLACEHOLDERS:
            return cleaned
    paths = _default_env_paths() if env_paths is None else env_paths
    for path in paths:
        hit = _read_dotenv(path, name)
        if hit is not None:
            return hit
    return None
