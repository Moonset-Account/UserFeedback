/**
 * 校版页装配：主工具栏 / 快捷面板两个标尺入口 → 同一个 RulerLoader → 共用标尺面板。
 * 同时暴露 window.__rulerE2E 供真实 Chrome + CDP 核验脚本驱动与断言。
 * 全部数据为合成输入，只访问 localhost。
 */
import { createRulerLoader, browserLoadModule, errorMessage } from './ruler-loader.js';
import { fetchRulerRelease } from './release.js';

const $ = (id) => document.getElementById(id);

const ELEMENTS = {
  panel: $('ruler-panel'),
  body: $('ruler-body'),
  releaseVersion: $('release-version'),
  releaseKind: $('release-kind'),
  toast: $('toast'),
  eventLog: $('event-log'),
  dbgRelease: $('dbg-release'),
  dbgModuleLoads: $('dbg-module-loads'),
  dbgCacheHits: $('dbg-cache-hits'),
  dbgInflight: $('dbg-inflight-merges'),
  dbgOpenCalls: $('dbg-open-calls'),
  dbgKeys: $('dbg-keys'),
};

const ENTRY_META = {
  toolbar: {
    label: '主工具栏',
    button: $('toolbar-ruler-btn'),
    stateEl: $('entry-toolbar-state'),
    detailEl: $('entry-toolbar-detail'),
    badgeEl: null,
  },
  quick: {
    label: '快捷面板',
    button: $('quick-ruler-btn'),
    stateEl: $('entry-quick-state'),
    detailEl: $('entry-quick-detail'),
    badgeEl: $('quick-ruler-badge'),
  },
};

/** 两个入口各自的 UI 状态（模块结果本身由 loader 按版本缓存，两入口共享） */
const entryState = {
  toolbar: { status: 'idle', message: '', exportId: null, version: null },
  quick: { status: 'idle', message: '', exportId: null, version: null },
};

/** @type {{version:string,url:string,kind?:string,expectedExportId:string|null}|null} */
let currentRelease = null;

/** @type {Array<{seq:number, t:number, time:string, entry:string, outcome:string, version:string, detail:string, cached?:boolean}>} */
const eventRecords = [];
let eventSeq = 0;
let toastTimer = null;

const loader = createRulerLoader({
  resolveRelease: fetchRulerRelease,
  loadModule: browserLoadModule,
});

/* ------------------------------------------------------------------ */
/* 日志 / toast / 调试栏                                                */
/* ------------------------------------------------------------------ */

function wallTime() {
  const d = new Date();
  const p = (n, l = 2) => String(n).padStart(l, '0');
  return `${p(d.getHours())}:${p(d.getMinutes())}:${p(d.getSeconds())}.${p(d.getMilliseconds(), 3)}`;
}

function appendEvent(entry, outcome, version, detail, extra = {}) {
  const record = {
    seq: (eventSeq += 1),
    t: Math.round(performance.now() * 100) / 100,
    time: wallTime(),
    entry,
    outcome,
    version: version || '-',
    detail: detail || '',
    ...extra,
  };
  eventRecords.push(record);
  if (eventRecords.length > 200) eventRecords.shift();

  const li = document.createElement('li');
  li.dataset.seq = String(record.seq);
  const time = document.createElement('span');
  time.className = 'ev-time';
  time.textContent = record.time;
  const entrySpan = document.createElement('span');
  entrySpan.className = 'ev-entry';
  entrySpan.textContent = `[${ENTRY_META[entry]?.label ?? entry}]`;
  const outcomeSpan = document.createElement('span');
  outcomeSpan.className = `ev-outcome--${outcome}`;
  outcomeSpan.textContent = outcome === 'ready' ? '就绪' : outcome === 'failed' ? '不可用' : '加载中';
  const rest = document.createElement('span');
  rest.textContent = ` ${record.version} ${record.detail}${extra.cached ? '（缓存）' : ''}`;
  li.append(time, entrySpan, outcomeSpan, rest);
  ELEMENTS.eventLog.appendChild(li);
  while (ELEMENTS.eventLog.children.length > 120) ELEMENTS.eventLog.removeChild(ELEMENTS.eventLog.firstChild);
  ELEMENTS.eventLog.scrollTop = ELEMENTS.eventLog.scrollHeight;
  refreshDebug();
  return record;
}

