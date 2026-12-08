/**
 * 预览台页面接线（浏览器端）。
 * 纯前端、零依赖、无网络请求；所有数据来自 ./data.js 的合成样例。
 */

import { COMPONENTS } from './data.js';
import {
  LAYOUT_LABELS,
  normalizeLayout,
  renderGridHtml,
  findDraftLeaks,
  nowMs,
} from './slot-engine.js';
import { buildExportBundle, serializeBundle } from './export.js';
import { runSuite } from '../tests/suite.mjs';

const state = {
  layout: 'template', // 'template' | 'swapped'
  lastExport: null,
  lastExportJson: null,
};

const mount = document.getElementById('preview-mount');
const orderChips = document.getElementById('order-chips');
const swapButton = document.getElementById('swap-order');
const exportButton = document.getElementById('export-json');
const rerunButton = document.getElementById('rerun-checks');
const perfMeter = document.getElementById('perf-meter');
const selfcheck = document.getElementById('selfcheck');
const selfcheckBanner = document.getElementById('selfcheck-banner');
const selfcheckSummary = document.getElementById('selfcheck-summary');
const selfcheckCount = document.getElementById('selfcheck-count');
const selfcheckToggle = document.getElementById('selfcheck-toggle');
const checkList = document.getElementById('check-list');

/* ---------------- 渲染 ---------------- */

function layoutChipHtml(layout) {
  const order = normalizeLayout(layout);
  const labelOf = (name) => (name === 'title' ? '具名 title' : '无名 default');
  return order
    .map((name, index) => `${index === 0 ? '' : '<span class="arrow">→</span>'}<b>${labelOf(name)}</b>`)
    .join(' ');
}

function renderPreview() {
  const started = nowMs();
  mount.innerHTML = renderGridHtml(COMPONENTS, state.layout);
  const elapsed = nowMs() - started;
  perfMeter.textContent = `渲染耗时：${elapsed.toFixed(2)} ms（32 张卡片）`;
  orderChips.innerHTML = layoutChipHtml(state.layout);
  const swapped = state.layout === 'swapped';
  swapButton.setAttribute('aria-pressed', String(swapped));
  swapButton.textContent = swapped ? '恢复模板插槽顺序' : '交换插槽顺序';
}

function getGrid() {
  return document.getElementById('preview-grid');
}

/* ---------------- 导出（浏览器下载 + 全局 API） ---------------- */

function buildCurrentExport() {
  const bundle = buildExportBundle(COMPONENTS, state.layout);
  state.lastExport = bundle;
  state.lastExportJson = serializeBundle(bundle);
  return bundle;
}

function downloadCurrentExport() {
  const bundle = buildCurrentExport();
  const filename =
    state.layout === 'swapped'
      ? 'share-components.swapped.export.json'
      : 'share-components.export.json';
  const blob = new Blob([state.lastExportJson], { type: 'application/json;charset=utf-8' });
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement('a');
  anchor.href = url;
  anchor.download = filename;
  anchor.rel = 'noopener';
  document.body.appendChild(anchor);
  anchor.click();
  anchor.remove();
  // 给下载启动一点时间再释放对象 URL。
  setTimeout(() => URL.revokeObjectURL(url), 4000);
  return { filename, count: bundle.count, markers: bundle.draftMarkers.length };
}

/* ---------------- 页面自检面板 ---------------- */

function runLiveDomChecks() {
  const items = [];
  const grid = getGrid();
  const cards = grid ? Array.from(grid.querySelectorAll('[data-share-card]')) : [];

  items.push({
    name: `实时 DOM：预览网格中渲染了 ${cards.length} 张分享卡片`,
    ok: cards.length === 32,
    message: `期望 32，实际 ${cards.length}`,
  });

  const expectedSequence = normalizeLayout(state.layout);
  let sequenceOk = true;
  let sequenceDetail = '';
  cards.forEach((card) => {
    const seq = Array.from(card.querySelectorAll('[data-slot]')).map((el) => el.dataset.slot);
    if (seq.join(',') !== expectedSequence.join(',')) {
      sequenceOk = false;
      sequenceDetail = `${card.dataset.shareCard} 序列=${seq.join('>')}`;
    }
  });
  items.push({
    name: `实时 DOM：每张卡片插槽序列均为 ${expectedSequence.join(' → ')}（${LAYOUT_LABELS[state.layout]}）`,
    ok: sequenceOk,
    message: sequenceDetail,
  });

  const fallbackCount = grid ? grid.querySelectorAll('[data-title-source="fallback"]').length : -1;
  const distributedCount = grid ? grid.querySelectorAll('[data-title-source="distributed"]').length : -1;
  items.push({
    name: '实时 DOM：16 个省略标题组件显示合法后备标题，16 个显示已分发标题',
    ok: fallbackCount === 16 && distributedCount === 16,
    message: `fallback=${fallbackCount}, distributed=${distributedCount}`,
  });

  const gridLeaks = grid ? findDraftLeaks(grid.textContent || '', COMPONENTS, { includeMarkers: true }) : [{ id: 'grid', kind: 'missing' }];
  items.push({
    name: '实时 DOM：屏幕可见文本中草稿正文/密令/私有句/标记/ref 全部为零',
    ok: gridLeaks.length === 0,
    message: gridLeaks.map((l) => `${l.id}:${l.kind}`).join('；'),
  });

  const bodyLeaks = findDraftLeaks(document.body.textContent || '', COMPONENTS, { includeMarkers: true });
  items.push({
    name: '实时 DOM：整页文本（含工具栏与面板）不含任何草稿敏感串或标记值',
    ok: bodyLeaks.length === 0,
    message: bodyLeaks.map((l) => `${l.id}:${l.kind}`).join('；'),
  });

  const bundle = buildCurrentExport();
  const exportLeaks = findDraftLeaks(state.lastExportJson, COMPONENTS, { includeMarkers: false });
  const markersOk = bundle.count === 32 && bundle.draftMarkers.length === 32 &&
    COMPONENTS.every((c) => state.lastExportJson.includes(c.internalDraft.marker));
  items.push({
    name: '实时导出：当前布局导出 32 条记录，32 个草稿标记齐全且草稿正文零泄漏',
    ok: markersOk && exportLeaks.length === 0,
    message: `count=${bundle.count}, leaks=${exportLeaks.length}`,
  });

  return items;
}

