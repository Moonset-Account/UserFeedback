// samples.js
// 全部为本地合成输入：两份“发布单元”原始文本（含补充平面字符），
// 以及编译后语句的左右诊断点映射元数据。列号均为码点列，行号从 1 开始。

export const UNIT_A_ID = 'unit-a';
export const UNIT_B_ID = 'unit-b';

// 行号速查（码点视角）：
// A1: const alpha = "😀 + 🚀"; ...   -> 😀 列15，🚀 列19
// A2: let beta = Math.max(𝄞, 𝕏); ... -> 𝄞 列20，𝕏 列23
// A3: const gamma = "𩸽𩸽𩸽"; ...      -> 三个 𩸽 分别在列15/16/17（同形不同列）
// A4: // 边界：行尾补充平面字符 🎯     -> 🎯 列15，行尾插入点列16
// A5: const normal = 42; ...          -> 零宽度诊断对：列17 / 列18
export const UNIT_A_TEXT = [
  'const alpha = "😀 + 🚀"; // 发布单元 A',
  'let beta = Math.max(𝄞, 𝕏); // 𝄞 𝕏 起点测试',
  'const gamma = "𩸽𩸽𩸽"; // 重复补充平面字符',
  '// 边界：行尾补充平面字符 🎯',
  'const normal = 42; // 普通 BMP 行',
].join('\n');

export const UNIT_B_TEXT = [
  'export function demo(x) {',
  '  return x + "🌱";',
  '}',
].join('\n');

export const SAMPLE_STATEMENTS = [
  {
    id: 'stmt-A1',
    unitId: UNIT_A_ID,
    left: { line: 1, column: 15, length: 1, message: '左诊断：起点 😀' },
    right: { line: 1, column: 19, length: 1, message: '右诊断：起点 🚀' },
  },
  {
    id: 'stmt-A2',
    unitId: UNIT_A_ID,
    left: { line: 2, column: 20, length: 1, message: '左诊断：起点 𝄞' },
    right: { line: 2, column: 23, length: 1, message: '右诊断：起点 𝕏' },
  },
  {
    id: 'stmt-A3',
    unitId: UNIT_A_ID,
    // 视觉上是同一个重复字符，但列不同——最能暴露“按行缓存合并列”的缺陷。
    left: { line: 3, column: 15, length: 1, message: '左诊断：第一个 𩸽' },
    right: { line: 3, column: 16, length: 1, message: '右诊断：第二个 𩸽' },
  },
  {
    id: 'stmt-A4',
    unitId: UNIT_A_ID,
    left: { line: 4, column: 15, length: 1, message: '左诊断：行尾补充平面字符 🎯' },
    right: { line: 4, column: 16, length: 0, message: '右诊断：行尾零宽度插入点' },
  },
  {
    id: 'stmt-A5',
    unitId: UNIT_A_ID,
    left: { line: 5, column: 17, length: 0, message: '左诊断：分号前零宽度插入点' },
    right: { line: 5, column: 18, length: 0, message: '右诊断：分号后零宽度插入点' },
  },
  {
    id: 'stmt-B1',
    unitId: UNIT_B_ID,
    // B2: '  return x + "🌱";'  🌱 在码点列14，行尾插入点列17
    left: { line: 2, column: 14, length: 1, message: '左诊断：跨单元 🌱' },
    right: { line: 2, column: 17, length: 0, message: '右诊断：跨单元行尾插入点' },
  },
];

// 45 次左右分支反向抵达专用语句集（23 条 × 2 侧 = 46 个定位，测试取 45 个）。
// 全部指向合法位置：left 在列0、right 在列1，均为零宽度插入点。
export function buildReversalStatements(count = 23) {
  const list = [];
  for (let i = 0; i < count; i += 1) {
    const line = (i % 5) + 1; // 循环使用单元 A 的 5 行
    list.push({
      id: `rev-${String(i).padStart(2, '0')}`,
      unitId: UNIT_A_ID,
      left: { line, column: 0, length: 0, message: `反向集 #${i} 左` },
      right: { line, column: 1, length: 0, message: `反向集 #${i} 右` },
    });
  }
  return list;
}

// 带载入计数器的合成 loader 工厂；不访问任何外部资源。
export function makeCountingLoader(text, unitId, counters) {
  return () => {
    counters[unitId] = (counters[unitId] ?? 0) + 1;
    return Promise.resolve(text);
  };
}

// 一键装配 store + locator 的便捷工厂。
export async function buildSampleEnvironment(UnitStoreCtor, LocatorCtor, extraStatements = []) {
  const counters = {};
  const store = new UnitStoreCtor();
  store.register(UNIT_A_ID, makeCountingLoader(UNIT_A_TEXT, UNIT_A_ID, counters));
  store.register(UNIT_B_ID, makeCountingLoader(UNIT_B_TEXT, UNIT_B_ID, counters));
  const locator = new LocatorCtor(store);
  for (const meta of [...SAMPLE_STATEMENTS, ...extraStatements]) {
    locator.registerStatement(meta);
  }
  return { store, locator, counters };
}
