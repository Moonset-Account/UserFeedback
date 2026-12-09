/**
 * 主窗（文档 A）控制器。
 *
 * 职责：
 * 1. 初次挂载 24..37 张 <exhibit-label>（Shadow Root + 合成文字），
 *    并构造本文档的红/蓝/绿 3 张主题样式表（全访问两窗合计 ≤ 6）；
 * 2. 作为权威协调器：打开 / 发现投屏窗（文档 B），执行真实的跨文档节点移动，
 *    移动后把展签 shadowRoot 的 adoptedStyleSheets 重新指向目标文档当前主题表；
 * 3. 处理红/蓝/绿换色与“主题联动”，通过 BroadcastChannel 与投屏窗同步意图；
 * 4. 暴露 window.__EXHIBIT__ 测试 / 核验 API 与 audit() 双窗不变量自检。
 */

import './components/exhibit-label.js';
import { createLabelCatalog, parseCountFromLocation } from './shared/labels.js';
import { ThemeSheetPool } from './shared/sheet-pool.js';
import { SheetBudget } from './shared/budget.js';
import {
  createRoomModel,
  moveLabel as modelMoveLabel,
  setRoomTheme,
  setDocumentTheme,
  setLinked as modelSetLinked,
  generateInterleavingSteps,
  applySteps,
} from './shared/room-model.js';
import { RoomSync, BudgetReporter } from './shared/room-bus.js';
import { auditRoom } from './shared/audit.js';
import { THEMES, THEME_IDS } from './shared/themes.js';
import {
  MAIN_WINDOW_NAME,
  CAST_WINDOW_NAME,
  CAST_PAGE_TOKEN,
  peekNamedWindow,
  isAppWindow,
  waitForAppOnWindow,
} from './shared/windows.js';

const params = new URLSearchParams(window.location.search);
const COUNT = parseCountFromLocation(window.location.search);
const INITIAL_THEME = THEME_IDS.includes(params.get('theme')) ? params.get('theme') : 'red';
const CAST_FEATURES = 'width=1360,height=880,menubar=no,toolbar=no,location=no,status=no';

window.name = MAIN_WINDOW_NAME;

class MainApp {
  constructor() {
    this.role = 'main';
    this.ready = false;
    this.doc = document;
    this.count = COUNT;
    this.catalog = createLabelCatalog(COUNT);

    // —— 样式表预算：本文档恰好 3 张（红/蓝/绿）——
    this.budget = new SheetBudget('main');
    this.pool = new ThemeSheetPool({ scope: 'main', budget: this.budget }).build();

    // —— 权威纯模型（测试以它为期望 oracle）——
    this.model = createRoomModel({ count: COUNT, theme: INITIAL_THEME, linked: true });
    this.theme = INITIAL_THEME;
    this.linkEnabled = true;

    /** @type {Map<string, {el:HTMLElement, model:object}>} */
    this.labels = new Map();
    this.opLog = [];

    this.castWin = null;
    this.castApp = null;
    this._openedCastWin = null;

    this.sync = new RoomSync('main', {
      onRemoteTheme: (msg) => this._onRemoteTheme(msg),
      onRemoteLink: (msg) => this._onRemoteLink(msg),
    });
    this.reporter = new BudgetReporter('main');
    this.reporter.onReport = () => this._refreshHud();
    this.reporter.onRequest = () => this.reporter.report(this.budget.snapshot());

    this._buildLabels();
    this._wireUi();

    this.doc.documentElement.dataset.roomTheme = this.theme;
    this._syncThemeButtons();
    this._syncLinkCheckbox();
    this._refreshHud();
    this._setStatus(`主窗已挂载 ${this.catalog.length} 张展签（主题：${THEMES[this.theme].label}色）。点击“打开投屏窗”开始双窗换位。`);

    this.reporter.report(this.budget.snapshot());

    this.ready = true;
    // 供 CDP / 浏览器测试页 / 控制台访问。
    window.__EXHIBIT__ = this;
  }

  // ---------------------------------------------------------------- 挂载

