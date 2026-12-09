/**
 * drag-core.js — 飞书题面核心逻辑（零依赖，可同时在浏览器与 Node 中运行）。
 *
 * 题面不变量：
 *  1. 每条移动记录都必须参与“经过了哪些目标、顺序如何”的判定，不能因为渲染合并而丢目标；
 *  2. 屏上每个刷新窗口只呈现最后一次落点，因此标记位置写入按刷新窗口合并（一窗最多一次）；
 *  3. 指针位于目标之间的缝隙（或轨道外）时，命中结果为 null —— 即“无命中”；
 *  4. 32 个目标的高度两两不同，相邻目标之间存在真实缝隙。
 *
 * 设计上把两件事彻底分开：
 *  - CrossingDetector：对“上一条记录 → 当前记录”的线段做矩形扫掠，按相遇顺序产出经过事件；
 *  - CoalescedDragTracker：在 CrossingDetector 之外，用帧调度器把 writePosition 合并到每窗一次。
 * NaiveDragTracker 保留“每条记录立即写一次”的旧实现，用于同一份输入的对照计数（96 次）。
 */

/** 题面常量：32 个高度不同的目标；复现流为 3 个刷新窗口 × 每窗 32 条记录 = 96 条。 */
export const TARGET_COUNT = 32;
export const CANONICAL_WINDOWS = 3;
export const CANONICAL_RECORDS_PER_WINDOW = 32;
export const CANONICAL_TOTAL_RECORDS =
  CANONICAL_WINDOWS * CANONICAL_RECORDS_PER_WINDOW; // 96

/**
 * 确定性地生成 32 个两两不同的目标高度（20..82，步长 2 的一个置换）。
 * i*7 mod 32 是置换（gcd(7,32)=1），所以高度集合恰好是 {20,22,...,82}，无重复。
 * @param {number} index 0-based 目标序号
 * @returns {number} 高度（px，合成坐标）
 */
export function targetHeightAt(index) {
  const k = ((index * 7) % TARGET_COUNT + TARGET_COUNT) % TARGET_COUNT;
  return 20 + k * 2;
}

/**
 * 构建目标轨道几何：32 个矩形沿 y 轴依次堆叠，矩形高度两两不同，矩形之间留缝隙。
 * 坐标系为“轨道内容坐标”，原点在内容左上角，y 向下；DOM 与测试共用同一套数字。
 *
 * @param {object} [options]
 * @param {number} [options.count=32]
 * @param {number} [options.width=300] 目标矩形宽度（x 方向）
 * @param {number} [options.gap=8]      相邻目标之间缝隙高度
 * @param {number} [options.padTop=24]
 * @param {number} [options.padBottom=24]
 * @param {(i:number)=>number} [options.heightFn]
 * @returns {{count:number,width:number,gap:number,padTop:number,padBottom:number,contentHeight:number,targets:Array<object>}}
 */
export function createTrackGeometry(options = {}) {
  const count = options.count ?? TARGET_COUNT;
  const width = options.width ?? 300;
  const gap = options.gap ?? 8;
  const padTop = options.padTop ?? 24;
  const padBottom = options.padBottom ?? 24;
  const heightFn = options.heightFn ?? targetHeightAt;

  let cursorY = padTop;
  const targets = [];
  for (let i = 0; i < count; i += 1) {
    const h = heightFn(i);
    targets.push({
      id: `T${String(i + 1).padStart(2, '0')}`,
      index: i,
      x: 0,
      y: cursorY,
      w: width,
      h,
      height: h,
      centerY: cursorY + h / 2,
    });
    cursorY += h + gap;
  }
  const last = targets[targets.length - 1];
  const lastBottom = last.y + last.h;
  return {
    count,
    width,
    gap,
    padTop,
    padBottom,
    contentHeight: lastBottom + padBottom,
    targets,
  };
}

/** 第 gapIndex 条缝隙（targets[gapIndex] 与 targets[gapIndex+1] 之间）的中心 y。 */
export function gapCenterY(geometry, gapIndex) {
  const upper = geometry.targets[gapIndex];
  const lower = geometry.targets[gapIndex + 1];
  return (upper.y + upper.h + lower.y) / 2;
}

/**
 * 点是否落在矩形内（边界包含：压边/擦边也算命中）。
 * @param {{x:number,y:number}} p
 * @param {{x:number,y:number,w:number,h:number}} r
 */
