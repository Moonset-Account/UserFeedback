// 浏览器入口逻辑：编排“冷启动 -> 交错展签逐张出现 -> 厅域解析 -> 预算与自检面板”。
// 核心解析与核验全部来自同构模块，本文件只负责 DOM。

import { I18nRuntime, BUDGET_MAX_BYTES } from './i18n-runtime.mjs';
import { PACKAGE_SPECS } from './i18n-package-manifest.mjs';
import {
  HALLS,
  DEFAULT_LABEL_COUNT,
  buildLabelStream,
  shuffleLabels
} from './label-stream.mjs';
import { collectWalkChecks } from './verification.mjs';
import { naiveWaterfallPlan, sumSpecBytes } from './i18n-runtime.mjs';

const $ = (id) => document.getElementById(id);

const els = {
  countSelect: $('count-select'),
  btnReplay: $('btn-replay'),
  btnShuffle: $('btn-shuffle'),
  btnReload: $('btn-reload'),
  btnNaive: $('btn-naive'),
  byteTotal: $('byte-total'),
  byteBudget: $('byte-budget'),
  meterFill: $('meter-fill'),
  budgetStatus: $('budget-status'),
  meterDetail: $('meter-detail'),
  statPackages: $('stat-packages'),
  statLabels: $('stat-labels'),
  statRequests: $('stat-requests'),
  statDe: $('stat-de'),
  logBody: $('log-body'),
  logCount: $('log-count'),
  pkgManifest: $('pkg-manifest'),
  naiveResult: $('naive-result'),
  selfcheckList: $('selfcheck-list'),
  selfcheckSummary: $('selfcheck-summary'),
  stream: $('label-stream'),
  streamSummary: $('stream-summary'),
  hallTabs: $('hall-tabs')
};

els.byteBudget.textContent = String(BUDGET_MAX_BYTES);

const HALL_NAME = new Map(HALLS.map((hall) => [hall.id, hall.name]));
const LAYER_LABEL = { main: '本厅主包', supplement: '共用补充包', common: '通用包' };

let currentLabels = buildLabelStream(DEFAULT_LABEL_COUNT);
let runToken = 0;
let filledIds = new Set();

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

/* ---------------- 包清单 ---------------- */

function renderManifest() {
  els.pkgManifest.replaceChildren();
  for (const spec of PACKAGE_SPECS) {
    const li = el('li', spec.id === 'de.main' ? 'de-pkg' : '');
    const titleRow = el('div', 'pkg-title');
    const titleLeft = el('span');
    const dot = el('span', 'pkg-dot');
    dot.dataset.pkgDot = spec.id;
    titleLeft.append(dot, document.createTextNode(spec.title));
    const size = el('span', '', `${spec.targetBytes} B`);
    titleRow.append(titleLeft, size);

    const meta = el('div', 'pkg-meta', `${spec.id} · ${spec.file} · ${spec.lang}/${spec.layer}${spec.hall ? ` / hall=${spec.hall}` : ''}`);
    const summary = el('div', 'muted small', spec.summary);
    li.append(titleRow, meta, summary);
    els.pkgManifest.append(li);
  }
}

function setPkgDot(id, state) {
  const dot = els.pkgManifest.querySelector(`[data-pkg-dot="${CSS.escape(id)}"]`);
  if (dot) dot.className = `pkg-dot ${state}`;
}

/* ---------------- 展签卡片 ---------------- */

