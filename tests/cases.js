// 核心测试用例（Node 测试运行器与浏览器 tests.html 共用）。
// 覆盖：16 字节编解码/CRC、题面 32 次正常回放、逐更新点前缀、代际隔离、
// 4352/512 与 45 次 720/8464 字节账、全部边界拒绝路径、快照洪泛回归、规模不变量。

import { assert, eq, deepEqual } from './harness.js';
import {
  READING_SIZE,
  encodeReading,
  decodeReading,
  concatBytes,
} from '../src/codec.js';
import { IngestTracker, checkInvariants, REJECT_REASON } from '../src/tracker.js';
import { WireMeter, totalFrameBytes, formatBytes } from '../src/meter.js';
import {
  generateScenario,
  PRESET_32,
  PRESET_45,
  buildIncrementalFrames,
  buildSnapshotFrames,
  buildByteCurves,
  expectedSnapshotBytes,
} from '../src/scenario.js';
import { buildBoundaryScript, runBoundaryScript, boundaryTotals } from '../src/boundary.js';

const enc = (gen, seq, value = 12.5, extra = {}) =>
  encodeReading({ gen, seq, tick: gen * 10000 + seq * 100, value, ...extra });

export function defineCoreTests(h) {
  /* ---------------- 16 字节帧编解码 ---------------- */

  h.test('CODEC-01 每条读数恰好 16 字节，字段小端往返一致', () => {
    const buf = encodeReading({ gen: 7, seq: 0x12345678, tick: 42, value: -3.5 });
    eq(buf.length, READING_SIZE, '帧长必须为 16');
    const dec = decodeReading(buf);
    assert(dec.ok, '结构可解码');
    eq(dec.gen, 7);
    eq(dec.seq, 0x12345678 >>> 0);
    eq(dec.tick, 42);
    assert(Math.abs(dec.value + 3.5) < 1e-6, 'float32 测量值往返');
    eq(dec.crcOk, true, '正确帧 CRC 应通过');
  });

  h.test('CODEC-02 翻转载荷或 CRC 字节都会被 CRC-16 识别', () => {
    const good = enc(1, 1, 20);
    const badPayload = new Uint8Array(good);
    badPayload[10] ^= 0x01;
    eq(decodeReading(badPayload).crcOk, false, '载荷篡改');

    const badCrc = new Uint8Array(good);
    badCrc[14] ^= 0xff;
    eq(decodeReading(badCrc).crcOk, false, 'CRC 字段篡改');

    const dec = decodeReading(good);
    eq(dec.crcCalc, crcOf(good), 'CRC 计算值稳定');
  });

  h.test('CODEC-03 不足 16 字节的缓冲返回 short-frame', () => {
    eq(decodeReading(new Uint8Array(15)).ok, false);
    eq(decodeReading(new Uint8Array(0)).ok, false);
    eq(decodeReading(enc(1, 1), 1).ok, false, '偏移后不足一条');
  });

  /* ---------------- 题面 32 次正常回放 ---------------- */

  h.test('SCENARIO-32 32 次增量回放：32 条全部连续接受、0 拒绝、收 512 B', () => {
    const scenario = generateScenario(PRESET_32);
    eq(scenario.updates.length, 32);
    eq(scenario.renumberAt, 16);

    const tracker = new IngestTracker();
    const meter = new WireMeter();
    for (const u of scenario.updates) {
      meter.receive(u.frame, { index: u.index });
      const report = tracker.ingestFrame(u.frame, { updateIndex: u.index });
      eq(report.acceptedCount, 1, `更新 #${u.index} 应接受 1 条`);
      eq(report.results[0].rejection, undefined, `更新 #${u.index} 不应有拒绝`);
    }

    const state = tracker.getState();
    eq(state.accepted, 32);
    eq(state.rejections.length, 0);
    eq(meter.bytes, 512, '链路口径总接收 = 32×16');
    eq(state.acceptedBytes, 512, '新增读数字节 = 32×16');
    eq(meter.bytes, state.acceptedBytes, '无丢包时两口径相等');
  });

  h.test('GENERATION-01 半程换号：G1=1..16 封存，G2=1..16 为当前代', () => {
    const scenario = generateScenario(PRESET_32);
    const tracker = new IngestTracker();
    for (const u of scenario.updates) tracker.ingestFrame(u.frame, { updateIndex: u.index });
    const state = tracker.getState();

    deepEqual(state.switches, [{ from: 1, to: 2, atUpdate: 17 }]);
    eq(state.currentGenId, 2);
    eq(state.lineages.length, 2);

    const g1 = state.lineages[0];
    const g2 = state.lineages[1];
    eq(g1.gen, 1);
    eq(g1.closed, true, '旧代换号后必须封存');
    eq(g1.readings.length, 16);
    eq(g1.lastSeq, 16);
    deepEqual(g1.readings.map((r) => r.seq), range(1, 16));

    eq(g2.gen, 2);
    eq(g2.closed, false);
    eq(g2.readings.length, 16);
    eq(g2.lastSeq, 16);
    deepEqual(g2.readings.map((r) => r.seq), range(1, 16));

    assert(g1.readings.every((r) => r.gen === 1), 'G1 表内不得有 G2 记录');
    assert(g2.readings.every((r) => r.gen === 2), 'G2 主表内不得混入 G1 尾数');
  });

  h.test('DISPLAY-01 每个更新点：当前代完整序列恰为该代期望前缀', () => {
    const scenario = generateScenario(PRESET_32);
    const tracker = new IngestTracker();
    for (const u of scenario.updates) {
      tracker.ingestFrame(u.frame, { updateIndex: u.index });
      const s = tracker.getState();
      const expectedLen = u.index <= 16 ? u.index : u.index - 16;
      eq(s.currentGenId, u.gen, `#${u.index} 当前代应为 G${u.gen}`);
      eq(s.current.readings.length, expectedLen, `#${u.index} 当前代序列长度`);
      deepEqual(
        s.current.readings.map((r) => r.seq),
        range(1, expectedLen),
        `#${u.index} 当前代序号前缀`,
      );
      assert(
        s.current.readings.every((r) => r.gen === u.gen),
        `#${u.index} 主表不得含其他代记录`,
      );
    }
  });

  h.test('ACCOUNT-32 题面数字复现：增量 512 B；全序列快照 4352 B / 272 条', () => {
    const scenario = generateScenario(PRESET_32);
    const inc = buildIncrementalFrames(scenario);
    const snap = buildSnapshotFrames(scenario);
    const curves = buildByteCurves(scenario);

    eq(totalFrameBytes(inc), 512);
    eq(inc.every((f) => f.size === READING_SIZE), true, '每个增量帧恒为 16 B');

    eq(totalFrameBytes(snap), 4352, '题面记录的页面接收字节');
    eq(snap.reduce((sum, f) => sum + f.recordCount, 0), 272);
    eq(expectedSnapshotBytes(16, 32), 4352);

    eq(curves[15].snapshotBytes, 16 * (16 * 17) / 2, '第 16 点旧代前缀累计 2176 B');
    eq(curves[16].snapshotDelta, 16, '换号后首个快照帧只含新代 seq=1');
    eq(curves[31].incrementalBytes, 512);
    eq(curves[31].snapshotBytes, 4352);
  });

  h.test('ACCOUNT-45 45 次更新：增量 720 B 不放大；快照对照 8464 B', () => {
    const s45 = generateScenario(PRESET_45);
    eq(s45.updates.length, 45);
    eq(s45.renumberAt, 22);

    const inc = buildIncrementalFrames(s45);
    eq(totalFrameBytes(inc), 720, '45 × 16');
    eq(inc.every((f) => f.size === 16), true, '单更新载荷不随历史增长');

    const snap = buildSnapshotFrames(s45);
    eq(totalFrameBytes(snap), 8464);
    eq(expectedSnapshotBytes(22, 45), 8464);
    // 22·23/2 + 23·24/2 = 253 + 276 = 529 条
    eq(snap.reduce((sum, f) => sum + f.recordCount, 0), 529);
  });

  h.test('SCALE 参数化 N=1..1000：增量永远 16N 且每帧 16 B', () => {
    for (const N of [1, 2, 3, 15, 16, 17, 31, 32, 45, 100, 500, 1000]) {
      const s = generateScenario({ updates: N });
      const inc = buildIncrementalFrames(s);
      eq(totalFrameBytes(inc), N * READING_SIZE, `N=${N} 增量总字节`);
      assert(inc.every((f) => f.size === READING_SIZE), `N=${N} 每帧都是 16 B`);
      const snap = buildSnapshotFrames(s);
      eq(totalFrameBytes(snap), expectedSnapshotBytes(s.renumberAt, N), `N=${N} 快照公式`);
    }
  });

  h.test('METER WireMeter 累计帧字节与曲线序列', () => {
    const m = new WireMeter();
    m.receive(new Uint8Array(16), { index: 1 });
    m.receive(new Uint8Array(32), { index: 2 });
    eq(m.bytes, 48);
    eq(m.frames, 2);
    eq(m.series[1].delta, 32);
    eq(m.series[1].bytes, 48);
    eq(formatBytes(512), '512 B');
    eq(formatBytes(2048), '2.00 KB');
  });

  /* ---------------- 边界条件脚本（浏览器同一脚本） ---------------- */

  h.test('BOUNDARY 18 步脚本：每步实际结果与预期完全一致', () => {
    const script = buildBoundaryScript();
    const totals = boundaryTotals(script);
    eq(script.length, 18);
    eq(totals.wireBytes, 303, '实发字节 = 18×16 + 16(批量第二条) − 1(15B 坏帧)');
    eq(totals.expectedAccepted, 11);
    eq(totals.expectedRejections, 8);

    const tracker = new IngestTracker();
    const reports = runBoundaryScript(tracker, script);
    eq(reports.length, 18);
    for (const r of reports) {
      assert(
        r.matched,
        `步骤 ${r.step.id}「${r.step.title}」不符：acceptedΔ=${r.acceptedDelta}，reasons=${JSON.stringify(r.reasons)}`,
      );
    }

    const state = tracker.getState();
    eq(state.accepted, 11);
    eq(state.rejections.length, 8);
    deepEqual(state.switches, [{ from: 1, to: 2, atUpdate: 7 }]);
    eq(state.currentGenId, 2);
    deepEqual(state.current.readings.map((r) => r.seq), range(1, 7), '最终 G2 完整序列 1..7');

    const g1 = state.lineages.find((l) => l.gen === 1);
    deepEqual(g1.readings.map((r) => r.seq), range(1, 5), 'G1 封存序列恰为 1..5');

    const stale = state.rejections.find((r) => r.reason === REJECT_REASON.STALE_GENERATION);
    assert(stale, '必须记录 stale-generation');
    eq(stale.updateIndex, 8);
  });

  /* ---------------- 逐条边界规则 ---------------- */

  h.test('RULE 重复序号拒绝且不推进游标', () => {
    const t = new IngestTracker();
    t.ingestFrame(enc(9, 1), { updateIndex: 1 });
    t.ingestFrame(enc(9, 2), { updateIndex: 2 });
    const r = t.ingestFrame(enc(9, 2), { updateIndex: 3 });
    eq(r.acceptedCount, 0);
    eq(r.results[0].rejection.reason, REJECT_REASON.DUPLICATE);
    eq(t.current.lastSeq, 2);
    eq(t.accepted, 2);
  });

  h.test('RULE 跳号拒绝、缺口补齐后恢复连续', () => {
    const t = new IngestTracker();
    t.ingestFrame(enc(9, 1));
    t.ingestFrame(enc(9, 2));
    const gap = t.ingestFrame(enc(9, 4));
    eq(gap.results[0].rejection.reason, REJECT_REASON.GAP);
    eq(t.current.lastSeq, 2, '跳号不得推进游标');
    const fill = t.ingestFrame(enc(9, 3));
    eq(fill.acceptedCount, 1);
    const next = t.ingestFrame(enc(9, 4));
    eq(next.acceptedCount, 1, '补齐后原“跳号”序号可正常接收');
    eq(t.current.lastSeq, 4);
  });

  h.test('RULE 序号回退判定 out-of-order', () => {
    const t = new IngestTracker();
    for (const s of [1, 2, 3]) t.ingestFrame(enc(10, s));
    const r = t.ingestFrame(enc(10, 2));
    eq(r.results[0].rejection.reason, REJECT_REASON.OUT_OF_ORDER);
    eq(t.current.lastSeq, 3);
  });

  h.test('RULE 换号后旧代迟到尾数按 stale-generation 拒绝且不进任何序列', () => {
    const t = new IngestTracker();
    t.ingestFrame(enc(1, 1));
    t.ingestFrame(enc(1, 2));
    t.ingestFrame(enc(2, 1)); // 重新编号
    const stale = t.ingestFrame(enc(1, 3)); // 旧代“尾数”迟到
    eq(stale.results[0].rejection.reason, REJECT_REASON.STALE_GENERATION);
    eq(t.currentGenId, 2);
    deepEqual(t.current.readings.map((r) => r.seq), [1]);
    eq(t.lineages.get(1).readings.length, 2, '旧代封存序列不被迟到帧追加');
  });

  h.test('RULE 非法长度帧整帧拒绝且状态不变', () => {
    for (const len of [0, 1, 15, 17, 31, 33]) {
      const t = new IngestTracker();
      t.ingestFrame(enc(1, 1));
      const before = t.accepted;
      const r = t.ingestFrame(new Uint8Array(len));
      eq(r.frameOk, false, `长度 ${len} frameOk=false`);
      eq(r.results[0].rejection.reason, REJECT_REASON.MALFORMED_LENGTH, `长度 ${len}`);
      eq(t.accepted, before, `长度 ${len} 不改变接受数`);
      eq(t.current.lastSeq, 1, `长度 ${len} 不推进游标`);
    }
  });

  h.test('RULE 批量帧按 16 字节逐条连续处理', () => {
    const t = new IngestTracker();
    const batch = concatBytes([enc(5, 1), enc(5, 2), enc(5, 3)]);
    eq(batch.length, 48);
    const r = t.ingestFrame(batch);
    eq(r.acceptedCount, 3);
    eq(t.current.readings.length, 3);

    const t2 = new IngestTracker();
    const r2 = t2.ingestFrame(concatBytes([enc(6, 1), enc(6, 3)]));
    eq(r2.acceptedCount, 1);
    eq(r2.results[1].rejection.reason, REJECT_REASON.GAP);
    eq(t2.current.lastSeq, 1);
  });

  h.test('RULE 新一代首条不是 seq=1 时拒绝且当前代不变', () => {
    const t = new IngestTracker();
    t.ingestFrame(enc(1, 1));
    const bad = t.ingestFrame(enc(2, 2));
    eq(bad.results[0].rejection.reason, REJECT_REASON.BAD_START);
    eq(t.currentGenId, 1);
    const good = t.ingestFrame(enc(2, 1));
    eq(good.accepted, true);
    eq(t.currentGenId, 2);
  });

  h.test('REGRESSION 把 4352 B 快照帧灌入严格页面：仅 32 条新读数接受，240 条重发记录被拒', () => {
    const scenario = generateScenario(PRESET_32);
    const snaps = buildSnapshotFrames(scenario);
    const t = new IngestTracker();
    let fedRecords = 0;
    for (const f of snaps) {
      fedRecords += f.recordCount;
      t.ingestFrame(f.frame, { updateIndex: f.updateIndex });
    }
    eq(fedRecords, 272, '快照帧共含 272 条记录 = 4352/16');
    eq(t.accepted, 32, '严格页面只承认 32 条新增读数');
    eq(t.rejections.length, 240);
    const counts = t.rejections.reduce((m, r) => {
      m[r.reason] = (m[r.reason] || 0) + 1;
      return m;
    }, {});
    eq(counts.duplicate, 30, '每代每更新重发上一条尾号 → 15×2 重复');
    eq(counts['out-of-order'], 210, '更早前缀按回退拒绝');
    deepEqual(t.switches, [{ from: 1, to: 2, atUpdate: 17 }]);
  });

  h.test('INVARIANT 32 场景终态通过全部结构不变量检查', () => {
    const scenario = generateScenario(PRESET_32);
    const t = new IngestTracker();
    for (const u of scenario.updates) t.ingestFrame(u.frame);
    const checks = checkInvariants(t.getState());
    const bad = checks.filter((c) => !c.ok);
    eq(bad.length, 0, JSON.stringify(bad));
  });

  h.test('SCALE-CORE 20,000 条连续读数：全部接受、字节线性、不变量成立', () => {
    const N = 20000;
    const scenario = generateScenario({ updates: N, renumberAt: 0 });
    const t = new IngestTracker();
    const m = new WireMeter();
    for (const u of scenario.updates) {
      m.receive(u.frame);
      t.ingestFrame(u.frame);
    }
    eq(t.accepted, N);
    eq(m.bytes, N * READING_SIZE);
    eq(t.current.lastSeq, N);
    const bad = checkInvariants(t.getState()).filter((c) => !c.ok);
    eq(bad.length, 0, JSON.stringify(bad));
  });
}

function range(from, to) {
  const out = [];
  for (let i = from; i <= to; i += 1) out.push(i);
  return out;
}

function crcOf(buf) {
  // 复用导出的 CRC：通过 decode 的 crcCalc 间接断言已在上面完成；
  // 这里直接重新计算前 14 字节。
  // （保留此辅助以让 CODEC-02 的断言语义清晰。）
  // eslint-disable-next-line no-undef
  return crc16Local(buf);
}

// 本地再实现一份 CRC 作为交叉校验（与 codec 实现独立书写的同算法）。
function crc16Local(bytes) {
  let crc = 0xffff;
  for (let i = 0; i < 14; i += 1) {
    crc ^= bytes[i] << 8;
    for (let j = 0; j < 8; j += 1) {
      crc = (crc & 0x8000) ? ((crc << 1) ^ 0x1021) & 0xffff : (crc << 1) & 0xffff;
    }
  }
  return crc;
}
