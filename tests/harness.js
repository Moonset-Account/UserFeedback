/* 极简零依赖测试框架（浏览器环境）。 */
(function (global) {
  'use strict';

  const tests = [];
  let current = null;

  function test(name, fn) {
    tests.push({ name: name, fn: fn });
  }

  function ok(cond, message) {
    if (!cond) {
      throw new Error(message || '断言失败：期望真值');
    }
  }

  function eq(actual, expected, message) {
    if (actual !== expected) {
      throw new Error(
        (message || '断言失败') +
        ' — 期望 ' + JSON.stringify(expected) +
        '，实际 ' + JSON.stringify(actual)
      );
    }
  }

  function deepEq(actual, expected, message) {
    const a = JSON.stringify(actual);
    const e = JSON.stringify(expected);
    if (a !== e) {
      throw new Error(
        (message || '深度断言失败') + ' — 期望 ' + e + '，实际 ' + a
      );
    }
  }

  function le(actual, limit, message) {
    if (!(actual <= limit)) {
      throw new Error((message || '上限断言失败') +
        ' — 期望 ≤ ' + limit + '，实际 ' + actual);
    }
  }

  function ge(actual, limit, message) {
    if (!(actual >= limit)) {
      throw new Error((message || '下限断言失败') +
        ' — 期望 ≥ ' + limit + '，实际 ' + actual);
    }
  }

  async function flush(ticks) {
    const n = ticks === undefined ? 2 : ticks;
    for (let i = 0; i < n; i++) {
      // 让 MutationObserver 回调（微任务）有机会执行
      await Promise.resolve();
    }
  }

  async function run() {
    const results = [];
    let passed = 0;
    for (const t of tests) {
      current = t;
      const started = Date.now();
      try {
        await t.fn();
        results.push({ name: t.name, ok: true, ms: Date.now() - started });
        passed++;
      } catch (err) {
        results.push({
          name: t.name,
          ok: false,
          ms: Date.now() - started,
          error: err && err.message ? err.message : String(err)
        });
      }
    }
    return { results: results, passed: passed, total: tests.length };
  }

  global.TestHarness = {
    test: test,
    ok: ok,
    eq: eq,
    deepEq: deepEq,
    le: le,
    ge: ge,
    flush: flush,
    run: run
  };
})(window);