function renderCards(labels) {
  els.stream.replaceChildren();
  filledIds = new Set();
  els.statLabels.textContent = `0/${labels.length}`;

  labels.forEach((label, index) => {
    const card = el('article', `label-card hall-${label.hall}`);
    card.dataset.hall = label.hall;
    card.dataset.id = label.id;
    card.style.animationDelay = `${Math.min(index * 38, 900)}ms`;

    const top = el('div', 'card-top');
    top.append(el('span', 'card-id', label.id));
    top.append(el('span', 'hall-chip', HALL_NAME.get(label.hall) ?? label.hall));
    top.append(el('span', 'key-chip', label.key));

    const text = el('p', 'label-text loading', '展签加载中…');
    const source = el('p', 'label-source', '解析等待中…');

    card.append(top, text, source);
    els.stream.append(card);
  });

  els.streamSummary.textContent =
    `共 ${labels.length} 张，按两厅交替、a/b/c 轮转生成；每张展签绑定自身展厅，` +
    `即使顺序被打乱或正在过滤某一厅，也只读取本厅译文。`;
}

function fillCard(labelId, result) {
  const card = els.stream.querySelector(`[data-id="${CSS.escape(labelId)}"]`);
  if (!card) return;
  const textNode = card.querySelector('.label-text');
  const sourceNode = card.querySelector('.label-source');
  textNode.classList.remove('loading');
  textNode.textContent = result.text;

  sourceNode.replaceChildren();
  if (result.missing || !result.sourcePackageId) {
    const tag = el('span', 'source-tag missing', '未命中');
    sourceNode.append(tag, document.createTextNode(' 回退显示 key：'), el('code', '', result.key));
  } else {
    const tag = el('span', `source-tag ${result.sourceLayer}`, LAYER_LABEL[result.sourceLayer] ?? result.sourceLayer);
    sourceNode.append(tag, document.createTextNode('译文来源：'), el('code', '', result.sourcePackageId));
  }

  filledIds.add(labelId);
  els.statLabels.textContent = `${filledIds.size}/${currentLabels.length}`;
}

/* ---------------- 台账与计量 ---------------- */

function resetPanels() {
  const emptyTr = el('tr', 'empty-row');
  const emptyTd = el('td', '', '尚未发起语言包请求');
  emptyTd.setAttribute('colspan', '4');
  emptyTr.append(emptyTd);
  els.logBody.replaceChildren(emptyTr);
  els.logCount.textContent = '0 条';
  els.byteTotal.textContent = '0';
  els.meterFill.style.width = '0%';
  els.meterFill.classList.remove('over');
  els.budgetStatus.className = 'badge pending';
  els.budgetStatus.textContent = '等待冷启动…';
  els.meterDetail.textContent = '四个法语包：通用 384 + 补充 768 + 厅主包 512 ×2';
  els.statPackages.textContent = '0/4';
  els.statRequests.textContent = '0';
  els.statDe.textContent = '未请求';
  els.statDe.parentElement.classList.remove('loaded');
  for (const spec of PACKAGE_SPECS) setPkgDot(spec.id, '');
  renderChecks(null);
}

function appendLogRow(entry) {
  const empty = els.logBody.querySelector('.empty-row');
  if (empty) empty.remove();

  const tr = el('tr', `log-row ${entry.ok ? 'ok' : 'fail'}`);
  tr.append(
    el('td', '', entry.id),
    el('td', '', `${entry.bodyBytes} B`),
    el('td', '', `${entry.ms} ms`),
    el('td', '', entry.ok ? `HTTP ${entry.status}` : `失败：${entry.error ?? '未知错误'}`)
  );
  els.logBody.append(tr);
  els.logCount.textContent = `${els.logBody.querySelectorAll('tr.log-row').length} 条`;
}

