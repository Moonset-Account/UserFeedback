/**
 * 每个文档（窗口）一个 ThemeSheetPool：
 * 启动时为红 / 蓝 / 绿各构造一张“整份展签样式表”，之后整个访问周期内
 * 所有展签、所有换位、所有换色都只复用 / 重新指向这 3 个对象，
 * 不再构造任何新的 CSSStyleSheet。
 *
 * 两个文档各建各的 3 张 → 合计恰好 6 张，等于题面预算上限。
 * 绝不把 A 文档 realm 构造的表塞进 B 文档的 shadowRoot，避免跨文档串色
 * 与跨 realm adoptedStyleSheets 风险。
 */

import { THEME_IDS, buildLabelSheetCSS } from './themes.js';
import { SheetBudget, SHEETS_PER_DOCUMENT } from './budget.js';

export class ThemeSheetPool {
  /**
   * @param {object} opts
   * @param {string} opts.scope 文档标识 'main' | 'cast'
   * @param {SheetBudget} [opts.budget]
   */
  constructor({ scope, budget } = {}) {
    this.scope = scope;
    this.budget = budget ?? new SheetBudget(scope);
    /** @type {Map<string, CSSStyleSheet>} */
    this.sheets = new Map();
    this.built = false;
  }

  /** 初次挂载阶段构造全部主题表（计入预算）。 */
  build() {
    if (this.built) return this;
    for (const themeId of THEME_IDS) {
      // 全应用唯一的 CSSStyleSheet 构造点。
      const sheet = new CSSStyleSheet();
      sheet.replaceSync(buildLabelSheetCSS(themeId));
      // 便于调试与审计的自有标记（不影响样式）。
      sheet.__exhibitTheme = themeId;
      sheet.__exhibitScope = this.scope;
      this.sheets.set(themeId, sheet);
      this.budget.record(`theme-sheet:${themeId}`);
    }
    this.built = true;
    if (this.budget.count !== SHEETS_PER_DOCUMENT) {
      throw new Error(`[${this.scope}] 主题表数量异常: ${this.budget.count}`);
    }
    return this;
  }

  get(themeId) {
    const sheet = this.sheets.get(themeId);
    if (!sheet) throw new Error(`[${this.scope}] 缺少主题样式表: ${themeId}`);
    return sheet;
  }

  /** 把某张展签的 Shadow Root 指向本文档当前主题表（只改引用，零构造）。 */
  adoptFor(labelEl, themeId) {
    const root = labelEl?.shadowRoot;
    if (!root) throw new Error('展签缺少 shadowRoot');
    root.adoptedStyleSheets = [this.get(themeId)];
  }

  snapshot() {
    return {
      scope: this.scope,
      built: this.built,
      themes: [...this.sheets.keys()],
      budget: this.budget.snapshot(),
    };
  }
}
