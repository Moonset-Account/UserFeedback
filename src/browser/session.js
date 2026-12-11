// 浏览器侧页签会话：每个页签拥有独立的 ManuscriptPipeline、AbortController、
// 独立的纸面 DOM 节点与行数组。解码行永远只 append 到本会话自己的 paper 节点，
// 从结构上杜绝“快速切签把 B 稿第一行放进 A 窗”的串窗问题。

import { ManuscriptPipeline } from '../shared/pipeline.js';

const PHASE_TEXT = {
  'awaiting-prefix': '等待前缀：50 51 尚未到齐，纸面留空',
  'loading-package': '前缀已确认，正在读取对应格式阅读包…',
  decoding: '正文分块接收与解码中…',
  done: '接收完成',
  error: '已停止：输入不符合约定（不做猜测）',
};

export class TabSession {
  /**
   * @param {object} opts
   * @param {string} opts.id 页签 id
   * @param {object} opts.spec openTab 传入的规格
   * @param {HTMLElement} opts.paneEl 本页签专属 <section class="paper-pane">
   * @param {HTMLElement} opts.paperEl 本页签专属纸面 <article class="paper">
   * @param {HTMLElement} opts.statusEl 本页签状态条
   * @param {HTMLElement} opts.tabButton 页签按钮（用于同步状态点）
   * @param {import('./registry.js').PackageRegistry} opts.registry
   * @param {(event:object)=>void} [opts.emit] 事件总线回调
   */
  constructor(opts) {
    this.id = opts.id;
    this.spec = opts.spec;
    this.docId = opts.spec.docId || opts.spec.id || this.id;
    this.title = opts.spec.title || this.docId;

    this.paneEl = opts.paneEl;
    this.paperEl = opts.paperEl;
    this.statusEl = opts.statusEl;
    this.tabButton = opts.tabButton;
    this.registry = opts.registry;
    this.emit = opts.emit || (() => {});

    this.abortController = new AbortController();
    this.pipeline = null;
    this.destroyed = false;
    this.startedAt = null;
    this.firstLineAt = null;
    this.finishedAt = null;
    this.errorInfo = null;
  }

  async start(source) {
    this.startedAt = performance.now();
    const pipeline = new ManuscriptPipeline({
      packageProvider: (kind) => this.registry.acquire(kind),
      onPhase: (snapshot) => this._handlePhase(snapshot),
      onLine: (line) => this._handleLine(line),
      onError: (err) => {
        this.errorInfo = { message: err.message, code: err.code || 'error' };
        this.emit({ type: 'error', tabId: this.id, docId: this.docId, error: this.errorInfo, at: Date.now() });
      },
    });
    this.pipeline = pipeline;

    try {
      let stream;
      if (source && source.stream) {
        stream = source.stream;
      } else if (source && source.url) {
        const response = await fetch(source.url, { signal: this.abortController.signal });
        if (!response.ok) throw new Error(`稿件流 HTTP ${response.status}：${source.url}`);
        if (!response.body) throw new Error('当前浏览器不支持 response.body 流式读取');
        stream = response.body;
      } else {
        throw new Error('TabSession 需要 url 或 stream');
      }

      const reader = stream.getReader();
      for (;;) {
        const { value, done } = await reader.read();
        if (done) break;
        if (value) pipeline.feed(value);
      }
      pipeline.end();
    } catch (err) {
      if (err && err.name === 'AbortError') return; // 页签被关闭，静默退出
      if (!this.destroyed) pipeline.fail(err, 'transport-error');
    }
  }

