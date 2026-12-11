import { runSuites } from './framework.js';
import { wideSuite } from './suite-wide.js';
import { narrowSuite } from './suite-narrow.js';

const params = new URLSearchParams(location.search);
const suiteName = params.get('suite'); // 'wide' | 'narrow' | 缺省 = 全部

const suites = suiteName === 'wide' ? [wideSuite]
  : suiteName === 'narrow' ? [narrowSuite]
  : [wideSuite, narrowSuite];

const results = await runSuites(suites);
const failed = results.filter((r) => r.status === 'fail');
const summary = document.getElementById('summary');
summary.textContent = `共 ${results.length} 条，通过 ${results.length - failed.length} 条，失败 ${failed.length} 条`;
summary.style.color = failed.length ? '#ff8f8f' : '#7fd3a4';

// 供 CDP / 控制台自动化收集
window.__testResults = {
  done: true,
  total: results.length,
  passed: results.length - failed.length,
  failed: failed.length,
  results
};
document.title = failed.length ? `测试失败 ${failed.length}/${results.length}` : `全部通过 ${results.length}`;
document.dispatchEvent(new CustomEvent('tests:done', { detail: window.__testResults }));
