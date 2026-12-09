// browser-runner.js —— 浏览器端运行器：用真实 document 构造 table 跑同一套用例，
// 并额外执行页面级 E2E 用例。
import { runSuite } from './cases.js';

function buildRealTable(model) {
  const table = document.createElement('table');
  const tbody = document.createElement('tbody');
  table.appendChild(tbody);
  model.rows.forEach((row) => {
    const tr = document.createElement('tr');
    row.cells.forEach((cell) => {
      const td = document.createElement('td');
      if (cell.rowspan > 1) td.rowSpan = cell.rowspan;
      if (cell.colspan > 1) td.colSpan = cell.colspan;
      td.textContent = cell.text;
      tr.appendChild(td);
    });
    tbody.appendChild(tr);
  });
  return table;
}

const button = document.getElementById('run-browser-tests');
const output = document.getElementById('browser-test-output');

button.addEventListener('click', async () => {
  output.textContent = '运行中……';
  const env = {
    kind: 'browser',
    buildTable: buildRealTable,
    document,
    appHandle: window.__app,
  };
  const report = await runSuite(env);
  output.textContent = `${report.text}\n\n合计 ${report.total}：通过 ${report.passed}，失败 ${report.failed}，跳过 ${report.skipped}`;
  output.dataset.result = report.failed === 0 ? 'pass' : 'fail';
});
