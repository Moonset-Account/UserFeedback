/* 测试运行器：渲染结果，并把机器可读摘要写入 title 与 DOM，供 headless 提取。 */
(function () {
  'use strict';

  function render(summary) {
    const box = document.getElementById('test-summary');
    box.hidden = false;
    box.className = summary.failed === 0 ? 'pass' : 'fail';
    box.id = 'test-summary';
    box.setAttribute('data-total', String(summary.total));
    box.setAttribute('data-passed', String(summary.passed));
    box.setAttribute('data-failed', String(summary.failed));
    box.textContent = (summary.failed === 0 ? '全部通过' : '存在失败') +
      '：' + summary.passed + ' / ' + summary.total +
      '（失败 ' + summary.failed + '），耗时 ' + summary.ms + 'ms';

    const results = document.getElementById('results');
    results.innerHTML = '';
    summary.results.forEach(function (r) {
      const row = document.createElement('div');
      row.className = 'case ' + (r.ok ? 'pass' : 'fail');

      const tag = document.createElement('span');
      tag.className = 'tag';
      tag.textContent = r.ok ? 'PASS' : 'FAIL';
      row.appendChild(tag);

      const name = document.createElement('span');
      name.className = 'name';
      name.textContent = r.name;
      row.appendChild(name);

      const ms = document.createElement('span');
      ms.className = 'ms';
      ms.textContent = r.ms + 'ms';
      row.appendChild(ms);

      if (!r.ok) {
        const err = document.createElement('div');
        err.className = 'err';
        err.textContent = r.error;
        row.appendChild(err);
      }
      results.appendChild(row);
    });
  }

  async function main() {
    const started = Date.now();
    const out = await window.TestHarness.run();
    const summary = {
      total: out.total,
      passed: out.passed,
      failed: out.total - out.passed,
      ms: Date.now() - started,
      results: out.results
    };
    window.TEST_SUMMARY = summary;
    // headless --dump-dom 通过 title 提取机器可读结果
    document.title = 'TESTS ' + summary.passed + '/' + summary.total +
      ' FAILED ' + summary.failed;
    render(summary);
  }

  main();
})();
