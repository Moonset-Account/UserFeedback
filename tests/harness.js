// 极小的通用测试套件：Node 与浏览器共用，不依赖 node:assert（浏览器页面也能 import）。
// 每个用例是 async 函数；断言失败抛出带消息的 Error，由套件捕获并记录。

export function createHarness() {
  const results = [];

  function ok(condition, message = '期望条件为真') {
    if (!condition) throw new Error(message);
  }

  function eq(actual, expected, message) {
    if (!Object.is(actual, expected)) {
      throw new Error(
        `${message ?? '相等断言失败'}：期望 ${JSON.stringify(expected)}，实际 ${JSON.stringify(actual)}`,
      );
    }
  }

  function deepEq(actual, expected, message) {
    const a = JSON.stringify(actual);
    const e = JSON.stringify(expected);
    if (a !== e) {
      throw new Error(`${message ?? '深度相等断言失败'}：\n  期望 ${e}\n  实际 ${a}`);
    }
  }

  async function throws(fn, ErrorClass, message) {
    let caught = null;
    try {
      await fn();
    } catch (err) {
      caught = err;
    }
    if (!caught) throw new Error(message ?? '期望函数抛出异常，但没有抛出');
    if (ErrorClass && !(caught instanceof ErrorClass) && caught.name !== ErrorClass.name) {
      throw new Error(`${message ?? '异常类型不符'}：期望 ${ErrorClass.name}，实际 ${caught.name}: ${caught.message}`);
    }
    return caught;
  }

  async function test(name, fn) {
    const record = { name, status: 'passed', error: null, ms: 0 };
    const started = Date.now();
    try {
      await fn();
    } catch (err) {
      record.status = 'failed';
      record.error = err && err.stack ? err.stack : String(err);
    }
    record.ms = Date.now() - started;
    results.push(record);
    return record;
  }

  function summary() {
    const passed = results.filter((r) => r.status === 'passed').length;
    const failed = results.length - passed;
    return { total: results.length, passed, failed, results };
  }

  function textReport() {
    const lines = [];
    for (const r of results) {
      lines.push(`${r.status === 'passed' ? 'PASS' : 'FAIL'}  ${r.name} (${r.ms}ms)`);
      if (r.status === 'failed' && r.error) lines.push(`       ${r.error.split('\n').join('\n       ')}`);
    }
    const s = summary();
    lines.push('');
    lines.push(`合计 ${s.total} 项：通过 ${s.passed}，失败 ${s.failed}`);
    return lines.join('\n');
  }

  return { results, test, ok, eq, deepEq, throws, summary, textReport };
}