  _buildLabels() {
    const grid = this.doc.getElementById('label-grid');
    if (!grid) throw new Error('缺少 #label-grid 容器');
    const sheet = this.pool.get(this.theme);
    for (const model of this.catalog) {
      const el = this.doc.createElement('exhibit-label');
      el.setModel(model);
      el.setLocation('main');
      el.adoptThemeSheet(sheet); // 初始即引用主窗当前主题表（零额外构造）
      grid.appendChild(el);
      this.labels.set(model.id, { el, model });
    }
  }

  // ---------------------------------------------------------------- UI

  _wireUi() {
    this.doc.querySelectorAll('.theme-btn[data-theme]').forEach((btn) => {
      btn.addEventListener('click', () => this.setTheme(btn.dataset.theme));
    });

    const link = this.doc.getElementById('link-toggle');
    if (link) {
      link.addEventListener('change', () => this.setLinked(link.checked));
    }

    const openCast = this.doc.getElementById('open-cast');
    openCast?.addEventListener('click', () => {
      this.openCastWindow().catch((err) => this._toast(err.message, true));
    });

    this.doc.getElementById('move-all-cast')?.addEventListener('click', () => {
      this.moveAll('cast').catch((err) => this._toast(err.message, true));
    });
    this.doc.getElementById('move-all-main')?.addEventListener('click', () => {
      this.moveAll('main').catch((err) => this._toast(err.message, true));
    });
    this.doc.getElementById('run-audit')?.addEventListener('click', async () => {
      try {
        if (!this.castApp) {
          await this.openCastWindow().catch(() => {});
        }
        const result = this.audit();
        this._renderAudit(result);
      } catch (err) {
        this._toast(err.message, true);
      }
    });
    this.doc.getElementById('demo-interleave')?.addEventListener('click', () => {
      this.runDemo().catch((err) => this._toast(err.message, true));
    });

    const countSelect = this.doc.getElementById('count-select');
    if (countSelect) {
      countSelect.value = String(COUNT);
      countSelect.addEventListener('change', () => {
        // 切换数量 = 一次全新访问（新文档 / 新预算计数），用查询参数重新加载。
        window.location.href = `./index.html?count=${countSelect.value}`;
      });
    }

    // Shadow 内按钮的 composed 事件冒泡到主窗网格。
    const grid = this.doc.getElementById('label-grid');
    grid?.addEventListener('exhibit:move-request', (event) => {
      const detail = event.detail;
      if (!detail?.id) return;
      const target = detail.from === 'main' ? 'cast' : 'main';
      this.moveLabel(detail.id, target).catch((err) => {
        console.error('[main] move failed', err);
        this._toast(`换位失败：${err.message}`, true);
      });
    });
  }

  // ------------------------------------------------------------ 投屏窗

  /**
   * 取得 / 打开投屏文档。优先复用已存在的同名窗口（含测试预先创建的目标），
   * 避免对已加载的 cast.html 造成重复导航与预算重置。
   */
  async openCastWindow() {
    if (this.castWin && !this.castWin.closed && this.castApp?.ready) {
      try { this.castWin.focus(); } catch { /* ignore */ }
      return this.castApp;
    }

    if (this._openedCastWin && !this._openedCastWin.closed) {
      this.castWin = this._openedCastWin;
      this.castApp = await waitForAppOnWindow(this.castWin, 'cast', { timeout: 15000 });
      this._onCastAttached();
      return this.castApp;
    }

    const existing = peekNamedWindow(CAST_WINDOW_NAME);
    if (isAppWindow(existing, CAST_PAGE_TOKEN)) {
      this.castWin = existing;
      this.castApp = await waitForAppOnWindow(existing, 'cast', { timeout: 15000 });
      this._onCastAttached();
      return this.castApp;
    }

    const w = window.open('./cast.html', CAST_WINDOW_NAME, CAST_FEATURES);
    if (!w) throw new Error('投屏窗被浏览器拦截，请允许本页弹出窗口后重试');
    this._openedCastWin = w;
    this.castWin = w;
    this.castApp = await waitForAppOnWindow(w, 'cast', { timeout: 20000 });
    this._onCastAttached();
    return this.castApp;
  }

