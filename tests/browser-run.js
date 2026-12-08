/**
 * tests/browser.html 的入口：在真实浏览器中运行共享套件并把结果写入 DOM。
 * headless 核验脚本通过 --dump-dom 读取 #browser-suite-result 中的结果标记。
 */
import { runSuite } from './suite.mjs';

const banner = document.getElementById('browser-suite-result');
const output = document.getElementById('browser-suite-output');

function render() {
  const suite = runSuite();
  const lines = [];
  for (const result of suite.results) {
    lines.push(`${result.ok ? 'PASS' : 'FAIL'}  ${result.name}`);
    if (!result.ok) {
      lines.push(`      ↳ ${result.message}`);
    } else if (result.detail && typeof result.detail === 'object' && 'elapsedMs' in result.detail) {
      lines.push(`      ↳ 100 轮 ${result.detail.elapsedMs}ms；单次网格 ${result.detail.oneMs}ms`);
    }
  }
  lines.push('');
  lines.push(`合计：${suite.passed}/${suite.total} 通过，${suite.failed} 失败`);

  output.textContent = lines.join('\n');

  if (suite.failed === 0) {
    banner.dataset.result = 'pass';
    banner.textContent = `BROWSER_SUITE_RESULT: PASS（${suite.passed}/${suite.total} 项）`;
    document.title = 'BROWSER_SUITE_PASS';
  } else {
    banner.dataset.result = 'fail';
    banner.textContent = `BROWSER_SUITE_RESULT: FAIL（${suite.passed}/${suite.total} 通过）`;
    document.title = 'BROWSER_SUITE_FAIL';
  }
}

try {
  render();
} catch (error) {
  banner.dataset.result = 'fail';
  banner.textContent = `BROWSER_SUITE_RESULT: FAIL（运行器异常：${error?.message || error}）`;
  output.textContent = String(error && error.stack ? error.stack : error);
  document.title = 'BROWSER_SUITE_FAIL';
}
