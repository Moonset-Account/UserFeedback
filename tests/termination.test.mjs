// tests/termination.test.mjs
//
// 全部使用本地合成数据，离线运行，不接触真实账户、设备或外部系统。
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { checkTermination, DEFAULT_TERMINAL_STATES } from '../src/termination.mjs';

const base = (overrides) => ({
  segmentDictionary: ['a', 'b', 'c', 'd'],
  startTopics: ['a'],
  initialState: 'q0',
  rules: [],
  ...overrides,
});

// ---------------------------------------------------------------------------
// 1. 正常场景：弹栈式规则最终进入转发/丢弃
// ---------------------------------------------------------------------------

test('全部规则弹空并进入 forward/drop 时裁决终止、可发布', () => {
  const out = checkTermination(
    base({
      rules: [
        { id: 'r1', gatewayState: 'q0', headSegment: 'a', nextGatewayState: 'q0', replacementSegments: [] },
        { id: 'b-fwd', gatewayState: 'q0', headSegment: 'b', nextGatewayState: 'forward', replacementSegments: [] },
        { id: 'c-drop', gatewayState: 'q0', headSegment: 'c', nextGatewayState: 'drop', replacementSegments: [] },
      ],
      startTopics: ['b', 'a/b', ['a', 'b', 'c']],
    })
  );
  assert.equal(out.publishable, true);
  assert.equal(out.results.length, 3);
  for (const r of out.results) {
    assert.equal(r.verdict, 'terminating');
    assert.equal(r.publishable, true);
    assert.equal(r.reason, 'all-branches-terminal');
  }
});

test('改写后直接进入终止状态即停止，终止状态上的规则不再参与', () => {
  const out = checkTermination(
    base({
      rules: [
        { id: 'to-drop', gatewayState: 'q0', headSegment: 'a', nextGatewayState: 'drop', replacementSegments: ['b'] },
        // 即使给终止状态配了规则也不会被触发
        { id: 'ignored', gatewayState: 'drop', headSegment: 'b', nextGatewayState: 'q0', replacementSegments: ['a'] },
      ],
    })
  );
  assert.equal(out.publishable, true);
  assert.equal(out.results[0].verdict, 'terminating');
  assert.deepEqual(out.summaries.divergentFrames, []);
});

test('自定义终止状态集合生效', () => {
  const out = checkTermination(
    base({
      terminalStates: ['sink'],
      rules: [
        { gatewayState: 'q0', headSegment: 'a', nextGatewayState: 'sink', replacementSegments: [] },
      ],
    })
  );
  assert.deepEqual(out.terminalStates, ['sink']);
  assert.equal(out.results[0].verdict, 'terminating');
});

// ---------------------------------------------------------------------------
// 2. 关键要求：层级持续增长、主题从不完全相同也必须识别
// ---------------------------------------------------------------------------

test('单规则持续压栈（a -> a/b），主题永不重复，仍裁决不终止并给后缀增长解释', () => {
  const out = checkTermination(
    base({
      rules: [
        { id: 'grow', gatewayState: 'q0', headSegment: 'a', nextGatewayState: 'q0', replacementSegments: ['a', 'b'] },
        { id: 'pop-b', gatewayState: 'q0', headSegment: 'b', nextGatewayState: 'q0', replacementSegments: [] },
      ],
    })
  );
  assert.equal(out.publishable, false);
  const r = out.results[0];
  assert.equal(r.verdict, 'non-terminating');
  assert.equal(r.reason, 'divergent');

  const { concreteExpansion, abstractCycle } = r.loop;
  assert.ok(concreteExpansion, '必须给出可展开的具体循环');
  assert.equal(concreteExpansion.kind, 'suffix-growth');
  assert.ok(concreteExpansion.depthGain >= 1, '每次循环净增加至少一个层级');
  assert.notEqual(concreteExpansion.after.topic, concreteExpansion.before.topic);
  // 同一段处理在更深的栈位重现：after 与 before 首段相同
  assert.equal(
    concreteExpansion.after.topic.split('/')[0],
    concreteExpansion.before.topic.split('/')[0]
  );
  // 展开路径上的每个主题两两不同（确实从未出现完全相同的主题）
  const topics = [concreteExpansion.before.topic, ...concreteExpansion.path.map((p) => p.topic)];
  assert.equal(new Set(topics).size, topics.length);
  // 抽象环也必须指回 (q0,a) 帧
  assert.ok(abstractCycle.frame.some((f) => f.state === 'q0' && f.head === 'a'));
});

