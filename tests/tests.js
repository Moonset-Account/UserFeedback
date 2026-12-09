// tests.js —— 全部使用本地合成输入。运行：node tests/tests.js
// 测试分组：
//   G1 Unicode 码点原语（补充平面字符）
//   G2 正常定位：左右诊断点同路不同列
//   G3 边界条件：行尾、零宽度、重复同形补充平面字符
//   G4 防御性输入：畸形元数据 / 畸形原始文本
//   G5 性能与惰性：32 次交错定位最多载入一份原始单元
//   G6 45 次左右分支反向抵达：已定位的列不得合并
//   G7 回归对照：刻意实现的两种错误定位方式必须被本测试抓出
//   G8 数据最小化
//   G9 高亮渲染（不切断代理对、转义、零宽度插入点）

import {
  codePointCount,
  codePointColumnToUtf16Index,
  sliceByCodePoints,
  findLoneSurrogate,
  isSupplementaryCodePoint,
  assertWellFormed,
} from '../js/unicode.js';
import { UnitStore, UnitLoadError, toLines } from '../js/unitStore.js';
import { DiagnosticLocator, DiagnosticMetadataError } from '../js/locator.js';
import { buildSegments, renderLineHtml, escapeHtml } from '../js/highlighter.js';
import {
  UNIT_A_ID,
  UNIT_B_ID,
  UNIT_A_TEXT,
  UNIT_B_TEXT,
  SAMPLE_STATEMENTS,
  buildReversalStatements,
  buildSampleEnvironment,
} from '../js/samples.js';
import {
  createRunner,
  assert,
  assertEqual,
  assertDeepEqual,
  assertRejects,
} from './harness.js';

const { describe, it, run, groups } = createRunner();

// ---------------------------------------------------------------------------
// G1 Unicode 码点原语
// ---------------------------------------------------------------------------
describe('G1 Unicode 码点原语（含补充平面字符）', () => {
  it('补充平面字符按码点计 1 列、按 UTF-16 计 2 个码元', () => {
    const s = '😀ab';
    assertEqual(codePointCount(s), 4);
    assertEqual(s.length, 5);
    assert(isSupplementaryCodePoint(s.codePointAt(0)));
  });

  it('码点列 0/1/2 正确映射到 UTF-16 下标 0/2/3', () => {
    const s = '😀ab';
    assertEqual(codePointColumnToUtf16Index(s, 0), 0);
    assertEqual(codePointColumnToUtf16Index(s, 1), 2); // 😀 占两个码元
    assertEqual(codePointColumnToUtf16Index(s, 2), 3);
  });

  it('越界列抛出 RangeError', () => {
    let err;
    try {
      codePointColumnToUtf16Index('ab', 3);
    } catch (e) {
      err = e;
    }
    assert(err instanceof RangeError);
  });

  it('按码点切片不会切开补充平面字符', () => {
    const s = 'x🚀y';
    assertEqual(sliceByCodePoints(s, 1, 2), '🚀');
    assertEqual(sliceByCodePoints(s, 0, 2), 'x🚀');
  });

  it('孤立代理项可被检测并被 assertWellFormed 拒绝', () => {
    const bad = 'a\uD800b'; // 未配对高代理
    assertEqual(findLoneSurrogate(bad), 1);
    let err;
    try {
      assertWellFormed(bad);
    } catch (e) {
      err = e;
    }
    assert(err instanceof TypeError);
    assertEqual(findLoneSurrogate('😀'), -1);
  });

  it('CRLF / CR 统一按 LF 分行', () => {
    assertDeepEqual(toLines('a\r\nb\rc'), ['a', 'b', 'c']);
  });
});

