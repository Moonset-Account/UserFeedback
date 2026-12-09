/**
 * tests.js —— 制作台真实浏览器测试套件（零依赖，随 tests.html 运行）。
 *
 * 覆盖：
 *  A. 整数分配纯模型：题面点名 127/7、5 列对照、整除、最小边界、非法输入、
 *     数千组确定性属性用例与物理拼接；
 *  B. 真实 DOM：37 行样本在两个宽度档位下的铺满与边线方向、127/7 校准标本、
 *     零宽/等宽边界标尺；
 *  C. 批次性能契约：优化批处理批次内布局读取为 0（≤5 预算），
 *     朴素反例精确复现 38 次布局强制读取。原生 LayoutCount 由 CDP 审计脚本核验。
 */

import { describe, test, assert, runTests } from './test-harness.js';
import { distributeWidths, physicalColumns, checkTiling } from './ruler-layout.js';
import { SAMPLE_ROWS, WIDTH_PRESETS, SWITCH_WIDTH, BASE_WIDTH, sampleStats } from './samples.js';
import { createStudio, createRulerElement, createNaiveBenchmark } from './studio.js';
import { createLayoutReadMeter } from './layout-meter.js';
import { verifyRuler, verifyStudio, nextFrames } from './geometry.js';

const meter = createLayoutReadMeter();

function seededRng(seed) {
  let s = seed >>> 0;
  return () => {
    s = (s * 1664525 + 1013904223) >>> 0;
    return s / 4294967296;
  };
}

/* ---------------- A. 纯模型 ---------------- */

