// tests/browser-tests.js
// 在真实浏览器中运行的核验套件：
//  - 对每个样例×读法执行纯结构核验 checkExport；
//  - 把完整导出文档写入独立 iframe（srcdoc），在其真实 Document 上执行
//    checkLiveDocument：aria-describedby 逐式解析、说明节点计数、MathML 几何；
//  - 记录性能与页面错误；
//  - 布置 CDP 无障碍树探针（#ax-probe），供 tests/browser-check.mjs 读取 AX 树。
//
// 结果挂到 window.__BROWSER_TEST_RESULT__，供零依赖 CDP 运行器轮询。

import {
  makeMixed24Sample,
  makeMixed37Sample,
  makeSwapFirstSample,
  makeSwapOrderSample,
  makeCrossReadingSwapSample,
  makeSingleSample,
  makeAllSame37Sample,
} from '../src/samples.js';
import { exportExcerpt } from '../src/exporter.js';
import { checkExport, checkLiveDocument, renderCheckList } from '../src/verify.js';

const pageErrors = [];
window.addEventListener('error', (event) => {
  pageErrors.push(`error: ${event.message} @ ${event.filename}:${event.lineno}`);
});
window.addEventListener('unhandledrejection', (event) => {
  pageErrors.push(`unhandledrejection: ${String(event.reason && event.reason.message || event.reason)}`);
});

const CASES = [
  { id: 'mixed-24-typo', sample: makeMixed24Sample(), mode: 'typographic', maxDescriptions: 3 },
  { id: 'mixed-24-plain', sample: makeMixed24Sample(), mode: 'plain', maxDescriptions: 3 },
  { id: 'mixed-37-typo', sample: makeMixed37Sample(), mode: 'typographic', maxDescriptions: 3 },
  { id: 'mixed-37-plain', sample: makeMixed37Sample(), mode: 'plain', maxDescriptions: 3 },
  { id: 'swap-first-typo', sample: makeSwapFirstSample(), mode: 'typographic', maxDescriptions: 99 },
  { id: 'swap-first-plain', sample: makeSwapFirstSample(), mode: 'plain', maxDescriptions: 3 },
  { id: 'swap-order-typo', sample: makeSwapOrderSample(), mode: 'typographic', maxDescriptions: 3 },
  { id: 'cross-reading-swap-typo', sample: makeCrossReadingSwapSample(), mode: 'typographic', maxDescriptions: 3 },
  { id: 'single-typo', sample: makeSingleSample(), mode: 'typographic', maxDescriptions: 1 },
  { id: 'same-37-plain', sample: makeAllSame37Sample(), mode: 'plain', maxDescriptions: 1 },
];

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

async function runCase(caseDef, root) {
  const { sample, mode, maxDescriptions } = caseDef;
  const started = performance.now();

  const details = el('details', 'bt-case');
  details.open = true;
  const summary = el('summary');
  summary.append(el('span', 'bt-case-id', caseDef.id));
  summary.append(document.createTextNode(`${sample.label} · ${mode === 'plain' ? '纯文本读法' : '排版读法'}`));
  const countTag = el('span', 'bt-case-count', '运行中…');
  summary.appendChild(countTag);
  details.appendChild(summary);

  const body = el('div', 'bt-body');

  const pureBox = el('div');
  pureBox.appendChild(el('h3', 'bt-h3', '① 导出结构 / 源码核验（与 Node 套件同一断言）'));
  const pureReportHost = el('div');
  pureBox.appendChild(pureReportHost);
  body.appendChild(pureBox);

  const frameBox = el('div', 'bt-frame-box');
  frameBox.appendChild(el('label', '', '② 独立 iframe（srcdoc 完整导出文档）中的真实 DOM 与排版核验'));
  const iframe = document.createElement('iframe');
  iframe.title = `导出预览-${caseDef.id}`;
  frameBox.appendChild(iframe);
  const liveReportHost = el('div');
  frameBox.appendChild(liveReportHost);
  body.appendChild(frameBox);

  details.appendChild(body);
  root.appendChild(details);

  // 1) 纯结构核验
  const t0 = performance.now();
  const result = exportExcerpt(sample.xml, { mode, sampleId: sample.id });
  const exportMs = performance.now() - t0;
  const pure = checkExport(result, { records: sample.records, mode, maxDescriptions });
  renderCheckList(pureReportHost, pure, { title: `结构 ${pure.passed}/${pure.total}` });

  // 2) 真实文档核验：先挂 load 监听，再写入 srcdoc，避免竞态。
  let live = { checks: [], passed: 0, total: 0, allPass: false };
  let liveError = null;
  try {
    const loaded = new Promise((resolve, reject) => {
      const timer = setTimeout(() => reject(new Error('iframe 加载超时')), 15000);
      iframe.addEventListener('load', () => { clearTimeout(timer); resolve(); }, { once: true });
    });
    iframe.srcdoc = result.documentHtml;
    await loaded;
    live = checkLiveDocument(iframe.contentDocument, result, { maxDescriptions });
    renderCheckList(liveReportHost, live, { title: `浏览器 DOM/排版 ${live.passed}/${live.total}` });
  } catch (err) {
    liveError = String(err && err.stack || err);
    liveReportHost.textContent = `浏览器核验执行异常：${liveError}`;
  }

  const ok = pure.allPass && live.allPass && !liveError;
  countTag.textContent = ok
    ? `✓ 结构 ${pure.passed}/${pure.total} · DOM ${live.passed}/${live.total} · 导出 ${exportMs.toFixed(2)}ms`
    : `✗ 结构 ${pure.passed}/${pure.total} · DOM ${live.passed}/${live.total}`;
  countTag.style.color = ok ? '#1a7f37' : '#cf222e';
  details.dataset.ok = String(ok);

  return {
    id: caseDef.id,
    sampleId: sample.id,
    mode,
    label: sample.label,
    ok,
    exportMs: Number(exportMs.toFixed(3)),
    pure: { passed: pure.passed, total: pure.total, allPass: pure.allPass, failed: pure.checks.filter((c) => !c.pass) },
    live: { passed: live.passed, total: live.total, allPass: live.allPass, failed: live.checks.filter((c) => !c.pass) },
    liveError,
    stats: result.stats,
    formulas: result.formulas.map((f) => ({ id: f.id, num: f.num, den: f.den, reading: f.reading, descriptionId: f.descriptionId })),
    descriptions: result.descriptions,
  };
}