  _handlePhase(snapshot) {
    if (this.destroyed) return;
    this.paneEl.dataset.phase = snapshot.phase;
    if (snapshot.kind) this.paneEl.dataset.kind = snapshot.kind;
    if (snapshot.error) this.errorInfo = snapshot.error;

    // 阅读包清单中的主题令牌只作用于本页签自己的纸面。
    if (this.pipeline && this.pipeline.pkg) {
      const theme = this.pipeline.pkg.manifest.theme || {};
      for (const [key, value] of Object.entries(theme)) {
        this.paneEl.style.setProperty(`--theme-${key.replace(/[A-Z]/g, (m) => `-${m.toLowerCase()}`)}`, value);
      }
      this.paneEl.dataset.packageBytes = String(this.pipeline.pkg.byteLength);
    }

    if (this.statusEl) {
      let text = PHASE_TEXT[snapshot.phase] || snapshot.phase;
      if (snapshot.phase === 'awaiting-prefix') {
        text = `等待前缀 ${snapshot.prefixBytes}/3 字节 · 纸面空白，不猜测`;
      } else if (snapshot.phase === 'loading-package') {
        text = `第三字节确认 ${snapshot.kind} · 仅加载 ${snapshot.kind} 格式阅读包`;
      } else if (snapshot.phase === 'decoding') {
        text = `分块解码中 · 已上纸 ${snapshot.lineCount} 行 · 正文 ${snapshot.bodyBytes} B`;
      } else if (snapshot.phase === 'done') {
        text = `完成 · ${snapshot.lineCount} 行 · 正文 ${snapshot.bodyBytes} B`;
        this.finishedAt = performance.now();
      } else if (snapshot.phase === 'error' && snapshot.error) {
        text = `已拦截：${snapshot.error.message}`;
      }
      this.statusEl.textContent = text;
    }

    if (this.tabButton) {
      this.tabButton.dataset.phase = snapshot.phase;
      if (snapshot.kind) this.tabButton.dataset.kind = snapshot.kind;
      const stateEl = this.tabButton.querySelector('[data-role="tab-state"]');
      if (stateEl) {
        if (snapshot.phase === 'awaiting-prefix') stateEl.textContent = `${snapshot.prefixBytes}/3`;
        else if (snapshot.phase === 'loading-package') stateEl.textContent = snapshot.kind + '包';
        else if (snapshot.phase === 'decoding') stateEl.textContent = `${snapshot.lineCount}行`;
        else if (snapshot.phase === 'done') stateEl.textContent = '完成';
        else if (snapshot.phase === 'error') stateEl.textContent = '拦截';
      }
      const kindEl = this.tabButton.querySelector('[data-role="tab-kind"]');
      if (kindEl) kindEl.textContent = snapshot.kind || '?';
    }

    this.emit({
      type: 'phase',
      tabId: this.id,
      docId: this.docId,
      phase: snapshot.phase,
      kind: snapshot.kind,
      prefixBytes: snapshot.prefixBytes,
      lineCount: snapshot.lineCount,
      at: Date.now(),
    });
  }

  _handleLine(line) {
    if (this.destroyed) return;
    if (this.firstLineAt == null) this.firstLineAt = performance.now();

    const row = document.createElement('div');
    row.className = 'paper-line';
    row.dataset.lineIndex = String(line.index);
    row.dataset.docId = this.docId;
    row.dataset.kind = line.kind;
    row.textContent = line.text; // textContent：合成文本也绝不作为 HTML 注入

    this.paperEl.appendChild(row);
    this.paperEl.dataset.lineCount = String(this.pipeline.lines.length);

    this.emit({
      type: 'line',
      tabId: this.id,
      docId: this.docId,
      kind: line.kind,
      index: line.index,
      text: line.text,
      at: Date.now(),
    });
  }

  destroy() {
    this.destroyed = true;
    try {
      this.abortController.abort();
    } catch {
      /* noop */
    }
    if (this.pipeline) this.pipeline.close();
  }

  snapshot() {
    const p = this.pipeline;
    return {
      id: this.id,
      title: this.title,
      docId: this.docId,
      active: this.paneEl && !this.paneEl.hidden,
      phase: p ? p.phase : 'init',
      kind: p ? p.kind : null,
      prefixBytes: p ? p.prefixBytes : 0,
      lines: p ? p.lines.slice() : [],
      lineCount: p ? p.lines.length : 0,
      bodyBytes: p ? p.bodyBytes : 0,
      error: this.errorInfo,
      firstLineMs: this.firstLineAt != null && this.startedAt != null ? Math.round(this.firstLineAt - this.startedAt) : null,
      finishedMs: this.finishedAt != null && this.startedAt != null ? Math.round(this.finishedAt - this.startedAt) : null,
      paperText: this.paperEl ? Array.from(this.paperEl.querySelectorAll('.paper-line')).map((n) => n.textContent).join('\n') : '',
      hidden: this.paneEl ? this.paneEl.hidden : true,
    };
  }
}