export function pointInRect(p, r) {
  return (
    Number.isFinite(p.x) &&
    Number.isFinite(p.y) &&
    p.x >= r.x &&
    p.x <= r.x + r.w &&
    p.y >= r.y &&
    p.y <= r.y + r.h
  );
}

/**
 * 命中测试：返回包含该点的目标；点在缝隙或轨道外时返回 null（无命中）。
 * 目标矩形互不相交，因此至多一个命中。
 */
export function hitTest(point, targets) {
  for (const target of targets) {
    if (pointInRect(point, target)) return target;
  }
  return null;
}

/**
 * 线段 a→b 与轴对齐矩形 r 的参数区间相交（Liang–Barsky 裁剪）。
 * 线段参数化为 P(t)=a+t*(b-a)，t∈[0,1]；返回线段位于矩形内的 t 区间，
 * 不相交返回 null。边界按包含处理（相切也返回退化区间）。
 *
 * @returns {{tEnter:number,tExit:number}|null}
 */
export function segmentRectInterval(a, b, r) {
  let tEnter = 0;
  let tExit = 1;
  const axes = [
    { start: a.x, delta: b.x - a.x, low: r.x, high: r.x + r.w },
    { start: a.y, delta: b.y - a.y, low: r.y, high: r.y + r.h },
  ];
  for (const axis of axes) {
    const { start, delta, low, high } = axis;
    if (delta === 0) {
      if (start < low || start > high) return null;
      continue;
    }
    let tLow = (low - start) / delta;
    let tHigh = (high - start) / delta;
    if (tLow > tHigh) {
      const tmp = tLow;
      tLow = tHigh;
      tHigh = tmp;
    }
    if (tLow > tEnter) tEnter = tLow;
    if (tHigh < tExit) tExit = tHigh;
    if (tEnter > tExit) return null;
  }
  return { tEnter, tExit };
}

/**
 * 经过序列判定器（有状态）。
 *
 * 关键正确性：判定对象是“相邻两条记录之间的整段线段”，而不是只看记录落点。
 * 因此即使一个刷新窗口内只有最后一条记录落在缝隙里，同一窗口中间记录/线段
 * 扫过的目标仍会按相遇顺序全部产出。
 *
 * 用 activeId 去重：连续多条记录停留在同一目标内部时，该目标只算一次“经过”；
 * 离开到缝隙后再进入，会再次产出（往返经过每次都保留）。
 */
export class CrossingDetector {
  /**
   * @param {Array<object>} targets 几何目标列表
   * @param {object} [handlers]
   * @param {(pass:object)=>void} [handlers.onPass] 每一次进入目标时回调（含顺序号 seq）
   * @param {(change:object)=>void} [handlers.onHitChange] 端点命中目标变化回调（to=null 表示无命中）
   */
  constructor(targets, handlers = {}) {
    this.targets = targets;
    this.onPass = handlers.onPass ?? null;
    this.onHitChange = handlers.onHitChange ?? null;
    this.passes = [];
    this.hitChanges = [];
    this.recordCount = 0;
    this.passSeq = 0;
    this.hitId = null;
    this.previous = { x: 0, y: 0 };
    this.activeId = null;
    this.reset({ x: this.targets[0]?.x ?? 0, y: 0 });
  }

  /** 重置到起始点（默认轨道顶部 y=0，位于第一个目标上方的 padding 区）。 */
  reset(start) {
    const s = start ?? { x: this.targets[0]?.x ?? 0, y: 0 };
    this.previous = { x: s.x, y: s.y };
    const hit = hitTest(s, this.targets);
    this.activeId = hit ? hit.id : null;
    this.hitId = this.activeId;
    this.passes = [];
    this.hitChanges = [];
    this.recordCount = 0;
    this.passSeq = 0;
    return this;
  }

