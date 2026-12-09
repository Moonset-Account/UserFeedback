/*!
 * index.html 的演示装配：创建 32 项实验台、绑定两次高度调整控件、
 * 渲染逐项核验表，并在滚动/缩放时用 rAF 批量重定位（不产生读写抖动）。
 *
 * 对外暴露（供 scripts/run-browser-tests.mjs 与人工控制台核验使用）：
 *   window.__lab            createLab() 返回的实验台实例
 *   window.__labReady       初始化完成标志
 *   window.__demo           { runAdjustment, renderReport }
 */
(function () {
  'use strict';

  var Engine = window.PopoverEngine;
  var LabFactory = window.PopoverLab;
  var S = Engine.SCENARIO;

  var host = document.getElementById('lab-host');
  var readout = document.getElementById('height-readout');
  var slider = document.getElementById('height-slider');
  var stageMeta = document.getElementById('stage-meta');
  var tbody = document.getElementById('report-tbody');

  var metricHeight = document.getElementById('metric-height');
  var metricPass = document.getElementById('metric-pass');
  var metricPassno = document.getElementById('metric-passno');
  var metricCounts = document.getElementById('metric-counts');
  var legBelow = document.getElementById('leg-below');
  var legAbove = document.getElementById('leg-above');
  var legClamped = document.getElementById('leg-clamped');

  var lab = LabFactory.createLab(host, {
    initialHeight: S.initialHeight,
    onAdjust: function () { renderReport(); }
  });
  window.__lab = lab;

  function placementTag(p) {
    var map = { below: '下方', above: '翻转', clamped: '钳制' };
    return '<span class="tag-placement tag-placement--' + p + '">' + (map[p] || p) + '</span>';
  }

  function escapeHtml(s) {
    return String(s).replace(/[&<>"']/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
    });
  }

  function renderReport() {
    var record = lab.lastReport;
    if (!record) return;
    var v = record.verification;

    readout.textContent = record.height + 'px';
    slider.value = String(record.height);
    metricHeight.textContent = record.height + 'px';
    metricPass.textContent = v.passed + '/' + v.total + ' · ' + v.maxAbsError + 'px';
    metricPass.className = 'metric__value ' + (v.allOk ? 'is-ok' : 'is-bad');
    metricPassno.textContent = '#' + record.plan.pass;
    metricCounts.textContent =
      record.plan.counts.below + ' / ' + record.plan.counts.above + ' / ' + record.plan.counts.clamped;
    legBelow.textContent = record.plan.counts.below;
    legAbove.textContent = record.plan.counts.above;
    legClamped.textContent = record.plan.counts.clamped;
    stageMeta.textContent = '当前高度 ' + record.height + 'px · 批量定位第 ' + record.plan.pass + ' 轮';

    var html = '';
    for (var i = 0; i < v.rows.length; i++) {
      var r = v.rows[i];
      html += '<tr>' +
        '<td>' + String(r.index + 1).padStart(2, '0') + '</td>' +
        '<td>' + escapeHtml(r.triggerLabel) + '</td>' +
        '<td>' + placementTag(r.expectedPlacement) + '</td>' +
        '<td class="num">' + r.expectedTop.toFixed(1) + '</td>' +
        '<td class="num">' + r.actualTop.toFixed(1) + '</td>' +
        '<td class="num">' + (r.delta >= 0 ? '+' : '') + r.delta.toFixed(1) + '</td>' +
        '<td>' + (r.ok
          ? '<span class="cell-ok">✓</span>'
          : '<span class="cell-bad">✗ Δ=' + r.absError.toFixed(1) + '</span>') + '</td>' +
        '</tr>';
    }
    tbody.innerHTML = html;
  }

  function runAdjustment(h) {
    return lab.adjustTo(h);
  }

  document.getElementById('btn-h1').addEventListener('click', function () {
    runAdjustment(S.adjust1Height);
  });
  document.getElementById('btn-h2').addEventListener('click', function () {
    runAdjustment(S.adjust2Height);
  });
  document.getElementById('btn-reset').addEventListener('click', function () {
    runAdjustment(S.initialHeight);
  });
  document.getElementById('btn-naive').addEventListener('click', function () {
    var btn = this;
    btn.disabled = true;
    stageMeta.textContent = '正在运行朴素逐点对照（读一个写一个）…';
    // 让浏览器先绘制提示，再执行同步抖动循环
    setTimeout(function () {
      try {
        lab.runNaiveTwoPasses(S.adjust1Height, S.adjust2Height);
        stageMeta.textContent = '朴素对照完成（位置可能偏差/抖动），正在恢复批量定位…';
        lab.restoreBatched(S.adjust2Height);
        runAdjustment(S.adjust2Height);
        stageMeta.textContent = '朴素对照已结束，已恢复批量定位的正确结果';
      } finally {
        btn.disabled = false;
      }
    }, 30);
  });

  // 滑块拖动：rAF 批量定位（只写 transform）；松手/改变时出完整核验报告
  var rafPending = false;
  slider.addEventListener('input', function () {
    var h = Number(slider.value);
    readout.textContent = h + 'px';
    lab.setHeight(h);
    if (!rafPending) {
      rafPending = true;
      requestAnimationFrame(function () {
        rafPending = false;
        lab.positionAll();
      });
    }
  });
  slider.addEventListener('change', function () {
    runAdjustment(Number(slider.value));
  });

  // 滚动 / 窗口尺寸变化：rAF 合并后批量重定位
  var relayoutQueued = false;
  function scheduleRelayout() {
    if (relayoutQueued) return;
    relayoutQueued = true;
    requestAnimationFrame(function () {
      relayoutQueued = false;
      lab.positionAll();
    });
  }
  lab.stage.addEventListener('scroll', scheduleRelayout, { passive: true });
  globalThis.addEventListener('resize', scheduleRelayout);

  // 首屏：初始高度下做一次正式定位与核验
  runAdjustment(S.initialHeight);
  window.__demo = { runAdjustment: runAdjustment, renderReport: renderReport, lab: lab };
  window.__labReady = true;
})();
