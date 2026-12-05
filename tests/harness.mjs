/**
 * Minimal test facade used by tests/*.test.mjs.
 *
 * - On Node >= 18 (the task targets Node.js 24.15.0) it delegates every
 *   `test`/`describe` call to the built-in `node:test` runner, so the required
 *   command `node --test tests/*.test.mjs` produces the standard runner output.
 * - On older runtimes without `node:test` (this sandbox shell only exposes
 *   Node 16.13.0 on PATH) it registers tests and `runLocal()` executes them
 *   with the real `node:assert/strict` assertions, giving direct execution
 *   evidence from the very same test files.
 *
 * No dependencies, no network.
 */

let nodeTest = null;
try {
  nodeTest = await import('node:test');
} catch {
  nodeTest = null;
}

const localTests = [];
const suiteStack = [];

export function describe(name, fn) {
  if (nodeTest && typeof nodeTest.describe === 'function') {
    return nodeTest.describe(name, fn);
  }
  suiteStack.push(String(name));
  try {
    return fn();
  } finally {
    suiteStack.pop();
  }
}

export function test(name, fn) {
  if (nodeTest && typeof nodeTest.test === 'function') {
    return nodeTest.test(name, fn);
  }
  const fullName = suiteStack.length > 0 ? `${suiteStack.join(' > ')} > ${name}` : String(name);
  localTests.push({ name: fullName, fn });
}

export const it = test;

export function before(fn) {
  if (nodeTest && typeof nodeTest.before === 'function') return nodeTest.before(fn);
  return fn();
}

export function after(fn) {
  if (nodeTest && typeof nodeTest.after === 'function') return nodeTest.after(fn);
  return fn();
}

/**
 * Execute all registered tests on the fallback runner. No-op when the real
 * node:test runner is active (it owns execution). Sets process.exitCode on
 * failure and prints a compact TAP-like summary.
 */
export async function runLocal() {
  if (nodeTest && typeof nodeTest.test === 'function') return;
  let pass = 0;
  let fail = 0;
  const failures = [];
  for (const t of localTests) {
    try {
      await t.fn();
      pass += 1;
      console.log(`ok - ${t.name}`);
    } catch (err) {
      fail += 1;
      failures.push({ name: t.name, err });
      console.error(`not ok - ${t.name}`);
      console.error(err && err.stack ? err.stack : String(err));
    }
  }
  console.log(`\n# local runner: ${pass + fail} tests, ${pass} pass, ${fail} fail`);
  if (fail > 0) {
    process.exitCode = 1;
  }
}