function updateMeter(rt) {
  els.byteTotal.textContent = String(rt.totalBodyBytes);
  const ratio = rt.totalBodyBytes / BUDGET_MAX_BYTES;
  els.meterFill.style.width = `${Math.min(100, ratio * 100)}%`;
  els.meterFill.classList.toggle('over', rt.totalBodyBytes > BUDGET_MAX_BYTES);

  const loadedFr = PACKAGE_SPECS.filter((spec) => spec.lang === 'fr-CA' && rt.packages.has(spec.id)).length;
  els.statPackages.textContent = `${loadedFr}/4`;
  els.statRequests.textContent = String(rt.requestLog.length);

  const deRequested = rt.requestLog.some((entry) => entry.id === 'de.main' || entry.lang === 'de');
  els.statDe.textContent = deRequested ? '已请求 ⚠' : '未请求';
  els.statDe.parentElement.classList.toggle('loaded', deRequested);

  for (const spec of PACKAGE_SPECS) {
    if (rt.packages.has(spec.id)) setPkgDot(spec.id, 'loaded');
  }

  if (rt.totalBodyBytes === 0) {
    els.budgetStatus.className = 'badge pending';
    els.budgetStatus.textContent = '等待冷启动…';
  } else if (rt.totalBodyBytes <= BUDGET_MAX_BYTES) {
    const remaining = BUDGET_MAX_BYTES - rt.totalBodyBytes;
    els.budgetStatus.className = 'badge pass';
    els.budgetStatus.textContent = remaining === 0
      ? `✓ 恰好 ${BUDGET_MAX_BYTES}/${BUDGET_MAX_BYTES} B，满足上限`
      : `✓ ${rt.totalBodyBytes}/${BUDGET_MAX_BYTES} B（余量 ${remaining} B）`;
  } else {
    els.budgetStatus.className = 'badge fail';
    els.budgetStatus.textContent = `✗ 超预算 ${rt.totalBodyBytes - BUDGET_MAX_BYTES} B`;
  }
  els.meterDetail.textContent = '计量口径：运行时实际 fetch 的 i18n 语言脚本响应正文（UTF-8 字节），应用外壳资源不计入';
}

/* ---------------- 自检 ---------------- */

function renderChecks(report) {
  els.selfcheckList.replaceChildren();
  if (!report) {
    els.selfcheckSummary.className = 'check-summary pending';
    els.selfcheckSummary.textContent = '自检尚未运行';
    return;
  }
  for (const check of report.checks) {
    const li = el('li', check.pass ? 'pass' : 'fail');
    const icon = el('span', 'check-icon', check.pass ? '✓' : '✗');
    const body = el('span');
    body.append(document.createTextNode(check.name));
    if (check.detail) body.append(el('span', 'check-detail', check.detail));
    li.append(icon, body);
    els.selfcheckList.append(li);
  }
  els.selfcheckSummary.className = `check-summary ${report.allPass ? 'pass' : 'fail'}`;
  const passed = report.checks.filter((c) => c.pass).length;
  els.selfcheckSummary.textContent = report.allPass
    ? `全部 ${report.checks.length} 项检查通过 · 冷走读 ${report.budget.summary}`
    : `${passed}/${report.checks.length} 项通过，存在失败项`;
}

/* ---------------- 走读编排 ---------------- */

async function runWalk() {
  const token = ++runToken;
  resetPanels();
  renderCards(currentLabels);

  const rt = new I18nRuntime({
    onLog: (entry) => {
      if (token !== runToken) return;
      appendLogRow(entry);
      updateMeter(rt);
    }
  });

  // 一次性并发触发全部展签解析：运行时按包 promise 去重，
  // 即便二三十张展签交错并发，每个语言包也只产生一次实际传输。
  const tasks = currentLabels.map((label) => rt.resolve(label));

  // 卡片按出场节奏逐张“读到译文”，模拟展签交错出现。
  currentLabels.forEach((label, index) => {
    const delay = 150 + Math.min(index * 42, 1200);
    window.setTimeout(() => {
      if (token !== runToken) return;
      tasks[index].then((result) => {
        if (token === runToken) fillCard(label.id, result);
      });
    }, delay);
  });

  let results;
  try {
    results = await Promise.all(tasks);
  } catch (error) {
    if (token !== runToken) return;
    renderChecks({
      checks: [{ name: '走读过程无异常', pass: false, detail: String(error?.stack ?? error) }],
      allPass: false,
      budget: { summary: '运行异常' }
    });
    return;
  }
  if (token !== runToken) return;

  for (const result of results) fillCard(result.labelId, result);
  updateMeter(rt);

  const report = collectWalkChecks({ runtime: rt, labels: currentLabels, results });
  renderChecks(report);

  // 暴露给控制台 / 可选的无头浏览器核验钩子。
  window.__museumDemo = {
    runtime: rt,
    labels: currentLabels,
    results,
    report,
    runWalk
  };
}

