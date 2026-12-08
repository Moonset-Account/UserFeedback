// tests/suite.js —— 与运行环境无关的验收套件，Node 运行器与浏览器测试页共用。
import { assert } from './harness.js';
import {
  CHUNK_SIZE,
  CANONICAL_SEGMENT_COUNT,
  CANONICAL_BODY_BYTES,
  INCIDENT_EXTRA_BYTES,
  INCIDENT_EXTRA_SEGMENTS,
  REPLAY45_SEGMENT_COUNT,
  REPLAY45_BODY_BYTES,
  TWO_VERSIONS_BUDGET_BYTES,
  PreviewReceiver,
  bytesEqual,
  encodeFrame,
  splitIntoSegments,
  utf8Bytes,
} from '../src/protocol.js';
import {
  SAMPLE_A_TEXT,
  SAMPLE_B_TEXT,
  SAMPLE_45_TEXT,
  SAMPLE_A_BLOCKS,
  SAMPLE_B_BLOCKS,
  SAMPLE_45_BLOCKS,
  BOUNDARY_TEXTS,
} from '../src/samples.js';
import {
  runIncidentReplay,
  runCheckpointCounterpart,
  runTwoVersionAcceptance,
  runSessionScenario,
  buildReplay45Trace,
  replayFrameLog,
  verifyReplay45,
  verifyHeadlineScenarios,
} from '../src/sim.js';

// 浏览器/Node 都可读取的性能记录。
export const perfLines = [];

