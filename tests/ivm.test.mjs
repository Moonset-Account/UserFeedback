import { test } from 'node:test';
import assert from 'node:assert/strict';
import { TriangleView, fullJoin, normalizeOps } from '../src/ivm.mjs';

// ---------- 工具 ----------

// 把 fullJoin 的 Map<groupKey, count> 转成可比较的对象 {[l1,l2,l3]: count}
function joinObj(edges) {
  const out = {};
  for (const [gk, count] of fullJoin(edges)) out[gk] = count;
  return out;
}

function viewObj(view) {
  const out = {};
  for (const { group, count } of view.counts()) out[JSON.stringify(group)] = count;
  return out;
}

// 断言增量视图与全量连接一致
function assertMatchesFullJoin(view) {
  assert.deepEqual(viewObj(view), joinObj(view.edges()));
}

// 断言某事务报告的每组 (delta, total) 与前后两次全量重算的差一致
function assertCommitMatches(view, beforeEdges, result) {
  const before = joinObj(beforeEdges);
  const after = joinObj(view.edges());
  const reported = new Map();
  for (const { group, delta, total } of result.changes) {
    const gk = JSON.stringify(group);
    assert.equal(reported.has(gk), false, `duplicate group in changes: ${gk}`);
    reported.set(gk, { delta, total });
    // 报告的新总数必须等于全量重算后的总数
    assert.equal(total, after[gk] ?? 0, `total mismatch for ${gk}`);
    // 报告的净变化必须等于全量重算前后的差
    assert.equal(delta, (after[gk] ?? 0) - (before[gk] ?? 0), `delta mismatch for ${gk}`);
  }
  // 全量差里出现的每个非零组都必须被报告
  const groups = new Set([...Object.keys(before), ...Object.keys(after)]);
  for (const gk of groups) {
    const diff = (after[gk] ?? 0) - (before[gk] ?? 0);
    if (diff !== 0) assert.equal(reported.has(gk), true, `missing change for ${gk}`);
  }
}

