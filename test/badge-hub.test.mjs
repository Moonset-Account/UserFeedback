import test from 'node:test';
import assert from 'node:assert/strict';
import { Badge, BadgeHub, REVISION_EVENT } from '../src/badge-hub.js';

/** 17 枚同名校签，模拟“打印窗校签”批次。 */
function makeNames(prefix = '打印窗校签') {
  return Array.from({ length: 17 }, (_, i) => `${prefix}-${i + 1}`);
}

test('两轮各有 17 枚校签：第一轮被引用，换第二轮后各应答一次', () => {
  const hub = new BadgeHub();
  const round1 = hub.installBatch(makeNames('第一轮'));
  const round1Refs = round1.slice(); // 模拟打印窗仍持有引用

  const first = hub.dispatchRevision({ eventId: 'rev-A', note: '第一轮生成' });
  assert.equal(first.targeted, 17);
  assert.equal(first.responded, 17);
  assert.equal(hub.answers.length, 17);
  for (const badge of round1Refs) {
    assert.equal(badge.answerLog.length, 1);
    assert.equal(badge.answerLog[0].eventId, 'rev-A');
  }

  hub.closeBatch();
  const round2 = hub.installBatch(makeNames('第二轮'));
  assert.equal(hub.round, 2);
  assert.equal(hub.liveCount, 17);
  assert.equal(hub.retiredCount, 17);

  // 第一轮对象仍在，但已撤签、监听器已摘除。
  for (const badge of round1Refs) {
    assert.equal(badge.state, 'retired');
    assert.equal(badge.listenerAttached, false);
  }

  const before = hub.answers.length;
  const second = hub.dispatchRevision({ eventId: 'rev-B', note: '第二轮生成' });
  assert.equal(second.targeted, 17);
  assert.equal(second.responded, 17);
  assert.equal(hub.answers.length - before, 17);

  // 第二轮各应答一次。
  for (const badge of round2) {
    assert.equal(badge.answerLog.length, 1);
    assert.equal(badge.answerLog[0].eventId, 'rev-B');
    assert.equal(badge.answerLog[0].round, 2);
  }
  // 第一轮不再进入回调。
  for (const badge of round1Refs) {
    assert.equal(badge.answerLog.length, 1, '第一轮不应因第二轮事件产生新应答');
  }
});

test('旧签被打印窗引用并收到设备延迟补送：不进入回调', () => {
  const hub = new BadgeHub();
  const round1 = hub.installBatch(makeNames('旧签'));
  const printWindowRefs = round1.slice();

  hub.closeBatch();
  hub.installBatch(makeNames('新签'));

  const before = hub.answers.length;
  const delayed = hub.deliverDelayed(printWindowRefs, { eventId: 'rev-C', note: '设备延迟补送' });

  assert.equal(delayed.targeted, 17);
  assert.equal(delayed.responded, 0, '旧签一律不应答');
  assert.equal(hub.answers.length, before);
  for (const badge of printWindowRefs) {
    assert.equal(badge.answerLog.length, 0);
    assert.equal(badge.state, 'retired');
  }
});

test('每个事件恰好一次：同 eventId 重复投递不产生第二次应答', () => {
  const hub = new BadgeHub();
  const badges = hub.installBatch(makeNames());

  hub.dispatchRevision({ eventId: 'rev-D' });
  hub.dispatchRevision({ eventId: 'rev-D' });
  hub.deliverDelayed(badges, { eventId: 'rev-D' });

  assert.equal(hub.answers.filter((a) => a.eventId === 'rev-D').length, 17);
  for (const badge of badges) {
    assert.equal(badge.answerLog.length, 1);
  }
});

test('两轮关闭和重开都沿用“旧签不回调”的约定', () => {
  const hub = new BadgeHub();
  const r1 = hub.installBatch(makeNames('轮1'));
  hub.closeBatch();
  const r2 = hub.installBatch(makeNames('轮2'));
  hub.closeBatch();
  const r3 = hub.installBatch(makeNames('轮3'));

  // 每一轮各应答一次当前事件。
  assert.equal(hub.dispatchRevision({ eventId: 'rev-E1' }).responded, 17);
  assert.equal(hub.dispatchRevision({ eventId: 'rev-E2' }).responded, 17);

  // 旧轮全部 retired，且对任意 eventId 都不应答。
  for (const badge of [...r1, ...r2]) {
    assert.equal(badge.state, 'retired');
    assert.equal(badge.answerLog.length, 0);
  }
  for (const badge of r3) {
    assert.equal(badge.answerLog.length, 2);
  }
  const delayed = hub.deliverDelayed([...r1, ...r2], { eventId: 'rev-E3' });
  assert.equal(delayed.responded, 0);
  assert.equal(hub.answers.filter((a) => a.eventId === 'rev-E3').length, 0);
  assert.equal(hub.retiredCount, 34);
});

