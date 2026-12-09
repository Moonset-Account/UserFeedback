/**
 * 样式表构造预算记账（每个文档 / 窗口一个实例）。
 *
 * 题面硬约束：一次访问里，主窗 + 投屏窗两个文档合计最多构造 6 个
 * CSSStyleSheet 对象，初次挂载同样计入。
 *
 * 本应用所有 `new CSSStyleSheet()` 都集中在 ThemeSheetPool 中，
 * 并经过这里记账；CDP 端到端测试还会在页面脚本执行前包裹全局
 * CSSStyleSheet 构造器做独立计数，两者必须一致。
 */

export const BUDGET_LIMIT_TOTAL = 6;
export const SHEETS_PER_DOCUMENT = 3; // 红 / 蓝 / 绿 各一张整份主题表

export class SheetBudget {
  constructor(scope) {
    this.scope = scope; // 'main' | 'cast' | string
    this.count = 0;
    /** @type {Array<{seq:number, kind:string, scope:string, at:number}>} */
    this.records = [];
  }

  record(kind) {
    this.count += 1;
    this.records.push({ seq: this.count, kind, scope: this.scope, at: Date.now() });
    return this.count;
  }

  snapshot() {
    return { scope: this.scope, count: this.count, records: this.records.map((r) => ({ ...r })) };
  }
}