function renderSelfCheck() {
  const suite = runSuite();
  const live = runLiveDomChecks();
  const all = [
    ...suite.results.map((r) => ({ name: r.name, ok: r.ok, message: r.message })),
    ...live,
  ];
  const failed = all.filter((item) => !item.ok);
  const passed = all.length - failed.length;

  checkList.innerHTML = all
    .map((item) => {
      const mark = item.ok ? '✓' : '✕';
      const detail = item.ok ? '' : `<span class="detail">${escapeForHtml(item.message || '失败')}</span>`;
      return `<li class="${item.ok ? 'pass' : 'fail'}"><span class="mark" aria-hidden="true">${mark}</span><span>${escapeForHtml(item.name)}${detail}</span></li>`;
    })
    .join('');

  selfcheck.dataset.status = failed.length === 0 ? 'pass' : 'fail';
  selfcheckSummary.textContent = failed.length === 0
    ? `核验通过：插槽顺序、后备替换、交换验收、草稿最小化与导出标记全部满足（逻辑套件 ${suite.passed}/${suite.total} + 实时 DOM ${live.length} 项）`
    : `核验发现 ${failed.length} 项失败（共 ${all.length} 项），请展开明细`;
  selfcheckCount.textContent = `${passed}/${all.length} 通过`;
  selfcheckToggle.textContent = selfcheck.classList.contains('open') ? '收起明细' : '展开明细';
  return { passed, failed, total: all.length, suite };
}

function escapeForHtml(value) {
  return String(value)
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;');
}

/* ---------------- 事件 ---------------- */

swapButton.addEventListener('click', () => {
  state.layout = state.layout === 'template' ? 'swapped' : 'template';
  renderPreview();
  renderSelfCheck();
});

exportButton.addEventListener('click', () => {
  const result = downloadCurrentExport();
  const original = exportButton.textContent;
  exportButton.textContent = `已导出 ${result.count} 个组件（${result.markers} 个草稿标记）✓`;
  window.setTimeout(() => {
    exportButton.textContent = original;
  }, 2600);
});

rerunButton.addEventListener('click', () => {
  renderSelfCheck();
});

selfcheckBanner.addEventListener('click', () => {
  const open = selfcheck.classList.toggle('open');
  selfcheckBanner.setAttribute('aria-expanded', String(open));
  selfcheckToggle.textContent = open ? '收起明细' : '展开明细';
});

/* ---------------- 对外稳定 API（供核验脚本 / 控制台使用） ---------------- */

window.SharePreview = Object.freeze({
  components: COMPONENTS,
  getState: () => ({ layout: state.layout, lastExportCount: state.lastExport?.count ?? null }),
  setLayout(layout) {
    state.layout = layout === 'swapped' ? 'swapped' : 'template';
    renderPreview();
    renderSelfCheck();
    return state.layout;
  },
  swapLayout() {
    swapButton.click();
    return state.layout;
  },
  buildExport: () => buildCurrentExport(),
  getLastExport: () => state.lastExport,
  downloadExport: () => downloadCurrentExport(),
  runSuite: () => runSuite(),
  renderSelfCheck: () => renderSelfCheck(),
});

/* ---------------- 启动 ---------------- */

renderPreview();
renderSelfCheck();

/* ---------------- headless 自动端到端场景（index.html?autotest=1） ---------------- */