test('边界：撤签幂等、重复关闭安全、活批次未关不得换签', () => {
  const hub = new BadgeHub();
  const badges = hub.installBatch(makeNames());
  assert.throws(() => hub.installBatch(['x']), /必须先关闭当前批次/);

  assert.equal(badges[0].retire(), true);
  assert.equal(badges[0].retire(), false);

  hub.closeBatch();
  const again = hub.closeBatch();
  assert.deepEqual(again, []);
  assert.equal(hub.retiredCount, 17);
});

test('边界：已撤签对象直接派发改版事件也不回调', () => {
  const hub = new BadgeHub();
  const badges = hub.installBatch(makeNames());
  hub.closeBatch();

  const target = badges[0];
  target.dispatchEvent(new CustomEvent(REVISION_EVENT, { detail: { eventId: 'rev-F' } }));
  assert.equal(target.answerLog.length, 0);
  assert.equal(hub.answers.length, 0);
});

test('边界：缺少 eventId 或空标识的通知不触发应答', () => {
  const hub = new BadgeHub();
  const [badge] = hub.installBatch(['独签']);

  badge.dispatchEvent(new CustomEvent(REVISION_EVENT, { detail: {} }));
  badge.dispatchEvent(new CustomEvent(REVISION_EVENT, { detail: { eventId: '' } }));
  badge.dispatchEvent(new CustomEvent(REVISION_EVENT));
  assert.equal(badge.answerLog.length, 0);
  assert.equal(hub.answers.length, 0);
});

test('边界：应答器抛错不中断整批投递，错误留痕', () => {
  const hub = new BadgeHub();
  const names = makeNames();
  const badges = hub.installBatch(names);
  let calls = 0;
  badges[3].onRevision = () => { calls += 1; throw new Error('打印窗繁忙'); };

  const result = hub.dispatchRevision({ eventId: 'rev-G' });
  assert.equal(result.responded, 17);
  assert.equal(calls, 1);
  assert.equal(hub.answers.length, 17);
  assert.ok(badges[3].errors.length >= 1);
});

test('边界：空批次与空补送列表安全', () => {
  const hub = new BadgeHub();
  assert.equal(hub.dispatchRevision({ eventId: 'rev-H' }).targeted, 0);
  assert.equal(hub.deliverDelayed([], { eventId: 'rev-H' }).targeted, 0);
  const empty = hub.installBatch([]);
  assert.deepEqual(empty, []);
  assert.equal(hub.closeBatch().length, 0);
});

test('第二轮同名新签是新对象、新 id', () => {
  const hub = new BadgeHub();
  const r1 = hub.installBatch(makeNames());
  hub.closeBatch();
  const r2 = hub.installBatch(makeNames());

  assert.equal(r2.length, r1.length);
  for (let i = 0; i < r1.length; i += 1) {
    assert.equal(r1[i].name, r2[i].name, '名字可以相同');
    assert.notEqual(r1[i], r2[i], '对象必须是新的');
    assert.notEqual(r1[i].id, r2[i].id, 'id 必须不同');
  }
});

test('Badge 独立可用：构造即装监听，retire 后可验证监听是否摘除', () => {
  const seen = [];
  const badge = new Badge({ id: 'solo-1', name: '独签', onRevision: (r) => seen.push(r.eventId) });
  badge.dispatchEvent(new CustomEvent(REVISION_EVENT, { detail: { eventId: 'rev-I' } }));
  assert.deepEqual(seen, ['rev-I']);
  badge.retire();
  badge.dispatchEvent(new CustomEvent(REVISION_EVENT, { detail: { eventId: 'rev-J' } }));
  assert.deepEqual(seen, ['rev-I']);
});