  /** 测试 / CDP 引导用：按稳定名字附加已存在的投屏目标，不触发导航。 */
  async attachCast() {
    return this.openCastWindow();
  }

  _onCastAttached() {
    this.reporter.requestAll();
    this._refreshHud();
    this._setStatus('已连接投屏窗（同源第二份文档）。展签可在两份文档间移动。');
  }

  // ------------------------------------------------------------ 换位

  /**
   * 把 id 展签的真实节点移动到 target 文档。
   * 同一个元素实例（含 Shadow Root 与全部文字）随 appendChild 跨文档迁移；
   * 随后只把 adoptedStyleSheets 重新指向目标文档当前主题表。
   */
  async moveLabel(id, target) {
    const record = this.labels.get(id);
    if (!record) throw new Error(`未知展签 id: ${id}`);
    if (target !== 'main' && target !== 'cast') throw new Error(`未知目标文档: ${target}`);

    const from = record.el.location;
    if (from === target) {
      return { ok: true, moved: false, id, from, to: target };
    }

    if (target === 'cast') {
      await this.openCastWindow();
    }

    const destWin = target === 'cast' ? this.castWin : window;
    const destApp = target === 'cast' ? this.castApp : this;
    if (!destApp?.ready) throw new Error('目标文档应用尚未就绪');
    const destDoc = destWin.document;
    const container = destDoc.getElementById(target === 'cast' ? 'cast-stage' : 'label-grid');
    if (!container) throw new Error(`目标文档缺少容器 #${target === 'cast' ? 'cast-stage' : 'label-grid'}`);

    // 真实跨文档移动：appendChild 会把节点 adopt 进目标 document，Shadow Root 保留。
    container.appendChild(record.el);

    record.el.setLocation(target);
    // 关键修复点：换用“目标文档、目标当轮主题”的共享表，不新建样式表对象。
    record.el.adoptThemeSheet(destApp.pool.get(destApp.theme));

    const modelResult = modelMoveLabel(this.model, id, target);
    this.opLog.push({
      seq: this.model.opSeq,
      id,
      from,
      to: target,
      themeAtDestination: destApp.theme,
      moved: modelResult.moved,
      at: Date.now(),
    });

    this._refreshHud();
    this._updatePeerEmptyState();
    this._setStatus(`展签 ${id}：${from === 'main' ? '主窗' : '投屏窗'} → ${target === 'cast' ? '投屏窗' : '主窗'}；当轮字色主题=${THEMES[destApp.theme].label}色。`);
    return { ok: true, moved: true, id, from, to: target, theme: destApp.theme, seq: this.model.opSeq };
  }

  async moveIds(ids, target) {
    const results = [];
    for (const id of ids) results.push(await this.moveLabel(id, target));
    return results;
  }

  async moveAll(target) {
    const ids = [...this.labels.values()]
      .filter(({ el }) => el.location !== target)
      .map(({ model }) => model.id);
    return this.moveIds(ids, target);
  }

  // ------------------------------------------------------------ 换色

  /**
   * 切换主题。
   * @param {string} theme red|blue|green
   * @param {{broadcast?:boolean}} [opts] broadcast=false 时仅本窗换色（用于隔离核验）
   */
  setTheme(theme, { broadcast = true } = {}) {
    if (!THEME_IDS.includes(theme)) throw new Error(`未知主题: ${theme}`);
    const linked = this.linkEnabled && broadcast;

    if (linked) {
      setRoomTheme(this.model, theme, { source: 'main', linked: true });
    } else {
      setDocumentTheme(this.model, 'main', theme);
    }

    this._applyThemeInDocument(this.doc, this.pool, theme);
    this.theme = theme;
    this.doc.documentElement.dataset.roomTheme = theme;
    this._syncThemeButtons();

    if (broadcast) {
      this.sync.sendTheme(theme, this.linkEnabled);
    }
    this._refreshHud();
    this._setStatus(`主窗切换为${THEMES[theme].label}色主题${this.linkEnabled ? '（联动投屏窗）' : '（仅本窗，联动已关）'}。`);
    return { ok: true, theme, linked: this.linkEnabled, modelThemes: { ...this.model.themes } };
  }

