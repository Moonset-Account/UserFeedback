import { Document } from '../src/document.js';
import { batchLocate, naiveBatchLocate } from '../src/locate.js';
import {
  SEGMENTS,
  ANNOTATIONS_32,
  EXTRA_13,
  INSERT_POSITIONS,
  withEmptyNodes,
} from '../src/fixture.js';

/* ---------- 微型测试框架 ---------- */

const tests = [];
function test(name, fn) {
  tests.push({ name, fn });
}
function assert(cond, msg) {
  if (!cond) throw new Error(msg);
}
function assertEqual(actual, expected, msg) {
  if (actual !== expected) {
    throw new Error(`${msg}：期望 ${JSON.stringify(expected)}，实际 ${JSON.stringify(actual)}`);
  }
}

export function runTests() {
  const results = [];
  for (const t of tests) {
    try {
      t.fn();
      results.push({ name: t.name, pass: true });
    } catch (e) {
      results.push({ name: t.name, pass: false, error: e.message });
    }
  }
  return results;
}

/* ---------- 独立参考实现（与被测代码不同算法，用于交叉核对） ---------- */

/** 逐字符扫描找第 occurrence 次出现（与 locate.js 的 indexOf 实现相互独立） */
function refNth(text, term, occurrence) {
  let count = 0;
  for (let i = 0; i + term.length <= text.length; i++) {
    if (text.startsWith(term, i)) {
      count++;
      if (count === occurrence) return i;
    }
  }
  return -1;
}

/** 把 (节点, 节点内偏移) 换算回全局偏移（用测试侧自己的节点数组） */
function globalOf(segments, pos) {
  let g = 0;
  for (let i = 0; i < pos.node; i++) g += segments[i].length;
  return g + pos.offset;
}

/**
 * 对一批定位结果做完整核对：
 * 1. 每条批注都命中；
 * 2. 选区复制出的原文 === 检索词；
 * 3. 两端节点位置换算回全局偏移后与独立参考实现一致；
 * 4. 端点落在非空节点，且满足 起点 [s, s+len) / 终点 (s, s+len] 的唯一性约定；
 * 5. 节点访问数 <= 3 × 节点总数。
 */
function verifyAll(segments, annotations, results, visits, label) {
  const text = segments.join('');
  assertEqual(results.length, annotations.length, `${label} 结果数量`);
  for (let i = 0; i < annotations.length; i++) {
    const a = annotations[i];
    const r = results[i];
    const tag = `${label} 批注#${i + 1}「${a.term}」第${a.occurrence}次`;
    const g = refNth(text, a.term, a.occurrence);
    assert(g !== -1, `${tag} 参考实现未命中（测试数据有误）`);
    assert(r.found, `${tag} 未命中`);
    assertEqual(r.text, a.term, `${tag} 选区复制文本`);
    const s = r.start;
    const e = r.end;
    assert(segments[s.node].length > 0, `${tag} 起点不应落在空节点`);
    assert(segments[e.node].length > 0, `${tag} 终点不应落在空节点`);
    assert(
      s.offset >= 0 && s.offset < segments[s.node].length,
      `${tag} 起点偏移 ${s.offset} 应满足 [0, ${segments[s.node].length})`
    );
    assert(
      e.offset > 0 && e.offset <= segments[e.node].length,
      `${tag} 终点偏移 ${e.offset} 应满足 (0, ${segments[e.node].length}]`
    );
    assertEqual(globalOf(segments, s), g, `${tag} 起点全局偏移`);
    assertEqual(globalOf(segments, e), g + a.term.length, `${tag} 终点全局偏移`);
  }
  const budget = 3 * segments.length;
  assert(
    visits <= budget,
    `${label} 节点访问 ${visits} 次，超出预算 ${budget}（3 × ${segments.length}）`
  );
}

const ALL_45 = ANNOTATIONS_32.concat(EXTRA_13);

/* ---------- 正常条件 ---------- */

test('32条批注全部命中，选区文本与两端节点位置正确，访问数在预算内', () => {
  const doc = new Document(SEGMENTS);
  const results = batchLocate(doc, ANNOTATIONS_32);
  verifyAll(SEGMENTS, ANNOTATIONS_32, results, doc.visits, '基础32条');
});

test('高效实现只遍历节点一次（访问数 == 节点总数）', () => {
  const doc = new Document(SEGMENTS);
  batchLocate(doc, ANNOTATIONS_32);
  assertEqual(doc.visits, SEGMENTS.length, '节点访问数应恰好等于节点总数');
});

