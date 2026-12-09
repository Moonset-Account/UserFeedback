// One-command verification entry:
//   node tests/run-all.mjs
//   npm test
// Runs static budget/structure checks first (always, zero dependencies),
// then the real-Chrome CDP matrix (starts its own loopback static server).
// Writes tests/artifacts/verification-report.json and .md and exits non-zero
// if any assertion failed. Environment absence (no Chrome) is reported SKIP,
// not fabricated as pass.
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { runStaticChecks } from './static-checks.mjs';
import { runBrowserChecks } from './browser-check.mjs';

const HERE = path.dirname(fileURLToPath(import.meta.url));
const ARTIFACT_DIR = path.join(HERE, 'artifacts');

function printGroup(title, results) {
  console.log('\n' + '='.repeat(72));
  console.log(title);
  console.log('='.repeat(72));
  let pass = 0;
  let fail = 0;
  let skip = 0;
  for (const r of results) {
    if (r.status === 'pass') {
      pass += 1;
      console.log('  PASS  ' + r.name + (r.detail ? '  — ' + r.detail : ''));
    } else if (r.status === 'skip') {
      skip += 1;
      console.log('  SKIP  ' + r.name + '  — ' + r.detail);
    } else {
      fail += 1;
      console.log('  FAIL  ' + r.name + (r.detail ? '  — ' + r.detail : ''));
    }
  }
  return { pass, fail, skip };
}

async function main() {
  const startedAt = new Date().toISOString();
  console.log('段标媒介标本页 · 核验套件');
  console.log('工作区: ' + path.resolve(HERE, '..'));
  console.log('时间:   ' + startedAt);

  const staticResults = runStaticChecks();
  const staticSummary = printGroup('一、静态 / 字节预算 / 结构检查', staticResults);

  let browserResults = [];
  let browserSummary = { pass: 0, fail: 0, skip: 0 };
  try {
    browserResults = await runBrowserChecks();
    browserSummary = printGroup('二、真实 Chrome（CDP）媒介矩阵', browserResults);
  } catch (err) {
    browserResults = [{ suite: 'browser', name: '浏览器套件启动', status: 'fail', detail: err.stack || err.message }];
    browserSummary = printGroup('二、真实 Chrome（CDP）媒介矩阵', browserResults);
  }

  const all = [...staticResults, ...browserResults];
  const totals = {
    pass: staticSummary.pass + browserSummary.pass,
    fail: staticSummary.fail + browserSummary.fail,
    skip: staticSummary.skip + browserSummary.skip,
  };

  console.log('\n' + '-' .repeat(72));
  console.log('总计：' + totals.pass + ' 通过 / ' + totals.fail + ' 失败 / ' + totals.skip + ' 跳过');
  console.log('截图与报告目录: tests/artifacts/');

  fs.mkdirSync(ARTIFACT_DIR, { recursive: true });
  const report = {
    startedAt,
    finishedAt: new Date().toISOString(),
    totals,
    results: all,
  };
  fs.writeFileSync(path.join(ARTIFACT_DIR, 'verification-report.json'), JSON.stringify(report, null, 2) + '\n', 'utf8');

  const md = [];
  md.push('# 核验报告');
  md.push('');
  md.push('- 开始时间：' + startedAt);
  md.push('- 结束时间：' + report.finishedAt);
  md.push('- 合计：**' + totals.pass + ' 通过 / ' + totals.fail + ' 失败 / ' + totals.skip + ' 跳过**');
  md.push('');
  md.push('| 套件 | 检查项 | 结果 | 详情 |');
  md.push('| --- | --- | --- | --- |');
  for (const r of all) {
    const icon = r.status === 'pass' ? '✅ PASS' : r.status === 'skip' ? '⏭️ SKIP' : '❌ FAIL';
    const detail = String(r.detail || '').replace(/\|/g, '\\|').replace(/\n/g, ' ');
    md.push('| ' + r.suite + ' | ' + r.name + ' | ' + icon + ' | ' + detail + ' |');
  }
  fs.writeFileSync(path.join(ARTIFACT_DIR, 'verification-report.md'), md.join('\n') + '\n', 'utf8');

  process.exit(totals.fail === 0 ? 0 : 1);
}

main().catch((err) => {
  console.error('核验套件致命错误:', err);
  process.exit(1);
});