describe('A. 整数像素分配模型（题面核心规则）', () => {
  test('127px / 7 列 · LTR：余数 1px 给阅读起点列 → [19,18,18,18,18,18,18]', () => {
    const w = distributeWidths(127, 7, 'ltr');
    assert.deepEq(w, [19, 18, 18, 18, 18, 18, 18]);
    assert.eq(w.reduce((a, b) => a + b, 0), 127, '列宽之和必须等于 127');
    assert.ok(w.every(Number.isInteger), '所有宽度必须是整数');
    assert.eq(w[0] - w[1], 1, '起点列应比其余列多 1px');
  });

  test('127px / 7 列 · RTL：阅读序分配相同，但 +1 列位于物理最右', () => {
    const w = distributeWidths(127, 7, 'rtl');
    assert.deepEq(w, [19, 18, 18, 18, 18, 18, 18]);
    const cols = physicalColumns(127, 7, 'rtl');
    const first = cols[0]; // 阅读起点第一列
    assert.eq(first.width, 19);
    assert.eq(first.physicalRight, 127, 'RTL 起点列右缘必须贴标尺物理右缘 127');
    assert.eq(first.physicalLeft, 108, '127-19=108');
    const physicalLeftmost = [...cols].sort((a, b) => a.physicalLeft - b.physicalLeft)[0];
    assert.eq(physicalLeftmost.readingIndex, 6, '物理最左列应是阅读顺序最后一列');
    assert.eq(physicalLeftmost.width, 18);
  });

  test('127px / 5 列对照：127 = 5×25 + 2 → [26,26,25,25,25]', () => {
    assert.deepEq(distributeWidths(127, 5, 'ltr'), [26, 26, 25, 25, 25]);
    assert.deepEq(distributeWidths(127, 5, 'rtl'), [26, 26, 25, 25, 25]);
  });

  test('整除情形 126 / 7：每列严格 18px，无余数', () => {
    assert.deepEq(distributeWidths(126, 7, 'ltr'), [18, 18, 18, 18, 18, 18, 18]);
  });

  test('边界：宽度恰好等于列数 7 / 7 → 每列 1px', () => {
    assert.deepEq(distributeWidths(7, 7, 'ltr'), [1, 1, 1, 1, 1, 1, 1]);
  });

  test('边界：总宽小于列数 3 / 7 → [1,1,1,0,0,0,0]，仍为整数且求和正确', () => {
    const w = distributeWidths(3, 7, 'ltr');
    assert.deepEq(w, [1, 1, 1, 0, 0, 0, 0]);
    assert.eq(w.reduce((a, b) => a + b, 0), 3);
  });

  test('边界：0 / 7 → 全 0，不产生负数或半像素', () => {
    assert.deepEq(distributeWidths(0, 7, 'rtl'), [0, 0, 0, 0, 0, 0, 0]);
  });

  test('非法输入全部抛错：列数/总宽/方向', () => {
    assert.throws(() => distributeWidths(127, 0), /正整数/);
    assert.throws(() => distributeWidths(127, -7), /正整数/);
    assert.throws(() => distributeWidths(127, 7.5), /正整数/);
    assert.throws(() => distributeWidths(-5, 7), /非负整数/);
    assert.throws(() => distributeWidths(12.5, 7), /非负整数/);
    assert.throws(() => distributeWidths(127, 7, 'ttb'), /未知阅读方向/);
  });

  test('属性测试：2000 组确定性组合下分配与物理拼接不变量成立', () => {
    const rng = seededRng(49636);
    for (let i = 0; i < 2000; i += 1) {
      const total = Math.floor(rng() * 1200); // 0..1199
      const columns = 1 + Math.floor(rng() * 12); // 1..12
      const dir = rng() > 0.5 ? 'ltr' : 'rtl';
      const widths = distributeWidths(total, columns, dir);
      const base = Math.floor(total / columns);
      const rem = total - base * columns;

      assert.eq(widths.length, columns, `case ${i}: 列数`);
      assert.ok(widths.every(Number.isInteger), `case ${i}: 整数`);
      assert.eq(widths.reduce((a, b) => a + b, 0), total, `case ${i}: 求和`);
      assert.ok(Math.max(...widths) - Math.min(...widths) <= 1, `case ${i}: 宽度极差不超过 1`);
      widths.forEach((w, k) => {
        assert.eq(w, base + (k < rem ? 1 : 0), `case ${i}: 余数必须在阅读起点前 ${rem} 列`);
      });
      const tiling = checkTiling(total, columns, dir);
      assert.ok(tiling.ok, `case ${i}: 物理拼接失败 — ${tiling.failures.join('; ')}`);
    }
  });

  test('37 行样本在两个档位、扣除侧栏后全部通过模型拼接核验', () => {
    for (const width of [BASE_WIDTH, SWITCH_WIDTH]) {
      for (const row of SAMPLE_ROWS) {
        const rulerWidth = width - row.sidebar;
        const tiling = checkTiling(rulerWidth, row.columns, row.dir);
        assert.ok(tiling.ok, `${row.id} @${width}: ${tiling.failures.join('; ')}`);
      }
    }
  });

  test('样本数据集统计符合题面：37 行、5/7 列、双向混排、部分行侧栏 5px', () => {
    const s = sampleStats();
    assert.eq(s.total, 37);
    assert.eq(s.columns5 + s.columns7, 37);
    assert.ok(s.columns5 > 0 && s.columns7 > 0, '必须同时存在 5 列与 7 列行');
    assert.ok(s.ltr > 0 && s.rtl > 0, '必须混排两种方向');
    assert.ok(s.sidebarRows > 0, '必须存在被侧栏多占 5px 的行');
    assert.ok(SAMPLE_ROWS.some((r) => r.sidebar === 5));
  });
});

/* ---------------- B. 真实 DOM 几何 ---------------- */

const domHost = document.getElementById('dom-fixture');
const canonicalHost = document.getElementById('canonical-fixture');
const boundaryHost = document.getElementById('boundary-fixture');
const benchHost = document.getElementById('bench-fixture');

const studio = createStudio(domHost, { rows: SAMPLE_ROWS, initialWidth: BASE_WIDTH });

