/**
 * 零依赖的最小测试框架，Node 与浏览器共用同一套用例注册方式。
 */

export function createHarness() {
  /** @type {Array<{group:string,name:string,fn:Function}>} */
  const tests = [];
  let group = '默认';

  return {
    group(name) {
      group = name;
    },
    test(name, fn) {
      tests.push({ group, name, fn });
    },
    async run() {
      const results = [];
      for (const t of tests) {
        const started = Date.now();
        try {
          await t.fn();
          results.push({ group: t.group, name: t.name, ok: true, ms: Date.now() - started });
        } catch (err) {
          results.push({
            group: t.group,
            name: t.name,
            ok: false,
            ms: Date.now() - started,
            error: err && err.stack ? String(err.stack) : String(err),
          });
        }
      }
      const passed = results.filter((r) => r.ok).length;
      return {
        total: results.length,
        passed,
        failed: results.length - passed,
        ok: results.every((r) => r.ok),
        results,
      };
    },
  };
}

export class AssertionError extends Error {
  constructor(message) {
    super(message);
    this.name = 'AssertionError';
  }
}

export function ok(condition, message = '期望条件为真') {
  if (!condition) throw new AssertionError(message);
}

export function eq(actual, expected, message) {
  if (!Object.is(actual, expected)) {
    throw new AssertionError(
      `${message || '相等断言失败'}：期望 ${formatValue(expected)}，实际 ${formatValue(actual)}`,
    );
  }
}

export function notEq(actual, expected, message) {
  if (Object.is(actual, expected)) {
    throw new AssertionError(`${message || '不相等断言失败'}：值为 ${formatValue(actual)}`);
  }
}

export function sameBytes(actual, expected, message) {
  if (!(actual && expected && actual.length === expected.length)) {
    throw new AssertionError(
      `${message || '逐字节相等断言失败'}：长度 ${actual && actual.length} !== ${expected && expected.length}`,
    );
  }
  for (let i = 0; i < expected.length; i += 1) {
    if (actual[i] !== expected[i]) {
      throw new AssertionError(
        `${message || '逐字节相等断言失败'}：第 ${i} 字节期望 0x${expected[i].toString(16)}，实际 0x${actual[i].toString(16)}`,
      );
    }
  }
}

export async function rejects(promiseOrFn, message) {
  try {
    if (typeof promiseOrFn === 'function') await promiseOrFn();
    else await promiseOrFn;
  } catch (err) {
    return err;
  }
  throw new AssertionError(message || '期望抛错但没有抛错');
}

function formatValue(value) {
  if (typeof value === 'string') return JSON.stringify(value);
  if (value instanceof Uint8Array) return `Uint8Array(${value.length})`;
  if (value && typeof value === 'object') {
    try {
      return JSON.stringify(value);
    } catch {
      return String(value);
    }
  }
  return String(value);
}
