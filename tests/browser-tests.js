/**
 * tests/browser-tests.html 的轮询器：
 * 在同源 iframe 中运行 index.html?selftest=1，读取其
 * window.__SELFTEST_RESULT__，把结果镜像到父页面 DOM，
 * 便于人工查看与 tests/run-headless.mjs 用 --dump-dom 解析。
 */
const frame = document.getElementById('app-frame');
const output = document.getElementById('runner-output');
const summary = document.getElementById('runner-summary');
const MAX_TRIES = 300; // 300 * 100ms = 30s 上限
let tries = 0;
let finished = false;

function escapeHtml(s) {
  return String(s ?? '').replace(/[&<>"']/g, (ch) => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
  })[ch]);
}

function render(result) {
  finished = true;
  document.documentElement.dataset.runnerStatus = result.ok ? 'pass' : 'fail';
  summary.dataset.status = result.ok ? 'pass' : 'fail';
  summary.textContent = `核验完成：${result.passed}/${result.total} 通过${result.failed ? `，${result.failed} 失败` : '（全部通过）'}`;
  output.innerHTML = result.checks.map((c, i) => `
    <div class="r-check" data-check-index="${i}" data-check-status="${c.ok ? 'pass' : 'fail'}">
      <span class="r-icon">${c.ok ? '✓' : '✗'}</span>
      <div>
        <div class="r-name">${escapeHtml(c.name)}</div>
        ${c.detail ? `<div class="r-detail">${escapeHtml(c.detail)}</div>` : ''}
      </div>
    </div>`).join('');
  const json = document.createElement('script');
  json.id = 'runner-result-json';
  json.type = 'application/json';
  json.textContent = JSON.stringify(result);
  document.body.appendChild(json);
  document.title = result.ok ? `BROWSER TESTS PASS ${result.passed}/${result.total}`
    : `BROWSER TESTS FAIL ${result.failed}/${result.total}`;
}

const timer = setInterval(() => {
  tries += 1;
  let result = null;
  try {
    result = frame.contentWindow && frame.contentWindow.__SELFTEST_RESULT__;
  } catch (err) {
    result = null; // 跨域或尚未就绪时继续轮询
  }
  if (result) {
    clearInterval(timer);
    render(result);
    return;
  }
  if (tries >= MAX_TRIES) {
    clearInterval(timer);
    document.documentElement.dataset.runnerStatus = 'fail';
    summary.dataset.status = 'fail';
    summary.textContent = '超时：30s 内未获得 iframe 自测结果（请确认通过本地 HTTP 打开且浏览器支持 ES 模块）';
    document.title = 'BROWSER TESTS TIMEOUT';
  }
}, 100);

frame.addEventListener('error', () => {
  if (!finished) {
    summary.textContent = 'iframe 加载出错';
    summary.dataset.status = 'fail';
    document.documentElement.dataset.runnerStatus = 'fail';
  }
});