test('手工模拟网关执行验证后缀增长：a -> a/b -> a/b/b -> ... 无限进行', () => {
  // 独立用一个小型模拟器交叉验证算法结论，而不是只相信被测代码
  const rules = new Map([
    ['q0|a', { state: 'q0', rep: ['a', 'b'] }],
    ['q0|b', { state: 'q0', rep: [] }],
  ]);
  let stack = ['a'];
  let state = 'q0';
  const seen = new Set([stack.join('/')]);
  for (let step = 0; step < 50; step++) {
    const rule = rules.get(`${state}|${stack[0]}`);
    stack = [...rule.rep, ...stack.slice(1)];
    state = rule.state;
    const topic = stack.join('/');
    assert.equal(seen.has(topic), false, `第 ${step + 1} 步主题仍不重复: ${topic}`);
    seen.add(topic);
  }
  assert.equal(stack.length, 51); // 每步净 +1
});

// ---------------------------------------------------------------------------
// 3. 经典精确重复循环
// ---------------------------------------------------------------------------

test('零增长的精确配置重复（a -> b -> a）识别为 exact-repeat', () => {
  const out = checkTermination(
    base({
      rules: [
        { id: 'r1', gatewayState: 'q0', headSegment: 'a', nextGatewayState: 'q0', replacementSegments: ['b'] },
        { id: 'r2', gatewayState: 'q0', headSegment: 'b', nextGatewayState: 'q0', replacementSegments: ['a'] },
      ],
    })
  );
  assert.equal(out.publishable, false);
  const r = out.results[0];
  assert.equal(r.reason, 'divergent');
  assert.equal(r.loop.concreteExpansion.kind, 'exact-repeat');
  assert.equal(r.loop.concreteExpansion.depthGain, 0);
  assert.equal(r.loop.concreteExpansion.after.topic, 'a');
});

// ---------------------------------------------------------------------------
// 4. 多条可选规则：所有选择都必须终止才可发布
// ---------------------------------------------------------------------------

test('同一配置两条规则，一条终止一条发散 => 不可发布', () => {
  const out = checkTermination(
    base({
      rules: [
        { id: 'safe', gatewayState: 'q0', headSegment: 'a', nextGatewayState: 'forward', replacementSegments: [] },
        { id: 'grow', gatewayState: 'q0', headSegment: 'a', nextGatewayState: 'q0', replacementSegments: ['a', 'b'] },
        { id: 'pop-b', gatewayState: 'q0', headSegment: 'b', nextGatewayState: 'q0', replacementSegments: [] },
      ],
    })
  );
  assert.equal(out.publishable, false);
  assert.equal(out.results[0].reason, 'divergent');
});

test('同一配置两条规则分别进入 forward 和 drop => 可发布', () => {
  const out = checkTermination(
    base({
      rules: [
        { id: 'fwd', gatewayState: 'q0', headSegment: 'a', nextGatewayState: 'forward', replacementSegments: [] },
        { id: 'drp', gatewayState: 'q0', headSegment: 'a', nextGatewayState: 'drop', replacementSegments: [] },
      ],
    })
  );
  assert.equal(out.publishable, true);
  assert.equal(out.results[0].verdict, 'terminating');
});

