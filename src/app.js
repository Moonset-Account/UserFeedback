// src/app.js — 主入口装配：真实文档渲染、索引尺滚动联动、核验台自动执行。

import { HEADINGS, TIE_GROUP_IDS, createLedger, IndexRuler } from './core.js';
import { DomGeometrySource } from './dom-reader.js';
import { renderDocument } from './render-document.js';
import { runFullVerification } from './benchmark.js';
import { renderReport, summarizeReport } from './report-view.js';

const $ = (id) => document.getElementById(id);

const scrollerHost = $('doc-scroll');
const rulerList = $('ruler-list');
const currentTitle = $('current-title');
const currentMeta = $('current-meta');
const scrollYEl = $('scroll-y');
const liveAnswerEl = $('live-answer');
const liveReadCountEl = $('live-read-count');
const liveReadsEl = $('live-reads');
const stateBadge = $('state-badge');
const headerCollapseBtn = $('header-collapse');
const runBtn = $('run-verification');
const verifyStatus = $('verify-status');
const reportRoot = $('report-root');
const jsonIsland = $('app-report-json');

// ---------------------------------------------------------------------------
// 渲染合成文档（与 tests/browser.html 使用同一渲染器）
// ---------------------------------------------------------------------------

const doc = renderDocument(scrollerHost, {
  onToggle: () => {
    syncToggleUI();
    refreshLiveRuler();
    updateLive();
  },
});

// ---------------------------------------------------------------------------
// 索引尺条目列表
// ---------------------------------------------------------------------------

for (const h of HEADINGS) {
  const li = document.createElement('li');
  const btn = document.createElement('button');
  btn.type = 'button';
  btn.className = 'ruler-item';
  btn.dataset.id = h.id;
  btn.setAttribute('aria-label', `定位到 ${h.id} ${h.title}`);

  const no = document.createElement('span');
  no.className = 'ruler-no';
  no.textContent = String(h.order + 1).padStart(2, '0');

  const title = document.createElement('span');
  title.className = 'ruler-title';
  title.textContent = h.title;

  btn.appendChild(no);
  btn.appendChild(title);
  if (TIE_GROUP_IDS.includes(h.id)) {
    const tag = document.createElement('span');
    tag.className = 'tie-tag';
    tag.textContent = '同高';
    btn.appendChild(tag);
  }
  btn.addEventListener('click', () => locateToHeading(h.id));
  li.appendChild(btn);
  rulerList.appendChild(li);
}

// ---------------------------------------------------------------------------
// 实时索引尺：滚动只做缓存二分，绝不读取几何
// ---------------------------------------------------------------------------

let liveLedger = createLedger();
let liveSource = new DomGeometrySource(doc.content, liveLedger);
let liveRuler = new IndexRuler(liveLedger);
let liveState = 'expanded';

function refreshLiveRuler() {
  liveState = doc.isCollapsed() ? 'collapsed' : 'expanded';
  liveLedger = createLedger();
  liveSource = new DomGeometrySource(doc.content, liveLedger);
  liveRuler = new IndexRuler(liveLedger);
  // 仅在状态切换 / 初始化 / 核验结束后测量；滚动路径不调用本函数。
  liveRuler.measure(liveState, liveSource);
  updateLiveReadouts();
}

function updateLiveReadouts() {
  liveReadCountEl.textContent = String(liveLedger.headingReads);
  liveReadsEl.textContent = `实时尺几何读取：${liveLedger.headingReads} 次`;
}

function locateToHeading(id) {
  const index = liveRuler.indexes.get(liveState);
  if (!index) return;
  const entry = index.entries.find((e) => e.id === id);
  if (!entry) return;
  doc.scroller.scrollTop = entry.top; // 内容坐标系 top 即目标 scrollTop
  updateLive();
}

let rafPending = false;
doc.scroller.addEventListener(
  'scroll',
  () => {
    if (rafPending) return;
    rafPending = true;
    requestAnimationFrame(() => {
      rafPending = false;
      updateLive();
    });
  },
  { passive: true },
);

