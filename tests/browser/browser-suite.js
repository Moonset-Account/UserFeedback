/**
 * tests/browser/browser-suite.js
 * 在真实浏览器（由 run.html 加载，CDP 运行器或人工打开均可）中执行的
 * 前端功能 + 性能 + 计量测试。全部使用合成数据与 localhost 模块。
 *
 * 结果写入 window.__TEST_RESULTS__ 并渲染到页面；
 * tests/browser/run-browser-tests.mjs 通过 CDP 读取该结果并作为进程退出码依据。
 */

import {
  POOL_SIZE,
  buildReplayScript,
  businessId,
  selectionSignature,
} from '../../src/model.js';
import { KeyedCandidateList } from '../../src/candidate-list.js';
import { RebuildCandidateList } from '../../src/rebuild-list.js';
import { CompositionInput } from '../../src/composition.js';
import { InsertionMeter } from '../../src/metrics.js';
import { ScenarioEngine } from '../../src/engine.js';
import { checkRoundState, captureRowIdentity } from '../../src/verify.js';
import { bindCandidateKeyboard } from '../../src/keyboard.js';

const testDefs = [];
function it(name, fn) {
  testDefs.push({ name, fn });
}

function assert(condition, message) {
  if (!condition) {
    throw new Error(message || 'assertion failed');
  }
}
function assertEq(actual, expected, message) {
  if (!Object.is(actual, expected)) {
    throw new Error(
      `${message || 'assertEq'}: expected ${JSON.stringify(expected)}, got ${JSON.stringify(actual)}`,
    );
  }
}
function assertDeepEq(actual, expected, message) {
  const a = JSON.stringify(actual);
  const e = JSON.stringify(expected);
  if (a !== e) {
    throw new Error(`${message || 'assertDeepEq'}:\n  expected ${e}\n  got      ${a}`);
  }
}

const fixturesRoot = document.getElementById('fixtures');

/** 创建一个挂载在真实文档中的测试夹具。 */
function mountFixture({ mode = 'keyed', poolSize = POOL_SIZE, caption = '' } = {}) {
  const block = document.createElement('div');
  block.className = 'fixture-block';
  const captionEl = document.createElement('div');
  captionEl.className = 'fixture-caption';
  captionEl.textContent = caption || `fixture: ${mode}, pool=${poolSize}`;
  const input = document.createElement('input');
  input.type = 'text';
  input.autocomplete = 'off';
  input.spellcheck = false;
  input.setAttribute('aria-label', 'fixture composition input');
  const list = document.createElement('div');
  list.className = 'candidate-list';
  list.setAttribute('role', 'listbox');
  list.setAttribute('aria-label', 'fixture candidate list');
  block.append(captionEl, input, list);
  fixturesRoot.appendChild(block);

  const pool = Array.from({ length: poolSize }, (_, i) => {
    const bizNo = i + 1;
    return {
      id: businessId(bizNo),
      bizNo,
      label: `合成候选${String(bizNo).padStart(2, '0')}`,
      reading: `synthetic-${String(bizNo).padStart(4, '0')}`,
    };
  });

  const meter = new InsertionMeter(list);
  meter.setPhase('init');
  const ListCtor = mode === 'rebuild' ? RebuildCandidateList : KeyedCandidateList;
  const candidateList = new ListCtor(list, { inputEl: input, candidates: pool, meter });
  const composition = new CompositionInput(input);
  input.focus();
  meter.beginReplay();

  return {
    block, input, list, pool, meter, candidateList, composition,
    appLike: { list: candidateList, composition, input },
    destroy() {
      meter.disconnect();
      block.remove();
    },
  };
}