// ---------------------------------------------------------------------------
// G2 正常定位
// ---------------------------------------------------------------------------
describe('G2 正常定位：同路同行、左右诊断点各自正确的起始列', () => {
  it('stmt-A1：同一行左右分别定位到 😀(码点列15) 与 🚀(码点列19)', async () => {
    const { locator } = await buildSampleEnvironment(UnitStore, DiagnosticLocator);
    const left = await locator.locate('stmt-A1', 'left');
    const right = await locator.locate('stmt-A1', 'right');
    assertEqual(left.line, right.line);
    assertEqual(left.column, 15);
    assertEqual(right.column, 19);
    // 同行但列不同——题面核心要求
    assert(left.column !== right.column, '左右诊断列不得相同');
    assertEqual(left.snippet, '😀');
    assertEqual(right.snippet, '🚀');
    // UTF-16 下标与码点列不同：😀 -> 15，🚀 -> 20
    assertEqual(left.utf16Index, 15);
    assertEqual(right.utf16Index, 20);
  });

  it('stmt-A2：𝄞(列20/UTF16=20) 与 𝕏(列23/UTF16=24)', async () => {
    const { locator } = await buildSampleEnvironment(UnitStore, DiagnosticLocator);
    const left = await locator.locate('stmt-A2', 'left');
    const right = await locator.locate('stmt-A2', 'right');
    assertEqual(left.column, 20);
    assertEqual(right.column, 23);
    assertEqual(left.utf16Index, 20);
    assertEqual(right.utf16Index, 24);
    assertEqual(left.snippet, '𝄞');
    assertEqual(right.snippet, '𝕏');
  });

  it('先右后左反向访问，结果与先左后右完全一致', async () => {
    const { locator } = await buildSampleEnvironment(UnitStore, DiagnosticLocator);
    const r1 = await locator.locate('stmt-A1', 'right');
    const l1 = await locator.locate('stmt-A1', 'left');
    const l2 = await locator.locate('stmt-A1', 'left');
    const r2 = await locator.locate('stmt-A1', 'right');
    assertEqual(l1.column, 15);
    assertEqual(r1.column, 19);
    // 缓存返回同一冻结对象，且两侧互不串列
    assert(l1 === l2);
    assert(r1 === r2);
  });

  it('locateBoth 一次返回两侧独立结果', async () => {
    const { locator } = await buildSampleEnvironment(UnitStore, DiagnosticLocator);
    const both = await locator.locateBoth('stmt-A2');
    assertEqual(both.left.column, 20);
    assertEqual(both.right.column, 23);
    assert(both.left !== both.right);
  });

  it('跨发布单元 stmt-B1 定位到 unit-b 的 🌱 与行尾插入点', async () => {
    const { locator } = await buildSampleEnvironment(UnitStore, DiagnosticLocator);
    const left = await locator.locate('stmt-B1', 'left');
    const right = await locator.locate('stmt-B1', 'right');
    assertEqual(left.unitId, UNIT_B_ID);
    assertEqual(left.column, 14);
    assertEqual(left.utf16Index, 15); // 🌱 代理对使下标 +1
    assertEqual(left.snippet, '🌱');
    assertEqual(right.column, 17);
    assertEqual(right.length, 0);
  });
});