describe('B. 真实浏览器 DOM：铺满、整数像素与边线方向', () => {
  test('制作台挂载了全部 37 行，每行列数与数据一致', () => {
    assert.eq(studio.rowViews.length, 37);
    studio.rowViews.forEach((view) => {
      assert.eq(view.ruler.querySelectorAll(':scope > .ruler-col').length, view.row.columns);
      assert.eq(view.ruler.dataset.dir, view.row.dir);
      const expectedWidth = BASE_WIDTH - view.row.sidebar;
      assert.eq(view.ruler.style.width, `${expectedWidth}px`);
    });
  });

  test('初始档位 960px：37 行几何核验全部通过（铺满 + 1px 边线 + 方向侧）', () => {
    const report = verifyStudio(studio);
    assert.ok(report.ok, report.failures.slice(0, 10).join('\n'));
    assert.eq(report.passedRows, 37);
  });

  test('一次切换到 1180px 后：37 行仍全部铺满且边线方向正确', async () => {
    const measured = meter.measure(() => studio.applyWidthBatch(SWITCH_WIDTH));
    assert.eq(measured.total, 0, '优化批处理写阶段不应读取任何布局属性');
    await nextFrames(2);
    const report = verifyStudio(studio);
    assert.ok(report.ok, report.failures.slice(0, 10).join('\n'));
    assert.eq(report.passedRows, 37);
    assert.eq(studio.width, SWITCH_WIDTH);

    // 列内数字标签必须随批次同步为新的整数分配（R01：5 列 1180/5=236）。
    const r01 = studio.rowViews.find((v) => v.row.id === 'R01');
    const r01Labels = Array.from(r01.ruler.querySelectorAll('.ruler-col .col-label')).map((el) => el.textContent);
    assert.deepEq(r01Labels, ['236', '236', '236', '236', '236']);
    // R02：RTL 7 列 1180 = 7×168 + 4 → 阅读序前 4 列 169。
    const r02 = studio.rowViews.find((v) => v.row.id === 'R02');
    const r02Labels = Array.from(r02.ruler.querySelectorAll('.ruler-col .col-label')).map((el) => el.textContent);
    assert.deepEq(r02Labels, ['169', '169', '169', '169', '168', '168', '168']);
  });

  test('侧栏行 R03（5 列? 实为 7 列 / LTR / 侧栏 5px）：标尺实际宽 1175 且余数在起点', () => {
    const view = studio.rowViews.find((v) => v.row.id === 'R03');
    assert.ok(view, 'R03 存在');
    assert.eq(view.row.sidebar, 5);
    assert.eq(view.ruler.style.width, '1175px');
    // 1175 = 7*167 + 6 → [168×6, 167]
    const widths = Array.from(view.ruler.querySelectorAll('.ruler-col')).map((c) => Number.parseFloat(c.style.width));
    assert.deepEq(widths, [168, 168, 168, 168, 168, 168, 167]);
    const report = verifyRuler(view.ruler);
    assert.ok(report.ok, report.failures.join('\n'));
  });

  test('RTL 行 R02：阅读起点（首列）贴物理右缘且拿到余数像素', () => {
    const view = studio.rowViews.find((v) => v.row.id === 'R02');
    assert.eq(view.row.dir, 'rtl');
    const report = verifyRuler(view.ruler);
    assert.ok(report.ok, report.failures.join('\n'));
    const rulerRect = view.ruler.getBoundingClientRect();
    const firstCol = view.ruler.children[0];
    const firstRect = firstCol.getBoundingClientRect();
    assert.ok(Math.abs(firstRect.right - rulerRect.right) < 0.02, 'RTL 首列右缘必须贴标尺右缘');
    const edge = firstCol.querySelector('.col-edge').getBoundingClientRect();
    assert.ok(Math.abs(edge.right - firstRect.right) < 0.02, 'RTL 边线必须在列的右侧（阅读起点侧）');
  });

  test('LTR 行 R01：首列边线贴物理左缘', () => {
    const view = studio.rowViews.find((v) => v.row.id === 'R01');
    assert.eq(view.row.dir, 'ltr');
    const rulerRect = view.ruler.getBoundingClientRect();
    const firstCol = view.ruler.children[0];
    const firstRect = firstCol.getBoundingClientRect();
    assert.ok(Math.abs(firstRect.left - rulerRect.left) < 0.02, 'LTR 首列左缘必须贴标尺左缘');
    const edge = firstCol.querySelector('.col-edge').getBoundingClientRect();
    assert.ok(Math.abs(edge.left - firstRect.left) < 0.02, 'LTR 边线必须在列的左侧（阅读起点侧）');
  });

  test('题面标本 127px/7 列 LTR 真实渲染：首列 19px 位于最左，边线 1px', () => {
    const ruler = createRulerElement({ totalWidth: 127, columns: 7, dir: 'ltr', id: 't-canon-ltr', highlightExtra: true });
    canonicalHost.appendChild(ruler);
    const report = verifyRuler(ruler);
    assert.ok(report.ok, report.failures.join('\n'));
    const cols = ruler.querySelectorAll('.ruler-col');
    assert.eq(cols[0].style.width, '19px');
    const rulerRect = ruler.getBoundingClientRect();
    const firstRect = cols[0].getBoundingClientRect();
    assert.ok(Math.abs(firstRect.left - rulerRect.left) < 0.02);
    assert.ok(cols[0].classList.contains('col--extra'));
  });

  test('题面标本 127px/7 列 RTL 真实渲染：19px 余数列位于物理最右', () => {
    const ruler = createRulerElement({ totalWidth: 127, columns: 7, dir: 'rtl', id: 't-canon-rtl', highlightExtra: true });
    canonicalHost.appendChild(ruler);
    const report = verifyRuler(ruler);
    assert.ok(report.ok, report.failures.join('\n'));
    const cols = ruler.querySelectorAll('.ruler-col');
    assert.eq(cols[0].style.width, '19px');
    const rulerRect = ruler.getBoundingClientRect();
    const firstRect = cols[0].getBoundingClientRect();
    assert.ok(Math.abs(firstRect.right - rulerRect.right) < 0.02, '多出的 1px 必须在右起阅读起点');
  });

  test('边界标尺 7px/7 列：每列 1px 且铺满', () => {
    const ruler = createRulerElement({ totalWidth: 7, columns: 7, dir: 'ltr', id: 't-bound-7x7' });
    boundaryHost.appendChild(ruler);
    const report = verifyRuler(ruler);
    assert.ok(report.ok, report.failures.join('\n'));
  });

  test('边界标尺 3px/7 列：三列 1px、四列 0px，无半像素且总和铺满', () => {
    const ruler = createRulerElement({ totalWidth: 3, columns: 7, dir: 'rtl', id: 't-bound-3x7' });
    boundaryHost.appendChild(ruler);
    const report = verifyRuler(ruler);
    assert.ok(report.ok, report.failures.join('\n'));
    const widths = Array.from(ruler.querySelectorAll('.ruler-col')).map((c) => c.style.width);
    assert.deepEq(widths, ['1px', '1px', '1px', '0px', '0px', '0px', '0px']);
  });
});