  /**
   * 喂入下一条移动记录（必须按到达顺序调用）。
   * @param {{x:number,y:number}} next
   * @param {{window?:number|null,recordSeq?:number,source?:string}|undefined} meta
   * @returns {{passes:Array<object>,hitId:(string|null)}}
   */
  observe(next, meta = {}) {
    this.recordCount += 1;
    const recordSeq = meta.recordSeq ?? this.recordCount;
    const prev = this.previous;

    // 1) 求本段线段与所有目标的相交区间，按沿线相遇顺序排序。
    const intersected = [];
    for (const target of this.targets) {
      const interval = segmentRectInterval(prev, next, target);
      if (interval) intersected.push({ target, ...interval });
    }
    intersected.sort((a, b) => a.tEnter - b.tEnter || a.tExit - b.tExit);

    // 2) 逐目标产出“经过”。一次跳跃可能在一段内穿过多个目标。
    for (const item of intersected) {
      const { target } = item;
      if (target.id === this.activeId) continue; // 段起点已在该目标内，入口此前已记录
      if (pointInRect(prev, target)) {
        // 状态不同步时的保护：段起点就在目标内，视为已激活，不重复计次。
        this.activeId = target.id;
        continue;
      }
      const pass = {
        kind: 'pass',
        seq: (this.passSeq += 1),
        targetId: target.id,
        targetIndex: target.index,
        height: target.height,
        recordSeq,
        window: meta.window ?? null,
        source: meta.source ?? 'record',
        y: next.y,
        tEnter: item.tEnter,
        tExit: item.tExit,
      };
      this.passes.push(pass);
      if (this.onPass) this.onPass(pass);
      this.activeId = target.id;
    }

    // 3) 记录端点命中变化（缝隙 → null 无命中）。
    const hit = hitTest(next, this.targets);
    const nextHitId = hit ? hit.id : null;
    if (nextHitId !== this.hitId) {
      const change = {
        kind: 'hit-change',
        from: this.hitId,
        to: nextHitId,
        point: { x: next.x, y: next.y },
        recordSeq,
        window: meta.window ?? null,
      };
      this.hitChanges.push(change);
      if (this.onHitChange) this.onHitChange(change);
      this.hitId = nextHitId;
    }
    this.activeId = nextHitId;
    this.previous = { x: next.x, y: next.y };
    return { passes: this.passes, hitId: this.hitId };
  }
}

/**
 * 生产实现：按刷新窗口合并标记位置写入。
 *
 * 每条 record() 都立即驱动 CrossingDetector（经过序列一条不丢），
 * 但 writePosition 只在帧调度器回调（一个刷新窗口）里以“最新位置”调用一次。
 * 同一窗口内的多条记录只安排一个 flush。
 */
export class CoalescedDragTracker {
  /**
   * @param {object} options
   * @param {Array<object>} options.targets
   * @param {(position:{x:number,y:number}, info:object)=>void} options.writePosition 每窗一次的位置写入 sink
   * @param {(cb:()=>void)=>unknown} [options.scheduleFrame] 帧调度器，默认 requestAnimationFrame
   * @param {object} [options.start] 起始坐标
   * @param {(pass:object)=>void} [options.onPass]
   * @param {(change:object)=>void} [options.onHitChange]
   * @param {(flushInfo:object)=>void} [options.onFlush]
   */
  constructor(options) {
    this.targets = options.targets;
    this.writePosition = options.writePosition;
    this.scheduleFrame = options.scheduleFrame ?? defaultRafSchedule;
    this.onFlush = options.onFlush ?? null;
    this.detector = new CrossingDetector(this.targets, {
      onPass: options.onPass ?? null,
      onHitChange: options.onHitChange ?? null,
    });
    this.recordsReceived = 0;
    this.writeCount = 0;
    this.frameCount = 0;
    this.scheduled = false;
    this.latest = { x: 0, y: 0 };
    this.flushes = [];
    this.reset(options.start);
  }

  get crossings() {
    return this.detector.passes;
  }

  get hitId() {
    return this.detector.hitId;
  }

  reset(start) {
    const s =
      start ?? { x: this.targets[0]?.x + this.targets[0]?.w / 2 ?? 150, y: 0 };
    this.detector.reset(s);
    this.recordsReceived = 0;
    this.writeCount = 0;
    this.frameCount = 0;
    this.scheduled = false;
    this.latest = { x: s.x, y: s.y };
    this.flushes = [];
    return this;
  }

  /** 接收一条移动记录（同步完成经过判定；渲染写入被合并）。 */
  record(point, meta = {}) {
    this.recordsReceived += 1;
    const recordSeq = meta.recordSeq ?? this.recordsReceived;
    this.detector.observe(point, { ...meta, recordSeq });
    this.latest = { x: point.x, y: point.y };
    if (!this.scheduled) {
      this.scheduled = true;
      this.scheduleFrame(() => this.flush());
    }
    return this;
  }

