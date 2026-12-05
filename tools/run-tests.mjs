// Offline test runner for runtimes that predate node:test.
// It loads every tests/*.test.mjs through the shim loader, executes the
// registered tests synchronously, and exits non-zero on any failure.
// On Node >= 18 prefer the canonical command: node --test tests/*.test.mjs
import { readdirSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

const here = dirname(fileURLToPath(import.meta.url));
const root = join(here, '..');
const testDir = join(root, 'tests');
const shimTest = pathToFileURL(join(here, 'shim', 'node-test.mjs')).href;

const files = readdirSync(testDir)
  .filter((f) => f.endsWith('.test.mjs'))
  .sort();

let total = 0;
let passed = 0;
const failures = [];

for (const file of files) {
  const { reset, collect } = await import(shimTest);
  reset();
  await import(pathToFileURL(join(testDir, file)).href);
  const tests = collect();
  for (const t of tests) {
    total += 1;
    try {
      await t.fn();
      passed += 1;
      console.log(`  ok - ${file} :: ${t.name}`);
    } catch (err) {
      failures.push({ file, name: t.name, err });
      console.log(`  not ok - ${file} :: ${t.name}`);
    }
  }
}

console.log('');
if (failures.length) {
  for (const f of failures) {
    console.log(`--- FAIL ${f.file} :: ${f.name}`);
    console.log(String(f.err && f.err.stack ? f.err.stack : f.err));
  }
}
console.log(`# tests ${total}`);
console.log(`# pass ${passed}`);
console.log(`# fail ${failures.length}`);
process.exitCode = failures.length ? 1 : 0;
