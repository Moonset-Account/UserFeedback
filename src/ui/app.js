// 浏览器界面控制器（无框架、无依赖）。
// mountApp(root) 构建整个“灰度错误卡 · 版本定位还原台”，并返回可编程控制器，
// 供 index.html 的交互/自检模式与 tests/browser-tests.html 的真实 DOM 用例复用。
//
// 核心语义在 src/core/* 中；本文件只负责数据装载、回放编排与渲染。
// 正确模式下定位只使用 card.releaseId + 按版本键控的 LocationMapCache；
// “当前灰度版本”选择器仅用于演示/对照，绝不参与正确管线的解析。

import { LocationMapCache } from '../core/location-cache.js';
import { enrichCard, replayBatch, LegacyCurrentVersionResolver, summarize } from '../core/enrich.js';

const DATA_BASE = new URL('../../data/', import.meta.url);
const SCENARIOS = [
  { id: 'alternating', label: 'A · 两版交替 32 卡', hint: 'v1 ↔ v2 严格轮流' },
  { id: 'threeway', label: 'B · 三版交错 32 卡', hint: '切换 v3 后回放' },
  { id: 'edge', label: 'C · 边界样例 6 卡', hint: '未知/无映射/坏图' },
];

const STATUS_LABEL = {
  resolved: '已还原',
  unknown_release: '未知版本',
  invalid_position: '坐标非法',
  unmapped: '无映射',
  map_load_failed: '地图读取失败',
};

function escapeHtml(value) {
  return String(value ?? '').replace(/[&<>"']/g, (ch) => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
  }[ch]));
}

/** 在源码行 HTML 中把 1-based 列位置高亮为 <mark>（先转义再切分）。 */
function highlightColumn(lineText, column1) {
  const safe = escapeHtml(lineText);
  if (!Number.isInteger(column1) || column1 < 1 || column1 > lineText.length + 1) return safe;
  const chars = Array.from(lineText); // 按码点切分，兼容中文/¥
  const before = escapeHtml(chars.slice(0, column1 - 1).join(''));
  const at = escapeHtml(chars.slice(column1 - 1, column1).join(''));
  const after = escapeHtml(chars.slice(column1).join(''));
  return `${before}<mark class="col-mark">${at}</mark>${after}`;
}

