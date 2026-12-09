/**
 * test-harness.js —— 零依赖浏览器测试小框架。
 * 测试结果同时渲染到页面并挂到 window.__TEST_RESULT__，
 * 供 test/cdp-browser-tests.mjs 在真实 Chrome 中以 CDP 读取。
 */

const suites = [];
let currentSuite = null;

export function describe(name, fn) {
  currentSuite = { name, tests: [] };
  suites.push(currentSuite);
  fn();
  currentSuite = null;
}

export function test(name, fn) {
  if (!currentSuite) throw new Error('test() 必须在 describe() 内调用');
  currentSuite.tests.push({ name, fn });
}

export const assert = {
  ok(value, message = '期望真值') {
    if (!value) throw new Error(message);
  },
  eq(actual, expected, message) {
    if (Object.is(actual, expected)) return;
    throw new Error(
      `${message ?? '相等断言失败'}：实际 ${JSON.stringify(actual)} !== 期望 ${JSON.stringify(expected)}`,
    );
  },
  deepEq(actual, expected, message) {
    const a = JSON.stringify(actual);
    const e = JSON.stringify(expected);
    if (a === e) return;
    throw new Error(`${message ?? '深相等断言失败'}：实际 ${a} !== 期望 ${e}`);
  },
  throws(fn, matcher, message) {
    let threw = false;
    let error;
    try {
      fn();
    } catch (e) {
      threw = true;
      error = e;
    }
    if (!threw) throw new Error(message ?? '期望函数抛错但未抛');
    if (matcher) {
      const matched = matcher instanceof RegExp
        ? matcher.test(error.message)
        : typeof matcher === 'function' && matcher(error);
      if (!matched) {
        throw new Error(`${message ?? '抛错内容不符'}：${error.message}`);
      }
    }
  },
};

function renderInitial(total) {
  const summary = document.getElementById('test-summary');
  const list = document.getElementById('test-results');
  if (summary) summary.textContent = `共 ${total} 项，运行中…`;
  if (list) list.innerHTML = '';
}

function renderResult(record) {
  const list = document.getElementById('test-results');
  if (!list) return;
  const li = document.createElement('li');
  li.className = `test-item test-item--${record.status}`;
  const head = document.createElement('div');
  head.className = 'test-item__head';
  head.textContent = `${record.status === 'pass' ? '✓' : '✗'} [${record.suite}] ${record.name}`;
  li.appendChild(head);
  if (record.error) {
    const pre = document.createElement('pre');
    pre.className = 'test-item__error';
    pre.textContent = record.error;
    li.appendChild(pre);
  }
  list.appendChild(li);
}

export async function runTests() {
  const all = suites.flatMap((s) => s.tests.map((t) => ({ ...t, suite: s.name })));
  renderInitial(all.length);

  const records = [];
  let passed = 0;
  let failed = 0;

  for (const t of all) {
    const record = { suite: t.suite, name: t.name, status: 'pass', error: null };
    try {
      await t.fn();
      passed += 1;
    } catch (error) {
      record.status = 'fail';
      record.error = error?.stack ? String(error.stack) : String(error);
      failed += 1;
    }
    records.push(record);
    renderResult(record);
    const summary = document.getElementById('test-summary');
    if (summary) {
      summary.textContent = `共 ${all.length} 项 · 通过 ${passed} · 失败 ${failed}`;
      summary.dataset.state = failed ? 'has-failure' : 'all-pass';
    }
  }

  const result = { total: all.length, passed, failed, records };
  window.__TEST_RESULT__ = result;
  const banner = document.getElementById('test-banner');
  if (banner) {
    banner.textContent = failed === 0
      ? `全部 ${all.length} 项测试通过`
      : `${failed}/${all.length} 项失败`;
    banner.className = `test-banner test-banner--${failed === 0 ? 'ok' : 'bad'}`;
  }
  return result;
}