// 确定性伪随机（回放乱序用），避免每次测试结果漂移。
function mulberry32(seed) {
  let a = seed >>> 0;
  return function rand() {
    a |= 0;
    a = (a + 0x6d2b79f5) | 0;
    let t = Math.imul(a ^ (a >>> 15), 1 | a);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

function shuffle(array, rand) {
  const out = [...array];
  for (let i = out.length - 1; i > 0; i -= 1) {
    const j = Math.floor(rand() * (i + 1));
    [out[i], out[j]] = [out[j], out[i]];
  }
  return out;
}

// 故意保留的“旧实现”反例：只按段序号缓存，不区分版本。
// 仅用于回归对照，证明正确实现的版本命名空间是必要的。
class LegacyIndexOnlyReceiver {
  constructor() {
    this.byIndex = new Map();
    this.duplicateFrames = 0;
    this.rejectedFrames = 0;
  }
  beginVersion() {}
  ingest(frame) {
    if (!Number.isInteger(frame.i) || frame.i < 0 || frame.i >= frame.n) {
      this.rejectedFrames += 1;
      return { accepted: false, reason: 'INDEX_OUT_OF_RANGE' };
    }
    const existing = this.byIndex.get(frame.i);
    if (existing) {
      this.duplicateFrames += 1;
      return { accepted: true, duplicate: true, ack: { i: frame.i } };
    }
    this.byIndex.set(frame.i, frame.data.slice());
    return { accepted: true, duplicate: false, ack: { i: frame.i } };
  }
  checkpoint() {
    // 缺陷点：检查点只看全局序号缓存，完全忽略 versionId。
    const received = [...this.byIndex.keys()].sort((a, b) => a - b);
    const missing = [];
    for (let i = 0; i < 32; i += 1) if (!this.byIndex.has(i)) missing.push(i);
    return { versionId: 'legacy', total: 32, received, missing };
  }
  isComplete() {
    return this.byIndex.size === 32;
  }
  assembleText() {
    const parts = [];
    let len = 0;
    for (let i = 0; i < 32; i += 1) {
      const chunk = this.byIndex.get(i);
      if (!chunk) throw new Error(`legacy 缺段 ${i}`);
      parts.push(chunk);
      len += chunk.length;
    }
    const out = new Uint8Array(len);
    let off = 0;
    for (const p of parts) {
      out.set(p, off);
      off += p.length;
    }
    return new TextDecoder().decode(out);
  }
  uniqueBodyBytes() {
    let sum = 0;
    for (const c of this.byIndex.values()) sum += c.length;
    return sum;
  }
}

export function defineSuite(runner) {
  const test = runner.test.bind(runner);

  test('题面常量：每段 48 字节与全部总量数字', () => {
    assert.equal(CHUNK_SIZE, 48);
    assert.equal(CANONICAL_SEGMENT_COUNT, 32);
    assert.equal(CANONICAL_BODY_BYTES, 32 * 48);
    assert.equal(CANONICAL_BODY_BYTES, 1536);
    assert.equal(INCIDENT_EXTRA_BYTES, 1824);
    assert.equal(INCIDENT_EXTRA_SEGMENTS, 38);
    assert.equal(INCIDENT_EXTRA_SEGMENTS * CHUNK_SIZE, 1824);
    assert.equal(REPLAY45_SEGMENT_COUNT, 45);
    assert.equal(REPLAY45_BODY_BYTES, 45 * 48);
    assert.equal(REPLAY45_BODY_BYTES, 2160);
    assert.equal(TWO_VERSIONS_BUDGET_BYTES, 2 * 1536);
    assert.equal(TWO_VERSIONS_BUDGET_BYTES, 3072);
  });

  test('样本A：32 段且每段恰好 48 字节，逐段拼回等于原文', () => {
    assert.equal(SAMPLE_A_BLOCKS.length, 32);
    const plan = splitIntoSegments(SAMPLE_A_TEXT, CHUNK_SIZE);
    assert.equal(plan.segmentCount, 32);
    assert.equal(plan.totalBytes, 1536);
    for (const seg of plan.segments) assert.equal(seg.length, 48);
    const concat = new Uint8Array(plan.totalBytes);
    let off = 0;
    for (const seg of plan.segments) {
      concat.set(seg, off);
      off += seg.length;
    }
    assert.ok(bytesEqual(concat, utf8Bytes(SAMPLE_A_TEXT)), '字节级拼回必须等于原文 UTF-8');

    const receiver = new PreviewReceiver();
    receiver.beginVersion('sample-a', plan.segmentCount);
    plan.segments.forEach((data, i) => {
      const frame = encodeFrame({ versionId: 'sample-a', index: i, total: 32, data });
      const r = receiver.ingest(frame);
      assert.ok(r.accepted, `第 ${i} 段应被接收`);
    });
    assert.ok(receiver.isComplete('sample-a'));
    assert.equal(receiver.assembleText('sample-a'), SAMPLE_A_TEXT);
    assert.equal(receiver.uniqueBodyBytes('sample-a'), 1536);
  });

  test('样本B：32 段 1536 字节，正文与 A 完全不同', () => {
    assert.equal(SAMPLE_B_BLOCKS.length, 32);
    const plan = splitIntoSegments(SAMPLE_B_TEXT, CHUNK_SIZE);
    assert.equal(plan.segmentCount, 32);
    assert.equal(plan.totalBytes, 1536);
    for (const seg of plan.segments) assert.equal(seg.length, 48);
    assert.notEqual(SAMPLE_B_TEXT, SAMPLE_A_TEXT);
    const receiver = new PreviewReceiver();
    receiver.beginVersion('sample-b', 32);
    plan.segments.forEach((data, i) => {
      receiver.ingest(encodeFrame({ versionId: 'sample-b', index: i, total: 32, data }));
    });
    assert.equal(receiver.assembleText('sample-b'), SAMPLE_B_TEXT);
  });

  test('45 段样本：45 块 × 48 = 2160 字节', () => {
    assert.equal(SAMPLE_45_BLOCKS.length, 45);
    const plan = splitIntoSegments(SAMPLE_45_TEXT, CHUNK_SIZE);
    assert.equal(plan.segmentCount, 45);
    assert.equal(plan.totalBytes, 2160);
    for (const seg of plan.segments) assert.equal(seg.length, 48);
  });

  test('边界输入：空/47/48/49 字节与多字节字符跨段无损', () => {
    BOUNDARY_TEXTS.forEach(({ name, text, expectSegments, expectLastLen }) => {
      const plan = splitIntoSegments(text, CHUNK_SIZE);
      if (expectSegments !== null && expectSegments !== undefined) {
        assert.equal(plan.segmentCount, expectSegments, `${name} 段数`);
      }
      if (expectLastLen !== undefined) {
        assert.equal(plan.segments.at(-1).length, expectLastLen, `${name} 末段长度`);
      }
      // 字节拼接恒等于原文编码
      const concat = new Uint8Array(plan.totalBytes);
      let off = 0;
      for (const seg of plan.segments) {
        concat.set(seg, off);
        off += seg.length;
      }
      assert.ok(bytesEqual(concat, utf8Bytes(text)), `${name} 字节拼回`);

      const receiver = new PreviewReceiver();
      receiver.beginVersion(`boundary-${name}`, plan.segmentCount);
      plan.segments.forEach((data, i) => {
        receiver.ingest(encodeFrame({ versionId: `boundary-${name}`, index: i, total: plan.segmentCount, data }));
      });
      assert.ok(receiver.isComplete(`boundary-${name}`), `${name} 应完整`);
      assert.equal(receiver.assembleText(`boundary-${name}`), text, `${name} 文本还原`);
    });
  });

  test('接收端：同版重复帧去重，冲突重复不覆盖已存段', () => {
    const receiver = new PreviewReceiver();
    receiver.beginVersion('dup', 2);
    const f0 = encodeFrame({ versionId: 'dup', index: 0, total: 2, data: utf8Bytes('AAAA') });
    assert.ok(receiver.ingest(f0).accepted);
    const again = receiver.ingest(f0);
    assert.ok(again.accepted && again.duplicate);
    assert.equal(receiver.storedFrames, 1);
    assert.equal(receiver.duplicateFrames, 1);
    assert.equal(receiver.uniqueBodyBytes('dup'), 4);

    const conflicting = encodeFrame({ versionId: 'dup', index: 0, total: 2, data: utf8Bytes('BBBB') });
    const conflictResult = receiver.ingest(conflicting);
    assert.ok(conflictResult.duplicate && conflictResult.sameContent === false);
    receiver.ingest(encodeFrame({ versionId: 'dup', index: 1, total: 2, data: utf8Bytes('CCCC') }));
    assert.equal(receiver.assembleText('dup'), 'AAAACCCC', '冲突重复不得覆盖首次入库段');
  });

  test('接收端：校验和损坏帧被拒绝，正确重发后入库拼回', () => {
    const receiver = new PreviewReceiver();
    receiver.beginVersion('crc', 1);
    const good = encodeFrame({ versionId: 'crc', index: 0, total: 1, data: utf8Bytes('草稿') });
    const bad = encodeFrame({ versionId: 'crc', index: 0, total: 1, data: utf8Bytes('草稿') });
    bad.data[0] ^= 0xff; // 破坏载荷但保留旧校验和
    const rejected = receiver.ingest(bad);
    assert.equal(rejected.accepted, false);
    assert.equal(rejected.reason, 'BAD_CHECKSUM');
    assert.equal(receiver.rejectedFrames, 1);
    assert.equal(receiver.hasChunk('crc', 0), false);
    assert.ok(receiver.ingest(good).accepted);
    assert.ok(receiver.isComplete('crc'));
    assert.equal(receiver.assembleText('crc'), '草稿');
  });

  test('接收端：乱序到达的段按序号缓存并排序拼回', () => {
    const receiver = new PreviewReceiver();
    const plan = splitIntoSegments('abcdef', 2); // 3 段 ×2 字节
    receiver.beginVersion('ooo', 3);
    const frames = plan.segments.map((data, i) => encodeFrame({ versionId: 'ooo', index: i, total: 3, data }));
    [2, 0, 1].forEach((i) => receiver.ingest(frames[i]));
    assert.ok(receiver.isComplete('ooo'));
    assert.equal(receiver.assembleText('ooo'), 'abcdef');
    assert.deepEqual(receiver.checkpoint('ooo').received, [0, 1, 2]);
  });

  test('版本隔离单元：v1/v2 同序号段各自独立存储', () => {
    const receiver = new PreviewReceiver();
    receiver.beginVersion('v1', 1);
    receiver.beginVersion('v2', 1);
    receiver.ingest(encodeFrame({ versionId: 'v1', index: 0, total: 1, data: utf8Bytes('第一版正文') }));
    receiver.ingest(encodeFrame({ versionId: 'v2', index: 0, total: 1, data: utf8Bytes('第二版正文') }));
    assert.equal(receiver.assembleText('v1'), '第一版正文');
    assert.equal(receiver.assembleText('v2'), '第二版正文');
    assert.equal(receiver.allUniqueBodyBytes(), utf8Bytes('第一版正文').length + utf8Bytes('第二版正文').length);
    assert.deepEqual(receiver.versionIds().sort(), ['v1', 'v2']);
  });

  test('事故基线：朴素重传精确多传 1824 字节（70 帧 / 3360 B）', () => {
    const incident = runIncidentReplay();
    assert.equal(incident.framesSent, 70, '20+18+32 帧');
    assert.equal(incident.wireBodyBytes, 70 * 48);
    assert.equal(incident.wireBodyBytes, 3360);
    assert.equal(incident.extraWireBytes, INCIDENT_EXTRA_BYTES);
    assert.equal(incident.matchesIncidentNumber, true);
    assert.deepEqual(incident.breakMilestones, [20, 38]);
    assert.equal(incident.interruptions, 2);
    assert.equal(incident.duplicateFrames, 38, '18+20 个重复确认帧');
    assert.equal(incident.storedFrames, 32);
    assert.equal(incident.uniqueBodyAtReceiver, 1536);
    assert.ok(incident.complete && incident.roundTripOk);
    assert.equal(incident.reassembled, SAMPLE_A_TEXT);
  });

  test('检查点续传：A 在确认 12 段后中断，恢复从 #12 补齐 20 段', () => {
    const scenario = runSessionScenario({ versionId: 'cp12', text: SAMPLE_A_TEXT, breaks: [12] });
    const s = scenario.summary;
    assert.deepEqual(scenario.breakMilestones, [12]);
    assert.equal(s.interruptions, 1);
    assert.equal(s.framesSent, 32);
    assert.equal(s.wireBodyBytes, 1536);
    assert.equal(s.extraWireBytes, 0);
    assert.equal(s.uniqueAcceptedBodyBytes, 1536);
    assert.ok(s.roundTripOk);
    assert.equal(s.legRecords[0].cursor, 0);
    assert.equal(s.legRecords[1].cursor, 12);
    const interrupted = s.reassembled ? scenario.driver.events.find((e) => e.type === 'interrupted') : null;
    assert.ok(interrupted, '应有 interrupted 事件');
    assert.equal(interrupted.afterAckEvents, 12);
    assert.deepEqual(interrupted.nextMissing.slice(0, 3), [12, 13, 14]);
  });

  test('检查点续传：中断点 27（靠近末尾）恢复只补 5 段', () => {
    const scenario = runSessionScenario({ versionId: 'cp27', text: SAMPLE_A_TEXT, breaks: [27] });
    const s = scenario.summary;
    assert.deepEqual(scenario.breakMilestones, [27]);
    assert.equal(s.framesSent, 32);
    assert.equal(s.wireBodyBytes, 1536);
    assert.equal(s.extraWireBytes, 0);
    assert.ok(s.roundTripOk);
    assert.equal(s.legRecords[1].cursor, 27);
  });

  test('多次中断 [20,26]：检查点策略三段链路仍只发 32 帧零增量', () => {
    const s = runCheckpointCounterpart();
    assert.equal(s.strategy, 'checkpoint');
    assert.equal(s.interruptions, 2);
    assert.equal(s.framesSent, 32);
    assert.equal(s.wireBodyBytes, 1536);
    assert.equal(s.extraWireBytes, 0);
    assert.ok(s.roundTripOk);
    assert.deepEqual(s.legRecords.map((l) => l.cursor), [0, 20, 26]);
  });

  test('损坏恢复：第 3 段首次校验失败，NAK 重发后原文一致', () => {
    const scenario = runSessionScenario({
      versionId: 'corrupt-demo',
      text: SAMPLE_A_TEXT,
      breaks: [],
      corruptKeys: ['corrupt-demo#3'],
    });
    const s = scenario.summary;
    assert.equal(scenario.driver.link.corruptionsApplied.length, 1);
    assert.equal(s.retransmissions, 1);
    assert.equal(s.rejectedFrames, 1);
    assert.equal(s.framesSent, 33); // 32 + 1 次重发
    assert.equal(s.wireBodyBytes, 33 * 48);
    assert.equal(s.uniqueAcceptedBodyBytes, 1536);
    assert.ok(s.roundTripOk);
    assert.equal(s.reassembled, SAMPLE_A_TEXT);
  });

  test('两版本验收：成功传输正文总量 3072 = 两份原文，且隔离正确', () => {
    const two = runTwoVersionAcceptance();
    assert.ok(two.pass, 'pass 应为 true');
    assert.equal(two.totalUniqueBodyBytes, TWO_VERSIONS_BUDGET_BYTES);
    assert.equal(two.totalWireBodyBytes, TWO_VERSIONS_BUDGET_BYTES);
    assert.ok(two.withinBudget && two.atMostTwoOriginals);
    assert.ok(two.isolationOk);
    assert.equal(two.versions['draft-v1'].framesSent, 32);
    assert.equal(two.versions['draft-v1'].interruptions, 1);
    assert.equal(two.versions['draft-v2'].framesSent, 32);
    assert.equal(two.versions['draft-v2'].interruptions, 1);
    assert.equal(two.versions['draft-v1'].reassembled, SAMPLE_A_TEXT);
    assert.equal(two.versions['draft-v2'].reassembled, SAMPLE_B_TEXT);
    const report = two.namespaceReport;
    assert.equal(report.length, 2);
    assert.deepEqual(report[0].chunkIndices, Array.from({ length: 32 }, (_, i) => i));
    assert.deepEqual(report[1].chunkIndices, Array.from({ length: 32 }, (_, i) => i));
  });

  test('反例对照：旧的“仅按序号缓存”接收端会把 v1 同序段用于 v2', () => {
    const legacy = new LegacyIndexOnlyReceiver();
    const v1 = runSessionScenario({ receiver: legacy, versionId: 'legacy-v1', text: SAMPLE_A_TEXT, breaks: [12] });
    assert.ok(v1.summary.roundTripOk, '旧接收端在单版场景下可拼回 A');
    const v2 = runSessionScenario({ receiver: legacy, versionId: 'legacy-v2', text: SAMPLE_B_TEXT, breaks: [27] });
    // 旧 checkpoint 无视版本：v2 认为 32 个序号都已由 v1 填满，一帧不发。
    assert.equal(v2.summary.framesSent, 0);
    assert.equal(v2.summary.roundTripOk, false);
    assert.equal(v2.summary.reassembled, SAMPLE_A_TEXT, 'v2 被 v1 同序段污染');
    assert.notEqual(v2.summary.reassembled, SAMPLE_B_TEXT);
  });

  test('45 段回放：录制事件流恰好 45 帧 + 1 中断标记并完整拼回', () => {
    const r = verifyReplay45();
    assert.ok(r.pass);
    assert.equal(r.frameEntries, 45);
    assert.equal(r.breakEntries, 1);
    assert.equal(r.wireBodyBytes, REPLAY45_BODY_BYTES);
    assert.equal(r.uniqueBodyBytes, REPLAY45_BODY_BYTES);
    assert.equal(r.rejected, 0);
    assert.ok(r.complete && r.roundTripOk);
  });

  test('45 段检查点会话：确认 20 段后中断，恢复补齐 25 段', () => {
    const scenario = runSessionScenario({ versionId: 'r45-cp', text: SAMPLE_45_TEXT, breaks: [20] });
    const s = scenario.summary;
    assert.deepEqual(scenario.breakMilestones, [20]);
    assert.equal(s.framesSent, 45);
    assert.equal(s.wireBodyBytes, 2160);
    assert.equal(s.extraWireBytes, 0);
    assert.equal(s.legRecords[1].cursor, 20);
    assert.ok(s.roundTripOk);
    assert.equal(s.reassembled, SAMPLE_45_TEXT);
  });

  test('45 段对抗回放：乱序 + 5 重复 + 2 损坏，纠正后仍还原', () => {
    const trace = buildReplay45Trace();
    const rand = mulberry32(20261209);
    const shuffled = shuffle(trace.frames, rand);
    // 选两个帧制造校验和损坏（保留旧 cksum）。
    const corruptIdx = [7, 30];
    for (const i of corruptIdx) {
      const f = shuffled.find((frame) => frame.i === i);
      f.data[0] ^= 0xff;
    }
    const receiver = new PreviewReceiver();
    receiver.beginVersion('replay-45', 45);
    for (const frame of shuffled) receiver.ingest(frame);
    // 损坏的两段用原始段重新编码 Correct 帧补发。
    for (const i of corruptIdx) {
      const good = encodeFrame({ versionId: 'replay-45', index: i, total: 45, data: trace.plan.segments[i] });
      const r = receiver.ingest(good);
      assert.ok(r.accepted, `损坏段 #${i} 纠正后应入库`);
    }
    // 额外回放 5 个已存在帧（重复投递）。
    for (const i of [0, 11, 22, 33, 44]) receiver.ingest(trace.frames[i]);

    assert.equal(receiver.rejectedFrames, 2);
    assert.equal(receiver.duplicateFrames, 5);
    assert.equal(receiver.storedFrames, 45);
    assert.ok(receiver.isComplete('replay-45'));
    assert.equal(receiver.uniqueBodyBytes('replay-45'), 2160);
    assert.equal(receiver.assembleText('replay-45'), SAMPLE_45_TEXT);
  });

  test('一键核验入口 verifyHeadlineScenarios 四个场景全部通过', () => {
    const h = verifyHeadlineScenarios();
    assert.ok(h.incident.pass, `incident: ${JSON.stringify(h.incident)}`);
    assert.ok(h.checkpointCounterpart.pass);
    assert.ok(h.twoVersion.pass, `twoVersion: ${JSON.stringify(h.twoVersion)}`);
    assert.ok(h.replay45.pass);
  });

  test('性能：约 1 MiB 中文草稿的切分+接收+拼回在宽松阈值内', () => {
    const bigText = '性'.repeat(360000); // 1,080,000 UTF-8 字节
    const started = Date.now();
    const plan = splitIntoSegments(bigText, CHUNK_SIZE);
    const receiver = new PreviewReceiver();
    receiver.beginVersion('perf', plan.segmentCount);
    for (let i = 0; i < plan.segments.length; i += 1) {
      receiver.ingest(encodeFrame({ versionId: 'perf', index: i, total: plan.segmentCount, data: plan.segments[i] }));
    }
    const restored = receiver.assembleText('perf');
    const ms = Date.now() - started;
    assert.equal(plan.totalBytes, 1_080_000);
    assert.equal(restored, bigText);
    assert.ok(ms < 5000, `全链路耗时 ${ms}ms 超过宽松阈值 5000ms`);
    const mibPerSec = plan.totalBytes / 1024 / 1024 / (ms / 1000);
    perfLines.push(
      `[perf] 1,080,000 B 中文草稿 / ${plan.segmentCount} 段：切分+校验+入库+拼回 ${ms} ms，约 ${mibPerSec.toFixed(1)} MiB/s（阈值 5000 ms）`,
    );
  });
}