/* ---------------- 旧瀑布建模 ---------------- */

function renderNaiveComparison() {
  const frPlan = naiveWaterfallPlan(['h1', 'h2'], { eagerExtraIds: [] });
  const fullPlan = naiveWaterfallPlan(['h1', 'h2']);
  const frBytes = sumSpecBytes(frPlan);
  const fullBytes = sumSpecBytes(fullPlan);
  const deSpec = PACKAGE_SPECS.find((spec) => spec.id === 'de.main');

  els.naiveResult.replaceChildren();

  const row1 = el('div', `compare-row ${frBytes > BUDGET_MAX_BYTES ? 'over' : 'within'}`);
  row1.append(
    el('span', '', '旧瀑布 · 仅法语两厅（切厅整套重拉、共享包重复）'),
    el('b', '', `${frBytes} B`)
  );
  const row2 = el('div', `compare-row ${fullBytes > BUDGET_MAX_BYTES ? 'over' : 'within'}`);
  row2.append(
    el('span', '', `旧瀑布 · 再附带从未开放的德语包 ${deSpec.targetBytes} B`),
    el('b', '', `${fullBytes} B`)
  );
  const row3 = el('div', 'compare-row within');
  row3.append(el('span', '', '本实现 · 冷走两厅（每包一次 + 不加载德语）'), el('b', '', `${BUDGET_MAX_BYTES} B`));

  const detail = el('p', 'naive-detail',
    `重复明细：common×2=${384 * 2} B，supplement×2=${768 * 2} B，hall1×1=512 B，hall2×1=512 B；` +
    `旧法语路径 ${frBytes} B 已比上限多 ${frBytes - BUDGET_MAX_BYTES} B；含德语共 ${fullBytes} B。` +
    '该对比为按夹具字节的纯建模，按钮本身不产生任何网络请求。');

  els.naiveResult.append(row1, row2, row3, detail);
}

/* ---------------- 事件绑定与初始化 ---------------- */

els.btnReplay.addEventListener('click', () => { void runWalk(); });
els.btnReload.addEventListener('click', () => window.location.reload());
els.btnNaive.addEventListener('click', renderNaiveComparison);

els.countSelect.addEventListener('change', () => {
  currentLabels = buildLabelStream(Number(els.countSelect.value));
  void runWalk();
});

els.btnShuffle.addEventListener('click', () => {
  const base = buildLabelStream(Number(els.countSelect.value));
  const seed = (Date.now() % 2147483647) >>> 0;
  currentLabels = shuffleLabels(base, seed);
  void runWalk();
});

els.hallTabs.addEventListener('click', (event) => {
  const button = event.target.closest('.tab');
  if (!button || button.disabled) return;
  for (const tab of els.hallTabs.querySelectorAll('.tab')) tab.classList.toggle('active', tab === button);
  const hall = button.dataset.hall;
  for (const card of els.stream.querySelectorAll('.label-card')) {
    card.classList.toggle('hidden', hall !== 'all' && card.dataset.hall !== hall);
  }
});

function init() {
  renderManifest();
  renderNaiveComparison();
  void runWalk().catch((error) => {
    console.error('[museum-demo] walk failed:', error);
    renderChecks({
      checks: [{ name: '页面走读执行无异常', pass: false, detail: String(error?.stack ?? error) }],
      allPass: false,
      budget: { summary: '运行异常' }
    });
  });
}

if (document.readyState === 'loading') {
  document.addEventListener('DOMContentLoaded', init, { once: true });
} else {
  init();
}
