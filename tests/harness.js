// tests/harness.js
// Tiny zero-dependency test runner shared by `node tests/run-tests.mjs` and
// the in-browser self-test panel. No Node-only APIs here.

function formatValue(value) {
  if (typeof value === 'string') return JSON.stringify(value.length > 120 ? value.slice(0, 120) + '…' : value);
  if (value instanceof Error) return value.stack || value.message;
  try {
    return JSON.stringify(value);
  } catch {
    return String(value);
  }
}

export function deepEqual(a, b) {
  if (Object.is(a, b)) return true;
  if (typeof a !== typeof b) return false;
  if (Array.isArray(a) || Array.isArray(b)) {
    if (!Array.isArray(a) || !Array.isArray(b) || a.length !== b.length) return false;
    return a.every((x, i) => deepEqual(x, b[i]));
  }
  if (a && b && typeof a === 'object') {
    const ka = Object.keys(a);
    const kb = Object.keys(b);
    if (ka.length !== kb.length) return false;
    return ka.every((k) => Object.prototype.hasOwnProperty.call(b, k) && deepEqual(a[k], b[k]));
  }
  return false;
}

export function createAssert() {
  return {
    ok(cond, message) {
      if (!cond) throw new Error(message || 'expected truthy value');
    },
    notOk(cond, message) {
      if (cond) throw new Error(message || 'expected falsy value');
    },
    eq(actual, expected, message) {
      if (!Object.is(actual, expected)) {
        throw new Error(`${message || 'eq'}: expected ${formatValue(expected)}, got ${formatValue(actual)}`);
      }
    },
    deepEq(actual, expected, message) {
      if (!deepEqual(actual, expected)) {
        throw new Error(`${message || 'deepEq'}:\n  expected ${formatValue(expected)}\n  actual   ${formatValue(actual)}`);
      }
    },
    throws(fn, message) {
      try {
        fn();
      } catch (err) {
        return err;
      }
      throw new Error(message || 'expected function to throw');
    },
    async rejects(fn, message) {
      try {
        await fn();
      } catch (err) {
        return err;
      }
      throw new Error(message || 'expected async function to reject');
    },
  };
}

export function createHarness() {
  const tests = [];
  const assert = createAssert();
  return {
    test(name, fn) {
      tests.push({ name, fn });
    },
    assert,
    get tests() {
      return tests;
    },
    async run() {
      const results = [];
      for (const t of tests) {
        const started = typeof performance !== 'undefined' ? performance.now() : Date.now();
        try {
          await t.fn(assert);
          const ended = typeof performance !== 'undefined' ? performance.now() : Date.now();
          results.push({ name: t.name, ok: true, ms: Math.round((ended - started) * 100) / 100 });
        } catch (err) {
          const ended = typeof performance !== 'undefined' ? performance.now() : Date.now();
          results.push({
            name: t.name,
            ok: false,
            ms: Math.round((ended - started) * 100) / 100,
            error: err && err.message ? err.message : String(err),
            stack: err && err.stack ? String(err.stack) : undefined,
          });
        }
      }
      const passed = results.filter((r) => r.ok).length;
      return { results, passed, failed: results.length - passed, total: results.length };
    },
  };
}