test('朴素实现访问数超出预算（对照，证明访问计数真实有效）', () => {
  const doc = new Document(SEGMENTS);
  naiveBatchLocate(doc, ANNOTATIONS_32);
  const budget = 3 * SEGMENTS.length;
  assert(
    doc.visits > budget,
    `朴素实现访问 ${doc.visits} 次应超出预算 ${budget}，否则计数器不可信`
  );
  assertEqual(doc.visits, ANNOTATIONS_32.length * SEGMENTS.length, '朴素实现访问数');
});

test('跨两个节点的检索词端点落在正确的两个节点上', () => {
  const doc = new Document(SEGMENTS);
  const results = batchLocate(doc, ANNOTATIONS_32);
  const byTerm = (t) => results.find((r) => r.annotation.term === t);
  const beta = byTerm('beta');
  assertEqual(beta.start.node, 0, 'beta 起点节点');
  assertEqual(beta.end.node, 1, 'beta 终点节点');
  const delta = byTerm('delta');
  assertEqual(delta.start.node, 2, 'delta 起点节点');
  assertEqual(delta.end.node, 3, 'delta 终点节点');
  const iota = byTerm('iota');
  assertEqual(iota.start.node, 6, 'iota 起点节点');
  assertEqual(iota.end.node, 7, 'iota 终点节点');
});

test('跨三个节点的检索词 alpha delta 端点正确', () => {
  const doc = new Document(SEGMENTS);
  const [r] = batchLocate(doc, [{ term: 'alpha delta', occurrence: 1 }]);
  assert(r.found, '应命中');
  assertEqual(r.start.node, 1, '起点节点');
  assertEqual(r.end.node, 3, '终点节点');
  assertEqual(r.text, 'alpha delta', '复制文本');
});

test('位于文档起点与文档末尾的选区边界正确', () => {
  const doc = new Document(SEGMENTS);
  const results = batchLocate(doc, [
    { term: 'alpha', occurrence: 1 }, // 从全局偏移 0 开始
    { term: 'alpha', occurrence: 8 }, // 结束于全文末尾
  ]);
  const text = SEGMENTS.join('');
  assertEqual(results[0].globalStart, 0, '第一次 alpha 全局起点');
  assertEqual(results[0].start.node, 0, '起点节点');
  assertEqual(results[0].start.offset, 0, '起点偏移');
  assertEqual(results[1].globalEnd, text.length, '第八次 alpha 全局终点应为全文末尾');
  assertEqual(results[1].end.node, SEGMENTS.length - 1, '终点应在最后一个节点');
  assertEqual(results[1].end.offset, SEGMENTS[SEGMENTS.length - 1].length, '终点应在节点末尾');
});

test('重复词 alpha 的第 1~8 次出现位置严格递增且与参考一致', () => {
  const doc = new Document(SEGMENTS);
  const annotations = Array.from({ length: 8 }, (_, i) => ({ term: 'alpha', occurrence: i + 1 }));
  const results = batchLocate(doc, annotations);
  const text = SEGMENTS.join('');
  let prev = -1;
  for (let i = 0; i < 8; i++) {
    const g = refNth(text, 'alpha', i + 1);
    assert(results[i].globalStart > prev, `第${i + 1}次出现应晚于前一次`);
    assertEqual(results[i].globalStart, g, `第${i + 1}次出现全局偏移`);
    prev = results[i].globalStart;
  }
});

/* ---------- 边界条件：插入空节点 ---------- */

test('插入空节点后32条批注结果不变，访问数仍在预算内', () => {
  const segs = withEmptyNodes();
  assertEqual(segs.length, SEGMENTS.length + INSERT_POSITIONS.length, '空节点数量');
  assert(segs[0] === '' && segs[segs.length - 1] === '' && segs[segs.length - 2] === '',
    '首尾应存在空节点（含结尾两个相邻空节点）');
  const doc = new Document(segs);
  const results = batchLocate(doc, ANNOTATIONS_32);
  verifyAll(segs, ANNOTATIONS_32, results, doc.visits, '空节点32条');
});

test('Document.insertNode 插入空节点与纯函数构造结果一致', () => {
  const doc = new Document(SEGMENTS);
  let inserted = 0;
  for (const pos of INSERT_POSITIONS) {
    doc.insertNode(pos + inserted, '');
    inserted++;
  }
  const segs = withEmptyNodes();
  assertEqual(doc.nodeCount, segs.length, '节点总数');
  const r1 = batchLocate(doc, ANNOTATIONS_32);
  const doc2 = new Document(segs);
  const r2 = batchLocate(doc2, ANNOTATIONS_32);
  for (let i = 0; i < r1.length; i++) {
    assertEqual(JSON.stringify(r1[i].start), JSON.stringify(r2[i].start), `批注#${i + 1} 起点`);
    assertEqual(JSON.stringify(r1[i].end), JSON.stringify(r2[i].end), `批注#${i + 1} 终点`);
  }
});

