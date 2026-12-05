// tests/run-all.mjs
//
// Compatibility runner for runtimes without the built-in test runner
// (Node 16 in this sandbox).  Imports every *.test.mjs file so their tests
// register with the local shim, then executes them.  On Node 24 use the
// supported command instead:
//
//   node --test tests/*.test.mjs

import { readdirSync } from 'node:fs';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { dirname, join } from 'node:path';
import { runShim, isNative } from './test-harness.mjs';

if (isNative) {
  console.error('Native node:test detected. Run: node --test tests/*.test.mjs');
  process.exit(1);
}

const here = dirname(fileURLToPath(import.meta.url));
const entries = readdirSync(here)
  .filter((name) => name.endsWith('.test.mjs'))
  .sort();

for (const name of entries) {
  await import(pathToFileURL(join(here, name)).href);
}

const { failed } = await runShim();
process.exit(failed === 0 ? 0 : 1);
