// 集成测试：node --test test/flow.test.js
import assert from 'node:assert/strict';
import { describe, it } from 'node:test';

import { MemoryChannel, PublicSubscriber } from '../src/transport.js';
import { PublicPublisher, ReviewState, ReviewStateError } from '../src/state.js';
import {
  SECRET,
  buildDraftRevision,
  buildFinalRevision,
  runRound37,
  runWithdrawReacceptCycle,
} from '../src/scenario.js';
import { block, del, ins, textNode } from '../src/model.js';

function harness({ roundId = 'round-37', subscribers = 2 } = {}) {
  const channel = new MemoryChannel(`test-${roundId}`);
  const publisherPort = channel.connect('publisher');
  const publisher = new PublicPublisher(publisherPort, { roundId, clock: () => 1000 });

  const subs = [];
  const posts = [];
  publisherPort.onMessage(() => {}); // 保持端口活跃
  for (let i = 0; i < subscribers; i += 1) {
    const port = channel.connect(`sub-${i + 1}`);
    const sub = new PublicSubscriber(port, { roundId });
    sub.start();
    // 旁路嗅探：记录进入公开通道的每一条原始消息（用于“零字节泄露”断言）。
    port.onMessage((message) => posts.push(JSON.stringify(message)));
    subs.push({ port, sub });
  }
  return { channel, publisherPort, publisher, subs, posts };
}

describe('内部状态机：待接受—撤回—重新接受', () => {
  it('非法流转被拒绝，草稿不允许跳过接受直接出版', () => {
    const review = new ReviewState('r');
    assert.throws(() => review.acceptCurrent(), ReviewStateError);
    review.submitDraft(buildDraftRevision(1));
    assert.equal(review.state, 'pending');
    review.withdrawCurrent();
    assert.equal(review.state, 'withdrawn');
    assert.throws(() => review.withdrawCurrent(), ReviewStateError);
    review.submitDraft(buildDraftRevision(2));
    review.acceptCurrent();
    assert.equal(review.state, 'accepted');
    assert.throws(() => review.submitDraft(buildDraftRevision(3)), ReviewStateError);
  });

  it('待接受期间被新草稿替换的旧草稿从未进入接受态', () => {
    const review = new ReviewState('r');
    review.submitDraft(buildDraftRevision(1));
    review.submitDraft(buildDraftRevision(2));
    assert.equal(review.currentRevision.id, 'rev-02');
    review.acceptCurrent();
    assert.equal(review.currentRevision.id, 'rev-02');
  });
});

describe('37 次草改、仅末版获准：两窗各收到一份正文，草改零泄露', () => {
  it('两个订阅端口在同一轮各只收到一份公开正文', () => {
    const { publisher, subs, posts } = harness();
    const { jobId } = runRound37(publisher);

    // 接受但回执未到：公开窗尚读不到正文。
    for (const { sub } of subs) {
      assert.equal(sub.receivedCount('round-37'), 0);
      assert.equal(sub.current, null);
    }

    const result = publisher.deliverReceipt(jobId);
    assert.equal(result.published, true);
    assert.equal(result.envelope.revisionId, 'rev-37');

    for (const { sub } of subs) {
      assert.equal(sub.receivedCount('round-37'), 1, '每窗最多一份正文');
      assert.equal(sub.current.envelope.revisionId, 'rev-37');
      assert.ok(sub.current.envelope.bodyText.includes('【公开正文-获准插入】'));
    }

    // 公开通道上传输过的全部字节里，找不到任何未确认草改/退稿内容。
    const wire = posts.join('\n');
    for (let n = 1; n <= 36; n += 1) {
      assert.ok(!wire.includes(`${SECRET.draftPrefix}${n}】`), `草改 ${n} 不得进入公开通道`);
    }
    assert.ok(!wire.includes(SECRET.deleted));
    assert.ok(!wire.includes(SECRET.nestedInDeletion));
    // 通道里只有一条 public-body（快照请求未发生）。
    assert.equal(posts.length, 2, '一条出版消息分别送达两个端口');
    assert.ok(wire.includes('"kind":"public-body"'));
  });

  it('排版任务数等于接受次数：36 次撤回不产生排版任务', () => {
    const { publisher } = harness();
    runRound37(publisher);
    const jobs = publisher.getJobs();
    assert.equal(jobs.length, 1);
    assert.equal(jobs[0].revisionId, 'rev-37');
  });
});

