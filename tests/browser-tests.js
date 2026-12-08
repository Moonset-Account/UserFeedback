/**
 * 浏览器真实测试：OfflineAudioContext 恒幅输入离线渲染 + 逐采样断言。
 * 在 tests/index.html 中以 ES Module 加载，自动运行并把结果写入 DOM；
 * 无头 Chrome 通过 --dump-dom 读取 #summary 即可机器核验。
 */

'use strict';

import {
  SAMPLE_RATES,
  MAX_AMPLITUDE_ERROR,
  MONO_EVENT_BUDGET,
  ALL_SCENARIOS,
} from '../src/scenarios.js';
import { normalizeSegments, expectedGainAt, totalFrames } from '../src/segments.js';
import { planEnvelope, countEvents } from '../src/scheduler.js';
import { renderOffline } from '../src/renderer.js';

const TOL = MAX_AMPLITUDE_ERROR;

const checks = [];
function check(name, ok, detail = '') {
  checks.push({ name, ok, detail });
  const line = `${ok ? 'PASS' : 'FAIL'}  ${name}${detail ? '  — ' + detail : ''}`;
  console[ok ? 'log' : 'error'](line);
  return ok;
}

/** 整条参考包络与渲染数据逐采样比较，返回最大幅值误差与命中位置。 */
function envelopeError(segments, data) {
  let maxErr = 0;
  let at = -1;
  for (let frame = 0; frame < data.length; frame++) {
    const ref = expectedGainAt(segments, frame);
    const err = Math.abs(data[frame] - ref);
    if (err > maxErr) {
      maxErr = err;
      at = frame;
    }
  }
  return { maxErr, at };
}

/** 跨段首尾 + 2 点短段的显式命中断言。 */
function assertBoundaries(segments, data, label) {
  let ok = true;
  const failures = [];
  const segs = normalizeSegments(segments);

  segs.forEach((seg, i) => {
    // 段首必须命中该段首值（瞬间跳变后的值）
    const headErr = Math.abs(data[seg.start] - seg.value0);
    if (headErr > TOL) {
      ok = false;
      failures.push(`段${i}首帧#${seg.start} 期望=${seg.value0} 实际=${data[seg.start]}`);
    }
    // 只占两个采样点的短段：尾帧也必须命中原标记
    if (seg.frames === 2) {
      const wantTail = seg.type === 'linear' ? seg.value1 : seg.value0;
      const tailErr = Math.abs(data[seg.start + 1] - wantTail);
      if (tailErr > TOL) {
        ok = false;
        failures.push(`2点段${i}尾帧#${seg.start + 1} 期望=${wantTail} 实际=${data[seg.start + 1]}`);
      }
    }
  });

  // 跨段首尾：跳变两侧各取各的值
  for (let i = 1; i < segs.length; i++) {
    const b = segs[i].start;
    const before = expectedGainAt(segs, b - 1);
    const after = expectedGainAt(segs, b);
    if (before !== after) {
      if (Math.abs(data[b - 1] - before) > TOL || Math.abs(data[b] - after) > TOL) {
        ok = false;
        failures.push(`跳变@#${b} 前=${data[b - 1]}(期望${before}) 后=${data[b]}(期望${after})`);
      }
    }
  }
  check(`${label} 跨段首尾与2点短段命中原标记`, ok, failures.join('；') || '全部命中');
}

async function runCompactScenario(scenarioFactory, channels) {
  const scenario = scenarioFactory();
  const segments = normalizeSegments(scenario.segments);
  const frames = totalFrames(segments);

  for (const rate of SAMPLE_RATES) {
    const label = `[compact/${channels === 2 ? 'stereo' : 'mono'}/${rate}] ${scenario.name}`;
    const plan = planEnvelope(segments, rate, 'compact');
    const events = countEvents(plan);

    check(
      `${label} 段数=8`,
      segments.length === 8,
      `实际 ${segments.length} 段`
    );
    check(
      `${label} 每声道事件数 <= ${MONO_EVENT_BUDGET}`,
      events <= MONO_EVENT_BUDGET,
      `${events} 个事件（${frames} 帧）`
    );

    const t0 = performance.now();
    const rendered = await renderOffline({
      frames,
      sampleRate: rate,
      channels,
      planLeft: plan,
      planRight: plan,
    });
    const ms = (performance.now() - t0).toFixed(2);

    if (channels === 2) {
      // 双声道：逐采样比较两条声道，必须完全一致
      const [l, r] = rendered.channelData;
      let mismatches = 0;
      let firstAt = -1;
      for (let i = 0; i < l.length; i++) {
        if (l[i] !== r[i]) {
          mismatches++;
          if (firstAt < 0) firstAt = i;
        }
      }
      check(`${label} 双声道逐采样完全一致`, mismatches === 0,
        mismatches ? `不一致 ${mismatches} 处，首处 #${firstAt}` : `${l.length} 帧全等`);
    }

    rendered.channelData.forEach((data, ch) => {
      const { maxErr, at } = envelopeError(segments, data);
      check(
        `${label} ch${ch} 最大幅值误差 <= ${TOL}`,
        maxErr <= TOL,
        `maxErr=${maxErr.toExponential(3)} @帧${at}，渲染${ms}ms`
      );
    });

    assertBoundaries(segments, rendered.channelData[0], label);
  }
}