function showToast(message, kind = 'info') {
  ELEMENTS.toast.textContent = message;
  ELEMENTS.toast.className = `toast${kind === 'error' ? ' toast--error' : kind === 'ok' ? ' toast--ok' : ''}`;
  ELEMENTS.toast.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => {
    ELEMENTS.toast.hidden = true;
  }, 2800);
}

function refreshDebug() {
  const snap = loader.snapshot();
  ELEMENTS.dbgModuleLoads.textContent = String(snap.stats.moduleLoads);
  ELEMENTS.dbgCacheHits.textContent = String(snap.stats.cacheHits);
  ELEMENTS.dbgInflight.textContent = String(snap.stats.inflightMerges);
  ELEMENTS.dbgOpenCalls.textContent = String(snap.stats.openCalls);
  ELEMENTS.dbgRelease.textContent = currentRelease ? `${currentRelease.version} · ${currentRelease.url}` : '—';
  ELEMENTS.releaseVersion.textContent = currentRelease
    ? `${currentRelease.version}（${new URL(currentRelease.url).pathname}）`
    : '未解析';
  if (currentRelease?.kind) {
    ELEMENTS.releaseKind.textContent = currentRelease.kind === 'healthy' ? '健康发行' : '求值故障发行';
    ELEMENTS.releaseKind.dataset.kind = currentRelease.kind;
  } else {
    ELEMENTS.releaseKind.textContent = '';
    ELEMENTS.releaseKind.removeAttribute('data-kind');
  }
  ELEMENTS.dbgKeys.textContent = snap.entries.length
    ? snap.entries.map((e) => `${e.version}:${e.status}`).join('  |  ')
    : '缓存键：—';
}

/* ------------------------------------------------------------------ */
/* 入口状态与面板渲染                                                    */
/* ------------------------------------------------------------------ */

const STATE_LABEL = {
  idle: '未打开',
  loading: '加载中…',
  ready: '已就绪',
  unavailable: '本版不可用',
};

function renderEntry(entry) {
  const meta = ENTRY_META[entry];
  const state = entryState[entry];
  meta.stateEl.textContent = STATE_LABEL[state.status] ?? state.status;
  meta.stateEl.dataset.state = state.status;
  meta.detailEl.textContent = state.message || '';
  meta.detailEl.title = state.message || '';
  if (meta.badgeEl) {
    meta.badgeEl.textContent = STATE_LABEL[state.status] ?? state.status;
    meta.badgeEl.dataset.state = state.status;
  }
}

function setEntry(entry, patch) {
  Object.assign(entryState[entry], patch);
  renderEntry(entry);
}

function showPanel() {
  ELEMENTS.panel.hidden = false;
}

function renderPanelLoading(release) {
  ELEMENTS.body.innerHTML = `
    <div class="ruler-placeholder" id="ruler-loading">
      正在加载标尺模块 <code>${release.version}</code>（${release.url}）…
    </div>`;
}

function renderPanelError(release, message) {
  ELEMENTS.body.innerHTML = `
    <div class="ruler-error" id="ruler-error" data-outcome="failed" data-version="${escapeAttr(release.version)}">
      <div class="ruler-error__title">⚠ 标尺模块本版暂不可用（${escapeHtml(release.version)}）</div>
      <div class="ruler-error__msg" data-error-message>${escapeHtml(message)}</div>
      <div class="ruler-error__hint">
        已缓存该版本的求值失败结果：本会话内重复打开同一版本不会再次请求模块；
        发行切换到新版本后，加载器以新版本 URL 为键重新加载，不会沿用本次失败。
      </div>
    </div>`;
}

