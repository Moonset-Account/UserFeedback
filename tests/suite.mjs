// 共享断言套件：同一组真实/边界/防御/性能用例，Node 与浏览器各跑一遍。
import { buildLegalList, traceOrdinals } from '../src/core.mjs';
import {
  sample32,
  sampleReverse45,
  nestedSample,
  resetSample,
  defensiveSamples,
  injectionSample,
  largeList,
} from '../src/fixtures.mjs';

export function runSuite(env) {
  const { test, assertEqual, assertTrue, assertFalse } = env;

  // ---- 1. 32 条：每四条隐藏一项，可见条文字与法定编号逐一复核 ----
  test('32 条隐藏 8 项内部条目，总数与可见数正确', () => {
    const model = buildLegalList(sample32());
    assertEqual(model.total, 32);
    assertEqual(model.visibleCount, 24);
    assertEqual(model.items.length, 24);
  });

  test('32 条：可见条目法定编号保持原始条号（隐藏后不错位）', () => {
    const model = buildLegalList(sample32());
    const expectedValues = [];
    for (let i = 1; i <= 32; i += 1) {
      if (i % 4 !== 0) expectedValues.push(i);
    }
    assertEqual(model.items.map((n) => n.value), expectedValues);
    // 抽查隐藏点两侧：3 之后直接是 5；末尾 31
    assertEqual(model.items[2].value, 3);
    assertEqual(model.items[3].value, 5);
    assertEqual(model.items[model.items.length - 1].value, 31);
  });

  test('32 条：每个可见条目文字与编号逐一对应', () => {
    const model = buildLegalList(sample32());
    model.items.forEach((node) => {
      assertEqual(node.text, `可见条目 ${node.value} 的条文文字`);
      assertFalse('internal' in node, '公开模型不得含 internal 字段');
    });
  });

  test('32 条：完整序号轨迹含 32 个序号且内部项位置正确', () => {
    const trace = traceOrdinals(sample32());
    assertEqual(trace.length, 32);
    assertEqual(trace.map((t) => t.ordinal), Array.from({ length: 32 }, (_, i) => i + 1));
    trace.forEach((t, index) => {
      assertEqual(t.internal, (index + 1) % 4 === 0);
    });
  });

  // ---- 2. 45 条倒序回放 ----
  test('45 条倒序：总数 45、可见 34（11 项内部）', () => {
    const model = buildLegalList(sampleReverse45());
    assertEqual(model.total, 45);
    assertEqual(model.visibleCount, 34);
    assertTrue(model.reversed);
    assertEqual(model.start, 45);
  });

  test('45 条倒序：可见法定编号从 45 递减且跳过内部占位', () => {
    const model = buildLegalList(sampleReverse45());
    const expectedValues = [];
    for (let i = 1; i <= 45; i += 1) {
      if (i % 4 !== 0) expectedValues.push(46 - i);
    }
    assertEqual(model.items.map((n) => n.value), expectedValues);
    assertEqual(model.items[0].value, 45);
    assertEqual(model.items[model.items.length - 1].value, 1);
  });

  test('45 条倒序：完整轨迹严格递减 45..1，内部项标记正确', () => {
    const trace = traceOrdinals(sampleReverse45());
    assertEqual(trace.map((t) => t.ordinal), Array.from({ length: 45 }, (_, i) => 45 - i));
    trace.forEach((t, index) => {
      assertEqual(t.internal, (index + 1) % 4 === 0);
    });
  });

  // ---- 3. 嵌套清单独立编号，不向外层借号 ----
  test('嵌套：子层从自身 start=10 起算，隐藏项不改变子层轨迹', () => {
    const model = buildLegalList(nestedSample());
    const parentWithChildren = model.items.find((n) => Array.isArray(n.children));
    assertEqual(parentWithChildren.children.map((c) => c.value), [10, 12]);
    assertEqual(parentWithChildren.children.map((c) => c.text), ['子层 A-1', '子层 A-3']);
  });

  test('嵌套：倒序子层从 start=3 递减，与外层编号互不干扰', () => {
    const model = buildLegalList(nestedSample());
    const reversedGroup = model.items.find((n) => n.text.startsWith('外层第四条'));
    assertEqual(reversedGroup.children.map((c) => c.value), [3, 2]);
  });

  test('嵌套：仅一个可见子条时倒序标志仍保留（渲染层不依赖相邻值推断）', () => {
    const model = buildLegalList({
      items: [
        { text: '父条', reversed: true, start: 9, children: [{ text: '独子' }] },
      ],
    });
    const parent = model.items[0];
    assertEqual(parent.children[0].value, 9);
    assertTrue(parent.childReversed);
  });

  test('嵌套：外层法定编号连续（内部整棵子树删除后外层不错位）', () => {
    const model = buildLegalList(nestedSample());
    assertEqual(model.items.map((n) => n.value), [1, 2, 4, 5]);
    const trace = traceOrdinals(nestedSample());
    assertEqual(trace.map((t) => t.ordinal), [1, 2, 3, 4, 5]);
    // 被删除内部条目的子条文也不得出现在轨迹文字复核之外的任何公开节点中
    const serialized = JSON.stringify(model);
    assertFalse(serialized.includes('不应出现的内部子条文'), '内部子条文不得进入公开模型');
  });

  // ---- 4. 指定起始值与中途重置 ----
  test('重置：第 3 条跳到 50，其后继续 51、53（内部占位 52）', () => {
    const model = buildLegalList(resetSample());
    assertEqual(model.items.map((n) => n.value), [1, 2, 50, 51, 53]);
    assertEqual(model.items[2].text, '重置条（法定编号跳到 50）');
  });

  test('重置：完整轨迹保留内部占位 52', () => {
    const trace = traceOrdinals(resetSample());
    assertEqual(trace.map((t) => t.ordinal), [1, 2, 50, 51, 52, 53]);
    assertTrue(trace[4].internal);
  });

  test('起始值：非 1 起始的正序与倒序', () => {
    const forward = buildLegalList({ start: 100, items: [{ text: 'a' }, { text: 'b' }] });
    assertEqual(forward.items.map((n) => n.value), [100, 101]);
    const backward = buildLegalList({ start: 7, reversed: true, items: [{ text: 'a' }, { text: 'b' }] });
    assertEqual(backward.items.map((n) => n.value), [7, 6]);
  });

  // ---- 5. 边界与畸形输入 ----
  defensiveSamples().forEach(({ label, input, expectedVisible }) => {
    test(`边界：${label}`, () => {
      const model = buildLegalList(input);
      assertEqual(model.visibleCount, expectedVisible);
    });
  });

  test('边界：重置后接倒序，重置值之后继续递减', () => {
    const model = buildLegalList(defensiveSamples()[3].input);
    assertEqual(model.items.map((n) => n.value), [20, 19, 5, 4, 3]);
  });

  test('边界：循环引用与超深嵌套被安全截断，不抛异常', () => {
    const cyclic = { items: [{ text: '正常首条' }] };
    const loop = { text: '循环父条' };
    loop.children = [loop, cyclic];
    cyclic.items.push(loop);
    const model = buildLegalList(cyclic);
    assertTrue(model.visibleCount >= 1);
    assertEqual(model.items[0].text, '正常首条');

    const deep = { items: [buildDeepNode(80)] };
    const deepModel = buildLegalList(deep);
    // 深度上限 64：根层 depth=1，第 65 层起被截断，故最多保留 64 个节点。
    assertTrue(deepModel.visibleCount > 0 && deepModel.visibleCount <= 64);
  });

  // ---- 6. 防御性数据最小化 ----
  test('最小化：公开模型不含 internal 字段与任何内部条文文字', () => {
    for (const sample of [sample32(), sampleReverse45(), nestedSample(), resetSample()]) {
      const serialized = JSON.stringify(buildLegalList(sample));
      assertFalse(serialized.includes('internal'), '序列化结果不得出现 internal 字样');
      assertFalse(/内部条目|禁止公开|不应出现/.test(serialized), '内部条文文字不得泄漏');
    }
  });

  test('最小化：注入载荷在模型中只作为普通字符串保留，渲染层负责转义', () => {
    const model = buildLegalList(injectionSample());
    assertEqual(model.visibleCount, 4);
    assertTrue(JSON.stringify(model).includes('onerror'));
  });

  test('防御：畸形 reset/start 被忽略，按默认规则编号', () => {
    const model = buildLegalList({
      start: '不是数字',
      items: [
        { text: 'a', reset: NaN },
        { text: 'b', reset: 1.5 },
        { text: 'c', reset: '99' },
      ],
    });
    assertEqual(model.start, 1);
    assertEqual(model.items.map((n) => n.value), [1, 2, 3]);
  });

  test('防御：start=0 与 reset=0 为合法整数，不被真值判断吞掉', () => {
    const zeroStart = buildLegalList({ start: 0, items: [{ text: 'a' }, { text: 'b' }] });
    assertEqual(zeroStart.start, 0);
    assertEqual(zeroStart.items.map((n) => n.value), [0, 1]);
    const zeroReset = buildLegalList({
      items: [{ text: 'a' }, { text: 'b', reset: 0 }, { text: 'c' }],
    });
    assertEqual(zeroReset.items.map((n) => n.value), [1, 0, 1]);
    const zeroChild = buildLegalList({
      items: [{ text: '父', start: 0, children: [{ text: '子1' }, { text: '子2' }] }],
    });
    assertEqual(zeroChild.items[0].children.map((c) => c.value), [0, 1]);
  });

  // ---- 7. 性能：10000 条（含约 2500 内部项）线性耗时 ----
  test('性能：10000 条构建在 300ms 内完成且编号正确', () => {
    const input = largeList(10000, true);
    const began = env.now();
    const model = buildLegalList(input);
    const elapsed = env.now() - began;
    assertEqual(model.total, 10000);
    assertEqual(model.visibleCount, 7500 + countNestedVisible(input));
    assertTrue(elapsed < 300, `实际耗时 ${elapsed}ms 超过 300ms`);
    // 抽查：第 4 条隐藏，首个可见序列为 1,2,3,5
    assertEqual(model.items.slice(0, 4).map((n) => n.value), [1, 2, 3, 5]);
  });

  return env.results();
}

function buildDeepNode(depth) {
  let node = { text: `深层 ${depth}` };
  for (let d = depth - 1; d >= 1; d -= 1) {
    node = { text: `深层 ${d}`, children: [node] };
  }
  return node;
}

function countNestedVisible(input) {
  // 与核心规则一致：内部父条目的整棵子树不公开，不计可见数。
  let nested = 0;
  const walk = (items) => {
    for (const item of items) {
      if (item.internal === true) continue;
      if (Array.isArray(item.children)) {
        nested += item.children.filter((c) => c.internal !== true).length;
        walk(item.children);
      }
    }
  };
  walk(input.items);
  return nested;
}
