/**
 * 浏览器测试页运行器：执行共享套件并把结果渲染为可读列表。
 * 结果同时挂到 window.__FSYNC_RESULT__，标题写入汇总，便于无头核验。
 */
import { runChecks } from './suite.js';

function escapeHtml(value) {
  return String(value).replace(/[&<>"']/g, (ch) => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
  }[ch]));
}

const result = runChecks();
window.__FSYNC_RESULT__ = result;
document.title = `FSYNC ${result.passed}/${result.total} ${result.ok ? 'PASS' : 'FAIL'}`;
document.documentElement.dataset.testResult = result.ok ? 'pass' : 'fail';

const summary = document.getElementById('summary');
summary.innerHTML = result.ok
  ? `✅ 全部通过：${result.passed}/${result.total} 条断言（耗时 ${result.durationMs} ms）`
  : `❌ ${result.failed}/${result.total} 条失败（通过 ${result.passed}）`;
summary.style.color = result.ok ? 'var(--green)' : 'var(--red)';

const list = document.getElementById('checks');
list.innerHTML = result.results.map((r) => `
  <li class="test-item ${r.ok ? '' : 'fail'}">
    <h3>${r.ok ? '✅' : '❌'} <span>${String(r.index + 1).padStart(2, '0')}. ${escapeHtml(r.name)}</span>
      <span style="margin-left:auto;font-family:var(--mono);font-size:11.5px;color:var(--muted)">${r.ms}ms</span>
    </h3>
    <div class="t-detail">${escapeHtml(r.detail)}</div>
    ${r.ok ? '' : `<div class="t-stack">${escapeHtml(r.stack || '')}</div>`}
  </li>`).join('');

// 通知可能的无头核验脚本：结果已就绪。
window.dispatchEvent(new CustomEvent('fsync-tests-done', { detail: result }));