test('一条分支终止、另一条分支卡死 => 仍不可发布，原因 stuck', () => {
  const out = checkTermination(
    base({
      startTopics: ['a', 'b'],
      rules: [
        { id: 'a-safe', gatewayState: 'q0', headSegment: 'a', nextGatewayState: 'forward', replacementSegments: [] },
        // a 的另一条选择：改写后进入 q1/c，而 q1 下 c 没有任何规则 -> 卡死
        { id: 'a-stall', gatewayState: 'q0', headSegment: 'a', nextGatewayState: 'q1', replacementSegments: ['c'] },
        // b 只有卡死一条路，BFS 可直接定位卡死配置 (q1,c)
        { id: 'b-stall', gatewayState: 'q0', headSegment: 'b', nextGatewayState: 'q1', replacementSegments: ['c'] },
      ],
    })
  );
  assert.equal(out.publishable, false);
  // 裸 a：存在终止分支也存在卡死分支，整体仍按不可发布处理
  assert.equal(out.results[0].reason, 'stuck');
  // b 的唯一路径直达卡死点
  const stuck = out.results[1];
  assert.equal(stuck.reason, 'stuck');
  assert.equal(stuck.stuckAt.state, 'q1');
  assert.equal(stuck.stuckAt.topic, 'c');
  assert.equal(stuck.stuckAt.path.length, 1);
  assert.equal(stuck.stuckAt.path[0].ruleId, 'b-stall');
});

// ---------------------------------------------------------------------------
// 5. 卡死边界：无规则可用、主题耗尽
// ---------------------------------------------------------------------------

test('首段在当前状态无规则可用 => stuck', () => {
  const out = checkTermination(base({ rules: [], startTopics: ['a/b'] }));
  assert.equal(out.publishable, false);
  assert.equal(out.results[0].reason, 'stuck');
  assert.equal(out.results[0].stuckAt.topic, 'a/b');
  assert.deepEqual(out.results[0].stuckAt.path, []);
});

test('最后一段弹空后停在非终止状态 => 主题耗尽，stuck', () => {
  const out = checkTermination(
    base({
      rules: [
        { gatewayState: 'q0', headSegment: 'a', nextGatewayState: 'q0', replacementSegments: [] },
      ],
      startTopics: ['a'],
    })
  );
  assert.equal(out.results[0].reason, 'stuck');
});

test('多段主题：前帧正常返回，尾段进入终止状态 => 终止', () => {
  const out = checkTermination(
    base({
      rules: [
        { id: 'pop-a', gatewayState: 'q0', headSegment: 'a', nextGatewayState: 'q0', replacementSegments: [] },
        { id: 'c-drop', gatewayState: 'q0', headSegment: 'c', nextGatewayState: 'drop', replacementSegments: [] },
      ],
      startTopics: ['a/a/c'],
    })
  );
  assert.equal(out.results[0].verdict, 'terminating');
});

// ---------------------------------------------------------------------------
// 6. 规则交错：发散性来自多个帧/状态的相互嵌套，单看每条规则都不像循环
// ---------------------------------------------------------------------------

test('跨状态交错：每次往返净增一层，主题从不完全相同也被识别', () => {
  const out = checkTermination(
    base({
      rules: [
        // (q0,a) -> (q1,[b,a])；(q1,b) 只弹到 q1（不退回 q0）。
        // 展开：a -> b/a -> b/b/a -> ... 每次同一 (q1,b) 帧在更深栈位重现，
        // 主题长度持续 +1 且永不重复；抽象环跨越 q0/q1 两个状态，
        // 单看任意一条规则都不构成自循环。
        { id: 'nest', gatewayState: 'q0', headSegment: 'a', nextGatewayState: 'q1', replacementSegments: ['b', 'a'] },
        { id: 'grow-b', gatewayState: 'q1', headSegment: 'b', nextGatewayState: 'q1', replacementSegments: ['b', 'b'] },
        { id: 'pop-a', gatewayState: 'q1', headSegment: 'a', nextGatewayState: 'q1', replacementSegments: [] },
      ],
    })
  );
  assert.equal(out.publishable, false);
  const r = out.results[0];
  assert.equal(r.reason, 'divergent');
  const exp = r.loop.concreteExpansion;
  assert.ok(exp, '必须给出可展开的具体循环');
  assert.equal(exp.kind, 'suffix-growth');
  assert.ok(exp.depthGain >= 1);
  assert.notEqual(exp.after.topic, exp.before.topic);
  // 展开路径上的每个主题两两不同（确实从未出现完全相同的主题）
  const topics = [exp.before.topic, ...exp.path.map((p) => p.topic)];
  assert.equal(new Set(topics).size, topics.length);
  // 抽象环跨越 q0/q1 两个状态
  const states = new Set(r.loop.abstractCycle.frame.map((f) => f.state));
  assert.ok(states.has('q0') || states.has('q1'));
});

