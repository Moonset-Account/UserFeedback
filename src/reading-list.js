// reading-list.js
// 合成阅读器：滚动容器内放置固定数量、带稳定身份编号（data-pid）的段落。
// 阅读位置（锚点）是其中一个段落，跨轮次保持同一个 DOM 节点身份，
// 仅通过编号定位，不依赖滚动位置反推。

import { LayoutMeter } from './layout-meter.js';

const PARAGRAPH_TEXT =
  '这是一段用于本地验证的合成正文，内容完全由脚本生成，不包含任何外部数据。' +
  '段落高度由其内容与内边距共同决定，测试中通过显式高度进行确定性修正。';

export class ReadingList {
  /**
   * @param {HTMLElement} mount 挂载节点
   * @param {object} [opts]
   * @param {number} [opts.count=80] 段落总数
   * @param {number} [opts.anchorId=50] 锚点段落的身份编号（1 起）
   * @param {() => number} [opts.rng] 确定性随机数来源
   */
  constructor(mount, opts = {}) {
    this.mount = mount;
    this.count = opts.count ?? 80;
    this.anchorId = opts.anchorId ?? 50;
    this.rng = opts.rng ?? Math.random;
    this.meter = new LayoutMeter();
    this.roundNo = 0;
    this._build();
  }

  _build() {
    this.mount.replaceChildren();

    this.container = document.createElement('div');
    this.container.className = 'reader';

    this.els = new Map(); // pid -> 段落 DOM
    for (let pid = 1; pid <= this.count; pid += 1) {
      const p = document.createElement('p');
      p.className = 'paragraph';
      p.dataset.pid = String(pid);
      // 合成的、长度有差异的内容 -> 初始高度天然不同
      const repeats = 2 + Math.floor(this.rng() * 5);
      p.innerHTML = `<span class="pid">#${pid}</span>${PARAGRAPH_TEXT.repeat(repeats)}`;
      this.container.appendChild(p);
      this.els.set(pid, p);
    }
    this.mount.appendChild(this.container);

    this.anchorEl = this.els.get(this.anchorId);
    this.anchorEl.classList.add('is-anchor');
  }

  // ---- 几何读取（全部经过 meter，保证计数真实） ----

  getHeight(pid) {
    const el = this.els.get(pid);
    return this.meter.read(el.getBoundingClientRect()).height;
  }

  getAnchorOffsetTop() {
    // 锚点相对滚动容器视口顶端的偏移
    const containerTop = this.meter.read(this.container.getBoundingClientRect()).top;
    const anchorTop = this.meter.read(this.anchorEl.getBoundingClientRect()).top;
    return anchorTop - containerTop;
  }

  getScrollTop() {
    return this.meter.read(this.container.scrollTop);
  }

  // ---- 几何写入（使布局失效） ----

  setHeightPx(pid, px) {
    this.els.get(pid).style.height = `${px}px`;
    this.meter.invalidate();
  }

  setScrollTop(value) {
    if (Math.abs(this.container.scrollTop - value) > 0.0001) {
      this.container.scrollTop = value;
      this.meter.invalidate();
    }
  }

  // 轮次标记写入：一轮处理从一次真实 DOM 写入开始（与真实应用一致）
  markRoundStart() {
    this.roundNo += 1;
    this.container.dataset.round = String(this.roundNo);
    this.meter.invalidate();
  }

  // ---- 公共辅助 ----

  flash(pids) {
    for (const pid of pids) {
      const el = this.els.get(pid);
      el.classList.remove('changed-flash');
      // 强制一次样式重算以重启动画（演示用，不计入测量轮）
      void el.offsetWidth;
      el.classList.add('changed-flash');
    }
  }

  /** 把滚动位置定位到锚点：锚点距容器视口顶端 targetOffset 像素 */
  placeAnchorAt(targetOffset = 140) {
    this.container.scrollTop = 0;
    const base = this.anchorEl.getBoundingClientRect().top -
      this.container.getBoundingClientRect().top;
    this.container.scrollTop = Math.max(0, base - targetOffset);
  }

  /** 校验某段落的实测高度是否已等于目标高度（亚像素容差 1px） */
  isHeightApplied(pid, targetPx) {
    const actual = this.els.get(pid).getBoundingClientRect().height;
    return Math.abs(actual - targetPx) <= 1;
  }