function renderPanelReady(release, moduleExports, ruler) {
  const exportId = moduleExports.RULER_EXPORT_ID ?? moduleExports.default?.RULER_EXPORT_ID ?? ruler.exportId;
  const version = moduleExports.RULER_VERSION ?? moduleExports.default?.RULER_VERSION ?? ruler.version;
  const ticks = Array.isArray(ruler.ticks) ? ruler.ticks : [];
  const tickNodes = ticks
    .map((tick) => {
      const left = ticks.length > 1 ? (tick.index / (ticks.length - 1)) * 100 : 0;
      const cls = tick.major ? 'ruler-tick ruler-tick--major' : 'ruler-tick ruler-tick--minor';
      // 两端标签改为向内对齐，避免被标尺容器 overflow 裁切。
      const labelTransform = tick.index === 0
        ? 'translateX(0)'
        : tick.index === ticks.length - 1
          ? 'translateX(-100%)'
          : 'translateX(-50%)';
      const label = tick.major && tick.label !== ''
        ? `<span class="ruler-tick-label" style="left:${left}%;transform:${labelTransform}">${escapeHtml(tick.label)}</span>`
        : '';
      return `<span class="${cls}" data-tick-index="${tick.index}" style="left:${left}%"></span>${label}`;
    })
    .join('');

  ELEMENTS.body.innerHTML = `
    <div class="ruler-ready" id="ruler-ready" data-outcome="ready" data-version="${escapeAttr(version)}" data-export-id="${escapeAttr(exportId)}">
      <div class="ruler-ready__badge">
        <span>第二版真实导出标识：</span>
        <code id="ruler-export-badge" data-export-id="${escapeAttr(exportId)}">${escapeHtml(exportId)}</code>
        <span class="ruler-ready__check" aria-hidden="true">✓ 两个入口共享同一模块实例</span>
      </div>
      <div class="ruler-scale" id="ruler-scale" role="img" aria-label="合成标尺，21 个刻度">${tickNodes}</div>
      <div class="ruler-meta">
        <span>模块版本：<code>${escapeHtml(version)}</code></span>
        <span>单位：${escapeHtml(ruler.unit || 'px')}</span>
        <span>刻度数：${ticks.length}</span>
        <span>示例测量 150px → ${ruler.measure(150).value} ${escapeHtml(ruler.unit || 'px')}</span>
      </div>
    </div>`;
}

function escapeHtml(value) {
  return String(value ?? '').replace(/[&<>"']/g, (ch) => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
  }[ch]));
}
function escapeAttr(value) {
  return escapeHtml(value);
}

/* ------------------------------------------------------------------ */
/* 打开流程（两个入口唯一共用的入口函数）                                 */
/* ------------------------------------------------------------------ */

/**
 * 从指定入口打开标尺。
 * @param {'toolbar'|'quick'} entry
 * @returns {Promise<{ok:true, exportId:string, version:string}|{ok:false, error:string}>}
 */
