// tests/test-harness.mjs
//
// Picks the real node:test runner when available (Node >= 18, including the
// required Node 24.15.0) and falls back to the local offline shim otherwise,
// so the exact same test files run in both environments without dependencies.

let api;
try {
  const mod = await import('node:test');
  const nodeAssert = await import('node:assert/strict');
  api = {
    test: mod.test,
    describe: mod.describe ?? mod.test,
    it: mod.it ?? mod.test,
    run: null,
    assert: nodeAssert.default,
    isNative: true,
  };
} catch {
  const shim = await import('./_shim/node-test.mjs');
  api = {
    test: shim.test,
    describe: shim.describe,
    it: shim.it,
    run: shim.run,
    assert: shim.assert,
    isNative: false,
  };
}

export const test = api.test;
export const describe = api.describe;
export const it = api.it;
export const assert = api.assert;
export const isNative = api.isNative;
export const runShim = api.run;
