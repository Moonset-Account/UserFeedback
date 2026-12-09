// 浏览器核验台入口：加载随题合成夹具，渲染区间可视化、错误卡、
// 工单台账与浏览器自检；并用 Web Worker 真实执行单行 bundle 捕获引擎堆栈。
// 仅访问同源 localhost 静态资源；无任何外部网络请求。

import { plan, SCENARIOS } from '../core/fixture-plan.js';
import { parseSourceMap } from '../core/sourcemap.js';
import { resolveFrame, buggyBorrowLookup, parseStackFrames } from '../core/resolver.js';
import { buildPublicCard, buildBuggyComparison, attachInternalSnippet } from '../core/card.js';
import { SourceStore, ReadLedger } from '../core/source-store.js';
import { runTicket, STANDARD_TICKETS } from '../core/diagnostics.js';
import { runBrowserSelfTests } from './selftest.js';

const p = plan();
const BUNDLE_LENGTH = p.bundle.length;

const state = {
  sm: null,
  mapJson: null,
  mapFromDisk: false,
  workerStacks: null,
  workerError: null,
  inspectorStore: null,
};

const $ = (selector) => document.querySelector(selector);

function escapeHtml(value) {
  return String(value ?? '').replace(/[&<>"']/g, (ch) => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
  }[ch]));
}

function setStatus(message, kind = '') {
  const node = $('#load-status');
  node.textContent = message;
  node.className = `load-status ${kind}`.trim();
}

async function fetchText(url) {
  const response = await fetch(url, { cache: 'no-store' });
  if (!response.ok) throw new Error(`HTTP ${response.status} ${url}`);
  return response.text();
}

function fetchLoader() {
  return async (source) => {
    const url = new URL(`data/${source}`, document.baseURI).href;
    return fetchText(url);
  };
}

/* ---------------- ① 区间可视化 ---------------- */

function kindClass(segment) {
  if (segment.kind === 'original') return segment.source === 'jia.js' ? 'kind-jia' : 'kind-yi';
  return 'kind-wrap';
}

function segmentLabel(segment) {
  if (segment.kind === 'original') {
    return `${segment.id} → ${segment.source}:${segment.sourceLine}（列 ${segment.generatedColumn}）`;
  }
  return `${segment.id} → 无原稿区间 [${segment.generatedColumn}, ${segment.intervalEnd ?? '行尾'})`;
}

function renderVisualization() {
  $('#bundle-length').textContent = BUNDLE_LENGTH;

  const bar = $('#interval-bar');
  bar.innerHTML = '';
  for (const seg of p.segments) {
    const widthPct = ((seg.textLength / BUNDLE_LENGTH) * 100).toFixed(3);
    const block = document.createElement('button');
    block.type = 'button';
    block.className = `bar-seg ${kindClass(seg)}`;
    block.style.width = `${widthPct}%`;
    block.title = segmentLabel(seg);
    block.setAttribute('aria-label', segmentLabel(seg));
    block.dataset.segmentId = seg.id;
    block.addEventListener('click', () => selectColumn(seg.generatedColumn));
    bar.appendChild(block);
  }

  const viz = $('#line-viz');
  viz.innerHTML = '';
  for (const atom of p.segments) {
    const span = document.createElement('span');
    span.className = `code-seg ${kindClass(atom)}`;
    span.dataset.segmentId = atom.id;
    span.textContent = atom.text;
    span.title = segmentLabel(atom);
    span.addEventListener('click', () => selectColumn(atom.generatedColumn));
    viz.appendChild(span);
  }
}

function highlightSegment(segmentId) {
  document.querySelectorAll('[data-segment-id]').forEach((node) => {
    node.classList.toggle('selected', node.dataset.segmentId === segmentId);
  });
}

/* ---------------- Worker 真实执行 ---------------- */

