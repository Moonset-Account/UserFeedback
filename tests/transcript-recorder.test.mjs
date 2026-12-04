import test from 'node:test';
import assert from 'node:assert/strict';
import {
  TranscriptRecorder,
  Direction,
  Status,
} from '../src/transcript-recorder.mjs';

const { A2B, B2A } = Direction;
const enc = (s) => new TextEncoder().encode(s);

/** 便捷：整片发送一条消息 */
function sendWhole(rec, round, direction, msgSeq, text) {
  const bytes = enc(text);
  return rec.ingestFragment({
    round,
    direction,
    msgSeq,
    offset: 0,
    bytes,
    final: true,
  });
}

// ---------- 正常场景 ----------

test('正常交替会话：分片、让出发送权、回执完成该轮', () => {
  const rec = new TranscriptRecorder();
  // A 发送 msg0，分两片，乱序到达
  assert.equal(
    rec.ingestFragment({
      round: 1,
      direction: A2B,
      msgSeq: 0,
      offset: 5,
      bytes: enc('world'),
      final: true,
    }).status,
    Status.ACCEPTED,
  );
  assert.deepEqual(rec.roundState(1).pendingMessages, [0]);
  assert.equal(
    rec.ingestFragment({
      round: 1,
      direction: A2B,
      msgSeq: 0,
      offset: 0,
      bytes: enc('hello'),
    }).status,
    Status.ACCEPTED,
  );
  assert.deepEqual(rec.roundState(1).pendingMessages, []);

  // A 让出发送权，B 发送 msg1
  assert.deepEqual(rec.yieldTurn({ round: 1, direction: A2B }), {
    status: Status.ACCEPTED,
    round: 1,
    turn: B2A,
  });
  assert.equal(sendWhole(rec, 1, B2A, 1, 'ack').status, Status.ACCEPTED);

  // 回执引用当前摘要 -> 完成
  const d = rec.digest(1);
  assert.deepEqual(rec.submitReceipt({ round: 1, digest: d }), {
    status: Status.COMPLETE,
    round: 1,
    digest: d,
  });
  assert.ok(rec.isComplete(1));
  assert.ok(!rec.isLocked(1));
});

test('摘要与流片切法无关：同一消息不同分片方式得到相同摘要', () => {
  const a = new TranscriptRecorder();
  sendWhole(a, 3, A2B, 0, 'fragmentation-independence');
  sendWhole(a, 3, A2B, 1, 'second message!');

  const b = new TranscriptRecorder();
  const m0 = enc('fragmentation-independence');
  // 切成 4 片，乱序
  const cuts = [
    [10, m0.subarray(10, 20)],
    [0, m0.subarray(0, 10)],
    [24, m0.subarray(24), true],
    [20, m0.subarray(20, 24)],
  ];
  for (const [offset, bytes, final] of cuts) {
    b.ingestFragment({
      round: 3,
      direction: A2B,
      msgSeq: 0,
      offset,
      bytes,
      final: Boolean(final),
    });
  }
  const m1 = enc('second message!');
  b.ingestFragment({
    round: 3,
    direction: A2B,
    msgSeq: 1,
    offset: 0,
    bytes: m1.subarray(0, 7),
  });
  b.ingestFragment({
    round: 3,
    direction: A2B,
    msgSeq: 1,
    offset: 7,
    bytes: m1.subarray(7),
    final: true,
  });

  assert.equal(a.digest(3), b.digest(3));
  assert.match(a.digest(3), /^[0-9a-f]{64}$/);
});

