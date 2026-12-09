// One-command local verification:
//   1. rebuild site/index.html from the canonical synthetic sample;
//   2. assert the 1554 -> 37 identifier budget;
//   3. run the source/structure, real-Chrome browser and performance tests.
//
// Everything is local and dependency-free; the browser tests drive the
// installed Chrome over CDP on 127.0.0.1.

import { spawnSync } from 'node:child_process';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

const here = dirname(fileURLToPath(import.meta.url));
const repoRoot = join(here, '..');
const nodeBin = process.execPath;

function step(label, args) {
  console.log(`\n=== ${label} ===`);
  const result = spawnSync(nodeBin, args, { cwd: repoRoot, stdio: 'inherit' });
  if (result.status !== 0) {
    console.error(`\n[checks] step failed: ${label} (exit ${result.status})`);
    process.exit(result.status ?? 1);
  }
}

step('build public HTML', [join(repoRoot, 'scripts', 'build-public.mjs')]);
step('identifier budget', [join(repoRoot, 'scripts', 'tools', 'measure-budget.mjs')]);
step(
  'node:test suite (source + real Chrome browser + performance)',
  [
    '--test',
    join(repoRoot, 'scripts', 'test', 'source.test.mjs'),
    join(repoRoot, 'scripts', 'test', 'browser.test.mjs'),
    join(repoRoot, 'scripts', 'test', 'perf.test.mjs'),
  ],
);

console.log('\n[checks] all verification steps passed.');