function collectWorkerStacks(bundleUrl) {
  return new Promise((resolve) => {
    const stacks = [];
    let settled = false;
    const blobUrl = URL.createObjectURL(new Blob([
      `self.__FEEDBACK_COLLECT__ = function (name, stack) {
         self.postMessage({ type: 'stack', name: String(name), stack: String(stack) });
       };
       try {
         importScripts(${JSON.stringify(bundleUrl)});
         self.postMessage({ type: 'ready' });
       } catch (error) {
         self.postMessage({ type: 'error', message: String(error && error.stack || error) });
       }
     `], { type: 'text/javascript' }));

    let worker;
    try {
      worker = new Worker(blobUrl);
    } catch (error) {
      URL.revokeObjectURL(blobUrl);
      resolve({ stacks, error: `Worker 创建失败：${error.message}` });
      return;
    }

    const finish = (payload) => {
      if (settled) return;
      settled = true;
      clearTimeout(timer);
      try { worker.terminate(); } catch { /* noop */ }
      URL.revokeObjectURL(blobUrl);
      resolve(payload);
    };

    const timer = setTimeout(() => finish({ stacks, error: 'Worker 执行超时（5s）' }), 5000);

    worker.onmessage = (event) => {
      const msg = event.data || {};
      if (msg.type === 'stack') stacks.push({ name: msg.name, stack: msg.stack });
      else if (msg.type === 'error') finish({ stacks, error: msg.message });
      else if (msg.type === 'ready') {
        // 场景堆栈消息在 ready 之前已入队；稍候收集完再返回。
        setTimeout(() => finish({ stacks }), 300);
      }
    };
    worker.onerror = (event) => finish({ stacks, error: event.message || 'Worker 运行错误' });
  });
}

function renderWorkerStatus() {
  const node = $('#worker-status');
  if (state.workerError) {
    node.className = 'worker-status warn';
    node.textContent = `⚠ Web Worker 真实执行不可用：${state.workerError}（页面仍使用计划列完成全部核验；Node vm 测试覆盖真实堆栈）`;
  } else if (state.workerStacks && state.workerStacks.length === SCENARIOS.length) {
    node.className = 'worker-status ok';
    node.textContent = `✓ Web Worker 已真实执行 data/bundle.js 并捕获 ${state.workerStacks.length} 条 V8 堆栈（列号已做 1基→0基 换算）。`;
  } else {
    node.className = 'worker-status';
    node.textContent = 'Web Worker 正在真实执行单行 bundle…';
  }
}

/* ---------------- ③ 场景卡片 ---------------- */

function scenarioColumn(scenario) {
  const workerItem = state.workerStacks?.find((w) => w.name === scenario.name);
  if (workerItem) {
    const frames = parseStackFrames(workerItem.stack, 'bundle.js');
    if (frames[0]) return { column: frames[0].column, rawColumn: frames[0].rawColumn, fromWorker: true };
  }
  return { column: scenario.throwColumn0, rawColumn: null, fromWorker: false };
}

function cardMarkup({ card, comparison, column }) {
  const classes = {
    'no-original': 'card-no-origin',
    original: card.cardKind === 'original' && card.originalLocation?.unitId === 'jia' ? 'card-jia'
      : card.cardKind === 'original' ? 'card-yi' : 'card-unmapped',
    unmapped: 'card-unmapped',
  };
  const cardClass = classes[card.cardKind] ?? 'card-unmapped';
  const badgeClass = card.cardKind === 'no-original' ? 'badge-no-origin'
    : card.originalLocation?.unitId === 'jia' ? 'badge-jia'
      : card.originalLocation?.unitId === 'yi' ? 'badge-yi' : 'badge-unmapped';

  let locationHtml = '';
  if (card.cardKind === 'original') {
    locationHtml = `<div class="card-loc">📍 ${escapeHtml(card.originalLocation.text)}
      <span class="card-scenario">（原列 ${card.originalLocation.column}）</span></div>`;
  } else if (card.noOriginalRange) {
    locationHtml = `<div class="card-loc">🚫 ${escapeHtml(card.noOriginalRange.text)}
      <span class="card-scenario">reason=${escapeHtml(card.noOriginalRange.reason)}</span></div>`;
  }

  let compareHtml = '';
  if (comparison?.applicable) {
    const borrowedWrong = card.cardKind === 'no-original';
    compareHtml = borrowedWrong
      ? `<div class="compare compare-bad">🐛 旧逻辑借用前一条业务位置 →
           <code>${escapeHtml(comparison.wrongLocation)}</code>
           （段列 ${comparison.borrowedSegmentColumn}）<br>${escapeHtml(comparison.explanation)}</div>`
      : `<div class="compare compare-ok">✓ 业务列上新旧逻辑一致 →
           <code>${escapeHtml(comparison.wrongLocation)}</code></div>`;
  }

  return `
    <article class="error-card ${cardClass}">
      <div class="card-head">
        <span class="badge ${badgeClass}">${escapeHtml(card.badge)}</span>
        <span class="card-scenario">${escapeHtml(card.scenario ?? '')} · 生成列 ${column}</span>
      </div>
      <h3 class="card-title">${escapeHtml(card.title)}</h3>
      <p class="card-msg">${escapeHtml(card.message)}</p>
      ${locationHtml}
      ${compareHtml}
    </article>`;
}

