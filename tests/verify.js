/*!
 * tests/verify.js — 浏览器内真实断言套件（被 tests/verify.html 加载）
 * 在同源 iframe 中驱动真实 index.html：
 *   - 直接对 #output-canvas 调用 getImageData 核验 RGBA
 *   - 独立包装输出上下文绘制方法，统计每次换原点的提交次数
 *   - 模拟读者操作输入框/滑块，核验 DOM 复核表
 * 结果写入 window.__VERIFY_RESULT__，供 tests/browser-check.mjs 读取。
 */
(function () {
  'use strict';

  var frame = document.getElementById('app-frame');
  var listEl = document.getElementById('test-results');
  var verdictEl = document.getElementById('test-verdict');
  var countsEl = document.getElementById('test-counts');

  var results = [];
  var passed = 0;
  var failed = 0;

  function record(name, ok, detail) {
    var item = { name: name, ok: !!ok, detail: detail == null ? '' : String(detail) };
    results.push(item);
    if (ok) passed++; else failed++;
    renderItem(item);
    countsEl.textContent = passed + ' passed / ' + results.length + ' total';
  }

  function renderItem(item) {
    var li = document.createElement('li');
    li.className = item.ok ? 'pass' : 'fail';
    var mark = document.createElement('span');
    mark.className = 'test-mark';
    mark.textContent = item.ok ? '✓' : '✗';
    var body = document.createElement('div');
    var title = document.createElement('div');
    title.textContent = item.name;
    body.appendChild(title);
    if (item.detail) {
      var d = document.createElement('div');
      d.className = 'test-detail';
      d.textContent = item.detail;
      body.appendChild(d);
    }
    li.appendChild(mark);
    li.appendChild(body);
    listEl.appendChild(li);
  }

  function assert(name, fn) {
    return Promise.resolve()
      .then(fn)
      .then(function (ret) {
        if (ret === false) throw new Error('断言返回 false');
        record(name, true);
      })
      .catch(function (err) {
        record(name, false, err && err.stack ? err.stack : String(err));
      });
  }

  function eq(actual, expected, msg) {
    var a = JSON.stringify(actual);
    var e = JSON.stringify(expected);
    if (a !== e) {
      throw new Error((msg || 'deep equal failed') + '\n  actual=' + a + '\n  expected=' + e);
    }
  }

  function waitFor(fn, timeoutMs) {
    var start = Date.now();
    return new Promise(function (resolve, reject) {
      (function poll() {
        var v;
        try { v = fn(); } catch (e) { v = undefined; }
        if (v) return resolve(v);
        if (Date.now() - start > timeoutMs) return reject(new Error('等待条件超时'));
        setTimeout(poll, 30);
      })();
    });
  }

  function finish() {
    var summary = {
      passed: passed, failed: failed, total: results.length,
      results: results,
      finishedAt: new Date().toISOString(),
      userAgent: navigator.userAgent
    };
    window.__VERIFY_RESULT__ = summary;
    verdictEl.textContent = failed === 0 ? '全部通过 (' + passed + '/' + results.length + ')' : '存在失败 (' + failed + ')';
    verdictEl.className = 'test-verdict ' + (failed === 0 ? 'pass' : 'fail');
    document.title = 'VERIFY ' + (failed === 0 ? 'PASS' : 'FAIL') + ' ' + passed + '/' + results.length;
    window.__VERIFY_DONE__ = summary;
  }

  var PAINT_METHODS = ['putImageData', 'drawImage', 'fillRect', 'strokeRect', 'fillText', 'strokeText'];

  waitFor(function () {
    var w = frame.contentWindow;
    return w && w.TileRoller && w.TileCore && w.TileRoller.ready;
  }, 15000)
    .then(function () { return frame.contentWindow.TileRoller.ready; })
    .then(runSuite)
    .catch(function (err) {
      record('被测页面在超时内完成初始化', false, err && err.stack ? err.stack : String(err));
      finish();
    });

  async function runSuite(TR) {
    var win = frame.contentWindow;
    var doc = frame.contentDocument;
    var Core = win.TileCore;
    var SAMPLE = [10, 40, 70, 100, 130, 160];

    // 1. 默认状态即公开样例（状态与 API 读回）
    await assert('默认状态为样例参数 ox=-2, oy=1, W=12, H=4, row=0', function () {
      eq(TR.getState().ox, -2);
      eq(TR.getState().oy, 1);
      eq(TR.getState().width, 12);
      eq(TR.getState().height, 4);
      eq(TR.getState().reds, SAMPLE);
    });

    await assert('样例：API 从画布读回首行前三红度 [160,100,130]（完整 RGBA）', function () {
      var row = TR.getRowRGBA(0);
      eq(row.slice(0, 3), [[160, 0, 0, 255], [100, 0, 0, 255], [130, 0, 0, 255]]);
      eq(row.map(function (p) { return p[0]; }).slice(0, 6), [160, 100, 130, 160, 100, 130]);
    });

    await assert('样例：测试代码直接对 #output-canvas 调 getImageData 复核', function () {
      var canvas = doc.getElementById('output-canvas');
      var ctx = canvas.getContext('2d');
      var d = ctx.getImageData(0, 0, canvas.width, 1).data;
      var reds = [d[0], d[4], d[8]];
      eq(reds, [160, 100, 130]);
      eq(canvas.width, 12);
      eq(canvas.height, 4);
      // Alpha 全部 255
      for (var x = 0; x < canvas.width; x++) eq(d[x * 4 + 3], 255);
    });

    await assert('样例：页面 JSON 读数与首三红度 DOM 文本已更新', function () {
      var json = JSON.parse(doc.getElementById('row-rgba-json').textContent);
      eq(json.length, 12);
      eq(json[0], [160, 0, 0, 255]);
      eq(doc.getElementById('first-three-reds').textContent.replace(/\s/g, ''), '[160,100,130]');
    });

    // 2. 核心映射的负坐标边界
    await assert('核心：(-3,0) 为整周期负平移，首行回到 [10,40,70]', function () {
      eq(Core.rowReds(SAMPLE, -3, 0, 0, 6), [10, 40, 70, 10, 40, 70]);
      eq(Core.tileCoord(0, 0, -3, 0), { col: 0, row: 0 });
    });

    await assert('核心：(0,-2) 为纵向整周期负平移', function () {
      eq(Core.rowReds(SAMPLE, 0, -2, 0, 3), [10, 40, 70]);
      eq(Core.rowReds(SAMPLE, 0, -2, 1, 3), [100, 130, 160]);
    });

    // 3. 宽度上限与规范化
    await assert('边界：宽度可设为 111，画布后备尺寸与整行长度均为 111', function () {
      TR.setWidth(111);
      eq(TR.getState().width, 111);
      eq(TR.outputCanvas.width, 111);
      eq(TR.getRowRGBA(0).length, 111);
      eq(doc.getElementById('width').max, '111');
    });

    await assert('边界：宽度 999 被夹到 111，宽度 0 被夹到 1', function () {
      TR.setWidth(999);
      eq(TR.getState().width, 111);
      eq(doc.getElementById('width').value, '111');
      TR.setWidth(0);
      eq(TR.getState().width, 1);
      eq(TR.outputCanvas.width, 1);
      TR.setWidth(111);
    });

    // 4. 多组原点下整帧画布字节与相位模型逐像素一致（含全部负坐标）
    await assert('全像素：6 组原点（含负坐标）× 111 宽整帧读回与模型完全一致', function () {
      var origins = [[-2, 1], [-1, -1], [-3, -2], [0, 0], [2, 3], [-111, -24]];
      for (var k = 0; k < origins.length; k++) {
        TR.setOrigin(origins[k][0], origins[k][1]);
        TR.setHeight(4);
        var frame = TR.getFrameRGBA(); // 真实 getImageData 后的普通数组
        var expected = Core.buildFrameBytes(SAMPLE, origins[k][0], origins[k][1], 111, 4);
        eq(frame.width, 111, 'frame width for ' + origins[k].join(','));
        eq(frame.height, 4);
        eq(frame.data.length, expected.length, 'byte length for ' + origins[k].join(','));
        var bad = -1;
        for (var i = 0; i < expected.length; i++) {
          if (frame.data[i] !== expected[i]) { bad = i; break; }
        }
        if (bad >= 0) {
          throw new Error('像素字节不一致 origin=' + origins[k].join(',') + ' byte#' + bad +
            ' canvas=' + frame.data[bad] + ' expected=' + expected[bad]);
        }
        var self = TR.getSelfCheck();
        if (!self.match) throw new Error('应用自检未通过: ' + JSON.stringify(self));
      }
    });

    // 5. 绘制操作预算：独立外层包装计数
    await assert('约束：每次换原点后输出画布绘制调用恰好 1 次（且为 putImageData）', function () {
      TR.setWidth(12);
      TR.setHeight(2);
      var ctx = TR.outputCtx;
      var counts = {};
      var originals = {};
      PAINT_METHODS.forEach(function (m) {
        counts[m] = 0;
        originals[m] = ctx[m];
        ctx[m] = function () { counts[m]++; return originals[m].apply(this, arguments); };
      });
      try {
        var budget = TR.setOrigin(7, -4); // 同步渲染
        var total = PAINT_METHODS.reduce(function (s, m) { return s + counts[m]; }, 0);
        eq(total, 1, '外层探针统计的绘制调用总数');
        eq(counts.putImageData, 1, '唯一绘制方法应为 putImageData');
        eq(budget.lastOriginChangeCalls, 1, '应用内探针的换原点批次计数');
      } finally {
        PAINT_METHODS.forEach(function (m) { ctx[m] = originals[m]; });
      }
    });

    await assert('约束：仅切换核验行（getImageData 读回）不产生任何输出绘制', function () {
      var ctx = TR.outputCtx;
      var counts = { putImageData: 0 };
      var origPut = ctx.putImageData;
      ctx.putImageData = function () { counts.putImageData++; return origPut.apply(this, arguments); };
      try {
        TR.setRow(1);
        TR.setRow(0);
        eq(counts.putImageData, 0);
      } finally {
        ctx.putImageData = origPut;
      }
    });

    await assert('约束：同一新原点连续 input+change 只提交 1 次绘制；同值重复事件 0 次', function () {
      TR.resetSample();
      var input = doc.getElementById('origin-x');
      var ctx = TR.outputCtx;
      var counts = {};
      var originals = {};
      PAINT_METHODS.forEach(function (m) {
        counts[m] = 0;
        originals[m] = ctx[m];
        ctx[m] = function () { counts[m]++; return originals[m].apply(this, arguments); };
      });
      try {
        input.value = '-5';
        input.dispatchEvent(new win.Event('input', { bubbles: true }));
        input.dispatchEvent(new win.Event('change', { bubbles: true }));
        var total = PAINT_METHODS.reduce(function (s, m) { return s + counts[m]; }, 0);
        eq(total, 1, 'input+change 连续事件的绘制总数');
        eq(counts.putImageData, 1, '应为唯一一次 putImageData');
        eq(TR.getState().ox, -5);

        counts.putImageData = 0;
        input.dispatchEvent(new win.Event('input', { bubbles: true }));
        input.dispatchEvent(new win.Event('change', { bubbles: true }));
        eq(counts.putImageData, 0, '原点值未变时重复事件不应触发绘制');
      } finally {
        PAINT_METHODS.forEach(function (m) { ctx[m] = originals[m]; });
      }
      TR.resetSample();
    });

    // 6. 模拟真实读者操作输入框事件
    await assert('交互：在 #origin-x 输入 3 并派发 input 事件后画布立即更新', function () {
      var input = doc.getElementById('origin-x');
      input.value = '3';
      input.dispatchEvent(new win.Event('input', { bubbles: true }));
      eq(TR.getState().ox, 3);
      var row = TR.getRowRGBA(0).map(function (p) { return p[0]; });
      eq(row.slice(0, 6), Core.rowReds(SAMPLE, 3, TR.getState().oy, 0, 6).slice(0, 6));
      eq(doc.getElementById('origin-x-range').value, '3');
    });

    await assert('交互：拖动 #origin-y-range 到 -2 后状态与画布同步', function () {
      // 先把 X 相位显式归零，避免与上一条用例的 ox=3（恰为整周期）耦合
      var xInput = doc.getElementById('origin-x');
      xInput.value = '0';
      xInput.dispatchEvent(new win.Event('input', { bubbles: true }));
      var range = doc.getElementById('origin-y-range');
      range.value = '-2';
      range.dispatchEvent(new win.Event('input', { bubbles: true }));
      eq(TR.getState().ox, 0);
      eq(TR.getState().oy, -2);
      eq(doc.getElementById('origin-y').value, '-2');
      // oy=-2 与 oy=0 同相位（周期 2），ox=0 为素材原始列序
      eq(TR.getRowRGBA(0).map(function (p) { return p[0]; }).slice(0, 3), [10, 40, 70]);
    });

    // 7. 逐像素复核表 DOM 与画布读回一致
    await assert('复核表：所选行渲染 W 张像素卡片，data-rgba 与画布读回一致', function () {
      TR.setOrigin(-2, 1);
      TR.setWidth(111);
      TR.setRow(0);
      var cards = doc.querySelectorAll('#row-pixels .pixel-card');
      eq(cards.length, 111);
      var row = TR.getRowRGBA(0);
      for (var x = 0; x < 111; x += 1) {
        var card = cards[x];
        eq(+card.dataset.x, x);
        eq(card.dataset.rgba, row[x].join(','), 'card x=' + x);
      }
      // 抽查样例前三张
      eq(cards[0].dataset.rgba, '160,0,0,255');
      eq(cards[1].dataset.rgba, '100,0,0,255');
      eq(cards[2].dataset.rgba, '130,0,0,255');

      // 整帧矩阵在 W=111,H=4 下渲染全部 444 个画布像素块，且宽矩阵可横向滚动而非裁剪
      var frameCells = doc.querySelectorAll('#frame-grid .frame-cell');
      eq(frameCells.length, 111 * TR.getState().height, 'frame-cell 数量');
      var grid = doc.getElementById('frame-grid');
      assertOk(getComputedStyle(grid).overflowX === 'auto', 'frame-grid overflow-x 应为 auto');
      assertOk(grid.scrollWidth > grid.clientWidth,
        '宽矩阵应可横向滚动 scrollWidth=' + grid.scrollWidth + ' clientWidth=' + grid.clientWidth);
    });

    await assert('检查器：点击第 0 张卡片后显示的读回值与期望一致', function () {
      var card = doc.querySelector('#row-pixels .pixel-card[data-x="0"]');
      card.click();
      var inspector = doc.getElementById('inspector');
      assertOk(inspector.textContent.indexOf('✓ 完全一致') >= 0, 'inspector match text missing: ' + inspector.textContent);
      assertOk(inspector.textContent.indexOf('160, 0, 0, 255') >= 0, 'inspector readback missing');
      var selected = doc.querySelector('#row-pixels .pixel-card.is-selected');
      assertOk(!!selected && selected.dataset.x === '0', 'selected card not highlighted');
    });

    // 8. 素材编辑与恢复
    await assert('素材编辑：把第 0 格红度改为 200 后素材画布与输出同步', function () {
      TR.resetSample();
      TR.setMaterialRed(0, 200);
      TR.setOrigin(0, 0);
      TR.setWidth(3);
      eq(TR.getRowRGBA(0).map(function (p) { return p[0]; }), [200, 40, 70]);
      var mctx = TR.materialCanvas.getContext('2d');
      var mr = mctx.getImageData(0, 0, 1, 1).data;
      eq([mr[0], mr[1], mr[2], mr[3]], [200, 0, 0, 255]);
      // 越界红度被夹到 255
      TR.setMaterialRed(1, 999);
      eq(TR.getState().reds[1], 255);
    });

    await assert('恢复：resetSample 后公开样例完全还原', function () {
      var state = TR.resetSample();
      eq(state.ox, -2); eq(state.oy, 1); eq(state.width, 12); eq(state.height, 4);
      eq(state.reds, SAMPLE);
      eq(TR.getRowRGBA(0).map(function (p) { return p[0]; }).slice(0, 3), [160, 100, 130]);
      eq(doc.getElementById('origin-x').value, '-2');
      eq(doc.getElementById('width').value, '12');
    });

    // 9. 性能（前端功能性能验证）
    await assert('性能：111×4 下 100 次“提交+读回”平均 < 5ms', function () {
      TR.setWidth(111);
      TR.setHeight(4);
      var b = TR.benchmark(100);
      assertOk(b.avgMs < 5, 'avgMs=' + b.avgMs.toFixed(3) + ' total=' + b.totalMs.toFixed(1));
    });

    await assert('性能：50 次完整换原点（含 DOM 复核表重建，W=111）总耗时 < 2000ms', function () {
      var t0 = performance.now();
      for (var i = 0; i < 50; i++) {
        TR.setOrigin((i % 13) - 6, (i % 5) - 2);
      }
      var ms = performance.now() - t0;
      assertOk(ms < 2000, 'full setOrigin x50 took ' + ms.toFixed(1) + 'ms');
      TR.resetSample();
    });

    // 10. 错误横幅保持隐藏
    await assert('页面无初始化错误横幅', function () {
      var banner = doc.getElementById('error-banner');
      assertOk(banner && banner.hidden === true, 'error banner visible: ' + (banner ? banner.textContent : 'missing'));
    });

    finish();
  }

  function assertOk(cond, msg) {
    if (!cond) throw new Error(msg || 'assertOk failed');
  }
})();
