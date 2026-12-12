/*
 * 复写纸盖章 —— 浏览器内真实测试套件（无第三方依赖）。
 * 在 tests/browser-tests.html 的 iframe 中加载真实的 ../index.html，
 * 使用真实浏览器引擎与原生 document.execCommand 撤销栈执行全部正常/边界/性能用例。
 * 结果写入 window.__BROWSER_TEST_REPORT__ 并渲染到页面。
 */
(function () {
  'use strict';

  var frame = document.getElementById('appFrame');
  var reportEl = document.getElementById('report');
  var summaryEl = document.getElementById('summary');

  var results = [];
  var perf = {};
  var W, D, CC;

  function assert(condition, message) {
    if (!condition) throw new Error('断言失败：' + (message || ''));
  }
  function eq(actual, expected, message) {
    if (actual !== expected) {
      throw new Error((message || '相等断言失败') +
        ' | 期望=' + JSON.stringify(expected) + ' 实际=' + JSON.stringify(actual));
    }
  }

  function run(name, fn) {
    var started = performance.now();
    try {
      var ret = fn();
      if (ret && typeof ret.then === 'function') {
        return ret.then(function () {
          var ms = performance.now() - started;
          results.push({ name: name, ok: true, ms: ms });
          renderRow(name, true, ms, '');
        }, function (err) {
          var ms = performance.now() - started;
          results.push({ name: name, ok: false, ms: ms, error: String(err && err.message || err) });
          renderRow(name, false, ms, String(err && err.message || err));
        });
      }
      var ms = performance.now() - started;
      results.push({ name: name, ok: true, ms: ms });
      renderRow(name, true, ms, '');
      return Promise.resolve();
    } catch (err) {
      var ms2 = performance.now() - started;
      results.push({ name: name, ok: false, ms: ms2, error: String(err && err.message || err) });
      renderRow(name, false, ms2, String(err && err.message || err));
      return Promise.resolve();
    }
  }

  function renderRow(name, ok, ms, error) {
    var li = document.createElement('li');
    li.className = 'case ' + (ok ? 'pass' : 'fail');
    li.innerHTML = '<span class="mark">' + (ok ? '✓' : '✗') + '</span>' +
      '<span class="name"></span><span class="ms">' + ms.toFixed(1) + ' ms</span>' +
      (error ? '<pre class="err"></pre>' : '');
    li.querySelector('.name').textContent = name;
    if (error) li.querySelector('.err').textContent = error;
    reportEl.appendChild(li);
  }

  function waitForApp() {
    return new Promise(function (resolve, reject) {
      var deadline = Date.now() + 10000;
      (function poll() {
        try {
          W = frame.contentWindow;
          D = frame.contentDocument;
          CC = W && W.CarbonCopy;
          if (CC && D && D.getElementById('frontEditor')) return resolve();
        } catch (e) { /* 跨域或未就绪，继续等 */ }
        if (Date.now() > deadline) return reject(new Error('iframe 中的应用未在 10s 内就绪'));
        setTimeout(poll, 50);
      })();
    });
  }

  function nativeUndo() { D.execCommand('undo'); }
  function nativeRedo() { D.execCommand('redo'); }
  function clickButton(id) { D.getElementById(id).click(); }

  var SAMPLE_HTML = '<em class="frag-italic">甲乙</em><strong class="frag-bold">丙丁</strong>';

  var suite = [
    ['初始结构与题面选区', function () {
      var state = CC.getState();
      eq(state.frontHTML, SAMPLE_HTML, '正面初始 HTML 应为斜体甲乙+粗体丙丁');
      eq(state.frontText, '甲乙丙丁', '正面初始文本');
      eq(state.backHTML, '戊己', '背面初始文本应为独立的戊己');
      var sel = W.getSelection();
      eq(sel.rangeCount, 1, '应有一个选区');
      eq(sel.getRangeAt(0).toString(), '乙丙', '初始选区应为跨片段的乙丙');
      eq(D.getElementById('selectionReadout').dataset.crossing, 'true', '读数应标记跨片段');
    }],

    ['公开样例：盖章结果为甲盖章丁且背面不变', function () {
      CC.resetSample();
      eq(CC.selectSubstring('front', '乙丙'), '乙丙', '程序化选中乙丙');
      var r = CC.stamp();
      assert(r.ok, 'execCommand 盖章应返回成功');
      var state = CC.getState();
      eq(state.frontText, '甲盖章丁', '盖章后正面纯文本');
      eq(state.backText, '戊己', '盖章后背面不变');
      eq(state.backHTML, '戊己', '背面 HTML 不变');
      var stamp = D.querySelector('#frontEditor .stamp-mark');
      assert(!!stamp, '应存在一个印章内联节点');
      eq(stamp.textContent, '盖章', '印章节点文本为盖章');
      eq(D.querySelectorAll('#frontEditor .stamp-mark').length, 1, '只插入一枚章');
    }],

    ['一次原生撤销整枚章并原样恢复跨片段结构', function () {
      CC.resetSample();
      CC.selectSubstring('front', '乙丙');
      CC.stamp();
      nativeUndo();
      var state = CC.getState();
      eq(state.frontText, '甲乙丙丁', '一次撤销后文本恢复');
      eq(state.frontHTML, SAMPLE_HTML, '一次撤销后斜体/粗体结构原样恢复');
      eq(state.backText, '戊己', '撤销不影响背面');
    }],

    ['原生重做把盖章恢复到原位置', function () {
      CC.resetSample();
      CC.selectSubstring('front', '乙丙');
      CC.stamp();
      nativeUndo();
      nativeRedo();
      var state = CC.getState();
      eq(state.frontText, '甲盖章丁', '重做后文本恢复');
      var html = state.frontHTML;
      assert(html.indexOf('甲') === 0 || state.frontText.charAt(0) === '甲', '章应在甲之后');
      eq(state.frontText.replace(/盖章/, ''), '甲丁', '去掉章后位置骨架为甲丁');
      eq(state.backText, '戊己', '重做不影响背面');
    }],

    ['盖章前输入的正文在撤销盖章后仍可继续撤销', function () {
      CC.resetSample();
      CC.collapseAtCharacter('front', '甲', 'before');
      assert(D.execCommand('insertText', false, '序'), '模拟盖章前输入一个正文字');
      eq(CC.getState().frontText, '序甲乙丙丁', '前置正文已输入');
      CC.selectSubstring('front', '乙丙');
      CC.stamp();
      eq(CC.getState().frontText, '序甲盖章丁', '盖章后含前置正文');
      nativeUndo(); // 第一步：撤掉整枚章
      eq(CC.getState().frontText, '序甲乙丙丁', '第一次撤销只撤章，前置正文保留');
      nativeUndo(); // 第二步：继续撤销此前输入
      var state = CC.getState();
      eq(state.frontText, '甲乙丙丁', '第二次撤销撤掉前置正文');
      eq(state.frontHTML, SAMPLE_HTML, '最终恢复题面初始结构');
    }],

    ['边界：折叠光标在斜体片段内部（甲|乙）', function () {
      CC.resetSample();
      CC.collapseAtCharacter('front', '乙', 'before');
      CC.stamp();
      eq(CC.getState().frontText, '甲盖章乙丙丁', '斜体片段内插入位置');
      nativeUndo();
      eq(CC.getState().frontHTML, SAMPLE_HTML, '撤销恢复结构');
    }],

    ['边界：折叠光标恰在斜体/粗体分界（丙之前）', function () {
      CC.resetSample();
      CC.collapseAtCharacter('front', '丙', 'before');
      CC.stamp();
      eq(CC.getState().frontText, '甲乙盖章丙丁', '分界处插入位置');
      nativeUndo();
      eq(CC.getState().frontHTML, SAMPLE_HTML, '撤销恢复结构');
    }],

    ['边界：折叠光标在文末（丁之后）', function () {
      CC.resetSample();
      CC.collapseAtCharacter('front', '丁', 'after');
      CC.stamp();
      eq(CC.getState().frontText, '甲乙丙丁盖章', '文末插入');
      nativeUndo();
      eq(CC.getState().frontHTML, SAMPLE_HTML, '撤销恢复结构');
    }],

    ['边界：折叠光标在文首（甲之前）', function () {
      CC.resetSample();
      CC.collapseAtCharacter('front', '甲', 'before');
      CC.stamp();
      eq(CC.getState().frontText, '盖章甲乙丙丁', '文首插入');
      nativeUndo();
      eq(CC.getState().frontHTML, SAMPLE_HTML, '撤销恢复结构');
    }],

    ['边界：选区完整覆盖单个斜体片段「甲乙」', function () {
      CC.resetSample();
      eq(CC.selectSubstring('front', '甲乙'), '甲乙', '选中整个斜体片段');
      CC.stamp();
      eq(CC.getState().frontText, '盖章丙丁', '整片段被章替换');
      nativeUndo();
      eq(CC.getState().frontHTML, SAMPLE_HTML, '撤销完整恢复两个片段');
    }],

    ['边界：全选正面后盖章（整段替换）', function () {
      CC.resetSample();
      CC.selectAll('front');
      CC.stamp();
      eq(CC.getState().frontText, '盖章', '全选替换后只剩章');
      nativeUndo();
      eq(CC.getState().frontHTML, SAMPLE_HTML, '一次撤销恢复全部原文与格式');
    }],

    ['边界：空编辑器盖章与两级撤销链', function () {
      CC.resetSample();
      CC.selectAll('front');
      assert(D.execCommand('delete'), '删除全部正文');
      eq(CC.getState().frontText, '', '删除后正面为空');
      CC.stamp();
      eq(CC.getState().frontText, '盖章', '空编辑器中盖章');
      nativeUndo();
      eq(CC.getState().frontText, '', '第一次撤销仅撤章，回到空');
      nativeUndo();
      eq(CC.getState().frontText, '甲乙丙丁', '第二次撤销恢复被删正文');
      eq(CC.getState().frontHTML, SAMPLE_HTML, '结构完整恢复');
    }],

    ['独立性：在背面编辑后，正面盖章/撤销/重做不影响背面', function () {
      CC.resetSample();
      CC.collapseAtCharacter('back', '己', 'after');
      assert(D.execCommand('insertText', false, '庚'), '在背面追加合成文字');
      eq(CC.getState().backText, '戊己庚', '背面编辑生效');
      CC.selectSubstring('front', '乙丙');
      CC.stamp();
      eq(CC.getState().backText, '戊己庚', '正面盖章时背面不变');
      nativeUndo();
      eq(CC.getState().backText, '戊己庚', '正面撤销时背面不变');
      nativeRedo();
      eq(CC.getState().backText, '戊己庚', '正面重做时背面不变');
      eq(CC.getState().frontText, '甲盖章丁', '正面重做结果正确');
    }],

    ['工具栏撤销/重做按钮走同一原生栈', function () {
      CC.resetSample();
      CC.selectSubstring('front', '乙丙');
      clickButton('stampBtn');
      eq(CC.getState().frontText, '甲盖章丁', '按钮盖章');
      clickButton('undoBtn');
      eq(CC.getState().frontText, '甲乙丙丁', '撤销按钮还原');
      clickButton('redoBtn');
      eq(CC.getState().frontText, '甲盖章丁', '重做按钮恢复');
    }],

    ['连续两次盖章各自独立成步', function () {
      CC.resetSample();
      CC.selectSubstring('front', '乙丙');
      CC.stamp(); // 甲[盖章]丁，光标在章后
      // 折叠光标移到文末再盖一次
      CC.collapseAtCharacter('front', '丁', 'after');
      CC.stamp();
      eq(CC.getState().frontText, '甲盖章丁盖章', '连续两次盖章结果');
      nativeUndo();
      eq(CC.getState().frontText, '甲盖章丁', '第一次撤销只撤第二次章');
      nativeUndo();
      eq(CC.getState().frontText, '甲乙丙丁', '第二次撤销撤第一次章');
    }],

    ['性能：约 4000 字 / 2000 个内联片段的大文档，跨边界盖章与一次撤销', function () {
      var info = CC.loadLargeDocument(1000); // 样例 + 1000 组 em/strong
      assert(info.textLength >= 4000, '大文档字数应 >= 4000，实际 ' + info.textLength);
      var beforeHTML = CC.getState().frontHTML;
      var t0 = performance.now();
      eq(CC.selectSubstring('front', '乙丙'), '乙丙', '大文档中仍能定位跨片段选区');
      var selMs = performance.now() - t0;
      var stampResult = CC.stamp();
      var stampMs = stampResult.ms;
      var state = CC.getState();
      assert(state.frontText.indexOf('甲盖章丁') === 0, '大文档盖章位置正确，开头为甲盖章丁');
      eq(state.frontLength, info.textLength, '替换 2 字为 2 字，总长度不变');
      var u0 = performance.now();
      nativeUndo();
      var undoMs = performance.now() - u0;
      eq(CC.getState().frontHTML, beforeHTML, '大文档一次撤销完整还原 DOM');
      perf.largeDoc = {
        fragments: info.inlineFragments,
        textLength: info.textLength,
        selectMs: Number(selMs.toFixed(2)),
        stampMs: Number(stampMs.toFixed(2)),
        undoMs: Number(undoMs.toFixed(2))
      };
      assert(stampMs < 500, '盖章命令应 < 500ms，实际 ' + stampMs.toFixed(1) + 'ms');
      assert(undoMs < 1000, '原生撤销应 < 1000ms，实际 ' + undoMs.toFixed(1) + 'ms');
    }]
  ];

  waitForApp().then(function () {
    var startedAt = new Date().toISOString();
    var chain = Promise.resolve();
    suite.forEach(function (item) {
      chain = chain.then(function () { return run(item[0], item[1]); });
    });
    return chain.then(function () {
      var passed = results.filter(function (r) { return r.ok; }).length;
      var report = {
        suite: 'carbon-copy-stamp-undo/browser',
        startedAt: startedAt,
        finishedAt: new Date().toISOString(),
        total: results.length,
        passed: passed,
        failed: results.length - passed,
        results: results,
        perf: perf,
        userAgent: W.navigator.userAgent
      };
      window.__BROWSER_TEST_REPORT__ = report;
      window.__BROWSER_TEST_DONE__ = true;
      summaryEl.textContent = '测试完成：' + passed + ' / ' + results.length + ' 通过' +
        (report.failed ? '，' + report.failed + ' 失败' : '，全部通过');
      summaryEl.className = 'summary ' + (report.failed ? 'fail' : 'pass');
      if (perf.largeDoc) {
        document.getElementById('perf').textContent =
          '性能数据：' + perf.largeDoc.fragments + ' 个内联片段 / ' + perf.largeDoc.textLength +
          ' 字；选区 ' + perf.largeDoc.selectMs + ' ms，盖章 ' + perf.largeDoc.stampMs +
          ' ms，撤销 ' + perf.largeDoc.undoMs + ' ms。';
      }
    });
  }).catch(function (err) {
    window.__BROWSER_TEST_REPORT__ = {
      suite: 'carbon-copy-stamp-undo/browser',
      total: 0, passed: 0, failed: 1,
      fatal: String(err && err.message || err),
      results: results
    };
    window.__BROWSER_TEST_DONE__ = true;
    summaryEl.textContent = '测试运行器致命错误：' + (err && err.message);
    summaryEl.className = 'summary fail';
  });
})();