/* ---------------- C. 批次性能契约 ---------------- */

describe('C. 一次换宽的布局次数契约', () => {
  test('优化批处理（37 行一次切换）批次内布局强制读取 ≤ 5（实测 0）', () => {
    const measured = meter.measure(() => studio.applyWidthBatch(BASE_WIDTH));
    assert.ok(measured.total <= 5, `批次内布局读取 ${measured.total} 超过预算 5`);
    assert.eq(measured.total, 0, '纯写批次不应有任何布局读取');
  });

  test('朴素逐行反例在 37 行上精确产生 38 次布局强制读取', () => {
    const benchmark = createNaiveBenchmark(benchHost, { rows: SAMPLE_ROWS, width: BASE_WIDTH });
    const measured = meter.measure(() => benchmark.runNaiveSwitch(SWITCH_WIDTH));
    assert.eq(measured.total, 38, `期望 38 次，实际 ${measured.total}（${JSON.stringify(measured.counts)}）`);
    assert.eq(measured.counts.offsetWidth, 37, '37 行各一次 offsetWidth');
    assert.eq(measured.counts.offsetHeight, 1, '循环外一次 body.offsetHeight 收尾');
  });

  test('同一基准夹具上的优化批处理计数为 0，且最终几何仍全部正确', async () => {
    const benchmark = createNaiveBenchmark(benchHost, { rows: SAMPLE_ROWS, width: BASE_WIDTH });
    const measured = meter.measure(() => benchmark.runBatchedSwitch(SWITCH_WIDTH));
    assert.eq(measured.total, 0);
    await nextFrames(2);
    const fakeStudio = { rowViews: benchmark.views };
    const report = verifyStudio(fakeStudio);
    assert.ok(report.ok, report.failures.slice(0, 10).join('\n'));
  });
});

runTests();