// ---------------------------------------------------------------------------
// 测试 1：正确实现 · 32 轮 · 题面全部功能不变量 + 每轮插入预算
// ---------------------------------------------------------------------------
it('【正常】Keyed 实现 32 轮：顺序/焦点业务编号/节点身份/选区/文本全部延续，每轮插入≤1', async () => {
  const fx = mountFixture({ mode: 'keyed', caption: 'T1 keyed × 32' });
  try {
    const script = buildReplayScript({ rounds: 32, poolSize: 32 });
    const identityBefore = captureRowIdentity(fx.list);
    assertEq(identityBefore.size, 32, '初始应有 32 个行节点');

    // 每轮“应用后立即断言”，避免在最终 DOM 上检查历史轮次。
    const engine = new ScenarioEngine({
      list: fx.candidateList, composition: fx.composition, meter: fx.meter, script,
    });
    const failures = [];
    for (const round of script.rounds) {
      const report = engine.step();
      assertEq(report.insertCount, 1, `r${round.round} 脚本保证一次真实移动，插入计数应为 1`);
      failures.push(...checkRoundState(fx.appLike, round, report.insertCount));
    }
    assertEq(failures.length, 0, `逐轮不变量失败:\n${failures.slice(0, 20).join('\n')}`);

    const summary = fx.meter.summary();
    assertEq(summary.apiMaxPerRound, 1, '32 轮脚本每轮都是一次真实 move-to-front，最大单轮插入应为 1');
    assertEq(summary.replayApiTotal, 32, '回放期间 API 插入调用合计应为 32（每轮一次节点移动）');
    assertEq(summary.replayCreated, 0, '正确实现回放期间不得新建行节点');
    assertEq(summary.initCreated, 32, '首次建立 32 行应单独计数');
    assertEq(summary.initApiTotal, 32, '首次建立的 32 次 appendChild 单独计入 init');
    assertEq(summary.rowCount, 32, '列表行节点总数始终为 32');

    // 节点身份：32 个业务编号对应的 DOM 节点必须全部是同一个实例
    let sameIdentity = 0;
    for (const [bizId, element] of identityBefore) {
      if (fx.candidateList.getRowElement(bizId) === element) {
        sameIdentity += 1;
      }
    }
    assertEq(sameIdentity, 32, '32 个行节点身份全部延续（同一 DOM 实例）');
    assertEq(fx.list.querySelectorAll('[data-row="true"]').length, 32);

    // 选区序列确实发生过变化，且方向覆盖三类
    const signatures = new Set(script.rounds.map((r) => selectionSignature(r.selection)));
    assert(signatures.size >= 8, `选区状态应多样，实际签名数 ${signatures.size}`);
    const directions = new Set(script.rounds.map((r) => r.selection.direction));
    assert(directions.has('forward') && directions.has('backward') && directions.has('none'),
      '选区方向应覆盖 forward/backward/none');

    await fx.meter.flush();
    return {
      info: {
        apiMaxPerRound: summary.apiMaxPerRound,
        replayApiTotal: summary.replayApiTotal,
        replayCreated: summary.replayCreated,
        moAddedTotalAfterFlush: fx.meter.moAddedTotal,
        selectionSignatures: signatures.size,
      },
    };
  } finally {
    fx.destroy();
  }
});

// ---------------------------------------------------------------------------
// 测试 2：MutationObserver 口径逐轮差值 ≤ 1（真实 DOM 变更观测）
// ---------------------------------------------------------------------------
it('【性能口径】MutationObserver 观测：32 轮每轮新增行节点 ≤ 1', async () => {
  const fx = mountFixture({ mode: 'keyed', caption: 'T2 MutationObserver 逐轮' });
  try {
    await fx.meter.flush(); // 先让首次建立的 32 条 added 记录投递
    const moAtInit = fx.meter.moAddedTotal;
    assertEq(moAtInit, 32, `首次建立 MO 新增应为 32，实际 ${moAtInit}`);

    const script = buildReplayScript({ rounds: 32, poolSize: 32 });
    const engine = new ScenarioEngine({
      list: fx.candidateList, composition: fx.composition, meter: fx.meter, script,
    });
    const deltas = [];
    for (let i = 0; i < script.rounds.length; i += 1) {
      const before = fx.meter.moAddedTotal;
      engine.step();
      await fx.meter.flush();
      const delta = fx.meter.moAddedTotal - before;
      deltas.push(delta);
      assert(delta <= 1, `第 ${i + 1} 轮 MO 新增行节点 ${delta} > 1`);
    }
    const sumDelta = deltas.reduce((a, b) => a + b, 0);
    assert(sumDelta <= 32, `32 轮 MO 新增合计 ${sumDelta} 应 ≤ 32`);
    return { info: { moDeltas: deltas.join(','), moReplayTotal: sumDelta } };
  } finally {
    fx.destroy();
  }
});

