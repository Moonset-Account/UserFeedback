// 查看器主控：页签 / 纸面栈 / 网络台账 / 事件流 / 演示场景 / 对外核验 API。
// 所有页签的 DOM 节点在此创建并交给各自 TabSession 独占。

import { PackageRegistry } from './registry.js';
import { TabSession } from './session.js';
import {
  DOCS,
  PACKAGE_BYTES,
  MIXED_BUDGET_BYTES,
  createPacedByteStream,
  encodeManuscript,
} from '../shared/protocol.js';
import { ManuscriptPipeline } from '../shared/pipeline.js';

const MAX_EVENT_ROWS = 160;

export class ViewerController {
  constructor(documentRef = document) {
    this.doc = documentRef;
    this.root = documentRef;
    this.tabs = new Map();
    this.order = [];
    this.activeId = null;
    this.eventLog = [];
    this.eventSeq = 0;
    this.serverOk = null;
    this.ready = false;
    this._autoSeq = 0;
    this._bound = false;
    this._toastTimer = null;
    this.registry = new PackageRegistry({
      onLedgerChange: () => this.renderLedger(),
    });
  }

  async init() {
    this._cacheDom();
    this._bindToolbar();
    this.renderLedger();
    this.renderEvents();
    this.serverOk = await this._probeServer();
    this._renderHealth();
    this.ready = true;
    this._emit({ type: 'boot', serverOk: this.serverOk, at: Date.now() });
  }

  _cacheDom() {
    this.tabBar = this.doc.getElementById('tab-bar');
    this.paneStack = this.doc.getElementById('pane-stack');
    this.ledgerBody = this.doc.getElementById('ledger-body');
    this.ledgerEmpty = this.doc.getElementById('ledger-empty');
    this.eventLogEl = this.doc.getElementById('event-log');
    this.healthPill = this.doc.getElementById('health-pill');
    this.toastEl = this.doc.getElementById('toast');
    this.benchmarkBtn = this.doc.getElementById('benchmark-btn');
    this.benchmarkResult = this.doc.getElementById('benchmark-result');
    this.emptyState = this.doc.getElementById('empty-state');
  }

  _bindToolbar() {
    if (this._bound) return;
    this._bound = true;
    this.doc.getElementById('btn-cold-a').addEventListener('click', () => {
      this.runColdTwoA().catch((err) => this.toast(String(err.message || err)));
    });
    this.doc.getElementById('btn-mixed-b').addEventListener('click', () => {
      this.openB().catch((err) => this.toast(String(err.message || err)));
    });
    this.doc.getElementById('btn-race').addEventListener('click', () => {
      this.runRaceDemo().catch((err) => this.toast(String(err.message || err)));
    });
    this.doc.getElementById('btn-reset').addEventListener('click', () => {
      this.resetAll().catch((err) => this.toast(String(err.message || err)));
    });
    if (this.benchmarkBtn) {
      this.benchmarkBtn.addEventListener('click', () => {
        this.runBenchmark().then((r) => {
          if (this.benchmarkResult) {
            this.benchmarkResult.textContent =
              `解析吞吐 ${r.throughputMBps.toFixed(1)} MiB/s（${r.bytes} B / ${r.ms} ms，${r.lines} 行）`;
          }
        }).catch((err) => this.toast(String(err.message || err)));
      });
    }
  }