// 可复现的伪随机数（mulberry32）
function rng(seed) {
  let a = seed >>> 0;
  return () => {
    a |= 0; a = (a + 0x6d2b79f5) | 0;
    let t = Math.imul(a ^ (a >>> 15), 1 | a);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

// ---------- 正常场景 ----------

test('基本三角形插入与全量连接一致，第一条边位置有意义', () => {
  const v = new TriangleView();
  const r = v.commit('t1', [
    { op: 'insert', src: 'a', dst: 'b', label: 'x', count: 1 },
    { op: 'insert', src: 'b', dst: 'c', label: 'y', count: 1 },
    { op: 'insert', src: 'c', dst: 'a', label: 'z', count: 1 },
  ]);
  assert.equal(r.ok, true);
  // 闭合游走可以从三个顶点各自出发，第一条边位置不同 => 三个有序组各计 1
  assert.equal(v.countOf(['x', 'y', 'z']), 1);
  assert.equal(v.countOf(['y', 'z', 'x']), 1);
  assert.equal(v.countOf(['z', 'x', 'y']), 1);
  // 非轮换的排列不是该图的游走
  assert.equal(v.countOf(['x', 'z', 'y']), 0);
  assert.equal(r.changes.length, 3);
  assertMatchesFullJoin(v);
});

test('边可重复：袋语义下重数按乘积计数', () => {
  const v = new TriangleView();
  v.commit(1, [
    { op: 'insert', src: 'a', dst: 'b', label: 'x', count: 2 },
    { op: 'insert', src: 'b', dst: 'c', label: 'y', count: 3 },
    { op: 'insert', src: 'c', dst: 'a', label: 'z', count: 1 },
  ]);
  // 2 * 3 * 1 = 6
  assert.equal(v.countOf(['x', 'y', 'z']), 6);
  assertMatchesFullJoin(v);
});

test('同批两条边一增一减，与全量连接对照', () => {
  const v = new TriangleView();
  v.commit('init', [
    { op: 'insert', src: 'a', dst: 'b', label: 'x', count: 1 },
    { op: 'insert', src: 'b', dst: 'c', label: 'y', count: 1 },
    { op: 'insert', src: 'c', dst: 'a', label: 'z', count: 1 },
  ]);
  const before = v.edges();
  // 同一批：删掉 c->a(z)，插入 c->a(w)。一增一减落在同一条边的不同标签上。
  const r = v.commit('swap', [
    { op: 'delete', src: 'c', dst: 'a', label: 'z', count: 1 },
    { op: 'insert', src: 'c', dst: 'a', label: 'w', count: 1 },
  ]);
  assert.equal(r.ok, true);
  assert.equal(v.countOf(['x', 'y', 'z']), 0);
  assert.equal(v.countOf(['x', 'y', 'w']), 1);
  assertCommitMatches(v, before, r);
  assertMatchesFullJoin(v);

  // 同批一增一减落在不同边上：删 b->c(y)，增 d->a(y)，同时 b->d 已存在时形成新三角形
  const v2 = new TriangleView();
  v2.commit('init', [
    { op: 'insert', src: 'a', dst: 'b', label: 'x', count: 1 },
    { op: 'insert', src: 'b', dst: 'c', label: 'y', count: 1 },
    { op: 'insert', src: 'c', dst: 'a', label: 'z', count: 1 },
    { op: 'insert', src: 'b', dst: 'd', label: 'p', count: 1 },
  ]);
  const before2 = v2.edges();
  const r2 = v2.commit('move', [
    { op: 'delete', src: 'b', dst: 'c', label: 'y', count: 1 },
    { op: 'insert', src: 'd', dst: 'a', label: 'q', count: 1 },
  ]);
  assert.equal(r2.ok, true);
  assert.equal(v2.countOf(['x', 'y', 'z']), 0);
  assert.equal(v2.countOf(['x', 'p', 'q']), 1);
  assertCommitMatches(v2, before2, r2);
  assertMatchesFullJoin(v2);
});

test('自环重数从一变二：1 -> 8，与全量连接对照', () => {
  const v = new TriangleView();
  const r1 = v.commit('t1', [{ op: 'insert', src: 's', dst: 's', label: 'L', count: 1 }]);
  // 一个自环：唯一游走把同一条边用在全部三个位置
  assert.equal(v.countOf(['L', 'L', 'L']), 1);
  assert.deepEqual(r1.changes, [{ group: ['L', 'L', 'L'], delta: 1, total: 1 }]);

  const before = v.edges();
  const r2 = v.commit('t2', [{ op: 'insert', src: 's', dst: 's', label: 'L', count: 1 }]);
  // 重数 1 -> 2：袋语义下 2^3 = 8，净变化 +7
  assert.equal(v.countOf(['L', 'L', 'L']), 8);
  assert.deepEqual(r2.changes, [{ group: ['L', 'L', 'L'], delta: 7, total: 8 }]);
  assertCommitMatches(v, before, r2);
  assertMatchesFullJoin(v);

  // 血缘：+7 全部来自 (loop, loop, loop) 这一个原始边组合
  const ex = v.explain('t2', ['L', 'L', 'L']);
  assert.deepEqual(ex, [
    { edges: [['s', 's', 'L'], ['s', 's', 'L'], ['s', 's', 'L']], contribution: 7 },
  ]);
});

test('自环与普通边混合：一次匹配里自环被多次使用', () => {
  const v = new TriangleView();
  // s 上有自环 L，另有 s->t (a)、t->s (b)
  v.commit(1, [
    { op: 'insert', src: 's', dst: 's', label: 'L', count: 1 },
    { op: 'insert', src: 's', dst: 't', label: 'a', count: 1 },
    { op: 'insert', src: 't', dst: 's', label: 'b', count: 1 },
  ]);
  // 游走 s -L-> s -a-> t -b-> s 及其轮换
  assert.equal(v.countOf(['L', 'a', 'b']), 1);
  assert.equal(v.countOf(['a', 'b', 'L']), 1);
  assert.equal(v.countOf(['b', 'L', 'a']), 1);
  // 纯自环游走
  assert.equal(v.countOf(['L', 'L', 'L']), 1);
  assertMatchesFullJoin(v);
});

test('换标签（relabel）等价于同批删旧增新', () => {
  const v = new TriangleView();
  v.commit('init', [
    { op: 'insert', src: 'a', dst: 'b', label: 'x', count: 1 },
    { op: 'insert', src: 'b', dst: 'c', label: 'y', count: 1 },
    { op: 'insert', src: 'c', dst: 'a', label: 'z', count: 1 },
  ]);
  const before = v.edges();
  const r = v.commit('relabel-txn', [
    { op: 'relabel', src: 'b', dst: 'c', from: 'y', to: 'w', count: 1 },
  ]);
  assert.equal(r.ok, true);
  assert.equal(v.edgeMultiplicity('b', 'c', 'y'), 0);
  assert.equal(v.edgeMultiplicity('b', 'c', 'w'), 1);
  assert.equal(v.countOf(['x', 'y', 'z']), 0);
  assert.equal(v.countOf(['x', 'w', 'z']), 1);
  assertCommitMatches(v, before, r);
  assertMatchesFullJoin(v);
});

test('同批对同一条边先删后增（交错），最终重数非负即可提交', () => {
  const v = new TriangleView();
  v.commit('init', [
    { op: 'insert', src: 'a', dst: 'b', label: 'x', count: 1 },
    { op: 'insert', src: 'b', dst: 'c', label: 'y', count: 1 },
    { op: 'insert', src: 'c', dst: 'a', label: 'z', count: 1 },
  ]);
  const before = v.edges();
  // 同批内对同一条边交错：删 1 又增 2，净效果 +1
  const r = v.commit('interleave', [
    { op: 'delete', src: 'a', dst: 'b', label: 'x', count: 1 },
    { op: 'insert', src: 'a', dst: 'b', label: 'x', count: 2 },
  ]);
  assert.equal(r.ok, true);
  assert.equal(v.edgeMultiplicity('a', 'b', 'x'), 2);
  assert.equal(v.countOf(['x', 'y', 'z']), 2);
  assertCommitMatches(v, before, r);
  assertMatchesFullJoin(v);
});

test('同批先删后增一条尚不存在的边：最终重数为 0，允许提交', () => {
  const v = new TriangleView();
  v.commit('init', [
    { op: 'insert', src: 'a', dst: 'b', label: 'x', count: 1 },
    { op: 'insert', src: 'b', dst: 'c', label: 'y', count: 1 },
    { op: 'insert', src: 'c', dst: 'a', label: 'z', count: 1 },
  ]);
  const before = v.edges();
  // c->a(w) 当前不存在：批内先删 1 再增 1，最终重数 0，不应回滚
  const r = v.commit('touch', [
    { op: 'delete', src: 'c', dst: 'a', label: 'w', count: 1 },
    { op: 'insert', src: 'c', dst: 'a', label: 'w', count: 1 },
  ]);
  assert.equal(r.ok, true);
  assert.equal(v.edgeMultiplicity('c', 'a', 'w'), 0);
  assert.deepEqual(r.changes, []);
  assertCommitMatches(v, before, r);
  assertMatchesFullJoin(v);
});

// ---------- 回滚 ----------

test('删除导致最终重数为负 => 整批回滚，状态不变', () => {
  const v = new TriangleView();
  v.commit('init', [
    { op: 'insert', src: 'a', dst: 'b', label: 'x', count: 1 },
    { op: 'insert', src: 'b', dst: 'c', label: 'y', count: 1 },
    { op: 'insert', src: 'c', dst: 'a', label: 'z', count: 1 },
  ]);
  const edgesBefore = v.edges();
  const countsBefore = v.counts();

  // 批内先有一个合法插入，再有一个越界删除：整批都必须回滚
  const r = v.commit('bad', [
    { op: 'insert', src: 'a', dst: 'c', label: 'q', count: 5 },
    { op: 'delete', src: 'a', dst: 'b', label: 'x', count: 2 },
  ]);
  assert.equal(r.ok, false);
  assert.equal(r.rolledBack, true);
  assert.equal(r.reason, 'negative-multiplicity');
  assert.deepEqual(r.edge, { src: 'a', dst: 'b', label: 'x' });
  assert.equal(r.multiplicity, -1);

  assert.deepEqual(v.edges(), edgesBefore);
  assert.deepEqual(v.counts(), countsBefore);

  // relabel 的删除半边同样触发回滚
  const r2 = v.commit('bad2', [
    { op: 'relabel', src: 'c', dst: 'a', from: 'nonexistent', to: 'w', count: 1 },
  ]);
  assert.equal(r2.ok, false);
  assert.deepEqual(v.edges(), edgesBefore);
  assert.deepEqual(v.counts(), countsBefore);

  // 回滚的事务不占用编号，可复用
  const r3 = v.commit('bad', [{ op: 'insert', src: 'a', dst: 'c', label: 'q', count: 5 }]);
  assert.equal(r3.ok, true);
  assertMatchesFullJoin(v);
});

test('删除不存在的边 => 回滚', () => {
  const v = new TriangleView();
  const r = v.commit(1, [{ op: 'delete', src: 'a', dst: 'b', label: 'x', count: 1 }]);
  assert.equal(r.ok, false);
  assert.equal(r.reason, 'negative-multiplicity');
  assert.deepEqual(v.counts(), []);
});

// ---------- 血缘追问 ----------

test('血缘：组变化可追问到原始边组合，且贡献之和等于净变化', () => {
  const v = new TriangleView();
  v.commit('init', [
    { op: 'insert', src: 'a', dst: 'b', label: 'x', count: 1 },
    { op: 'insert', src: 'b', dst: 'c', label: 'y', count: 1 },
  ]);
  // 第二批插入 c->a(z)，使组 [x,y,z] 从 0 变 1
  const r = v.commit('close', [
    { op: 'insert', src: 'c', dst: 'a', label: 'z', count: 1 },
  ]);
  const change = r.changes.find((c) => JSON.stringify(c.group) === '["x","y","z"]');
  assert.equal(change.delta, 1);

  const ex = v.explain('close', ['x', 'y', 'z']);
  assert.deepEqual(ex, [
    { edges: [['a', 'b', 'x'], ['b', 'c', 'y'], ['c', 'a', 'z']], contribution: 1 },
  ]);
  const sum = ex.reduce((s, e) => s + e.contribution, 0);
  assert.equal(sum, change.delta);

  // 该事务未触及的组没有血缘记录
  assert.deepEqual(v.explain('close', ['q', 'q', 'q']), []);
  // 未知事务编号报错
  assert.throws(() => v.explain('nope', ['x', 'y', 'z']), /unknown txnId/);
});

test('血缘：带重数的组合按重数乘积记账', () => {
  const v = new TriangleView();
  v.commit(1, [
    { op: 'insert', src: 'a', dst: 'b', label: 'x', count: 2 },
    { op: 'insert', src: 'b', dst: 'c', label: 'y', count: 1 },
    { op: 'insert', src: 'c', dst: 'a', label: 'z', count: 1 },
  ]);
  // 组 [x,y,z] = 2*1*1 = 2，血缘是同一个三元组贡献 2
  const ex = v.explain(1, ['x', 'y', 'z']);
  assert.deepEqual(ex, [
    { edges: [['a', 'b', 'x'], ['b', 'c', 'y'], ['c', 'a', 'z']], contribution: 2 },
  ]);
});

// ---------- 事务编号与参数校验 ----------

test('重复事务编号被拒绝', () => {
  const v = new TriangleView();
  v.commit('t', [{ op: 'insert', src: 'a', dst: 'a', label: 'L', count: 1 }]);
  assert.throws(
    () => v.commit('t', [{ op: 'insert', src: 'a', dst: 'a', label: 'L', count: 1 }]),
    /duplicate txnId/,
  );
});

test('非法操作被拒绝', () => {
  const v = new TriangleView();
  assert.throws(() => v.commit(1, [{ op: 'insert', src: 'a', dst: 'b', label: 'x', count: 0 }]), /positive integer/);
  assert.throws(() => v.commit(1, [{ op: 'insert', src: 'a', dst: 'b', label: 'x', count: -1 }]), /positive integer/);
  assert.throws(() => v.commit(1, [{ op: 'wat', src: 'a', dst: 'b', label: 'x', count: 1 }]), /unknown op/);
  assert.throws(() => v.commit(1, [{ op: 'insert', src: {}, dst: 'b', label: 'x', count: 1 }]), /string or number/);
  assert.throws(() => normalizeOps('not-an-array'), /array/);
});

// ---------- 随机交错对照 ----------

test('随机交错批次：每次提交后增量视图与全量连接一致，报告与全量差一致', () => {
  const rand = rng(20261205);
  const nodes = ['n0', 'n1', 'n2', 'n3'];
  const labels = ['red', 'green', 'blue'];
  const v = new TriangleView();
  let txnSeq = 0;

  const pick = (arr) => arr[Math.floor(rand() * arr.length)];

  for (let round = 0; round < 300; round++) {
    const before = v.edges();
    const ops = [];
    const nOps = 1 + Math.floor(rand() * 5);
    for (let i = 0; i < nOps; i++) {
      const src = pick(nodes);
      const dst = pick(nodes); // 允许自环
      const label = pick(labels);
      const kind = rand();
      const count = 1 + Math.floor(rand() * 2);
      if (kind < 0.45) {
        ops.push({ op: 'insert', src, dst, label, count });
      } else if (kind < 0.8) {
        ops.push({ op: 'delete', src, dst, label, count });
      } else {
        ops.push({ op: 'relabel', src, dst, from: label, to: pick(labels), count });
      }
    }
    const txnId = `txn-${txnSeq++}`;
    const result = v.commit(txnId, ops);
    if (!result.ok) {
      // 回滚：状态必须与提交前完全一致
      assert.equal(result.reason, 'negative-multiplicity');
      assert.deepEqual(v.edges(), before);
    } else {
      assertCommitMatches(v, before, result);
      // 血缘贡献之和必须等于每组净变化
      for (const { group, delta } of result.changes) {
        const sum = v.explain(txnId, group).reduce((s, e) => s + e.contribution, 0);
        assert.equal(sum, delta, `lineage sum mismatch for ${JSON.stringify(group)} in ${txnId}`);
      }
    }
    assertMatchesFullJoin(v);
  }
});

test('自环重数 0->1->2->3->0 全序列与全量连接一致', () => {
  const v = new TriangleView();
  const expected = [1, 8, 27];
  for (let i = 0; i < 3; i++) {
    const before = v.edges();
    const r = v.commit(`add-${i}`, [{ op: 'insert', src: 's', dst: 's', label: 'L', count: 1 }]);
    assert.equal(r.ok, true);
    assert.equal(v.countOf(['L', 'L', 'L']), expected[i]);
    assertCommitMatches(v, before, r);
  }
  const before = v.edges();
  const r = v.commit('del', [{ op: 'delete', src: 's', dst: 's', label: 'L', count: 3 }]);
  assert.equal(r.ok, true);
  assert.equal(v.countOf(['L', 'L', 'L']), 0);
  assertCommitMatches(v, before, r);
  assertMatchesFullJoin(v);
});