test('摘要承诺消息顺序、方向与字节长度', () => {
  const base = new TranscriptRecorder();
  sendWhole(base, 1, A2B, 0, 'hello');
  sendWhole(base, 1, A2B, 1, 'worlds');

  // 顺序不同（msgSeq 对调后，各消息序上的长度分布改变）
  const reordered = new TranscriptRecorder();
  sendWhole(reordered, 1, A2B, 0, 'worlds');
  sendWhole(reordered, 1, A2B, 1, 'hello');
  assert.notEqual(base.digest(1), reordered.digest(1));

  // 长度不同
  const diffLen = new TranscriptRecorder();
  sendWhole(diffLen, 1, A2B, 0, 'hello!');
  sendWhole(diffLen, 1, A2B, 1, 'world');
  assert.notEqual(base.digest(1), diffLen.digest(1));

  // 方向不同（通过正常让出）
  const diffDir = new TranscriptRecorder();
  sendWhole(diffDir, 1, A2B, 0, 'hello');
  diffDir.yieldTurn({ round: 1, direction: A2B });
  sendWhole(diffDir, 1, B2A, 1, 'worlds');
  assert.notEqual(base.digest(1), diffDir.digest(1));

  // 轮号不同
  const diffRound = new TranscriptRecorder();
  sendWhole(diffRound, 2, A2B, 0, 'hello');
  sendWhole(diffRound, 2, A2B, 1, 'worlds');
  assert.notEqual(base.digest(1), diffRound.digest(1));
});

// ---------- 重发与矛盾 ----------

test('完全相同的分片重发被接受且不影响摘要', () => {
  const rec = new TranscriptRecorder();
  const frag = {
    round: 1,
    direction: A2B,
    msgSeq: 0,
    offset: 0,
    bytes: enc('hello'),
  };
  assert.equal(rec.ingestFragment(frag).status, Status.ACCEPTED);
  const before = rec.digest(1);
  // 重发同一片（多次）
  assert.equal(rec.ingestFragment(frag).status, Status.DUPLICATE);
  assert.equal(rec.ingestFragment(frag).status, Status.DUPLICATE);
  assert.equal(rec.digest(1), before);
  assert.ok(!rec.isLocked(1));
  // 补上末片，消息收齐
  assert.equal(
    rec.ingestFragment({
      round: 1,
      direction: A2B,
      msgSeq: 0,
      offset: 5,
      bytes: enc(''),
      final: true,
    }).status,
    Status.ACCEPTED,
  );
  assert.deepEqual(rec.roundState(1).pendingMessages, []);
});

test('重叠但内容一致的分片可接受', () => {
  const rec = new TranscriptRecorder();
  rec.ingestFragment({
    round: 1,
    direction: A2B,
    msgSeq: 0,
    offset: 0,
    bytes: enc('hello world'),
  });
  // 与 [0,11) 重叠且一致
  const r = rec.ingestFragment({
    round: 1,
    direction: A2B,
    msgSeq: 0,
    offset: 6,
    bytes: enc('world!!!'),
    final: true,
  });
  assert.equal(r.status, Status.ACCEPTED);
  assert.deepEqual(rec.roundState(1).pendingMessages, []);
  // 与整片发送 'hello world!!!' 的摘要一致
  const ref = new TranscriptRecorder();
  sendWhole(ref, 1, A2B, 0, 'hello world!!!');
  assert.equal(rec.digest(1), ref.digest(1));
});

test('内容矛盾的分片锁住该轮，且锁为终态', () => {
  const rec = new TranscriptRecorder();
  rec.ingestFragment({
    round: 1,
    direction: A2B,
    msgSeq: 0,
    offset: 0,
    bytes: enc('hello'),
  });
  const r = rec.ingestFragment({
    round: 1,
    direction: A2B,
    msgSeq: 0,
    offset: 0,
    bytes: enc('hexlo'), // 与 'hello' 在偏移 1 处矛盾
  });
  assert.equal(r.status, Status.LOCKED);
  assert.equal(r.reason, 'fragment-content-conflict');
  assert.ok(rec.isLocked(1));
  // 锁后一切操作都报告 locked
  assert.equal(
    rec.ingestFragment({
      round: 1,
      direction: A2B,
      msgSeq: 0,
      offset: 0,
      bytes: enc('hello'),
    }).status,
    Status.LOCKED,
  );
  assert.equal(rec.yieldTurn({ round: 1, direction: A2B }).status, Status.LOCKED);
  assert.equal(
    rec.submitReceipt({ round: 1, digest: 'whatever' }).status,
    Status.LOCKED,
  );
  assert.ok(!rec.isComplete(1));
});

