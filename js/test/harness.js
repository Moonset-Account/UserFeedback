// 零依赖的迷你测试夹具：浏览器 tests.html 与 Node 共享同一套用例定义。

export class AssertionError extends Error {
  constructor(message) {
    super(message);
    this.name = 'AssertionError';
  }
}

export function createAssertions() {
  const fail = (message) => {
    throw new AssertionError(message);
  };

  return {
    ok(condition, message = 'expected truthy value') {
      if (!condition) fail(message);
    },
    notOk(condition, message = 'expected falsy value') {
      if (condition) fail(message);
    },
    equal(actual, expected, message) {
      if (!Object.is(actual, expected)) {
        fail(`${message ?? 'equal'} — 期望 ${JSON.stringify(expected)}，实际 ${JSON.stringify(actual)}`);
      }
    },
    notEqual(actual, expected, message) {
      if (Object.is(actual, expected)) {
        fail(`${message ?? 'notEqual'} — 不应等于 ${JSON.stringify(expected)}`);
      }
    },
    approx(actual, expected, epsilon = 1e-9, message) {
      if (typeof actual !== 'number' || typeof expected !== 'number' || Math.abs(actual - expected) > epsilon) {
        fail(`${message ?? 'approx'} — 期望 ≈ ${expected}（±${epsilon}），实际 ${actual}`);
      }
    },
    deepEqual(actual, expected, message) {
      const a = JSON.stringify(actual);
      const e = JSON.stringify(expected);
      if (a !== e) {
        fail(`${message ?? 'deepEqual'} — 期望 ${e}，实际 ${a}`);
      }
    },
    throws(fn, expectedMessageIncludes) {
      try {
        fn();
      } catch (err) {
        if (expectedMessageIncludes && !String(err?.message ?? '').includes(expectedMessageIncludes)) {
          fail(`throws — 错误信息「${err?.message}」不包含「${expectedMessageIncludes}」`);
        }
        return err;
      }
      fail(`throws — 期望函数抛错，但没有抛出`);
    },
  };
}

/**
 * 顺序执行用例定义。
 * @param {Array<{group:string,name:string,fn:(A:ReturnType<createAssertions>)=>void|Promise<void>}>} defs
 */
export async function runSuites(defs, hooks = {}) {
  const results = [];
  let passed = 0;
  let failed = 0;
  const clock = () => (typeof performance !== 'undefined' && performance.now ? performance.now() : Date.now());

  for (const def of defs) {
    const started = clock();
    const record = { group: def.group, name: def.name, status: 'pass', error: null, ms: 0 };
    try {
      await def.fn(createAssertions());
      passed += 1;
    } catch (err) {
      failed += 1;
      record.status = 'fail';
      record.error = {
        message: err?.message ?? String(err),
        stack: err?.stack ?? null,
      };
    }
    record.ms = Math.round((clock() - started) * 100) / 100;
    results.push(record);
    if (hooks.onResult) hooks.onResult(record, results);
  }

  const summary = {
    total: defs.length,
    passed,
    failed,
    durationMs: Math.round(results.reduce((s, r) => s + r.ms, 0) * 100) / 100,
    results,
    finishedAt: new Date().toISOString(),
  };
  if (hooks.onFinish) hooks.onFinish(summary);
  return summary;
}
