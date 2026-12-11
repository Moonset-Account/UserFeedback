#!/usr/bin/env node
import { spawnSync } from 'node:child_process';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

const root = dirname(dirname(fileURLToPath(import.meta.url)));
const node = process.execPath;

const steps = [
  {
    name: 'build public CSS',
    command: node,
    args: [join(root, 'scripts/build-public.mjs')]
  },
  {
    name: 'Node unit, boundary, and static server tests',
    command: node,
    args: ['--test', join(root, 'tests/unit.test.mjs'), join(root, 'tests/server.test.mjs')]
  },
  {
    name: 'Playwright browser differential matrix',
    command: node,
    args: [join(root, 'tests/browser-matrix.mjs')]
  }
];

let failed = false;
for (const step of steps) {
  console.log(`\n=== ${step.name} ===`);
  const result = spawnSync(step.command, step.args, {
    cwd: root,
    stdio: 'inherit',
    env: process.env,
    timeout: 120000
  });

  if (result.error) {
    console.error(`Could not start ${step.name}: ${result.error.message}`);
    failed = true;
    break;
  }
  if (result.status !== 0) {
    console.error(`${step.name} exited with status ${result.status}`);
    failed = true;
    break;
  }
}

if (failed) {
  console.error('\nVerification failed.');
  process.exit(1);
}
console.log('\nAll verification steps passed.');