// ---------------------------------------------------------------------------
// G3 边界条件
// ---------------------------------------------------------------------------
describe('G3 边界条件：行尾、零宽度、重复同形补充平面字符', () => {
  it('stmt-A3：三个同形 𩸽 的列 15 与 16 不得被合并成同一高亮', async () => {
    const { locator } = await buildSampleEnvironment(UnitStore, DiagnosticLocator);
    const left = await locator.locate('stmt-A3', 'left');
    const right = await locator.locate('stmt-A3', 'right');
    assertEqual(left.line, right.line);
    assertEqual(left.snippet, '𩸽');
    assertEqual(right.snippet, '𩸽');
    assertEqual(left.column, 15);
    assertEqual(right.column, 16);
    assertEqual(left.utf16Index, 15);
    assertEqual(right.utf16Index, 17);
  });

  it('stmt-A4：行尾补充平面字符 🎯(列15) 与行尾零宽度插入点(列16)', async () => {
    const { locator } = await buildSampleEnvironment(UnitStore, DiagnosticLocator);
    const left = await locator.locate('stmt-A4', 'left');
    const right = await locator.locate('stmt-A4', 'right');
    assertEqual(left.column, 15);
    assertEqual(left.length, 1);
    assertEqual(left.snippet, '🎯');
    assertEqual(right.column, 16);
    assertEqual(right.length, 0);
    assertEqual(right.snippet, '');
    assertEqual(right.utf16Index, 17);
  });

  it('stmt-A5：普通 BMP 行上两个相邻零宽度插入点(列17/18)', async () => {
    const { locator } = await buildSampleEnvironment(UnitStore, DiagnosticLocator);
    const left = await locator.locate('stmt-A5', 'left');
    const right = await locator.locate('stmt-A5', 'right');
    assertEqual(left.length, 0);
    assertEqual(right.length, 0);
    assertEqual(left.column, 17);
    assertEqual(right.column, 18);
    assertEqual(left.utf16Index, 17);
  });

  it('起始列超出行长度被拒绝', async () => {
    const store = new UnitStore();
    store.register('u', () => Promise.resolve('ab\n'));
    const locator = new DiagnosticLocator(store);
    locator.registerStatement({
      id: 's',
      unitId: 'u',
      left: { line: 1, column: 3, length: 0, message: '' },
      right: { line: 1, column: 0, length: 0, message: '' },
    });
    await assertRejects(() => locator.locate('s', 'left'), DiagnosticMetadataError);
  });

  it('高亮区间超出行长度被拒绝', async () => {
    const store = new UnitStore();
    store.register('u', () => Promise.resolve('😀a'));
    const locator = new DiagnosticLocator(store);
    locator.registerStatement({
      id: 's',
      unitId: 'u',
      left: { line: 1, column: 1, length: 2, message: '' },
      right: { line: 1, column: 0, length: 0, message: '' },
    });
    await assertRejects(() => locator.locate('s', 'left'), DiagnosticMetadataError);
  });

  it('行号超出单元行数被拒绝', async () => {
    const store = new UnitStore();
    store.register('u', () => Promise.resolve('a'));
    const locator = new DiagnosticLocator(store);
    locator.registerStatement({
      id: 's',
      unitId: 'u',
      left: { line: 9, column: 0, length: 0, message: '' },
      right: { line: 1, column: 0, length: 0, message: '' },
    });
    await assertRejects(() => locator.locate('s', 'left'), DiagnosticMetadataError);
  });
});

// ---------------------------------------------------------------------------
// G4 防御性输入
// ---------------------------------------------------------------------------
describe('G4 防御性输入校验', () => {
  it('非法诊断侧抛出 DiagnosticMetadataError', async () => {
    const { locator } = await buildSampleEnvironment(UnitStore, DiagnosticLocator);
    await assertRejects(() => locator.locate('stmt-A1', 'middle'), DiagnosticMetadataError);
  });

  it('注册畸形元数据（负列/零行/缺字段）被拒绝', () => {
    const store = new UnitStore();
    const locator = new DiagnosticLocator(store);
    const badCases = [
      { id: 'b1', unitId: 'u', left: { line: 0, column: 0 }, right: { line: 1, column: 0 } },
      { id: 'b2', unitId: 'u', left: { line: 1, column: -1 }, right: { line: 1, column: 0 } },
      { id: 'b3', unitId: 'u', left: { line: 1, column: 0, length: -1 }, right: { line: 1, column: 0 } },
      { id: 'b4', unitId: 'u', left: null, right: { line: 1, column: 0 } },
    ];
    for (const meta of badCases) {
      let err;
      try {
        locator.registerStatement(meta);
      } catch (e) {
        err = e;
      }
      assert(err instanceof DiagnosticMetadataError, `${meta.id} 应被拒绝`);
    }
  });

  it('未注册单元 / 未注册语句的定位被拒绝', async () => {
    const store = new UnitStore();
    store.register('u', () => Promise.resolve('a'));
    const locator = new DiagnosticLocator(store);
    locator.registerStatement({
      id: 's',
      unitId: 'missing',
      left: { line: 1, column: 0, length: 0, message: '' },
      right: { line: 1, column: 0, length: 0, message: '' },
    });
    await assertRejects(() => locator.locate('s', 'left'), UnitLoadError);
    await assertRejects(() => locator.locate('nope', 'left'), DiagnosticMetadataError);
  });

  it('loader 失败后不缓存，允许重试且分别计数', async () => {
    const store = new UnitStore();
    let calls = 0;
    store.register('u', () => {
      calls += 1;
      if (calls === 1) return Promise.reject(new Error('磁盘抖动（合成）'));
      return Promise.resolve('ok');
    });
    await assertRejects(() => store.load('u'), UnitLoadError);
    const text = await store.load('u');
    assertEqual(text, 'ok');
    assertEqual(calls, 2);
    assertEqual(store.loadCount('u'), 2);
  });

  it('loader 返回非字符串被拒绝（包装为 UnitLoadError，cause 为 TypeError）', async () => {
    const store = new UnitStore();
    store.register('u', () => Promise.resolve(42));
    const err = await assertRejects(() => store.load('u'), UnitLoadError);
    assert(err.cause instanceof TypeError, '非字符串错误的 cause 应为 TypeError');
  });

  it('含孤立代理项的原始单元被拒绝载入（包装为 UnitLoadError，cause 为 TypeError）', async () => {
    const store = new UnitStore();
    store.register('u', () => Promise.resolve('bad\uDC00text'));
    const err = await assertRejects(() => store.load('u'), UnitLoadError);
    assert(err.cause instanceof TypeError, '孤立代理项错误的 cause 应为 TypeError');
    assertEqual(store.isLoaded('u'), false);
  });
});

