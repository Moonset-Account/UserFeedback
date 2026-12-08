import { renderLegalList } from './render.mjs';
import {
  sample32,
  sampleReverse45,
  nestedSample,
  resetSample,
  injectionSample,
  defensiveSamples,
} from './fixtures.mjs';
import { runBrowserTests } from '../tests/browser-harness.mjs';

const demos = [
  ['demo-32', sample32()],
  ['demo-reverse45', sampleReverse45()],
  ['demo-nested', nestedSample()],
  ['demo-reset', resetSample()],
  ['demo-injection', injectionSample()],
];

for (const [id, input] of demos) {
  renderLegalList(document.getElementById(id), input);
}

// 边界样例中“空清单/全部内部”渲染为空态提示
const defensiveHost = document.getElementById('demo-defensive');
for (const { label, input } of defensiveSamples()) {
  const wrap = document.createElement('section');
  const heading = document.createElement('h3');
  heading.textContent = label;
  const host = document.createElement('div');
  host.className = 'demo-box';
  renderLegalList(host, input);
  wrap.append(heading, host);
  defensiveHost.appendChild(wrap);
}

// 运行浏览器测试台
const { results, passCount, failCount } = runBrowserTests();
const summary = document.getElementById('test-summary');
summary.textContent = `浏览器测试：${passCount} 通过 / ${failCount} 失败，共 ${results.length} 项`;
summary.className = failCount === 0 ? 'pass' : 'fail';

const list = document.getElementById('test-results');
for (const result of results) {
  const row = document.createElement('li');
  row.className = result.ok ? 'pass' : 'fail';
  row.textContent = result.ok ? `✓ ${result.name}` : `✗ ${result.name} —— ${result.error}`;
  list.appendChild(row);
}
