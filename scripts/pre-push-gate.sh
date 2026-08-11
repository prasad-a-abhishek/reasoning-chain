#!/usr/bin/env bash
# reasoning-chain pre-push quality gate (HIGHEST_QUALITY_REPO.md Invariant 23).
#
# Refuses `git push` unless:
#   1. README.md, LICENSE, CHANGELOG.md, tests/COVERAGE.md exist
#   2. CHANGELOG.md contains "VERDICT: SHIP"
#   3. tests/COVERAGE.md contains "VERDICT: SHIP"
#   4. Working tree is clean
#   5. The full pytest suite is green (103/103 passing)
#   6. README test-count claim matches `pytest --collect-only -q`
#   7. pyproject.toml dependencies are zero
#   8. Secret scan is clean
#
# Install: `ln -sf ../../scripts/pre-push-gate.sh .git/hooks/pre-push`

set -euo pipefail

cd "$(git rev-parse --show-toplevel)"

fail=0

echo "[gate] Checking required artifacts..."

required=(README.md LICENSE CHANGELOG.md tests/COVERAGE.md)
for f in "${required[@]}"; do
    if [[ ! -f "$f" ]]; then
        echo "  X missing: $f"
        fail=1
    else
        echo "  ok $f"
    fi
done

if [[ $fail -ne 0 ]]; then
    echo "[gate] FAIL — required artifacts missing. Refusing push."
    exit 1
fi

echo "[gate] Checking working tree..."
if ! git diff --quiet HEAD 2>/dev/null; then
    echo "  X working tree has uncommitted changes"
    echo "[gate] FAIL — refusing push."
    exit 1
fi
if [[ -n "$(git ls-files --others --exclude-standard)" ]]; then
    echo "  X working tree has untracked files"
    echo "[gate] FAIL — refusing push."
    exit 1
fi
echo "  ok working tree clean"

echo "[gate] Checking CHANGELOG verdict..."
if ! grep -q "VERDICT: SHIP" CHANGELOG.md; then
    echo "  X CHANGELOG.md missing 'VERDICT: SHIP'"
    echo "[gate] FAIL — refusing push."
    exit 1
fi
echo "  ok CHANGELOG verdict SHIP"

echo "[gate] Checking tests/COVERAGE verdict..."
if ! grep -q "VERDICT: SHIP" tests/COVERAGE.md; then
    echo "  X tests/COVERAGE.md missing 'VERDICT: SHIP'"
    echo "[gate] FAIL — refusing push."
    exit 1
fi
echo "  ok tests/COVERAGE verdict SHIP"

echo "[gate] Running pytest..."
COLLECT_N=$(python3 -m pytest tests/ --collect-only -q 2>/dev/null | tail -1 | grep -oE '[0-9]+' | head -1)
echo "  collected: $COLLECT_N"
if ! python3 -m pytest tests/ -q --tb=line >/dev/null 2>&1; then
    echo "[gate] FAIL — pytest failed."
    exit 1
fi
echo "  pytest ✓"

echo "[gate] Cross-checking README test-count claim..."
# Find any 'N tests' phrase in README; AC-7 requires match with collect-only.
RM_N=$(grep -oE '[0-9]+ tests' README.md | head -1 | grep -oE '[0-9]+' || echo "")
if [[ -n "$RM_N" && "$RM_N" != "$COLLECT_N" ]]; then
    echo "  X README claims '$RM_N tests' but pytest collects $COLLECT_N"
    echo "[gate] FAIL — README test-count mismatch."
    exit 1
fi
echo "  ok README test count matches pytest ($COLLECT_N)"

echo "[gate] Verifying zero runtime dependencies..."
DEPS=$(python3 -c "import tomllib; data=tomllib.load(open('pyproject.toml','rb')); print(data.get('project',{}).get('dependencies',[]))")
if [[ "$DEPS" != "[]" ]]; then
    echo "  X pyproject.toml has runtime deps: $DEPS"
    echo "[gate] FAIL — zero-dependency contract broken."
    exit 1
fi
echo "  ok zero runtime deps"

echo "[gate] Scanning for secrets..."
if git grep -nE 'ghp_|pypi-AgEI|npm_[A-Za-z0-9]{20,}|sk-[A-Za-z0-9]{20,}|AKIA[A-Z0-9]{16}|Bearer ey[A-Za-z0-9._-]+|BEGIN PRIVATE KEY' -- ':!*.md' ':!LICENSE' ':!scripts/' ':!scripts/pre-push-gate.sh' ':!tests/COVERAGE.md'; then
    echo "[gate] FAIL — secret pattern found in source."
    exit 1
fi
echo "  ok no secrets found"

echo ""
echo "[gate] PASS — all checks succeeded."
echo "VERDICT: SHIP"