/**
 * 极简零依赖测试框架（同时可在 Node ESM 与浏览器中运行）。
 * 用法：
 *   const h = createHarness();
 *   registerSuite(h);
 *   const report = await h.run();
 */

export function createHarness() {
  const tests = [];

  function test(name, fn) {
    tests.push({ name, fn });
  }

  function fmt(value) {
    if (typeof value === 'string') return JSON.stringify(value);
    if (value instanceof Error) return value.message;
    try {
      return JSON.stringify(value);
    } catch {
      return String(value);
    }
  }

  const assert = {
    ok(condition, message) {
      if (!condition) throw new Error(message || '断言失败：期望真值');
    },
    equal(actual, expected, message) {
      if (!Object.is(actual, expected)) {
        throw new Error(
          `${message || 'equal 断言失败'}：期望 ${fmt(expected)}，实际 ${fmt(actual)}`
        );
      }
    },
    deepEqual(actual, expected, message) {
      const a = fmt(actual);
      const e = fmt(expected);
      if (a !== e) {
        throw new Error(`${message || 'deepEqual 断言失败'}：期望 ${e}，实际 ${a}`);
      }
    },
    throws(fn, matcher, message) {
      let thrown = null;
      try {
        fn();
      } catch (err) {
        thrown = err;
      }
      if (!thrown) throw new Error(message || '期望函数抛出异常，但没有抛出');
      if (matcher) {
        const text = thrown.message || String(thrown);
        const ok =
          matcher instanceof RegExp ? matcher.test(text) : text.includes(String(matcher));
        if (!ok) {
          throw new Error(
            `${message || 'throws 断言失败'}：异常信息 ${fmt(text)} 不匹配 ${fmt(matcher)}`
          );
        }
      }
    },
  };

  async function run() {
    const results = [];
    let pass = 0;
    let fail = 0;
    for (const t of tests) {
      const started = Date.now();
      try {
        await t.fn(assert);
        pass += 1;
        results.push({ name: t.name, ok: true, ms: Date.now() - started });
      } catch (err) {
        fail += 1;
        results.push({
          name: t.name,
          ok: false,
          ms: Date.now() - started,
          error: (err && err.message) || String(err),
          stack: err && err.stack ? String(err.stack) : '',
        });
      }
    }
    return { results, pass, fail, total: tests.length };
  }

  return { tests, test, assert, run };
}
