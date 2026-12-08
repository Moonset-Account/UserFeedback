// tests/harness.js —— 零依赖、可在 Node 与浏览器共用的最小测试框架。

export class TestAssertionError extends Error {
  constructor(message) {
    super(message);
    this.name = 'TestAssertionError';
  }
}

function fmt(value) {
  if (typeof value === 'string') return JSON.stringify(value.length > 80 ? `${value.slice(0, 80)}…` : value);
  if (value instanceof Uint8Array) return `Uint8Array(${value.length})`;
  try {
    return JSON.stringify(value) ?? String(value);
  } catch {
    return String(value);
  }
}

export const assert = {
  ok(condition, message = 'expected truthy') {
    if (!condition) throw new TestAssertionError(message);
  },
  notOk(condition, message = 'expected falsy') {
    if (condition) throw new TestAssertionError(message);
  },
  equal(actual, expected, message) {
    if (!Object.is(actual, expected)) {
      throw new TestAssertionError(`${message ?? 'equal'}: expected ${fmt(expected)}, got ${fmt(actual)}`);
    }
  },
  notEqual(actual, expected, message) {
    if (Object.is(actual, expected)) {
      throw new TestAssertionError(`${message ?? 'notEqual'}: both are ${fmt(actual)}`);
    }
  },
  deepEqual(actual, expected, message) {
    const a = JSON.stringify(actual);
    const b = JSON.stringify(expected);
    if (a !== b) {
      throw new TestAssertionError(`${message ?? 'deepEqual'}:\n  expected ${b}\n  got      ${a}`);
    }
  },
  throws(fn, message = 'expected function to throw') {
    try {
      fn();
    } catch (error) {
      return error;
    }
    throw new TestAssertionError(message);
  },
};

export function createRunner() {
  const tests = [];
  return {
    tests,
    test(name, fn) {
      tests.push({ name, fn });
    },
    async run({ onResult } = {}) {
      const results = [];
      let pass = 0;
      let fail = 0;
      const startedAt = (globalThis.performance?.now?.() ?? Date.now());
      for (const t of tests) {
        const start = Date.now();
        try {
          await t.fn();
          const durationMs = Date.now() - start;
          pass += 1;
          const result = { name: t.name, ok: true, durationMs };
          results.push(result);
          onResult?.(result);
        } catch (error) {
          const durationMs = Date.now() - start;
          fail += 1;
          const result = { name: t.name, ok: false, durationMs, error: error?.stack || String(error) };
          results.push(result);
          onResult?.(result);
        }
      }
      const durationMs = (globalThis.performance?.now?.() ?? Date.now()) - startedAt;
      return { results, pass, fail, total: tests.length, durationMs };
    },
  };
}
