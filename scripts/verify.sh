#!/usr/bin/env bash
# Fast local verification pipeline for supply-chain-atlas (zero hosted CI).
# Runs lint, recipe validation, offline unit/integrity tests, privacy/path-leak
# scans, relative-link checks, and a hosted-workflow guard.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

run_tool() {
    local tool="$1"
    shift
    if [[ -x "$ROOT/.venv/bin/$tool" ]]; then
        "$ROOT/.venv/bin/$tool" "$@"
    elif command -v uv >/dev/null 2>&1; then
        uv run --quiet "$tool" "$@"
    else
        "$tool" "$@"
    fi
}

echo "==> 1/6 Ruff lint (src, scripts, tests)"
run_tool ruff check src scripts tests

echo "==> 2/6 Recipe consistency check (atlas validate)"
run_tool atlas validate >/dev/null

echo "==> 3/6 Offline test suite (pytest -m 'not network')"
run_tool pytest -m "not network" -q

echo "==> 4/6 Privacy, hardcoded-path, and secret leak scan"
LEAK_PATTERN='([/]Users[/]|[/]home[/]|[@]gmail[.]com|[t]ailscale|[o]vh[.]us|40[.]160[.]|[a]gentbox|[d]ulalm5|[m]acmini|[d]otfiles[/]config[.]sh|sk-or-v1-[A-Za-z0-9]{12,}|ghp_[A-Za-z0-9]{20,}|AKIA[0-9A-Z]{16})'
if git ls-files --cached --others --exclude-standard -z | xargs -0 grep -nE "$LEAK_PATTERN" 2>/dev/null; then
    echo "FAIL: privacy/path/secret leak detected in repository files above." >&2
    exit 1
fi
echo "clean (0 leaks in tracked or untracked source files)"

echo "==> 5/6 Markdown relative-link check"
run_tool python - <<'PY'
import re
import sys
from pathlib import Path

root = Path(".")
broken = []
for md in sorted(list(root.glob("*.md")) + list((root / "data").rglob("*.md")) + list((root / "docs").rglob("*.md"))):
    text = md.read_text(encoding="utf-8")
    for target in re.findall(r"\]\(([^)]+)\)", text):
        if target.startswith(("http://", "https://", "mailto:", "#")):
            continue
        clean = target.split("#", 1)[0].strip()
        if clean and not (md.parent / clean).exists():
            broken.append(f"{md}: broken link -> {target}")

if broken:
    print("\n".join(broken), file=sys.stderr)
    sys.exit(1)
print("clean (0 broken relative links)")
PY

echo "==> 6/6 Zero billable hosted GitHub Actions workflows"
if [[ -d .github/workflows ]]; then
    if grep -rnE '^\s*(push|pull_request|pull_request_target|schedule|merge_group)\b' .github/workflows/ >/dev/null 2>&1 \
        && grep -rnE '^\s*runs-on:' .github/workflows/ | grep -v 'self-hosted' >/dev/null 2>&1; then
        echo "FAIL: automatic GitHub-hosted workflow detected under .github/workflows/." >&2
        exit 1
    fi
fi
echo "clean (0 billable hosted workflows)"

echo "PASS: all local verification gates succeeded."
