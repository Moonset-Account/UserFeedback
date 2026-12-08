/**
 * test.js —— 浏览器内测试（headless Chrome 与手动打开均可）。
 * 全部使用合成输入，不访问任何外部地址。
 *
 * 覆盖：
 *   纯逻辑分页（正常/边界）、真实 DOM 测量、两种版宽合计布局预算 ≤ 8、
 *   缩窄重分页的页序/标题归属/每页高度不变量、朴素逐条测量 = 64 次布局的反例对照。
 */
import { paginate, assertInvariants, BLOCK_GAP } from '../js/paginator.js';
import { LayoutCounter } from '../js/layout-counter.js';
import { PatternMeasurer } from '../js/measurer.js';
import { generateGroups, flattenGroups, generatePageHeights, WIDTHS, GROUP_COUNT } from '../js/data.js';

const results = [];
let passCount = 0;
let failCount = 0;

function record(name, ok, detail = '') {
  results.push({ name, ok, detail });
  if (ok) passCount += 1; else failCount += 1;
}

function assert(cond, msg) { if (!cond) throw new Error(msg); }
function approx(a, b, eps = 0.5) { return Math.abs(a - b) <= eps; }

function makeBlock(id, height, extra = {}) {
  return { id, groupId: id.split('-')[0], type: extra.type || 'body', text: id, height, keepWithNext: false, ...extra };
}

function heading(id, height) { return makeBlock(id, height, { type: 'heading', keepWithNext: true }); }
function body(id, height) { return makeBlock(id, height, { type: 'body' }); }

/* ---------------- 纯逻辑分页测试 ---------------- */

function testBasicOrder() {
  const blocks = [body('g01-p1', 100), body('g01-p2', 120), body('g02-p1', 90)];
  const { pages } = paginate(blocks, [300, 300]);
  assert(pages.length === 2, '应分 2 页');
  const ids = pages.flatMap((p) => p.blocks.map((b) => b.id));
  assert(JSON.stringify(ids) === JSON.stringify(['g01-p1', 'g01-p2', 'g02-p1']), '页序必须保持输入顺序');
  assert(pages[0].availableHeight === 300 && pages[1].availableHeight === 300, '每页高度取输入值');
  record('P1 基础分页：顺序、页数、页高正确', true);
}

function testDifferentPageHeights() {
  // 第一页只能放 1 块（100），第二页很高可放剩余两块。
  const blocks = [body('a-p1', 100), body('a-p2', 120), body('b-p1', 90)];
  const heights = [100, 400, 400];
  const { pages } = paginate(blocks, heights);
  assert(pages[0].blocks.length === 1 && pages[0].blocks[0].id === 'a-p1', '第 1 页（矮页）只放 1 块');
  assert(pages[1].blocks.length === 2, '第 2 页（高页）放 2 块');
  const errs = assertInvariants(paginate(blocks, heights), blocks, heights);
  assert(errs.length === 0, errs.join('; '));
  record('P2 每页可用高度不同：逐页使用各自高度', true);
}

function testExactFit() {
  // 两块 100 + gap 12 = 212，恰好等于页高。
  const blocks = [body('a-p1', 100), body('a-p2', 100)];
  const heights = [100 + BLOCK_GAP + 100, 300];
  const { pages } = paginate(blocks, heights);
  assert(pages.length === 1, '恰好放下时不得换页');
  record('P3 边界：恰好占满不换页', true);
}

function testOnePixelOverflow() {
  const blocks = [body('a-p1', 100), body('a-p2', 100)];
  const heights = [100 + BLOCK_GAP + 100 - 1, 300]; // 差 1px
  const { pages } = paginate(blocks, heights);
  assert(pages.length === 2 && pages[0].blocks.length === 1, '差 1px 也必须换页');
  record('P4 边界：差 1px 即换页', true);
}

function testHeadingKeepsWithNextBody() {
  // 页 1 还能放下标题，但放不下“标题+正文”单元 => 两者一起换页。
  const blocks = [heading('g01-h', 40), body('g01-p1', 200), body('g02-p1', 50)];
  const heights = [60, 400];
  const { pages } = paginate(blocks, heights);
  const p0Ids = pages[0].blocks.map((b) => b.id);
  assert(p0Ids.length === 1 && p0Ids[0] === 'g02-p1', '第 1 页只容纳先排入的 g02-p1，标题单元整体换页');
  const hPage = pages.findIndex((p) => p.blocks.some((b) => b.id === 'g01-h'));
  const bPage = pages.findIndex((p) => p.blocks.some((b) => b.id === 'g01-p1'));
  assert(hPage === bPage, '标题与下一条正文必须同页');
  assert(hPage === 1, '单元整体换至第 2 页');
  const errs = assertInvariants(paginate(blocks, heights), blocks, heights);
  assert(errs.length === 0, errs.join('; '));
  record('P5 标题归属：标题至少与下一条正文同页（整体换页）', true);
}

