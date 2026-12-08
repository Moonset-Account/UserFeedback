/* 浏览器测试页运行器：执行 tests/cases.js（与 Node 运行器共用同一份用例）。 */
import { runCases, cases } from './cases.js';

const listEl = document.getElementById('test-list');
const summaryEl = document.getElementById('summary');
const metaEl = document.getElementById('test-meta');

function render() {
  const started = performance.now();
  const results = runCases();
  const elapsed = (performance.now() - started).toFixed(1);
  const passed = results.filter((r) => r.ok).length;
  const failed = results.length - passed;

  metaEl.textContent = `共 ${cases.length} 项用例 · 执行耗时 ${elapsed}ms · 与 tests/run-node.mjs 使用同一份 cases.js`;

  listEl.innerHTML = '';
  for (const r of results) {
    const li = document.createElement('li');
    li.className = r.ok ? 'pass' : 'fail';
    const name = document.createElement('div');
    name.className = 't-name';
    name.textContent = `${r.ok ? '✓' : '✕'} ${r.name}`;
    li.appendChild(name);
    if (!r.ok && r.error) {
      const err = document.createElement('div');
      err.className = 't-err';
      err.textContent = r.error;
      li.appendChild(err);
    }
    listEl.appendChild(li);
  }

  if (failed === 0) {
    summaryEl.className = 'test-summary all-pass';
    summaryEl.id = 'summary-text';
    summaryEl.textContent = `全部通过：${passed}/${results.length} 项（三阶段写事务预算、129 对照、双入口一致性等验收断言均成立）`;
    document.title = `测试全部通过 ${passed}/${results.length}`;
  } else {
    summaryEl.className = 'test-summary has-fail';
    summaryEl.id = 'summary-text';
    summaryEl.textContent = `存在失败：${passed} 通过 / ${failed} 失败 / 共 ${results.length} 项`;
    document.title = `测试失败 ${failed} 项`;
  }
  return { passed, failed, total: results.length };
}

document.getElementById('btn-rerun').addEventListener('click', render);
render();
