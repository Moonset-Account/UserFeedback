// tests/browser-test.js
// 浏览器真实 DOM 测试入口（由 tests/browser.html 以 module 加载，自动执行）。
// 断言结果写入 #browser-test-result 的 JSON，便于无头 Chrome 抓取与人工查看。

import {
  HEADINGS,
  HEADING_IDS,
  TIE_GROUP_IDS,
  LAYOUT,
  computeLayout,
  buildIndex,
  resolveIndex,
  bruteResolve,
  generateQueryYs,
  createLedger,
  IndexRuler,
} from '../src/core.js';
import { DomGeometrySource } from '../src/dom-reader.js';
import { renderDocument } from '../src/render-document.js';
import { runFullVerification } from '../src/benchmark.js';

const checks = [];
const logs = [];

function check(name, cond, detail = '') {
  const ok = Boolean(cond);
  checks.push({ name, ok, detail: String(detail) });
  logs.push(`${ok ? 'PASS' : 'FAIL'}  ${name}${detail ? `  —  ${detail}` : ''}`);
  // 实时刷新日志，方便人工打开页面时看到进度。
  const out = document.getElementById('test-output');
  if (out) out.textContent = logs.join('\n');
}

function section(title) {
  logs.push(`\n===== ${title} =====`);
  const out = document.getElementById('test-output');
  if (out) out.textContent = logs.join('\n');
}

// ---------------------------------------------------------------------------
// A. 纯算法边界用例（在浏览器引擎中同样执行一遍）
// ---------------------------------------------------------------------------

section('A. 纯算法：索引与同高裁决');

const hand = buildIndex([
  { id: 'a', order: 0, top: 24 },
  { id: 'b', order: 1, top: 120 },
  { id: 't1', order: 6, top: 300 },
  { id: 't2', order: 7, top: 300 },
  { id: 't3', order: 8, top: 300 },
  { id: 'c', order: 9, top: 420 },
]);

check('y=0 早于首个标题 → null', resolveIndex(hand, 0) === null);
check('y=24 恰好等于首标题顶部 → a', resolveIndex(hand, 24).id === 'a');
check('y=119 位于 a/b 之间 → a', resolveIndex(hand, 119).id === 'a');
check('y=120 恰好等于 b 顶部 → b', resolveIndex(hand, 120).id === 'b');
check('同高 y=300 → 文档最后 t3', resolveIndex(hand, 300).id === 't3');
check('同高组之后 y=301 → 仍为 t3', resolveIndex(hand, 301).id === 't3');
check('同高行前 1px y=299 → b（同高组之前最近标题）', resolveIndex(hand, 299).id === 'b');
check('y=420 恰好等于 c → c', resolveIndex(hand, 420).id === 'c');
check('y=9999 超过末尾 → c', resolveIndex(hand, 9999).id === 'c');

const unsorted = buildIndex([
  { id: 'c', order: 2, top: 200 },
  { id: 'z', order: 1, top: 200 },
  { id: 'a', order: 0, top: 100 },
]);
check('乱序输入 + 同高 → 按文档序最后 z', resolveIndex(unsorted, 200).id === 'z');

// 与线性参考实现做网格对拍（含随机感确定性序列）
let mismatch = 0;
for (let y = 0; y <= 800; y += 7) {
  const got = resolveIndex(hand, y);
  const exp = bruteResolve(hand.entries, y);
  if ((got ? got.id : null) !== (exp ? exp.id : null)) mismatch += 1;
}
check('二分索引与线性参考在 0..800 网格上完全一致', mismatch === 0, `mismatch=${mismatch}`);

section('B. 合成夹具与布局预言');

check('标题总数恰为 32', HEADINGS.length === 32 && HEADING_IDS.length === 32, `n=${HEADINGS.length}`);
check('标题 id 唯一', new Set(HEADING_IDS).size === 32);
check('同高组为 H07/H08/H09', TIE_GROUP_IDS.join(',') === 'h-07,h-08,h-09');

const layExp = computeLayout('expanded');
const layCol = computeLayout('collapsed');
const tieTops = TIE_GROUP_IDS.map((id) => layExp.tops[id]);
check('预言中同高组三个顶部严格相等', tieTops[0] === tieTops[1] && tieTops[1] === tieTops[2], tieTops.join(','));
check('折叠不改变 H12 顶部', layExp.tops['h-12'] === layCol.tops['h-12']);
check(
  '折叠后 H13 上移 448px（主体 432 + 一个 flex 间隙 16）',
  layExp.tops['h-13'] - layCol.tops['h-13'] === LAYOUT.collapseBodyHeight + LAYOUT.gap,
  `${layExp.tops['h-13']} -> ${layCol.tops['h-13']}`,
);

const ys32 = generateQueryYs(layExp, 32);
const ys45 = generateQueryYs(layCol, 45);
check('32 批采样数量与唯一性区间正确', ys32.length === 32 && ys32[0] === layExp.tops['h-01']);
check('45 批采样数量正确', ys45.length === 45);
const crossesZone = ys32.some((y) => y >= layExp.tops['h-12'] && y < layExp.tops['h-13']);
check('32 批采样跨过折叠区（存在落在折叠主体跨度内的点）', crossesZone);
const batchAnswers = ys32.map((y) => bruteResolve(layExp.entries, y)?.id);
check('32 批中折叠区标题 H12 至少被命中一次', batchAnswers.includes('h-12'));
check('32 批中折叠区之后标题 H13+ 至少被命中一次', batchAnswers.some((id) => id && Number(id.slice(2)) >= 13));

