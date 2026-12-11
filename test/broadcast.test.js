// 用 Node 原生 BroadcastChannel（与浏览器同规范）验证浏览器侧适配层：
// BroadcastTransport + PublicSubscriber/PublicPublisher 的真实消息语义。
import assert from 'node:assert/strict';
import { describe, it } from 'node:test';

import { BroadcastTransport, PublicSubscriber } from '../src/transport.js';
import { PublicPublisher } from '../src/state.js';
import { runRound37, SECRET } from '../src/scenario.js';

describe('BroadcastChannel 原生传输（与浏览器同规范）', () => {
  it('两个订阅端口各收到一份正文，线路上无草改/退稿字节', async () => {
    const name = `native-bc-${Date.now()}-${Math.random().toString(36).slice(2)}`;
    const round = 'round-native';

    const publisherTransport = new BroadcastTransport(name);
    const transportA = new BroadcastTransport(name);
    const transportB = new BroadcastTransport(name);
    const publisher = new PublicPublisher(publisherTransport, { roundId: round });
    const subA = new PublicSubscriber(transportA, { roundId: round });
    const subB = new PublicSubscriber(transportB, { roundId: round });
    subA.start();
    subB.start();

    // 独立嗅探者：只记录信道上真实出现过的原始消息。
    const wire = [];
    const sniffer = new BroadcastChannel(name);
    sniffer.addEventListener('message', (e) => wire.push(JSON.stringify(e.data)));

    const { jobId } = runRound37(publisher);
    await new Promise((r) => setTimeout(r, 30));
    assert.equal(wire.length, 0, '接受但回执未到，信道必须保持静默');
    assert.equal(subA.receivedCount(round), 0);
    assert.equal(subB.receivedCount(round), 0);

    publisher.deliverReceipt(jobId);
    await new Promise((r) => setTimeout(r, 60));

    assert.equal(subA.receivedCount(round), 1);
    assert.equal(subB.receivedCount(round), 1);
    assert.equal(subA.current.envelope.revisionId, 'rev-37');
    assert.equal(subB.current.envelope.revisionId, 'rev-37');

    // 一条 public-body 消息（嗅探者看到 1 次；两个订阅端口各自收到，故窗内计数为 1）。
    assert.equal(wire.length, 1);
    const wireText = wire.join('\n');
    for (let n = 1; n <= 36; n += 1) {
      assert.ok(!wireText.includes(`${SECRET.draftPrefix}${n}】`));
    }
    assert.ok(!wireText.includes(SECRET.deleted));
    assert.ok(!wireText.includes(SECRET.nestedInDeletion));
    assert.ok(wireText.includes('【公开正文-获准插入】'));

    sniffer.close();
    subA.close();
    subB.close();
    publisher.dispose();
    publisherTransport.close();
    transportA.close();
    transportB.close();
  });
});