async function runNaiveSymptom() {
  const scenario = ALL_SCENARIOS[0]();
  const segments = normalizeSegments(scenario.segments);
  const rate = 44100;

  // 症状复现：逐采样点 setValueAtTime -> 182 帧 = 每声道 182 个事件
  const naive = planEnvelope(segments, rate, 'naive');
  check(
    '[naive/44100] 复现每声道 182 个调度事件的症状',
    countEvents(naive) === 182,
    `实际 ${countEvents(naive)} 个事件/声道（样本 ${scenario.frames} 帧）`
  );
  check(
    '[naive/44100] 182 事件违反单声道每轮 24 个预算',
    countEvents(naive) > MONO_EVENT_BUDGET,
    `182 > ${MONO_EVENT_BUDGET}`
  );

  // 声音“听起来正确”：naive 渲染结果本身仍与参考模型一致
  const renderedNaive = await renderOffline({
    frames: scenario.frames,
    sampleRate: rate,
    channels: 2,
    planLeft: naive,
    planRight: naive,
  });
  const errNaive = envelopeError(segments, renderedNaive.channelData[0]);
  check(
    '[naive/44100] 逐点调度数值上仍然正确（症状仅在事件数）',
    errNaive.maxErr <= TOL,
    `maxErr=${errNaive.maxErr.toExponential(3)}`
  );

  // compact 与 naive 渲染等价性
  const compact = planEnvelope(segments, rate, 'compact');
  const renderedCompact = await renderOffline({
    frames: scenario.frames,
    sampleRate: rate,
    channels: 2,
    planLeft: compact,
    planRight: compact,
  });
  let diff = 0;
  let at = -1;
  for (let i = 0; i < scenario.frames; i++) {
    const d = Math.abs(renderedCompact.channelData[0][i] - renderedNaive.channelData[0][i]);
    if (d > diff) {
      diff = d;
      at = i;
    }
  }
  check(
    '[44100] compact 与 naive 渲染结果等价（误差 <= 0.0001）',
    diff <= TOL,
    `最大差异=${diff.toExponential(3)} @帧${at}；compact=${countEvents(compact)}事件 vs naive=${countEvents(naive)}事件`
  );
}

async function run() {
  const root = document.getElementById('results');
  try {
    // 1) 达标方案：全部场景 × 双采样率 × 双声道/单声道
    for (const factory of ALL_SCENARIOS) {
      await runCompactScenario(factory, 2);
      await runCompactScenario(factory, 1);
    }
    // 2) 症状复现与等价性
    await runNaiveSymptom();

    // 3) 题目硬指标汇总
    const scenarioA = ALL_SCENARIOS[0]();
    const scenarioB = ALL_SCENARIOS[1]();
    for (const rate of SAMPLE_RATES) {
      const planA = planEnvelope(scenarioA.segments, rate, 'compact');
      const planB = planEnvelope(scenarioB.segments, rate, 'compact');
      check(
        `[汇总/${rate}] 182帧样本事件数达标`,
        countEvents(planA) <= MONO_EVENT_BUDGET,
        `${countEvents(planA)} <= ${MONO_EVENT_BUDGET}`
      );
      check(
        `[汇总/${rate}] 长段延长到45点（195帧）事件数仍达标`,
        countEvents(planB) <= MONO_EVENT_BUDGET,
        `${countEvents(planB)} <= ${MONO_EVENT_BUDGET}`
      );
    }
  } catch (err) {
    check('测试运行器异常', false, err && err.stack ? err.stack : String(err));
  }

  const failed = checks.filter((c) => !c.ok);
  const passed = checks.length - failed.length;

  root.innerHTML = checks
    .map(
      (c) =>
        `<div class="check ${c.ok ? 'ok' : 'bad'}"><b>${c.ok ? 'PASS' : 'FAIL'}</b> ${c.name}${
          c.detail ? `<span class="detail">${c.detail}</span>` : ''
        }</div>`
    )
    .join('');

  const summary = document.getElementById('summary');
  summary.textContent = failed.length
    ? `FAILURES: ${failed.length} / ${checks.length} 项断言失败`
    : `ALL TESTS PASSED (${passed} 项断言，容差 ${TOL})`;
  summary.className = failed.length ? 'summary bad' : 'summary ok';
  document.title = failed.length
    ? `FAIL ${failed.length}/${checks.length}`
    : `PASS ${passed}/${checks.length}`;
  window.__TEST_RESULT__ = { passed, failed: failed.length, checks };
}

run();
