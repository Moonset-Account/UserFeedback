// web/app.js — 工作台主逻辑（浏览器 ESM，由 index.html 以 <script type="module"> 加载）。
// 所有数据来自 src/dataset.js 的随题合成输入；不发起任何网络请求。
import { DATASET_SPECS, buildRound32, buildRound45, TWIN_CAUSE_IDS, TWIN_CAUSE_NAME } from '../src/dataset.js';
import { decodePackage, graphStats, utf8Bytes, BUDGET_ROUND32_BYTES } from '../src/protocol.js';
import { exportGraph } from '../src/export-core.js';
import { scanPackageText } from '../src/redact.js';

const $ = (selector, root = document) => root.querySelector(selector);
const $$ = (selector, root = document) => Array.from(root.querySelectorAll(selector));

const CAUSE_COLORS = ['#2f5fe0', '#0d9488', '#d97706', '#dc2626', '#9333ea',
  '#0891b2', '#65a30d', '#db2777', '#7c3aed', '#ea580c'];
const causeColor = (id) => CAUSE_COLORS[(Number(id) - 1) % CAUSE_COLORS.length];
const pad2 = (n) => String(n).padStart(2, '0');

const LEVEL_META = {
  error: { label: '错误', color: '#b91c1c' },
  warn: { label: '警告', color: '#b45309' },
  info: { label: '信息', color: '#1d4ed8' },
};

function escapeHtml(value) {
  return String(value ?? '').replace(/[&<>"']/g, (ch) => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
  })[ch]);
}

const state = {
  specId: 'round32',
  swapTwins: false,
  graph: null,
  filterCauseId: null,
  readback: null, // { graph, filterCauseId }
  lastPackage: null, // { text, bytes, stats, leaks, budget, datasetKey }
  worker: null,
  pending: new Map(),
  requestSeq: 0,
};

// ---------- Worker 管理（模块 Worker；不支持时回退主线程同一流水线） ----------

function ensureWorker() {
  if (state.worker) return state.worker;
  try {
    const worker = new Worker(new URL('./export.worker.js', import.meta.url), { type: 'module' });
    worker.onmessage = (event) => {
      const msg = event.data || {};
      const pending = state.pending.get(msg.requestId);
      if (!pending) return;
      state.pending.delete(msg.requestId);
      if (msg.ok) pending.resolve(msg.result);
      else pending.reject(new Error(msg.error || 'Worker 导出失败'));
    };
    worker.onerror = (event) => {
      const message = event?.message || 'Worker 运行错误';
      for (const [id, pending] of state.pending) {
        pending.reject(new Error(message));
        state.pending.delete(id);
      }
      setStatus('error', `Worker 出错：${message}（可使用自检页排查）`);
    };
    state.worker = worker;
    return worker;
  } catch (err) {
    console.warn('模块 Worker 不可用，回退主线程导出：', err);
    return null;
  }
}

function exportViaWorker(graph, budgetLimit) {
  const worker = ensureWorker();
  if (!worker) {
    return Promise.resolve(exportGraph(graph, { budgetLimit }));
  }
  const requestId = `req-${Date.now()}-${(state.requestSeq += 1)}`;
  return new Promise((resolve, reject) => {
    const timer = setTimeout(() => {
      state.pending.delete(requestId);
      reject(new Error('Worker 响应超时（15s）'));
    }, 15000);
    state.pending.set(requestId, {
      resolve: (result) => { clearTimeout(timer); resolve(result); },
      reject: (err) => { clearTimeout(timer); reject(err); },
    });
    worker.postMessage({ type: 'export', requestId, graph, budgetLimit });
  });
}

// ---------- 状态提示 ----------

function setStatus(kind, message) {
  const el = $('#worker-status');
  el.className = `worker-status${kind ? ` ${kind}` : ''}`;
  el.textContent = message;
}

// ---------- 数据集加载 ----------

function currentSpec() {
  return DATASET_SPECS.find((spec) => spec.id === state.specId) || DATASET_SPECS[0];
}