async function openRuler(entry) {
  showPanel();
  setEntry(entry, { status: 'loading', message: '正在读取发行指针并加载模块…' });
  appendEvent(entry, 'loading', currentRelease?.version ?? '?', '点击打开');
  showToast(`正在从${ENTRY_META[entry].label}打开标尺…`);

  let release;
  try {
    // 每次打开都重新读取发行指针（no-store）：发行替换后下一次打开即可见新版。
    release = await fetchRulerRelease();
    currentRelease = release;
    refreshDebug();
  } catch (err) {
    const message = `发行指针不可用：${errorMessage(err)}`;
    setEntry(entry, { status: 'unavailable', message });
    renderPanelError({ version: '?', url: '' }, message);
    appendEvent(entry, 'failed', '?', message);
    showToast('标尺模块本版暂不可用（发行指针读取失败）', 'error');
    return { ok: false, error: message };
  }

  setEntry(entry, { status: 'loading', message: `发行 ${release.version}，加载版本化模块…` });

  try {
    // 传入版本描述作为缓存键提示；loader 内部仍按 URL 去重/缓存/合并在途。
    const moduleExports = await loader.open(release);
    const exportId = moduleExports?.RULER_EXPORT_ID ?? moduleExports?.default?.RULER_EXPORT_ID ?? null;
    const factory = moduleExports?.createRuler ?? moduleExports?.default?.createRuler;
    if (!exportId || typeof factory !== 'function') {
      throw new Error('模块已求值但未导出真实标尺标识（缺少 RULER_EXPORT_ID / createRuler）');
    }
    const ruler = factory({ unit: 'px' });
    const version = moduleExports.RULER_VERSION ?? moduleExports.default?.RULER_VERSION ?? release.version;

    renderPanelReady(release, moduleExports, ruler);
    setEntry(entry, {
      status: 'ready',
      message: `导出标识 ${exportId}`,
      exportId,
      version,
    });
    appendEvent(entry, 'ready', release.version, `exportId=${exportId}`);
    showToast(`标尺模块已就绪：${exportId}`, 'ok');
    return { ok: true, exportId, version };
  } catch (err) {
    const message = errorMessage(err);
    // 关键：失败按版本 URL 缓存于 loader；两个入口、后续重复打开都拿到同一失败。
    renderPanelError(release, message);
    setEntry(entry, { status: 'unavailable', message: `本版暂不可用：${message}`.slice(0, 180), exportId: null });
    appendEvent(entry, 'failed', release.version, message);
    showToast('标尺模块本版暂不可用（模块求值失败，已缓存该版本结果）', 'error');
    return { ok: false, error: message };
  }
}

/* ------------------------------------------------------------------ */
/* DOM 绑定                                                             */
/* ------------------------------------------------------------------ */

ENTRY_META.toolbar.button.addEventListener('click', () => {
  void openRuler('toolbar');
});
ENTRY_META.quick.button.addEventListener('click', () => {
  void openRuler('quick');
});
$('ruler-close-btn').addEventListener('click', () => {
  ELEMENTS.panel.hidden = true;
});
$('toolbar-save-btn').addEventListener('click', () => {
  showToast('合成按钮：本验证环境不接入真实文档保存');
});
$('toolbar-undo-btn').addEventListener('click', () => {
  showToast('合成按钮：本验证环境不接入真实撤销');
});
$('quick-annotate-btn').addEventListener('click', () => {
  showToast('合成占位入口：本验证只覆盖「标尺」模块');
});
$('quick-wordcount-btn').addEventListener('click', () => {
  showToast('合成占位入口：本验证只覆盖「标尺」模块');
});

$('dbg-open-both-btn').addEventListener('click', () => {
  // 同一个同步任务内依次派发两个真实 click，制造“同时打开”。
  ENTRY_META.toolbar.button.click();
  ENTRY_META.quick.button.click();
});

const repeatButton = $('dbg-repeat-btn');
repeatButton.addEventListener('click', async () => {
  repeatButton.disabled = true;
  repeatButton.textContent = '重复打开中…';
  try {
    const summary = await runRepeatOpens(26);
    showToast(`已完成 26 次重复打开：成功 ${summary.okCount} / 失败 ${summary.failCount}`, summary.failCount ? 'error' : 'ok');
  } finally {
    repeatButton.disabled = false;
    repeatButton.textContent = '重复打开 26 次';
  }
});

$('dbg-clear-log-btn').addEventListener('click', () => {
  eventRecords.length = 0;
  ELEMENTS.eventLog.innerHTML = '';
});

/* ------------------------------------------------------------------ */
/* 供 CDP 核验脚本调用的测试钩子（只读快照 + 真实交互/重复打开）            */
/* ------------------------------------------------------------------ */