function testHeadingAtGroupEnd() {
  // 最后一块是标题且无后续正文：不要求跟随块，独立分页即可。
  const blocks = [body('g01-p1', 50), heading('g02-h', 30)];
  const { pages } = paginate(blocks, [400]);
  assert(pages[0].blocks.length === 2, '末组标题无正文时独立成块');
  record('P6 边界：末尾标题无后续正文不报错', true);
}

function testOversizeBlockOverflow() {
  const blocks = [body('a-p1', 9999), body('a-p2', 50)];
  const { pages, overflow } = paginate(blocks, [200, 200]);
  assert(overflow.length === 1 && overflow[0].blockId === 'a-p1', '超高块登记溢出');
  assert(pages[0].blocks[0].id === 'a-p1' && pages[1].blocks[0].id === 'a-p2', '块不拆分，后续块继续分页');
  record('P7 边界：超高块不拆分并登记溢出', true);
}

function testPageHeightsExhausted() {
  // 三块都高于唯一一页的可用高度，第一块独占该页（登记溢出）后，第二块需要第二页 => 数组耗尽。
  const blocks = [body('a-p1', 100), body('a-p2', 100), body('a-p3', 100)];
  let threw = false;
  try { paginate(blocks, [50]); } catch (e) { threw = /pageHeights/.test(e.message); }
  assert(threw, '页高数组耗尽时抛出明确错误');
  record('P8 边界：页高数组耗尽抛出错误', true);
}

function testGapAccounted() {
  const blocks = [body('a-p1', 100), body('a-p2', 100), body('a-p3', 100)];
  // 页 1 容量 = 100 + 12 + 100 = 212，第三块需 112 > 剩余 0。
  const heights = [212, 400];
  const { pages } = paginate(blocks, heights);
  assert(pages[0].blocks.length === 2, '间距必须计入占位');
  record('P9 间距计入每页占位', true);
}

function testZeroHeightBlocks() {
  const blocks = [body('a-p1', 0), heading('g-h', 0), body('g-p1', 0), body('x-p1', 10)];
  const { pages } = paginate(blocks, [500]);
  assert(pages[0].blocks.length === 4, '零高度块保留且顺序不变');
  const errs = assertInvariants(paginate(blocks, [500]), blocks, [500]);
  assert(errs.length === 0, errs.join('; '));
  record('P10 边界：零高度块不丢失', true);
}

/* ---------------- 真实 DOM 测量与布局预算 ---------------- */

function freshHost() {
  const host = document.createElement('div');
  host.id = 'measure-host-test';
  document.body.appendChild(host);
  Object.assign(host.style, { position: 'fixed', left: '-10000px', top: '0', visibility: 'hidden', width: '720px' });
  return host;
}

function testRealDomHeights() {
  const groups = generateGroups();
  const blocks = flattenGroups(groups);
  const host = freshHost();
  const counter = new LayoutCounter('t-real');
  const m = new PatternMeasurer(host, counter);
  m.mount(blocks, WIDTHS[0].value);
  const heights = m.measure();
  assert(heights.size === blocks.length, '每个块都取得高度');
  let allPositive = true;
  heights.forEach((h) => { if (!(h > 0)) allPositive = false; });
  assert(allPositive, '真实排版高度必须为正数');
  assert(counter.count === 1, `一次批量测量应计 1 次布局，实际 ${counter.count}`);
  host.remove();
  record('D1 真实 DOM：32 组全部块取得正高度，单次测量 = 1 次布局', true,
    `块数=${heights.size}, 布局=${counter.count}`);
}

function testNaivePerBlockIs64Layouts() {
  // 反例对照：题面中的朴素实现——32 个段落逐条“写后即读”，
  // 每次读取都命中一次新的强制布局 => 32 段 × 2 种版宽 = 64 次浏览器布局。
  const rnd = (() => {
    let a = 777;
    return () => {
      a |= 0; a = (a + 0x6d2b79f5) | 0;
      let t = Math.imul(a ^ (a >>> 15), 1 | a);
      t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
      return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
    };
  })();
  const paragraphs = Array.from({ length: 32 }, (_, i) =>
    `朴素测量段落 ${i + 1}：`.repeat(1 + Math.floor(rnd() * 3)) + '每段写后立即读取高度。');

  const counter = new LayoutCounter('t-naive');
  const host = freshHost();

  WIDTHS.forEach((w) => {
    host.innerHTML = '';
    host.style.width = `${w.value}px`;
    counter.invalidate('naive-width-reset');
    paragraphs.forEach((text) => {
      const el = document.createElement('p');
      el.textContent = text;
      host.appendChild(el);
      counter.invalidate('naive-append');                 // 写：布局失效
      const h = el.getBoundingClientRect().height;       // 读：强制布局
      counter.read('naive-read');
      if (!(h >= 0)) throw new Error('朴素测量取得无效高度');
    });
  });

  assert(counter.count === 64, `题面反例应为 64 次（32 段 × 2 版宽），实际 ${counter.count}`);
  host.remove();
  record('D2 反例对照：朴素逐条测量 32 段 × 两种版宽 = 64 次布局', true, `布局=${counter.count}`);
}