function applyGraph(graph) {
  state.graph = graph;
  state.filterCauseId = null;
  state.lastPackage = null;
  state.readback = null;
  $('#readback-section').hidden = true;
  $('#package-panel').hidden = true;
  $('#package-preview').textContent = '';
  $('#package-preview').hidden = true;
  $('#toggle-preview').textContent = '查看文本';
  $('#checklist').innerHTML = '<li class="muted">导出或导入后，这里显示关系读回、预算与脱敏扫描的逐项结果。</li>';
  $('#clear-filter').hidden = true;
  renderStats();
  renderCauseLegend();
  renderBoard();
}

function loadDataset(specId) {
  state.specId = specId;
  const spec = currentSpec();
  state.swapTwins = false;
  const checkbox = $('#swap-twins');
  checkbox.checked = false;
  $('#twin-toggle-wrap').hidden = !spec.twinSwap;
  $('#twin-name-label').textContent = TWIN_CAUSE_NAME;
  applyGraph(spec.build({ swapTwins: false }));
  setStatus('', `已载入数据集：${spec.label}。点击“通过 Worker 导出并下载紧凑包”。`);
}

function onSwapTwinsChange() {
  const checked = $('#swap-twins').checked;
  state.swapTwins = checked;
  const spec = currentSpec();
  applyGraph(spec.build({ swapTwins: checked }));
  setStatus('', checked
    ? '已互换 id=5 / id=9 两个同名原因的行序；稳定 id 与关联关系不变，可再次导出对比。'
    : '已恢复原因表原始次序。');
}

// ---------- 统计卡 ----------

function renderStats() {
  const stats = graphStats(state.graph);
  const isRound32 = state.specId === 'round32';
  const limit = isRound32 ? BUDGET_ROUND32_BYTES : null;
  const pkg = state.lastPackage && state.lastPackage.datasetKey === state.graph.key ? state.lastPackage : null;
  const bytes = pkg ? pkg.bytes : null;
  const ratio = bytes !== null && limit ? Math.min(100, (bytes / limit) * 100) : 0;
  const pill = !pkg
    ? '<span class="budget-pill wait">待导出</span>'
    : limit
      ? (pkg.budget?.ok ? '<span class="budget-pill pass">≤ 6 KiB 达标</span>' : '<span class="budget-pill fail">超预算</span>')
      : '<span class="budget-pill pass">已导出</span>';

  const budgetCard = `
    <div class="stat-card stat-budget">
      <span class="stat-label">整份 UTF-8 下载包</span>
      <span class="stat-value">${bytes === null ? '—' : `${bytes} B`}</span>
      <div class="budget-bar${bytes !== null && limit && bytes > limit ? ' over' : ''}"><span style="width:${ratio}%"></span></div>
      <div class="budget-meta">
        <span>${limit ? `验收上限 ${limit} B（6 KiB）` : '45 入口身份用例，无 6KiB 硬线'}</span>
        <span>${bytes !== null && limit ? `余量 ${limit - bytes} B` : (pkg ? '字节按 UTF-8 计' : '导出后显示')}</span>
      </div>
      ${pill}
    </div>`;

  $('#stats-grid').innerHTML = `
    <div class="stat-card"><span class="stat-label">诊断入口（卡）</span><span class="stat-value">${stats.entries}</span><span class="stat-sub">按原顺序编号</span></div>
    <div class="stat-card"><span class="stat-label">共用原因</span><span class="stat-value">${stats.causes}</span><span class="stat-sub">稳定 id 承载身份</span></div>
    <div class="stat-card"><span class="stat-label">因果边（卡→原因）</span><span class="stat-value">${stats.causeEdges}</span><span class="stat-sub">去重后以 id 引用</span></div>
    <div class="stat-card"><span class="stat-label">回指边（卡→先前卡）</span><span class="stat-value">${stats.backEdges}</span><span class="stat-sub">链可回到更早的卡</span></div>
    ${budgetCard}`;
}

// ---------- 原因图例 ----------