describe('较早排版回执最后到达：退稿正文不得复活', () => {
  it('逆序投递回执时，旧回执被丢弃，公开窗只读到最新获准版', () => {
    const channel = new MemoryChannel('ooo');
    const pubPort = channel.connect('publisher');
    const publisher = new PublicPublisher(pubPort, { roundId: 'ooo-round' });
    const subPort = channel.connect('sub');
    const sub = new PublicSubscriber(subPort, { roundId: 'ooo-round' });
    sub.start();

    const { jobA, jobB } = runWithdrawReacceptCycle(publisher);

    // 先让新版 B 的回执到达并出版。
    const b = publisher.deliverReceipt(jobB);
    assert.equal(b.published, true);
    assert.equal(b.envelope.revisionId, 'rev-B');

    // 旧版 A 的回执最后才到：必须被三重校验丢弃。
    const a = publisher.deliverReceipt(jobA);
    assert.equal(a.published, false);
    assert.equal(a.reason, 'stale-accept-seq');

    assert.equal(sub.receivedCount('ooo-round'), 1);
    assert.equal(sub.current.envelope.revisionId, 'rev-B');
    assert.ok(sub.current.envelope.bodyText.includes('【版本B-获准公开】'));
    assert.ok(!sub.current.envelope.bodyText.includes('【版本A-若退稿不得出现】'));
  });

  it('撤回发生在回执之前：待回执任务到达时直接被拒，零出版', () => {
    const channel = new MemoryChannel('withdrawn-first');
    const pubPort = channel.connect('publisher');
    const publisher = new PublicPublisher(pubPort, { roundId: 'w-round' });
    const subPort = channel.connect('sub');
    const sub = new PublicSubscriber(subPort, { roundId: 'w-round' });
    sub.start();

    publisher.submitDraft({
      id: 'rev-x',
      root: block([ins([textNode('【从未公开的版本】')])]),
    });
    const { jobId } = publisher.acceptCurrent();
    publisher.withdrawCurrent(); // 退稿后回执才到

    const r = publisher.deliverReceipt(jobId);
    assert.equal(r.published, false);
    assert.equal(r.reason, 'review-not-accepted');
    assert.equal(publisher.latestEnvelope, null);
    assert.equal(sub.receivedCount('w-round'), 0);
  });

  it('同一任务重复回执被拒绝', () => {
    const { publisher } = harness({ roundId: 'dup' });
    const { jobId } = runRound37(publisher);
    publisher.deliverReceipt(jobId);
    assert.throws(() => publisher.deliverReceipt(jobId), /已回执/);
  });
});

describe('公开窗订阅者：去重、乱序与轮次隔离', () => {
  it('重复/旧序号消息不会覆盖当前正文，计数不增长', () => {
    const env = (seq, rev) => ({
      channel: 'feedback-studio/public-body/v1',
      roundId: 'r',
      seq,
      revisionId: rev,
      issuedAt: 1,
      bodyHtml: '',
      bodyText: `v${seq}`,
      download: { mime: 'text/plain', text: `v${seq}` },
    });
    const bus = new MemoryChannel('z');
    const sender = bus.connect('sender');
    const target = new PublicSubscriber(bus.connect('target'), { roundId: 'r' });
    target.start();
    sender.post({ kind: 'public-body', roundId: 'r', envelope: env(2, 'rev-2') });
    sender.post({ kind: 'public-body', roundId: 'r', envelope: env(1, 'rev-1') }); // 乱序旧消息
    sender.post({ kind: 'public-body', roundId: 'r', envelope: env(2, 'rev-2') }); // 重复
    assert.equal(target.receivedCount('r'), 1);
    assert.equal(target.current.envelope.seq, 2);
  });

  it('其他轮次的消息被忽略', () => {
    const bus = new MemoryChannel('iso');
    const sender = bus.connect('sender');
    const sub = new PublicSubscriber(bus.connect('target'), { roundId: 'mine' });
    sub.start();
    sender.post({
      kind: 'public-body',
      roundId: 'other',
      envelope: { channel: 'feedback-studio/public-body/v1', seq: 1, bodyText: 'x' },
    });
    assert.equal(sub.receivedCount('mine'), 0);
    assert.equal(sub.current, null);
  });

  it('迟到订阅者请求快照，快照不计入每轮正文计数', async () => {
    const channel = new MemoryChannel('snap-bus');
    const publisher = new PublicPublisher(channel.connect('publisher'), { roundId: 'snap' });
    const { jobId } = runRound37(publisher);
    publisher.deliverReceipt(jobId);

    const late = new PublicSubscriber(channel.connect('late-sub'), { roundId: 'snap' });
    late.start();
    assert.equal(late.receivedCount('snap'), 0);
    const envelope = await late.requestSnapshot('snap', 50);
    assert.equal(envelope.revisionId, 'rev-37');
    assert.equal(late.receivedCount('snap'), 0, '快照不是新的一轮正文广播');
  });
});