export function mountApp(root, options = {}) {
  const state = {
    scenarioId: options.initialScenario ?? 'alternating',
    mode: options.initialMode ?? 'correct', // correct | legacy
    activeReleaseId: options.initialActive ?? 'v1',
    autoSwitch: options.initialAutoSwitch ?? true,
    running: false,
    dataPromise: null,
    data: null,
    stream: [], // 按实际抵达/结算顺序的 enriched 卡
    log: [],
    runStartedAt: 0,
    cache: null,
    legacy: null,
    switches: [],
    run: null,
  };

  root.innerHTML = `
    <div class="app-shell">
      <header class="app-header">
        <div class="title-block">
          <h1>灰度错误卡 · 发布版本原始行列还原台</h1>
          <p class="subtitle">同名脚本 <code>bundle.js</code> 多版本交错诊断 · 按卡片自带 <code>releaseId</code> 恢复各自 Source Map 行列 · 每版定位资料最多完整读取一次</p>
        </div>
        <div class="badges">
          <span class="badge badge-local">本地合成数据</span>
          <span class="badge badge-local">仅 127.0.0.1</span>
          <span class="badge badge-zero">零依赖静态页</span>
        </div>
      </header>

      <section class="panel controls-panel" aria-label="回放控制">
        <div class="control-group">
          <span class="control-label">回放场景</span>
          <div class="button-row" id="scenario-buttons">
            ${SCENARIOS.map((s) => `<button type="button" class="seg-btn scenario-btn" data-scenario="${s.id}" title="${escapeHtml(s.hint)}">${escapeHtml(s.label)}</button>`).join('')}
          </div>
        </div>
        <div class="control-group">
          <span class="control-label">定位实现</span>
          <div class="button-row" id="mode-buttons">
            <button type="button" class="seg-btn mode-btn" data-mode="correct">正确：版本键控缓存（每版≤1 次）</button>
            <button type="button" class="seg-btn mode-btn" data-mode="legacy">旧逻辑对照：当前版本单例 + 逐卡重读</button>
          </div>
        </div>
        <div class="control-group control-inline">
          <label class="control-label" for="active-release">模拟控制台“当前发布版本”</label>
          <select id="active-release" class="select">
            <option value="v1">v1.0.0（旧版）</option>
            <option value="v2">v2.0.0（新版）</option>
            <option value="v3">v3.1.0（第三版）</option>
            <option value="bad-map">损坏地图样例</option>
          </select>
          <label class="check-label"><input type="checkbox" id="auto-switch" checked> 回放过半自动切换到场景第三版/另一版</label>
          <button type="button" id="run-btn" class="primary-btn">▶ 开始交错回放</button>
          <button type="button" id="reset-btn" class="ghost-btn">↺ 重置</button>
        </div>
        <p class="mode-note" id="mode-note"></p>
      </section>

      <section class="stats-strip" aria-label="回放统计">
        <div class="stat"><span class="stat-value" id="stat-arrived">0</span><span class="stat-label">已抵达卡片</span></div>
        <div class="stat stat-ok"><span class="stat-value" id="stat-matched">0</span><span class="stat-label">行列核对一致</span></div>
        <div class="stat stat-bad"><span class="stat-value" id="stat-mismatch">0</span><span class="stat-label">串版/错行列</span></div>
        <div class="stat"><span class="stat-value" id="stat-unresolved">0</span><span class="stat-label">未命中/降级</span></div>
        <div class="stat"><span class="stat-value" id="stat-reads">0</span><span class="stat-label">定位资料完整读取次数</span></div>
        <div class="stat stat-chips"><span class="stat-label">分版本读取</span><div id="read-chips" class="read-chips"><span class="chip-empty">尚未回放</span></div></div>
        <div class="stat"><span class="stat-value" id="stat-elapsed">–</span><span class="stat-label">回放耗时</span></div>
      </section>

      <main class="layout">
        <section class="panel card-panel" aria-label="错误卡流">
          <div class="panel-head"><h2>错误卡流（按实际抵达顺序）</h2><span class="panel-hint" id="card-panel-hint"></span></div>
          <div id="card-list" class="card-list">
            <div class="empty-hint">选择场景后点击「开始交错回放」。32 张诊断将交错抵达；每张卡始终按自身 <code>releaseId</code> 定位。</div>
          </div>
        </section>

        <aside class="side-column">
          <section class="panel cache-panel" aria-label="版本定位资料缓存">
            <div class="panel-head"><h2>版本定位资料缓存</h2></div>
            <div id="cache-panel" class="cache-list"></div>
          </section>
          <section class="panel compare-panel" aria-label="同生成位置版本对照">
            <div class="panel-head"><h2>同一生成位置 → 各版本原始行列</h2></div>
            <div id="hotspot-table" class="hotspot-table"><div class="empty-hint">回放后按当前场景的合成真值填充。</div></div>
          </section>
          <section class="panel log-panel" aria-label="事件日志">
            <div class="panel-head"><h2>事件日志</h2><button type="button" id="clear-log-btn" class="mini-btn">清屏</button></div>
            <div id="event-log" class="event-log"></div>
          </section>
        </aside>
      </main>

      <footer class="app-footer">
        <p>全部数据为随题合成样例（<code>data/</code>），仅请求相对路径并由本地静态服务提供；不联网、不上传、不读取凭据。</p>
        <p>核验：<code>npm test</code>（Node 与浏览器同一套用例）· <code>npm run serve</code> 后打开本页 · <code>npm run verify</code> 一键核验。浏览器测试页：<code>tests/browser-tests.html</code>。</p>
      </footer>
    </div>`;

  const refs = {
    scenarioButtons: root.querySelector('#scenario-buttons'),
    modeButtons: root.querySelector('#mode-buttons'),
    activeSelect: root.querySelector('#active-release'),
    autoSwitch: root.querySelector('#auto-switch'),
    runBtn: root.querySelector('#run-btn'),
    resetBtn: root.querySelector('#reset-btn'),
    clearLogBtn: root.querySelector('#clear-log-btn'),
    modeNote: root.querySelector('#mode-note'),
    cardList: root.querySelector('#card-list'),
    cardPanelHint: root.querySelector('#card-panel-hint'),
    statArrived: root.querySelector('#stat-arrived'),
    statMatched: root.querySelector('#stat-matched'),
    statMismatch: root.querySelector('#stat-mismatch'),
    statUnresolved: root.querySelector('#stat-unresolved'),
    statReads: root.querySelector('#stat-reads'),
    statElapsed: root.querySelector('#stat-elapsed'),
    readChips: root.querySelector('#read-chips'),
    cachePanel: root.querySelector('#cache-panel'),
    hotspotTable: root.querySelector('#hotspot-table'),
    eventLog: root.querySelector('#event-log'),
  };

  function syncControlClasses() {
    root.querySelectorAll('.scenario-btn').forEach((btn) => {
      btn.classList.toggle('is-active', btn.dataset.scenario === state.scenarioId);
    });
    root.querySelectorAll('.mode-btn').forEach((btn) => {
      btn.classList.toggle('is-active', btn.dataset.mode === state.mode);
    });
    refs.activeSelect.value = state.activeReleaseId;
    refs.autoSwitch.checked = state.autoSwitch;
    refs.modeNote.textContent = state.mode === 'correct'
      ? '正确模式：缓存以 releaseId 为键，同版并发共享一次加载；当前版本选择器仅作演示，不参与定位。'
      : '旧逻辑对照：解析使用“当前发布版本”的地图且每卡完整重读——可观察 32 次读取与串版错行列（这正是题面事故）。';
    refs.modeNote.classList.toggle('is-legacy', state.mode === 'legacy');
  }

  function log(kind, text) {
    const entry = { t: Date.now() - state.runStartedAt, kind, text };
    state.log.push(entry);
    if (state.log.length > 500) state.log.shift();
    const line = document.createElement('div');
    line.className = `log-line log-${kind}`;
    line.innerHTML = `<span class="log-t">t+${entry.t}ms</span><span class="log-text">${escapeHtml(text)}</span>`;
    refs.eventLog.appendChild(line);
    while (refs.eventLog.children.length > 200) refs.eventLog.removeChild(refs.eventLog.firstChild);
    refs.eventLog.scrollTop = refs.eventLog.scrollHeight;
  }

  async function fetchJson(rel) {
    const res = await fetch(new URL(rel, DATA_BASE));
    if (!res.ok) throw new Error(`读取 ${rel} 失败：HTTP ${res.status}`);
    return res.json();
  }

  async function fetchText(rel) {
    const res = await fetch(new URL(rel, DATA_BASE));
    if (!res.ok) throw new Error(`读取 ${rel} 失败：HTTP ${res.status}`);
    return res.text();
  }

  async function ensureData() {
    if (state.data) return state.data;
    if (!state.dataPromise) {
      state.dataPromise = (async () => {
        const releasesDoc = await fetchJson('releases.json');
        const releases = releasesDoc.releases;
        const scenarios = new Map();
        for (const s of SCENARIOS) {
          const doc = await fetchJson(`diagnostics-${s.id}.json`);
          scenarios.set(s.id, doc);
        }
        const bundles = new Map();
        await Promise.all(
          releases
            .filter((r) => r.bundlePath)
            .map(async (r) => {
              try {
                bundles.set(r.releaseId, await fetchText(r.bundlePath));
              } catch {
                bundles.set(r.releaseId, null);
              }
            }),
        );
        return { releases, releasesById: new Map(releases.map((r) => [r.releaseId, r])), scenarios, bundles };
      })();
    }
    state.data = await state.dataPromise;
    return state.data;
  }

  function bundleLineHtml(card) {
    const text = state.data?.bundles?.get(card.releaseId);
    if (!text || !card.generated) return '';
    const lines = text.split('\n');
    const lineText = lines[card.generated.line - 1];
    if (lineText === undefined) return '';
    return `<div class="snippet gen-snippet"><span class="snippet-tag">生成脚本 ${escapeHtml(card.fileName ?? 'bundle.js')}:${card.generated.line}:${card.generated.column}</span><pre>${highlightColumn(lineText, card.generated.column)}</pre></div>`;
  }

  function originalSnippetHtml(enriched) {
    if (enriched.status !== 'resolved' || !enriched.sourceLine) return '';
    const rows = enriched.sourceLine
      .map((l) => `<div class="src-line ${l.isTarget ? 'is-target' : ''}"><span class="src-ln">${l.line}</span><code>${l.isTarget ? highlightColumn(l.text, enriched.original.column) : escapeHtml(l.text)}</code></div>`)
      .join('');
    return `<div class="snippet orig-snippet"><span class="snippet-tag">原始资料 ${escapeHtml(enriched.original.source)}（列 ${enriched.original.column} 高亮）</span><pre class="src-pre">${rows}</pre></div>`;
  }

  function cardRowHtml(enriched, arrivalIndex) {
    const cls = [
      'card-row',
      `rel-${enriched.releaseId}`,
      enriched.match === true ? 'is-match' : '',
      enriched.match === false ? 'is-mismatch' : '',
      enriched.status !== 'resolved' ? 'is-warn' : '',
    ].join(' ');
    const statusText = STATUS_LABEL[enriched.status] ?? enriched.status;
    let locationHtml;
    if (enriched.status === 'resolved') {
      locationHtml = `
        <code class="loc-gen">${escapeHtml(enriched.fileName ?? 'bundle.js')}:${enriched.generated.line}:${enriched.generated.column}</code>
        <span class="loc-arrow" aria-hidden="true">→</span>
        <code class="loc-orig">${escapeHtml(enriched.original.source)}:${enriched.original.line}:${enriched.original.column}${enriched.original.name ? ` <em class="fn-name">${escapeHtml(enriched.original.name)}</em>` : ''}</code>`;
    } else {
      locationHtml = `<code class="loc-gen">${enriched.generated ? `${escapeHtml(enriched.fileName ?? 'bundle.js')}:${enriched.generated.line}:${enriched.generated.column}` : '无坐标'}</code><span class="loc-arrow">→</span><span class="loc-reason">${escapeHtml(enriched.error ?? statusText)}</span>`;
    }
    const verifyHtml = enriched.expected
      ? `<div class="card-verify">${enriched.match === true
        ? '<span class="verify-ok">✓ 与该版本合成真值一致</span>'
        : enriched.match === false
          ? `<span class="verify-bad">✗ 串版/错行列（真值 ${escapeHtml(enriched.expected.source)}:${enriched.expected.line}:${enriched.expected.column}）；实际按 ${escapeHtml(enriched.resolvedWithReleaseId)} 地图解析</span>`
          : ''}</div>`
      : '<div class="card-verify"><span class="verify-neutral">边界卡：无合成真值，按降级状态展示</span></div>';

    return `
      <article class="${cls}" data-card-id="${escapeHtml(enriched.id)}" data-arrival="${arrivalIndex}">
        <div class="card-head">
          <span class="card-id">${escapeHtml(enriched.id)}</span>
          <span class="rel-badge rel-${escapeHtml(enriched.releaseId)}">${escapeHtml(enriched.releaseId)}</span>
          <span class="card-status status-${enriched.status}">${escapeHtml(statusText)}</span>
          <span class="card-arrival">#${arrivalIndex + 1} 抵达</span>
        </div>
        <div class="card-loc">${locationHtml}</div>
        <div class="card-msg" title="${escapeHtml(enriched.message)}">${escapeHtml(enriched.message)}</div>
        ${bundleLineHtml(enriched)}
        ${originalSnippetHtml(enriched)}
        ${verifyHtml}
      </article>`;
  }

  function renderCards() {
    if (state.stream.length === 0) {
      refs.cardList.innerHTML = '<div class="empty-hint">等待诊断抵达…</div>';
      return;
    }
    refs.cardList.innerHTML = state.stream.map((e, i) => cardRowHtml(e, i)).join('');
  }

  function renderStats() {
    const s = summarize(state.stream);
    refs.statArrived.textContent = String(state.stream.length);
    refs.statMatched.textContent = String(s.matched);
    refs.statMismatch.textContent = String(s.unmatched);
    refs.statUnresolved.textContent = String(s.unmapped + s.unknownRelease + s.invalidPosition + s.mapLoadFailed);

    if (state.mode === 'correct' && state.cache) {
      const st = state.cache.stats();
      refs.statReads.textContent = String(st.totalSuccessfulReads);
      renderReadChipsCorrect(st);
      renderCachePanel();
    } else if (state.mode === 'legacy' && state.legacy) {
      refs.statReads.textContent = String(state.legacy.reads);
      renderReadChipsLegacy();
      renderCachePanelLegacy();
    } else {
      refs.statReads.textContent = '0';
      refs.readChips.innerHTML = '<span class="chip-empty">尚未回放</span>';
      renderCachePanel();
    }
  }

  function renderReadChipsCorrect(stats) {
    const ids = state.data ? state.data.releases.map((r) => r.releaseId) : [...Object.keys(stats.perRelease)];
    refs.readChips.innerHTML = ids
      .map((id) => {
        const p = stats.perRelease[id];
        const reads = p?.successfulReads ?? 0;
        return `<span class="read-chip rel-${id} ${reads > 0 ? 'is-read' : 'is-idle'}">${escapeHtml(id)} 地图 ×${reads}</span>`;
      })
      .join('');
  }

  function renderReadChipsLegacy() {
    const counts = new Map();
    for (const entry of state.legacy.readLog) counts.set(entry.usedReleaseId, (counts.get(entry.usedReleaseId) ?? 0) + 1);
    const ids = state.data ? state.data.releases.map((r) => r.releaseId) : [...counts.keys()];
    refs.readChips.innerHTML = ids
      .map((id) => `<span class="read-chip rel-${id} ${counts.has(id) ? 'is-read-legacy' : 'is-idle'}">${escapeHtml(id)} 重读 ×${counts.get(id) ?? 0}</span>`)
      .join('');
  }

  function renderCachePanel() {
    if (!state.data) return;
    const st = state.cache?.stats();
    refs.cachePanel.innerHTML = state.data.releases
      .map((r) => {
        const p = st?.perRelease[r.releaseId];
        const reads = p?.successfulReads ?? 0;
        const cached = p?.cached ?? false;
        return `
          <div class="cache-row ${cached ? 'is-cached' : ''}" data-cache-release="${escapeHtml(r.releaseId)}">
            <span class="rel-dot rel-${escapeHtml(r.releaseId)}"></span>
            <div class="cache-meta">
              <strong>${escapeHtml(r.label)}</strong>
              <code>${escapeHtml(r.mapPath)}</code>
            </div>
            <div class="cache-counts">
              <span class="cache-reads ${reads === 1 ? 'ok' : reads > 1 ? 'bad' : ''}">完整读取 ×${reads}</span>
              <span class="cache-state">${cached ? '已缓存消费者' : reads > 0 ? '读取失败/重试' : '未读取（懒加载）'}</span>
            </div>
          </div>`;
      })
      .join('');
  }

  function renderCachePanelLegacy() {
    if (!state.data) return;
    const counts = new Map();
    for (const entry of state.legacy.readLog) counts.set(entry.usedReleaseId, (counts.get(entry.usedReleaseId) ?? 0) + 1);
    refs.cachePanel.innerHTML = state.data.releases
      .map((r) => {
        const n = counts.get(r.releaseId) ?? 0;
        return `
          <div class="cache-row is-legacy" data-cache-release="${escapeHtml(r.releaseId)}">
            <span class="rel-dot rel-${escapeHtml(r.releaseId)}"></span>
            <div class="cache-meta">
              <strong>${escapeHtml(r.label)}</strong>
              <code>${escapeHtml(r.mapPath)}</code>
            </div>
            <div class="cache-counts">
              <span class="cache-reads ${n > 1 ? 'bad' : n === 1 ? 'warn' : ''}">逐卡重读 ×${n}</span>
              <span class="cache-state">无缓存（旧逻辑）</span>
            </div>
          </div>`;
      })
      .join('');
  }

  function renderHotspotTable(scenarioDoc) {
    if (!scenarioDoc) return;
    // 以生成坐标为行，汇总各版本卡的合成真值
    const groups = new Map();
    for (const card of scenarioDoc.cards) {
      const key = `${card.generated.line}:${card.generated.column}`;
      if (!groups.has(key)) groups.set(key, { gen: card.generated, byRelease: new Map() });
      const g = groups.get(key);
      if (card.expected && !g.byRelease.has(card.releaseId)) {
        g.byRelease.set(card.releaseId, card.expected);
      }
    }
    const rows = [...groups.values()].slice(0, 8);
    refs.hotspotTable.innerHTML = `
      <table class="hotspot-table-inner">
        <thead><tr><th>生成位置 bundle.js</th><th>v1 原始</th><th>v2 原始</th><th>v3 原始</th></tr></thead>
        <tbody>
          ${rows
            .map((g) => {
              const cell = (id) => {
                const e = g.byRelease.get(id);
                return e ? `<code>${escapeHtml(e.source.split('/').pop())}:${e.line}:${e.column}</code>` : '<span class="cell-na">—</span>';
              };
              return `<tr><td class="gen-cell">${g.gen.line}:${g.gen.column}</td><td>${cell('v1')}</td><td>${cell('v2')}</td><td>${cell('v3')}</td></tr>`;
            })
            .join('')}
        </tbody>
      </table>`;
  }

  function applyActiveSwitch(releaseId, meta = {}) {
    state.activeReleaseId = releaseId;
    refs.activeSelect.value = releaseId;
    state.switches.push({ at: Date.now() - state.runStartedAt, releaseId, auto: Boolean(meta.auto) });
    if (state.mode === 'legacy' && state.legacy) state.legacy.setCurrentRelease(releaseId);
    log(
      'switch',
      `控制台当前版本切换 → ${releaseId}${meta.auto ? '（回放过半自动）' : '（手动）'}：` +
        (state.mode === 'correct'
          ? '正确管线只认卡片 releaseId，此切换不改变任何定位结果'
          : '旧逻辑将用该版本地图解析后续到达的卡片（迟到记录可能被挂到当前版本）'),
    );
    renderStats();
  }

  function resetView() {
    state.stream = [];
    state.log = [];
    state.switches = [];
    state.run = null;
    state.cache = null;
    state.legacy = null;
    refs.eventLog.innerHTML = '';
    refs.cardList.innerHTML = '<div class="empty-hint">选择场景后点击「开始交错回放」。32 张诊断将交错抵达；每张卡始终按自身 <code>releaseId</code> 定位。</div>';
    refs.statArrived.textContent = '0';
    refs.statMatched.textContent = '0';
    refs.statMismatch.textContent = '0';
    refs.statUnresolved.textContent = '0';
    refs.statReads.textContent = '0';
    refs.statElapsed.textContent = '–';
    refs.readChips.innerHTML = '<span class="chip-empty">尚未回放</span>';
    refs.cachePanel.innerHTML = '';
    refs.hotspotTable.innerHTML = '<div class="empty-hint">回放后按当前场景的合成真值填充。</div>';
    refs.cardPanelHint.textContent = '';
  }

  function setRunning(running) {
    state.running = running;
    refs.runBtn.disabled = running;
    refs.runBtn.textContent = running ? '回放中…' : '▶ 开始交错回放';
  }

  /**
   * 运行一个场景。
   * @param {string} scenarioId
   * @param {object} [opts] { mode?, fast?, autoSwitchTo?: string|null, initialActive?: string }
   */
  async function runScenario(scenarioId = state.scenarioId, opts = {}) {
    if (state.running) return state.run;
    const mode = opts.mode ?? state.mode;
    state.mode = mode;
    if (opts.initialActive) state.activeReleaseId = opts.initialActive;
    state.scenarioId = scenarioId;
    syncControlClasses();
    resetView();
    setRunning(true);
    state.runStartedAt = Date.now();
    const startedAt = Date.now();

    try {
      const data = await ensureData();
      const scenarioDoc = data.scenarios.get(scenarioId);
      if (!scenarioDoc) throw new Error(`未知场景 ${scenarioId}`);
      refs.cardPanelHint.textContent = scenarioDoc.cardCount != null ? `共 ${scenarioDoc.cardCount} 卡` : '';

      log('run-start', `场景 ${scenarioId}：${scenarioDoc.title}；模式=${mode === 'correct' ? '版本键控缓存' : '旧逻辑当前版本单例+逐卡重读'}`);

      let cache = null;
      let legacy = null;
      if (mode === 'correct') {
        cache = new LocationMapCache({
          loadMap: (release) => fetchJson(release.mapPath),
          onEvent: (ev) => {
            if (ev.type === 'map-read-start') log('map-read', `完整读取定位资料 #${ev.attempt}：${ev.mapPath}（release=${ev.releaseId}）`);
            else if (ev.type === 'map-read-done') log('map-ok', `地图解析完成：${ev.releaseId}，${ev.segmentCount} 段 / ${ev.generatedLineCount} 生成行，缓存供后续卡片复用`);
            else if (ev.type === 'map-read-error') log('map-error', `地图读取/解析失败：${ev.releaseId} — ${ev.error}`);
            renderStats();
          },
        });
        state.cache = cache;
      } else {
        legacy = new LegacyCurrentVersionResolver({
          loadMap: (release) => fetchJson(release.mapPath),
          releases: data.releases,
          currentReleaseId: state.activeReleaseId,
        });
        state.legacy = legacy;
        log('legacy-init', `旧逻辑当前版本指针 = ${state.activeReleaseId}；每张卡都会重新完整读取当前版本地图`);
      }

      const autoTarget = opts.autoSwitchTo === undefined
        ? (state.autoSwitch
          ? scenarioId === 'threeway' ? 'v3' : scenarioId === 'alternating' ? 'v2' : null
          : null)
        : opts.autoSwitchTo;
      let autoSwitched = false;
      const switchThreshold = Math.ceil(scenarioDoc.cards.length / 2);

      const ordered = await replayBatch(scenarioDoc.cards, {
        arrivalDelay: opts.fast ? () => 0 : (card) => card.arrivalDelayMs ?? 0,
        resolve: (card) => (mode === 'correct' ? enrichCard(card, cache, data.releases) : legacy.resolve(card)),
        onResolved: (enriched) => {
          state.stream.push(enriched);
          renderCards();
          renderStats();
          if (autoTarget && !autoSwitched && state.stream.length >= switchThreshold) {
            autoSwitched = true;
            applyActiveSwitch(autoTarget, { auto: true });
          }
        },
      });

      const elapsed = Date.now() - startedAt;
      const summary = summarize(ordered);
      refs.statElapsed.textContent = `${elapsed}ms`;
      renderCards();
      renderStats();
      renderHotspotTable(scenarioDoc);

      if (mode === 'correct') {
        const st = cache.stats();
        log('run-done', `回放完成：${summary.total} 卡，一致 ${summary.matched}，串版 ${summary.unmatched}，降级 ${summary.unmapped + summary.unknownRelease + summary.invalidPosition + summary.mapLoadFailed}；定位资料成功完整读取 ${st.totalSuccessfulReads} 次（${st.cachedCount} 个版本已缓存）`);
      } else {
        log('run-done', `旧逻辑回放完成：读取地图 ${legacy.reads} 次；与卡片自身版本真值不符 ${summary.unmatched} 张`);
      }

      const report = {
        scenarioId,
        mode,
        elapsedMs: elapsed,
        cardCount: ordered.length,
        ordered,
        summary,
        readStats: mode === 'correct' ? cache.stats() : null,
        legacyReads: mode === 'legacy' ? legacy.reads : 0,
        legacyByRelease: (() => {
          const m = {};
          for (const e of legacy?.readLog ?? []) m[e.usedReleaseId] = (m[e.usedReleaseId] ?? 0) + 1;
          return m;
        })(),
        switches: [...state.switches],
      };
      state.run = report;
      return report;
    } catch (err) {
      log('fatal', `回放失败：${err?.message ?? err}`);
      throw err;
    } finally {
      setRunning(false);
    }
  }

  /**
   * 浏览器自检套件（index.html?verify=all 调用）：
   * 正确 A / 正确 B（过半切 v3）/ 旧逻辑 A（过半切 v2，应复现 32 读与串版）/ 边界 C。
   * 返回机器可读报告，并把总体状态写到可选的报告节点。
   */
  async function runVerifySuite() {
    const checks = [];
    const push = (name, pass, detail) => checks.push({ name, pass: Boolean(pass), detail: detail ?? null });

    const rA = await runScenario('alternating', { mode: 'correct', fast: true });
    push('A 正确管线：32 卡全部与各自版本真值一致', rA.summary.matched === 32 && rA.summary.unmatched === 0, rA.summary);
    push('A 每版地图仅完整读取 1 次（总 2）', rA.readStats.totalSuccessfulReads === 2
      && rA.readStats.perRelease.v1.successfulReads === 1
      && rA.readStats.perRelease.v2.successfulReads === 1, rA.readStats);

    const rB = await runScenario('threeway', { mode: 'correct', fast: true, autoSwitchTo: 'v3' });
    push('B 三版交错：32 卡全部正确（含过半切换 v3）', rB.summary.matched === 32 && rB.summary.unmatched === 0, rB.summary);
    push('B v1/v2/v3 地图各读取 1 次（总 3）', rB.readStats.totalSuccessfulReads === 3
      && ['v1', 'v2', 'v3'].every((id) => rB.readStats.perRelease[id]?.successfulReads === 1), rB.readStats);
    push('B 记录到中途切换事件且正确结果不受影响', rB.switches.some((s) => s.releaseId === 'v3'), rB.switches);

    const rLegacy = await runScenario('alternating', { mode: 'legacy', fast: true, initialActive: 'v1', autoSwitchTo: 'v2' });
    push('旧逻辑对照：32 卡逐卡重读（reads=32）', rLegacy.legacyReads === 32, { legacyReads: rLegacy.legacyReads, byRelease: rLegacy.legacyByRelease });
    push('旧逻辑对照：复现串版错行列（unmatched>0）', rLegacy.summary.unmatched > 0, rLegacy.summary);

    const rC = await runScenario('edge', { mode: 'correct', fast: true, autoSwitchTo: null });
    const statuses = new Map(rC.ordered.map((c) => [c.id, c.status]));
    push('C 边界：六卡状态全部符合预期',
      statuses.get('ERR-C-0001') === 'unknown_release'
      && statuses.get('ERR-C-0002') === 'unmapped'
      && statuses.get('ERR-C-0003') === 'invalid_position'
      && statuses.get('ERR-C-0004') === 'map_load_failed'
      && statuses.get('ERR-C-0005') === 'resolved'
      && statuses.get('ERR-C-0006') === 'unmapped',
      Object.fromEntries(statuses));

    const status = checks.every((c) => c.pass) ? 'passed' : 'failed';
    const report = {
      schema: 'feedback-studio/browser-verify/v1',
      status,
      generatedAt: new Date().toISOString(),
      checks,
    };

    const reportEl = document.getElementById('verify-report');
    if (reportEl) {
      reportEl.hidden = false;
      reportEl.setAttribute('data-status', status);
      reportEl.textContent = JSON.stringify(report, null, 2);
    }
    if (typeof window !== 'undefined') window.__VERIFY_REPORT__ = report;
    return report;
  }

  // ---------- 事件绑定 ----------
  refs.scenarioButtons.addEventListener('click', (event) => {
    const btn = event.target.closest('.scenario-btn');
    if (!btn || state.running) return;
    state.scenarioId = btn.dataset.scenario;
    syncControlClasses();
  });
  refs.modeButtons.addEventListener('click', (event) => {
    const btn = event.target.closest('.mode-btn');
    if (!btn || state.running) return;
    state.mode = btn.dataset.mode;
    syncControlClasses();
  });
  refs.activeSelect.addEventListener('change', () => {
    applyActiveSwitch(refs.activeSelect.value, { auto: false });
  });
  refs.autoSwitch.addEventListener('change', () => {
    state.autoSwitch = refs.autoSwitch.checked;
  });
  refs.runBtn.addEventListener('click', () => {
    runScenario(state.scenarioId).catch((err) => {
      // 界面已记录 fatal 日志；这里避免未处理 rejection
      console.error('[app] runScenario failed', err);
    });
  });
  refs.resetBtn.addEventListener('click', () => {
    if (state.running) return;
    resetView();
    syncControlClasses();
  });
  refs.clearLogBtn.addEventListener('click', () => {
    state.log = [];
    refs.eventLog.innerHTML = '';
  });

  syncControlClasses();
  renderCachePanel();

  return {
    root,
    state,
    runScenario,
    runVerifySuite,
    reset: resetView,
    // 测试辅助：直接以编程方式切换当前版本
    switchActive: (id) => applyActiveSwitch(id, { auto: false }),
  };
}
