// tests.html 的浏览器入口：在真实浏览器中运行核心用例 + DOM 集成用例并渲染报告。
import { createHarness } from './harness.js';
import { defineCoreTests } from './cases.js';
import { defineDomTests } from './dom-cases.js';

const harness = createHarness();
defineCoreTests(harness);
defineDomTests(harness);

const results = await harness.run();

const list = document.getElementById('testList');
const summary = document.getElementById('testSummary');
const failed = results.filter((r) => !r.ok);
const passed = results.length - failed.length;

summary.dataset.allPass = failed.length === 0 ? 'true' : 'false';
summary.innerHTML = failed.length === 0
  ? `<span class="test-badge pass" id="testBadge" data-test-result="pass">全部通过 · ${passed}/${results.length}</span>
     <span class="test-meta">核心逻辑 + 真实 DOM 渲染；与 <code>npm test</code> 共用同一套用例。</span>`
  : `<span class="test-badge fail" id="testBadge" data-test-result="fail">存在失败 · ${passed}/${results.length} 通过</span>
     <span class="test-meta">请展开下方 ✗ 用例查看错误。</span>`;

list.innerHTML = results.map((r) => `
  <li class="test-item ${r.ok ? 'pass' : 'fail'}" data-test-name="${escapeAttr(r.name)}">
    <div class="t-name">${r.ok ? '✓' : '✗'} ${escapeHtml(r.name)} <span class="test-meta">(${r.ms} ms)</span></div>
    ${r.ok ? '' : `<pre class="t-err">${escapeHtml(r.error)}</pre>`}
  </li>`).join('');

document.title = failed.length === 0
  ? `测试全部通过 ${passed}/${results.length}`
  : `测试失败 ${failed.length}/${results.length}`;

window.__testResults = results;
window.__testSummary = { total: results.length, passed, failed: failed.length, allPass: failed.length === 0 };

function escapeHtml(s) {
  return String(s).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
}
function escapeAttr(s) { return escapeHtml(s); }
