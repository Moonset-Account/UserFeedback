/*!
 * 实验台 DOM 工厂：构造题面要求的真实场景——
 *   - 一个可改变高度的滚动容器（overflow-y:auto，内含高于容器的滚动内容）；
 *   - 32 个触发点：上边缘吸附条 16 个（sticky top）+ 下边缘吸附条 16 个（sticky bottom）；
 *   - 32 个浮层，高度取自 PopoverEngine.POPOVER_HEIGHTS，互不相同；
 *   - 浮层统一放在挂到 body 的 fixed 层中，使用视口坐标定位，
 *     因此“浮层顶边”可直接用 getBoundingClientRect().top 逐项核验。
 *
 * 同时被 index.html（演示入口）与 tests/tests.js（真实浏览器测试）复用。
 */
(function (global) {
  'use strict';

  var Engine = global.PopoverEngine;

  function el(tag, className, text) {
    var node = document.createElement(tag);
    if (className) node.className = className;
    if (text != null) node.textContent = text;
    return node;
  }

  /** 生成浮层内部的合成内容（确定性，无外部资源） */
  function buildPopoverContent(pop, index, height) {
    var head = el('div', 'lab-pop__head');
    var badge = el('span', 'lab-pop__badge', 'P' + String(index + 1).padStart(2, '0'));
    var title = el('strong', 'lab-pop__title', '浮层 ' + String(index + 1).padStart(2, '0'));
    head.appendChild(badge);
    head.appendChild(title);
    pop.appendChild(head);

    var body = el('div', 'lab-pop__body');
    var barCount = Math.max(1, Math.floor((height - 40) / 12) + 1);
    for (var b = 0; b < barCount; b++) {
      var bar = el('div', 'lab-pop__bar');
      var widthPct = 42 + ((index * 17 + b * 29) % 53); // 42..94 确定性宽度
      bar.style.width = widthPct + '%';
      bar.style.opacity = String(0.55 + ((index + b) % 4) * 0.12);
      body.appendChild(bar);
    }
    var meta = el('div', 'lab-pop__meta', '高度 ' + height + 'px · 合成数据');
    body.appendChild(meta);
    pop.appendChild(body);
  }

  /** 构造滚动容器中部的合成滚动内容（若干占位行，保证容器真实可滚动） */
  function buildMiddleContent(middle) {
    for (var r = 0; r < 16; r++) {
      var row = el('div', 'lab-row');
      var rTitle = el('div', 'lab-row__title', '滚动内容行 ' + String(r + 1).padStart(2, '0'));
      row.appendChild(rTitle);
      for (var k = 0; k < 3; k++) {
        var bar = el('div', 'lab-row__bar');
        bar.style.width = (30 + ((r * 13 + k * 23) % 60)) + '%';
        row.appendChild(bar);
      }
      middle.appendChild(row);
    }
  }

  /**
   * @param {HTMLElement} host 实验台挂载点（舞台会渲染到这里）
   * @param {Object} [options]
   * @param {number} [options.count=32]
   * @param {number[]} [options.heights]
   * @param {number} [options.initialHeight=640]
   * @returns {Lab}
   */
  function createLab(host, options) {
    options = options || {};
    var count = options.count || Engine.TRIGGER_COUNT;
    var heights = options.heights || Engine.POPOVER_HEIGHTS.slice(0, count);
    var initialHeight = options.initialHeight || Engine.SCENARIO.initialHeight;

    var stage = el('div', 'lab-stage');
    stage.id = options.stageId || 'scroll-stage';
    stage.setAttribute('aria-label', '可改变高度的滚动容器');
    stage.style.height = initialHeight + 'px';

    var content = el('div', 'lab-scroll-content');

    var topEdge = el('div', 'lab-edge lab-edge--top');
    topEdge.setAttribute('role', 'toolbar');
    topEdge.setAttribute('aria-label', '滚动容器上边缘的 16 个触发点');
    var bottomEdge = el('div', 'lab-edge lab-edge--bottom');
    bottomEdge.setAttribute('role', 'toolbar');
    bottomEdge.setAttribute('aria-label', '滚动容器下边缘的 16 个触发点');

    var layer = el('div', 'lab-layer');
    layer.className = 'lab-layer' + (options.layerClass ? ' ' + options.layerClass : '');
    layer.setAttribute('aria-hidden', 'false');

    var items = [];

    function makeTrigger(index, edge) {
      var btn = el('button', 'lab-trigger');
      btn.type = 'button';
      btn.dataset.index = String(index);
      btn.dataset.edge = edge;
      var groupLabel = edge === 'top' ? 'T' : 'B';
      var within = (index % (count / 2)) + 1;
      btn.textContent = groupLabel + String(within).padStart(2, '0');
      btn.title = (edge === 'top' ? '容器上边缘' : '容器下边缘') + '触发点 #' + (index + 1);
      btn.setAttribute('aria-label', btn.title);
      btn.addEventListener('click', function () {
        // 单选高亮：先清除所有触发点与浮层的 active，再高亮当前项
        for (var i = 0; i < items.length; i++) {
          items[i].popover.classList.remove('is-active');
          items[i].trigger.classList.remove('is-active');
        }
        var pop = items[index].popover;
        pop.classList.add('is-active');
        btn.classList.add('is-active');
        if (options.onTriggerClick) options.onTriggerClick(index, btn, pop);
      });
      return btn;
    }

    var half = count / 2;
    for (var i = 0; i < count; i++) {
      var edge = i < half ? 'top' : 'bottom';
      var trigger = makeTrigger(i, edge);
      (edge === 'top' ? topEdge : bottomEdge).appendChild(trigger);

      var pop = el('div', 'lab-pop');
      pop.className = 'lab-pop';
      pop.dataset.index = String(i);
      pop.style.width = Engine.POPOVER_WIDTH + 'px';
      pop.style.height = heights[i] + 'px';
      pop.setAttribute('role', 'dialog');
      pop.setAttribute('aria-label', '触发点 ' + (i + 1) + ' 的浮层，高度 ' + heights[i] + ' 像素');
      buildPopoverContent(pop, i, heights[i]);
      layer.appendChild(pop);

      items.push({ index: i, edge: edge, trigger: trigger, popover: pop, height: heights[i] });
    }

    var middle = el('div', 'lab-middle');
    buildMiddleContent(middle);

    content.appendChild(topEdge);
    content.appendChild(middle);
    content.appendChild(bottomEdge);
    stage.appendChild(content);
    host.appendChild(stage);
    // fixed 浮层层挂到 body，避免任何祖先 transform/filter 改变包含块
    document.body.appendChild(layer);

    var lab = {
      host: host,
      stage: stage,
      content: content,
      topEdge: topEdge,
      bottomEdge: bottomEdge,
      layer: layer,
      items: items,
      height: initialHeight,
      reports: [],
      passCount: 0,
      naivePassCount: 0,
      lastPlan: null,

      setHeight: function (h) {
        this.height = h;
        stage.style.height = h + 'px';
        return this;
      },

      positionAll: function (opts) {
        return Engine.positionAll(this, opts);
      },

      /** 改变容器高度 → 批量定位 → 逐项核验，返回完整报告 */
      adjustTo: function (h, opts) {
        this.setHeight(h);
        var plan = this.positionAll(opts);
        var verification = this.verify();
        var record = {
          height: h,
          at: (global.performance && performance.now) ? performance.now() : Date.now(),
          plan: {
            pass: plan.pass,
            counts: plan.counts,
            geometryReads: plan.geometryReads,
            styleWrites: plan.styleWrites
          },
          verification: verification
        };
        this.reports.push(record);
        this.lastReport = record;
        if (typeof options.onAdjust === 'function') options.onAdjust(record, this);
        return record;
      },

      /**
       * 逐项核验浮层顶边：用“当前真实矩形 + 题面规则的独立公式”重算期望顶边，
       * 与浮层实际 getBoundingClientRect().top 比较，容差 1px。
       * 注意：这里的期望计算直接写在核验函数里，不调用 Engine.computeTop，
       * 以便演示页自检与测试页的独立断言互为对照。
       */
      verify: function () {
        var stageRect = stage.getBoundingClientRect();
        var rows = [];
        var maxAbsError = 0;
        var allOk = true;
        for (var i = 0; i < items.length; i++) {
          var it = items[i];
          var tr = it.trigger.getBoundingClientRect();
          var popRect = it.popover.getBoundingClientRect();
          var h = it.popover.offsetHeight;

          // 独立参考公式（与 engine.computeTop 同规则，但此处重新手写）
          var expectedTop;
          var expectedPlacement;
          if (tr.bottom + h <= stageRect.bottom) {
            expectedTop = tr.bottom;
            expectedPlacement = 'below';
          } else if (tr.top - h >= stageRect.top) {
            expectedTop = tr.top - h;
            expectedPlacement = 'above';
          } else {
            expectedTop = Math.max(stageRect.top, Math.min(tr.top - h, Math.max(stageRect.top, stageRect.bottom - h)));
            expectedPlacement = 'clamped';
          }

          var actualTop = popRect.top;
          var delta = actualTop - expectedTop;
          var abs = Math.abs(delta);
          if (abs > maxAbsError) maxAbsError = abs;
          var ok = abs <= 1;
          if (!ok) allOk = false;

          rows.push({
            index: it.index,
            edge: it.edge,
            triggerLabel: it.trigger.textContent,
            popoverHeight: h,
            expectedTop: Math.round(expectedTop * 100) / 100,
            actualTop: Math.round(actualTop * 100) / 100,
            delta: Math.round(delta * 100) / 100,
            absError: Math.round(abs * 100) / 100,
            expectedPlacement: expectedPlacement,
            actualPlacement: it.popover.getAttribute('data-placement'),
            ok: ok
          });
        }
        return {
          height: this.height,
          total: items.length,
          passed: rows.filter(function (r) { return r.ok; }).length,
          allOk: allOk,
          maxAbsError: Math.round(maxAbsError * 100) / 100,
          rows: rows
        };
      },

      /** 朴素逐点对照：连续两次高度调整各跑一遍抖动写法 */
      runNaiveTwoPasses: function (h1, h2) {
        Engine.clearNaiveStyles(this);
        this.setHeight(h1);
        var p1 = Engine.positionAllNaive(this);
        this.setHeight(h2);
        var p2 = Engine.positionAllNaive(this);
        return { pass1: p1, pass2: p2 };
      },

      /** 恢复批量定位的正确状态（朴素对照之后调用） */
      restoreBatched: function (h) {
        Engine.clearNaiveStyles(this);
        if (typeof h === 'number') this.setHeight(h);
        return this.positionAll();
      },

      destroy: function () {
        if (layer.parentNode) layer.parentNode.removeChild(layer);
        if (stage.parentNode) stage.parentNode.removeChild(stage);
      }
    };

    return lab;
  }

  global.PopoverLab = { createLab: createLab };
})(window);