  setLinked(linked) {
    this.linkEnabled = Boolean(linked);
    modelSetLinked(this.model, this.linkEnabled);
    this.sync.linked = this.linkEnabled;
    this._syncLinkCheckbox();
    // 联动重新打开时，以主窗当前主题收敛投屏窗。
    this.sync.sendLink(this.linkEnabled, this.theme);
    if (this.linkEnabled && this.castApp?.ready) {
      this.castApp.applyRemoteRoomTheme(this.theme, { fromMain: true });
    }
    this._refreshHud();
    this._setStatus(`主题联动已${this.linkEnabled ? '开启：两窗同色' : '关闭：两窗可各自换色，互不串色'}。`);
    return { ok: true, linked: this.linkEnabled };
  }

  _onRemoteTheme(msg) {
    if (msg.linked) {
      // 对端在联动状态下发起房间换色：主窗同步权威模型并更换本窗颜色。
      setRoomTheme(this.model, msg.theme, { source: msg.source ?? 'cast', linked: true });
      this.theme = msg.theme;
      this._applyThemeInDocument(this.doc, this.pool, msg.theme);
      this.doc.documentElement.dataset.roomTheme = msg.theme;
      this._syncThemeButtons();
      this._refreshHud();
      this._setStatus(`收到投屏窗联动换色：${THEMES[msg.theme].label}色，主窗已同步。`);
    } else {
      // 对端关闭联动后的本地换色：仅更新 oracle 中投屏窗的当轮主题。
      setDocumentTheme(this.model, 'cast', msg.theme);
      this._refreshHud();
      this._setStatus(`投屏窗本地切换为${THEMES[msg.theme].label}色（联动关闭，主窗颜色不变）。`);
    }
  }

  _onRemoteLink(msg) {
    this.linkEnabled = Boolean(msg.linked);
    modelSetLinked(this.model, this.linkEnabled);
    this.sync.linked = this.linkEnabled;
    this._syncLinkCheckbox();
    if (this.linkEnabled && msg.theme) {
      this.theme = msg.theme;
      setRoomTheme(this.model, msg.theme, { source: msg.source, linked: true });
      this._applyThemeInDocument(this.doc, this.pool, msg.theme);
      this.doc.documentElement.dataset.roomTheme = msg.theme;
      this._syncThemeButtons();
    }
    this._refreshHud();
  }

  _applyThemeInDocument(doc, pool, theme) {
    for (const el of doc.querySelectorAll('exhibit-label')) {
      el.adoptThemeSheet(pool.get(theme));
    }
  }

  // ------------------------------------------------------------ 演示 / 自检

  async runDemo({ steps = 24, seed = 7, delayMs = 140 } = {}) {
    const plan = generateInterleavingSteps({ count: this.catalog.length, steps, seed });
    this._setStatus(`自动交错演示开始：${plan.length} 步（换位 + 换色 + 联动）…`);
    for (const step of plan) {
      if (step.type === 'move') {
        await this.moveLabel(step.id, step.to);
      } else if (step.type === 'theme') {
        // 演示统一走主窗房间换色，保证观众可观察两窗同步。
        this.setTheme(step.theme);
      } else {
        this.setLinked(step.linked);
      }
      if (delayMs) await new Promise((r) => setTimeout(r, delayMs));
    }
    const result = this.audit();
    this._renderAudit(result);
    this._setStatus(`演示完成：自检 ${result.ok ? '全部通过 ✅' : '存在不一致 ❌'}（操作序号 ${this.model.opSeq}）。`);
    return result;
  }

  audit() {
    return auditRoom(this);
  }

