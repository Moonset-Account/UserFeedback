// Minimal node:test-compatible surface used by the local offline shim.
// On Node 24 the tests import the real built-in module instead; this file
// only exists so the same test sources can execute under the sandbox's
// older Node runtime, which predates node:test.
const rootSuite = { name: '', tests: [], children: [], parent: null };
let current = rootSuite;

export function describe(name, fn) {
  const suite = { name, tests: [], children: [], parent: current };
  current.children.push(suite);
  const prev = current;
  current = suite;
  try {
    fn();
  } finally {
    current = prev;
  }
}

export function test(name, fn) {
  current.tests.push({ name, fn, suite: current });
}

export const it = test;
export const before = (fn) => fn();
export const after = (fn) => fn();
export const beforeEach = () => {};
export const afterEach = () => {};

export function collect() {
  const flat = [];
  const walk = (suite, prefix) => {
    for (const t of suite.tests) flat.push({ name: prefix + t.name, fn: t.fn });
    for (const c of suite.children) walk(c, prefix + c.name + ' > ');
  };
  walk(rootSuite, '');
  return flat;
}

export function reset() {
  rootSuite.tests.length = 0;
  rootSuite.children.length = 0;
  current = rootSuite;
}

export default { test, describe, it, before, after, beforeEach, afterEach };
