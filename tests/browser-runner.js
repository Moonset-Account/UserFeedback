/* 浏览器测试入口：内存后端用例 + IndexedDB 持久化用例 */

import { memoryTests, makeIDBTests, runSuite } from './tests.js';
import { createStore, esc } from '../src/ui-common.js';

function render(results) {
  const passed = results.filter((r) => r.ok).length;
  const box = document.getElementById('results');
  box.innerHTML = results.map((r) => `
    <div class="test-result ${r.ok ? 'pass' : 'fail'}">
      <div class="t-name">${r.ok ? '✅ PASS' : '❌ FAIL'} · ${esc(r.name)}</div>
      <div class="t-meta">耗时 ${r.ms.toFixed(1)} ms</div>
      ${r.ok ? '' : `<div class="t-err">${esc(r.error)}</div>`}
    </div>`).join('');
  const summary = document.getElementById('summary');
  summary.textContent = `${passed}/${results.length} 通过`;
  summary.className = passed === results.length ? 'ok' : 'bad';
}

async function main() {
  const idbTests = makeIDBTests(createStore);
  const all = [...memoryTests, ...idbTests];
  document.getElementById('results').innerHTML = '<p class="muted">运行中…</p>';
  const results = await runSuite(all);
  render(results);
  if (results.every((r) => r.ok)) console.info('全部测试通过', results);
  else console.error('存在失败用例', results);
}

document.getElementById('run-tests').addEventListener('click', () => {
  main().catch((e) => {
    document.getElementById('results').innerHTML =
      `<div class="test-result fail"><div class="t-err">测试框架错误：${esc(e.message)}</div></div>`;
  });
});