// ---------------------------------------------------------------------------
// G5 32 次交错定位：最多载入一份原始单元
// ---------------------------------------------------------------------------
describe('G5 性能与惰性：32 次交错定位，每个发布单元最多载入一份', () => {
  it('交错访问 unit-a 的 5 条语句 × 左右 = 10 个定位，unit-a 仅载入 1 次', async () => {
    const counters = {};
    const store = new UnitStore();
    store.register(UNIT_A_ID, () => {
      counters[UNIT_A_ID] = (counters[UNIT_A_ID] ?? 0) + 1;
      return Promise.resolve(UNIT_A_TEXT);
    });
    const locator = new DiagnosticLocator(store);
    for (const meta of SAMPLE_STATEMENTS.filter((m) => m.unitId === UNIT_A_ID)) {
      locator.registerStatement(meta);
    }
    const ids = SAMPLE_STATEMENTS.filter((m) => m.unitId === UNIT_A_ID).map((m) => m.id);
    const order = [];
    for (const id of ids) order.push([id, 'left'], [id, 'right']);
    // 打乱顺序，模拟真实交错
    for (let i = order.length - 1; i > 0; i -= 1) {
      const j = (i * 7 + 3) % (i + 1);
      [order[i], order[j]] = [order[j], order[i]];
    }
    assertEqual(order.length, 10);
    const results = await Promise.all(order.map(([id, side]) => locator.locate(id, side)));
    assertEqual(results.length, 10);
    assertEqual(counters[UNIT_A_ID], 1);
    assertEqual(store.totalLoads(), 1);
    assertEqual(store.loadCount(UNIT_A_ID), 1);
  });

  it('题面规格：32 次交错定位（16 语句 × 2 侧），同单元仍只载入 1 次', async () => {
    const counters = {};
    const store = new UnitStore();
    store.register(UNIT_A_ID, () => {
      counters[UNIT_A_ID] = (counters[UNIT_A_ID] ?? 0) + 1;
      return Promise.resolve(UNIT_A_TEXT);
    });
    const locator = new DiagnosticLocator(store);
    const metas = [];
    for (let i = 0; i < 16; i += 1) {
      const line = (i % 5) + 1;
      const meta = {
        id: `mix-${i}`,
        unitId: UNIT_A_ID,
        left: { line, column: 0, length: 0, message: '' },
        right: { line, column: 1, length: 0, message: '' },
      };
      metas.push(meta);
      locator.registerStatement(meta);
    }
    const tasks = [];
    for (const meta of metas) {
      tasks.push(locator.locate(meta.id, 'left'), locator.locate(meta.id, 'right'));
    }
    assertEqual(tasks.length, 32);
    const results = await Promise.all(tasks);
    assertEqual(results.length, 32);
    assertEqual(counters[UNIT_A_ID], 1);
    assertEqual(store.totalLoads(), 1);
  });

  it('两个发布单元各自只载入一次（unit-a 与 unit-b 互不影响）', async () => {
    const counters = {};
    const store = new UnitStore();
    store.register(UNIT_A_ID, () => {
      counters[UNIT_A_ID] = (counters[UNIT_A_ID] ?? 0) + 1;
      return Promise.resolve(UNIT_A_TEXT);
    });
    store.register(UNIT_B_ID, () => {
      counters[UNIT_B_ID] = (counters[UNIT_B_ID] ?? 0) + 1;
      return Promise.resolve(UNIT_B_TEXT);
    });
    const locator = new DiagnosticLocator(store);
    for (const meta of SAMPLE_STATEMENTS) locator.registerStatement(meta);
    const tasks = [];
    for (const meta of SAMPLE_STATEMENTS) {
      tasks.push(locator.locate(meta.id, 'left'), locator.locate(meta.id, 'right'));
    }
    await Promise.all(tasks);
    assertEqual(counters[UNIT_A_ID], 1);
    assertEqual(counters[UNIT_B_ID], 1);
    assertEqual(store.totalLoads(), 2);
  });

  it('对同一单元的并发裸 load 调用合并为一次真实载入', async () => {
    let calls = 0;
    const store = new UnitStore();
    store.register('u', () => {
      calls += 1;
      return new Promise((resolve) => setTimeout(() => resolve('text'), 5));
    });
    const results = await Promise.all([store.load('u'), store.load('u'), store.load('u')]);
    assertEqual(calls, 1);
    assertDeepEqual(results, ['text', 'text', 'text']);
  });
});

