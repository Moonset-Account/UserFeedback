// tests/browser-run.js
import sampleDoc from '../data/sample.js';
import { runAllCases } from './cases.js';

function statusIcon(status) {
  if (status === 'pass') return '✅';
  if (status === 'fail') return '❌';
  return '⏭️';
}

async function main() {
  const root = document.getElementById('results');
  root.textContent = '运行中…';
  const { results } = await runAllCases(sampleDoc);

  root.replaceChildren();
  let pass = 0;
  let fail = 0;
  let skipped = 0;

  const ul = document.createElement('ul');
  for (const r of results) {
    if (r.status === 'pass') pass += 1;
    else if (r.status === 'fail') fail += 1;
    else skipped += 1;

    const li = document.createElement('li');
    li.className = r.status === 'pass' ? 'ok' : r.status === 'fail' ? 'bad' : '';
    const head = document.createElement('div');
    head.textContent = `${statusIcon(r.status)} ${r.name}${r.ms !== undefined ? ` (${r.ms}ms)` : ''}${r.detail ? ` — ${r.detail}` : ''}`;
    li.appendChild(head);
    if (r.status === 'fail' && r.detail) {
      const pre = document.createElement('pre');
      pre.textContent = r.detail;
      li.appendChild(pre);
    }
    ul.appendChild(li);
  }
  root.appendChild(ul);

  const summary = document.createElement('p');
  summary.className = fail === 0 ? 'ok' : 'bad';
  summary.textContent = `合计: ${pass} 通过 / ${fail} 失败 / ${skipped} 跳过（Node 环境专属跳过项在本页全部执行）`;
  root.prepend(summary);

  document.getElementById('test-meta').textContent =
    `同一份 tests/cases.js 在 Node 与浏览器运行｜DOM 用例仅本页执行`;
}

main().catch((err) => {
  const root = document.getElementById('results');
  root.textContent = `测试框架异常: ${err && err.stack ? err.stack : String(err)}`;
});