// ---------------------------------------------------------------------------
// 测试 3：45 轮连续回放 + 焦点按业务编号回绕 + 耗时
// ---------------------------------------------------------------------------
it('【正常+边界】Keyed 实现 45 轮：焦点沿业务编号 1..32 回绕到 1..13，预算与身份保持，耗时可控', async () => {
  const fx = mountFixture({ mode: 'keyed', caption: 'T3 keyed × 45' });
  try {
    const script = buildReplayScript({ rounds: 45, poolSize: 32 });
    assertEq(script.rounds.length, 45);

    // 脚本侧焦点序列：BIZ-0001..BIZ-0032 后回到 BIZ-0001..BIZ-0013
    const expectedFocus = [];
    for (let r = 1; r <= 45; r += 1) {
      expectedFocus.push(businessId(((r - 1) % 32) + 1));
    }
    assertDeepEq(script.rounds.map((r) => r.focusId), expectedFocus, '焦点应按业务编号逐轮移动并回绕');

    const identityBefore = captureRowIdentity(fx.list);
    const stepMs = [];
    const totalStart = performance.now();
    const engine = new ScenarioEngine({
      list: fx.candidateList, composition: fx.composition, meter: fx.meter, script,
    });
    const failures = [];
    for (const round of script.rounds) {
      const t0 = performance.now();
      const report = engine.step();
      stepMs.push(performance.now() - t0);
      failures.push(...checkRoundState(fx.appLike, round, report.insertCount));
    }
    const totalMs = performance.now() - totalStart;

    assertEq(failures.length, 0, `45 轮不变量失败:\n${failures.slice(0, 20).join('\n')}`);
    const summary = fx.meter.summary();
    assertEq(summary.apiMaxPerRound, 1, '45 轮最大单轮插入仍为 1');
    assertEq(summary.replayApiTotal, 45, '45 轮共 45 次移动插入');
    assertEq(summary.replayCreated, 0, '45 轮零新建行节点');
    assertEq(summary.rowCount, 32);

    let sameIdentity = 0;
    for (const [bizId, element] of identityBefore) {
      if (fx.candidateList.getRowElement(bizId) === element) sameIdentity += 1;
    }
    assertEq(sameIdentity, 32, '45 轮后 32 个节点身份仍全部延续');

    const maxStepMs = Math.max(...stepMs);
    const sorted = stepMs.slice().sort((a, b) => a - b);
    const medianStepMs = sorted[Math.floor(sorted.length / 2)];
    // 性能验收以“整段回放总耗时 + 中位数单轮”为准；单轮最大值在共享/ Rosetta
    // headless 环境下可能有调度毛刺，给一个宽松但仍能抓住病态重建的上限。
    assert(totalMs < 1000, `45 轮同步应用总耗时 ${totalMs.toFixed(1)}ms 超过 1000ms 预算`);
    assert(medianStepMs < 20, `单轮中位数耗时 ${medianStepMs.toFixed(2)}ms 超过 20ms`);
    assert(maxStepMs < 500, `单轮最大耗时 ${maxStepMs.toFixed(2)}ms 超过 500ms 上限`);
    return { info: { totalMs: totalMs.toFixed(2), medianStepMs: medianStepMs.toFixed(2), maxStepMs: maxStepMs.toFixed(2), apiMaxPerRound: summary.apiMaxPerRound } };
  } finally {
    fx.destroy();
  }
});

