/*!
 * tests/tests.js —— 零依赖测试套件（在 tests/tests.html 中由真实浏览器执行）
 *
 * 分三部分：
 *   A. PopoverEngine.computeTop / computeLeft 纯规则测试（正常值 + 边界值，期望手写）
 *   B. createLab() 真实 DOM 集成：32 触发点 × 多次容器高度调整，
 *      期望顶边由本文件内独立参考公式计算，与实际 getBoundingClientRect().top 比，容差 1px
 *   C. 批量调度结构、点击交互、朴素对照的几何正确性与恢复
 *
 * 结束时写入 window.__TEST_REPORT__，供 scripts/run-browser-tests.mjs 读取。
 */
(function () {
  'use strict';

  // 若套件主体在写报告前发生未捕获异常，也产出机器可读报告，便于 CDP 验证器定位
  window.addEventListener('error', function (ev) {
    if (!window.__TEST_REPORT__) {
      window.__TEST_REPORT__ = {
        finishedAt: new Date().toISOString(), ok: false, total: 0, passed: 0, failed: 1,
        fatal: '未捕获页面错误: ' + (ev.message || String(ev.error || ev)),
        cases: [], integration: []
      };
    }
  });

  var E = window.PopoverEngine;
  var LabFactory = window.PopoverLab;

  var cases = [];
  var currentSuite = '';
  var integrationRecords = [];

  function suite(name, fn) { currentSuite = name; fn(); }
  function test(name, fn) {
    var rec = { suite: currentSuite, name: name, ok: false, error: null };
    try { fn(); rec.ok = true; }
    catch (e) {
      rec.error = (e && e.message) ? e.message : String(e);
      rec.stack = (e && e.stack) ? String(e.stack).split('\n').slice(0, 4).join('\n') : null;
    }
    cases.push(rec);
  }
  function assert(cond, msg) { if (!cond) throw new Error(msg || '断言失败'); }
  function eq(actual, expected, msg) {
    if (actual !== expected) {
      throw new Error((msg || '相等断言失败') + '：期望 ' + JSON.stringify(expected) + '，实际 ' + JSON.stringify(actual));
    }
  }
  function approx(actual, expected, eps, msg) {
    if (Math.abs(actual - expected) > eps) {
      throw new Error((msg || '近似断言失败') + '：期望 ' + expected + ' ± ' + eps + '，实际 ' + actual +
        '，偏差 ' + Math.abs(actual - expected));
    }
  }

  /**
   * 测试侧独立参考实现：按题面三条规则显式重写一遍（不调用 Engine.computeTop）。
   * 返回未取整的期望顶边与分支。
   */
  function referenceTop(o) {
    var gap = o.gap || 0;
    var h = o.popoverHeight;
    var belowTop = o.triggerBottom + gap;
    if (belowTop + h <= o.containerBottom) return { top: belowTop, placement: 'below' };
    var aboveTop = o.triggerTop - gap - h;
    if (aboveTop >= o.containerTop) return { top: aboveTop, placement: 'above' };
    var minTop = o.containerTop;
    var maxTop = Math.max(o.containerTop, o.containerBottom - h);
    return { top: Math.min(Math.max(aboveTop, minTop), maxTop), placement: 'clamped' };
  }

  /* ================= A. 纯规则单元测试 ================= */

  suite('A. 纯定位规则（正常 + 边界）', function () {
    var C = { containerTop: 0, containerBottom: 500 };

    test('A1 下方空间充足：顶边紧贴触发点下沿（top=triggerBottom）', function () {
      var r = E.computeTop({ triggerTop: 100, triggerBottom: 130, popoverHeight: 100,
        containerTop: 0, containerBottom: 500 });
      eq(r.placement, 'below', '分支应为 below');
      eq(r.top, 130, '顶边应等于触发点底边 130');
    });

    test('A2 边界：下方恰好放下（triggerBottom + h === containerBottom）仍走下方紧贴', function () {
      var r = E.computeTop({ triggerTop: 370, triggerBottom: 400, popoverHeight: 100,
        containerTop: 0, containerBottom: 500 });
      eq(r.placement, 'below', '等号边界应判为放得下');
      eq(r.top, 400);
    });

    test('A3 边界：下方仅差 1px 放不下 → 优先向上翻转，紧贴触发点上沿', function () {
      var r = E.computeTop({ triggerTop: 371, triggerBottom: 401, popoverHeight: 100,
        containerTop: 0, containerBottom: 500 });
      eq(r.placement, 'above');
      eq(r.top, 271, '应为 triggerTop - h = 371 - 100 = 271');
    });

    test('A4 边界：上方恰好放下（triggerTop - h === containerTop）走翻转且顶边=容器顶', function () {
      var r = E.computeTop({ triggerTop: 420, triggerBottom: 450, popoverHeight: 420,
        containerTop: 0, containerBottom: 500 });
      eq(r.placement, 'above');
      eq(r.top, 0);
    });

    test('A5 上下都放不下：翻转目标被钳制到可见区顶边（clamped → containerTop）', function () {
      var r = E.computeTop({ triggerTop: 200, triggerBottom: 230, popoverHeight: 280,
        containerTop: 0, containerBottom: 500 });
      eq(r.placement, 'clamped');
      eq(r.top, 0, '钳制后顶边应为容器可见区顶 0');
    });

    test('A6 边界：浮层比整个可见区还高（h=600 > 容器 500）仍安全钳制，不产生 NaN/负顶', function () {
      var r = E.computeTop({ triggerTop: 200, triggerBottom: 230, popoverHeight: 600,
        containerTop: 0, containerBottom: 500 });
      eq(r.placement, 'clamped');
      eq(r.top, 0);
      assert(isFinite(r.top), 'top 必须是有限数');
    });

    test('A7 非零间距 gap=6：下方紧贴时顶边 = triggerBottom + gap', function () {
      var r = E.computeTop({ triggerTop: 100, triggerBottom: 130, popoverHeight: 100,
        containerTop: 0, containerBottom: 500, gap: 6 });
      eq(r.placement, 'below');
      eq(r.top, 136);
    });

    test('A8 非零间距 gap=6：翻转恰好贴住容器顶的等号边界', function () {
      var r = E.computeTop({ triggerTop: 426, triggerBottom: 456, popoverHeight: 420,
        containerTop: 0, containerBottom: 500, gap: 6 });
      eq(r.placement, 'above');
      eq(r.top, 0, '426 - 6 - 420 = 0');
    });

    test('A9 容器自身有视口偏移（containerTop=120, bottom=620）时坐标一致', function () {
      var r = E.computeTop({ triggerTop: 180, triggerBottom: 210, popoverHeight: 80,
        containerTop: 120, containerBottom: 620 });
      eq(r.placement, 'below');
      eq(r.top, 210, '使用视口绝对坐标，不应减去 containerTop');
      var flip = E.computeTop({ triggerTop: 600, triggerBottom: 630, popoverHeight: 400,
        containerTop: 120, containerBottom: 620 });
      eq(flip.placement, 'above');
      eq(flip.top, 200, '600 - 400 = 200');
    });

    test('A10 横向对齐：左边对齐触发点并钳制在容器内（含右侧溢出与左侧溢出）', function () {
      var base = { popoverWidth: 224, containerLeft: 100, containerRight: 1060, margin: 8 };
      eq(E.computeLeft({ triggerLeft: 300, ...base }), 300, '常规左对齐');
      eq(E.computeLeft({ triggerLeft: 1000, ...base }), 828, '右侧溢出钳到 right-w-margin=828');
      eq(E.computeLeft({ triggerLeft: 40, ...base }), 108, '左侧溢出钳到 left+margin=108');
    });

    test('A11 合成输入不变量：恰好 32 个高度且两两不同，范围 40..195', function () {
      var h = E.POPOVER_HEIGHTS;
      eq(h.length, 32, '数量为 32');
      var uniq = {};
      h.forEach(function (v) { uniq[v] = true; });
      eq(Object.keys(uniq).length, 32, '32 个高度互不相同');
      eq(Math.min.apply(null, h), 40);
      eq(Math.max.apply(null, h), 195);
    });

    test('A12 随机化交叉验证：2000 组合成矩形下引擎与测试参考公式完全一致', function () {
      // 确定性伪随机（LCG），保证测试可复现
      var seed = 20261209;
      function rnd() { seed = (seed * 1664525 + 1013904223) % 4294967296; return seed / 4294967296; }
      for (var n = 0; n < 2000; n++) {
        var cTop = Math.round(rnd() * 200);
        var cH = 160 + Math.round(rnd() * 600);
        var cBottom = cTop + cH;
        var tH = 24 + Math.round(rnd() * 20);
        var tTop = cTop + Math.round(rnd() * Math.max(1, cH - tH));
        var tBottom = tTop + tH;
        var hgt = 20 + Math.round(rnd() * 400);
        var input = { triggerTop: tTop, triggerBottom: tBottom, popoverHeight: hgt,
          containerTop: cTop, containerBottom: cBottom };
        var a = E.computeTop(input);
        var b = referenceTop(input);
        eq(a.placement, b.placement, '第 ' + n + ' 组分支不一致 ' + JSON.stringify(input));
        approx(a.top, b.top, 1e-9, '第 ' + n + ' 组顶边不一致');
      }
    });
  });

  /* ================= B. 真实 DOM 集成测试 ================= */

  var fixtureHost = document.getElementById('fixture-host');
  document.getElementById('scenario-heights').textContent =
    E.SCENARIO.initialHeight + ' → ' + E.SCENARIO.adjust1Height + ' → ' + E.SCENARIO.adjust2Height + 'px';

  var lab = LabFactory.createLab(fixtureHost, { initialHeight: E.SCENARIO.initialHeight });
  window.__testLab = lab;

  /** 对当前 lab 状态逐项独立核验，返回统计 */
  function checkAllTops(h, label) {
    var record = lab.adjustTo(h); // 真实执行：改高度 + 批量定位 + 自检
    var sr = lab.stage.getBoundingClientRect();
    var failures = [];
    var counts = { below: 0, above: 0, clamped: 0 };
    var maxErr = 0;
    var detailRows = [];

    for (var i = 0; i < lab.items.length; i++) {
      var it = lab.items[i];
      var tr = it.trigger.getBoundingClientRect();
      var pr = it.popover.getBoundingClientRect();
      var hgt = it.popover.offsetHeight;
      var exp = referenceTop({
        triggerTop: tr.top, triggerBottom: tr.bottom, popoverHeight: hgt,
        containerTop: sr.top, containerBottom: sr.bottom
      });
      counts[exp.placement]++;
      var err = Math.abs(pr.top - exp.top);
      if (err > maxErr) maxErr = err;
      if (err > 1) {
        failures.push({ index: i, edge: it.edge, expected: exp.top, actual: pr.top, error: err,
          placement: exp.placement });
      }
      // 引擎写入的 data-expected-top 也应与参考值相差 ≤1（取整写入）
      var attrTop = Number(it.popover.getAttribute('data-expected-top'));
      if (Math.abs(attrTop - exp.top) > 1) {
        failures.push({ index: i, kind: 'attr', expected: exp.top, attr: attrTop });
      }
      detailRows.push({ i: i, edge: it.edge, h: hgt, exp: exp.top, actual: pr.top,
        err: err, placement: exp.placement });
    }
    integrationRecords.push({ label: label, height: h, counts: counts, maxErr: maxErr,
      failures: failures, rows: detailRows });
    return { record: record, counts: counts, maxErr: maxErr, failures: failures };
  }

  suite('B. 真实 DOM：32 触发点两次高度调整（题面验收）', function () {
    test('B0 场景装配：恰好 32 个触发点、32 个浮层、高度集合与合成输入一致', function () {
      eq(lab.items.length, 32);
      eq(lab.stage.querySelectorAll('.lab-trigger').length, 32);
      eq(lab.layer.querySelectorAll('.lab-pop').length, 32);
      var heights = lab.items.map(function (it) { return it.popover.offsetHeight; });
      var uniq = {};
      heights.forEach(function (h) { uniq[h] = true; });
      eq(Object.keys(uniq).length, 32, '实测浮层高度 32 个互不相同');
      // 滚动容器确实可滚动：内容高度 > 任意场景容器高度
      assert(lab.content.scrollHeight > 1100, '滚动内容应高于 1100px，实际 ' + lab.content.scrollHeight);
      assert(lab.stage.scrollHeight > lab.stage.clientHeight, '容器应处于可滚动状态');
    });

    test('B1 首屏初始高度 640：32 个浮层顶边全部符合独立期望（误差 ≤1px）', function () {
      var r = checkAllTops(E.SCENARIO.initialHeight, '初始 640');
      eq(r.failures.length, 0, '超差项：' + JSON.stringify(r.failures.slice(0, 5)));
      assert(r.maxErr <= 1, '最大误差 ' + r.maxErr);
      eq(lab.reports.length, 1);
    });

    test('B2 第一次改变容器高度 → 520px：逐项检查 32 个浮层顶边，误差 ≤1px', function () {
      var r = checkAllTops(E.SCENARIO.adjust1Height, '第一次调整 520');
      eq(r.failures.length, 0, '超差项：' + JSON.stringify(r.failures.slice(0, 5)));
      assert(r.maxErr <= 1, '最大误差 ' + r.maxErr);
      // 520 高时所有浮层都应能在某一侧完整放下（无钳制），下/上翻转两类都出现
      eq(r.counts.clamped, 0, '520 场景不应出现钳制，实际 ' + JSON.stringify(r.counts));
      assert(r.counts.below >= 10, '上缘 16 点应多为下方紧贴，实际 below=' + r.counts.below);
      assert(r.counts.above >= 10, '下缘 16 点应多为向上翻转，实际 above=' + r.counts.above);
    });

    test('B3 第二次改变容器高度 → 200px：逐项检查 32 个浮层顶边，误差 ≤1px；三条规则均被触发', function () {
      var r = checkAllTops(E.SCENARIO.adjust2Height, '第二次调整 200');
      eq(r.failures.length, 0, '超差项：' + JSON.stringify(r.failures.slice(0, 5)));
      assert(r.maxErr <= 1, '最大误差 ' + r.maxErr);
      assert(r.counts.below >= 10, '上缘矮浮层仍应下方紧贴，counts=' + JSON.stringify(r.counts));
      assert(r.counts.above >= 1, '中等高度下缘浮层应向上翻转，counts=' + JSON.stringify(r.counts));
      assert(r.counts.clamped >= 1, '高浮层上下都放不下应被钳制，counts=' + JSON.stringify(r.counts));
      // 钳制项的浮层顶边必须落在容器可见区内（顶边 ≈ 容器顶，误差 ≤1）
      var sr = lab.stage.getBoundingClientRect();
      var clampedRows = integrationRecords[integrationRecords.length - 1].rows
        .filter(function (row) { return row.placement === 'clamped'; });
      assert(clampedRows.length >= 1);
      clampedRows.forEach(function (row) {
        assert(Math.abs(row.actual - sr.top) <= 1,
          '钳制项 #' + (row.i + 1) + ' 顶边 ' + row.actual + ' 应贴容器顶 ' + sr.top);
      });
    });

    test('B4 边界高度 160px（小于最高浮层 195px）：超高浮层安全钳制且全部顶边达标', function () {
      var r = checkAllTops(160, '边界 160');
      eq(r.failures.length, 0, '超差项：' + JSON.stringify(r.failures.slice(0, 5)));
      assert(r.maxErr <= 1, '最大误差 ' + r.maxErr);
      var sr = lab.stage.getBoundingClientRect();
      var tallest = lab.items[31].popover.getBoundingClientRect();
      approx(tallest.top, sr.top, 1, '最高浮层（195）在 160 容器中应钳制到容器顶');
    });

    test('B5 最大高度 760px 与反复切换 200↔520 三次：结果稳定、无累积漂移', function () {
      var r760 = checkAllTops(760, '最大 760');
      eq(r760.failures.length, 0, '760 超差：' + JSON.stringify(r760.failures.slice(0, 5)));

      var snapshot200 = {};
      checkAllTops(200, '切换 200-a');
      lab.items.forEach(function (it) {
        snapshot200[it.index] = it.popover.getBoundingClientRect().top;
      });
      checkAllTops(520, '切换 520-a');
      checkAllTops(200, '切换 200-b');
      var drift = 0;
      lab.items.forEach(function (it, i) {
        drift = Math.max(drift, Math.abs(it.popover.getBoundingClientRect().top - snapshot200[i]));
      });
      assert(drift <= 1, '同高度重复定位顶边漂移 ' + drift + 'px');
    });

    test('B6 滚动容器滚动后再定位：浮层跟随触发点真实矩形，顶边仍满足规则', function () {
      lab.setHeight(520);
      lab.stage.scrollTop = 320; // 真实滚动
      lab.positionAll();
      var sr = lab.stage.getBoundingClientRect();
      var bad = [];
      lab.items.forEach(function (it) {
        var tr = it.trigger.getBoundingClientRect();
        var pr = it.popover.getBoundingClientRect();
        var exp = referenceTop({ triggerTop: tr.top, triggerBottom: tr.bottom,
          popoverHeight: it.popover.offsetHeight, containerTop: sr.top, containerBottom: sr.bottom });
        if (Math.abs(pr.top - exp.top) > 1) bad.push({ i: it.index, err: Math.abs(pr.top - exp.top) });
      });
      eq(bad.length, 0, '滚动后超差：' + JSON.stringify(bad.slice(0, 5)));
      lab.stage.scrollTop = 0;
      lab.adjustTo(200); // 恢复到第二次调整后的标准状态
    });
  });

  /* ================= C. 调度 / 交互 / 对照 ================= */

  suite('C. 批量调度、交互与朴素对照', function () {
    test('C1 批量定位单轮结构：1 个读取批次、32 行计划、仅写 transform/可见性/data 属性', function () {
      var plan = lab.positionAll();
      eq(plan.readPhaseBatches, 1, 'read 阶段应只有 1 个批次');
      eq(plan.rows.length, 32);
      eq(plan.geometryReads, 32 * 3 + 1);
      eq(plan.styleWrites, 32 * 3);
      lab.items.forEach(function (it) {
        var t = it.popover.style.transform;
        assert(/^translate3d\(-?\d+px,-?\d+px,0\)$/.test(t), 'transform 应为整数 translate3d：' + t);
        eq(it.popover.style.visibility, 'visible');
      });
    });

    test('C2 点击触发点：对应浮层与按钮加 is-active，其余取消', function () {
      var target = lab.items[7];
      target.trigger.click();
      assert(target.popover.classList.contains('is-active'), '对应浮层应高亮');
      assert(target.trigger.classList.contains('is-active'), '触发按钮应高亮');
      lab.items.forEach(function (it, i) {
        if (i !== 7) {
          assert(!it.popover.classList.contains('is-active'), '其他浮层不应高亮 #' + i);
          assert(!it.trigger.classList.contains('is-active'), '其他按钮不应高亮 #' + i);
        }
      });
      target.trigger.click(); // 再次点击会清除后重新高亮自身（实现为单选）
      assert(target.popover.classList.contains('is-active'));
    });

    test('C3 朴素逐点实现几何同样正确（证明 43 次布局是性能问题而非位置错误）', function () {
      lab.runNaiveTwoPasses(E.SCENARIO.adjust1Height, E.SCENARIO.adjust2Height);
      // 朴素两轮结束在 200px、top/left 布局属性定位
      var sr = lab.stage.getBoundingClientRect();
      var bad = [];
      lab.items.forEach(function (it) {
        var tr = it.trigger.getBoundingClientRect();
        var pr = it.popover.getBoundingClientRect();
        var exp = referenceTop({ triggerTop: tr.top, triggerBottom: tr.bottom,
          popoverHeight: it.popover.offsetHeight, containerTop: sr.top, containerBottom: sr.bottom });
        if (Math.abs(pr.top - exp.top) > 1) bad.push({ i: it.index, exp: exp.top, act: pr.top });
      });
      eq(bad.length, 0, '朴素实现顶边超差：' + JSON.stringify(bad.slice(0, 5)));
    });

    test('C4 朴素对照后恢复批量定位：清除 top/left 并重新 transform，32 项重新达标', function () {
      lab.restoreBatched(E.SCENARIO.adjust2Height);
      var r = checkAllTops(E.SCENARIO.adjust2Height, '恢复批量 200');
      eq(r.failures.length, 0, '恢复后超差：' + JSON.stringify(r.failures.slice(0, 5)));
      lab.items.forEach(function (it) {
        eq(it.popover.style.top, '', '内联 top 应已清除');
        eq(it.popover.style.left, '', '内联 left 应已清除');
      });
    });
  });

  /* ================= 渲染结果 + 输出报告 ================= */

  function render() {
    var unitBox = document.getElementById('unit-results');
    var schedBox = document.getElementById('scheduler-results');
    var integBox = document.getElementById('integration-results');

    function caseHtml(rec) {
      return '<div class="test-case test-case--' + (rec.ok ? 'pass' : 'fail') + '">' +
        '<div class="test-case__head"><span class="test-case__mark">' + (rec.ok ? '✓' : '✗') +
        '</span><span class="test-case__name">' + escapeHtml(rec.name) + '</span></div>' +
        (rec.ok ? '' : '<div class="test-case__detail">' + escapeHtml(rec.error || '失败') +
          (rec.stack ? '\n' + escapeHtml(rec.stack) : '') + '</div>') + '</div>';
    }
    function escapeHtml(s) {
      return String(s).replace(/[&<>"']/g, function (c) {
        return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
      });
    }

    cases.forEach(function (rec) {
      var html = caseHtml(rec);
      if (rec.suite.indexOf('A.') === 0) unitBox.insertAdjacentHTML('beforeend', html);
      else if (rec.suite.indexOf('C.') === 0) schedBox.insertAdjacentHTML('beforeend', html);
    });

    var chips = integrationRecords.map(function (r) {
      var ok = r.failures.length === 0 && r.maxErr <= 1;
      return '<span class="integration-chip ' + (ok ? 'is-pass' : 'is-fail') + '">' +
        escapeHtml(r.label) + ' · 最大 Δ ' + r.maxErr.toFixed(2) + 'px · ' +
        '下' + r.counts.below + '/翻' + r.counts.above + '/钳' + r.counts.clamped +
        (ok ? ' · PASS' : ' · FAIL ' + r.failures.length) + '</span>';
    }).join('');
    integBox.innerHTML = '<div class="integration-summary">' + chips + '</div>' +
      '<table class="edge-case-table"><thead><tr><th>高度</th><th>项数</th>' +
      '<th style="text-align:right">最大顶边误差</th><th>分支分布(下/上/钳)</th><th>结论</th></tr></thead><tbody>' +
      integrationRecords.map(function (r) {
        var ok = r.failures.length === 0 && r.maxErr <= 1;
        return '<tr><td>' + r.height + 'px</td><td>' + (r.rows.length || 32) + '</td>' +
          '<td class="num">' + r.maxErr.toFixed(2) + 'px</td>' +
          '<td>' + r.counts.below + ' / ' + r.counts.above + ' / ' + r.counts.clamped + '</td>' +
          '<td>' + (ok ? '<span class="cell-ok">全部 ≤1px</span>'
                      : '<span class="cell-bad">' + r.failures.length + ' 项超差</span>') + '</td></tr>';
      }).join('') + '</tbody></table>';

    var failed = cases.filter(function (c) { return !c.ok; }).length;
    var passed = cases.length - failed;
    var banner = document.getElementById('test-banner');
    var stat = document.getElementById('test-stat');
    banner.textContent = failed === 0 ? '全部通过 ' + passed + '/' + cases.length : '存在失败 ' + failed + '/' + cases.length;
    banner.className = 'test-banner ' + (failed === 0 ? 'test-banner--pass' : 'test-banner--fail');
    stat.textContent = '纯规则 + 真实 DOM 集成共 ' + cases.length + ' 个用例；集成核验轮次 ' +
      integrationRecords.length + '（每轮 32 项）';

    window.__TEST_REPORT__ = {
      finishedAt: new Date().toISOString(),
      total: cases.length,
      passed: passed,
      failed: failed,
      ok: failed === 0,
      cases: cases.map(function (c) {
        return { suite: c.suite, name: c.name, ok: c.ok, error: c.error };
      }),
      integration: integrationRecords.map(function (r) {
        return { label: r.label, height: r.height, counts: r.counts, maxAbsError: r.maxErr,
          failureCount: r.failures.length, failures: r.failures.slice(0, 10) };
      })
    };
  }

  try {
    render();
  } catch (fatal) {
    window.__TEST_REPORT__ = {
      finishedAt: new Date().toISOString(), ok: false, total: 0, passed: 0, failed: 1,
      fatal: String(fatal && fatal.stack || fatal), cases: [], integration: []
    };
    var banner = document.getElementById('test-banner');
    if (banner) { banner.textContent = '测试套件自身异常'; banner.className = 'test-banner test-banner--fail'; }
  }
})();
