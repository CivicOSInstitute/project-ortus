#!/usr/bin/env bash
# J4 Health Report Generator — Project Ortus
# Reproduces the machine-readable health report artifact in artifacts/J4_HEALTH_REPORT.json
#
# Usage: ./scripts/j4_health_report.sh [--preflight-only]
# Requires: python3, pytest

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ORTUS_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"          # …/workspace-burt/ortus
WORKSPACE_ROOT="$(cd "$ORTUS_ROOT/.." && pwd)"      # …/workspace-burt

PYTHON_BIN="${PYTHON_BIN:-$(command -v python3)}"
PREFLIGHT_ONLY=false
if [[ "${1:-}" == "--preflight-only" ]]; then
  PREFLIGHT_ONLY=true
fi

REPORT_PATH="${ORTUS_ROOT}/artifacts/J4_HEALTH_REPORT.json"

echo "[J4] Starting health report generation..."
echo "[J4] Ortus root: $ORTUS_ROOT"
echo "[J4] Workspace root: $WORKSPACE_ROOT"

# ---------------------------------------------------------------------------
# Preflight: schema registry semver check (runs from ortus/ — conftest there)
# ---------------------------------------------------------------------------
echo "[J4] Running schema registry preflight..."
PREFLOG="${ORTUS_ROOT}/tmp/j4_preflight.log"
PREFIGHT_EXIT=0
PREFIGHT_STATUS="PASS"
PREFIGHT_DETAIL=""
(
  cd "$ORTUS_ROOT"
  "$PYTHON_BIN" -m pytest \
    tests/test_schema_registry.py::TestPreflight::test_preflight_passes_with_valid_schemas \
    --tb=short -q 2>&1
) | tee "$PREFLOG"
PREFIGHT_EXIT=${PIPESTATUS[0]}

if [[ $PREFIGHT_EXIT -ne 0 ]]; then
  PREFIGHT_STATUS="FAIL"
  PREFIGHT_DETAIL=$(grep -E "FAILED|AssertionError" "$PREFLOG" 2>/dev/null \
    | head -3 | tr '\n' ' ' | sed 's/"/\\"/g')
  echo "[J4] WARNING: preflight failed — see $PREFLOG"
fi

if [[ "$PREFLIGHT_ONLY" == "true" ]]; then
  echo "[J4] Preflight-only mode, exiting."
  exit $PREFIGHT_EXIT
fi

# ---------------------------------------------------------------------------
# Full test suite — always run from workspace root, always emit artifact
# ---------------------------------------------------------------------------
echo "[J4] Running full test suite (from workspace root)..."
SUITE_EXIT=0
SUITE_OUTPUT=$(
  cd "$WORKSPACE_ROOT"
  "$PYTHON_BIN" -m pytest --tb=no -q 2>&1
) || SUITE_EXIT=$?

# ---------------------------------------------------------------------------
# Extract counts via Python (BSD grep has no -P; avoid regex repetition issues)
# ---------------------------------------------------------------------------
EXTRACT_SCRIPT=$(cat << 'PYEOF'
import os, sys, re, json
raw = sys.stdin.read()
exit_code = int(os.environ.get("J4_SUITE_EXIT", "0"))
# match "N passed" or "N passed, N failed" etc.
m_passed = re.search(r'(\d+) passed', raw)
m_failed = re.search(r'(\d+) failed', raw)
m_errors = re.search(r'(\d+) error', raw)
m_wall   = re.search(r'(\d+\.\d+)s$', raw, re.M)
m_collected = re.search(r'(\d+) selected', raw)
passed   = int(m_passed.group(1))   if m_passed   else 0
failed   = int(m_failed.group(1))   if m_failed   else 0
errors   = int(m_errors.group(1))  if m_errors   else 0
wall     = m_wall.group(1)          if m_wall     else "0.00"
collected = int(m_collected.group(1)) if m_collected else 0
# status (hardened): if pytest failed but counters are absent, force RED
if exit_code != 0 and failed == 0 and errors == 0:
    status = "RED"
elif failed == 0 and errors == 0:
    status = "GREEN"
elif (failed > 0 and failed <= 5) or (errors > 0 and errors <= 3):
    status = "AMBER"
else:
    status = "RED"
# summary lines
summary_lines = re.findall(r'^(FAILED|PASSED|ERROR|=.*=.*=.*=)', raw, re.M)
summary = " ".join(summary_lines[-3:]) if summary_lines else ""
if exit_code != 0 and not summary:
    summary = f"pytest exit code {exit_code} (no parseable failure summary)"
# module counts
module_lines = re.findall(r'^(\d+)\s+(\S.*?)\s*$', raw, re.M)
modules = {}
for cnt, name in module_lines:
    name = name.strip()
    if name and "::" in name:
        mod = name.split("::")[0]
        modules[mod] = modules.get(mod, 0) + int(cnt)
result = {
    "exit_code": exit_code,
    "passed": passed,
    "failed": failed,
    "errors": errors,
    "collected": collected,
    "wall_clock": wall,
    "status": status,
    "summary": summary,
    "modules": modules,
}
print(json.dumps(result))
PYEOF
)

