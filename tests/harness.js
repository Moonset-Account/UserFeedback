// 极简零依赖测试框架：Node 入口与浏览器 tests.html 共用。
// 测试函数可以是同步或 async；断言失败抛错即记为失败。

export function createHarness() {
  const tests = [];

  function test(name, fn) {
    tests.push({ name, fn });
  }

  async function run() {
    const results = [];
    for (const t of tests) {
      const started = Date.now();
      try {
        await t.fn();
        results.push({ name: t.name, ok: true, ms: Date.now() - started });
      } catch (err) {
        results.push({
          name: t.name,
          ok: false,
          ms: Date.now() - started,
          error: err && err.stack ? err.stack : String(err),
        });
      }
    }
    return results;
  }

  return { test, run, tests };
}

export function assert(condition, message) {
  if (!condition) throw new Error(message || 'assert(condition) 失败');
}

export function eq(actual, expected, message) {
  if (!Object.is(actual, expected)) {
    throw new Error(`${message || 'eq'}：期望 ${JSON.stringify(expected)}，实际 ${JSON.stringify(actual)}`);
  }
}

export function deepEqual(actual, expected, message) {
  const a = JSON.stringify(actual);
  const e = JSON.stringify(expected);
  if (a !== e) {
    throw new Error(`${message || 'deepEqual'}：期望 ${e}，实际 ${a}`);
  }
}

export function throws(fn, message) {
  let threw = false;
  try {
    fn();
  } catch (err) {
    threw = true;
  }
  if (!threw) throw new Error(message || '期望函数抛错，但没有');
}

/** 运行结果汇总并以文本输出（Node 用），返回退出码。 */
export function reportToConsole(results) {
  let failed = 0;
  for (const r of results) {
    if (r.ok) {
      process.stdout.write(`  ✓ ${r.name} (${r.ms}ms)\n`);
    } else {
      failed += 1;
      process.stdout.write(`  ✗ ${r.name}\n${indent(r.error)}\n`);
    }
  }
  const passed = results.length - failed;
  process.stdout.write(`\n测试结果：${passed}/${results.length} 通过`);
  if (failed) process.stdout.write(`，${failed} 失败\n`);
  else process.stdout.write('，全部通过 ✅\n');
  return failed === 0 ? 0 : 1;
}

function indent(text) {
  return String(text).split('\n').map((line) => `      ${line}`).join('\n');
}