test('选区端点永远不落在空节点上', () => {
  const segs = withEmptyNodes();
  const doc = new Document(segs);
  const results = batchLocate(doc, ALL_45);
  for (const r of results) {
    assert(r.found, '应命中');
    assert(segs[r.start.node] !== '', '起点落在空节点');
    assert(segs[r.end.node] !== '', '终点落在空节点');
  }
});

/* ---------- 扩展为 45 条 ---------- */

test('45条批注全部命中且位置正确，访问数在预算内', () => {
  const doc = new Document(SEGMENTS);
  const results = batchLocate(doc, ALL_45);
  assertEqual(ALL_45.length, 45, '批注总数应为45');
  verifyAll(SEGMENTS, ALL_45, results, doc.visits, '基础45条');
});

test('插入空节点后45条批注同样核对通过', () => {
  const segs = withEmptyNodes();
  const doc = new Document(segs);
  const results = batchLocate(doc, ALL_45);
  verifyAll(segs, ALL_45, results, doc.visits, '空节点45条');
});

/* ---------- 边界条件：异常与退化输入 ---------- */

test('出现次数超出实际次数时报告未命中且不崩溃', () => {
  const doc = new Document(SEGMENTS);
  const [r] = batchLocate(doc, [{ term: 'alpha', occurrence: 9 }]); // 全文只有 8 次
  assert(!r.found, '应未命中');
  assertEqual(r.reason, 'not-found', '未命中原因');
});

test('不存在的检索词报告未命中', () => {
  const doc = new Document(SEGMENTS);
  const [r] = batchLocate(doc, [{ term: 'nonexistent', occurrence: 1 }]);
  assert(!r.found, '应未命中');
  assertEqual(r.reason, 'not-found', '未命中原因');
});

test('空检索词与非法出现次数被视为非法输入', () => {
  const doc = new Document(SEGMENTS);
  const [r1, r2, r3] = batchLocate(doc, [
    { term: '', occurrence: 1 },
    { term: 'alpha', occurrence: 0 },
    { term: 'alpha', occurrence: 1.5 },
  ]);
  assert(!r1.found && r1.reason === 'invalid-term', '空检索词');
  assert(!r2.found && r2.reason === 'invalid-occurrence', '出现次数 0');
  assert(!r3.found && r3.reason === 'invalid-occurrence', '出现次数非整数');
});

test('单节点文档：起点终点都在同一节点内', () => {
  const doc = new Document(['hello world hello']);
  const [r] = batchLocate(doc, [{ term: 'hello', occurrence: 2 }]);
  assert(r.found, '应命中');
  assertEqual(r.start.node, 0, '起点节点');
  assertEqual(r.start.offset, 12, '起点偏移');
  assertEqual(r.end.node, 0, '终点节点');
  assertEqual(r.end.offset, 17, '终点偏移');
  assert(doc.visits <= 3, '访问数应在预算内');
});

test('全空节点文档：任何检索词都未命中，访问数在预算内', () => {
  const doc = new Document(['', '', '']);
  const [r] = batchLocate(doc, [{ term: 'a', occurrence: 1 }]);
  assert(!r.found, '应未命中');
  assert(doc.visits <= 3 * 3, '访问数应在预算内');
});

test('重叠出现与节点边界对齐：aaaa 中 aa 的第 2、3 次', () => {
  const doc = new Document(['aa', 'aa']);
  const results = batchLocate(doc, [
    { term: 'aa', occurrence: 2 }, // 全局偏移 1，跨节点 0-1
    { term: 'aa', occurrence: 3 }, // 全局偏移 2，起点恰好在节点 1 边界
  ]);
  const cross = results[0];
  assertEqual(cross.globalStart, 1, '第二次出现全局偏移');
  assertEqual(cross.start.node, 0, '起点节点');
  assertEqual(cross.start.offset, 1, '起点偏移');
  assertEqual(cross.end.node, 1, '终点节点');
  assertEqual(cross.end.offset, 1, '终点偏移');
  const aligned = results[1];
  assertEqual(aligned.globalStart, 2, '第三次出现全局偏移');
  assertEqual(aligned.start.node, 1, '起点应落在节点 1 起点而非节点 0 末尾');
  assertEqual(aligned.start.offset, 0, '起点偏移');
  assertEqual(aligned.end.node, 1, '终点节点');
  assertEqual(aligned.end.offset, 2, '终点偏移');
});