function runAutotestScenario() {
  const resultEl = document.getElementById('autotest-result');
  const lines = [];
  const check = (condition, message) => {
    if (!condition) throw new Error(message);
    lines.push(message);
  };

  try {
    const grid = getGrid();
    const cards = Array.from(grid.querySelectorAll('[data-share-card]'));
    check(cards.length === 32, `初始渲染 32 张卡片（实际 ${cards.length}）`);

    const firstSeq = Array.from(cards[0].querySelectorAll('[data-slot]')).map((el) => el.dataset.slot);
    check(JSON.stringify(firstSeq) === JSON.stringify(['title', 'default']), `初始首卡序列 title→default（实际 ${firstSeq.join('→')}）`);

    const fallbackTitles = grid.querySelectorAll('[data-title-source="fallback"]').length;
    const distributedTitles = grid.querySelectorAll('[data-title-source="distributed"]').length;
    check(fallbackTitles === 16 && distributedTitles === 16, `标题来源 16 后备 / 16 分发（实际 ${fallbackTitles}/${distributedTitles}）`);

    let leaks = findDraftLeaks(grid.textContent || '', COMPONENTS, { includeMarkers: true });
    check(leaks.length === 0, `初始屏幕网格零草稿/标记泄漏（${leaks.length} 处）`);

    // 真实点击“交换插槽顺序”按钮。
    swapButton.click();
    const afterSwap = Array.from(getGrid().querySelectorAll('[data-share-card]'));
    const swappedSeq = Array.from(afterSwap[0].querySelectorAll('[data-slot]')).map((el) => el.dataset.slot);
    check(JSON.stringify(swappedSeq) === JSON.stringify(['default', 'title']), `点击交换后首卡序列 default→title（实际 ${swappedSeq.join('→')}）`);
    check(swapButton.getAttribute('aria-pressed') === 'true', '交换按钮 aria-pressed=true');

    leaks = findDraftLeaks(getGrid().textContent || '', COMPONENTS, { includeMarkers: true });
    check(leaks.length === 0, `交换后屏幕网格仍零草稿/标记泄漏（${leaks.length} 处）`);

    // 转义样本在真实 DOM 中以文本节点存在，且没有生成被注入的元素。
    const card03 = getGrid().querySelector('[data-share-card="share-03"]');
    check(Boolean(card03), '存在 share-03 卡片（含转义样本）');
    check(card03.textContent.includes('<img src="synthetic-03.png"'), '特殊字符以文本形式呈现（实体被解析为可见字符）');
    const injectedImg = Array.from(card03.querySelectorAll('img')).some((img) => (img.getAttribute('src') || '').includes('synthetic-03'));
    check(!injectedImg && card03.querySelectorAll('script').length === 0, '转义样本未生成真实 img/script 元素');

    // 真实点击导出按钮（当前为交换后布局），检查写入 API 的导出副本。
    exportButton.click();
    const exported = state.lastExport;
    check(Boolean(exported) && exported.count === 32, `点击导出后 bundle 含 32 条（实际 ${exported?.count}）`);
    check(exported.layout === 'default > title', `交换后导出布局标记正确（${exported.layout}）`);
    const markerMissing = COMPONENTS.filter((c) => !state.lastExportJson.includes(c.internalDraft.marker));
    check(markerMissing.length === 0, `导出 JSON 中 32 个草稿标记全部找回（缺失 ${markerMissing.length}）`);
    const exportLeaks = findDraftLeaks(state.lastExportJson, COMPONENTS, { includeMarkers: false });
    check(exportLeaks.length === 0, `导出 JSON 不含任何草稿正文（${exportLeaks.length} 处）`);
    const swappedRecordsOk = exported.components.every((r) => r.slotOrder.join('>') === 'default>title');
    check(swappedRecordsOk, '32 条导出记录的 slotOrder 均为交换后顺序');

    // 整页文本（含自检面板）扫描。
    const pageLeaks = findDraftLeaks(document.body.textContent || '', COMPONENTS, { includeMarkers: true });
    check(pageLeaks.length === 0, `整页文本零草稿敏感串与标记值（${pageLeaks.length} 处）`);

    resultEl.textContent = `AUTOTEST_RESULT: PASS（${lines.length} 项端到端检查）`;
    resultEl.dataset.result = 'pass';
    document.title = 'AUTOTEST PASS';
    return true;
  } catch (error) {
    resultEl.textContent = `AUTOTEST_RESULT: FAIL：${error?.message || String(error)}`;
    resultEl.dataset.result = 'fail';
    document.title = 'AUTOTEST FAIL';
    // 同时把失败原因挂到控制台，便于 headless 日志排查。
    console.error('[autotest] failed:', error);
    return false;
  }
}

if (new URLSearchParams(window.location.search).get('autotest') === '1') {
  // 等当前模块同步渲染与自检完成后立即执行（本脚本位于 body 末尾且为 module，DOM 已就绪）。
  runAutotestScenario();
}