  /** 一个刷新窗口到来：把最后一次落点写入一次。 */
  flush() {
    this.scheduled = false;
    if (!this.latest) return;
    this.frameCount += 1;
    this.writeCount += 1;
    const position = { ...this.latest };
    const info = {
      frame: this.frameCount,
      recordSeq: this.recordsReceived,
      position,
    };
    this.flushes.push(info);
    this.writePosition(position, info);
    if (this.onFlush) this.onFlush(info);
    return info;
  }
}

/**
 * 旧实现对照：每条移动记录都立即写一次标记位置（题面中 96 次写入的来源）。
 * 经过判定与 CoalescedDragTracker 共用 CrossingDetector，保证对照只差异于写入策略。
 */
export class NaiveDragTracker {
  constructor(options) {
    this.targets = options.targets;
    this.writePosition = options.writePosition;
    this.detector = new CrossingDetector(this.targets, {
      onPass: options.onPass ?? null,
      onHitChange: options.onHitChange ?? null,
    });
    this.recordsReceived = 0;
    this.writeCount = 0;
    this.latest = { x: 0, y: 0 };
    this.reset(options.start);
  }

  get crossings() {
    return this.detector.passes;
  }

  get hitId() {
    return this.detector.hitId;
  }

  reset(start) {
    const s =
      start ?? { x: this.targets[0]?.x + this.targets[0]?.w / 2 ?? 150, y: 0 };
    this.detector.reset(s);
    this.recordsReceived = 0;
    this.writeCount = 0;
    this.latest = { x: s.x, y: s.y };
    return this;
  }

  record(point, meta = {}) {
    this.recordsReceived += 1;
    const recordSeq = meta.recordSeq ?? this.recordsReceived;
    this.detector.observe(point, { ...meta, recordSeq });
    this.latest = { x: point.x, y: point.y };
    this.writeCount += 1;
    this.writePosition({ ...point }, { recordSeq, immediate: true });
    return this;
  }
}

/** 浏览器默认帧调度：下一刷新窗口执行一次回调。 */
export function defaultRafSchedule(cb) {
  if (typeof requestAnimationFrame === 'function') {
    return requestAnimationFrame(cb);
  }
  // 非浏览器环境的兜底（测试应显式注入 ManualFrameClock）。
  return setTimeout(cb, 16);
}

/**
 * 确定性“手动刷新窗口”时钟，供 Node 测试与浏览器内断言使用：
 * 一个窗口内可以注入任意多条记录，最后调用 pump() 模拟一次屏幕刷新，
 * 排队的 flush 回调恰好执行一次（合并写入一次）。
 */
export class ManualFrameClock {
  constructor() {
    this.queue = [];
    this.pumpedWindows = 0;
  }

  // 箭头属性保证可以直接作为 scheduleFrame 选项传递而不丢失 this。
  scheduleFrame = (cb) => {
    this.queue.push(cb);
    return this.queue.length;
  };

  /** 刷新一个窗口：执行本窗口排队的全部回调（合并后通常只有一个 flush）。 */
  pump() {
    const callbacks = this.queue.splice(0, this.queue.length);
    for (const cb of callbacks) cb();
    this.pumpedWindows += 1;
    return callbacks.length;
  }
}

/**
 * 按“窗口数组”脚本运行：windows[w] 是第 w 个刷新窗口内到达的记录列表。
 * 每条记录打上 window 标记；每个窗口注入完后 pump 一次。
 * @returns {ManualFrameClock}
 */
export function runScriptedWindows(tracker, clock, windows) {
  windows.forEach((records, windowIndex) => {
    for (const record of records) {
      tracker.record(record, { window: windowIndex });
    }
    clock.pump();
  });
  return clock;
}

/** 浏览器里等待两个动画帧，确保 rAF 回调（含合并 flush）已经执行。 */
export function waitForFrames(count = 2) {
  return new Promise((resolve) => {
    let remaining = count;
    const tick = () => {
      remaining -= 1;
      if (remaining <= 0) resolve();
      else requestAnimationFrame(tick);
    };
    requestAnimationFrame(tick);
  });
}

/** 简单延时（页面脚本回放的节奏控制）。 */
export function wait(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}