EXTRACTED=$(echo "$SUITE_OUTPUT" | J4_SUITE_EXIT="$SUITE_EXIT" "$PYTHON_BIN" -c "$EXTRACT_SCRIPT")

TOTAL_EXIT_CODE=$(echo "$EXTRACTED" | "$PYTHON_BIN" -c "import sys,json; d=json.load(sys.stdin); print(d['exit_code'])")
TOTAL_PASSED=$(echo "$EXTRACTED" | "$PYTHON_BIN" -c "import sys,json; d=json.load(sys.stdin); print(d['passed'])")
TOTAL_FAILED=$(echo "$EXTRACTED" | "$PYTHON_BIN" -c "import sys,json; d=json.load(sys.stdin); print(d['failed'])")
TOTAL_ERRORS=$(echo "$EXTRACTED" | "$PYTHON_BIN" -c "import sys,json; d=json.load(sys.stdin); print(d['errors'])")
TOTAL_COLLECTED=$(echo "$EXTRACTED" | "$PYTHON_BIN" -c "import sys,json; d=json.load(sys.stdin); print(d['collected'])")
WALL_CLOCK=$(echo "$EXTRACTED" | "$PYTHON_BIN" -c "import sys,json; d=json.load(sys.stdin); print(d['wall_clock'])")
SUITE_STATUS=$(echo "$EXTRACTED" | "$PYTHON_BIN" -c "import sys,json; d=json.load(sys.stdin); print(d['status'])")
SUITE_SUMMARY=$(echo "$EXTRACTED" | "$PYTHON_BIN" -c "import sys,json; d=json.load(sys.stdin); print(d['summary'])")

if [[ "$TOTAL_EXIT_CODE" -ne 0 && "$TOTAL_FAILED" -eq 0 && "$TOTAL_ERRORS" -eq 0 ]]; then
  echo "[J4] Validation guard: pytest exited $TOTAL_EXIT_CODE without parseable failure counters; forcing RED"
fi

echo "[J4] Suite complete: ${TOTAL_PASSED} passed, ${TOTAL_FAILED} failed, ${TOTAL_ERRORS} errors in ${WALL_CLOCK}s"
echo "[J4] Suite status: $SUITE_STATUS"

# ---------------------------------------------------------------------------
# Write JSON artifact — always, even if failures occurred
# ---------------------------------------------------------------------------
mkdir -p "$(dirname "$REPORT_PATH")"

TIMESTAMP=$("$PYTHON_BIN" -c "from datetime import datetime,timezone; print(datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ'))")
PYTEST_VERSION=$("$PYTHON_BIN" -m pytest --version 2>&1 | head -1 || echo "unknown")
PYTHON_VERSION=$("$PYTHON_BIN" --version 2>&1 | head -1 || echo "unknown")

# Build modules block
PYTHON_BIN="$PYTHON_BIN" "$PYTHON_BIN" -c "
import sys, json
d = json.load(sys.stdin)
lines = []
for mod, cnt in sorted(d.get('modules', {}).items(), key=lambda x: -x[1]):
    lines.append(f'      \"{mod}\": {cnt}')
if not lines:
    print('    \"_note\": \"no module data collected\"')
else:
    print(',\n'.join(lines))
" <<< "$EXTRACTED" > "${ORTUS_ROOT}/tmp/j4_modules.txt" || true

MODULE_BLOCK=$(cat "${ORTUS_ROOT}/tmp/j4_modules.txt" 2>/dev/null || echo '    "_note": "no module data collected"')

# Escape for JSON
SUITE_SUMMARY_ESCAPED=$(echo "$SUITE_SUMMARY" | sed 's/\\/\\\\/g; s/"/\\"/g')
PYTEST_VERSION_ESCAPED=$(echo "$PYTEST_VERSION" | sed 's/"/\\"/g')
PYTHON_VERSION_ESCAPED=$(echo "$PYTHON_VERSION" | sed 's/"/\\"/g')

cat > "$REPORT_PATH" << EOF
{
  "artifact": "J4_HEALTH_REPORT",
  "generated_at": "$TIMESTAMP",
  "generator": "ortus/scripts/j4_health_report.sh",
  "preflight": {
    "status": "$PREFIGHT_STATUS",
    "detail": "$PREFIGHT_DETAIL",
    "test": "test_preflight_passes_with_valid_schemas"
  },
  "suite": {
    "status": "$SUITE_STATUS",
    "exit_code": ${TOTAL_EXIT_CODE:-0},
    "passed": ${TOTAL_PASSED:-0},
    "failed": ${TOTAL_FAILED:-0},
    "errors": ${TOTAL_ERRORS:-0},
    "collected": ${TOTAL_COLLECTED:-0},
    "wall_clock_s": "${WALL_CLOCK}",
    "pytest_version": "${PYTEST_VERSION_ESCAPED}",
    "python_version": "${PYTHON_VERSION_ESCAPED}",
    "summary": "${SUITE_SUMMARY_ESCAPED}"
  },
  "modules": {
${MODULE_BLOCK}
  }
}
EOF

echo "[J4] Report written to: $REPORT_PATH"
echo "[J4] Done."

# Exit with suite status so CI can detect RED
if [[ "$SUITE_STATUS" == "RED" ]]; then
  exit 1
fi
