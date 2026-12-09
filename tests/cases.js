// cases.js —— Node 与浏览器共用的真实测试用例。
// 环境差异通过 env 注入：
//   env.kind: 'node' | 'browser'
//   env.buildTable(model): 用模拟 DOM 或真实 document 构造同接口 table
//   env.appHandle: 浏览器端挂载后的应用句柄（Node 下为 undefined）
import {
  sanitizeTableModel,
  sanitizeTableElement,
  countMarkers,
  DEFAULT_PRIVATE_PATTERN,
} from '../js/sanitizer.js';
import { buildSampleTableModel, SAMPLE_GROUP_COUNT } from '../js/data.js';
import { naiveSanitizeByDomPosition } from '../js/naive.js';

/* ---------- 纯 JS 模拟 DOM（仅实现净化逻辑实际依赖的标准接口） ---------- */

class FakeCell {
  constructor(text, rowspan, colspan) {
    this.innerText = text;
    this.textContent = text;
    this.rowSpan = rowspan;
    this.colSpan = colspan;
  }
}

class FakeRow {
  constructor(cells) {
    this.cells = cells.map(
      (c) => new FakeCell(c.text, c.rowspan || 1, c.colspan || 1)
    );
  }
}

class FakeTable {
  constructor(model) {
    this.rows = model.rows.map((r) => new FakeRow(r.cells));
  }
}

export function buildFakeTable(model) {
  return new FakeTable(model);
}

/* ---------- 断言工具 ---------- */

export function makeAssert() {
  const failures = [];
  const api = {
    failures,
    ok(cond, msg) {
      if (!cond) failures.push(msg || '期望真值却得到假值');
    },
    eq(actual, expected, msg) {
      if (actual !== expected) {
        failures.push(`${msg || '相等断言失败'}：期望 ${JSON.stringify(expected)}，实际 ${JSON.stringify(actual)}`);
      }
    },
    deepEq(actual, expected, msg) {
      const a = JSON.stringify(actual);
      const b = JSON.stringify(expected);
      if (a !== b) failures.push(`${msg || '深度相等断言失败'}：期望 ${b}，实际 ${a}`);
    },
    contains(haystack, needle, msg) {
      if (!String(haystack).includes(needle)) {
        failures.push(`${msg || '包含断言失败'}：${JSON.stringify(needle)} 不在文本中`);
      }
    },
    notContains(haystack, needle, msg) {
      if (String(haystack).includes(needle)) {
        failures.push(`${msg || '排除断言失败'}：文本中仍存在 ${JSON.stringify(needle)}`);
      }
    },
    greaterThan(actual, threshold, msg) {
      if (!(actual > threshold)) failures.push(`${msg || '大于断言失败'}：${actual} 未大于 ${threshold}`);
    },
  };
  return api;
}

/* ---------- 边界模型构造 ---------- */

// 私有列在不同物理下标出现的混合 rowspan 模型。
function buildMixedRowspanModel() {
  return {
    rows: [
      { cells: [{ text: '组名' }, { text: '内部-H' }, { text: '读数' }] },
      { cells: [
        { text: 'A', rowspan: 3 },
        { text: '内部-P1' },
        { text: '10.0' },
      ] },
      { cells: [{ text: '内部-P2' }, { text: '11.0' }] }, // 私有标记物理下标 0
      { cells: [{ text: '内部-P3' }, { text: '12.0' }] },
      { cells: [
        { text: 'B', rowspan: 2 },
        { text: '内部-P4' },
        { text: '13.0' },
      ] },
      { cells: [{ text: '内部-P5' }, { text: '14.0' }] },
    ],
  };
}

// 3000 物理行（1500 组 × 2 行），用于性能验证。
function buildLargeModel(groupCount) {
  const rows = [
    { cells: [{ text: 'g' }, { text: '内部-head' }, { text: 'v' }] },
  ];
  for (let i = 0; i < groupCount; i += 1) {
    const name = `LG-${i}`;
    rows.push({
      cells: [
        { text: name, rowspan: 2 },
        { text: `内部-L${i}a` },
        { text: `${i}.1` },
      ],
    });
    rows.push({
      cells: [{ text: `内部-L${i}b` }, { text: `${i}.2` }],
    });
  }
  return { rows };
}

/* ---------- 测试用例 ---------- */

