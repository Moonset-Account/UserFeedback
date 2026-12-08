#!/usr/bin/env bash
# Run the zero-dependency Node test suite.
# Usage: bash scripts/test.sh
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "${ROOT}"
if command -v node >/dev/null 2>&1; then
  exec node tests/run-tests.mjs
else
  echo "node not found (requires Node >= 16)" >&2
  exit 1
fi
