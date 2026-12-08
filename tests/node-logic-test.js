/**
 * node-logic-test.js —— Node 环境下的纯逻辑分页测试（不依赖 DOM）。
 * 运行：node tests/node-logic-test.js
 * 浏览器专属的真实排版/布局预算测试见 tests/test.js。
 */
import { paginate, assertInvariants, BLOCK_GAP } from '../js/paginator.js';
import { generateGroups, flattenGroups, generatePageHeights, GROUP_COUNT } from '../js/data.js';
import { LayoutCounter } from '../js/layout-counter.js';

let pass = 0;
let fail = 0;
function check(name, fn) {
  try {
    fn();
    pass += 1;
    console.log(`PASS  ${name}`);
  } catch (e) {
    fail += 1;
    console.log(`FAIL  ${name}\n      └─ ${e.message}`);
  }
}
function assert(cond, msg) { if (!cond) throw new Error(msg); }

const body = (id, height) => ({ id, groupId: id.split('-')[0], type: 'body', text: id, height, keepWithNext: false });
const heading = (id, height) => ({ id, groupId: id.split('-')[0], type: 'heading', text: id, height, keepWithNext: true });

check('N1 基础顺序/页数/页高', () => {
  const blocks = [body('g01-p1', 100), body('g01-p2', 120), body('g02-p1', 90)];
  const { pages } = paginate(blocks, [300, 300]);
  assert(pages.length === 2, '应分 2 页');
  const ids = pages.flatMap((p) => p.blocks.map((b) => b.id));
  assert(JSON.stringify(ids) === JSON.stringify(['g01-p1', 'g01-p2', 'g02-p1']), '顺序保持');
});

check('N2 每页高度不同', () => {
  const blocks = [body('a-p1', 100), body('a-p2', 120), body('b-p1', 90)];
  const heights = [100, 400, 400];
  const { pages } = paginate(blocks, heights);
  assert(pages[0].blocks.length === 1, '矮页 1 块');
  assert(pages[1].blocks.length === 2, '高页 2 块');
  assert(assertInvariants(paginate(blocks, heights), blocks, heights).length === 0, '不变量');
});

check('N3 恰好占满不换页', () => {
  const blocks = [body('a-p1', 100), body('a-p2', 100)];
  const { pages } = paginate(blocks, [212, 300]);
  assert(pages.length === 1, '212 = 100+12+100');
});

check('N4 差 1px 也换页', () => {
  const blocks = [body('a-p1', 100), body('a-p2', 100)];
  const { pages } = paginate(blocks, [211, 300]);
  assert(pages.length === 2 && pages[0].blocks.length === 1, '必须换页');
});

check('N5 标题与下一条正文整体同页', () => {
  const blocks = [heading('g01-h', 40), body('g01-p1', 200), body('g02-p1', 50)];
  const heights = [60, 400];
  const { pages } = paginate(blocks, heights);
  const hPage = pages.findIndex((p) => p.blocks.some((b) => b.id === 'g01-h'));
  const bPage = pages.findIndex((p) => p.blocks.some((b) => b.id === 'g01-p1'));
  assert(hPage === bPage && hPage === 1, '单元整体换至第 2 页');
  assert(pages[0].blocks[0].id === 'g02-p1', '第 1 页只有先排入的块');
  assert(assertInvariants(paginate(blocks, heights), blocks, heights).length === 0, '不变量');
});

check('N6 末尾标题无正文', () => {
  const blocks = [body('g01-p1', 50), heading('g02-h', 30)];
  const { pages } = paginate(blocks, [400]);
  assert(pages[0].blocks.length === 2, '独立成块');
});

check('N7 超高块不拆分并登记溢出', () => {
  const blocks = [body('a-p1', 9999), body('a-p2', 50)];
  const { pages, overflow } = paginate(blocks, [200, 200]);
  assert(overflow.length === 1 && overflow[0].blockId === 'a-p1', '溢出登记');
  assert(pages[0].blocks[0].id === 'a-p1' && pages[1].blocks[0].id === 'a-p2', '不拆分');
});

check('N8 页高数组耗尽抛错', () => {
  let threw = false;
  try { paginate([body('a', 100), body('b', 100), body('c', 100)], [50]); }
  catch (e) { threw = /pageHeights/.test(e.message); }
  assert(threw, '应抛 RangeError');
});

check('N9 间距计入占位', () => {
  const blocks = [body('a-p1', 100), body('a-p2', 100), body('a-p3', 100)];
  const { pages } = paginate(blocks, [212, 400]);
  assert(pages[0].blocks.length === 2, '第三块放不下');
});

check('N10 零高度块不丢失', () => {
  const blocks = [body('a-p1', 0), heading('g-h', 0), body('g-p1', 0), body('x-p1', 10)];
  const { pages } = paginate(blocks, [500]);
  assert(pages[0].blocks.length === 4, '全部保留');
  assert(assertInvariants(paginate(blocks, [500]), blocks, [500]).length === 0, '不变量');
});

check('N11 合成 32 组 + 80 个互异页高，确定性分页', () => {
  const groups = generateGroups();
  const pageHeights = generatePageHeights();
  assert(groups.length === GROUP_COUNT && GROUP_COUNT === 32, '32 组');
  assert(new Set(pageHeights).size === pageHeights.length, '页高互异');
  const blocks = flattenGroups(groups).map((b, i) => ({ ...b, height: 24 + (i % 7) * 18 }));
  const r1 = paginate(blocks, pageHeights, BLOCK_GAP);
  const r2 = paginate(blocks.map((b) => ({ ...b })), pageHeights, BLOCK_GAP);
  const j1 = JSON.stringify(r1.pages.map((p) => p.blocks.map((x) => x.id)));
  const j2 = JSON.stringify(r2.pages.map((p) => p.blocks.map((x) => x.id)));
  assert(j1 === j2, '结果确定');
  assert(assertInvariants(r1, blocks, pageHeights, BLOCK_GAP).length === 0, '不变量');
  // 每个标题都有下一条正文（合成数据保证），且全部同页。
  blocks.forEach((b, i) => {
    if (b.keepWithNext) {
      const hp = r1.pages.findIndex((p) => p.blocks.some((x) => x.id === b.id));
      const bp = r1.pages.findIndex((p) => p.blocks.some((x) => x.id === blocks[i + 1].id));
      assert(hp === bp, `标题 ${b.id} 同页`);
    }
  });
});

check('N12 紧凑性：无多余空白页（换页均因放不下）', () => {
  const groups = generateGroups();
  const pageHeights = generatePageHeights();
  const blocks = flattenGroups(groups).map((b, i) => ({ ...b, height: 30 + (i % 5) * 25 }));
  const result = paginate(blocks, pageHeights, BLOCK_GAP);
  assert(assertInvariants(result, blocks, pageHeights, BLOCK_GAP).length === 0, '紧凑性由不变量保证');
});

check('N13 LayoutCounter 计数语义', () => {
  const c = new LayoutCounter('x');
  c.invalidate(); c.invalidate();
  c.read(); c.read();
  assert(c.count === 1, '批量写+多次读=1');
  c.read();
  assert(c.count === 1, '无失效不计数');
  c.invalidate(); c.read();
  assert(c.count === 2, '再失效再读=2');
});

console.log('-'.repeat(60));
console.log(`${pass} 通过 / ${fail} 失败 / 共 ${pass + fail} 项`);
process.exit(fail === 0 ? 0 : 1);