function renderScenarioCards() {
  const grid = $('#scenario-cards');
  if (!state.sm) {
    grid.innerHTML = '<p class="hint">SourceMap 尚未加载。</p>';
    return;
  }
  grid.innerHTML = SCENARIOS.map((scenario) => {
    const { column } = scenarioColumn(scenario);
    const resolution = resolveFrame(state.sm, 1, column);
    const card = buildPublicCard({ frame: { generatedLine: 1, generatedColumn: column, scenario: scenario.name }, resolution });
    const buggy = buggyBorrowLookup(state.sm, 1, column);
    const comparison = buildBuggyComparison({ frame: { generatedColumn: column }, buggy });
    return cardMarkup({ card, comparison, column });
  }).join('');
}

/* ---------------- ④ 工单台账 ---------------- */

function renderChecks(checks) {
  if (!checks) return '';
  return `<ul class="check-list">${checks.map((c) =>
    `<li class="${c.ok ? 'check-ok' : 'check-bad'}">${c.ok ? '✓' : '✗'} ${escapeHtml(c.id)}：${escapeHtml(c.detail)}</li>`).join('')}</ul>`;
}

function ledgerTable(ledger) {
  const bySource = ledger.bySource ?? {};
  const rows = Object.entries(bySource).map(([source, bytes]) =>
    `<tr><td>${escapeHtml(source)}</td><td>${bytes} B</td><td>${ledger.callsBySource?.[source] ?? 1} 次</td></tr>`).join('');
  return `
    <h4>原稿读取台账（SourceReadLedger）</h4>
    <table>
      <thead><tr><th>来源单元</th><th>读取字节</th><th>读取次数</th></tr></thead>
      <tbody>${rows || '<tr><td colspan="3">（未读取任何原稿正文）</td></tr>'}</tbody>
      <tfoot><tr class="total"><td>合计</td><td>${ledger.totalBytes} B</td><td>—</td></tr></tfoot>
    </table>`;
}

function frameRow(result) {
  const { frame, card, comparison, resolution } = result;
  const cls = card.cardKind === 'no-original' ? 'res-no-origin'
    : card.originalLocation?.unitId === 'jia' ? 'res-jia' : 'res-yi';
  let middle = '';
  if (card.cardKind === 'original') {
    middle = `<div class="frame-res">→ ${escapeHtml(card.originalLocation.text)}
      <span class="card-scenario">${escapeHtml(card.title)}</span></div>`;
    if (card.snippet) {
      middle += `<pre class="snippet">${escapeHtml(card.snippet.text)}</pre>`;
    }
  } else {
    middle = `<div class="frame-res">→ <span class="badge badge-no-origin">无原稿</span>
      <span class="card-scenario">${escapeHtml(card.noOriginalRange?.text ?? resolution.status)}</span></div>`;
  }
  const right = comparison?.applicable
    ? `<span class="card-scenario">旧逻辑会借 → <b>${escapeHtml(comparison.wrongLocation)}</b></span>`
    : '<span class="card-scenario">旧逻辑亦无映射</span>';
  return `<div class="frame-row ${cls}">
    <span class="frame-id">${escapeHtml(frame.id)}</span>
    <div>${middle}</div>
    <div>${right}</div>
  </div>`;
}

