import { renderReport } from './assert.js';
import {
  testSingleIntervalCoalescing,
  testThreeIntervalsWithPauses,
  testBoundaryHiddenFramesNeverDraw,
  testBoundaryResumeWithoutUpdates,
  testBoundaryZeroDurationToggle,
  testBoundaryClampBeyondRange,
  testBoundaryCleanFramesSkip,
  testNaiveControlMustFail,
} from './tests.js';

const suites = [
  testSingleIntervalCoalescing(),
  testThreeIntervalsWithPauses(),
  testBoundaryHiddenFramesNeverDraw(),
  testBoundaryResumeWithoutUpdates(),
  testBoundaryZeroDurationToggle(),
  testBoundaryClampBeyondRange(),
  testBoundaryCleanFramesSkip(),
  // 对照实现的“失败”是预期结果：用 expectedFail 标记，不计入套件失败
  Object.assign(testNaiveControlMustFail(), { expectedFail: true }),
];

const mount = document.getElementById('report');
const { total, failed } = renderReport(
  mount,
  suites.map((s) =>
    s.expectedFail
      ? { ...s, name: `${s.name} —— 预期失败（用于证明断言有区分度）` }
      : s,
  ),
);

// T4 是预期失败：真正的通过条件是前 7 个正确实现套件全过，且 T4 确实失败
const realSuites = suites.filter((s) => !s.expectedFail);
const control = suites.find((s) => s.expectedFail);
const realAllOk = realSuites.every((s) => s.ok);
const controlFailsAsExpected = !control.ok;

const banner = document.getElementById('banner');
const ok = realAllOk && controlFailsAsExpected;
banner.className = ok ? 'banner pass' : 'banner fail';
banner.innerHTML = ok
  ? `<strong>核验通过</strong>：正确实现 ${realSuites.length} 个套件 / ${realSuites.reduce((n, s) => n + s.count, 0)} 条断言全部通过；对照实现按预期失败 ${control.failedCount} 条。`
  : `<strong>核验未通过</strong>：正确实现失败 ${realSuites.filter((s) => !s.ok).length} 个套件；对照实现预期失败情况=${controlFailsAsExpected}。断言总数 ${total}，失败 ${failed}。`;

// 暴露给 headless 浏览器脚本抓取
window.__TEST_RESULT__ = {
  ok,
  realAllOk,
  controlFailsAsExpected,
  total,
  failed,
  suites: suites.map((s) => ({
    name: s.name,
    ok: s.ok,
    expectedFail: !!s.expectedFail,
    count: s.count,
    failedCount: s.failedCount,
  })),
};
console.log('TEST_RESULT', window.__TEST_RESULT__);