test('final 长度冲突锁住该轮', () => {
  const rec = new TranscriptRecorder();
  rec.ingestFragment({
    round: 1,
    direction: A2B,
    msgSeq: 0,
    offset: 0,
    bytes: enc('hello'),
    final: true,
  });
  const r = rec.ingestFragment({
    round: 1,
    direction: A2B,
    msgSeq: 0,
    offset: 5,
    bytes: enc('!!!'),
    final: true, // 声称总长 8，与已确立的 5 冲突
  });
  assert.equal(r.status, Status.LOCKED);
  assert.equal(r.reason, 'fragment-content-conflict');
});

test('超出已确立总长度的分片视为矛盾', () => {
  const rec = new TranscriptRecorder();
  sendWhole(rec, 1, A2B, 0, 'hello');
  const r = rec.ingestFragment({
    round: 1,
    direction: A2B,
    msgSeq: 0,
    offset: 5,
    bytes: enc('x'),
  });
  assert.equal(r.status, Status.LOCKED);
});

// ---------- 发送权 ----------

test('未移交发送权就换方向 -> 锁住该轮', () => {
  const rec = new TranscriptRecorder();
  sendWhole(rec, 1, A2B, 0, 'from A');
  const r = rec.ingestFragment({
    round: 1,
    direction: B2A, // A 未让出，B 直接发送
    msgSeq: 1,
    offset: 0,
    bytes: enc('from B'),
    final: true,
  });
  assert.equal(r.status, Status.LOCKED);
  assert.equal(r.reason, 'direction-change-without-yield');
  assert.ok(rec.isLocked(1));
});

test('首轮方向即违反初始发送权 -> 锁住', () => {
  const rec = new TranscriptRecorder(); // 默认 initialTurn = A2B
  const r = rec.ingestFragment({
    round: 1,
    direction: B2A,
    msgSeq: 0,
    offset: 0,
    bytes: enc('B speaks first'),
    final: true,
  });
  assert.equal(r.status, Status.LOCKED);
});

test('可配置初始发送权', () => {
  const rec = new TranscriptRecorder({ initialTurn: B2A });
  assert.equal(sendWhole(rec, 1, B2A, 0, 'B first').status, Status.ACCEPTED);
});

test('非持有方让出发送权 -> 锁住该轮', () => {
  const rec = new TranscriptRecorder();
  const r = rec.yieldTurn({ round: 1, direction: B2A }); // 持有方是 A
  assert.equal(r.status, Status.LOCKED);
  assert.equal(r.reason, 'yield-by-non-turn-holder');
});

test('多次交替：A->B->A 正常推进', () => {
  const rec = new TranscriptRecorder();
  sendWhole(rec, 1, A2B, 0, 'a1');
  rec.yieldTurn({ round: 1, direction: A2B });
  sendWhole(rec, 1, B2A, 1, 'b1');
  rec.yieldTurn({ round: 1, direction: B2A });
  assert.equal(sendWhole(rec, 1, A2B, 2, 'a2').status, Status.ACCEPTED);
  assert.ok(!rec.isLocked(1));
});

test('同一 msgSeq 方向冲突 -> 锁住', () => {
  const rec = new TranscriptRecorder();
  rec.ingestFragment({
    round: 1,
    direction: A2B,
    msgSeq: 0,
    offset: 0,
    bytes: enc('he'),
  });
  rec.yieldTurn({ round: 1, direction: A2B });
  const r = rec.ingestFragment({
    round: 1,
    direction: B2A,
    msgSeq: 0, // 同一消息序，方向却不同
    offset: 2,
    bytes: enc('llo'),
    final: true,
  });
  assert.equal(r.status, Status.LOCKED);
  assert.equal(r.reason, 'message-direction-conflict');
});

// ---------- 回执与跨分片消息 ----------

