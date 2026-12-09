/*!
 * 浮层定位引擎（零依赖，经典脚本，挂在 window.PopoverEngine 上）
 *
 * 题面规则（32 个触发点，浮层高度各不相同，容器高度会被改变两次）：
 *   1. 触发点下方放得下时，浮层紧贴触发点下沿；
 *   2. 否则优先向上翻转，浮层紧贴触发点上沿；
 *   3. 上下都放不下时，把浮层限制在滚动容器的可见区内（钳制顶边）。
 *
 * 性能约束：两次容器高度调整，合计真实布局（reflow）不超过 8 次。
 * 实现方式：positionAll() 严格分三阶段——
 *   read  阶段：一次性读取全部容器/触发点/浮层几何（首次读取只会产生一次强制布局）；
 *   compute 阶段：纯计算，不触碰 DOM；
 *   write 阶段：只写 transform（合成器属性，不触发 layout），不再读取任何几何。
 * 对照实现 positionAllNaive() 是“读一个、写一个”的经典抖动写法，用于真实浏览器对照。
 */
(function (global) {
  'use strict';

  /** 题面固定合成输入：32 个触发点 */
  var TRIGGER_COUNT = 32;

  /** 32 个互不相同的浮层高度（px，合成输入，40..195，步长 5） */
  var POPOVER_HEIGHTS = Object.freeze(
    Array.from({ length: TRIGGER_COUNT }, function (_, i) { return 40 + i * 5; })
  );

  /** 浮层统一宽度（宽度不影响题面要求检查的顶边） */
  var POPOVER_WIDTH = 224;

  /** 演示/核验场景的两次容器高度调整（px） */
  var SCENARIO = Object.freeze({
    initialHeight: 640, // 首屏初始高度
    adjust1Height: 520, // 第一次改变容器高度
    adjust2Height: 200, // 第二次改变容器高度（此时高浮层进入“仍放不下”分支）
    minHeight: 160,
    maxHeight: 760
  });

  /** 触发点与浮层之间的间距；题面要求“紧贴”，默认 0 */
  var DEFAULT_GAP = 0;

  function clamp(value, min, max) {
    if (value < min) return min;
    if (value > max) return max;
    return value;
  }

  function round1(value) {
    return Math.round(value * 100) / 100;
  }

  /**
   * 纯纵向定位规则。所有矩形均使用同一视口坐标系（getBoundingClientRect 数值）。
   *
   * @param {Object} o
   * @param {number} o.triggerTop     触发点顶边（视口坐标）
   * @param {number} o.triggerBottom  触发点底边（视口坐标）
   * @param {number} o.popoverHeight  浮层高度
   * @param {number} o.containerTop   滚动容器可见区顶边
   * @param {number} o.containerBottom 滚动容器可见区底边
   * @param {number} [o.gap=0]        触发点与浮层间距
   * @returns {{top:number, placement:'below'|'above'|'clamped'}}
   *   top 为浮层应有的顶边坐标（未取整）。
   */
  function computeTop(o) {
    var gap = typeof o.gap === 'number' ? o.gap : DEFAULT_GAP;
    var h = o.popoverHeight;

    // 规则 1：下方放得下 → 紧贴触发点下沿
    var belowTop = o.triggerBottom + gap;
    if (belowTop + h <= o.containerBottom) {
      return { top: belowTop, placement: 'below' };
    }

    // 规则 2：下方放不下，上方放得下 → 向上翻转，紧贴触发点上沿
    var aboveTop = o.triggerTop - gap - h;
    if (aboveTop >= o.containerTop) {
      return { top: aboveTop, placement: 'above' };
    }

    // 规则 3：仍放不下 → 以翻转目标为候选，钳制在可见区。
    // 若浮层比可见区还高，maxTop 回退到 containerTop，保证顶边至少贴住可见区顶。
    var minTop = o.containerTop;
    var maxTop = Math.max(o.containerTop, o.containerBottom - h);
    return { top: clamp(aboveTop, minTop, maxTop), placement: 'clamped' };
  }

  /**
   * 纯横向定位：浮层左边对齐触发点左边，并整体钳制在容器可见区内。
   * 题面只验收顶边，横向仅作不溢出处理。
   */
  function computeLeft(o) {
    var width = o.popoverWidth;
    var margin = typeof o.margin === 'number' ? o.margin : 0;
    var minLeft = o.containerLeft + margin;
    var maxLeft = Math.max(minLeft, o.containerRight - width - margin);
    return clamp(o.triggerLeft, minLeft, maxLeft);
  }

  /**
   * 批量定位：先读完所有几何，再统一计算，最后只写 transform。
   *
   * @param {Object} lab createLab() 返回的实验台对象
   * @param {Object} [opts] { gap, round }
   * @returns {{pass:number, reads:number, writes:number, rows:Array}}
   *   pass 为定位轮次序号（由 lab 维护），rows 为每个浮层的计算计划。
   */
  function positionAll(lab, opts) {
    opts = opts || {};
    var gap = typeof opts.gap === 'number' ? opts.gap : DEFAULT_GAP;
    var doRound = opts.round !== false;
    var items = lab.items;
    var stage = lab.stage;

    // ---- read 阶段：本阶段禁止任何 style 写入 ----
    // 第一次几何读取会刷新“容器高度刚被改变”的脏布局；之后的读取全部命中干净布局。
    var stageRect = stage.getBoundingClientRect();
    var measurements = new Array(items.length);
    for (var i = 0; i < items.length; i++) {
      var it = items[i];
      var tr = it.trigger.getBoundingClientRect();
      measurements[i] = {
        index: it.index,
        triggerLeft: tr.left,
        triggerTop: tr.top,
        triggerRight: tr.right,
        triggerBottom: tr.bottom,
        popoverWidth: it.popover.offsetWidth,
        popoverHeight: it.popover.offsetHeight
      };
    }

    // ---- compute 阶段：纯计算 ----
    var rows = new Array(items.length);
    var counts = { below: 0, above: 0, clamped: 0 };
    for (var j = 0; j < measurements.length; j++) {
      var m = measurements[j];
      var vertical = computeTop({
        triggerTop: m.triggerTop,
        triggerBottom: m.triggerBottom,
        popoverHeight: m.popoverHeight,
        containerTop: stageRect.top,
        containerBottom: stageRect.bottom,
        gap: gap
      });
      var left = computeLeft({
        triggerLeft: m.triggerLeft,
        popoverWidth: m.popoverWidth,
        containerLeft: stageRect.left,
        containerRight: stageRect.right,
        margin: 8
      });
      counts[vertical.placement]++;
      rows[j] = {
        index: m.index,
        expectedTop: vertical.top,
        expectedLeft: left,
        placement: vertical.placement,
        popoverHeight: m.popoverHeight,
        popoverWidth: m.popoverWidth
      };
    }

    // ---- write 阶段：只写 transform / data 属性，不读取几何 ----
    for (var k = 0; k < rows.length; k++) {
      var row = rows[k];
      var pop = items[row.index].popover;
      var x = doRound ? Math.round(row.expectedLeft) : round1(row.expectedLeft);
      var y = doRound ? Math.round(row.expectedTop) : round1(row.expectedTop);
      pop.style.transform = 'translate3d(' + x + 'px,' + y + 'px,0)';
      pop.style.visibility = 'visible';
      pop.setAttribute('data-placement', row.placement);
      pop.setAttribute('data-expected-top', String(round1(row.expectedTop)));
    }

    lab.passCount = (lab.passCount || 0) + 1;
    var stats = {
      pass: lab.passCount,
      readPhaseBatches: 1,
      geometryReads: items.length * 3 + 1,
      styleWrites: items.length * 3,
      counts: counts,
      rows: rows
    };
    lab.lastPlan = stats;
    return stats;
  }

  /**
   * 朴素逐点定位（对照用）：每个触发点“读几何 → 算 → 立即写 top/left 布局属性”，
   * 写后布局变脏，下一次读取强制同步布局（layout thrashing）。
   * 这正是题面中两次调整触发 43 次（本合成场景实测可能更多/更少）布局的反模式。
   */
  function positionAllNaive(lab) {
    var stage = lab.stage;
    var rows = [];
    for (var i = 0; i < lab.items.length; i++) {
      var it = lab.items[i];
      // 容器矩形在循环内重复读取：上一轮写入已使布局失效
      var stageRect = stage.getBoundingClientRect();
      var tr = it.trigger.getBoundingClientRect();
      var h = it.popover.offsetHeight;
      var w = it.popover.offsetWidth;
      var v = computeTop({
        triggerTop: tr.top,
        triggerBottom: tr.bottom,
        popoverHeight: h,
        containerTop: stageRect.top,
        containerBottom: stageRect.bottom
      });
      var left = computeLeft({
        triggerLeft: tr.left,
        popoverWidth: w,
        containerLeft: stageRect.left,
        containerRight: stageRect.right,
        margin: 8
      });
      // 写布局属性 top/left（而非 transform），立即制造脏布局
      it.popover.style.transform = 'none';
      it.popover.style.top = Math.round(v.top) + 'px';
      it.popover.style.left = Math.round(left) + 'px';
      it.popover.style.visibility = 'visible';
      it.popover.setAttribute('data-placement', v.placement + '-naive');
      rows.push({ index: it.index, top: v.top, placement: v.placement });
    }
    lab.naivePassCount = (lab.naivePassCount || 0) + 1;
    return { pass: lab.naivePassCount, rows: rows };
  }

  /** 清除朴素写法留在内联样式上的 top/left，恢复由 transform 定位的干净状态 */
  function clearNaiveStyles(lab) {
    for (var i = 0; i < lab.items.length; i++) {
      var pop = lab.items[i].popover;
      pop.style.top = '';
      pop.style.left = '';
      pop.style.transform = '';
    }
  }

  global.PopoverEngine = {
    TRIGGER_COUNT: TRIGGER_COUNT,
    POPOVER_HEIGHTS: POPOVER_HEIGHTS,
    POPOVER_WIDTH: POPOVER_WIDTH,
    SCENARIO: SCENARIO,
    DEFAULT_GAP: DEFAULT_GAP,
    clamp: clamp,
    computeTop: computeTop,
    computeLeft: computeLeft,
    positionAll: positionAll,
    positionAllNaive: positionAllNaive,
    clearNaiveStyles: clearNaiveStyles
  };
})(window);