function setupAxProbe() {
  const sample = makeMixed24Sample();
  const result = exportExcerpt(sample.xml, { mode: 'typographic', sampleId: sample.id });
  const parsed = new DOMParser().parseFromString(result.documentHtml, 'text/html');
  const style = parsed.querySelector('style');
  const stage = document.getElementById('ax-probe-stage');
  stage.innerHTML = `<style>${style.textContent}</style>${parsed.body.innerHTML}`;
  document.getElementById('ax-probe').hidden = false;
  window.__AX_PROBE__ = {
    ready: true,
    mode: 'typographic',
    sampleId: sample.id,
    formulas: result.formulas.slice(0, 4).map((f) => ({
      id: f.id,
      expectedReading: f.reading,
      mathSelector: `#ax-probe-stage math.pex-frac[data-formula-id="${f.id}"]`,
      descId: f.descriptionId,
    })),
    allDescriptions: result.descriptions.map((d) => ({ id: d.id, text: d.text })),
  };
}

async function main() {
  const root = document.getElementById('bt-cases');
  const summary = document.getElementById('bt-summary');
  const startedAt = new Date().toISOString();
  const tStart = performance.now();
  const cases = [];
  let fatal = null;
  try {
    for (const caseDef of CASES) {
      // 让 UI 有机会渲染进度。
      await new Promise((r) => setTimeout(r, 0));
      cases.push(await runCase(caseDef, root));
    }
    setupAxProbe();

    // 浏览器内性能采样：37 式 × 20 次导出。
    const big = makeMixed37Sample();
    const t0 = performance.now();
    for (let i = 0; i < 20; i += 1) exportExcerpt(big.xml, { mode: 'plain' });
    const perfAvgMs = (performance.now() - t0) / 20;

    const ok = cases.every((c) => c.ok) && pageErrors.length === 0 && perfAvgMs < 100;
    const passedCases = cases.filter((c) => c.ok).length;
    summary.textContent = `${ok ? '✓ 全部浏览器核验通过' : '✗ 存在失败项'}：${passedCases}/${cases.length} 个场景通过；37 式平均导出 ${perfAvgMs.toFixed(2)}ms；页面错误 ${pageErrors.length} 个；UA：${navigator.userAgent}`;
    summary.className = ok ? 'ok' : 'fail';
    document.getElementById('bt-page-errors').textContent = pageErrors.join('\n');

    window.__BROWSER_TEST_RESULT__ = {
      done: true,
      ok,
      startedAt,
      finishedAt: new Date().toISOString(),
      durationMs: Number((performance.now() - tStart).toFixed(1)),
      userAgent: navigator.userAgent,
      perfAvgMs37: Number(perfAvgMs.toFixed(3)),
      pageErrors,
      cases,
    };
  } catch (err) {
    fatal = String(err && err.stack || err);
    summary.textContent = `✗ 浏览器套件发生致命异常：${fatal}`;
    summary.className = 'fail';
    document.getElementById('bt-page-errors').textContent = `${pageErrors.join('\n')}\n${fatal}`;
    window.__BROWSER_TEST_RESULT__ = {
      done: true, ok: false, startedAt, finishedAt: new Date().toISOString(),
      durationMs: Number((performance.now() - tStart).toFixed(1)),
      userAgent: navigator.userAgent, pageErrors, cases, fatal,
    };
  }
}

main();
