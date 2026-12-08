/**
 * measurer.js —— 基于真实浏览器排版的块高度测量。
 *
 * 预算控制（每次 measure 调用）：
 *   写阶段：一次性创建/更新全部块的 DOM（仅写入，不读取）；
 *   读阶段：一次遍历读取全部 getBoundingClientRect().height（仅读取）。
 * 浏览器对“失效后首次布局读取”只计算一次布局，后续读取命中缓存，
 * 因此每次版宽测量 = 1 次浏览器布局（由 LayoutCounter 确定性计数）。
 *
 * 缩窄版心：只改测量宿主宽度（一次写入），再批量读，重新分页在纯 JS 中完成。
 */
import { LayoutCounter } from './layout-counter.js';

export class PatternMeasurer {
  /**
   * @param {HTMLElement} host 离屏测量宿主（position:fixed; visibility:hidden）
   * @param {LayoutCounter} [counter]
   */
  constructor(host, counter = new LayoutCounter('measure')) {
    this.host = host;
    this.counter = counter;
    this.nodes = new Map(); // blockId -> 元素
  }

  /** 首次挂载：离屏宿主中一次性创建全部块元素（只写不读）。 */
  mount(blocks, width) {
    this.host.innerHTML = '';
    this.nodes.clear();
    this.host.style.width = `${width}px`;
    const frag = document.createDocumentFragment();
    blocks.forEach((b) => {
      const el = document.createElement(b.type === 'heading' ? 'h3' : 'p');
      el.className = `measure-block measure-${b.type}`;
      el.dataset.blockId = b.id;
      el.textContent = b.text;
      this.nodes.set(b.id, el);
      frag.appendChild(el);
    });
    this.host.appendChild(frag);
    // 统一标记一次失效：批量创建 + 宽度设置都属于本写阶段。
    this.counter.invalidate('mount-all-blocks');
  }

  /** 切换版宽：仅一次宽度写入。 */
  setWidth(width) {
    this.host.style.width = `${width}px`;
    this.counter.invalidate('set-width');
  }

  /**
   * 批量测量：一次遍历读取全部块高度。
   * 首次读取触发唯一一次浏览器布局，之后全部命中布局缓存。
   * 返回 blockId -> 实际排版高度（小数保留，来自 getBoundingClientRect）。
   */
  measure() {
    const heights = new Map();
    let first = true;
    this.nodes.forEach((el, id) => {
      const rect = el.getBoundingClientRect();
      if (first) {
        this.counter.read('first-height-read');
        first = false;
      }
      heights.set(id, rect.height);
    });
    return heights;
  }

  /** 便捷方法：把测得高度写回块对象（纯数据写入，不读 DOM）。 */
  applyHeights(blocks, heights) {
    blocks.forEach((b) => {
      const h = heights.get(b.id);
      if (typeof h !== 'number' || !(h > 0)) throw new Error(`块 ${b.id} 未取得有效高度: ${h}`);
      b.height = h;
    });
  }

  destroy() {
    this.host.innerHTML = '';
    this.nodes.clear();
  }
}
