// web/selftest.js — 在真实浏览器中运行共享断言并渲染结果。
import { runChecks } from '../test/checks.js';

const output = document.getElementById('selftest-output');
const summary = document.getElementById('selftest-summary');
const reportBlock = document.getElementById('selftest-report');

function render(report) {
  const lines = [];
  for (const r of report.results) {
    lines.push(`${r.ok ? 'PASS' : 'FAIL'}  ${r.name}${r.detail ? `  — ${r.detail}` : ''}`);
    if (!r.ok) lines.push(`      ${String(r.error || '').split('\n').join('\n      ')}`);
  }
  lines.push('');
  lines.push(`总计 ${report.total}：通过 ${report.passed}，失败 ${report.failed}`);
  output.textContent = lines.join('\n');
  // 简单着色：按行重建为带 class 的文本节点容器。
  output.innerHTML = '';
  for (const r of report.results) {
    const line = document.createElement('div');
    line.className = r.ok ? 'line-pass' : 'line-fail';
    line.textContent = `${r.ok ? 'PASS' : 'FAIL'}  ${r.name}${r.detail ? `  — ${r.detail}` : ''}`;
    output.appendChild(line);
    if (!r.ok) {
      const err = document.createElement('div');
      err.className = 'line-fail';
      err.textContent = `      ${String(r.error || '').split('\n').join('\n      ')}`;
      output.appendChild(err);
    }
  }
  const tail = document.createElement('div');
  tail.textContent = `总计 ${report.total}：通过 ${report.passed}，失败 ${report.failed}`;
  tail.style.fontWeight = '800';
  output.appendChild(tail);

  const ok = report.failed === 0;
  summary.className = `selftest-summary ${ok ? 'ok' : 'fail'}`;
  summary.textContent = ok
    ? `全部通过 ✅ （${report.passed}/${report.total}，含 Worker 真机用例）`
    : `存在失败 ❌ （通过 ${report.passed}/${report.total}）`;
  document.documentElement.setAttribute('data-selftest', ok ? 'ok' : 'fail');
  reportBlock.textContent = JSON.stringify({
    ok,
    total: report.total,
    passed: report.passed,
    failed: report.failed,
    results: report.results,
  });
}

runChecks().then(render).catch((err) => {
  const report = { ok: false, total: 0, passed: 0, failed: 1, results: [{ name: 'runChecks 异常', ok: false, error: String(err && err.stack || err) }] };
  render(report);
});
