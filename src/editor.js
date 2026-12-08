// src/editor.js
// Browser editor controller: builds the whole interactive UI into a mount node
// and drives the framework-agnostic TableHistory model. Also used by the
// in-browser DOM smoke tests against a detached mount.

import { h, clearNode, formatBytes, truncate } from './ui.js';
import { TableHistory, utf8Bytes, BUDGET_BYTES, rowColOf } from './core.js';
import { runScenario, STANDARD_SCENARIOS } from './benchmark.js';
import {
  saveHistory,
  loadHistory,
  clearHistory,
  buildBundle,
  historyFromBundle,
  downloadText,
  storageAvailable,
  ARCHIVE_KEY,
  CURRENT_KEY,
} from './persistence.js';

const SCENARIO_BY_ID = {
  s32: STANDARD_SCENARIOS[0],
  s45: STANDARD_SCENARIOS[1],
  '32': STANDARD_SCENARIOS[0],
  '45': STANDARD_SCENARIOS[1],
};

export function createEditor(mount, options = {}) {
  const useStorage = options.persist !== false && typeof localStorage !== 'undefined';
  const storage = options.storage || (useStorage ? localStorage : null);
  const hasStorage = storage ? storageAvailable(storage) : false;

  let history = options.initialHistory || new TableHistory({ rows: 32, cols: 4 });
  let lastBenchmark = null;
  let statusMessage = '';
  let statusKind = 'info';

  const refs = {};

  const root = h('div', { class: 'editor-root' });
  mount.appendChild(root);

  buildShell();
  bindEvents();
  renderAll();

  function buildShell() {
    // ---- Toolbar ----
    const scenarioButtons = STANDARD_SCENARIOS.map((spec) =>
      h('button', {
        class: 'btn btn-primary',
        'data-action': 'scenario-' + spec.id,
        title: '用确定性合成数据执行 ' + spec.count + ' 次单格编辑',
      }, spec.label),
    );
    const toolbar = h('div', { class: 'toolbar' },
      h('div', { class: 'btn-group', role: 'group', 'aria-label': '合成验收场景' },
        scenarioButtons[0], scenarioButtons[1],
        h('button', { class: 'btn', 'data-action': 'blank-32' }, '空白 32×4'),
        h('button', { class: 'btn', 'data-action': 'blank-45' }, '空白 45×4'),
      ),
      h('div', { class: 'btn-group', role: 'group', 'aria-label': '撤销导航' },
        (refs.undoBtn = h('button', { class: 'btn', 'data-action': 'undo', title: '撤销一轮 (Ctrl/⌘+Z)' }, '↶ 撤销')),
        (refs.redoBtn = h('button', { class: 'btn', 'data-action': 'redo', title: '重做一轮 (Ctrl/⌘+Shift+Z)' }, '↷ 重做')),
        (refs.tipBtn = h('button', { class: 'btn', 'data-action': 'tip' }, '回到最新轮')),
      ),
    );

    refs.banner = h('div', { class: 'view-banner', hidden: true },
      h('span', { 'data-banner-text': '' }),
      h('button', { class: 'btn btn-small', 'data-action': 'tip' }, '回到最新'),
    );
    refs.bannerText = refs.banner.querySelector('[data-banner-text]');

    // ---- Table ----
    refs.theadRow = h('tr', {}, h('th', { class: 'row-head-corner' }, '行\\列'));
    for (let c = 0; c < history.cols; c++) {
      refs.theadRow.appendChild(h('th', { scope: 'col' }, '列 ' + (c + 1)));
    }
    refs.thead = h('thead', {}, refs.theadRow);
    refs.tbody = h('tbody', { 'data-role': 'tbody' });
    refs.table = h('table', { class: 'grid', 'aria-label': '可编辑表格' }, refs.thead, refs.tbody);
    const tableScroll = h('div', { class: 'table-scroll' }, refs.table);

    refs.roundStatus = h('span', { class: 'round-status' });
    const statusbar = h('div', { class: 'statusbar' },
      refs.roundStatus,
      h('span', { class: 'hint' }, '单击单元格输入，失焦或按 Enter 提交一轮；Esc 取消本次输入'),
    );

    const editorCard = h('section', { class: 'card editor-card' }, toolbar, refs.banner, tableScroll, statusbar);

    // ---- Meter panel ----
    refs.archiveBytes = h('span', { class: 'meter-value', 'data-meter': 'archive-bytes' }, '–');
    refs.budgetBadge = h('span', { class: 'badge badge-idle', 'data-meter': 'budget-badge' }, '待测量');
    refs.progressBar = h('div', { class: 'progress-bar-inner', 'data-meter': 'progress' });
    refs.progress = h('div', { class: 'progress', role: 'progressbar', 'aria-valuemin': '0', 'aria-valuemax': String(BUDGET_BYTES) }, refs.progressBar);
    refs.encoding = h('dd', {}, '–');
    refs.archiveBytesDetail = h('dd', {}, '–');
    refs.plainBytes = h('dd', {}, '–');
    refs.currentBytes = h('dd', {}, '–');
    refs.naiveBytes = h('dd', {}, '–');
    refs.ratio = h('dd', {}, '–');
    refs.meterNote = h('p', { class: 'meter-note' }, '预算口径：撤销档案序列化文本按 UTF-8 计字节，上限 16 KiB = 16384 B。');
    refs.meterPanel = h('section', { class: 'card panel meter-panel', 'data-meter-panel': '' },
      h('h2', {}, '撤销档案体积'),
      h('div', { class: 'meter-main' },
        refs.archiveBytes,
        h('span', { class: 'meter-budget' }, '/ 16 KiB'),
        refs.budgetBadge,
      ),
      refs.progress,
      h('dl', { class: 'meter-rows' },
        h('div', {}, h('dt', {}, '持久化编码'), refs.encoding),
        h('div', {}, h('dt', {}, '档案字节（UTF-8）'), refs.archiveBytesDetail),
        h('div', {}, h('dt', {}, '未压缩 FTU1 字节'), refs.plainBytes),
        h('div', {}, h('dt', {}, '当前表格字节（锚点，另存）'), refs.currentBytes),
        h('div', {}, h('dt', {}, '朴素全快照基线（本时间线实测）'), refs.naiveBytes),
        h('div', {}, h('dt', {}, '基线 / 档案'), refs.ratio),
      ),
      refs.meterNote,
    );

    // ---- Timeline panel ----
    refs.timelineCount = h('span', { class: 'count' }, '');
    refs.timeline = h('ol', { class: 'timeline', 'aria-label': '历史轮次' });
    const timelinePanel = h('section', { class: 'card panel timeline-panel' },
      h('h2', {}, '历史轮次 ', refs.timelineCount),
      refs.timeline,
    );

    // ---- Persistence panel ----
    refs.persistStatus = h('p', { class: 'persist-status' }, '存储状态检测中…');
    refs.importFile = h('input', { type: 'file', accept: 'application/json,.json', 'data-role': 'import-file', hidden: true });
    const persistPanel = h('section', { class: 'card panel persist-panel' },
      h('h2', {}, '持久化与关闭复原'),
      refs.persistStatus,
      h('div', { class: 'btn-col' },
        h('button', { class: 'btn', 'data-action': 'save' }, '立即保存到 localStorage'),
        h('button', { class: 'btn', 'data-action': 'reload-drill' }, '保存并刷新页面（关闭复原演练）'),
        h('button', { class: 'btn', 'data-action': 'export-archive' }, '导出撤销档案 (.ftu)'),
        h('button', { class: 'btn', 'data-action': 'export-bundle' }, '导出复原包 (.json)'),
        h('label', { class: 'file-btn' }, '导入复原包 (.json)', refs.importFile),
        h('button', { class: 'btn btn-danger', 'data-action': 'clear' }, '清空持久数据并重置为 32×4'),
      ),
    );

    const sidebar = h('aside', { class: 'sidebar' }, refs.meterPanel, timelinePanel, persistPanel);
    root.appendChild(h('div', { class: 'workspace-grid' }, editorCard, sidebar));
  }

  function bindEvents() {
    root.addEventListener('click', onRootClick);
    refs.tbody.addEventListener('change', onCellChange);
    refs.tbody.addEventListener('keydown', onCellKeydown);
    refs.importFile.addEventListener('change', onImportFile);
    root.addEventListener('keydown', onRootKeydown);
  }

  function onRootClick(event) {
    const btn = event.target.closest('[data-action]');
    if (!btn || !root.contains(btn)) return;
    const action = btn.dataset.action;
    switch (action) {
      case 'scenario-s32': loadScenario('s32'); break;
      case 'scenario-s45': loadScenario('s45'); break;
      case 'blank-32': reset(32, 4); break;
      case 'blank-45': reset(45, 4); break;
      case 'undo': undo(); break;
      case 'redo': redo(); break;
      case 'tip': goTo(history.length); break;
      case 'save': persist(true); flashStatus('已手动保存到 localStorage'); break;
      case 'reload-drill':
        persist(false);
        window.location.reload();
        break;
      case 'export-archive':
        downloadText(`ftu-undo-${history.rows}x${history.cols}-rounds-${history.length}.ftu`, history.toArchiveText());
        flashStatus('已导出撤销档案文本（UTF-8）');
        break;
      case 'export-bundle': {
        const bundle = buildBundle(history);
        downloadText(
          `ftu-recovery-bundle-${history.rows}x${history.cols}-rounds-${history.length}.json`,
          JSON.stringify(bundle, null, 2),
          'application/json;charset=utf-8',
        );
        flashStatus('已导出复原包（档案 + 当前表格）');
        break;
      }
      case 'clear':
        if (typeof window !== 'undefined' && window.confirm('确定清空 localStorage 中的撤销档案与当前表格，并重置为空白 32×4 吗？')) {
          clearHistory(storage);
          history = new TableHistory({ rows: 32, cols: 4 });
          lastBenchmark = null;
          renderAll();
          flashStatus('已清空持久数据并重置');
        }
        break;
      default:
        break;
    }
  }

  function onCellChange(event) {
    const input = event.target.closest('input.cell-input');
    if (!input || !refs.tbody.contains(input)) return;
    const r = Number(input.dataset.r);
    const c = Number(input.dataset.c);
    const result = history.commitCell(r, c, input.value);
    if (result.committed) {
      renderAll();
      persist(false);
    }
  }

  function onCellKeydown(event) {
    const input = event.target.closest('input.cell-input');
    if (!input) return;
    if (event.key === 'Enter') {
      event.preventDefault();
      input.blur(); // triggers change -> one committed round
    } else if (event.key === 'Escape') {
      event.preventDefault();
      const view = history.currentView();
      const [r, c] = [Number(input.dataset.r), Number(input.dataset.c)];
      input.value = view[r * history.cols + c];
      input.blur();
    }
  }

  function onRootKeydown(event) {
    const target = event.target;
    if (target && target.closest && target.closest('input,textarea,select,[contenteditable="true"]')) return;
    const key = event.key.toLowerCase();
    if ((event.metaKey || event.ctrlKey) && key === 'z') {
      event.preventDefault();
      if (event.shiftKey) redo();
      else undo();
    } else if ((event.metaKey || event.ctrlKey) && key === 'y') {
      event.preventDefault();
      redo();
    }
  }

  function onImportFile(event) {
    const file = event.target.files && event.target.files[0];
    if (!file) return;
    const reader = new FileReader();
    reader.onload = () => {
      try {
        const bundle = JSON.parse(String(reader.result));
        history = historyFromBundle(bundle);
        lastBenchmark = null;
        renderAll();
        persist(false);
        flashStatus('已导入复原包并复原到第 ' + history.length + ' 轮');
      } catch (err) {
        flashStatus('导入失败：' + (err && err.message ? err.message : err), 'error');
      } finally {
        refs.importFile.value = '';
      }
    };
    reader.onerror = () => flashStatus('读取文件失败', 'error');
    reader.readAsText(file, 'utf-8');
  }

  // ---- Rendering ----------------------------------------------------------

  function renderAll() {
    renderTable();
    renderTimeline();
    renderMeters();
    renderNavigation();
    renderPersistStatus();
  }

  function renderTable() {
    // Rebuild column headers when dimensions change.
    const currentCols = refs.theadRow.querySelectorAll('th[scope="col"]').length;
    if (currentCols !== history.cols) {
      clearNode(refs.theadRow);
      refs.theadRow.appendChild(h('th', { class: 'row-head-corner' }, '行\\列'));
      for (let c = 0; c < history.cols; c++) refs.theadRow.appendChild(h('th', { scope: 'col' }, '列 ' + (c + 1)));
    }
    clearNode(refs.tbody);
    const view = history.currentView();
    for (let r = 0; r < history.rows; r++) {
      const tr = h('tr', { dataset: { row: String(r) } });
      tr.appendChild(h('th', { class: 'row-head', scope: 'row' }, '行 ' + (r + 1)));
      for (let c = 0; c < history.cols; c++) {
        const i = r * history.cols + c;
        const td = h('td', { class: 'cell' });
        const input = h('input', {
          class: 'cell-input',
          type: 'text',
          value: view[i],
          dataset: { r: String(r), c: String(c) },
          'aria-label': `第${r + 1}行第${c + 1}列`,
          autocomplete: 'off',
          spellcheck: false,
        });
        td.appendChild(input);
        tr.appendChild(td);
      }
      refs.tbody.appendChild(tr);
    }
    refs.roundStatus.textContent = `正在查看第 ${history.cursor} / ${history.length} 轮 · 表格 ${history.rows}×${history.cols}（${history.rows * history.cols} 格）`;
  }

  function renderTimeline() {
    clearNode(refs.timeline);
    refs.timelineCount.textContent = `（${history.length} 轮）`;
    // Precompute every state once so each item can show the after-round value.
    const states = [];
    for (let k = 0; k <= history.length; k++) states.push(history.stateAt(k));

    const initial = h('li', { class: 'timeline-item' + (history.cursor === 0 ? ' is-current' : ''), dataset: { round: '0' } },
      h('button', { class: 'timeline-btn', 'data-round': '0', onClick: () => goTo(0) },
        h('span', { class: 'tl-round' }, '第 0 轮'),
        h('span', { class: 'tl-desc' }, '初始表格'),
      ),
    );
    refs.timeline.appendChild(initial);

    history.entries.forEach((entry, j) => {
      const round = j + 1;
      const [index, oldValue] = entry;
      const [r, c] = rowColOf(index, history.cols);
      const newValue = states[round][index];
      const desc = `行${r + 1}列${c + 1}：${truncate(oldValue === '' ? '∅（空）' : oldValue, 24)} → ${truncate(newValue === '' ? '∅（空）' : newValue, 24)}`;
      const item = h('li', {
        class: 'timeline-item' + (history.cursor === round ? ' is-current' : ''),
        dataset: { round: String(round) },
        title: `第 ${round} 轮：第 ${r + 1} 行第 ${c + 1} 列`,
      },
      h('button', { class: 'timeline-btn', 'data-round': String(round), onClick: () => goTo(round) },
        h('span', { class: 'tl-round' }, '#' + round),
        h('span', { class: 'tl-coord' }, `R${r + 1}C${c + 1}`),
        h('span', { class: 'tl-desc' }, desc),
      ),
      );
      refs.timeline.appendChild(item);
    });

    const current = refs.timeline.querySelector('.is-current');
    if (current && current.scrollIntoView) {
      try { current.scrollIntoView({ block: 'nearest' }); } catch { /* noop */ }
    }
  }

  function computeNaiveBytes() {
    // Live naive reference: one full 2D snapshot per post-edit round, exactly
    // the 85206-byte approach from the题面. Skip for very long timelines to
    // keep the meter cheap.
    if (history.length === 0) return 0;
    if (history.length > 200) return null;
    const snapshots = [];
    for (let k = 1; k <= history.length; k++) {
      const flat = history.stateAt(k);
      const grid = [];
      for (let r = 0; r < history.rows; r++) grid.push(flat.slice(r * history.cols, (r + 1) * history.cols));
      snapshots.push(grid);
    }
    return utf8Bytes(JSON.stringify(snapshots));
  }

  function renderMeters() {
    const info = history.archiveByteInfo();
    const currentBytes = utf8Bytes(history.toCurrentText());
    const naiveBytes = lastBenchmark ? lastBenchmark.naiveBytes : computeNaiveBytes();
    const ok = info.bytes <= BUDGET_BYTES;
    const pct = Math.max(0, Math.min(100, (info.bytes / BUDGET_BYTES) * 100));

    refs.archiveBytes.textContent = formatBytes(info.bytes);
    refs.archiveBytesDetail.textContent = `${info.bytes} B（${formatBytes(info.bytes)}）`;
    refs.plainBytes.textContent = `${info.plainBytes} B（${formatBytes(info.plainBytes)}）`;
    refs.encoding.textContent = info.encoding === 'FTUZ1' ? 'FTUZ1（LZ77+Base64，自动选择更小）' : 'FTU1（紧凑转义文本）';
    refs.currentBytes.textContent = `${currentBytes} B（${formatBytes(currentBytes)}）`;
    refs.naiveBytes.textContent = naiveBytes == null ? '轮次过多，省略' : `${naiveBytes} B（${formatBytes(naiveBytes)}）`;
    refs.ratio.textContent = naiveBytes ? (naiveBytes / info.bytes).toFixed(1) + ' ×' : '–';
    refs.progressBar.style.width = pct.toFixed(2) + '%';
    refs.progress.setAttribute('aria-valuenow', String(info.bytes));
    refs.progress.setAttribute('aria-valuetext', `${info.bytes} of ${BUDGET_BYTES} bytes`);

    refs.budgetBadge.textContent = ok ? 'PASS · ≤ 16 KiB' : 'FAIL · 超预算';
    refs.budgetBadge.className = 'badge ' + (ok ? 'badge-pass' : 'badge-fail');
    refs.progressBar.className = 'progress-bar-inner ' + (ok ? 'bar-ok' : 'bar-over');

    refs.meterPanel.dataset.archiveBytes = String(info.bytes);
    refs.meterPanel.dataset.plainArchiveBytes = String(info.plainBytes);
    refs.meterPanel.dataset.currentBytes = String(currentBytes);
    refs.meterPanel.dataset.naiveBytes = naiveBytes == null ? '' : String(naiveBytes);
    refs.meterPanel.dataset.budget = String(BUDGET_BYTES);
    refs.meterPanel.dataset.budgetOk = ok ? 'true' : 'false';
    refs.meterPanel.dataset.encoding = info.encoding;
    refs.meterPanel.dataset.rounds = String(history.length);
    refs.meterPanel.dataset.cursor = String(history.cursor);

    refs.meterNote.textContent = ok
      ? `达标：档案 ${info.bytes} B ≤ 16384 B，余量 ${BUDGET_BYTES - info.bytes} B。`
      : `超限：档案 ${info.bytes} B > 16384 B，需要更强的差分/压缩策略。`;
  }

  function renderNavigation() {
    refs.undoBtn.disabled = history.cursor === 0;
    refs.redoBtn.disabled = history.cursor === history.length;
    refs.tipBtn.disabled = history.cursor === history.length;
    const viewingPast = history.cursor < history.length;
    refs.banner.hidden = !viewingPast;
    if (viewingPast) {
      refs.bannerText.textContent = `正在查看第 ${history.cursor} 轮（共 ${history.length} 轮）的完整表格；此时在格中编辑会从该轮建立新分支并截断其后轮次。`;
    }
  }

  function renderPersistStatus() {
    if (!hasStorage) {
      refs.persistStatus.className = 'persist-status status-warn';
      refs.persistStatus.textContent = '当前环境无可用 localStorage（自检/隔离挂载）；可使用导出复原包验证持久化。';
      return;
    }
    const saved = statusMessage || `自动保存已启用 · 键 ${ARCHIVE_KEY} / ${CURRENT_KEY}`;
    refs.persistStatus.className = 'persist-status ' + (statusKind === 'error' ? 'status-error' : statusKind === 'ok' ? 'status-ok' : '');
    refs.persistStatus.textContent = saved;
  }

  function persist(manual) {
    if (!storage) {
      if (manual) flashStatus('当前挂载未启用存储', 'warn');
      return { ok: false };
    }
    try {
      const stats = saveHistory(history, storage);
      statusKind = 'ok';
      statusMessage = `已保存 ${new Date().toLocaleTimeString()} · 档案 ${stats.archiveBytes} B · 当前表格 ${stats.currentBytes} B`;
      renderPersistStatus();
      return { ok: true, stats };
    } catch (err) {
      statusKind = 'error';
      statusMessage = '保存失败：' + (err && err.message ? err.message : err);
      renderPersistStatus();
      return { ok: false, error: err };
    }
  }

  function flashStatus(message, kind = 'ok') {
    statusMessage = message;
    statusKind = kind;
    renderPersistStatus();
  }

  // ---- Public controller API ----------------------------------------------

  function loadScenario(idOrSpec) {
    const spec = typeof idOrSpec === 'string' ? SCENARIO_BY_ID[idOrSpec] : idOrSpec;
    if (!spec) throw new Error('unknown scenario: ' + idOrSpec);
    const result = runScenario(spec);
    history = result.history;
    lastBenchmark = result;
    renderAll();
    persist(false);
    flashStatus(`已载入 ${spec.label}：朴素基线 ${result.naiveBytes} B → 紧凑档案 ${result.archiveBytes} B`);
    return getState();
  }

  function reset(rows = 32, cols = 4) {
    history = new TableHistory({ rows, cols });
    lastBenchmark = null;
    renderAll();
    persist(false);
    flashStatus(`已重置为空白 ${rows}×${cols} 表格`);
    return getState();
  }

  function adopt(newHistory, message) {
    history = newHistory;
    lastBenchmark = null;
    renderAll();
    if (storage) persist(false);
    if (message) flashStatus(message);
    return getState();
  }

  function editCell(r, c, value) {
    const result = history.commitCell(r, c, value);
    if (result.committed) {
      renderAll();
      persist(false);
    }
    return { ...result, state: getState() };
  }

  function undo() {
    history.undo();
    renderTable();
    renderTimeline();
    renderNavigation();
    persist(false);
    return history.cursor;
  }

  function redo() {
    history.redo();
    renderTable();
    renderTimeline();
    renderNavigation();
    persist(false);
    return history.cursor;
  }

  function goTo(k) {
    history.goTo(k);
    renderTable();
    renderTimeline();
    renderNavigation();
    persist(false);
    return history.cursor;
  }

  function getState() {
    const info = history.archiveByteInfo();
    return {
      rows: history.rows,
      cols: history.cols,
      rounds: history.length,
      cursor: history.cursor,
      encoding: info.encoding,
      archiveText: info.text,
      archiveBytes: info.bytes,
      plainArchiveBytes: info.plainBytes,
      budgetBytes: BUDGET_BYTES,
      withinBudget: info.withinBudget,
      currentTable: history.currentView().slice(),
      latestTable: history.latest.slice(),
      entries: history.entries.map((e) => [e[0], e[1]]),
      naiveBytes: lastBenchmark ? lastBenchmark.naiveBytes : computeNaiveBytes(),
    };
  }

  // On first creation, report storage state once.
  renderPersistStatus();

  return {
    root,
    refs,
    get history() {
      return history;
    },
    loadScenario,
    reset,
    adopt,
    editCell,
    undo,
    redo,
    goTo,
    getState,
    persist,
    loadFromStorage() {
      const restored = loadHistory(storage);
      if (restored) {
        adopt(restored, '已从 localStorage 复原：恢复到最新第 ' + restored.length + ' 轮，可点击任意轮次查看完整表格');
      }
      return restored;
    },
  };
}