// ---------------------------------------------------------------------------
// G6 45 次左右分支反向抵达：列不得合并
// ---------------------------------------------------------------------------
describe('G6 45 次左右分支反向抵达，已定位的列不得合并', () => {
  it('23 条语句 × 2 侧 = 46 个定位，取前 45 次；右侧先抵达、左侧后抵达', async () => {
    const reversal = buildReversalStatements(23);
    const { locator, store } = await buildSampleEnvironment(UnitStore, DiagnosticLocator, reversal);
    const sequence = [];
    // 反向抵达：每条语句先 right 后 left
    for (const meta of reversal) {
      sequence.push([meta.id, 'right'], [meta.id, 'left']);
    }
    assertEqual(sequence.length, 46);
    const first45 = sequence.slice(0, 45);
    assertEqual(first45.length, 45);

    const seen = new Map();
    for (const [id, side] of first45) {
      const loc = await locator.locate(id, side);
      const key = `${id}#${side}`;
      assert(!seen.has(key), `同一诊断点不应重复执行: ${key}`);
      seen.set(key, loc);
      // 同行的左右两侧必须保持各自的列，禁止按行号合并
      const expectedColumn = side === 'right' ? 1 : 0;
      assertEqual(loc.column, expectedColumn);
      assertEqual(loc.side, side);
      assertEqual(loc.statementId, id);
    }

    assertEqual(seen.size, 45);
    assertEqual(locator.cacheSize, 45);

    // 对所有已完成语句逐对核验：同路左右列均独立保留
    const completedIds = new Set(first45.map(([id]) => id));
    for (const id of completedIds) {
      const pair = await locator.locateBoth(id);
      assertEqual(pair.left.line, pair.right.line);
      assertEqual(pair.left.column, 0);
      assertEqual(pair.right.column, 1);
      // 单元 A 各行首字符均为 BMP，故 UTF-16 下标同样分别为 0/1
      assertEqual(pair.left.utf16Index, 0);
      assertEqual(pair.right.utf16Index, 1);
      assert(pair.left !== pair.right);
    }

    // 补齐最后一个定位后缓存为 46 项，且单元仍只载入一次
    await locator.locate(reversal[22].id, 'left');
    assertEqual(locator.cacheSize, 46);
    assertEqual(store.totalLoads(), 1);
    assertEqual(store.loadCount(UNIT_A_ID), 1);
  });

  it('同一行被多条反向语句共享时，各语句左右列仍独立（键含语句 id 与侧）', async () => {
    const reversal = buildReversalStatements(23);
    const { locator } = await buildSampleEnvironment(UnitStore, DiagnosticLocator, reversal);
    // rev-00 / rev-05 / rev-10 / rev-15 / rev-20 都指向第 1 行
    const sameLineIds = ['rev-00', 'rev-05', 'rev-10', 'rev-15', 'rev-20'];
    const rightCols = new Set();
    const leftCols = new Set();
    for (const id of sameLineIds) {
      const r = await locator.locate(id, 'right');
      const l = await locator.locate(id, 'left');
      assertEqual(r.line, 1);
      assertEqual(l.line, 1);
      assertEqual(r.column, 1);
      assertEqual(l.column, 0);
      rightCols.add(r);
      leftCols.add(l);
    }
    // 五个不同语句的右侧定位对象彼此独立，未被合并
    assertEqual(rightCols.size, 5);
    assertEqual(leftCols.size, 5);
    assertEqual(locator.cacheSize, 10);
  });
});

