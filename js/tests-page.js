// tests.html 装配：运行共享套件定义并渲染分组结果，暴露机器可读结果。
import { runSuites } from './test/harness.js';
import { suiteDefs } from './test/suites.js';

const output = document.getElementById('test-output');
const summaryEl = document.getElementById('test-summary');
const jsonEl = document.getElementById('test-results');
const rerunBtn = document.getElementById('btn-rerun-tests');

function buildRow(record) {
  const row = document.createElement('div');
  row.className = `test-row ${record.status}`;
  row.dataset.testName = record.name;
  row.dataset.status = record.status;

  const icon = document.createElement('div');
  icon.className = 'test-icon';
  icon.textContent = record.status === 'pass' ? '✓' : '✕';

  const name = document.createElement('div');
  name.className = 'test-name';
  name.textContent = record.name;

  const ms = document.createElement('div');
  ms.className = 'test-ms';
  ms.textContent = `${record.ms} ms`;

  row.append(icon, name, ms);

  if (record.status === 'fail' && record.error) {
    const err = document.createElement('pre');
    err.className = 'test-error';
    err.textContent = `${record.error.message}\n${record.error.stack || ''}`;
    row.appendChild(err);
  }
  return row;
}

function renderGrouped(summary) {
  output.innerHTML = '';
  const groups = [...new Set(summary.results.map((r) => r.group))];
  for (const group of groups) {
    const records = summary.results.filter((r) => r.group === group);
    const passed = records.filter((r) => r.status === 'pass').length;

    const section = document.createElement('div');
    section.className = 'test-group';
    const head = document.createElement('h3');
    head.textContent = `${group}（${passed}/${records.length} 通过）`;
    section.appendChild(head);
    for (const record of records) section.appendChild(buildRow(record));
    output.appendChild(section);
  }
}

async function run() {
  output.innerHTML = '';
  summaryEl.className = 'test-summary pending';
  summaryEl.dataset.status = 'running';
  summaryEl.textContent = `正在运行 ${suiteDefs.length} 项断言…`;
  jsonEl.textContent = '{}';

  // 运行过程中逐行给出反馈（结束后再按分组重排）
  const live = document.createElement('div');
  live.className = 'test-group';
  output.appendChild(live);

  const summary = await runSuites(suiteDefs, {
    onResult: (record) => {
      live.appendChild(buildRow(record));
    },
  });

  renderGrouped(summary);

  summaryEl.className = `test-summary ${summary.failed === 0 ? 'pass' : 'fail'}`;
  summaryEl.dataset.status = summary.failed === 0 ? 'pass' : 'fail';
  summaryEl.textContent =
    `${summary.failed === 0 ? '✔ 全部通过' : '✘ 存在失败'}：${summary.passed}/${summary.total} 项断言通过` +
    `（耗时 ${summary.durationMs} ms）`;

  window.__TEST_RESULTS__ = summary;
  jsonEl.textContent = JSON.stringify(summary);
  document.title = `${summary.failed === 0 ? 'PASS' : 'FAIL'} ${summary.passed}/${summary.total} · 印版曝光测试`;
  return summary;
}

rerunBtn.addEventListener('click', () => {
  run().catch((err) => {
    summaryEl.className = 'test-summary fail';
    summaryEl.dataset.status = 'fail';
    summaryEl.textContent = `测试运行器异常：${err?.message ?? err}`;
    window.__TEST_RESULTS__ = { fatal: String(err?.stack || err) };
    jsonEl.textContent = JSON.stringify(window.__TEST_RESULTS__);
  });
});

run().catch((err) => {
  summaryEl.className = 'test-summary fail';
  summaryEl.dataset.status = 'fail';
  summaryEl.textContent = `测试运行器异常：${err?.message ?? err}`;
  window.__TEST_RESULTS__ = { fatal: String(err?.stack || err) };
  jsonEl.textContent = JSON.stringify(window.__TEST_RESULTS__);
});