// ---------------------------------------------------------------------------
// 测试 4：缺陷复现页同款实现 · 32 轮精确复现 1024 个插入行节点
// ---------------------------------------------------------------------------
it('【缺陷对照】整表重建实现 32 轮精确产生 1024 次行节点插入与 1024 个新节点，身份全部更换', async () => {
  const fx = mountFixture({ mode: 'rebuild', caption: 'T4 rebuild × 32（复现题面 1024）' });
  try {
    await fx.meter.flush();
    assertEq(fx.meter.moAddedTotal, 32, '缺陷实现首次建立也是 32 行');
    const identityBefore = captureRowIdentity(fx.list);

    const script = buildReplayScript({ rounds: 32, poolSize: 32 });
    const engine = new ScenarioEngine({
      list: fx.candidateList, composition: fx.composition, meter: fx.meter, script,
    });

    // 即便整表重建，“最新顺序/焦点/文本/选区”在功能层面仍应正确；
    // 注意这里不传 insertCount —— ≤1 预算正是缺陷实现违反的验收口径，由下方计数断言核对。
    const failures = [];
    for (const round of script.rounds) {
      const report = engine.step();
      assertEq(report.insertCount, 32, `缺陷实现第 ${round.round} 轮应插入 32 行`);
      failures.push(...checkRoundState(fx.appLike, round));
    }
    assertEq(failures.length, 0, `缺陷实现的功能状态检查（不应失败）:\n${failures.slice(0, 10).join('\n')}`);

    const summary = fx.meter.summary();
    assertEq(summary.apiByRound.length, 32, '应有 32 个轮次桶');
    for (let r = 0; r < 32; r += 1) {
      assertEq(summary.apiByRound[r], 32, `缺陷实现第 ${r + 1} 轮应插入 32 行，实际 ${summary.apiByRound[r]}`);
    }
    assertEq(summary.replayApiTotal, 1024, '题面口径：32 轮 × 32 行 = 1024 次插入调用');
    assertEq(summary.replayCreated, 1024, '题面口径：回放期间实际新建 1024 个行节点');
    assertEq(summary.apiMaxPerRound, 32, '缺陷实现单轮插入 32，远超 ≤1 预算');
    assertEq(summary.rowCount, 32, '容器内最终仍只有 32 个行节点（旧节点被移除）');

    await fx.meter.flush();
    const moReplayAdded = fx.meter.moAddedTotal - 32;
    assertEq(moReplayAdded, 1024, `MutationObserver 口径回放新增应为 1024，实际 ${moReplayAdded}`);

    // 节点身份全部更换
    let sameIdentity = 0;
    for (const [bizId, element] of identityBefore) {
      if (fx.candidateList.getRowElement(bizId) === element) sameIdentity += 1;
    }
    assertEq(sameIdentity, 0, '整表重建后不应有任何旧行节点实例被复用');

    return { info: { replayApiTotal: summary.replayApiTotal, replayCreated: summary.replayCreated, moReplayAdded, sameIdentity } };
  } finally {
    fx.destroy();
  }
});