function testTwoWidthsBudgetAndRepagination() {
  const groups = generateGroups();
  const pageHeights = generatePageHeights();
  assert(new Set(pageHeights).size === pageHeights.length, '合成页高必须两两不同');

  const host = freshHost();
  const counter = new LayoutCounter('t-budget');
  const m = new PatternMeasurer(host, counter);

  const runWidth = (widthIndex) => {
    const blocks = flattenGroups(groups);
    const width = WIDTHS[widthIndex].value;
    if (widthIndex === 0) m.mount(blocks, width); else m.setWidth(width);
    const heights = m.measure();
    m.applyHeights(blocks, heights);
    const result = paginate(blocks, pageHeights, BLOCK_GAP);
    return { blocks, result };
  };

  const wide = runWidth(0);
  const layoutsAfterWide = counter.count;
  const narrow = runWidth(1);
  const layoutsTotal = counter.count;

  assert(layoutsAfterWide === 1, `标准版宽测量应为 1 次布局，实际 ${layoutsAfterWide}`);
  assert(layoutsTotal === 2, `两种版宽合计应为 2 次布局，实际 ${layoutsTotal}`);
  assert(layoutsTotal <= 8, '两种版宽整个测量过程合计最多 8 次浏览器布局');

  // 不变量：两种版宽各自满足页序、标题归属、每页高度。
  [wide, narrow].forEach((r, wi) => {
    const errs = assertInvariants(r.result, r.blocks, pageHeights, BLOCK_GAP);
    assert(errs.length === 0, `版宽${wi} 不变量失败: ${errs.join('; ')}`);
  });

  // 缩窄版心：同一段落高度必须发生变化（480 比 720 窄，换行增多）。
  const wideMap = new Map(wide.blocks.map((b) => [b.id, b.height]));
  let changed = 0;
  narrow.blocks.forEach((b) => { if (!approx(b.height, wideMap.get(b.id), 0.01)) changed += 1; });
  assert(changed > 0, '缩窄后至少应有段落高度变化');

  // 重新分页：页数与组成允许变化，但块总数、顺序、标题归属保持正确。
  const wideIds = wide.result.pages.flatMap((p) => p.blocks.map((b) => b.id));
  const narrowIds = narrow.result.pages.flatMap((p) => p.blocks.map((b) => b.id));
  assert(JSON.stringify(wideIds) === JSON.stringify(narrowIds), '两种版宽块顺序完全一致');
  assert(wideIds.length === flattenGroups(groups).length, '无块丢失');

  // 标题归属逐组检查。
  const src = flattenGroups(groups);
  src.forEach((b, i) => {
    if (b.keepWithNext && i + 1 < src.length) {
      const hp = narrow.result.pages.findIndex((p) => p.blocks.some((x) => x.id === b.id));
      const bp = narrow.result.pages.findIndex((p) => p.blocks.some((x) => x.id === src[i + 1].id));
      assert(hp === bp && hp >= 0, `缩窄后标题 ${b.id} 仍须与正文同页`);
    }
  });

  // 每页高度：实际使用的页高必须等于输入数组对应下标。
  narrow.result.pages.forEach((p) => assert(p.availableHeight === pageHeights[p.index], '每页高度正确'));

  host.remove();
  record('D3 两种版宽：合计 2 次布局（≤8），缩窄重分页后页序/标题归属/每页高度全部正确', true,
    `宽版页=${wide.result.pages.length}, 窄版页=${narrow.result.pages.length}, 高度变化块=${changed}, 布局=${layoutsTotal}`);
}