async function renderTicket(ticketDef, budgetBytes) {
  const ledger = new ReadLedger();
  const store = new SourceStore({ load: fetchLoader(), ledger });
  const result = await runTicket(ticketDef, {
    sourceMap: state.sm,
    store,
    includeInternalDetails: true,
    budgetBytes,
    minimizationConstraints: ticketDef.minimizationConstraints,
  });

  const constraintsOk = result.minimization?.ok;
  const headPill = result.budgetError
    ? `<span class="pill budget">预算超限：${result.budgetError.usedBytes}/${result.budgetError.budgetBytes}B</span>`
    : constraintsOk
      ? '<span class="pill pass">数据最小化约束通过</span>'
      : '<span class="pill fail">约束未通过</span>';

  const node = document.createElement('article');
  node.className = 'ticket';
  node.innerHTML = `
    <div class="ticket-head">
      <h3>${escapeHtml(ticketDef.title)}</h3>
      <span class="card-scenario">${escapeHtml(ticketDef.id)}</span>
      ${headPill}
    </div>
    <div class="ticket-body">
      <div class="frame-list">${result.results.map(frameRow).join('')}</div>
      <div class="ledger">
        ${ledgerTable(result.ledger)}
        ${renderChecks(result.minimization?.checks)}
        ${result.budgetError ? `<p class="check-bad">${escapeHtml(result.budgetError.message)}</p>` : ''}
      </div>
    </div>`;
  return node;
}

async function renderTickets() {
  const host = $('#tickets');
  host.innerHTML = '<p class="hint">正在运行两张标准工单并记账…</p>';
  host.innerHTML = '';
  try {
    host.appendChild(await renderTicket(STANDARD_TICKETS.WRAPPER_ONLY, 0));
    host.appendChild(await renderTicket(STANDARD_TICKETS.JIA_BRACKETED_BY_WRAPPER, 128));
  } catch (error) {
    host.innerHTML = `<p class="check-bad">工单核验失败：${escapeHtml(error.message)}</p>`;
  }
}

/* ---------------- ② 列检查器 ---------------- */

async function inspectColumn(rawColumn, withSnippet) {
  const column = Number(rawColumn);
  const box = $('#inspector-result');
  if (!Number.isInteger(column) || column < 0) {
    box.innerHTML = '<p class="check-bad">请输入非负整数列号。</p>';
    return;
  }
  const resolution = resolveFrame(state.sm, 1, column);
  const card = buildPublicCard({ frame: { generatedLine: 1, generatedColumn: column }, resolution });
  const buggy = buggyBorrowLookup(state.sm, 1, column);
  const comparison = buildBuggyComparison({ frame: { generatedColumn: column }, buggy });
  highlightSegment(resolution.segment?.id ?? null);

  let snippetHtml = '';
  let ledgerHtml = '';
  if (withSnippet && card.cardKind === 'original') {
    if (!state.inspectorStore) {
      state.inspectorLedger = new ReadLedger();
      state.inspectorStore = new SourceStore({ load: fetchLoader(), ledger: state.inspectorLedger });
    }
    await attachInternalSnippet(card, state.inspectorStore);
    snippetHtml = `<pre class="snippet">${escapeHtml(card.snippet.text)}</pre>`;
    ledgerHtml = `<div class="ledger" style="margin-top:10px">${ledgerTable(state.inspectorLedger.summary())}</div>`;
  } else if (withSnippet && card.cardKind !== 'original') {
    ledgerHtml = '<p class="hint">该列为无原稿区间：按数据最小化要求，不读取任何原稿正文（台账保持 0B）。</p>';
  }

  box.innerHTML = `${cardMarkup({ card, comparison, column })}${snippetHtml}${ledgerHtml}`;
}