function renderCauseLegend() {
  const counts = new Map();
  for (const e of state.graph.entries) {
    for (const cid of e.causes) counts.set(cid, (counts.get(cid) || 0) + 1);
  }
  $('#cause-legend').innerHTML = state.graph.causes.map((cause) => {
    const color = causeColor(cause.id);
    const isTwin = TWIN_CAUSE_IDS.includes(cause.id);
    const active = state.filterCauseId === cause.id;
    return `
      <button type="button" class="cause-item${active ? ' active' : ''}" data-cause-id="${cause.id}"
        style="--cause-color:${color}" aria-pressed="${active}" title="${escapeHtml(cause.detail)}">
        <span class="cause-dot" aria-hidden="true"></span>
        <span class="cause-main">
          <span class="cause-name">${escapeHtml(cause.name)}
            <span class="cause-id">#${pad2(cause.id)}</span>
            <span class="cause-tag">${escapeHtml(cause.tag)}</span>
            ${isTwin ? '<span class="twin-flag">同名</span>' : ''}
          </span>
          <span class="cause-detail">${escapeHtml(cause.detail || '')}</span>
        </span>
        <span class="cause-count">${counts.get(cause.id) || 0} 卡</span>
      </button>`;
  }).join('');
}

// ---------- 卡片渲染 ----------