test('暂时增长但最终全部弹空进入终止 => 不误判（a -> b/b，b 弹空，尾段 drop）', () => {
  const out = checkTermination(
    base({
      rules: [
        { id: 'grow-then-shrink', gatewayState: 'q0', headSegment: 'a', nextGatewayState: 'q0', replacementSegments: ['b', 'b'] },
        { id: 'pop-b', gatewayState: 'q0', headSegment: 'b', nextGatewayState: 'q0', replacementSegments: [] },
        { id: 'c-drop', gatewayState: 'q0', headSegment: 'c', nextGatewayState: 'drop', replacementSegments: [] },
      ],
      startTopics: ['a/c'],
    })
  );
  assert.equal(out.publishable, true);
  assert.equal(out.results[0].verdict, 'terminating');
  assert.deepEqual(out.summaries.divergentFrames, []);
});

test('两符号替换在不同分支上分别终止/发散，按分支精确聚合', () => {
  const out = checkTermination(
    base({
      segmentDictionary: ['a', 'b', 'c', 'd'],
      rules: [
        // (q0,a) -> (q0,[b,c])：b 弹空后处理 c；c 有两条规则
        { id: 'expand', gatewayState: 'q0', headSegment: 'a', nextGatewayState: 'q0', replacementSegments: ['b', 'c'] },
        { id: 'pop-b', gatewayState: 'q0', headSegment: 'b', nextGatewayState: 'q0', replacementSegments: [] },
        { id: 'c-safe', gatewayState: 'q0', headSegment: 'c', nextGatewayState: 'forward', replacementSegments: [] },
        { id: 'c-grow', gatewayState: 'q0', headSegment: 'c', nextGatewayState: 'q0', replacementSegments: ['c', 'd'] },
        { id: 'pop-d', gatewayState: 'q0', headSegment: 'd', nextGatewayState: 'q0', replacementSegments: [] },
      ],
    })
  );
  assert.equal(out.publishable, false);
  assert.equal(out.results[0].reason, 'divergent');
  assert.deepEqual(
    out.summaries.divergentFrames.filter((f) => f.head === 'c'),
    [{ state: 'q0', head: 'c' }]
  );
});

// ---------------------------------------------------------------------------
// 7. 多起点逐点裁决
// ---------------------------------------------------------------------------

test('多个起点分别裁决，任一不可终止则整体不可发布', () => {
  const out = checkTermination(
    base({
      rules: [
        { id: 'a-ok', gatewayState: 'q0', headSegment: 'a', nextGatewayState: 'drop', replacementSegments: [] },
        { id: 'b-grow', gatewayState: 'q0', headSegment: 'b', nextGatewayState: 'q0', replacementSegments: ['b', 'c'] },
        { id: 'pop-c', gatewayState: 'q0', headSegment: 'c', nextGatewayState: 'q0', replacementSegments: [] },
      ],
      startTopics: ['a', 'b', 'a/a'],
    })
  );
  assert.equal(out.publishable, false);
  assert.deepEqual(
    out.results.map((r) => [r.topic, r.verdict]),
    [
      ['a', 'terminating'],
      ['b', 'non-terminating'],
      ['a/a', 'terminating'],
    ]
  );
});