// ---------------------------------------------------------------------------
// G7 回归对照：两种刻意错误的实现必须暴露出缺陷
// ---------------------------------------------------------------------------
describe('G7 回归对照：错误实现必须被本测试抓出', () => {
  // 错误实现 A：把码点列直接当作 UTF-16 下标（忽略补充平面字符占 2 个码元）
  function naiveUtf16Locate(line, column) {
    return line[column]; // 直接按下标取字符
  }

  it('错误实现 A：在补充平面字符行上取错字符（证明码点列≠UTF16下标）', () => {
    const line = UNIT_A_TEXT.split('\n')[0]; // stmt-A1 所在行
    const wrong = naiveUtf16Locate(line, 19); // 正确码点列 19 是 🚀
    assert(wrong !== '🚀', '朴素 UTF-16 下标实现必然取错字符');
    // 对照：正确实现取到 🚀
    const cps = Array.from(line);
    assertEqual(cps[19], '🚀');
  });

  // 错误实现 B：仅按行号缓存，右侧覆盖左侧——题面描述的“两次高亮指向同一列”
  function createLineKeyedBuggyLocator() {
    const byLine = new Map();
    return {
      async locate(line, column) {
        if (!byLine.has(line)) byLine.set(line, column); // 先到先得，后续全被吞掉
        return byLine.get(line);
      },
    };
  }

  it('错误实现 B：按行号缓存会把左右两列错误合并', async () => {
    const buggy = createLineKeyedBuggyLocator();
    const left = await buggy.locate(3, 15);  // stmt-A3 左
    const right = await buggy.locate(3, 16); // stmt-A3 右，同行
    assertEqual(left, 15);
    assertEqual(right, 15); // 缺陷复现：右侧错误返回了左侧的列
    assert(left === right, '错误实现确实合并了两列');

    // 对照：真实定位器不会合并
    const { locator } = await buildSampleEnvironment(UnitStore, DiagnosticLocator);
    const goodLeft = await locator.locate('stmt-A3', 'left');
    const goodRight = await locator.locate('stmt-A3', 'right');
    assert(goodLeft.column !== goodRight.column);
  });
});

// ---------------------------------------------------------------------------
// G8 数据最小化
// ---------------------------------------------------------------------------
describe('G8 防御性数据最小化', () => {
  it('定位结果只暴露约定字段且被冻结，不包含整份原始单元', async () => {
    const { locator } = await buildSampleEnvironment(UnitStore, DiagnosticLocator);
    const loc = await locator.locate('stmt-A1', 'left');
    assertDeepEqual(
      Object.keys(loc).sort(),
      ['column', 'length', 'line', 'lineIndex', 'lineSnippet', 'side', 'snippet', 'statementId', 'unitId', 'utf16Index'].sort(),
    );
    assert(Object.isFrozen(loc));
    let mutated = false;
    try {
      loc.column = 999;
    } catch {
      mutated = true;
    }
    assert(mutated || loc.column === 15);
    assert(!('rawText' in loc) && !('fullSource' in loc) && !('lines' in loc));
    // lineSnippet 只是当前行，不含其它行内容
    assert(!loc.lineSnippet.includes('\n'));
  });

  it('未载入单元前 store 不持有原始文本，且未请求的单元永不载入', async () => {
    const counters = {};
    const store = new UnitStore();
    store.register(UNIT_A_ID, () => {
      counters[UNIT_A_ID] = (counters[UNIT_A_ID] ?? 0) + 1;
      return Promise.resolve(UNIT_A_TEXT);
    });
    store.register(UNIT_B_ID, () => {
      counters[UNIT_B_ID] = (counters[UNIT_B_ID] ?? 0) + 1;
      return Promise.resolve(UNIT_B_TEXT);
    });
    assertEqual(store.isLoaded(UNIT_A_ID), false);
    assertEqual(store.isLoaded(UNIT_B_ID), false);
    const locator = new DiagnosticLocator(store);
    for (const meta of SAMPLE_STATEMENTS.filter((m) => m.unitId === UNIT_A_ID)) {
      locator.registerStatement(meta);
    }
    await locator.locate('stmt-A1', 'left');
    assertEqual(store.isLoaded(UNIT_A_ID), true);
    assertEqual(store.isLoaded(UNIT_B_ID), false);
    assertEqual(counters[UNIT_B_ID], undefined);
  });
});

