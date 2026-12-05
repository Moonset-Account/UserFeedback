// tests/_shim/node-test.mjs
//
// Minimal offline compatibility shim for `node:test`, used only when the
// runtime has no built-in test runner (the sandbox here ships Node 16).
// On Node >= 18 (and the required Node 24.15.0) the test files import the
// real `node:test` via `./test-harness.mjs` and this file is unused.
//
// Supported surface: test(name, fn), describe(name, fn), it(name, fn),
// plus a small assert wrapper re-exporting node's strict assertion API.

import assert from 'node:assert/strict';

const rootSuite = { name: '', tests: [], children: [] };
const stack = [rootSuite];

export function describe(name, fn) {
  const suite = { name, tests: [], children: [] };
  stack[stack.length - 1].children.push(suite);
  stack.push(suite);
  fn();
  stack.pop();
}

export function test(name, fn) {
  stack[stack.length - 1].tests.push({ name, fn });
}

export const it = test;

export async function run() {
  let passed = 0;
  let failed = 0;
  const failures = [];

  async function runSuite(suite, prefix) {
    const label = prefix ? `${prefix} > ${suite.name}` : suite.name;
    for (const t of suite.tests) {
      const fullName = label ? `${label} > ${t.name}` : t.name;
      try {
        await t.fn();
        passed += 1;
        console.log(`ok - ${fullName}`);
      } catch (err) {
        failed += 1;
        failures.push({ fullName, err });
        console.log(`not ok - ${fullName}`);
      }
    }
    for (const child of suite.children) {
      await runSuite(child, label);
    }
  }

  await runSuite(rootSuite, '');
  console.log(`\n# tests ${passed + failed}`);
  console.log(`# pass ${passed}`);
  console.log(`# fail ${failed}`);
  for (const { fullName, err } of failures) {
    console.log(`\nFAILURE: ${fullName}`);
    console.log(err && err.stack ? err.stack : String(err));
  }
  return { passed, failed };
}

export { assert };
export default { test, describe, it, run, assert };
