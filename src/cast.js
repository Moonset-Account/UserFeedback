/**
 * 投屏窗（文档 B）控制器。
 *
 * - 自身不创建展签：展签节点由主窗协调器跨文档移动进来（同一个 Shadow Root 实例）。
 * - 启动时构造本文档的红/蓝/绿 3 张主题表（两窗合计 6 张上限）。
 * - 换色 / 联动通过 RoomSync 与主窗同步；对移入的展签只做 adoptedStyleSheets
 *   重新指向，不构造样式表。
 * - Shadow 内“收回主窗”按钮的事件在此委托，再经同源窗口句柄交给主窗协调器。
 */

import './components/exhibit-label.js';
import { parseCountFromLocation } from './shared/labels.js';
import { ThemeSheetPool } from './shared/sheet-pool.js';
import { SheetBudget } from './shared/budget.js';
import { RoomSync, BudgetReporter } from './shared/room-bus.js';
import { THEMES, THEME_IDS } from './shared/themes.js';
import {
  MAIN_WINDOW_NAME,
  MAIN_PAGE_TOKEN,
  findPeerApp,
} from './shared/windows.js';

const params = new URLSearchParams(window.location.search);
const COUNT = parseCountFromLocation(window.location.search);
const INITIAL_THEME = THEME_IDS.includes(params.get('theme')) ? params.get('theme') : 'red';

// 投屏文档稳定名字：主窗可用 window.open('', 'exhibit-cast') 取回句柄而不导航。
window.name = 'exhibit-cast';

class CastApp {
  constructor() {
    this.role = 'cast';
    this.ready = false;
    this.doc = document;
    this.count = COUNT;
    this.theme = INITIAL_THEME;
    this.linkEnabled = true;

    this.budget = new SheetBudget('cast');
    this.pool = new ThemeSheetPool({ scope: 'cast', budget: this.budget }).build();

    this.sync = new RoomSync('cast', {
      onRemoteTheme: (msg) => this._onRemoteTheme(msg),
      onRemoteLink: (msg) => this._onRemoteLink(msg),
    });
    this.reporter = new BudgetReporter('cast');
    this.reporter.onReport = () => this._refreshHud();
    this.reporter.onRequest = () => this.reporter.report(this.budget.snapshot());

    this._wireUi();
    this._observeStage();

    this.doc.documentElement.dataset.roomTheme = this.theme;
    this._applyThemeInDocument(this.theme);
    this._syncThemeButtons();
    this._syncLinkCheckbox();
    this._updateEmptyState();
    this._refreshHud();
    this._setStatus('投屏窗已就绪：等待主窗把展签移动到本文档。');

    this.reporter.report(this.budget.snapshot());

    this.ready = true;
    window.__EXHIBIT__ = this;
  }

  // ---------------------------------------------------------------- UI

  _wireUi() {
    this.doc.querySelectorAll('.theme-btn[data-theme]').forEach((btn) => {
      btn.addEventListener('click', () => this.setTheme(btn.dataset.theme));
    });

    const link = this.doc.getElementById('link-toggle');
    link?.addEventListener('change', () => this.setLinked(link.checked));

    this.doc.getElementById('cast-return-all')?.addEventListener('click', () => {
      const peer = this._mainApp();
      if (!peer) {
        this._toast('未找到主窗：请从主窗“打开投屏窗”进入，或先打开 index.html。', true);
        return;
      }
      peer.moveAll('main').catch((err) => this._toast(`收回失败：${err.message}`, true));
    });

    // 展签 Shadow 内按钮事件冒泡到投屏舞台；请求主窗协调器执行跨文档移回。
    const stage = this.doc.getElementById('cast-stage');
    stage?.addEventListener('exhibit:move-request', (event) => {
      const detail = event.detail;
      if (!detail?.id) return;
      const peer = this._mainApp();
      if (!peer) {
        this._toast('未找到主窗协调器，无法收回展签。', true);
        return;
      }
      peer.moveLabel(detail.id, 'main').catch((err) => {
        console.error('[cast] move back failed', err);
        this._toast(`收回失败：${err.message}`, true);
      });
    });

    this.doc.getElementById('cast-audit')?.addEventListener('click', async () => {
      const peer = this._mainApp();
      const pre = this.doc.getElementById('cast-audit-output');
      const badge = this.doc.getElementById('cast-audit-badge');
      if (!peer) {
        if (badge) { badge.textContent = '无主窗'; badge.className = 'audit-badge fail'; }
        if (pre) pre.textContent = '未找到主窗 __EXHIBIT__，无法运行双窗自检。';
        return;
      }
      try {
        const result = await peer.audit();
        if (badge) {
          badge.textContent = result.ok ? 'PASS · 双窗不变量成立' : 'FAIL · 见明细';
          badge.className = `audit-badge ${result.ok ? 'pass' : 'fail'}`;
        }
        if (pre) {
          pre.textContent = JSON.stringify({
            ok: result.ok,
            counts: result.counts,
            budget: result.budget,
            colorMismatches: result.colorMismatches,
            adoptionMismatches: result.adoptionMismatches,
            missing: result.missing,
            duplicates: result.duplicates,
            textMismatches: result.textMismatches,
          }, null, 2);
        }
      } catch (err) {
        if (pre) pre.textContent = `自检异常: ${err.message}`;
      }
    });
  }

