/**
 * app.js — index.html 的装配层：把 Store / Renderer / Monitor / 导出面板接起来。
 * 所有状态变更都经由 ShareStore 的同一套动作，按钮点击与核验脚本调用的是同一条路径。
 */

import { ShareStore } from './store.js';
import { PreviewRenderer } from './share-renderer.js';
import { StabilityMonitor } from './stability-monitor.js';
import { findDraftLeaks } from './share-model.js';

const $ = (selector) => document.querySelector(selector);

function setTextIfChanged(element, value) {
  if (!element) return;
  const next = String(value ?? '');
  if (element.textContent !== next) element.textContent = next;
}

function downloadText(filename, text, mime = 'application/json') {
  const blob = new Blob([text], { type: `${mime};charset=utf-8` });
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement('a');
  anchor.href = url;
  anchor.download = filename;
  document.body.appendChild(anchor);
  anchor.click();
  anchor.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

async function copyText(text) {
  try {
    if (navigator.clipboard && window.isSecureContext) {
      await navigator.clipboard.writeText(text);
      return true;
    }
  } catch {
    // 落到下面的传统方式
  }
  try {
    const ta = document.createElement('textarea');
    ta.value = text;
    ta.style.position = 'fixed';
    ta.style.opacity = '0';
    document.body.appendChild(ta);
    ta.select();
    const ok = document.execCommand('copy');
    ta.remove();
    return ok;
  } catch {
    return false;
  }
}

function boot() {
  const listEl = $('#previewList');
  const outputEl = $('#exportOutput');
  const leakStatusEl = $('#leakStatus');
  const countSegEl = $('#countSeg');
  const swapBtn = $('#swapOrderBtn');
  const orderReadout = $('#orderReadout');
  const previewCountEl = $('#previewCount');
  const stabilityReadoutEl = $('#stabilityReadout');
  const exportNowBtn = $('#exportNowBtn');
  const copyTextBtn = $('#copyTextBtn');
  const copyJsonBtn = $('#copyJsonBtn');
  const downloadBtn = $('#downloadBtn');
  const tabs = [...document.querySelectorAll('.tab[data-format]')];

  const store = new ShareStore({ count: 32 });
  const renderer = new PreviewRenderer(listEl, {
    onToggleTitle: (cardId) => store.toggleTitle(cardId),
  });
  const monitor = new StabilityMonitor(listEl, renderer);

  let format = 'text';
  let copyFlashTimer = null;

  function currentOutput() {
    return format === 'json' ? store.exportJSON() : store.exportText();
  }

  function renderExport() {
    const text = currentOutput();
    setTextIfChanged(outputEl, text);

    // 对“当前可见格式”和另一种格式都做泄漏扫描，确保任何导出路径都干净。
    const leaks = [
      ...findDraftLeaks(store.exportText(), store.cards),
      ...findDraftLeaks(store.exportJSON(), store.cards),
    ];
    if (leaks.length === 0) {
      leakStatusEl.classList.remove('is-bad');
      leakStatusEl.textContent =
        `草稿泄漏扫描：通过 —— 文本/JSON 两种公开副本共 ${store.cards.length} 个组件，0 处内部草稿命中。`;
    } else {
      leakStatusEl.classList.add('is-bad');
      const ids = [...new Set(leaks.map((l) => l.cardId))].join(', ');
      leakStatusEl.textContent = `草稿泄漏扫描：发现 ${leaks.length} 处命中（${ids}），导出已被拦截，请检查投影逻辑。`;
    }
    return leaks.length === 0;
  }

  function updateControls() {
    for (const btn of countSegEl.querySelectorAll('[data-count]')) {
      const active = Number(btn.dataset.count) === store.cards.length;
      btn.classList.toggle('is-active', active);
      btn.setAttribute('aria-pressed', String(active));
    }
    setTextIfChanged(previewCountEl, `${store.cards.length} 张卡片`);
    const label = store.slotOrder.map((k) => (k === 'named' ? '具名插槽' : '无名插槽')).join(' → ');
    setTextIfChanged(orderReadout, label);
    const removals = monitor.removalCount();
    setTextIfChanged(
      stabilityReadoutEl,
      removals > 0 ? `卡片根节点移出/替换：${removals}` : '卡片根节点移出/替换：0',
    );
    stabilityReadoutEl.classList.toggle('pill-warn', removals > 0);
  }

  function sync() {
    renderer.render(store.cards, store.slotOrder);
    updateControls();
    renderExport();
  }

  store.subscribe(() => {
    sync();
  });

  // —— 控件事件 ——
  countSegEl.addEventListener('click', (event) => {
    const btn = event.target.closest('button[data-count]');
    if (!btn) return;
    store.setCount(Number(btn.dataset.count));
  });

  swapBtn.addEventListener('click', () => store.swapSlotOrder());

  exportNowBtn.addEventListener('click', () => {
    const clean = renderExport();
    outputEl.classList.remove('is-flash');
    // 强制重排以重放动画
    void outputEl.offsetWidth;
    outputEl.classList.add('is-flash');
    exportNowBtn.textContent = clean ? '已导出（内容为最新）' : '导出发现泄漏';
    setTimeout(() => { exportNowBtn.textContent = '立即导出公开副本'; }, 1200);
  });

  tabs.forEach((tab) => {
    tab.addEventListener('click', () => {
      format = tab.dataset.format;
      tabs.forEach((t) => {
        const active = t === tab;
        t.classList.toggle('is-active', active);
        t.setAttribute('aria-selected', String(active));
      });
      renderExport();
    });
  });

  copyTextBtn.addEventListener('click', async () => {
    const ok = await copyText(store.exportText());
    copyTextBtn.textContent = ok ? '已复制文本 ✓' : '复制失败（请手动选择）';
    clearTimeout(copyFlashTimer);
    copyFlashTimer = setTimeout(() => { copyTextBtn.textContent = '复制文本'; }, 1500);
  });

  copyJsonBtn.addEventListener('click', async () => {
    const ok = await copyText(store.exportJSON());
    copyJsonBtn.textContent = ok ? '已复制 JSON ✓' : '复制失败（请手动选择）';
    clearTimeout(copyFlashTimer);
    copyFlashTimer = setTimeout(() => { copyJsonBtn.textContent = '复制 JSON'; }, 1500);
  });

  downloadBtn.addEventListener('click', () => {
    downloadText(
      `share-public-copy-${store.cards.length}-${store.slotOrder.join('-')}.json`,
      store.exportJSON(),
      'application/json',
    );
  });

  // 周期性刷新稳定性读数（MutationObserver 事件是同步记录的，这里只更新文案）。
  setInterval(updateControls, 500);

  // 首次渲染
  sync();

  // 对外暴露稳定自动化接口：核验页与外部脚本可驱动与 UI 完全相同的动作。
  window.ShareStudio = Object.freeze({
    store,
    renderer,
    monitor,
    get format() { return format; },
    setFormat(next) {
      format = next === 'json' ? 'json' : 'text';
      tabs.forEach((t) => {
        const active = t.dataset.format === format;
        t.classList.toggle('is-active', active);
        t.setAttribute('aria-selected', String(active));
      });
      renderExport();
    },
    refreshExport: renderExport,
    getExportText: () => store.exportText(),
    getExportJSON: () => store.exportJSON(),
    /** 供核验脚本读取当前可见导出节点文本（默认文本标签页）。 */
    getVisibleExportText: () => outputEl.textContent,
  });

  // 便于控制台人工核验
  console.info('[ShareStudio] 已就绪：window.ShareStudio 可用于核验；打开 verify.html 运行题面场景。');
}

if (document.readyState === 'loading') {
  document.addEventListener('DOMContentLoaded', boot, { once: true });
} else {
  boot();
}
