// coordinator.test.mjs — 乱序完成回执的竞态测试（含全排列边界）。
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { SelectionCoordinator } from '../src/selection-coordinator.mjs';

test('按序选择与确认：最新句子被提交', () => {
  const commits = [];
  const c = new SelectionCoordinator({ onCommit: (s) => commits.push(s.value.id) });
  const a = c.select({ id: 'A' });
  assert.equal(a.confirm(), true);
  const b = c.select({ id: 'B' });
  const d = c.select({ id: 'C' });
  assert.equal(b.confirm(), false); // B 已不是最新，回执丢弃
  assert.equal(d.confirm(), true);
  assert.equal(c.committed.value.id, 'C');
  assert.equal(c.commitCount, 2);
  assert.deepEqual(commits, ['A', 'C']);
});

test('连选三句后回执完全逆序到达：只有最后一句进入阅读区', () => {
  const c = new SelectionCoordinator();
  const a = c.select({ id: 'A' });
  const b = c.select({ id: 'B' });
  const d = c.select({ id: 'C' });
  assert.equal(d.confirm(), true); // C 先回执
  assert.equal(b.confirm(), false); // B 的迟到回执
  assert.equal(a.confirm(), false); // A 更迟到的回执
  assert.equal(c.committed.value.id, 'C');
  assert.equal(c.latest.value.id, 'C');
  assert.equal(c.commitCount, 1);
});

test('同一回执重复确认只生效一次', () => {
  const c = new SelectionCoordinator();
  const a = c.select({ id: 'A' });
  assert.equal(a.confirm(), true);
  assert.equal(a.confirm(), false);
  assert.equal(c.commitCount, 1);
});

test('全排列：三种回执的任意到达顺序下阅读区最终都是最后选中句', () => {
  const perms = [
    [0, 1, 2], [0, 2, 1], [1, 0, 2], [1, 2, 0], [2, 0, 1], [2, 1, 0],
  ];
  for (const order of perms) {
    const c = new SelectionCoordinator();
    const handles = ['A', 'B', 'C'].map((id) => c.select({ id }));
    const results = order.map((i) => handles[i].confirm());
    // 只有 handle C（索引 2）且在其确认时仍为最新才可能通过；
    // 无论排列如何，C 是最新 token，且只会被确认一次。
    assert.equal(results[order.indexOf(2)], true, `排列 ${order} 中 C 应被确认`);
    assert.equal(results.filter(Boolean).length, 1, `排列 ${order} 应仅确认一次`);
    assert.equal(c.committed.value.id, 'C', `排列 ${order} 阅读区应为 C`);
    assert.equal(c.commitCount, 1);
  }
});

test('边界：空选择确认、后续新选择恢复正常', () => {
  const c = new SelectionCoordinator();
  const a = c.select({ id: 'A' });
  c.select({ id: 'B' });
  assert.equal(a.isCurrent(), false);
  assert.equal(a.confirm(), false);
  assert.equal(c.committed, null);
  const d = c.select({ id: 'C' });
  assert.equal(d.confirm(), true);
  assert.equal(c.committed.value.id, 'C');
});
