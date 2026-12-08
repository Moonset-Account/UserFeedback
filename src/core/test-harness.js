// 极简、零依赖、同构的测试注册表与断言。
// 同一份核心测试既可以在 Node 中运行（tests/node-tests.mjs），
// 也可以在浏览器测试页中运行（tests/browser-tests.js）。

export function createHarness() {
  const registered = [];

  function test(name, fn) {
    registered.push({ name, fn });
  }

  const assert = {
    ok(condition, message) {
      if (!condition) throw new Error(message || '期望真值，实际为假值');
    },
    equal(actual, expected, message) {
      if (!Object.is(actual, expected)) {
        throw new Error(
          `${message || '相等断言失败'}：期望 ${formatValue(expected)}，实际 ${formatValue(actual)}`
        );
      }
    },
    notEqual(actual, expected, message) {
      if (Object.is(actual, expected)) {
        throw new Error(`${message || '不相等断言失败'}：值同为 ${formatValue(actual)}`);
      }
    },
    deepEqual(actual, expected, message) {
      const a = JSON.stringify(actual);
      const e = JSON.stringify(expected);
      if (a !== e) {
        throw new Error(
          `${message || '深度相等断言失败'}：\n  期望 ${e}\n  实际 ${a}`
        );
      }
    },
    match(value, regexp, message) {
      if (!regexp.test(String(value))) {
        throw new Error(`${message || '正则匹配失败'}：${formatValue(value)} 不匹配 ${regexp}`);
      }
    },
    async rejects(promise, message) {
      let threw = null;
      try {
        await promise;
      } catch (err) {
        threw = err;
      }
      if (!threw) throw new Error(message || '期望 Promise reject，但它成功了');
      return threw;
    },
  };

  async function run(options = {}) {
    const results = [];
    let pass = 0;
    for (const t of registered) {
      const started = Date.now();
      try {
        await t.fn(assert);
        pass += 1;
        const record = { name: t.name, status: 'pass', durationMs: Date.now() - started };
        results.push(record);
        options.onTest?.(record);
      } catch (err) {
        const record = {
          name: t.name,
          status: 'fail',
          durationMs: Date.now() - started,
          error: err && err.stack ? err.stack : String(err),
          message: err && err.message ? err.message : String(err),
        };
        results.push(record);
        options.onTest?.(record);
      }
    }
    return {
      total: registered.length,
      pass,
      fail: registered.length - pass,
      results,
      finishedAt: new Date().toISOString(),
    };
  }

  return { test, assert, run, get tests() { return registered; } };
}

function formatValue(value) {
  if (typeof value === 'string') return JSON.stringify(value);
  if (value && typeof value === 'object') {
    try {
      return JSON.stringify(value);
    } catch {
      return String(value);
    }
  }
  return String(value);
}