function testSwitchOnlyTwoWidthsThreeTimes() {
  // 题面场景：32 组纸样，只在两种版宽间切换（初始 + 切窄 + 切回 = 两次版宽切换）。
  const groups = generateGroups();
  const pageHeights = generatePageHeights();
  const host = freshHost();
  const counter = new LayoutCounter('t-switch');
  const m = new PatternMeasurer(host, counter);
  const cache = new Map();

  const run = (wi) => {
    if (cache.has(wi)) return cache.get(wi);
    const blocks = flattenGroups(groups);
    if (cache.size === 0) m.mount(blocks, WIDTHS[wi].value); else m.setWidth(WIDTHS[wi].value);
    const heights = m.measure();
    m.applyHeights(blocks, heights);
    const out = { blocks, result: paginate(blocks, pageHeights, BLOCK_GAP) };
    cache.set(wi, out);
    return out;
  };

  run(0);                 // 初始标准版宽
  const narrow = run(1);  // 切换 1：缩窄
  const wideAgain = run(0); // 切换 2：切回（命中缓存，零布局）
  assert(counter.count <= 8, `整个测量过程合计最多 8 次，实际 ${counter.count}`);
  assert(counter.count === 2, `预期 2 次，实际 ${counter.count}`);
  const errs = assertInvariants(wideAgain.result, wideAgain.blocks, pageHeights, BLOCK_GAP)
    .concat(assertInvariants(narrow.result, narrow.blocks, pageHeights, BLOCK_GAP));
  assert(errs.length === 0, errs.join('; '));
  host.remove();
  record('D4 版宽只切换两次：测量布局合计 2 次，切回命中缓存零增量', true, `布局=${counter.count}`);
}

function testDeterminism() {
  const groups = generateGroups();
  const pageHeights = generatePageHeights();
  const blocksA = flattenGroups(groups).map((b, i) => ({ ...b, height: 30 + (i % 5) * 20 }));
  const blocksB = blocksA.map((b) => ({ ...b }));
  const a = paginate(blocksA, pageHeights, BLOCK_GAP);
  const b = paginate(blocksB, pageHeights, BLOCK_GAP);
  const ja = JSON.stringify(a.pages.map((p) => p.blocks.map((x) => x.id)));
  const jb = JSON.stringify(b.pages.map((p) => p.blocks.map((x) => x.id)));
  assert(ja === jb, '相同输入分页结果必须确定');
  record('D5 确定性：相同输入重复分页结果一致', true);
}

function testCounterSemantics() {
  const c = new LayoutCounter('sem');
  c.invalidate(); c.invalidate(); // 多次写只置脏一次
  c.read(); c.read();             // 首次读计 1，第二次命中缓存
  assert(c.count === 1, '批量写后多次读只计 1 次布局');
  c.read();
  assert(c.count === 1, '无失效时读取不计数');
  c.invalidate();
  assert(c.count === 1, '写入本身不计数');
  c.read();
  assert(c.count === 2, '再次失效后读取计第 2 次');
  record('D6 计数仪语义：写置脏、读触发、缓存命中不重复计数', true);
}

function testGroupCountAndPageHeightUniqueness() {
  const groups = generateGroups();
  const heights = generatePageHeights();
  assert(groups.length === GROUP_COUNT && GROUP_COUNT === 32, '合成输入为 32 组');
  assert(new Set(heights).size === heights.length, '每页可用高度两两不同');
  assert(heights.every((h) => h >= 260 && h <= 740), '页高处于声明区间');
  record('D7 合成输入：32 组、页高两两不同', true, `组=${groups.length}, 页高种类=${new Set(heights).size}`);
}

/* ---------------- 执行 ---------------- */

const tests = [
  testBasicOrder, testDifferentPageHeights, testExactFit, testOnePixelOverflow,
  testHeadingKeepsWithNextBody, testHeadingAtGroupEnd, testOversizeBlockOverflow,
  testPageHeightsExhausted, testGapAccounted, testZeroHeightBlocks,
  testRealDomHeights, testNaivePerBlockIs64Layouts, testTwoWidthsBudgetAndRepagination,
  testSwitchOnlyTwoWidthsThreeTimes, testDeterminism, testCounterSemantics,
  testGroupCountAndPageHeightUniqueness,
];

async function run() {
  for (const t of tests) {
    try {
      await t();
    } catch (e) {
      record(t.name, false, e.message);
    }
  }
  const pre = document.getElementById('test-results');
  pre.textContent = results.map((r) =>
    `${r.ok ? 'PASS' : 'FAIL'}  ${r.name}${r.detail ? `  [${r.detail}]` : ''}${r.ok ? '' : `\n        └─ ${r.detail}`}`
  ).join('\n');

  const status = document.getElementById('test-status');
  status.textContent = `${passCount} 通过 / ${failCount} 失败 / 共 ${results.length} 项`;
  status.className = failCount === 0 ? 'pass' : 'fail';
  window.__testDone = true;
  window.__testSummary = { passCount, failCount, total: results.length, results };
}

run();
