#!/usr/bin/env bash
# One-command verification: static audit + Node model tests + real headless
# Chrome browser tests. No network access and no dependency installation.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

echo "======================================================================"
echo " Stamp alpha crop — full verification"
echo " workspace: $ROOT"
echo " node: $(node --version)"
echo "======================================================================"

echo
echo "[1/3] Static readback-budget audit"
node tools/static-audit.mjs

echo
echo "[2/3] Node pure-model tests"
node --test tests/model.test.mjs

echo
echo "[3/3] Headless Chrome browser tests (real Canvas2D pixels + app iframe)"
node tools/run-browser-tests.mjs

echo
echo "======================================================================"
echo " ALL CHECKS PASSED"
echo " - Open the app manually:  npm run serve  -> http://127.0.0.1:8123/index.html"
echo " - Open the test page:      http://127.0.0.1:8123/tests/browser-tests.html"
echo " - Machine-readable report: tests/.last-report.json (after browser run)"
echo "======================================================================"