describe('防御性边界：异常输入与结构约束', () => {
  it('空文档/纯删除文档不产生公开字节', () => {
    const { publisher } = harness({ roundId: 'empty' });
    publisher.submitDraft({
      id: 'rev-empty',
      root: block([del([textNode('整段删除'), ins([textNode('嵌套也删')])])]),
    });
    const { jobId } = publisher.acceptCurrent();
    const r = publisher.deliverReceipt(jobId);
    assert.equal(r.published, true);
    assert.equal(r.envelope.bodyText, '');
    assert.equal(r.envelope.download.text, '');
    assert.ok(!r.envelope.bodyHtml.includes('<del'));
  });

  it('提交缺少 id/root 的草稿被拒绝', () => {
    const { publisher } = harness({ roundId: 'bad' });
    assert.throws(() => publisher.submitDraft({ id: 'x' }), /id 与 root/);
  });

  it('最终修订结构包含全部题面要素', () => {
    const final = buildFinalRevision();
    const json = JSON.stringify(final.root);
    assert.ok(json.includes('"type":"del"'));
    assert.ok(json.includes('"type":"ins"'));
    // 删除区内部确实嵌套了插入（题面要求的结构）。
    const delNode = final.root.children.find((n) => n.id === 'b3').children.find((n) => n.type === 'del');
    assert.ok(delNode.children.some((n) => n.type === 'ins'));
  });

  it('性能：370 次草改（10 倍题面规模）在毫秒级完成且无草稿泄露', () => {
    const channel = new MemoryChannel('perf');
    const publisher = new PublicPublisher(channel.connect('publisher'), { roundId: 'perf' });
    const sub = new PublicSubscriber(channel.connect('sub'), { roundId: 'perf' });
    sub.start();

    const startedAt = process.hrtime.bigint();
    for (let n = 1; n <= 360; n += 1) {
      publisher.submitDraft(buildDraftRevision(n));
      publisher.withdrawCurrent();
    }
    publisher.submitDraft(buildFinalRevision());
    const { jobId } = publisher.acceptCurrent();
    publisher.deliverReceipt(jobId);
    const elapsedMs = Number(process.hrtime.bigint() - startedAt) / 1e6;

    assert.ok(elapsedMs < 1000, `370 次草改应在 1s 内完成，实际 ${elapsedMs.toFixed(2)}ms`);
    assert.equal(sub.receivedCount('perf'), 1);
    assert.equal(publisher.getJobs().length, 1);
    assert.ok(!sub.current.envelope.bodyText.includes(SECRET.draftPrefix));
  });

  it('题面字面核验：公开窗每次确认后只读到最新获准版，同名字面词与合法强调保留', () => {
    const { publisher, subs } = harness({ roundId: 'literal' });
    runRound37(publisher);
    publisher.deliverReceipt(publisher.getJobs()[0].jobId);

    for (const { sub } of subs) {
      const env = sub.current.envelope;
      // 最新获准版标识。
      assert.equal(env.revisionId, 'rev-37');
      // 作者正文中的同名字面词 ins/del（位于 strong 内）必须保留。
      assert.ok(env.bodyText.includes('ins'));
      assert.ok(env.bodyText.includes('del'));
      assert.ok(env.bodyHtml.includes('<strong>ins</strong>'));
      assert.ok(env.bodyHtml.includes('<strong>del</strong>'));
      // 但不能出现真正的审阅标记。
      assert.ok(!env.bodyHtml.includes('<ins'));
      assert.ok(!env.bodyHtml.includes('<del'));
      // 下载副本同样满足。
      assert.ok(env.download.text.includes('ins'));
      assert.ok(!env.download.text.includes(SECRET.deleted));
      assert.ok(!env.download.text.includes(SECRET.nestedInDeletion));
    }
  });
});
