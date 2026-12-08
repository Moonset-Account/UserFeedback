// 浏览器端测试入口：复用同一套真实断言用例，把结果渲染进页面。
import { runSuite } from './cases.js';

const output = document.getElementById('test-output');
const summaryEl = document.getElementById('test-summary');
const runBtn = document.getElementById('run-tests');

const logger = {
  log(message = '') {
    const line = document.createElement('div');
    line.className = 'test-line';
    if (String(message).startsWith('  ✓')) line.classList.add('pass');
    if (String(message).startsWith('  ✗')) line.classList.add('fail');
    line.textContent = message;
    output.appendChild(line);
  },
};

async function run() {
  runBtn.disabled = true;
  output.textContent = '';
  summaryEl.textContent = '运行中…';
  try {
    const summary = await runSuite(logger);
    summaryEl.textContent = `合计 ${summary.total} 项：通过 ${summary.passed}，失败 ${summary.failed}，耗时 ${summary.elapsedMs} ms`;
    summaryEl.className = summary.failed === 0 ? 'summary ok' : 'summary bad';
  } catch (error) {
    summaryEl.textContent = `测试运行异常: ${error && error.message ? error.message : String(error)}`;
    summaryEl.className = 'summary bad';
  } finally {
    runBtn.disabled = false;
  }
}

runBtn.addEventListener('click', run);
// 页面加载后自动跑一遍，保证打开即有真实结果。
run();