  _observeStage() {
    const stage = this.doc.getElementById('cast-stage');
    if (!stage) return;
    const observer = new MutationObserver(() => {
      this._updateEmptyState();
      this._refreshHud();
    });
    observer.observe(stage, { childList: true });
    this._stageObserver = observer;
  }

  _mainApp() {
    return findPeerApp({ name: MAIN_WINDOW_NAME, pageToken: MAIN_PAGE_TOKEN, role: 'main' })?.app ?? null;
  }

  // ------------------------------------------------------------ 换色

  /** 本窗主动换色（按钮 / 测试 API）。 */
  setTheme(theme, { broadcast = true } = {}) {
    if (!THEME_IDS.includes(theme)) throw new Error(`未知主题: ${theme}`);
    this.applyLocalTheme(theme);
    if (broadcast) this.sync.sendTheme(theme, this.linkEnabled);
    this._setStatus(`投屏窗切换为${THEMES[theme].label}色主题${this.linkEnabled ? '（联动主窗）' : '（仅本窗）'}。`);
    return { ok: true, role: 'cast', theme, linkEnabled: this.linkEnabled };
  }

  /** 仅更新本窗所有展签的主题表引用（不广播）。 */
  applyLocalTheme(theme) {
    this.theme = theme;
    this.doc.documentElement.dataset.roomTheme = theme;
    this._applyThemeInDocument(theme);
    this._syncThemeButtons();
    this._refreshHud();
  }

  /** 主窗联动换色时由主窗直接调用（与广播互为冗余路径，幂等）。 */
  applyRemoteRoomTheme(theme) {
    this.applyLocalTheme(theme);
    this._setStatus(`收到主窗联动换色：${THEMES[theme].label}色。`);
  }

  setLinked(linked, { broadcast = true } = {}) {
    this.linkEnabled = Boolean(linked);
    this.sync.linked = this.linkEnabled;
    this._syncLinkCheckbox();
    if (broadcast) this.sync.sendLink(this.linkEnabled, this.theme);
    this._refreshHud();
    this._setStatus(`主题联动已${this.linkEnabled ? '开启：两窗同色' : '关闭：投屏窗可独立换色'}。`);
    return { ok: true, role: 'cast', linked: this.linkEnabled };
  }

  _onRemoteTheme(msg) {
    if (msg.linked) {
      this.applyRemoteRoomTheme(msg.theme);
    } else {
      this._setStatus(`主窗本地切换为${THEMES[msg.theme].label}色（联动关闭，投屏窗颜色不变）。`);
    }
  }

  _onRemoteLink(msg) {
    this.setLinked(msg.linked, { broadcast: false });
    if (msg.linked && msg.theme) this.applyRemoteRoomTheme(msg.theme);
  }

  _applyThemeInDocument(theme) {
    for (const el of this.doc.querySelectorAll('exhibit-label')) {
      el.adoptThemeSheet(this.pool.get(theme));
    }
  }

  // ------------------------------------------------------------ HUD / 空态

  _updateEmptyState() {
    const stage = this.doc.getElementById('cast-stage');
    const empty = this.doc.getElementById('cast-empty');
    const count = stage ? stage.children.length : 0;
    if (empty) empty.classList.toggle('show', count === 0);
    const pill = this.doc.getElementById('cast-resident-pill');
    if (pill) pill.textContent = `投屏中 ${count} 张`;
  }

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

  _refreshHud() {
    const setText = (id, text) => {
      const node = this.doc.getElementById(id);
      if (node) node.textContent = text;
    };
    setText('hud-cast-sheets', String(this.budget.count));
    const mainCount = window.opener?.closed === false ? window.opener.__EXHIBIT__?.budget?.count ?? null
      : this.reporter.reports.get('main')?.count ?? null;
    setText('hud-main-sheets', mainCount === null || mainCount === undefined ? '未连接' : String(mainCount));
    const total = this.budget.count + (mainCount ?? 0);
    setText('hud-total-sheets', mainCount === null || mainCount === undefined ? `${this.budget.count} + ?` : `${total} / 6`);
    const totalNode = this.doc.getElementById('hud-total-sheets');
    if (totalNode) totalNode.classList.toggle('bad', total > 6);
    setText('hud-budget-state', total <= 6 ? '预算内：3 张主题表被全部展签共享' : '超出 6 张上限！');
    this._updateEmptyState();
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
    this._toastTimer = setTimeout(() => { toast.className = 'toast'; }, 3200);
  }

  /** 测试 API：本文档展签 id 列表（按 DOM 顺序）。 */
  getResidentIds() {
    return [...this.doc.querySelectorAll('exhibit-label')].map((el) => el.getAttribute('data-label-id'));
  }

  getState() {
    return {
      role: this.role,
      ready: this.ready,
      count: this.count,
      theme: this.theme,
      linkEnabled: this.linkEnabled,
      residentIds: this.getResidentIds(),
      budget: this.budget.snapshot(),
    };
  }
}

const app = new CastApp();
export default app;