// ---------------------------------------------------------------------------
// 测试 5：边界 · 候选池只有 1 个业务编号（mover 恒为队首，0 插入）
// ---------------------------------------------------------------------------
it('【边界】单候选池 × 32 轮：每轮无需移动，插入 0，状态与身份保持', () => {
  const fx = mountFixture({ mode: 'keyed', poolSize: 1, caption: 'T5 pool=1 × 32' });
  try {
    const script = buildReplayScript({ rounds: 32, poolSize: 1 });
    assertEq(script.rounds.length, 32);
    const identityBefore = captureRowIdentity(fx.list);
    const engine = new ScenarioEngine({
      list: fx.candidateList, composition: fx.composition, meter: fx.meter, script,
    });

    const failures = [];
    for (const round of script.rounds) {
      const report = engine.step();
      assertEq(report.insertCount, 0, `单候选第 ${round.round} 轮不应有插入`);
      failures.push(...checkRoundState(fx.appLike, round, report.insertCount));
    }
    assertEq(failures.length, 0, failures.join('\n'));

    const summary = fx.meter.summary();
    assertEq(summary.apiMaxPerRound, 0, '唯一候选已在队首时不应有插入');
    assertEq(summary.replayApiTotal, 0, '单候选 32 轮插入合计应为 0');
    assertEq(summary.replayCreated, 0);
    assertEq(summary.rowCount, 1);
    const onlyId = businessId(1);
    assertEq(fx.candidateList.getRowElement(onlyId), identityBefore.get(onlyId), '唯一行节点身份延续');
    return { info: { poolSize: 1, apiTotal: summary.replayApiTotal } };
  } finally {
    fx.destroy();
  }
});

// ---------------------------------------------------------------------------
// 测试 6：边界 · 手动构造“mover 已在队首”的轮次 + 选区极值
// ---------------------------------------------------------------------------
it('【边界】mover 已在队首时 0 次插入；选区起止 0/末尾/反向整段均可精确延续', () => {
  const fx = mountFixture({ mode: 'keyed', caption: 'T6 已在队首 + 选区极值' });
  try {
    // 6a. 当前顺序即初始顺序，把队首 BIZ-0001 当作 mover 再同步一次
    const initialOrder = fx.candidateList.currentOrderIds();
    assertEq(initialOrder[0], businessId(1));
    fx.meter.setRound(1);
    fx.composition.apply({ draft: 'edge', selection: { start: 0, end: 0, direction: 'none' } });
    const result = fx.candidateList.sync(initialOrder, businessId(7));
    assertEq(result.moves, 0, '顺序未变时对账计划应为 0 移动');
    assertEq(fx.meter.apiByRound[0] ?? 0, 0, '没有插入调用');
    const problems1 = checkRoundState(
      fx.appLike,
      { round: 1, orderAfter: initialOrder, focusId: businessId(7), draft: 'edge',
        selection: { start: 0, end: 0, direction: 'none' } },
      0,
    );
    assertEq(problems1.length, 0, problems1.join('\n'));

    // 6b. 选区极值：末尾折叠 + 反向选择整段（长度 5）
    const cases = [
      { draft: 'abcde', selection: { start: 5, end: 5, direction: 'none' } },
      { draft: 'abcde', selection: { start: 0, end: 5, direction: 'backward' } },
      { draft: 'abcde', selection: { start: 1, end: 4, direction: 'forward' } },
    ];
    for (let i = 0; i < cases.length; i += 1) {
      const c = cases[i];
      fx.composition.apply(c);
      const read = fx.composition.readSelection();
      assertEq(read.start, c.selection.start, `case${i} start`);
      assertEq(read.end, c.selection.end, `case${i} end`);
      if (c.selection.direction !== 'none') {
        assertEq(read.direction, c.selection.direction, `case${i} direction`);
      }
      assertEq(fx.input.value, c.draft, `case${i} draft`);
    }
    return { info: { edgeCases: cases.length } };
  } finally {
    fx.destroy();
  }
});