function updateLive() {
  const y = doc.scroller.scrollTop;
  const hit = liveRuler.resolve(liveState, y);
  scrollYEl.textContent = String(Math.round(y));

  const activeId = hit ? hit.id : null;
  rulerList.querySelectorAll('.ruler-item').forEach((btn) => {
    btn.classList.toggle('active', btn.dataset.id === activeId);
  });

  if (hit) {
    currentTitle.textContent = `${hit.id.toUpperCase()} · ${HEADINGS[hit.order].title}`;
    currentTitle.classList.remove('is-empty');
    liveAnswerEl.textContent = `${hit.id} · ${HEADINGS[hit.order].title}`;
  } else {
    currentTitle.textContent = '尚未越过第一个标题（y 小于 H01 顶部 24px）';
    currentTitle.classList.add('is-empty');
    liveAnswerEl.textContent = '—（当前位置之前无标题）';
  }
  currentMeta.textContent = `scrollTop = ${Math.round(y)} px ｜ 缓存解析 ${liveRuler.resolveCalls} 次（零几何读取）`;
  updateLiveReadouts();
}

function syncToggleUI() {
  const collapsed = doc.isCollapsed();
  headerCollapseBtn.textContent = collapsed ? '展开折叠区' : '折叠折叠区';
  headerCollapseBtn.setAttribute('aria-pressed', String(collapsed));
  stateBadge.textContent = collapsed ? '折叠区：已折叠' : '折叠区：展开';
  stateBadge.className = `badge ${collapsed ? 'badge-collapsed' : 'badge-expanded'}`;
}

headerCollapseBtn.addEventListener('click', () => {
  doc.toggle(); // onToggle 回调中同步 UI 并重建实时快照
});

// 窗口尺寸变化可能影响布局（本夹具为固定像素，仍做保守重建，计入实时尺自己的台账）。
let resizeTimer = null;
window.addEventListener('resize', () => {
  clearTimeout(resizeTimer);
  resizeTimer = setTimeout(() => {
    refreshLiveRuler();
    updateLive();
  }, 150);
});

// ---------------------------------------------------------------------------
// 核验台
// ---------------------------------------------------------------------------

let lastReport = null;

function runAndRender() {
  runBtn.disabled = true;
  verifyStatus.textContent = '正在真实 DOM 上执行双状态 32/45 批次、同高边界与朴素对照…';
  // 让出一帧，使“运行中”状态先绘制；核验本身全部为同步几何读取与计算。
  setTimeout(() => {
    try {
      const report = runFullVerification(doc);
      lastReport = report;
      renderReport(report, reportRoot);
      jsonIsland.textContent = JSON.stringify(report);
      const summary = summarizeReport(report);
      document.documentElement.dataset.verdict = report.verdict;
      document.title = `索引尺核验：${report.verdict} · ${summary.checksPassed}/${summary.checksTotal} 断言通过`;
      verifyStatus.textContent = `核验完成：${report.verdict}（${summary.checksPassed}/${summary.checksTotal} 项断言通过；缓存读取 ${summary.cachedHeadingReads}/${summary.budgetLimit}）`;
      // runFullVerification 结束时把文档恢复为展开态，同步实时尺与按钮。
      syncToggleUI();
      refreshLiveRuler();
      updateLive();
    } catch (err) {
      document.documentElement.dataset.verdict = 'ERROR';
      verifyStatus.textContent = `核验执行异常：${err && err.message ? err.message : String(err)}`;
      // 保留错误信息到 JSON 岛，便于无头核验定位。
      jsonIsland.textContent = JSON.stringify({ verdict: 'ERROR', error: String(err && err.stack || err) });
      throw err;
    } finally {
      runBtn.disabled = false;
    }
  }, 40);
}

runBtn.addEventListener('click', runAndRender);

window.__INDEX_RULER_DEMO__ = {
  runVerification: runAndRender,
  getReport: () => lastReport,
  doc,
};

// 样式表加载完成后再做首次几何测量，避免字体/样式未就绪造成偏差。
window.addEventListener('load', () => {
  syncToggleUI();
  refreshLiveRuler();
  updateLive();
  runAndRender();
});