  _renderAudit(result) {
    const badge = this.doc.getElementById('audit-badge');
    const pre = this.doc.getElementById('audit-output');
    if (badge) {
      badge.textContent = result.ok ? 'PASS · 全部不变量成立' : 'FAIL · 见明细';
      badge.className = `audit-badge ${result.ok ? 'pass' : 'fail'}`;
    }
    if (pre) {
      const summary = {
        ok: result.ok,
        catalogCount: result.catalogCount,
        counts: result.counts,
        budget: result.budget,
        model: result.model,
        missing: result.missing,
        duplicates: result.duplicates,
        textMismatches: result.textMismatches,
        colorMismatches: result.colorMismatches,
        adoptionMismatches: result.adoptionMismatches,
        crossDocSharing: result.crossDocSharing,
      };
      pre.textContent = JSON.stringify(summary, null, 2);
    }
  }

  // ------------------------------------------------------------ HUD

  _syncThemeButtons() {
    this.doc.querySelectorAll('.theme-btn[data-theme]').forEach((btn) => {
      btn.setAttribute('aria-pressed', String(btn.dataset.theme === this.theme));
    });
    const themeEl = this.doc.getElementById('hud-theme');
    if (themeEl) themeEl.textContent = `当前主题：${THEMES[this.theme].label}（${this.theme}）`;
  }

  _syncLinkCheckbox() {
    const link = this.doc.getElementById('link-toggle');
    if (link && link.checked !== this.linkEnabled) link.checked = this.linkEnabled;
  }

  _residentCounts() {
    let main = 0;
    let cast = 0;
    for (const { el } of this.labels.values()) {
      if (el.location === 'cast') cast += 1;
      else main += 1;
    }
    return { main, cast };
  }

  _refreshHud() {
    const { main, cast } = this._residentCounts();
    const setText = (id, text) => {
      const node = this.doc.getElementById(id);
      if (node) node.textContent = text;
    };
    setText('hud-main-sheets', String(this.budget.count));
    const castCount = this.castApp?.budget?.count ?? this.reporter.reports.get('cast')?.count ?? null;
    setText('hud-cast-sheets', castCount === null ? '未连接' : String(castCount));
    const total = this.budget.count + (castCount ?? 0);
    setText('hud-total-sheets', castCount === null ? `${this.budget.count} + ?` : `${total} / 6`);
    const totalNode = this.doc.getElementById('hud-total-sheets');
    if (totalNode) totalNode.classList.toggle('bad', total > 6);
    setText('hud-budget-state', total <= 6 ? '预算内：每张主题表被所有展签共享' : '超出 6 张上限！');
    setText('hud-residents', `${main} / ${cast}`);
    const pill = this.doc.getElementById('main-resident-pill');
    if (pill) pill.textContent = `主窗 ${main} 张 · 投屏 ${cast} 张`;
  }

  _updatePeerEmptyState() {
    if (this.castApp?._updateEmptyState) this.castApp._updateEmptyState();
  }

  _setStatus(message) {
    const node = this.doc.getElementById('status-msg');
    if (node) node.textContent = message;
  }

  _toast(message, isError = false) {
    const toast = this.doc.getElementById('toast');
    if (!toast) return;
    toast.textContent = message;
    toast.className = `toast show${isError ? ' error' : ''}`;
    clearTimeout(this._toastTimer);
    this._toastTimer = setTimeout(() => {
      toast.className = 'toast';
    }, 3200);
  }

  // ------------------------------------------------------------ 测试 API

  /** 结构化状态快照（CDP 测试直接 returnByValue 读取）。 */
  getState() {
    return {
      role: this.role,
      ready: this.ready,
      count: this.count,
      theme: this.theme,
      linkEnabled: this.linkEnabled,
      castAttached: Boolean(this.castApp?.ready),
      residents: this._residentCounts(),
      budget: { main: this.budget.snapshot(), cast: this.castApp?.budget?.snapshot() ?? null },
      model: JSON.parse(JSON.stringify({
        ...this.model,
        locations: Object.fromEntries(this.model.locations),
      })),
      opLogLength: this.opLog.length,
    };
  }

  getCatalog() {
    return this.catalog;
  }
}

// 启动（模块脚本默认 defer，DOM 已就绪）。
const app = new MainApp();
export default app;
