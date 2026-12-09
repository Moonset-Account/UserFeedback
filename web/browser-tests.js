// 浏览器测试：复用 test/transport-cases.mjs 的同一套用例与断言，
// 仅把端口工厂换成原生 MessageChannel（真实浏览器消息端口）。

import { runAll } from '../test/transport-cases.mjs';

function makePorts() {
  const chA = new MessageChannel();
  const chB = new MessageChannel();
  return {
    sendPorts: { A: chA.port1, B: chB.port1 },
    recvPorts: { A: chA.port2, B: chB.port2 },
  };
}

const btn = document.getElementById('run-tests');
const summary = document.getElementById('test-summary');
const results = document.getElementById('test-results');

btn.addEventListener('click', async () => {
  btn.disabled = true;
  summary.textContent = '运行中…';
  results.innerHTML = '';

  const startedAt = performance.now();
  const r = await runAll(makePorts, (status, name, message) => {
    const row = document.createElement('div');
    row.className = `test-row ${status}`;
    const mark = document.createElement('strong');
    mark.textContent = status === 'pass' ? '✓' : '✗';
    const label = document.createElement('span');
    label.textContent = name;
    row.append(mark, label);
    if (message) {
      const msg = document.createElement('span');
      msg.className = 'msg';
      msg.textContent = message;
      row.appendChild(msg);
    }
    results.appendChild(row);
  });
  const elapsed = (performance.now() - startedAt).toFixed(0);

  summary.textContent = `结果：${r.passed}/${r.total} 通过，${r.failed} 失败，耗时 ${elapsed}ms`;
  summary.style.color = r.failed === 0 ? 'var(--ok)' : 'var(--bad)';
  btn.disabled = false;

  // 同时输出到控制台，便于无界面核验
  console.log(`[browser-tests] ${r.passed}/${r.total} passed`, r);
});