  // =====================================================================
  // 算法 A：朴素逐段处理（基线对照）
  // 每个变更段落走完整的「写 -> 读 -> 写 -> 读」：
  //   1) 写新高度后立即读实测高度（强制布局）
  //   2) 写滚动位置后立即回读确认（再次强制布局）
  // 锚点上方每段 2 次强制布局；轮首标记读取 1 次。
  // 32 段全部位于锚点上方时：1 + 2×32 = 65 次，随段数线性增长。
  // =====================================================================
  applyChangesNaive(changes, oldHeights) {
    let startOffset;
    let endOffset;
    const applied = [];

    this.meter.run(() => {
      this.markRoundStart();                              // 写 -> 脏
      startOffset = this.getAnchorOffsetTop();           // 读 -> 强制布局 #1

      for (const { pid, newHeight } of changes) {
        this.setHeightPx(pid, newHeight);                // 写 -> 脏
        const measured = this.getHeight(pid);            // 读 -> 强制布局
        applied.push({ pid, measured });

        if (pid < this.anchorId) {
          const delta = measured - oldHeights.get(pid);
          const currentScroll = this.getScrollTop();     // 布局已干净：0 次
          this.setScrollTop(currentScroll + delta);      // 写 -> 脏
          this.getScrollTop();                           // 回读确认 -> 强制布局
        }
      }

      endOffset = this.getAnchorOffsetTop();             // 末轮写入后读取
    });

    return this._summarize(changes, applied, startOffset, endOffset, 'naive');
  }

  // =====================================================================
  // 算法 B：批处理（先读后写 / 单次回流 / 一次滚动修正）
  // 阶段 0 轮首写入 + 锚点基线读取：1 次强制布局
  // 阶段 1 读取：连续读取所有旧高度（布局干净，0 次新增）
  // 阶段 2 写入：连续写入全部新高度，中间不读取（0 次）
  // 阶段 3 单次回流：读取一次几何即取得全部实测新高度（1 次）
  // 阶段 4 一次滚动修正：累加锚点上方段落净增量，写一次 scrollTop，
  //          最后读取锚点偏移收尾（1 次）
  // 合计 3 次强制布局，与变更段数 n 无关（n 最大 45 仍为 3，预算 ≤ 6）。
  // =====================================================================
  applyChangesBatched(changes) {
    let startOffset;
    let endOffset;
    const applied = [];

    this.meter.run(() => {
      // 阶段 0
      this.markRoundStart();
      startOffset = this.getAnchorOffsetTop();           // 强制布局 #1

      // 阶段 1：批量读取旧高度
      const oldHeights = new Map();
      for (const { pid } of changes) {
        oldHeights.set(pid, this.getHeight(pid));
      }

      // 阶段 2：批量写入新高度，全程不读取
      for (const { pid, newHeight } of changes) {
        this.setHeightPx(pid, newHeight);
      }

      // 阶段 3：单次强制回流，取得全部实测新高度
      const newHeights = new Map();
      for (const { pid } of changes) {
        newHeights.set(pid, this.getHeight(pid));        // 首次读 -> 强制布局
      }

      // 阶段 4：仅累加锚点上方段落的净增量，执行一次滚动修正
      let totalDelta = 0;
      for (const { pid } of changes) {
        const delta = newHeights.get(pid) - oldHeights.get(pid);
        applied.push({ pid, measured: newHeights.get(pid) });
        if (pid < this.anchorId) totalDelta += delta;
      }
      if (totalDelta !== 0) {
        const currentScroll = this.getScrollTop();       // 布局干净：0 次
        this.setScrollTop(currentScroll + totalDelta);   // 写 -> 脏
      }

      endOffset = this.getAnchorOffsetTop();             // 读 -> 强制布局收尾
    });

    return this._summarize(changes, applied, startOffset, endOffset, 'batched');
  }

  applyChanges(changes, mode) {
    const normalized = changes
      .slice()
      .sort((a, b) => a.pid - b.pid);

    // 变更前快照在测量轮之外读取，不计入轮次布局数
    const oldHeights = new Map();
    for (const { pid } of normalized) {
      oldHeights.set(pid, this.els.get(pid).getBoundingClientRect().height);
    }

    return mode === 'naive'
      ? this.applyChangesNaive(normalized, oldHeights)
      : this.applyChangesBatched(normalized);
  }

  _summarize(changes, applied, startOffset, endOffset, mode) {
    const allApplied = changes.every(({ pid, newHeight }) =>
      this.isHeightApplied(pid, newHeight));
    const targetMap = new Map(changes.map((c) => [c.pid, c.newHeight]));
    const maxHeightError = Math.max(
      0,
      ...applied.map(({ pid, measured }) =>
        Math.abs(measured - targetMap.get(pid)))
    );
    const hasAboveChange = changes.some(({ pid }) => pid < this.anchorId);
    return {
      mode,
      layouts: this.meter.count,
      anchorId: this.anchorId,
      anchorOffsetBefore: startOffset,
      anchorOffsetAfter: endOffset,
      anchorDrift: endOffset - startOffset,
      allApplied,
      maxHeightError,
      changedCount: changes.length,
      scrollTopAfter: this.container.scrollTop,
      // 仅当锚点上方确有变更、滚动位置停在容器顶部时才算触界
      clamped: hasAboveChange && this.container.scrollTop <= 0.5,
      applied,
    };
  }
}
