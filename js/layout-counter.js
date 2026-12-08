/**
 * LayoutCounter —— 浏览器强制布局（reflow）次数的确定性计数仪。
 *
 * 语义：一次“浏览器布局”指一次强制布局计算——在存在待处理的样式/布局失效时
 * 执行布局读取（getBoundingClientRect / offsetHeight 等）。
 * - 写入阶段调用 invalidate()，标记布局脏；
 * - 读取阶段调用 read()，仅当布局为脏时计数 +1 并清脏；
 * 因此“先批量写、再批量读”无论读取多少个元素，都只计 1 次布局，
 * 与浏览器“失效后首次布局读取触发一次 reflow，之后读取命中缓存”的行为一致。
 *
 * 计数仅覆盖测量过程；分页是纯 JS 数值计算，预览渲染只做批量写入、不做读取，
 * 均不产生浏览器布局。
 */
export class LayoutCounter {
  constructor(label = 'layout') {
    this.label = label;
    this.count = 0;
    this.dirty = false;
    this.enabled = true;
    this.events = [];
  }

  invalidate(reason = '') {
    if (!this.enabled) return;
    this.dirty = true;
    this.events.push({ kind: 'write', reason });
  }

  read(reason = '') {
    if (!this.enabled) return;
    if (this.dirty) {
      this.count += 1;
      this.dirty = false;
      this.events.push({ kind: 'layout', seq: this.count, reason });
    }
  }

  reset() {
    this.count = 0;
    this.dirty = false;
    this.events.length = 0;
  }
}