// ---------------------------------------------------------------------------
// G9 高亮渲染
// ---------------------------------------------------------------------------
describe('G9 高亮渲染：代理对安全、转义、零宽度插入点', () => {
  it('buildSegments 按码点切分，marked 段为完整补充平面字符', () => {
    const segs = buildSegments('a😀b', 1, 1);
    assertDeepEqual(segs, [
      { text: 'a', marked: false },
      { text: '😀', marked: true },
      { text: 'b', marked: false },
    ]);
  });

  it('零长度区间生成空 marked 插入点段', () => {
    const segs = buildSegments('ab', 1, 0);
    assertDeepEqual(segs, [
      { text: 'a', marked: false },
      { text: '', marked: true },
      { text: 'b', marked: false },
    ]);
  });

  it('renderLineHtml 转义 HTML 且为正确的侧输出 mark', () => {
    // 'x <b> 🚀' 的码点列：x=0, 空格=1, <=2, b=3, >=4, 空格=5, 🚀=6
    const html = renderLineHtml('x <b> 🚀', { column: 6, length: 1, side: 'right' });
    assert(html.includes('&lt;b&gt;'), '尖括号必须被转义');
    assert(html.includes('<mark class="mark" data-side="right">🚀</mark>'));
  });

  it('零宽度插入点渲染为带 data-caret 的空 mark', () => {
    const html = renderLineHtml('ab', { column: 1, length: 0, side: 'left' });
    assert(html.includes('data-caret="1"'));
    assert(html.includes('data-side="left"'));
  });

  it('escapeHtml 覆盖五种危险字符', () => {
    assertEqual(escapeHtml(`<>&"'`), '&lt;&gt;&amp;&quot;&#39;');
  });

  it('非法高亮区间抛出 RangeError', () => {
    let err;
    try {
      buildSegments('ab', 1, 5);
    } catch (e) {
      err = e;
    }
    assert(err instanceof RangeError);
  });
});

// ---------------------------------------------------------------------------
// 运行入口（Node）
// ---------------------------------------------------------------------------
const isNode = typeof process !== 'undefined' && process.versions != null && process.versions.node != null;

if (isNode) {
  const startedAt = performance.now();
  const results = await run();
  const elapsed = performance.now() - startedAt;
  let passed = 0;
  let failed = 0;
  let lastGroup = '';
  for (const r of results) {
    if (r.group !== lastGroup) {
      console.log(`\n${r.group}`);
      lastGroup = r.group;
    }
    if (r.ok) {
      passed += 1;
      console.log(`  ✓ ${r.name} (${r.elapsedMs.toFixed(2)} ms)`);
    } else {
      failed += 1;
      console.log(`  ✗ ${r.name}`);
      console.log(`      ${r.error && r.error.stack ? r.error.stack.split('\n').slice(0, 3).join('\n      ') : r.error}`);
    }
  }
  console.log(`\n合计 ${passed + failed} 项：通过 ${passed}，失败 ${failed}，耗时 ${elapsed.toFixed(2)} ms`);
  process.exitCode = failed === 0 ? 0 : 1;
}

export { groups, run };