function wireInspector() {
  const input = $('#column-input');
  const range = $('#column-range');
  range.max = String(BUNDLE_LENGTH - 1);
  const sync = (value) => { input.value = value; range.value = Math.min(Number(value), BUNDLE_LENGTH - 1); };
  input.addEventListener('input', () => { range.value = String(Math.min(Number(input.value) || 0, BUNDLE_LENGTH - 1)); });
  range.addEventListener('input', () => { input.value = range.value; });
  $('#btn-inspect').addEventListener('click', () => inspectColumn(input.value, $('#chk-snippet').checked));
  input.addEventListener('keydown', (event) => {
    if (event.key === 'Enter') inspectColumn(input.value, $('#chk-snippet').checked);
  });
  $('#chk-snippet').addEventListener('change', () => inspectColumn(input.value, $('#chk-snippet').checked));
  $('#btn-rerun').addEventListener('click', () => window.location.reload());
  // 初始列 373（包装守卫抛点）
  sync(373);
}

/* ---------------- ⑤ 自检 ---------------- */

async function renderSelfTest() {
  const panel = $('#selftest-panel');
  const summary = $('#selftest-summary');
  const list = $('#selftest-list');
  summary.textContent = '自检运行中…';
  panel.dataset.selftest = 'running';
  try {
    const result = await runBrowserSelfTests({ mapJson: state.mapJson, workerStacks: state.workerStacks });
    list.innerHTML = result.checks.map((c) =>
      `<li class="${c.ok ? 'st-ok' : c.skipped ? '' : 'st-fail'}">
        ${escapeHtml(c.name)}${c.detail ? ` — <span class="code-tip">${escapeHtml(c.detail)}</span>` : ''}
        ${c.skipped ? '（跳过）' : ''}
      </li>`).join('');
    summary.className = `selftest-summary ${result.failed === 0 ? 'pass' : 'fail'}`;
    summary.textContent = `自检结果：${result.passed} 通过 / ${result.failed} 失败 / ${result.skipped} 跳过`;
    panel.dataset.selftest = result.failed === 0 ? 'pass' : 'fail';
    if (result.failed === 0) {
      const marker = $('#selftest-marker');
      marker.hidden = false;
      marker.textContent = 'SELFTEST_ALL_PASS';
    }
  } catch (error) {
    summary.className = 'selftest-summary fail';
    summary.textContent = `自检异常：${error.message}`;
    panel.dataset.selftest = 'fail';
  }
}

/* ---------------- 启动 ---------------- */

async function bootstrap() {
  renderVisualization();
  wireInspector();
  renderWorkerStatus();

  // 优先加载仓库中提交的真实 map（静态 HTTP 入口）；失败则回退到内存计划 map。
  try {
    const mapText = await fetchText(new URL('data/bundle.js.map', document.baseURI).href);
    state.mapJson = JSON.parse(mapText);
    state.sm = parseSourceMap(state.mapJson);
    state.mapFromDisk = state.mapJson.mappings === p.mappings;
    const bundleText = await fetchText(new URL('data/bundle.js', document.baseURI).href).catch(() => null);
    const bundleOk = bundleText ? bundleText.replace(/\n+$/, '') === p.bundle : false;
    setStatus(
      `已经 HTTP 加载 data/bundle.js.map（${state.sm.segments.length} segments）；` +
      `map 与合成计划${state.mapFromDisk ? '逐字符一致' : '不一致'}；bundle 单行${bundleOk ? '一致' : '核对中'}。`,
      state.mapFromDisk && bundleOk ? 'ok' : '',
    );
  } catch (error) {
    state.mapJson = p.sourceMap;
    state.sm = parseSourceMap(p.sourceMap);
    setStatus(`未能 fetch data/bundle.js.map（${error.message}）；已改用内置合成计划。请用 node scripts/serve.mjs 或 python3 -m http.server 经 HTTP 打开。`, 'error');
  }

  renderScenarioCards();
  inspectColumn(373, false);
  renderTickets();

  const bundleUrl = new URL('data/bundle.js', document.baseURI).href;
  const workerResult = await collectWorkerStacks(bundleUrl);
  state.workerStacks = workerResult.stacks;
  state.workerError = workerResult.error ?? null;
  renderWorkerStatus();
  renderScenarioCards();

  await renderSelfTest();
}

bootstrap().catch((error) => {
  setStatus(`页面初始化失败：${error.stack || error.message}`, 'error');
  $('#selftest-panel').dataset.selftest = 'fail';
});