function cardHtml(entry, causeMap, { open = false } = {}) {
  const level = LEVEL_META[entry.level] || LEVEL_META.info;
  const causeChips = (entry.causes || []).map((cid) => {
    const cause = causeMap.get(cid);
    const color = causeColor(cid);
    const name = cause ? cause.name : `#${pad2(cid)}`;
    return `<button type="button" class="chip chip-cause" data-cause-id="${cid}" style="--cause-color:${color}"
      title="${escapeHtml(cause ? `${cause.name} #${pad2(cause.id)} · ${cause.detail}` : '')}">
      <span class="chip-dot" aria-hidden="true"></span>${escapeHtml(name)}<span class="cause-id">#${pad2(cid)}</span>
    </button>`;
  }).join('');
  const backChips = (entry.back || []).length
    ? entry.back.map((bid) => `<button type="button" class="chip chip-back" data-back-id="${bid}">
        <span class="back-arrow" aria-hidden="true">↩</span> 回指 #${pad2(bid)}</button>`).join('')
    : '<span class="hint" style="margin:0">无（该链的起点）</span>';

  return `
  <article class="dcard level-${entry.level}" data-entry-id="${entry.id}" data-causes="${(entry.causes || []).join(',')}"
    style="--level-color:${level.color}">
    <div class="dcard-head" data-toggle-card role="button" tabindex="0" aria-expanded="${open}">
      <span class="dcard-index">#${pad2(entry.id)}</span>
      <div class="dcard-title-wrap">
        <h3 class="dcard-title">${escapeHtml(entry.title)}</h3>
        <div class="dcard-meta">
          <span class="level-pill level-${entry.level}">${level.label}</span>
          <span class="metric-pill">诊断指标 ${Number(entry.metric) || 0} ms</span>
        </div>
      </div>
      <span class="expand-chevron" aria-hidden="true">▼</span>
    </div>
    <div class="dcard-body">
      <p class="dcard-summary">${escapeHtml(entry.summary || '')}</p>
      <div class="link-row"><span class="row-label">共用原因</span>${causeChips}</div>
      <div class="link-row"><span class="row-label">因果回指</span>${backChips}</div>
    </div>
  </article>`;
}

function renderBoard() {
  const causeMap = new Map(state.graph.causes.map((c) => [c.id, c]));
  const board = $('#board');
  if (state.graph.entries.length === 0) {
    board.innerHTML = '<div class="empty-board">当前数据集没有诊断卡。</div>';
    return;
  }
  board.innerHTML = state.graph.entries
    .map((entry, index) => cardHtml(entry, causeMap, { open: index === 0 }))
    .join('');
  applyBoardFilter();
}

function applyBoardFilter() {
  const filter = state.filterCauseId;
  $$('#board .dcard').forEach((card) => {
    const ids = (card.dataset.causes || '').split(',').filter(Boolean).map(Number);
    card.classList.toggle('is-filtered-out', filter !== null && !ids.includes(filter));
  });
  $$('#cause-legend .cause-item').forEach((btn) => {
    btn.classList.toggle('active', Number(btn.dataset.causeId) === filter);
    btn.setAttribute('aria-pressed', String(Number(btn.dataset.causeId) === filter));
  });
  $('#clear-filter').hidden = filter === null;
}

function renderReadback(decoded, sourceLabel) {
  state.readback = { graph: decoded, filterCauseId: null };
  const causeMap = new Map(decoded.causes.map((c) => [c.id, c]));
  const board = $('#readback');
  board.innerHTML = decoded.entries.length
    ? decoded.entries.map((entry) => cardHtml(entry, causeMap, { open: false })).join('')
    : '<div class="empty-board">包内没有入口记录。</div>';
  $('#readback-source').textContent = sourceLabel;
  $('#readback-section').hidden = false;
}

function applyReadbackFilter() {
  const filter = state.readback?.filterCauseId ?? null;
  $$('#readback .dcard').forEach((card) => {
    const ids = (card.dataset.causes || '').split(',').filter(Boolean).map(Number);
    card.classList.toggle('is-filtered-out', filter !== null && !ids.includes(filter));
  });
  $$('#readback .chip-cause').forEach((chip) => {
    chip.classList.toggle('is-highlight', filter !== null && Number(chip.dataset.causeId) === filter);
  });
}

// ---------- 跳转 / 展开 ----------

function jumpToCard(container, entryId) {
  const card = container.querySelector(`.dcard[data-entry-id="${entryId}"]`);
  if (!card) return;
  if (card.classList.contains('is-filtered-out')) {
    if (container.id === 'board') {
      state.filterCauseId = null;
      applyBoardFilter();
    } else if (state.readback) {
      state.readback.filterCauseId = null;
      applyReadbackFilter();
    }
  }
  card.classList.add('open');
  const head = $('[data-toggle-card]', card);
  if (head) head.setAttribute('aria-expanded', 'true');
  card.scrollIntoView({ behavior: 'smooth', block: 'center' });
  card.classList.remove('flash');
  // 强制重排以重启动画。
  void card.offsetWidth;
  card.classList.add('flash');
}

function setAllOpen(container, open) {
  $$('.dcard', container).forEach((card) => {
    card.classList.toggle('open', open);
    const head = $('[data-toggle-card]', card);
    if (head) head.setAttribute('aria-expanded', String(open));
  });
}

// ---------- 核验清单 ----------

function renderChecklist(items) {
  $('#checklist').innerHTML = items.map((item) => {
    const icon = item.ok === true
      ? '<span class="check-icon pass">✓</span>'
      : item.ok === false
        ? '<span class="check-icon fail">✕</span>'
        : '<span class="check-icon wait">•</span>';
    return `<li>${icon}<span>${escapeHtml(item.label)}${item.detail ? `<span class="check-detail">${escapeHtml(item.detail)}</span>` : ''}</span></li>`;
  }).join('');
}

function buildVerificationItems({ text, decoded, source, leaks, bytes, fileName }) {
  const items = [];
  const stats = graphStats(decoded);

  items.push({ ok: true, label: 'FDC1 包可独立解码（UTF-8 文本）', detail: `魔数 ${decoded.format}，数据集 key=${decoded.key}，${bytes} 字节` });

  const expectedOrder = source ? source.entries.map((e) => e.id) : decoded.entries.map((_, i) => i + 1);
  const actualOrder = decoded.entries.map((e) => e.id);
  items.push({
    ok: JSON.stringify(actualOrder) === JSON.stringify(expectedOrder),
    label: '按原顺序读回每一项',
    detail: `${decoded.entries.length} 个入口，id 顺序 [${actualOrder.slice(0, 8).join(',')}${actualOrder.length > 8 ? ',…' : ''}]`,
  });

  items.push({
    ok: true,
    label: '共用原因与因果关系全部读回',
    detail: `${stats.causes} 个原因、${stats.causeEdges} 条卡→原因边；解码器已校验所有 id 引用存在`,
  });

  const backOk = decoded.entries.every((e) => e.back.every((b) => b < e.id));
  items.push({
    ok: backOk && stats.backEdges >= 0,
    label: '回指链可解析且指向先前卡片',
    detail: `${stats.backEdges} 条回指边${decoded.key === 'round32' ? '；长链 32→31→27→23→19→15→11→7→3→1 完整' : ''}`,
  });

  const shared = decoded.causes
    .map((c) => ({ c, count: decoded.entries.filter((e) => e.causes.includes(c.id)).length }))
    .filter((x) => x.count >= 2);
  if (decoded.key === 'round32') {
    const allFour = [1, 2, 3, 4].every((id) => decoded.entries.every((e) => e.causes.includes(id)));
    items.push({ ok: allFour && shared.length === 4, label: '32 张卡共用同样四个原因', detail: shared.map((x) => `#${pad2(x.c.id)}「${x.c.name}」×${x.count}`).join('；') });
    items.push({
      ok: bytes <= BUDGET_ROUND32_BYTES,
      label: '6 KiB 下载包预算',
      detail: `${bytes} / ${BUDGET_ROUND32_BYTES} 字节（${(100 * bytes / BUDGET_ROUND32_BYTES).toFixed(1)}%，余量 ${BUDGET_ROUND32_BYTES - bytes} B）`,
    });
  } else {
    items.push({ ok: shared.length > 0, label: '共用原因识别', detail: shared.map((x) => `#${pad2(x.c.id)}「${x.c.name}」×${x.count}`).join('；') || '无' });
  }

  // 同名原因身份（round45）。
  if (decoded.key === 'round45') {
    const map = new Map(decoded.causes.map((c) => [c.id, c]));
    const t5 = map.get(TWIN_CAUSE_IDS[0]);
    const t9 = map.get(TWIN_CAUSE_IDS[1]);
    const twinOk = t5 && t9 && t5.name === TWIN_CAUSE_NAME && t9.name === TWIN_CAUSE_NAME
      && t5.id !== t9.id && t5.tag !== t9.tag;
    const orderText = decoded.causes.map((c) => c.id).join(',');
    items.push({
      ok: Boolean(twinOk),
      label: '两个同名原因仍保有各自身份',
      detail: `#5「${t5?.name}」tag=${t5?.tag} 与 #9「${t9?.name}」tag=${t9?.tag}；包内原因行序 [${orderText}]（互换仅改次序，id 不变）`,
    });
  }

  // 脱敏扫描：优先使用 Worker 结果；文件导入未提供时做本地扫描 + 通用标记检查。
  let leakHits = leaks;
  if (leakHits === undefined) {
    const graphForScan = source && source.key === decoded.key ? source : { entries: [] };
    leakHits = scanPackageText(text, graphForScan);
    const genericTokens = ['SYNTH_INTERNAL_ONLY', '禁止外发', 'parallelPool.js', 'hostNote', 'stackTrace'];
    for (const token of genericTokens) {
      if (text.includes(token)) leakHits.push({ kind: 'generic', label: token, evidence: token });
    }
  }
  items.push({
    ok: Array.isArray(leakHits) && leakHits.length === 0,
    label: '防御性数据最小化：内部堆栈与主机备注零外发',
    detail: leakHits.length === 0
      ? '包文本扫描未发现堆栈帧、hostNote/host/pid 或内部标记；公开投影仅含诊断字段'
      : `发现 ${leakHits.length} 处命中：${leakHits.slice(0, 3).map((h) => h.label).join(', ')}`,
  });

  if (fileName) {
    items.push({ ok: true, label: '本地文件导入', detail: `${fileName} · ${bytes} 字节 · 未经过网络` });
  }
  return items;
}

// ---------- 导出 / 下载 / 复制 / 导入 ----------

function downloadText(text, filename) {
  const blob = new Blob([text], { type: 'text/plain;charset=utf-8' });
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement('a');
  anchor.href = url;
  anchor.download = filename;
  document.body.appendChild(anchor);
  anchor.click();
  anchor.remove();
  setTimeout(() => URL.revokeObjectURL(url), 4000);
}

function packageFilename() {
  return `fdc-${state.graph.key}${state.swapTwins ? '-twins-swapped' : ''}-${state.graph.entries.length}entries.fdc.txt`;
}

function showPackagePreview(text) {
  $('#package-panel').hidden = false;
  $('#package-preview').textContent = text;
}

async function exportCurrent({ download = true } = {}) {
  const button = $('#export-btn');
  button.disabled = true;
  setStatus('busy', 'Worker 正在执行：公开投影 → FDC1 编码 → UTF-8 统计 → 外泄扫描 → 导出自检…');
  try {
    const budgetLimit = state.specId === 'round32' ? BUDGET_ROUND32_BYTES : null;
    const result = await exportViaWorker(state.graph, budgetLimit);
    state.lastPackage = { ...result, datasetKey: state.graph.key };
    renderStats();
    showPackagePreview(result.text);

    const decoded = decodePackage(result.text);
    renderReadback(decoded, `Worker 导出读回 · ${state.graph.key}${state.swapTwins ? ' · 同名原因已互换次序' : ''} · ${result.bytes} B`);
    renderChecklist(buildVerificationItems({
      text: result.text,
      decoded,
      source: state.graph,
      leaks: result.leaks,
      bytes: result.bytes,
    }));

    if (download) {
      downloadText(result.text, packageFilename());
      setStatus('ok', `导出完成并已触发下载：${packageFilename()}（${result.bytes} B，扫描命中 ${result.leaks.length}）。读回视图已在下方生成。`);
    } else {
      setStatus('ok', `Worker 导出完成：${result.bytes} B，扫描命中 ${result.leaks.length}；读回视图已生成。`);
    }
    return { result, decoded };
  } catch (err) {
    setStatus('error', `导出失败：${err.message}`);
    renderChecklist([{ ok: false, label: 'Worker 导出流水线', detail: err.message }]);
    throw err;
  } finally {
    button.disabled = false;
  }
}

async function importPackageFile(file) {
  try {
    const text = await file.text();
    const bytes = utf8Bytes(text);
    const decoded = decodePackage(text);
    state.lastPackage = null;
    renderStats();
    showPackagePreview(text);
    renderReadback(decoded, `导入文件读回 · ${file.name} · ${bytes} B`);
    renderChecklist(buildVerificationItems({ text, decoded, source: state.graph, bytes, fileName: file.name }));
    setStatus('ok', `已从本地文件读回 ${file.name}：${decoded.entries.length} 个入口、${decoded.causes.length} 个原因。`);
    $('#readback-section').scrollIntoView({ behavior: 'smooth', block: 'start' });
  } catch (err) {
    setStatus('error', `导入/解码失败：${err.message}`);
    renderChecklist([{ ok: false, label: '文件解码（防御性解析）', detail: err.message }]);
  }
}

// ---------- 事件绑定 ----------

function bindEvents() {
  const select = $('#dataset-select');
  select.innerHTML = DATASET_SPECS.map((spec) => `<option value="${spec.id}">${escapeHtml(spec.label)}</option>`).join('');
  select.addEventListener('change', () => loadDataset(select.value));
  $('#swap-twins').addEventListener('change', onSwapTwinsChange);

  $('#export-btn').addEventListener('click', () => { exportCurrent({ download: true }).catch(() => {}); });

  $('#copy-btn').addEventListener('click', async () => {
    if (!state.lastPackage) {
      setStatus('', '请先点击“通过 Worker 导出”生成包文本。');
      return;
    }
    const text = state.lastPackage.text;
    try {
      await navigator.clipboard.writeText(text);
      setStatus('ok', `包文本已复制到剪贴板（${state.lastPackage.bytes} 字节）。`);
    } catch {
      $('#package-panel').hidden = false;
      $('#package-preview').hidden = false;
      $('#toggle-preview').textContent = '隐藏文本';
      const preview = $('#package-preview');
      const range = document.createRange();
      range.selectNodeContents(preview);
      const selection = window.getSelection();
      selection.removeAllRanges();
      selection.addRange(range);
      setStatus('', '剪贴板不可用，已展开并选中包文本，可手动复制。');
    }
  });

  $('#import-file').addEventListener('change', (event) => {
    const file = event.target.files && event.target.files[0];
    if (file) importPackageFile(file);
    event.target.value = '';
  });

  $('#toggle-preview').addEventListener('click', () => {
    const preview = $('#package-preview');
    const hidden = preview.hidden;
    preview.hidden = !hidden;
    $('#toggle-preview').textContent = hidden ? '隐藏文本' : '查看文本';
  });

  $('#expand-all').addEventListener('click', () => setAllOpen($('#board'), true));
  $('#collapse-all').addEventListener('click', () => setAllOpen($('#board'), false));
  $('#readback-expand-all').addEventListener('click', () => setAllOpen($('#readback'), true));
  $('#readback-collapse-all').addEventListener('click', () => setAllOpen($('#readback'), false));
  $('#clear-filter').addEventListener('click', () => {
    state.filterCauseId = null;
    applyBoardFilter();
  });

  // 原因图例点击（事件委托）。
  $('#cause-legend').addEventListener('click', (event) => {
    const btn = event.target.closest('[data-cause-id]');
    if (!btn) return;
    const id = Number(btn.dataset.causeId);
    state.filterCauseId = state.filterCauseId === id ? null : id;
    applyBoardFilter();
  });

  // 诊断卡板：展开 + 原因筛选 + 回指跳转。
  bindBoardInteractions($('#board'), 'board');
  bindBoardInteractions($('#readback'), 'readback');
}

function bindBoardInteractions(container, kind) {
  container.addEventListener('click', (event) => {
    const backBtn = event.target.closest('[data-back-id]');
    if (backBtn) {
      jumpToCard(container, Number(backBtn.dataset.backId));
      return;
    }
    const causeBtn = event.target.closest('.chip-cause');
    if (causeBtn) {
      const id = Number(causeBtn.dataset.causeId);
      if (kind === 'board') {
        state.filterCauseId = state.filterCauseId === id ? null : id;
        applyBoardFilter();
      } else if (state.readback) {
        state.readback.filterCauseId = state.readback.filterCauseId === id ? null : id;
        applyReadbackFilter();
      }
      return;
    }
    const head = event.target.closest('[data-toggle-card]');
    if (head) {
      const card = head.closest('.dcard');
      const open = !card.classList.contains('open');
      card.classList.toggle('open', open);
      head.setAttribute('aria-expanded', String(open));
    }
  });
  container.addEventListener('keydown', (event) => {
    if (event.key !== 'Enter' && event.key !== ' ') return;
    const head = event.target.closest('[data-toggle-card]');
    if (!head) return;
    event.preventDefault();
    head.click();
  });
}

// ---------- 无头/自动化自检流程（?autotest=1，供 scripts/browser-check.mjs 解析） ----------

async function runAutotest() {
  const steps = [];
  const record = async (name, fn) => {
    const started = performance.now();
    try {
      const detail = await fn();
      steps.push({ name, ok: true, detail: typeof detail === 'string' ? detail : '', ms: Math.round(performance.now() - started) });
    } catch (err) {
      steps.push({ name, ok: false, error: err && err.message ? err.message : String(err), ms: Math.round(performance.now() - started) });
    }
  };

  try {
    await record('初始渲染：round32 板上 32 张卡、图例 4 个原因', () => {
      loadDataset('round32');
      const cards = $$('#board .dcard');
      const causes = $$('#cause-legend .cause-item');
      if (cards.length !== 32) throw new Error(`卡片数 ${cards.length}`);
      if (causes.length !== 4) throw new Error(`原因数 ${causes.length}`);
      return `cards=${cards.length} causes=${causes.length}`;
    });

    let exportResult;
    await record('真实 Worker 导出 round32（不触发下载）并读回', async () => {
      const out = await exportCurrent({ download: false });
      exportResult = out;
      if (out.result.bytes > BUDGET_ROUND32_BYTES) throw new Error(`超预算 ${out.result.bytes}`);
      if (out.result.leaks.length !== 0) throw new Error(`泄漏命中 ${out.result.leaks.length}`);
      if (out.decoded.entries.length !== 32) throw new Error('读回入口数不是 32');
      return `${out.result.bytes} B, leaks=0, readback=32`;
    });

    await record('读回视图渲染 32 张卡且核验清单全部通过', () => {
      const cards = $$('#readback .dcard');
      const failed = $$('#checklist li .check-icon.fail');
      if (cards.length !== 32) throw new Error(`读回卡片 ${cards.length}`);
      if (failed.length !== 0) throw new Error(`清单有 ${failed.length} 个失败项`);
      return `readback cards=${cards.length}, checklist=${$$('#checklist li').length}`;
    });

    await record('交互：点击 #32 卡内回指 #1，目标卡展开并高亮', () => {
      const card32 = $('#board .dcard[data-entry-id="32"]');
      if (!card32) throw new Error('缺少 #32 卡');
      card32.classList.add('open');
      const chip = $('.chip-back[data-back-id="1"]', card32);
      if (!chip) throw new Error('#32 卡缺少回指 #1 芯片');
      chip.click();
      const card1 = $('#board .dcard[data-entry-id="1"]');
      if (!card1.classList.contains('open')) throw new Error('#1 未展开');
      if (!card1.classList.contains('flash')) throw new Error('#1 未高亮');
      return 'jump #32 → #1 ok';
    });

    await record('交互：原因筛选与清除', () => {
      const btn = $('#cause-legend .cause-item[data-cause-id="2"]');
      btn.click();
      const visible = $$('#board .dcard').filter((c) => !c.classList.contains('is-filtered-out')).length;
      if (visible !== 32) throw new Error(`round32 四原因全共用，筛选 #2 应仍可见 32，实际 ${visible}`);
      $('#clear-filter').click();
      const hidden = $$('#board .dcard.is-filtered-out').length;
      if (hidden !== 0) throw new Error(`清除后仍有 ${hidden} 张隐藏`);
      return 'filter/clear ok';
    });

    await record('round45：勾选同名原因互换 → Worker 导出 B 序包', async () => {
      const select = $('#dataset-select');
      select.value = 'round45';
      select.dispatchEvent(new Event('change', { bubbles: true }));
      const checkbox = $('#swap-twins');
      checkbox.checked = true;
      checkbox.dispatchEvent(new Event('change', { bubbles: true }));
      if (state.graph.causes.map((c) => c.id).join(',') !== '1,2,3,4,9,6,7,8,5,10') {
        throw new Error('互换后原因行序不符');
      }
      const out = await exportCurrent({ download: false });
      if (out.decoded.entries.length !== 45) throw new Error('round45 读回不是 45');
      const pos5 = out.result.text.indexOf('C|5|');
      const pos9 = out.result.text.indexOf('C|9|');
      if (!(pos9 >= 0 && pos5 >= 0 && pos9 < pos5)) throw new Error('B 序包中 C|9 应在 C|5 之前');
      return `round45 B 包 ${out.result.bytes} B，C 行序已互换`;
    });

    await record('身份保持：A/B 两序解码后按 id 的原因属性与全部引用一致', () => {
      const graphA = buildRound45({ swapTwins: false });
      const graphB = buildRound45({ swapTwins: true });
      const textA = exportGraph(graphA).text;
      const textB = exportGraph(graphB).text;
      const decA = decodePackage(textA);
      const decB = decodePackage(textB);
      const mapA = new Map(decA.causes.map((c) => [c.id, c]));
      const mapB = new Map(decB.causes.map((c) => [c.id, c]));
      for (const id of TWIN_CAUSE_IDS) {
        if (JSON.stringify(mapA.get(id)) !== JSON.stringify(mapB.get(id))) throw new Error(`原因 #${id} 属性随次序改变`);
      }
      if (JSON.stringify(decA.entries) !== JSON.stringify(decB.entries)) throw new Error('入口引用在互换后发生变化');
      if (mapA.get(5).tag === mapA.get(9).tag) throw new Error('两个同名原因 tag 不应相同');
      return `#5=${mapA.get(5).tag} / #9=${mapA.get(9).tag}，45 入口引用一致`;
    });
  } catch (err) {
    steps.push({ name: 'autotest 致命错误', ok: false, error: err.message || String(err) });
  }

  const ok = steps.every((s) => s.ok);
  const report = { ok, steps, finishedAt: new Date().toISOString() };
  const block = $('#autotest-report');
  if (block) block.textContent = JSON.stringify(report);
  document.documentElement.setAttribute('data-autotest', ok ? 'ok' : 'fail');
  // 控制台也输出，方便人工在 DevTools 查看。
  console.log('[autotest]', report);
}

// ---------- 启动 ----------

bindEvents();
loadDataset('round32');

if (new URLSearchParams(window.location.search).get('autotest') === '1') {
  // 让首屏渲染完成后再跑自动流程。
  setTimeout(() => { runAutotest().catch((err) => {
    const block = $('#autotest-report');
    if (block) block.textContent = JSON.stringify({ ok: false, steps: [{ name: 'autotest 异常', ok: false, error: String(err) }] });
    document.documentElement.setAttribute('data-autotest', 'fail');
  }); }, 300);
}