test('跨分片消息未收齐时回执只缓存，不能完成该轮；收齐后用缓存回执完成', () => {
  // 对端视角：两条消息都已完整，摘要包含 msg1
  const peer = new TranscriptRecorder();
  sendWhole(peer, 1, A2B, 0, 'first');
  sendWhole(peer, 1, A2B, 1, 'second');
  const peerDigest = peer.digest(1);

  const rec = new TranscriptRecorder();
  sendWhole(rec, 1, A2B, 0, 'first');
  // msg1 跨分片，只到了第一片
  rec.ingestFragment({
    round: 1,
    direction: A2B,
    msgSeq: 1,
    offset: 0,
    bytes: enc('sec'),
  });
  assert.deepEqual(rec.roundState(1).pendingMessages, [1]);

  // 回执引用对端“截至上一条完整消息”的摘要（含 msg1），本地 msg1 未收齐
  const r1 = rec.submitReceipt({ round: 1, digest: peerDigest });
  assert.equal(r1.status, Status.CACHED);
  assert.ok(!rec.isComplete(1));
  assert.equal(rec.roundState(1).cachedReceipts, 1);

  // 收齐 msg1 末片后，缓存回执生效，该轮完成
  const r2 = rec.ingestFragment({
    round: 1,
    direction: A2B,
    msgSeq: 1,
    offset: 3,
    bytes: enc('ond'),
    final: true,
  });
  assert.equal(r2.status, Status.ACCEPTED);
  assert.equal(r2.roundComplete, true);
  assert.ok(rec.isComplete(1));
});

test('回执匹配当前摘要但仍有未收齐消息 -> 不得完成；收齐后摘要已变，旧回执失效', () => {
  const rec = new TranscriptRecorder();
  sendWhole(rec, 1, A2B, 0, 'first');
  // msg1 开始分片但未收齐
  rec.ingestFragment({
    round: 1,
    direction: A2B,
    msgSeq: 1,
    offset: 0,
    bytes: enc('sec'),
  });
  // 回执引用“截至上一条完整消息”的摘要（只含 msg0）
  const staleDigest = rec.digest(1);
  const r1 = rec.submitReceipt({ round: 1, digest: staleDigest });
  assert.equal(r1.status, Status.CACHED); // 缓存，但不完成
  assert.ok(!rec.isComplete(1));

  // msg1 收齐：摘要变化，旧回执不再匹配，该轮仍不完成
  rec.ingestFragment({
    round: 1,
    direction: A2B,
    msgSeq: 1,
    offset: 3,
    bytes: enc('ond'),
    final: true,
  });
  assert.ok(!rec.isComplete(1));

  // 需要引用新摘要的回执才能完成
  const r2 = rec.submitReceipt({ round: 1, digest: rec.digest(1) });
  assert.equal(r2.status, Status.COMPLETE);
  assert.ok(rec.isComplete(1));
});

test('无未收齐消息但回执摘要不符 -> mismatch，不完成', () => {
  const rec = new TranscriptRecorder();
  sendWhole(rec, 1, A2B, 0, 'hello');
  const r = rec.submitReceipt({ round: 1, digest: '0'.repeat(64) });
  assert.equal(r.status, Status.MISMATCH);
  assert.ok(!rec.isComplete(1));
  // 正确的回执随后仍可完成
  assert.equal(
    rec.submitReceipt({ round: 1, digest: rec.digest(1) }).status,
    Status.COMPLETE,
  );
});

// ---------- 交错与边界 ----------

test('多条消息分片交错到达', () => {
  const rec = new TranscriptRecorder();
  rec.ingestFragment({ round: 1, direction: A2B, msgSeq: 0, offset: 0, bytes: enc('AA') });
  rec.ingestFragment({ round: 1, direction: A2B, msgSeq: 1, offset: 0, bytes: enc('bb') });
  rec.ingestFragment({ round: 1, direction: A2B, msgSeq: 0, offset: 2, bytes: enc('AA'), final: true });
  assert.deepEqual(rec.roundState(1).pendingMessages, [1]);
  rec.ingestFragment({ round: 1, direction: A2B, msgSeq: 1, offset: 2, bytes: enc('bb'), final: true });
  assert.deepEqual(rec.roundState(1).pendingMessages, []);

  const ref = new TranscriptRecorder();
  sendWhole(ref, 1, A2B, 0, 'AAAA');
  sendWhole(ref, 1, A2B, 1, 'bbbb');
  assert.equal(rec.digest(1), ref.digest(1));
});

