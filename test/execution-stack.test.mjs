import { test } from 'node:test';
import assert from 'node:assert/strict';
import { runShippedBundleInVm } from './helpers.mjs';
import { loadShippedSourceMap } from './helpers.mjs';
import { resolveFrame, parseStackFrames } from '../src/core/resolver.js';
import { SCENARIOS, plan } from '../src/core/fixture-plan.js';

test('提交的单行 bundle 可在 Node vm 中真实执行并产出 5 个场景堆栈', () => {
  const collected = runShippedBundleInVm();
  assert.equal(collected.length, 5);
  assert.deepEqual(
    collected.map((c) => c.name),
    ['jia-l3', 'jia-l4', 'yi-l3', 'yi-l4', 'wrap-guard'],
  );
  for (const item of collected) {
    assert.match(item.stack, /Error:/, `${item.name} 堆栈含 Error`);
    assert.match(item.stack, /bundle\.js:1:\d+/, `${item.name} 堆栈指向单行 bundle`);
  }
});

test('真实 V8 堆栈顶帧经 SourceMap 准确落回甲/乙行，包装帧判为无原稿', async () => {
  const sm = await loadShippedSourceMap();
  const collected = runShippedBundleInVm();
  const byName = new Map(collected.map((c) => [c.name, c.stack]));
  const canonical = plan();

  for (const scenario of SCENARIOS) {
    const stack = byName.get(scenario.name);
    assert.ok(stack, `缺少场景 ${scenario.name}`);
    const frames = parseStackFrames(stack, 'bundle.js');
    assert.ok(frames.length >= 2, `${scenario.name} 至少含业务帧与运行器包装帧，实际 ${frames.length}`);

    // 顶帧 = 抛点所在函数帧；用换算后的 0 基列解析。
    const top = frames[0];
    const resolved = resolveFrame(sm, top.line, top.column);

    if (scenario.expect.status === 'original') {
      assert.equal(resolved.status, 'original', `${scenario.name} 顶帧应映射原稿`);
      assert.equal(resolved.source, scenario.expect.source, `${scenario.name} 来源单元`);
      assert.equal(resolved.sourceLine, scenario.expect.sourceLine, `${scenario.name} 原始行`);

      // 真实抛点列必须落在该 segment 的区间内（而不是被相邻段抢走）。
      const seg = canonical.segments.find((s) => s.id === scenario.atomId);
      assert.equal(resolved.segment.generatedColumn, seg.generatedColumn);
      assert.ok(top.column >= seg.generatedColumn && top.column < seg.intervalEnd,
        `${scenario.name} 真实列 ${top.column} 应在区间 [${seg.generatedColumn},${seg.intervalEnd})`);

      // 引擎原始 1 基列直接解析也应得到同一行（抛点位于区间深处，±1 不改变归因）。
      const rawResolved = resolveFrame(sm, top.rawLine, top.rawColumn);
      assert.equal(rawResolved.sourceLine, scenario.expect.sourceLine,
        `${scenario.name} 原始列 ${top.rawColumn} 归因稳健`);
    } else {
      assert.equal(resolved.status, 'no-original', `${scenario.name} 包装守卫顶帧必须无原稿`);
      const seg = canonical.segments.find((s) => s.id === scenario.atomId);
      assert.ok(top.column >= seg.generatedColumn && top.column < seg.intervalEnd,
        `wrap-guard 真实列 ${top.column} 应在包装区间 [${seg.generatedColumn},${seg.intervalEnd})`);
    }

    // 每条堆栈都包含至少一个落在包装段区间的帧（__run / 运行器调用点）。
    const wrapperFrames = frames.filter((f) => resolveFrame(sm, f.line, f.column).status === 'no-original');
    assert.ok(wrapperFrames.length >= 1, `${scenario.name} 堆栈中应有包装段帧`);
  }
});

test('真实堆栈中不出现把包装帧借成业务位置的错误归因', async () => {
  const sm = await loadShippedSourceMap();
  const collected = runShippedBundleInVm();
  for (const item of collected) {
    const frames = parseStackFrames(item.stack, 'bundle.js');
    for (const frame of frames) {
      const r = resolveFrame(sm, frame.line, frame.column);
      // 任何解析结果都必须自洽：original 帧的列一定在其映射区间内。
      if (r.status === 'original') {
        assert.ok(frame.column >= r.interval.start);
        if (r.interval.end !== null) assert.ok(frame.column < r.interval.end);
      }
    }
  }
});