// ---------------------------------------------------------------------------
// C. 真实 DOM 文档渲染 + 完整核验流程（含预算与朴素对照）
// ---------------------------------------------------------------------------

section('C. 真实 DOM 完整核验（runFullVerification）');

const scroller = document.getElementById('test-scroller');
const doc = renderDocument(scroller);
check('文档滚动容器已渲染', !!doc.scroller && doc.scroller.querySelectorAll('[data-heading-id]').length === 32);
check('同高行包含 3 个标题元素', doc.scroller.querySelectorAll('.tie-row .tie-heading').length === 3);
check('折叠按钮存在且初始 aria-expanded=true', doc.toggleButton.getAttribute('aria-expanded') === 'true');

// 真实点击折叠按钮，验证用户路径（而不仅是直接调 API）
doc.toggleButton.click();
check('点击折叠按钮后 data-collapsed=true 且 aria-expanded=false', doc.isCollapsed() && doc.toggleButton.getAttribute('aria-expanded') === 'false');
doc.toggleButton.click();
check('再次点击恢复展开', !doc.isCollapsed() && doc.toggleButton.getAttribute('aria-expanded') === 'true');

const report = runFullVerification(doc);
for (const c of report.checks) {
  check(`核验台 · ${c.name}`, c.ok, c.detail);
}

// ---------------------------------------------------------------------------
// D. 真实滚动联动：设置 scrollTop 后用同一缓存尺解析
// ---------------------------------------------------------------------------

section('D. 真实 scrollTop 与缓存尺联动');

doc.setCollapsed('expanded');
const scrollLedger = createLedger();
const scrollSource = new DomGeometrySource(doc.content, scrollLedger);
const scrollRuler = new IndexRuler(scrollLedger);
scrollRuler.measure('expanded', scrollSource);

const measuredTieTop = scrollRuler.indexes.get('expanded').entries.find((e) => e.id === 'h-09').top;
doc.scroller.scrollTop = measuredTieTop;
const yAtTie = doc.scroller.scrollTop;
check('真实滚动到同高行高度，scrollTop 读回为该坐标', Math.abs(yAtTie - measuredTieTop) < 1, `scrollTop=${yAtTie} measured=${measuredTieTop}`);
check('滚动位置在同高高度时缓存尺回答 H09', scrollRuler.answerId('expanded', yAtTie) === 'h-09');

const h13Top = scrollRuler.indexes.get('expanded').entries.find((e) => e.id === 'h-13').top;
doc.scroller.scrollTop = h13Top;
check('滚动到 H13 顶部时缓存尺回答 h-13', scrollRuler.answerId('expanded', doc.scroller.scrollTop) === 'h-13');

doc.setCollapsed('collapsed');
scrollRuler.measure('collapsed', scrollSource);
const colH13 = scrollRuler.indexes.get('collapsed').entries.find((e) => e.id === 'h-13').top;
doc.scroller.scrollTop = colH13;
check('折叠后真实滚动到 H13 新位置仍回答 h-13', scrollRuler.answerId('collapsed', doc.scroller.scrollTop) === 'h-13');
check('折叠后 H13 真实位置比展开时小 448px（真实 DOM：主体 432 + 间隙 16）', Math.abs(h13Top - colH13 - LAYOUT.collapseBodyHeight - LAYOUT.gap) < 0.5, `exp=${h13Top} col=${colH13}`);

// ---------------------------------------------------------------------------
// 汇总并写出机器可读结果
// ---------------------------------------------------------------------------

const failed = checks.filter((c) => !c.ok);
const ok = failed.length === 0 && report.verdict === 'PASS';
const result = {
  ok,
  passed: checks.length - failed.length,
  failed: failed.length,
  total: checks.length,
  checks,
  reportSummary: {
    verdict: report.verdict,
    checksPassed: report.checks.filter((c) => c.ok).length,
    checksTotal: report.checks.length,
    cachedHeadingReads: report.budget.headingReads,
    budgetLimit: report.budget.limit,
    maxPerHeading: report.budget.maxPerHeading,
    naive32: report.naive[32].headingReads,
    naive45: report.naive[45].headingReads,
    tieWinner: report.tie.winner,
    fidelityMaxDelta: report.fidelityMaxDelta,
  },
};

const summary = document.getElementById('test-summary');
summary.textContent = ok
  ? `浏览器真实 DOM 测试全部通过：${result.passed}/${result.total} 项断言（核验台 ${result.reportSummary.checksPassed}/${result.reportSummary.checksTotal}；缓存读取 ${result.reportSummary.cachedHeadingReads}/${result.reportSummary.budgetLimit}；朴素对照 ${result.reportSummary.naive32} 次超预算）`
  : `浏览器测试存在失败：${result.passed}/${result.total} 通过，${result.failed} 失败`;
summary.className = ok ? 'pass' : 'fail';

const out = document.getElementById('test-output');
out.textContent = logs.join('\n') + `\n\n===== 汇总：${result.passed}/${result.total} passed, ${result.failed} failed, verdict=${report.verdict} =====`;

const jsonEl = document.getElementById('browser-test-result');
jsonEl.textContent = JSON.stringify(result, null, 2);

document.title = ok ? 'BROWSER_TESTS_PASS' : 'BROWSER_TESTS_FAIL';
document.body.dataset.testResult = ok ? 'pass' : 'fail';

// 供无头脚本/控制台取用
window.__BROWSER_TEST_RESULT__ = result;