test('轮间隔离：一轮被锁不影响其他轮', () => {
  const rec = new TranscriptRecorder();
  sendWhole(rec, 1, A2B, 0, 'x');
  rec.ingestFragment({
    round: 1,
    direction: B2A, // 未让出 -> 锁第 1 轮
    msgSeq: 1,
    offset: 0,
    bytes: enc('y'),
    final: true,
  });
  assert.ok(rec.isLocked(1));

  // 第 2 轮完全正常
  sendWhole(rec, 2, A2B, 0, 'round two');
  rec.yieldTurn({ round: 2, direction: A2B });
  sendWhole(rec, 2, B2A, 1, 'ok');
  assert.equal(
    rec.submitReceipt({ round: 2, digest: rec.digest(2) }).status,
    Status.COMPLETE,
  );
  assert.ok(rec.isComplete(2));
  assert.ok(!rec.isLocked(2));
});

test('零长度消息（空末片）可收齐并计入摘要', () => {
  const rec = new TranscriptRecorder();
  const r = rec.ingestFragment({
    round: 1,
    direction: A2B,
    msgSeq: 0,
    offset: 0,
    bytes: enc(''),
    final: true,
  });
  assert.equal(r.status, Status.ACCEPTED);
  assert.deepEqual(rec.roundState(1).pendingMessages, []);
  // 与只有一条零长度消息的参考一致，且不同于空轮
  const ref = new TranscriptRecorder();
  sendWhole(ref, 1, A2B, 0, '');
  assert.equal(rec.digest(1), ref.digest(1));
  const empty = new TranscriptRecorder();
  empty.ingestFragment({ round: 1, direction: A2B, msgSeq: 5, offset: 0, bytes: enc('x') });
  assert.notEqual(rec.digest(1), empty.digest(1));
});

test('轮完成后仅接受完全相同的重发，新数据锁轮', () => {
  const rec = new TranscriptRecorder();
  sendWhole(rec, 1, A2B, 0, 'done');
  rec.submitReceipt({ round: 1, digest: rec.digest(1) });
  assert.ok(rec.isComplete(1));

  // 完全相同的重发：接受
  assert.equal(
    rec.ingestFragment({
      round: 1,
      direction: A2B,
      msgSeq: 0,
      offset: 0,
      bytes: enc('done'),
      final: true,
    }).status,
    Status.DUPLICATE,
  );
  assert.ok(rec.isComplete(1));

  // 新消息：锁
  const r = sendWhole(rec, 1, A2B, 1, 'extra');
  assert.equal(r.status, Status.LOCKED);
  assert.equal(r.reason, 'new-message-after-complete');
});

test('消息乱序收齐时摘要仍按 msgSeq 顺序确定', () => {
  const rec = new TranscriptRecorder();
  sendWhole(rec, 1, A2B, 2, 'third');
  sendWhole(rec, 1, A2B, 0, 'first');
  sendWhole(rec, 1, A2B, 1, 'secnd');

  const ref = new TranscriptRecorder();
  sendWhole(ref, 1, A2B, 0, 'first');
  sendWhole(ref, 1, A2B, 1, 'secnd');
  sendWhole(ref, 1, A2B, 2, 'third');
  assert.equal(rec.digest(1), ref.digest(1));
});

test('输入校验：非法参数抛错', () => {
  const rec = new TranscriptRecorder();
  assert.throws(
    () => rec.ingestFragment({ round: 1, direction: 'X', msgSeq: 0, offset: 0, bytes: enc('a') }),
    TypeError,
  );
  assert.throws(
    () => rec.ingestFragment({ round: 1, direction: A2B, msgSeq: -1, offset: 0, bytes: enc('a') }),
    RangeError,
  );
  assert.throws(
    () => rec.ingestFragment({ round: 1, direction: A2B, msgSeq: 0, offset: -1, bytes: enc('a') }),
    RangeError,
  );
  assert.throws(
    () => rec.ingestFragment({ round: 1, direction: A2B, msgSeq: 0, offset: 0, bytes: 'str' }),
    TypeError,
  );
  assert.throws(() => new TranscriptRecorder({ initialTurn: 'X' }), TypeError);
  assert.throws(() => rec.submitReceipt({ round: 1, digest: '' }), TypeError);
});

test('未知轮的查询返回空态', () => {
  const rec = new TranscriptRecorder();
  assert.equal(rec.digest(99), null);
  assert.equal(rec.isLocked(99), false);
  assert.equal(rec.isComplete(99), false);
  assert.equal(rec.roundState(99), null);
});