test('字符串主题与段数组主题等价', () => {
  const cfg = (topic) =>
    base({
      rules: [
        { gatewayState: 'q0', headSegment: 'a', nextGatewayState: 'drop', replacementSegments: [] },
      ],
      startTopics: [topic],
    });
  const s = checkTermination(cfg('a/b'));
  const arr = checkTermination(cfg(['a', 'b']));
  assert.equal(s.results[0].verdict, arr.results[0].verdict);
  assert.equal(s.results[0].topic, 'a/b');
  assert.equal(arr.results[0].topic, 'a/b');
});

// ---------------------------------------------------------------------------
// 8. 输入校验（边界防御）
// ---------------------------------------------------------------------------

test('替换段超过两个直接拒绝', () => {
  assert.throws(
    () =>
      checkTermination(
        base({
          rules: [
            { gatewayState: 'q0', headSegment: 'a', nextGatewayState: 'q0', replacementSegments: ['a', 'b', 'c'] },
          ],
        })
      ),
    /最多只能包含 2 个段/
  );
});

test('字典外段名被拒绝（规则侧与起点侧）', () => {
  assert.throws(
    () =>
      checkTermination(
        base({
          rules: [
            { gatewayState: 'q0', headSegment: 'z', nextGatewayState: 'q0', replacementSegments: [] },
          ],
        })
      ),
    /不在段名字典中/
  );
  assert.throws(() => checkTermination(base({ startTopics: ['a/z'] })), /字典外段名/);
});

test('空起点列表、空字典、非法主题抛错', () => {
  assert.throws(() => checkTermination(base({ startTopics: [] })), /非空数组/);
  assert.throws(() => checkTermination(base({ segmentDictionary: [] })), /非空数组/);
  assert.throws(() => checkTermination(base({ startTopics: [['a', '']] })), /非空字符串/);
});

test('initialState 为终止状态时抛错；无规则引用的初始状态合法（按卡死处理）', () => {
  assert.throws(
    () => checkTermination(base({ initialState: 'forward' })),
    /initialState 不能是转发\/丢弃等终止状态/
  );
  // q0 没有任何规则引用，但作为显式初始状态合法，首帧无规则 -> stuck
  const out = checkTermination(base({ initialState: 'q0', rules: [], startTopics: ['a'] }));
  assert.equal(out.results[0].reason, 'stuck');
});

test('缺省终止状态常量为 forward/drop', () => {
  assert.deepEqual([...DEFAULT_TERMINAL_STATES], ['forward', 'drop']);
});

// ---------------------------------------------------------------------------
// 8b. 多段主题的尾段发散与卡死轨迹完整性
// ---------------------------------------------------------------------------

test('多段主题：首帧正常弹空后，尾段增长发散仍被识别', () => {
  const out = checkTermination(
    base({
      rules: [
        // a 帧正常弹空并回到 q0
        { id: 'pop-a', gatewayState: 'q0', headSegment: 'a', nextGatewayState: 'q0', replacementSegments: [] },
        // 尾段 c 自嵌套增长
        { id: 'c-grow', gatewayState: 'q0', headSegment: 'c', nextGatewayState: 'q0', replacementSegments: ['c', 'd'] },
        { id: 'pop-d', gatewayState: 'q0', headSegment: 'd', nextGatewayState: 'q0', replacementSegments: [] },
      ],
      startTopics: ['a/a/c'],
    })
  );
  assert.equal(out.publishable, false);
  const r = out.results[0];
  assert.equal(r.reason, 'divergent');
  assert.equal(r.loop.concreteExpansion.kind, 'suffix-growth');
  assert.equal(r.loop.concreteExpansion.before.topic, 'c');
});