  async _probeServer() {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), 1200);
    try {
      const res = await fetch('api/health', { cache: 'no-store', signal: controller.signal });
      if (!res.ok) return false;
      const data = await res.json().catch(() => null);
      return !!(data && data.ok);
    } catch {
      return false;
    } finally {
      clearTimeout(timer);
    }
  }

  _renderHealth() {
    if (!this.healthPill) return;
    if (this.serverOk) {
      this.healthPill.textContent = '本机分块流服务：已连接（/stream 真实分块）';
      this.healthPill.className = 'health-pill ok';
    } else {
      this.healthPill.textContent = '静态托管模式：浏览器内节拍分块（功能等价）';
      this.healthPill.className = 'health-pill warn';
    }
  }

  toast(message) {
    if (!this.toastEl) return;
    this.toastEl.textContent = message;
    this.toastEl.classList.add('show');
    clearTimeout(this._toastTimer);
    this._toastTimer = setTimeout(() => this.toastEl.classList.remove('show'), 3200);
  }

  _emit(event) {
    this.eventLog.push({ seq: ++this.eventSeq, ...event });
    if (this.eventLog.length > 500) this.eventLog.shift();
    this.renderEvents();
  }

  // -------------------------------------------------------------------------
  // 页签管理
  // -------------------------------------------------------------------------

  /**
   * 打开一个页签并开始接收。spec:
   *   { id?, title?, docId?, url?, stream?, schedule?, transport? }
   * 未给 url/stream 时按 docId 解析：优先本机 /stream 分块端点，否则取 fixtures 并在浏览器内节拍。
   */
  async openTab(spec) {
    if (!spec || !spec.docId && !spec.url) throw new Error('openTab 需要 docId 或 url');
    const id = spec.id || `tab-${++this._autoSeq}`;
    if (this.tabs.has(id)) {
      this.switchTab(id);
      return id;
    }

    const source = await this._resolveSource(spec);

    const tabButton = this.doc.createElement('div');
    tabButton.className = 'tab';
    tabButton.role = 'tab';
    tabButton.tabIndex = 0;
    tabButton.dataset.tabId = id;
    tabButton.setAttribute('aria-selected', 'false');
    tabButton.innerHTML =
      '<span class="tab-dot" data-role="dot"></span>' +
      '<span class="tab-title"></span>' +
      '<span class="tab-kind" data-role="tab-kind">?</span>' +
      '<span class="tab-state" data-role="tab-state">准备</span>' +
      '<button type="button" class="tab-close" data-role="close" aria-label="关闭页签">×</button>';
    tabButton.querySelector('.tab-title').textContent = spec.title || spec.docId || id;
    tabButton.addEventListener('click', (event) => {
      if (event.target.closest('[data-role="close"]')) return;
      this.switchTab(id);
    });
    tabButton.addEventListener('keydown', (event) => {
      if (event.key === 'Enter' || event.key === ' ') {
        event.preventDefault();
        this.switchTab(id);
      }
    });
    tabButton.querySelector('[data-role="close"]').addEventListener('click', (event) => {
      event.stopPropagation();
      this.closeTab(id);
    });
    this.tabBar.appendChild(tabButton);
    if (this.emptyState) this.emptyState.hidden = true;

    const paneEl = this.doc.createElement('section');
    paneEl.className = 'paper-pane';
    paneEl.role = 'tabpanel';
    paneEl.dataset.paneId = id;
    paneEl.dataset.tabId = id;
    paneEl.dataset.docId = spec.docId || id;
    paneEl.dataset.phase = 'init';
    paneEl.hidden = true;
    paneEl.innerHTML =
      '<div class="paper-scroll"><article class="paper" data-role="paper" aria-label="稿笺纸面"></article></div>' +
      '<footer class="pane-bar"><span data-role="status">初始化…</span>' +
      '<span class="pane-hint">纸面仅在第三字节确认且对应阅读包就绪后出现行</span></footer>';
    this.paneStack.appendChild(paneEl);

    const paperEl = paneEl.querySelector('[data-role="paper"]');
    const statusEl = paneEl.querySelector('[data-role="status"]');

    const session = new TabSession({
      id,
      spec,
      paneEl,
      paperEl,
      statusEl,
      tabButton,
      registry: this.registry,
      emit: (event) => this._emit(event),
    });
    this.tabs.set(id, session);
    this.order.push(id);
    this._emit({ type: 'tab-open', tabId: id, docId: session.docId, title: session.title, at: Date.now() });

    // 先切到新页签（与真实点击一致），再启动流；会话之间互不阻塞。
    this.switchTab(id);
    session.start(source).catch((err) => this._emit({ type: 'error', tabId: id, error: String(err), at: Date.now() }));
    return id;
  }

  async _resolveSource(spec) {
    if (spec.stream) return { stream: spec.stream };
    if (spec.url) return { url: spec.url };

    const schedule = spec.schedule || {};
    const query = new URLSearchParams();
    for (const [key, value] of Object.entries(schedule)) {
      if (value != null) query.set(key, String(value));
    }
    const queryString = query.toString();
    const useServer = spec.transport === 'server' || (spec.transport !== 'paced' && this.serverOk);

    if (useServer) {
      return { url: `stream/${encodeURIComponent(spec.docId)}${queryString ? `?${queryString}` : ''}` };
    }
    // 纯静态托管（如 python3 -m http.server）：取合成 .ms 成品文件，在浏览器内按同一节拍切分。
    const response = await fetch(`fixtures/${encodeURIComponent(spec.docId)}.ms`);
    if (!response.ok) throw new Error(`合成稿件文件缺失: fixtures/${spec.docId}.ms（请先运行 npm run build）`);
    const buffer = await response.arrayBuffer();
    return { stream: createPacedByteStream(new Uint8Array(buffer), schedule) };
  }

  switchTab(id) {
    if (!this.tabs.has(id)) return false;
    this.activeId = id;
    for (const [tabId, session] of this.tabs) {
      const active = tabId === id;
      session.paneEl.hidden = !active;
      session.tabButton.classList.toggle('active', active);
      session.tabButton.setAttribute('aria-selected', active ? 'true' : 'false');
    }
    this._emit({ type: 'switch', tabId: id, at: Date.now() });
    return true;
  }

  closeTab(id) {
    const session = this.tabs.get(id);
    if (!session) return;
    session.destroy();
    session.tabButton.remove();
    session.paneEl.remove();
    this.tabs.delete(id);
    this.order = this.order.filter((x) => x !== id);
    this._emit({ type: 'tab-close', tabId: id, at: Date.now() });
    if (this.activeId === id) {
      const next = this.order[this.order.length - 1] || null;
      if (next) this.switchTab(next);
      else this.activeId = null;
    }
  }

  closeAllTabs() {
    for (const id of [...this.tabs.keys()]) this.closeTab(id);
    this.activeId = null;
    if (this.emptyState) this.emptyState.hidden = false;
  }

  async resetAll() {
    this.closeAllTabs();
    this.registry.reset();
    this.eventLog = [];
    this.eventSeq = 0;
    this.renderLedger();
    this.renderEvents();
    this._emit({ type: 'reset', at: Date.now() });
    return this.state();
  }

  // -------------------------------------------------------------------------
  // 题面场景编排（按钮与自动化测试共用同一批方法）
  // -------------------------------------------------------------------------

  async runColdTwoA() {
    await this.resetAll();
    // 两个页签的前缀首块都只含 50 51，并同时抵达；第三字节延迟约 1.2s。
    const schedule = { preset: 'prefix2', hold: 1200, step: 90, chunk: 40 };
    await this.openTab({ id: 'a1', title: 'A 稿 · 晨风笺', docId: 'a-alpha', schedule });
    await this.openTab({ id: 'a2', title: 'A 稿 · 夜雨笺', docId: 'a-beta', schedule });
    this.switchTab('a1');
    return this.state();
  }

  async openB() {
    const schedule = { preset: 'prefix2', hold: 1000, step: 90, chunk: 36 };
    const id = await this.openTab({ id: 'b1', title: 'B 稿 · 密格笺', docId: 'b-gamma', schedule });
    this.switchTab(id);
    return this.state();
  }

  async runRaceDemo() {
    await this.resetAll();
    const slow = { preset: 'prefix2', hold: 900, step: 35, chunk: 12 };
    await this.openTab({ id: 'race-a', title: 'A 稿 · 竞切 A', docId: 'a-beta', schedule: slow });
    await this.openTab({ id: 'race-b', title: 'B 稿 · 竞切 B', docId: 'b-gamma', schedule: slow });
    const ids = ['race-a', 'race-b'];
    for (let i = 0; i < 26; i += 1) {
      this.switchTab(ids[i % 2]);
      await new Promise((r) => setTimeout(r, 65));
    }
    this.switchTab('race-a');
    return this.state();
  }

  // -------------------------------------------------------------------------
  // 状态 / 台账 / 事件渲染
  // -------------------------------------------------------------------------

  state() {
    return {
      ready: this.ready,
      serverOk: this.serverOk,
      activeId: this.activeId,
      budget: { A: PACKAGE_BYTES.A, B: PACKAGE_BYTES.B, total: MIXED_BUDGET_BYTES },
      tabs: this.order.map((id) => this.tabs.get(id).snapshot()),
    };
  }

  paneSnapshot() {
    return {
      activeId: this.activeId,
      panes: this.order.map((id) => {
        const s = this.tabs.get(id).snapshot();
        return {
          id: s.id,
          docId: s.docId,
          kind: s.kind,
          phase: s.phase,
          hidden: s.hidden,
          lineCount: s.lineCount,
          text: s.paperText,
        };
      }),
    };
  }

  ledger() {
    return this.registry.snapshotLedger();
  }

  events() {
    return this.eventLog.slice(-300);
  }

  renderLedger() {
    if (!this.ledgerBody) return;
    const { entries, totals } = this.registry.snapshotLedger();
    this.ledgerBody.innerHTML = '';
    if (this.ledgerEmpty) this.ledgerEmpty.style.display = entries.length ? 'none' : 'block';
    for (const e of entries) {
      const tr = this.doc.createElement('tr');
      tr.className = `ledger-row status-${e.status}`;
      const statusText = {
        pending: '请求中',
        ok: '完成',
        'network-error': '网络错误',
        'http-error': 'HTTP 错误',
        'invalid-package': '包非法',
        'size-mismatch': '体积不符',
      }[e.status] || e.status;
      tr.innerHTML =
        `<td><span class="pkg-badge pkg-${e.kind.toLowerCase()}">${e.kind}</span></td>` +
        `<td class="mono">${escapeHtml(e.url)}</td>` +
        `<td class="num">${e.bytes || '—'}</td>` +
        `<td>${statusText}${e.error ? `：${escapeHtml(e.error)}` : ''}</td>`;
      this.ledgerBody.appendChild(tr);
    }
    this._setCounter('meter-a-requests', `${totals.A.requests} 次`);
    this._setCounter('meter-a-bytes', `${totals.A.bytes} / ${PACKAGE_BYTES.A} B`);
    this._setCounter('meter-b-requests', `${totals.B.requests} 次`);
    this._setCounter('meter-b-bytes', `${totals.B.bytes} / ${PACKAGE_BYTES.B} B`);
    this._setCounter('meter-total', `${totals.totalBytes} / ${MIXED_BUDGET_BYTES} B`);
    this._setBar('budget-a-bar', totals.A.bytes / PACKAGE_BYTES.A);
    this._setBar('budget-b-bar', totals.B.bytes / PACKAGE_BYTES.B);
    this._setBar('budget-total-bar', totals.totalBytes / MIXED_BUDGET_BYTES);
    const summary = this.doc.getElementById('budget-summary');
    if (summary) {
      const aOk = totals.A.requests === 0 || (totals.A.ok >= 1 && totals.A.bytes === PACKAGE_BYTES.A);
      const bOk = totals.B.requests === 0 || (totals.B.ok >= 1 && totals.B.bytes === PACKAGE_BYTES.B);
      const totalOk = totals.totalBytes <= MIXED_BUDGET_BYTES;
      summary.textContent = `预算核验：A 包 ${totals.A.bytes} B${aOk ? '✓' : '…'}；B 包 ${totals.B.bytes} B${bOk ? '✓' : '…'}；累计 ${totals.totalBytes} B ${totalOk ? '≤ 16384 ✓' : '超预算 ✗'}`;
      summary.className = 'budget-summary ' + (totalOk && aOk && bOk ? 'ok' : 'pending');
    }
  }

  _setCounter(id, text) {
    const el = this.doc.getElementById(id);
    if (el) el.textContent = text;
  }

  _setBar(id, ratio) {
    const el = this.doc.getElementById(id);
    if (el) el.style.width = `${Math.min(100, Math.max(0, ratio * 100))}%`;
  }

  renderEvents() {
    if (!this.eventLogEl) return;
    const atBottom = this.eventLogEl.scrollTop + this.eventLogEl.clientHeight > this.eventLogEl.scrollHeight - 24;
    const rows = this.eventLog.slice(-MAX_EVENT_ROWS);
    this.eventLogEl.innerHTML = rows
      .map((e) => {
        const time = new Date(e.at || Date.now()).toLocaleTimeString('zh-CN', { hour12: false }) +
          '.' + String((e.at || Date.now()) % 1000).padStart(3, '0');
        let detail = '';
        if (e.type === 'line') detail = `${e.tabId} #${e.index} ${e.kind}：${truncate(e.text, 42)}`;
        else if (e.type === 'phase') detail = `${e.tabId} ${e.phase}${e.kind ? `(${e.kind})` : ''} ${e.prefixBytes != null ? `前缀${e.prefixBytes}/3` : ''} ${e.lineCount ?? ''}行`;
        else if (e.type === 'switch') detail = `切换到 ${e.tabId}`;
        else if (e.type === 'tab-open') detail = `打开 ${e.tabId} ← ${e.docId}`;
        else if (e.type === 'tab-close') detail = `关闭 ${e.tabId}`;
        else if (e.type === 'error') detail = `${e.tabId || ''} 错误：${e.error || ''}`;
        else if (e.type === 'reset') detail = '重置页签与台账';
        else if (e.type === 'boot') detail = `启动完成，分块服务=${e.serverOk}`;
        return `<div class="event-row event-${escapeHtml(e.type)}"><span class="event-time">${time}</span><span class="event-type">${escapeHtml(e.type)}</span><span class="event-detail">${escapeHtml(detail)}</span></div>`;
      })
      .join('');
    if (atBottom) this.eventLogEl.scrollTop = this.eventLogEl.scrollHeight;
  }

  // -------------------------------------------------------------------------
  // 性能自检：用合成大稿压测同一套增量管线（不触网，包取已缓存/内存构建）
  // -------------------------------------------------------------------------

  async runBenchmark() {
    const lines = [];
    const base = DOCS[0].lines;
    for (let i = 0; i < 4000; i += 1) {
      lines.push(`[BENCH·${String(i).padStart(5, '0')}] ` + base[i % base.length] + ` 性能压测行 ${i}`);
    }
    const doc = { id: 'bench-a', kind: 'A', framing: 'newline-text', lines };
    const bytes = encodeManuscript(doc);
    const pkg = await this.registry.acquire('A'); // 走真实缓存/请求（首次场景已缓存则无网络）
    const pipeline = new ManuscriptPipeline({ packageProvider: async () => pkg });
    const t0 = performance.now();
    const chunkSize = 4096;
    for (let off = 0; off < bytes.length; off += chunkSize) {
      pipeline.feed(bytes.subarray(off, Math.min(off + chunkSize, bytes.length)));
    }
    pipeline.end();
    // 包提供者与续解在微任务中完成，等待管线进入 done/error 后再统计行数与耗时。
    await new Promise((resolve) => {
      const started = Date.now();
      const timer = setInterval(() => {
        if (pipeline.phase === 'done' || pipeline.phase === 'error' || Date.now() - started > 10000) {
          clearInterval(timer);
          resolve();
        }
      }, 4);
    });
    const ms = Math.max(1, performance.now() - t0);
    const throughputMBps = bytes.length / 1024 / 1024 / (ms / 1000);
    return { bytes: bytes.length, lines: pipeline.lines.length, phase: pipeline.phase, ms: Math.round(ms), throughputMBps };
  }

  /** 供自动化测试 / 控制台使用的稳定 API。 */
  api() {
    return {
      version: '1.0.0',
      ready: this.ready,
      constants: {
        MAGIC: [0x50, 0x51],
        KIND_A: 0x41,
        KIND_B: 0x42,
        PACKAGE_BYTES,
        MIXED_BUDGET_BYTES,
      },
      resetAll: () => this.resetAll(),
      openTab: (spec) => this.openTab(spec),
      switchTab: (id) => this.switchTab(id),
      closeTab: (id) => this.closeTab(id),
      runColdTwoA: () => this.runColdTwoA(),
      openB: () => this.openB(),
      runRaceDemo: () => this.runRaceDemo(),
      state: () => this.state(),
      paneSnapshot: () => this.paneSnapshot(),
      paperText: (id) => {
        const s = this.tabs.get(id)?.snapshot();
        return s ? s.paperText : null;
      },
      ledger: () => this.ledger(),
      events: () => this.events(),
      runBenchmark: () => this.runBenchmark(),
    };
  }
}

function escapeHtml(value) {
  return String(value == null ? '' : value)
    .replaceAll('&', '&amp;')
    .replaceAll('<', '&lt;')
    .replaceAll('>', '&gt;')
    .replaceAll('"', '&quot;')
    .replaceAll("'", '&#39;');
}

function truncate(text, max) {
  const s = String(text);
  return s.length > max ? `${s.slice(0, max)}…` : s;
}
