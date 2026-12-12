/* 极简浏览器测试框架（零依赖）：顺序执行、断言、汇总到 window.__TEST_REPORT__。 */
(function () {
  'use strict';

  var results = [];
  var running = false;
  var startedAt = 0;

  function renderSummary() {
    var host = document.getElementById('testSummary');
    if (!host) return;
    var passed = results.filter(function (r) { return r.ok; }).length;
    var failed = results.length - passed;
    host.innerHTML = '';
    var head = document.createElement('div');
    head.className = 'summary-head ' + (failed ? 'is-fail' : 'is-pass');
    head.textContent = (running ? '运行中… ' : '') +
      '共 ' + results.length + ' 项，通过 ' + passed + '，失败 ' + failed +
      (startedAt ? '，用时 ' + ((performance.now() - startedAt) / 1000).toFixed(2) + 's' : '');
    host.appendChild(head);

    var list = document.createElement('ul');
    list.className = 'case-list';
    results.forEach(function (r) {
      var li = document.createElement('li');
      li.className = 'case ' + (r.ok ? 'case-pass' : 'case-fail');
      var name = document.createElement('span');
      name.className = 'case-name';
      name.textContent = (r.ok ? '✓ ' : '✗ ') + r.name;
      var meta = document.createElement('span');
      meta.className = 'case-meta';
      meta.textContent = (r.ms != null ? r.ms + 'ms' : '');
      li.appendChild(name);
      li.appendChild(meta);
      if (!r.ok && r.detail) {
        var detail = document.createElement('pre');
        detail.className = 'case-detail';
        detail.textContent = r.detail;
        li.appendChild(detail);
      }
      list.appendChild(li);
    });
    host.appendChild(list);
  }

  function assert(condition, message) {
    if (!condition) {
      throw new Error(message || '断言失败');
    }
  }

  function eq(actual, expected, message) {
    if (actual !== expected) {
      throw new Error((message || '相等断言失败') +
        ' | expected=' + JSON.stringify(expected) + ' actual=' + JSON.stringify(actual));
    }
  }

  function approx(actual, expected, tolerance, message) {
    if (typeof actual !== 'number' || Math.abs(actual - expected) > tolerance) {
      throw new Error((message || '近似断言失败') +
        ' | expected≈' + expected + '±' + tolerance + ' actual=' + actual);
    }
  }

  function wait(ms) {
    return new Promise(function (resolve) { setTimeout(resolve, ms); });
  }

  async function run(cases) {
    running = true;
    startedAt = performance.now();
    window.__TEST_PROGRESS__ = { total: cases.length, done: 0, passed: 0, failed: 0 };
    renderSummary();

    for (var i = 0; i < cases.length; i++) {
      var c = cases[i];
      var t0 = performance.now();
      try {
        await c.fn();
        results.push({ name: c.name, ok: true, ms: Math.round(performance.now() - t0) });
      } catch (err) {
        results.push({
          name: c.name,
          ok: false,
          ms: Math.round(performance.now() - t0),
          detail: (err && err.stack) ? err.stack : String(err)
        });
      }
      var passed = results.filter(function (r) { return r.ok; }).length;
      window.__TEST_PROGRESS__ = {
        total: cases.length, done: i + 1,
        passed: passed, failed: results.length - passed
      };
      renderSummary();
    }

    running = false;
    var report = {
      finished: true,
      total: results.length,
      passed: results.filter(function (r) { return r.ok; }).length,
      failed: results.filter(function (r) { return !r.ok; }).length,
      results: results
    };
    window.__TEST_REPORT__ = report;
    document.documentElement.setAttribute('data-test-finished', '1');
    document.documentElement.setAttribute('data-test-result', report.failed ? 'failed' : 'passed');
    renderSummary();
    return report;
  }

  window.TestHarness = {
    results: results,
    run: run,
    assert: assert,
    eq: eq,
    approx: approx,
    wait: wait
  };
})();