// ---------------------------------------------------------------------------
// 测试 7：性能压力 · 64 候选 × 100 轮，插入预算与节点总数仍然成立
// ---------------------------------------------------------------------------
it('【性能压力】64 候选 × 100 轮：每轮≤1 插入、零新建、节点数稳定、总耗时有界', () => {
  const fx = mountFixture({ mode: 'keyed', poolSize: 64, caption: 'T7 stress 64×100' });
  try {
    const script = buildReplayScript({ rounds: 100, poolSize: 64, seed: 77 });
    const identityBefore = captureRowIdentity(fx.list);
    const engine = new ScenarioEngine({
      list: fx.candidateList, composition: fx.composition, meter: fx.meter, script,
    });
    const t0 = performance.now();
    const stressFailures = [];
    for (const round of script.rounds) {
      const report = engine.step();
      if (report.insertCount > 1) {
        stressFailures.push(`r${round.round} insert=${report.insertCount}`);
      }
      stressFailures.push(...checkRoundState(fx.appLike, round, report.insertCount).map((p) => `r${round.round} ${p}`));
    }
    const totalMs = performance.now() - t0;
    assertEq(stressFailures.length, 0, `压力回放逐轮检查失败:\n${stressFailures.slice(0, 10).join('\n')}`);

    const summary = fx.meter.summary();
    assertEq(summary.apiMaxPerRound, 1, '压力下最大单轮插入仍为 1');
    assertEq(summary.replayApiTotal, 100, '100 轮 = 100 次移动插入');
    assertEq(summary.replayCreated, 0, '压力下仍零新建行节点');
    assertEq(summary.rowCount, 64, '节点总数稳定为 64，无泄漏');
    let sameIdentity = 0;
    for (const [bizId, element] of identityBefore) {
      if (fx.candidateList.getRowElement(bizId) === element) sameIdentity += 1;
    }
    assertEq(sameIdentity, 64, '压力后 64 个节点身份全部延续');
    assert(totalMs < 2000, `100 轮同步应用耗时 ${totalMs.toFixed(1)}ms 超过 2000ms`);

    return { info: { pool: 64, rounds: 100, totalMs: totalMs.toFixed(2) } };
  } finally {
    fx.destroy();
  }
});

// ---------------------------------------------------------------------------
// 测试 8：真实键盘交互绑定（↑/↓/Enter/Esc）按当前顺序移动业务焦点
// ---------------------------------------------------------------------------
it('【交互】键盘 ArrowDown/Up/Enter/Esc 经共享绑定驱动 aria-activedescendant', () => {
  const fx = mountFixture({ mode: 'keyed', poolSize: 8, caption: 'T8 keyboard' });
  try {
    const selected = [];
    const escaped = [];
    const binding = bindCandidateKeyboard(fx.input, fx.candidateList, {
      onSelect: (id) => selected.push(id),
      onEscape: () => escaped.push(true),
    });
    fx.candidateList.setFocus(businessId(1));
    fx.input.focus();

    const press = (key) => {
      fx.input.dispatchEvent(new KeyboardEvent('keydown', {
        key, bubbles: true, cancelable: true,
      }));
    };

    press('ArrowDown');
    assertEq(fx.candidateList.getFocusId(), businessId(2), 'ArrowDown 到业务编号 0002');
    assertEq(fx.input.getAttribute('aria-activedescendant'), `candidate-row-${businessId(2)}`,
      'aria-activedescendant 指向新焦点行节点');
    press('ArrowDown');
    assertEq(fx.candidateList.getFocusId(), businessId(3));
    press('ArrowUp');
    assertEq(fx.candidateList.getFocusId(), businessId(2), 'ArrowUp 回到 0002');
    press('Enter');
    assertDeepEq(selected, [businessId(2)], 'Enter 提交当前焦点业务编号');
    press('Escape');
    assertEq(fx.candidateList.getFocusId(), null, 'Esc 清除焦点');
    assertEq(escaped.length, 1, 'Esc 回调触发一次');

    // 轮换后键盘导航按“最新展示顺序”而非业务编号顺序
    fx.candidateList.sync([businessId(5), businessId(1), businessId(2), businessId(3),
      businessId(4), businessId(6), businessId(7), businessId(8)], businessId(5));
    press('ArrowDown');
    assertEq(fx.candidateList.getFocusId(), businessId(1), '轮换后 ArrowDown 跳到新顺序第二位');

    binding.unbind();
    return { info: { keys: 'ArrowDown/Up/Enter/Escape' } };
  } finally {
    fx.destroy();
  }
});

