/**
 * 浏览器验收页入口：用真实 DOM Canvas2D 作为后端运行 src/acceptance.js，
 * 渲染结果表格、写入机器可读 JSON（供 scripts/run-browser-tests.mjs 无头采集），
 * 并把 A / B / B2 / 旧实现四个场景画到页面上的原始尺寸画布供人工/截图核对。
 */
import { runAcceptanceChecks } from '../src/acceptance.js';
import { renderWaveform, renderPerSample } from '../src/waveform.js';
import { scenarioStepA, scenarioStepB, scenarioStepBScrollFurther } from '../src/scenarios.js';

const domBackend = {
  createCanvas(width, height) {
    const canvas = document.createElement('canvas');
    canvas.width = width;
    canvas.height = height;
    return canvas;
  },
};

function paintStrip() {
  const paint = (id, model, renderer) => {
    const canvas = document.getElementById(id);
    if (!canvas) return;
    const ctx = canvas.getContext('2d');
    ctx.clearRect(0, 0, canvas.width, canvas.height);
    renderer(ctx, model);
  };
  const a = scenarioStepA();
  const b = scenarioStepB();
  const b2 = scenarioStepBScrollFurther(b, 7);
  paint('shot-a', a.model, renderWaveform);
  paint('shot-b', b.model, renderWaveform);
  paint('shot-b2', b2.model, renderWaveform);
  paint('shot-baseline', a.model, renderPerSample);
}

function renderReport(report) {
  document.getElementById('sum-total').textContent = String(report.total);
  const passedEl = document.getElementById('sum-passed');
  const failedEl = document.getElementById('sum-failed');
  const statusEl = document.getElementById('sum-status');
  passedEl.textContent = String(report.passed);
  failedEl.textContent = String(report.failed);
  passedEl.className = 'v ' + (report.failed === 0 ? 'ok' : 'bad');
  failedEl.className = 'v ' + (report.failed === 0 ? 'ok' : 'bad');
  statusEl.textContent = report.ok ? '全部通过' : '存在失败';
  statusEl.className = 'v ' + (report.ok ? 'ok' : 'bad');

  const body = document.getElementById('report-body');
  body.replaceChildren();
  for (const r of report.results) {
    const tr = document.createElement('tr');
    const tdId = document.createElement('td');
    tdId.className = 'id';
    tdId.textContent = r.id;
    const tdName = document.createElement('td');
    tdName.textContent = r.name;
    const tdStatus = document.createElement('td');
    tdStatus.className = 'status ' + (r.ok ? 'pass' : 'fail');
    tdStatus.textContent = r.ok ? 'PASS' : 'FAIL';
    const tdDetail = document.createElement('td');
    tdDetail.className = 'detail';
    tdDetail.textContent = r.detail || '';
    tr.append(tdId, tdName, tdStatus, tdDetail);
    body.appendChild(tr);
  }

  const jsonEl = document.getElementById('test-json');
  jsonEl.textContent = JSON.stringify({
    environment: 'browser',
    userAgent: navigator.userAgent,
    url: location.href,
    ...report,
  });
  document.body.setAttribute('data-test-status', report.ok ? 'pass' : 'fail');
  document.title = `${report.ok ? 'PASS' : 'FAIL'} ${report.passed}/${report.total} · 波形视图验收`;
}

try {
  paintStrip();
  const report = runAcceptanceChecks(domBackend);
  renderReport(report);
  // 主动暴露给无头调试 / 控制台
  window.__WAVEFORM_ACCEPTANCE__ = report;
} catch (err) {
  const fatal = {
    environment: 'browser',
    ok: false,
    total: 0,
    passed: 0,
    failed: 1,
    fatal: err && err.stack ? err.stack : String(err),
    results: [],
  };
  document.getElementById('test-json').textContent = JSON.stringify(fatal);
  document.body.setAttribute('data-test-status', 'fail');
  document.title = 'FAIL 浏览器验收脚本异常';
  const body = document.getElementById('report-body');
  if (body) {
    body.textContent = '验收脚本本身抛出异常：\n' + (err && err.stack ? err.stack : String(err));
  }
  console.error(err);
}
