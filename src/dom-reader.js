// src/dom-reader.js
// 真实浏览器几何读取源：所有标题位置读取都经过台账计数，
// 计数口径与 src/core.js 的 FakeGeometrySource 完全一致。

/**
 * @typedef {Object} Ledger
 * @property {(id:string)=>void} recordHeading
 * @property {()=>void} recordContainer
 */

export class DomGeometrySource {
  /**
   * @param {HTMLElement} contentEl 内容容器 #doc-content（标题的定位坐标系）
   * @param {Ledger} ledger
   */
  constructor(contentEl, ledger) {
    this.contentEl = contentEl;
    this.ledger = ledger;
    this._originTop = 0;
    this._elCache = new Map();
  }

  _headingEl(id) {
    let el = this._elCache.get(id);
    if (!el || !el.isConnected) {
      el = this.contentEl.querySelector(`[data-heading-id="${id}"]`);
      if (!el) throw new Error(`找不到标题元素：${id}`);
      this._elCache.set(id, el);
    }
    return el;
  }

  /** 读取内容容器视口顶部，作为内容坐标系原点（每个测量批次一次）。 */
  measureOrigin() {
    this.ledger.recordContainer();
    this._originTop = this.contentEl.getBoundingClientRect().top;
  }

  /** 测量一个状态下全部标题：每个标题恰好一次 getBoundingClientRect。 */
  measureAll(_state, ids) {
    this.measureOrigin();
    const tops = new Map();
    for (const id of ids) {
      this.ledger.recordHeading(id);
      const rect = this._headingEl(id).getBoundingClientRect();
      tops.set(id, rect.top - this._originTop);
    }
    return tops;
  }

  /** 朴素路径：单独读取一个标题的内容坐标顶部（每次调用计一次标题读取）。 */
  readOne(_state, id) {
    this.ledger.recordHeading(id);
    const rect = this._headingEl(id).getBoundingClientRect();
    return rect.top - this._originTop;
  }
}

/**
 * 可选的原始 Rect 调用探针：包装 Element.prototype.getBoundingClientRect，
 * 统计核验期间浏览器实际发生的 rect 调用总数（比标题级台账更严格的旁证）。
 * 返回 stop() 恢复原型。
 */
export function installRectCallSpy() {
  const proto = Element.prototype;
  const original = proto.getBoundingClientRect;
  let calls = 0;
  const spy = function getBoundingClientRectSpy(...args) {
    calls += 1;
    return original.apply(this, args);
  };
  proto.getBoundingClientRect = spy;
  return {
    get calls() {
      return calls;
    },
    stop() {
      proto.getBoundingClientRect = original;
    },
  };
}
