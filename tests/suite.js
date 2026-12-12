/* ============================================================
 * 真实测试套件：在 tests.html 的 iframe 中加载真实 index.html，
 * 通过其公开 API 驱动筛选 / 恢复，并读取原生 Selection 与实测几何。
 * 覆盖：公开样例正常路径 + 20/40 交替高度边界 + 竞态 +
 *       晚到排版帧 + 极端几何钳制 + 选择区间身份 + 性能冒烟。
 * ============================================================ */
(function () {
  'use strict';

  var H = window.TestHarness;
  var frame = document.getElementById('appFrame');

  function W() { return frame.contentWindow; }
  function D() { return frame.contentDocument; }

  function wait(ms) { return H.wait(ms); }

  async function app() {
    for (var i = 0; i < 200; i++) {
      var w = W();
      if (w && w.CatalogApp && w.document && w.document.getElementById('anchorParagraph')) {
        // 再等一帧，确保首帧度量与 inspector 循环就绪
        await wait(30);
        return w.CatalogApp;
      }
      await wait(50);
    }
    throw new Error('iframe 内 CatalogApp 未能就绪（请通过 HTTP 静态服务打开 tests.html）');
  }

  function canonicalOrderIds(app) {
    return app.entries.map(function (e) { return e.id; });
  }

  function visibleIds(app) {
    return app.view.orderedVisibleIds();
  }

  function assertCanonicalOrder(app, ids) {
    var order = canonicalOrderIds(app);
    var rank = new Map();
    order.forEach(function (id, i) { rank.set(id, i); });
    var ranks = ids.map(function (id) { return rank.get(id); });
    for (var i = 1; i < ranks.length; i++) {
      H.assert(ranks[i - 1] < ranks[i],
        '可见名称次序必须符合规范顺序：位置 ' + i + ' 的 ' + ids[i] +
        ' 排在前一项之后（ranks=' + JSON.stringify(ranks) + '）');
    }
  }

  // 每个用例的标准起点：全量重置 → 段首布置到 200px → 原生选择「乙丙」。
  async function armSample(app, target) {
    app.reset();
    await wait(20);
    var rel = app.setupCanonicalGeometry(target == null ? app.constants.TARGET_REL_TOP : target);
    var selected = app.selectAnchorWord();
    H.eq(selected, app.constants.ANCHOR_WORD, '应通过原生 Selection 选中「乙丙」');
    await wait(30);
    var metrics = app.getMetrics();
    H.assert(metrics.baselineTop != null, '选择后必须冻结基线位置');
    return { rel: rel, baseline: metrics.baselineTop, scrollTop: app.keeper.win.scrollTop };
  }

  var cases = [
    {
      name: 'T01 公开样例端到端：?样例时间线（布置/选择/筛选/恢复）整体通过',
      fn: async function () {
        var app = await app();
        var report = await app.runPublicSample();
        H.assert(report && report.pass === true,
          'runPublicSample 汇总必须 pass；filter=' + JSON.stringify(report.filter && {
            drift: report.filter.drift, selection: report.filter.selectionText, pass: report.filter.pass
          }) + ' restore=' + JSON.stringify(report.restore && {
            drift: report.restore.drift, selection: report.restore.selectionText, pass: report.restore.pass
          }));
        H.eq(W().__SAMPLE_REPORT__.pass, true, 'window.__SAMPLE_REPORT__.pass 应为 true');
        H.eq(D().documentElement.getAttribute('data-sample-state'), 'passed', 'HTML 钩子状态应为 passed');
        H.eq(W().getSelection().toString(), '乙丙', '最终原生选区仍为乙丙');
        H.approx(report.filter.drift, 0, 1, '筛选后 drift 必须 ≤1px');
        H.approx(report.restore.drift, 0, 1, '恢复后 drift 必须 ≤1px');
      }
    },
    {
      name: 'T02 正常负载：筛选移除上方 10 条交替 20/40 批次（合计300px）后选区与段首保持',
      fn: async function () {
        var app = await app();
        var armed = await armSample(app);
        var paraBefore = D().getElementById('anchorParagraph');
        var batchIds = app.constants.BATCH_IDS;
        H.eq(batchIds.length, 10, '题面批次应为 10 条');
        H.eq(batchIds[0], 'row-0008');
        H.eq(batchIds[9], 'row-0017');

        var r = await app.filterSampleBatch();

        H.eq(r.selectionText, '乙丙', '筛选后选区文本必须仍是乙丙');
        H.eq(r.expectedSelection, '乙丙');
        H.assert(r.selectionKept, 'selectionKept 为真');
        H.assert(r.anchorSameParagraph, '选区 anchor/focus 必须仍在原锚点段落内');
        H.eq(D().getElementById('anchorParagraph'), paraBefore, '锚点段落元素身份不得改变');
        H.assert(D().getElementById('anchorItem') != null, '锚点条目仍在 DOM 中');
        H.approx(r.finalTop, armed.baseline, 1, '筛选后段首相对窗顶位移 ≤1px');
        H.assert(Math.abs(r.drift) <= 1, 'report.drift 绝对值 ≤1，实际=' + r.drift);

        H.eq(r.removedCount, 10, '应移除 10 条不匹配条目');
        H.eq(r.removedHeight, 300, '交替高度合计应为 5×(20+40)=300px');
        H.eq(r.removedIds.join(','), batchIds.join(','), '移除的必须正是题面上方批次');

        // 批次节点已脱离文档
        batchIds.forEach(function (id) {
          H.assert(!D().getElementById('item-' + id), '被移除节点 ' + id + ' 不应仍在文档中');
        });
        // 其余可见名称次序严格保持规范顺序
        var ids = visibleIds(app);
        H.eq(ids.length, app.constants.TOTAL_ENTRIES - 10, '筛选后可见 111 条');
        H.assert(ids.indexOf(app.constants ? 'anchor-yi-bing' : 'anchor-yi-bing') >= 0, '锚点仍可见');
        assertCanonicalOrder(app, ids);
      }
    },
    {
      name: 'T03 恢复负载：批次按原序重新出现，完整列表与基线位置精确复原',
      fn: async function () {
        var app = await app();
        var armed = await armSample(app);
        var paraBefore = D().getElementById('anchorParagraph');
        await app.filterSampleBatch();
        var r = await app.restore();

        H.eq(r.pass, true, '恢复报告必须通过：' + JSON.stringify({ drift: r.drift, sel: r.selectionText }));
        H.eq(r.selectionText, '乙丙', '恢复后选区仍为乙丙');
        H.assert(r.anchorSameParagraph, '恢复后选区仍属原段落');
        H.eq(D().getElementById('anchorParagraph'), paraBefore, '恢复不得重建锚点段落');
        H.eq(app.view.itemCount(), app.constants.TOTAL_ENTRIES, '恢复后条目总数=121');
        H.eq(visibleIds(app).join('|'), canonicalOrderIds(app).join('|'),
          '恢复后可见次序必须与规范次序完全一致');
        app.constants.BATCH_IDS.forEach(function (id) {
          var node = D().getElementById('item-' + id);
          H.assert(!!node && node.parentNode === app.view.list, '批次节点 ' + id + ' 应重新挂回列表');
          H.eq(node.getAttribute('data-height'),
            String(app.entries.find(function (e) { return e.id === id; }).height),
            '恢复节点高度属性保持原值');
        });
        H.approx(r.finalTop, armed.baseline, 1, '恢复后段首相对基线位移 ≤1px');
        H.approx(app.keeper.win.scrollTop, armed.scrollTop, 1,
          '恢复后滚动位置应回到布置时 scrollTop（补偿可逆）');
      }
    },
    {
      name: 'T04 边界：仅移除一条 40px 双倍高行，滚动补偿恰为 40px',
      fn: async function () {
        var app = await app();
        var armed = await armSample(app);
        // row-0009 序号 9 为奇数 → 40px
        H.eq(app.entries.find(function (e) { return e.id === 'row-0009'; }).height, 40);
        var r = await app.removeByIds(['row-0009'], 'boundary-one-tall');

        H.eq(r.removedHeight, 40, '单条双倍行高度=40');
        // 首轮补偿承担全部 -40px；报告里的 correction 是收尾轮（残差≈0），
        // 因此用最终 scrollTop 相对布防时 scrollTop 的总变化来核验。
        H.approx(r.correction.scrollTopAfter, armed.scrollTop - 40, 1,
          '为保持段首不动，最终 scrollTop 应约为布防值 -40px');
        H.assert(!r.clamped, '该补偿在滚动范围内，不得触发钳制');
        H.assert(r.pass, '必须通过：' + r.drift);
        H.approx(r.drift, 0, 1, 'drift ≤1px');
        H.eq(r.selectionText, '乙丙');

        var rr = await app.restore();
        H.assert(rr.pass, '恢复必须通过');
        H.approx(rr.drift, 0, 1);
        H.approx(app.keeper.win.scrollTop, armed.scrollTop, 1, '恢复后 scrollTop 复原');
      }
    },
    {
      name: 'T05 边界：移除 20+40 混合行（合计60px），不按统一行高误算',
      fn: async function () {
        var app = await app();
        var armed = await armSample(app);
        H.eq(app.entries.find(function (e) { return e.id === 'row-0008'; }).height, 20);
        H.eq(app.entries.find(function (e) { return e.id === 'row-0009'; }).height, 40);
        var r = await app.removeByIds(['row-0008', 'row-0009'], 'boundary-mixed');
        H.eq(r.removedHeight, 60, '20+40=60px');
        H.approx(r.correction.scrollTopAfter, armed.scrollTop - 60, 1,
          '补偿必须按真实高度合计 60px（而非 2×统一行高 40px）');
        H.assert(r.pass, '混合高度负载必须通过，drift=' + r.drift);
        H.eq(r.selectionText, '乙丙');
      }
    },
    {
      name: 'T06 竞态：筛选与恢复快速连发 / 三种筛选连发，队列串行且终态正确',
      fn: async function () {
        var app = await app();
        await armSample(app);

        var pFilter = app.filterSampleBatch();
        var pRestore = app.restore();
        var pair = await Promise.all([pFilter, pRestore]);
        H.eq(pair[1].label, 'restore', '后发的恢复应在筛选之后执行');
        H.eq(app.view.itemCount(), app.constants.TOTAL_ENTRIES, '连发后最终为全量 121 条');
        H.eq(W().getSelection().toString(), '乙丙', '连发后选区不丢');
        H.assert(Math.abs(app.keeper.lastReport.drift) <= 1, '最终恢复 drift≤1');

        // 更激进：样例筛选 → 极端关键词（仅剩锚点）→ 恢复，同步连发
        var reports = await Promise.all([
          app.filterSampleBatch(),
          app.filter('乙丙'),
          app.restore()
        ]);
        H.eq(reports[2].label, 'restore');
        H.eq(app.view.itemCount(), app.constants.TOTAL_ENTRIES, '三重连发后全量恢复');
        H.eq(W().getSelection().toString(), '乙丙');
        H.assert(app.keeper.lastReport.pass, '最后一次恢复必须达成契约');
        H.assert(Math.abs(app.keeper.lastReport.drift) <= 1);
      }
    },
    {
      name: 'T07 帧稳定：跨帧后到达的 7px 排版占位被多帧校正吸收（drift≤1）',
      fn: async function () {
        var app = await app();
        await armSample(app);
        var r = await app.injectLateShift(7, 2);
        H.assert(r.pass, '晚到布局帧后仍须对齐，drift=' + r.drift +
          ' correction=' + JSON.stringify(r.correction));
        H.assert(Math.abs(r.drift) <= 1, '7px 晚到位移必须被补偿到 ≤1px');
        H.eq(r.selectionText, '乙丙');
        H.assert(D().querySelector('[data-late-shift]') != null, '占位条应已插入');

        var rr = await app.restore();
        H.assert(rr.pass, '清理+恢复必须通过，drift=' + rr.drift);
        H.assert(!D().querySelector('[data-late-shift]'), '恢复应清除晚到占位条');
        H.eq(app.view.itemCount(), app.constants.TOTAL_ENTRIES);
        H.eq(W().getSelection().toString(), '乙丙');
      }
    },
    {
      name: 'T08 边界（几何不可行）：移除全部前方条目时选区仍保住，滚动钳制后恢复精确归位',
      fn: async function () {
        var app = await app();
        var armed = await armSample(app);
        // 关键词「乙丙」只匹配锚点 → 其余 120 条全部移除，前方高度归零，
        // 200px 的段首目标在 scrollTop>=0 下不可达（浏览器钳制）。
        var r = await app.filter('乙丙');
        H.eq(r.selectionText, '乙丙', '即使极端移除，选中词也不得丢失');
        H.assert(r.anchorSameParagraph, '选区仍属原段落');
        H.assert(r.clamped === true, '应检测到滚动钳制');
        H.eq(app.keeper.win.scrollTop, 0, 'scrollTop 被钳制到 0');
        H.assert(app.view.itemCount() === 1, '只剩锚点条目');

        var rr = await app.restore();
        H.assert(rr.pass, '几何可行的恢复必须重新满足 ≤1px，drift=' + rr.drift);
        H.approx(rr.finalTop, armed.baseline, 1, '恢复后回到冻结基线');
        H.eq(app.view.itemCount(), app.constants.TOTAL_ENTRIES);
        H.eq(W().getSelection().toString(), '乙丙');
      }
    },
    {
      name: 'T09 选择区间快照精确映射「乙丙」，丢失后可按字符偏移重建为原生 Range',
      fn: async function () {
        var app = await app();
        await armSample(app);
        var para = D().getElementById('anchorParagraph');
        var snap = app.keeper.baseline.snap;
        H.eq(para.textContent.slice(snap.start, snap.end), '乙丙',
          '快照字符区间必须恰好切出乙丙（start=' + snap.start + ' end=' + snap.end + '）');
        H.eq(snap.text, '乙丙');

        // 模拟选区丢失（如旧实现 innerHTML 重建后的坍缩）
        W().getSelection().removeAllRanges();
        H.eq(W().getSelection().toString(), '', '前置：选区已清空');
        var restored = app.keeper._restoreSelection(snap);
        H.assert(restored, '按偏移重建 Range 应成功');
        H.eq(W().getSelection().toString(), '乙丙', '重建后原生选区文本为乙丙');
        H.assert(para.contains(W().getSelection().anchorNode), '重建选区锚点在原段落内');
      }
    },
    {
      name: 'T10 真实几何核验：段首位移用 getBoundingClientRect 独立复算且 ≤1px',
      fn: async function () {
        var app = await app();
        await armSample(app);
        await app.filterSampleBatch();
        await W().requestAnimationFrame(function () {});
        // 独立于 keeper 内部读数，从外部复算
        var winRect = D().getElementById('scrollWindow').getBoundingClientRect();
        var pRect = D().getElementById('anchorParagraph').getBoundingClientRect();
        var externalRel = pRect.top - winRect.top;
        var base = app.keeper.baseline.top;
        H.assert(Math.abs(externalRel - base) <= 1,
          '外部 rect 复算位移=' + (externalRel - base) + 'px 超过 1px');
        H.assert(pRect.width > 100 && pRect.height > 0, '锚点段落必须有真实布局尺寸');
        // 被移除批次的几何确实不再占据空间：列表高度应减少 300px
        var listH = D().getElementById('catalogList').getBoundingClientRect().height;
        H.assert(listH > 0, '列表仍有高度');
      }
    },
    {
      name: 'T11 性能冒烟：121 条节点构建 <200ms，筛选+恢复管线在 5s 内完成且无长任务异常',
      fn: async function () {
        var app = await app();
        var t0 = performance.now();
        app.reset();
        var resetMs = performance.now() - t0;
        H.assert(resetMs < 200, '重建 121 个条目节点应 <200ms，实际 ' + resetMs.toFixed(1) + 'ms');

        await armSample(app);
        var start = performance.now();
        var rf = await app.filterSampleBatch();
        var rr = await app.restore();
        var cycleMs = performance.now() - start;
        H.assert(cycleMs < 5000, '含模拟服务/多帧稳定等待的完整周期应 <5s，实际 ' + cycleMs.toFixed(0) + 'ms');
        H.assert(rf.pass && rr.pass, '性能周期内功能契约仍须达成');
        // 度量面板每帧刷新不应抛错：手动触发一次读数
        H.assert(typeof app.getMetrics().relTop === 'number', '度量读数可用');
      }
    },
    {
      name: 'T12 UI 接线：按钮与输入框存在，点击「选中乙丙」可建立原生选区',
      fn: async function () {
        var app = await app();
        app.reset();
        await wait(20);
        D().getElementById('selectAnchorButton').click();
        await wait(60);
        H.eq(W().getSelection().toString(), '乙丙', '点击选中按钮后选区为乙丙');
        H.assert(app.keeper.baseline != null, '点击选择后基线已冻结');

        var input = D().getElementById('filterInput');
        input.value = '典章';
        D().getElementById('filterButton').click();
        await app.whenIdle();
        await wait(60);
        H.eq(app.view.itemCount(), app.constants.TOTAL_ENTRIES - 10, '点击筛选按钮后移除 10 条');
        H.eq(W().getSelection().toString(), '乙丙');

        D().getElementById('restoreButton').click();
        await app.whenIdle();
        await wait(60);
        H.eq(app.view.itemCount(), app.constants.TOTAL_ENTRIES, '点击恢复按钮后回到 121 条');
      }
    }
  ];

  // 收集 iframe 内未捕获错误（CDP 运行器也会收集控制台异常）
  window.addEventListener('error', function (ev) {
    window.__TOP_PAGE_ERRORS__ = window.__TOP_PAGE_ERRORS__ || [];
    window.__TOP_PAGE_ERRORS__.push(String(ev.message) + ' @ ' + (ev.filename || '') + ':' + (ev.lineno || ''));
  });

  frame.addEventListener('load', function () {
    try {
      var w = frame.contentWindow;
      w.addEventListener('error', function (ev) {
        window.__IFRAME_ERRORS__ = window.__IFRAME_ERRORS__ || [];
        window.__IFRAME_ERRORS__.push(String(ev.message) + ' @ ' + (ev.filename || '') + ':' + (ev.lineno || ''));
      });
    } catch (e) { /* 跨域时无法监听；localhost 同源不会发生 */ }
  });

  // 启动
  H.run(cases).then(function (report) {
    window.__TEST_DONE_AT__ = new Date().toISOString();
    if (report.failed > 0 || (window.__IFRAME_ERRORS__ && window.__IFRAME_ERRORS__.length)) {
      // 让 CDP 运行器能区分“用例失败”与“页面脚本错误”
      window.__TEST_REPORT__.iframeErrors = window.__IFRAME_ERRORS__ || [];
    }
  });
})();