async function runRepeatOpens(n) {
  const durations = [];
  const results = [];
  for (let i = 0; i < n; i += 1) {
    const entry = i % 2 === 0 ? 'toolbar' : 'quick';
    const t0 = performance.now();
    const result = await openRuler(entry);
    durations.push(performance.now() - t0);
    results.push(result);
  }
  const sorted = [...durations].sort((a, b) => a - b);
  const p95Index = Math.min(sorted.length - 1, Math.max(0, Math.ceil(sorted.length * 0.95) - 1));
  return {
    n,
    okCount: results.filter((r) => r.ok).length,
    failCount: results.filter((r) => !r.ok).length,
    totalMs: Math.round(durations.reduce((a, b) => a + b, 0) * 100) / 100,
    maxMs: Math.round(sorted[sorted.length - 1] * 100) / 100,
    p95Ms: Math.round(sorted[p95Index] * 100) / 100,
    durations: durations.map((d) => Math.round(d * 100) / 100),
    results: results.map((r) => ({ ok: r.ok, exportId: r.exportId ?? null, error: r.error ?? null })),
    stats: loader.snapshot().stats,
  };
}

window.__rulerE2E = {
  version: 1,
  ready: true,
  /** 完整状态快照，供断言 */
  snapshot() {
    const readyNode = document.querySelector('#ruler-ready');
    const badgeNode = document.querySelector('#ruler-export-badge');
    return {
      ready: true,
      release: currentRelease ? { ...currentRelease } : null,
      entries: {
        toolbar: { ...entryState.toolbar },
        quick: { ...entryState.quick },
      },
      loader: loader.snapshot(),
      events: eventRecords.slice(-100).map((r) => ({ ...r })),
      panelHidden: ELEMENTS.panel.hidden,
      panelOutcome: ELEMENTS.body.querySelector('[data-outcome]')?.getAttribute('data-outcome') ?? null,
      panelExportId: readyNode?.getAttribute('data-export-id') ?? badgeNode?.getAttribute('data-export-id') ?? null,
      panelErrorMessage: ELEMENTS.body.querySelector('[data-error-message]')?.textContent ?? null,
      tickCount: document.querySelectorAll('.ruler-tick').length,
      toastText: ELEMENTS.toast.hidden ? null : ELEMENTS.toast.textContent,
    };
  },
  /** 通过真实 DOM click 事件打开指定入口 */
  clickEntry(entry) {
    const meta = ENTRY_META[entry];
    if (!meta) throw new Error(`未知入口 ${entry}`);
    meta.button.click();
    return true;
  },
  /** 同一同步任务内对两个入口派发真实 click（并发打开） */
  clickBoth() {
    ENTRY_META.toolbar.button.click();
    ENTRY_META.quick.button.click();
    return true;
  },
  /** 依次走与按钮完全相同的 openRuler 流程重复 n 次，返回性能与结果汇总 */
  repeatOpens(n = 26) {
    return runRepeatOpens(Number(n) || 26);
  },
  openOnce(entry) {
    return openRuler(entry);
  },
  closePanel() {
    ELEMENTS.panel.hidden = true;
    return true;
  },
  clearLog() {
    eventRecords.length = 0;
    ELEMENTS.eventLog.innerHTML = '';
    return true;
  },
};

refreshDebug();
appendEvent('toolbar', 'loading', 'init', '页面就绪，等待打开标尺');

// 页面启动时 best-effort 预取一次发行指针，用于头部/验证控制台展示当前发行。
// 注意：真正打开标尺时 openRuler 仍会每次重新读取清单（no-store），
// 因此发行替换后“原页面的下一次打开”一定能观察到新版本，预取结果不参与缓存决策。
void fetchRulerRelease()
  .then((release) => {
    currentRelease = release;
    refreshDebug();
  })
  .catch(() => {
    // 预取失败不阻断页面：首次打开时会再次读取，并把失败如实呈现到入口状态。
  });