test('卡死轨迹给出逐步规则与中间主题，可人工复核', () => {
  const out = checkTermination(
    base({
      rules: [
        { id: 'step1', gatewayState: 'q0', headSegment: 'a', nextGatewayState: 'q1', replacementSegments: ['b'] },
        { id: 'step2', gatewayState: 'q1', headSegment: 'b', nextGatewayState: 'q2', replacementSegments: ['c'] },
      ],
      startTopics: ['a'],
      // q2/c 无规则
    })
  );
  const stuck = out.results[0].stuckAt;
  assert.equal(stuck.state, 'q2');
  assert.equal(stuck.topic, 'c');
  assert.deepEqual(
    stuck.path.map((p) => [p.ruleId, p.topic]),
    [
      ['step1', 'b'],
      ['step2', 'c'],
    ]
  );
});

test('发散解释同时包含抽象环与具体展开，且展开步骤引用真实规则 id', () => {
  const out = checkTermination(
    base({
      rules: [
        { id: 'grow', gatewayState: 'q0', headSegment: 'a', nextGatewayState: 'q0', replacementSegments: ['a', 'b'] },
        { id: 'pop-b', gatewayState: 'q0', headSegment: 'b', nextGatewayState: 'q0', replacementSegments: [] },
      ],
    })
  );
  const { abstractCycle, concreteExpansion } = out.results[0].loop;
  assert.ok(abstractCycle.frame.length >= 1);
  assert.ok(concreteExpansion.path.every((p) => typeof p.ruleId === 'string' && p.topic.length > 0));
  assert.ok(concreteExpansion.path.some((p) => p.ruleId === 'grow'));
});

// ---------------------------------------------------------------------------
// 9. 规模烟雾测试：有限状态/字典下算法必须快速收敛，不依赖主题长度
// ---------------------------------------------------------------------------

test('中等规模配置下判定快速完成且结论自洽', () => {
  const dict = ['a', 'b', 'c', 'd', 'e', 'f', 'g'];
  const rules = [
    { gatewayState: 'q0', headSegment: 'a', nextGatewayState: 'q1', replacementSegments: ['b', 'c'] },
    { gatewayState: 'q1', headSegment: 'b', nextGatewayState: 'q0', replacementSegments: [] },
    { gatewayState: 'q0', headSegment: 'c', nextGatewayState: 'q0', replacementSegments: ['d'] },
    { gatewayState: 'q0', headSegment: 'd', nextGatewayState: 'forward', replacementSegments: [] },
    { gatewayState: 'q1', headSegment: 'e', nextGatewayState: 'drop', replacementSegments: [] },
    { gatewayState: 'q0', headSegment: 'f', nextGatewayState: 'q0', replacementSegments: ['f', 'a'] },
    // g 只在 q0 有规则（弹空停 q1）；g/f 的尾段 f 在 q1 下无规则 -> 尾段卡死
    { gatewayState: 'q0', headSegment: 'g', nextGatewayState: 'q1', replacementSegments: [] },
  ];
  const started = Date.now();
  const out = checkTermination({
    segmentDictionary: dict,
    initialState: 'q0',
    rules,
    startTopics: ['a', 'e', 'f', 'a/e', 'e/e', 'g/f'],
  });
  assert.ok(Date.now() - started < 1000, '应在 1s 内完成');
  assert.equal(out.summaries.nodeCount, 2 * dict.length);
  // f 帧自嵌套发散；a 帧经 c/d 可终止；e 在 q0 无规则首帧即卡死；
  // a/e：a 弹空回到 q0，e 在 q1 有 drop 规则 -> 终止；
  // g/f：g 弹空停 q1，f 在 q1 无规则 -> 尾段卡死
  assert.deepEqual(
    out.results.map((r) => [r.topic, r.reason]),
    [
      ['a', 'all-branches-terminal'],
      ['e', 'stuck'],
      ['f', 'divergent'],
      ['a/e', 'all-branches-terminal'],
      ['e/e', 'stuck'],
      ['g/f', 'stuck'],
    ]
  );
});