// ---------------------------------------------------------------------------
// 测试 9：共享自检器 runSyncReplayCheck 对正确实现返回 ok
// ---------------------------------------------------------------------------
it('【测试自身有效性】共享 runSyncReplayCheck 对 Keyed 32 轮返回 ok 且指标齐全', async () => {
  // 动态导入 verify 以复用其导出（这里直接静态导入也可，保持与应用同一函数）
  const { runSyncReplayCheck } = await import('../../src/verify.js');
  const fx = mountFixture({ mode: 'keyed', caption: 'T9 shared checker' });
  try {
    const script = buildReplayScript({ rounds: 32, poolSize: 32 });
    const check = runSyncReplayCheck({ ...fx.appLike, meter: fx.meter }, script);
    assertEq(check.ok, true, `共享自检应通过: ${check.failures.slice(0, 5).join(';')}`);
    assertEq(check.checkedRounds, 32);
    assertEq(check.metrics.apiMaxPerRound, 1);
    assertEq(check.metrics.replayCreated, 0);
    return { info: { checkedRounds: check.checkedRounds } };
  } finally {
    fx.destroy();
  }
});

// ---------------------------------------------------------------------------
// 运行器：顺序执行、捕获异常、渲染、写 window.__TEST_RESULTS__
// ---------------------------------------------------------------------------
function renderResults(results) {
  const summary = document.getElementById('test-summary');
  const list = document.getElementById('test-list');
  const passed = results.filter((r) => r.ok).length;
  const failed = results.length - passed;
  summary.innerHTML =
    `浏览器集成测试：<span class="pass-count">${passed} 通过</span> / ` +
    `<span class="${failed ? 'fail-count' : ''}">${failed} 失败</span> / 共 ${results.length} 项`;
  list.innerHTML = '';
  for (const result of results) {
    const item = document.createElement('div');
    item.className = `test-item ${result.ok ? 'pass' : 'fail'}`;
    const name = document.createElement('div');
    name.className = 'test-name';
    name.textContent = `${result.ok ? '✓' : '✗'} ${result.name}`;
    const meta = document.createElement('span');
    meta.className = 'test-meta';
    meta.textContent = `${result.durationMs}ms`;
    name.appendChild(meta);
    item.appendChild(name);
    if (result.info) {
      const info = document.createElement('div');
      info.className = 'test-info';
      info.textContent = typeof result.info === 'string' ? result.info : JSON.stringify(result.info);
      item.appendChild(info);
    }
    if (!result.ok) {
      const error = document.createElement('div');
      error.className = 'test-error';
      error.textContent = result.error || 'unknown error';
      item.appendChild(error);
    }
    list.appendChild(item);
  }
}

async function runAll() {
  const results = [];
  for (const testDef of testDefs) {
    const started = performance.now();
    try {
      const ret = await testDef.fn();
      results.push({
        name: testDef.name,
        ok: true,
        durationMs: Math.round(performance.now() - started),
        info: ret && ret.info ? ret.info : null,
      });
    } catch (error) {
      results.push({
        name: testDef.name,
        ok: false,
        durationMs: Math.round(performance.now() - started),
        error: error && error.stack ? error.stack : String(error),
      });
    }
  }
  const finished = {
    finishedAt: new Date().toISOString(),
    total: results.length,
    passed: results.filter((r) => r.ok).length,
    failed: results.filter((r) => !r.ok).length,
    results,
  };
  window.__TEST_RESULTS__ = finished;
  renderResults(results);
  document.title = `浏览器测试 ${finished.passed}/${finished.total} 通过`;
  // 便于 CDP 运行器与人工观察
  console.log(`[browser-suite] ${finished.passed}/${finished.total} passed`);
}

runAll();