export const cases = [
  {
    name: '样例：32 组成对行净化后逐项对应、结构完整',
    run(env, t) {
      const sample = buildSampleTableModel();
      const result = sanitizeTableModel(sample, [0, 2]);

      t.eq(result.rows.length, 1 + SAMPLE_GROUP_COUNT * 2, '输出行数=表头+64 数据行');
      t.ok(result.rows.every((r) => r.length === 2), '每行恰好 2 个字段');
      t.deepEq(result.rows, sample.expectedOutput, '组名/读数/行顺序与期望逐项一致');

      result.rows.slice(1).forEach((r, i) => {
        const groupIndex = Math.floor(i / 2) + 1;
        t.eq(r[0], `G-${String(groupIndex).padStart(2, '0')}`, `第 ${i + 1} 数据行组名向下填充正确`);
      });

      const lines = result.tsv.split('\n');
      t.eq(lines.length, result.rows.length, 'TSV 物理行数与输出行数一致');
      t.ok(lines.every((line) => line.split('\t').length === 2), 'TSV 每行恰好 2 个制表字段');

      t.eq(result.sourceMarkerCount, 65, '源表含 65 个私有标记（表头 1 + 64 数据标记）');
      t.eq(result.outgoingMarkerCount, 0, '外发文本私有标记为零');
      t.eq(result.retainedCellCount, 98, '保留单元格计数=表头2+每组3');
      t.eq(result.droppedCellCount, 65, '剔除单元格计数=表头私有1+64 标记');
    },
  },
  {
    name: '回归对照：按 DOM 物理位置删格必然泄漏 32 个内部标记',
    run(env, t) {
      const table = env.buildTable(buildSampleTableModel());
      const naiveText = naiveSanitizeByDomPosition(table, [0, 2]);
      t.eq(countMarkers(naiveText), 32, '错误示范泄漏每组次行的内部标记');
      const leakLines = naiveText.split('\n').filter((l) => l.includes('内部-'));
      t.eq(leakLines.length, 32, '共 32 行被污染');
      t.ok(leakLines.every((l) => l.split('\t')[1] === ''), '被污染行的读数位置反而塌缩为空');

      const correct = sanitizeTableElement(env.buildTable(buildSampleTableModel()), [0, 2]);
      t.eq(correct.outgoingMarkerCount, 0, '正确实现外发标记为零');
      t.ok(naiveText !== correct.tsv, '错误与正确输出确实不同');
    },
  },
  {
    name: '内部第 2 列无论处于第几个 DOM 位置都不会被复制',
    run(env, t) {
      const table = env.buildTable(buildMixedRowspanModel());
      const result = sanitizeTableElement(table, [0, 2]);

      t.eq(result.rows.length, 6, '六个物理源行各对应一个输出行');
      t.ok(result.rows.every((r) => r.length === 2), '字段宽度恒定');
      t.eq(result.outgoingMarkerCount, 0, '混合 rowspan 下私有标记仍为零');
      t.notContains(result.tsv, '内部-', 'TSV 中不存在内部标记前缀');
      t.deepEq(result.rows, [
        ['组名', '读数'],
        ['A', '10.0'],
        ['A', '11.0'],
        ['A', '12.0'],
        ['B', '13.0'],
        ['B', '14.0'],
      ], '跨行组名向下填充、读数顺序保持');
    },
  },
  {
    name: '边界：空表格返回空输出且计数为零',
    run(env, t) {
      const result = sanitizeTableModel({ rows: [] }, [0, 2]);
      t.deepEq(result.rows, [], '无行');
      t.eq(result.tsv, '', 'TSV 为空字符串');
      t.eq(result.retainedCellCount, 0, '保留计数 0');
      t.eq(result.droppedCellCount, 0, '剔除计数 0');
      t.eq(result.outgoingMarkerCount, 0, '标记计数 0');
    },
  },
  {
    name: '边界：允许列集合为空时全部字段为空且全部单元格被剔除',
    run(env, t) {
      const sample = buildSampleTableModel();
      const result = sanitizeTableModel(sample, []);
      t.eq(result.rows.length, 65, '行数仍与源物理行一致');
      t.ok(result.rows.every((r) => Array.isArray(r) && r.length === 0), '每行零字段');
      t.eq(result.retainedCellCount, 0, '无单元格保留');
      t.greaterThan(result.droppedCellCount, 0, '全部单元格被剔除');
      t.eq(result.outgoingMarkerCount, 0, '外发标记为零');
    },
  },
  {
    name: '边界：允许列乱序与重复输入被规范化，输出按列下标升序',
    run(env, t) {
      const sample = buildSampleTableModel();
      const result = sanitizeTableModel(sample, [2, 0, 2]);
      t.deepEq(result.allowedColumns, [0, 2], '允许列去重并升序');
      t.deepEq(result.rows, sample.expectedOutput, '输出与标准顺序完全一致');
      t.eq(result.outgoingMarkerCount, 0, '外发标记为零');
    },
  },
  {
    name: '边界：整表只含私有列时外发全空、计数如实',
    run(env, t) {
      const model = {
        rows: [
          { cells: [{ text: '内部-only1' }] },
          { cells: [{ text: '内部-only2' }] },
        ],
      };
      const result = sanitizeTableModel(model, [0, 2]);
      t.deepEq(result.rows, [['', ''], ['', '']], '两行两空字段');
      t.eq(result.sourceMarkerCount, 2, '源标记计数为 2');
      t.eq(result.outgoingMarkerCount, 0, '外发标记为零');
      t.eq(result.droppedCellCount, 2, '两个私有单元格均被剔除');
    },
  },
  {
    name: '边界：无合并单元格的普通表格按逻辑列正常裁剪',
    run(env, t) {
      const model = {
        rows: [
          { cells: [{ text: 'a' }, { text: '内部-x' }, { text: 'c' }] },
          { cells: [{ text: 'd' }, { text: '内部-y' }, { text: 'f' }] },
        ],
      };
      const result = sanitizeTableModel(model, [0, 2]);
      t.deepEq(result.rows, [['a', 'c'], ['d', 'f']], '仅保留第 1、3 逻辑列');
      t.eq(result.outgoingMarkerCount, 0, '私有标记为零');
    },
  },
  {
    name: '边界：colspan 横跨私有列时整格剔除，不做拆分猜测',
    run(env, t) {
      const model = {
        rows: [
          { cells: [{ text: '组名' }, { text: '内部-H' }, { text: '读数' }] },
          { cells: [
            { text: 'G1', rowspan: 2 },
            { text: 'PRIVATE 横跨第2-3列', colspan: 2 },
          ] },
          { cells: [{ text: '内部-z' }, { text: '9.9' }] },
        ],
      };
      const result = sanitizeTableModel(model, [0, 2]);
      t.notContains(result.tsv, 'PRIVATE', '横跨私有列的单元格整格不出现');
      t.notContains(result.tsv, '内部-', '其余私有单元格同样不出现');
      t.deepEq(result.rows[1], ['G1', ''], '首行第 3 列位置安全留空');
      t.deepEq(result.rows[2], ['G1', '9.9'], '续行读数与组名填充仍正确');
      t.greaterThan(result.droppedCellCount, 0, '剔除计数反映整格剔除');
    },
  },
  {
    name: '边界：只允许逻辑第 3 列时读数全保留、标记仍为零',
    run(env, t) {
      const sample = buildSampleTableModel();
      const result = sanitizeTableModel(sample, [2]);
      t.ok(result.rows.every((r) => r.length === 1), '每行仅 1 个字段');
      t.eq(result.outgoingMarkerCount, 0, '私有标记为零');
      t.deepEq(
        result.rows.slice(1).map((r) => r[0]),
        sample.expectedOutput.slice(1).map((r) => r[1]),
        '读数序列与样例期望完全一致'
      );
    },
  },
  {
    name: '边界：fillMerged=false 时续行组名留空但上下行仍可辨认',
    run(env, t) {
      const sample = buildSampleTableModel();
      const result = sanitizeTableModel(sample, [0, 2], { fillMerged: false });
      const dataRows = result.rows.slice(1);
      t.eq(dataRows.filter((r) => r[0] !== '').length, SAMPLE_GROUP_COUNT, '每组仅首行带组名');
      t.eq(dataRows.filter((r) => r[0] === '').length, SAMPLE_GROUP_COUNT, '每组次行组名留空');
      t.ok(dataRows.every((r) => r[1] !== ''), '所有读数不受影响');
      t.eq(result.outgoingMarkerCount, 0, '私有标记仍为零');
    },
  },
  {
    name: '防御：制表符与换行被中和，字段数无法被注入打乱',
    run(env, t) {
      const model = {
        rows: [
          { cells: [
            { text: '公开\t字段\n注入' },
            { text: '内部- Secret' },
            { text: '正常读数' },
          ] },
        ],
      };
      const result = sanitizeTableModel(model, [0, 2]);
      const line = result.tsv.split('\n')[0];
      t.eq(line.split('\t').length, 2, '该行仍恰好 2 个制表字段');
      t.eq(result.rows[0][0], '公开 字段 注入', '字段内制表/换行压成空格');
      t.notContains(result.tsv, 'Secret', '私有列整列剔除，标记不随注入逃逸');
    },
  },
  {
    name: '性能：3000 物理行合并表格在时限内完成且零泄漏',
    run(env, t) {
      const model = buildLargeModel(1500);
      const started = Date.now();
      const result = sanitizeTableModel(model, [0, 2]);
      const elapsed = Date.now() - started;
      t.eq(result.rows.length, 3001, '1 表头 + 3000 数据行');
      t.eq(result.outgoingMarkerCount, 0, '大表私有标记为零');
      t.ok(result.rows.every((r) => r.length === 2), '大表字段宽度恒定');
      t.eq(result.rows[3000][1], '1499.2', '末行读数正确');
      t.ok(elapsed < 1000, `净化耗时 ${elapsed}ms 小于 1000ms`);
    },
  },
  {
    name: 'DOM 适配：结果只含原始数据，且重复净化幂等',
    run(env, t) {
      const table = env.buildTable(buildSampleTableModel());
      const r1 = sanitizeTableElement(table, [0, 2]);
      const r2 = sanitizeTableElement(table, [0, 2]);
      t.deepEq(r1, r2, '两次净化结果深度相等');
      const roundTrip = JSON.parse(JSON.stringify(r1));
      t.deepEq(roundTrip, r1, '结果可 JSON 无损序列化（无 DOM 节点引用外泄）');
      t.eq(r1.outgoingMarkerCount, 0, '外发标记为零');
    },
  },
  {
    name: '诊断：countMarkers 无状态化复用，重复调用结果稳定',
    run(env, t) {
      const text = '内部-M001 PRIVATE secret SECRET';
      t.eq(countMarkers(text), 4, '四类标记各计一次');
      t.eq(countMarkers(text), countMarkers(text), '连续调用计数稳定');
      t.eq(countMarkers('公开文本无标记', DEFAULT_PRIVATE_PATTERN), 0, '无标记文本计数为 0');
    },
  },
  {
    name: '浏览器 E2E：页面公开视图、外发文本与按钮行为（Node 下跳过）',
    browserOnly: true,
    run(env, t) {
      const app = env.appHandle;
      t.ok(app, '应用句柄存在');
      const doc = env.document;
      const publishedSlot = doc.querySelector('[data-slot="published-table"]');
      const tsvBox = doc.querySelector('[data-slot="tsv"]');
      const naiveBox = doc.querySelector('[data-slot="naive-output"]');

      const pubRows = publishedSlot.querySelectorAll('tr');
      t.eq(pubRows.length, 65, '公开表格 65 个物理行');
      t.ok(
        Array.from(pubRows).every((tr) => tr.querySelectorAll('th,td').length === 2),
        '公开表格每行恰好 2 个单元格'
      );
      t.eq(publishedSlot.querySelectorAll('[data-private]').length, 0, '公开视图无私有节点');
      t.eq(countMarkers(publishedSlot.textContent), 0, '公开视图文本零标记');
      t.eq(tsvBox.value, app.getLastResult().tsv, '外发文本框与净化结果一致');
      t.eq(countMarkers(tsvBox.value), 0, '外发文本框零标记');
      t.eq(countMarkers(naiveBox.value), 32, '页面对照区真实复现 32 处泄漏');

      const before = tsvBox.value;
      doc.querySelector('[data-action="publish"]').click();
      t.eq(tsvBox.value, before, '重新生成后内容幂等');
      t.eq(publishedSlot.querySelectorAll('tr').length, 65, '重新生成后行数不变');
      t.eq(publishedSlot.querySelectorAll('[data-private]').length, 0, '重新生成后仍无私有节点');
      t.eq(countMarkers(tsvBox.value), 0, '重新生成后标记仍为零');
    },
  },
];

export async function runSuite(env) {
  const report = [];
  let passed = 0;
  let skipped = 0;
  for (const c of cases) {
    if (c.browserOnly && env.kind !== 'browser') {
      skipped += 1;
      report.push(`  SKIP  ${c.name}（仅浏览器执行）`);
      continue;
    }
    const assert = makeAssert();
    try {
      await c.run(env, assert);
    } catch (err) {
      assert.failures.push(`用例抛异常：${err && err.stack ? err.stack : err}`);
    }
    if (assert.failures.length === 0) {
      passed += 1;
      report.push(`  PASS  ${c.name}`);
    } else {
      report.push(`  FAIL  ${c.name}`);
      assert.failures.forEach((f) => report.push(`        - ${f}`));
    }
  }
  return {
    passed,
    failed: cases.length - passed - skipped,
    skipped,
    total: cases.length,
    text: report.join('\n'),
  };
}
