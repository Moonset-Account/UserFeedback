// 浏览器测试入口：注册共享核心套件 + 真实栈集成套件，渲染结果并暴露机器可读对象。

import { createHarness } from '../src/core/test-harness.js';
import { registerCoreTests } from './core-suite.js';
import { registerIntegrationTests } from './integration-suite.js';

const listEl = document.getElementById('test-list');
const badgeEl = document.getElementById('status-badge');
const countsEl = document.getElementById('counts');
const machineEl = document.getElementById('machine-result');

function escapeHtml(value) {
  return String(value)
    .replaceAll('&', '&amp;')
    .replaceAll('<', '&lt;')
    .replaceAll('>', '&gt;')
    .replaceAll('"', '&quot;');
}

function renderRecord(record) {
  const li = document.createElement('li');
  li.className = `case ${record.status}`;
  const status = document.createElement('span');
  status.className = 'status';
  status.textContent = record.status === 'pass' ? 'PASS' : 'FAIL';
  const name = document.createElement('div');
  name.className = 'name';
  name.textContent = record.name;
  const meta = document.createElement('div');
  meta.className = 'meta';
  meta.textContent = `${record.durationMs}ms`;
  li.append(status, name, meta);
  if (record.status === 'fail' && record.error) {
    const pre = document.createElement('pre');
    pre.className = 'error';
    pre.textContent = record.error;
    li.appendChild(pre);
  }
  listEl.appendChild(li);
}

const harness = createHarness();
registerCoreTests(harness);
registerIntegrationTests(harness);

// 尽早暴露一个“运行中”标记，供无头驱动轮询。
window.__LAB_TEST_RESULTS__ = { status: 'running', total: harness.tests.length, results: [] };

const result = await harness.run({
  onTest(record) {
    renderRecord(record);
    // 增量更新机器可读结果。
    window.__LAB_TEST_RESULTS__ = {
      status: 'running',
      total: resultTotal(),
      completed: window.__LAB_TEST_RESULTS__.results.length + 1,
      results: [...window.__LAB_TEST_RESULTS__.results, record],
    };
  },
});

function resultTotal() {
  return harness.tests.length;
}

const machine = {
  status: result.fail === 0 ? 'pass' : 'fail',
  total: result.total,
  pass: result.pass,
  fail: result.fail,
  finishedAt: result.finishedAt,
  results: result.results.map((r) => ({
    name: r.name,
    status: r.status,
    durationMs: r.durationMs,
    message: r.message || null,
  })),
};
window.__LAB_TEST_RESULTS__ = machine;
machineEl.textContent = JSON.stringify(machine, null, 2);

document.body.dataset.testStatus = machine.status;
badgeEl.className = `badge ${machine.status}`;
badgeEl.textContent = machine.status === 'pass' ? `全部通过 ${machine.pass}/${machine.total}` : `存在失败 ${machine.fail}/${machine.total}`;
countsEl.innerHTML = `<b>${machine.pass}</b> 通过 · <b>${machine.fail}</b> 失败 · 共 <b>${machine.total}</b> 项`;
document.title = machine.status === 'pass' ? `TESTS_PASS (${machine.pass}/${machine.total})` : `TESTS_FAIL (${machine.fail})`;

// 控制台同步输出，便于在 DevTools 与无头日志中核查。
const stylePass = 'color:#34d399;font-weight:bold';
const styleFail = 'color:#f87171;font-weight:bold';
for (const r of result.results) {
  if (r.status === 'pass') {
    console.log(`%c[PASS] ${r.name}`, stylePass);
  } else {
    console.error(`[FAIL] ${r.name}\n${r.error}`);
  }
}
console.log(`%c测试完成：${result.pass}/${result.total} 通过，${result.fail} 失败`, result.fail ? styleFail : stylePass);

// 通知可能的无头驱动 / 父页面。
window.dispatchEvent(new CustomEvent('lab-tests-complete', { detail: machine }));
