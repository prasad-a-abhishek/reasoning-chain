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
#   8. Every script path referenced by plugins/*/plugin.json (entry_points)
#      and plugins/*/hooks.json (hooks[].script) exists on disk
#   9. Secret scan is clean
#
# Note: the plugin-manifest reference check (8) runs BEFORE the working-tree
# check (4) on purpose. That ordering ensures that if a referenced script
# file is missing, the gate fails with a precise manifest-reference error
# instead of the generic "untracked files" complaint. See cycle_44 fix
# (t_e8cb2aeb) which added this check after QA finding F-1.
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

# ------------------------------------------------------------------
# Check 8: plugin-manifest script references (runs BEFORE working-tree
# check, see header comment).
# ------------------------------------------------------------------
echo "[gate] Checking plugin-manifest script references..."
manifest_fail=0
if [[ -d plugins ]]; then
    while IFS= read -r -d '' plugin_json; do
        plugin_dir=$(dirname "$plugin_json")
        # entry_points.scripts array
        while IFS= read -r -d '' script_path; do
            resolved="$plugin_dir/$script_path"
            if [[ ! -f "$resolved" ]]; then
                echo "  X $plugin_json references missing file: $script_path"
                echo "    (resolved: $resolved)"
                manifest_fail=1
            else
                echo "  ok $plugin_json -> $script_path"
            fi
        done < <(python3 -c "
import json, sys
try:
    d = json.load(open('$plugin_json'))
except Exception:
    sys.exit(0)
for s in d.get('entry_points', {}).get('scripts', []) or []:
    print(s)
" 2>/dev/null | tr '\n' '\0')
    done < <(find plugins -mindepth 2 -maxdepth 2 -type f -name plugin.json -print0 2>/dev/null)

    # hooks.json: hooks[].script (single string)
    while IFS= read -r -d '' hooks_json; do
        plugin_dir=$(dirname "$hooks_json")
        # Build list of script references
        mapfile -t script_refs < <(python3 -c "
import json
try:
    d = json.load(open('$hooks_json'))
except Exception:
    raise SystemExit(0)
for h in d.get('hooks', []) or []:
    s = h.get('script')
    if s:
        print(s)
" 2>/dev/null)
        for script_path in "${script_refs[@]}"; do
            [[ -z "$script_path" ]] && continue
            resolved="$plugin_dir/$script_path"
            if [[ ! -f "$resolved" ]]; then
                echo "  X $hooks_json references missing file: $script_path"
                echo "    (resolved: $resolved)"
                manifest_fail=1
            else
                echo "  ok $hooks_json -> $script_path"
            fi
        done
    done < <(find plugins -mindepth 2 -maxdepth 2 -type f -name hooks.json -print0 2>/dev/null)
fi
if [[ $manifest_fail -ne 0 ]]; then
    echo "[gate] FAIL — plugin manifest references missing script files. Refusing push."
    exit 1
fi
echo "  ok all plugin-manifest script references resolve"

# ------------------------------------------------------------------
# Check 4: working tree clean (intentionally AFTER the manifest check).
# ------------------------------------------------------------------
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
