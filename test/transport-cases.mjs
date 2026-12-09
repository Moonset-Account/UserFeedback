// 共享测试用例：浏览器 tests/browser-tests.js 与 Node test/ 复用同一套断言。
// 只依赖注入的端口工厂，不引用 Node 专属 API。

import { CHUNK_SIZE, MAX_TOTAL, MIN_TOTAL, makeBatch, mulberry32 } from '../src/data.js';
import { ChunkReceiver, ChunkSender, PEAK_BUDGET_BYTES } from '../src/flow.js';
import { Reassembler } from '../src/reassembler.js';

export function assert(cond, message) {
  if (!cond) throw new Error(message);
}

function assertEqual(actual, expected, message) {
  if (actual !== expected) {
    throw new Error(`${message}：期望 ${expected}，实际 ${actual}`);
  }
}

/** 轮询等待条件成立，超时则抛错（浏览器与 Node 通用）。 */
function waitFor(condition, timeoutMs = 2000) {
  return new Promise((resolve, reject) => {
    const start = performance.now();
    const tick = () => {
      try {
        if (condition()) return resolve();
      } catch (err) {
        return reject(err);
      }
      if (performance.now() - start > timeoutMs) {
        return reject(new Error(`等待条件超时（${timeoutMs}ms）`));
      }
      setTimeout(tick, 5);
    };
    tick();
  });
}

/** 跑一次完整双端口传输，返回 {sender, receiver, reassembler, result}。 */
async function runTransport(total, { retransmitRate = 0.5, seed = 7, makePorts } = {}) {
  const batch = makeBatch(total, seed);
  const { sendPorts, recvPorts } = makePorts();
  const reassembler = new Reassembler(total);
  const rng = mulberry32(seed * 131 + 17);

  let completed;
  const completePromise = new Promise((resolve) => {
    completed = resolve;
  });

  const receiver = new ChunkReceiver(recvPorts, reassembler, {
    grantDelayMs: { A: 0, B: 5 },
    onComplete: completed,
  });
  const sender = new ChunkSender(batch, sendPorts, {
    retransmitRate,
    rng,
    onDrain: () => {},
  });

  receiver.start();
  sender.start();
  const result = await completePromise;
  return { batch, sender, receiver, reassembler, result };
}

export const cases = [
  {
    name: '重组器：乱序输入按原序号输出，重复序号只保留一次',
    async run() {
      const total = 25;
      const batch = makeBatch(total, 3);
      const r = new Reassembler(total);
      // 乱序收入
      for (let i = total - 1; i >= 0; i--) {
        assert(r.accept(batch[i].seq, batch[i].payload), '首次收入应返回 true');
      }
      // 重传副本全部被丢弃
      let dupCount = 0;
      for (const chunk of batch.slice(0, 5)) {
        if (!r.accept(chunk.seq, chunk.payload)) dupCount += 1;
      }
      assertEqual(dupCount, 5, '5 个重传副本都应被识别为重复');
      assertEqual(r.receivedUnique, total, '去重后唯一块数');
      assertEqual(r.duplicates.length, 5, '重复记录数');

      const ordered = r.orderedChunks();
      for (let i = 0; i < total; i++) {
        assertEqual(ordered[i].seq, i + 1, '输出序号必须严格 1..N');
      }
      const verify = r.verify(batch);
      assert(verify.byteOk, '重组字节必须与来源逐字节一致');
      assertEqual(verify.bytes, total * CHUNK_SIZE, '完整内容字节数');
    },
  },
  {
    name: '重组器：按 4 块分组，末组不足 4 块也要保留',
    async run() {
      for (const total of [24, 25, 26, 27, 37]) {
        const r = new Reassembler(total);
        for (const chunk of makeBatch(total, total)) r.accept(chunk.seq, chunk.payload);
        const groups = r.groups();
        const expectedGroups = Math.ceil(total / 4);
        assertEqual(groups.length, expectedGroups, `total=${total} 组数`);
        const last = groups[groups.length - 1];
        assertEqual(last.length, total % 4 === 0 ? 4 : total % 4, `total=${total} 末组块数`);
        const flat = groups.flat();
        assertEqual(flat.length, total, '分组展开后块数不变');
        flat.forEach((c, i) => assertEqual(c.seq, i + 1, '组内及跨组序号连续'));
      }
    },
  },
  {
    name: '重组器：非法序号与非法正文长度被拒绝',
    async run() {
      const r = new Reassembler(24);
      let threw = 0;
      try { r.accept(0, new Uint8Array(CHUNK_SIZE)); } catch { threw += 1; }
      try { r.accept(25, new Uint8Array(CHUNK_SIZE)); } catch { threw += 1; }
      try { r.accept(1, new Uint8Array(10)); } catch { threw += 1; }
      assertEqual(threw, 3, '三种非法输入都必须抛错');
    },
  },
  {
    name: '边界：24 块（最小批次，可被 4 整除）完整重组且峰值 ≤ 16KiB',
    async run(makePorts) {
      const { batch, sender, receiver, reassembler, result } =
        await runTransport(MIN_TOTAL, { seed: 11, makePorts });
      assertEqual(result.accepted, MIN_TOTAL, '首次收入块数');
      assert(receiver.complete, '两端口 EOS 且到齐后完成');
      const verify = reassembler.verify(batch);
      assert(verify.byteOk, '字节一致');
      assert(sender.stats().withinBudget, '峰值必须在 16KiB 预算内');
      assertEqual(sender.stats().peakInflightBytes, PEAK_BUDGET_BYTES, '窗口应打满 16KiB');
    },
  },
  {
    name: '边界：37 块（最大批次，末组仅 1 块）完整重组',
    async run(makePorts) {
      const { batch, reassembler, sender, result } =
        await runTransport(MAX_TOTAL, { seed: 23, makePorts });
      assertEqual(result.accepted, MAX_TOTAL, '首次收入块数');
      const groups = reassembler.groups();
      assertEqual(groups.length, 10, '37 块共 10 组');
      assertEqual(groups[9].length, 1, '末组只有 1 块');
      assertEqual(groups[9][0].seq, 37, '末组那块序号为 37');
      assert(reassembler.verify(batch).byteOk, '字节一致');
      assert(sender.stats().withinBudget, '峰值在预算内');
    },
  },
  {
    name: '边界：25/26 块末组分别为 1/2 块（覆盖不足 4 块的末组）',
    async run(makePorts) {
      for (const [total, lastLen] of [[25, 1], [26, 2]]) {
        const { reassembler } = await runTransport(total, { seed: total, makePorts });
        const groups = reassembler.groups();
        assertEqual(groups.at(-1).length, lastLen, `total=${total} 末组长度`);
      }
    },
  },
  {
    name: '流控：重传副本被去重，唯一内容仍完整且不额外占用窗口',
    async run(makePorts) {
      const { sender, receiver, reassembler, result, batch } =
        await runTransport(28, { retransmitRate: 0.8, seed: 41, makePorts });
      assert(result.duplicates > 0, '高重传率下应当出现重复副本');
      assertEqual(result.duplicates, sender.stats().retransmitted, '重传数与去重数一致');
      assertEqual(reassembler.receivedUnique, 28, '去重后仍是 28 个唯一块');
      assert(reassembler.verify(batch).byteOk, '重复不影响最终字节');
      assert(sender.stats().withinBudget, '重传不放大窗口');
    },
  },
  {
    name: '流控：整个传输过程每一刻在途合计 ≤ 4 块 / 16KiB',
    async run(makePorts) {
      const total = 30;
      const batch = makeBatch(total, 5);
      const { sendPorts, recvPorts } = makePorts();
      const reassembler = new Reassembler(total);
      let resolveDone;
      const done = new Promise((r) => { resolveDone = r; });
      const sender = new ChunkSender(batch, sendPorts, {
        retransmitRate: 0.6,
        rng: mulberry32(99),
      });
      const receiver = new ChunkReceiver(recvPorts, reassembler, { onComplete: resolveDone });

      // 高频采样 + 发送/grant 后直接断言
      const samples = [];
      const sampler = setInterval(() => samples.push(sender.inflightChunks), 0);
      receiver.start();
      sender.start();
      await done;
      clearInterval(sampler);
      const maxSampled = Math.max(0, ...samples);
      assert(maxSampled <= 4, `采样峰值 ${maxSampled} 不得超过 4 块`);
      assert(sender.peakInflightChunks <= 4, '记账峰值不得超过 4 块');
      assertEqual(sender.peakInflightBytes, PEAK_BUDGET_BYTES, '峰值字节 = 16KiB');
      assert(receiver.complete, '正常完成');
    },
  },
  {
    name: '题面前提复现：无流控一次性发 24 块会堆出 ~96KiB（超过 16KiB 预算）',
    async run(makePorts) {
      const total = 24;
      const batch = makeBatch(total, 5);
      const { sendPorts, recvPorts } = makePorts();
      const reassembler = new Reassembler(total);

      let resolveDone;
      const done = new Promise((r) => { resolveDone = r; });
      const receiver = new ChunkReceiver(recvPorts, reassembler, {
        initialCredit: 12, // 每口 12 = 不设实际限制，模拟“无流控”
        onComplete: resolveDone,
      });
      const sender = new ChunkSender(batch, sendPorts, { initialCredit: 12 });
      receiver.start();
      sender.start();
      await done;
      assertEqual(sender.peakInflightChunks, 24, '无流控时 24 块全部在途');
      assertEqual(sender.peakInflightBytes, 24 * CHUNK_SIZE, '在途约 96KiB');
      assert(sender.peakInflightBytes > PEAK_BUDGET_BYTES, '96KiB 必然超过 16KiB 预算');
    },
  },
  {
    name: '时序：B 口 grant 晚 5ms，对端先看到较大编号（跨口乱序到达）',
    async run(makePorts) {
      const total = 24;
      const batch = makeBatch(total, 2);
      const { sendPorts, recvPorts } = makePorts();
      const reassembler = new Reassembler(total);
      const arrivals = [];
      let resolveDone;
      const done = new Promise((r) => { resolveDone = r; });
      const receiver = new ChunkReceiver(recvPorts, reassembler, {
        grantDelayMs: { A: 0, B: 5 },
        onProgress: (e) => { if (e.type === 'accepted') arrivals.push(e.seq); },
        onComplete: resolveDone,
      });
      const sender = new ChunkSender(batch, sendPorts, { retransmitRate: 0 });
      receiver.start();
      sender.start();
      await done;
      // A 口（奇）grant 立即返回，A 口后续块比受 5ms 阻塞的 B 口更早到达：
      // 到达序列必然不是严格升序——存在“先看到较大编号”的相邻逆序。
      const hasInversion = arrivals.some((seq, i) => i > 0 && seq < arrivals[i - 1]);
      assert(hasInversion, `到达序列应出现跨口逆序，实际: ${arrivals.join(',')}`);
      // 但最终呈现必须恢复原序号
      assert(reassembler.orderedChunks().every((c, i) => c.seq === i + 1), '最终顺序恢复');
    },
  },
  {
    name: '性能：37 块全链路在 2 秒内完成，重组/校验为毫秒级',
    async run(makePorts) {
      const t0 = performance.now();
      const { reassembler, batch } = await runTransport(37, { seed: 77, makePorts });
      const transportMs = performance.now() - t0;
      assert(transportMs < 2000, `传输耗时 ${transportMs.toFixed(1)}ms 应 < 2000ms`);

      const t1 = performance.now();
      for (let i = 0; i < 100; i++) {
        const bytes = reassembler.assemble();
        reassembler.verify(batch);
        if (bytes.length !== 37 * CHUNK_SIZE) throw new Error('组装长度错误');
      }
      const reassembleMs = performance.now() - t1;
      assert(reassembleMs < 500, `100 次重组+校验 ${reassembleMs.toFixed(1)}ms 应 < 500ms`);
    },
  },
  {
    name: '参数校验：批次超出 24..37 范围或非整数被拒绝',
    async run() {
      let threw = 0;
      for (const bad of [23, 38, 0, -1, 24.5]) {
        try { makeBatch(bad, 1); } catch { threw += 1; }
      }
      assertEqual(threw, 5, '5 个非法批次大小都必须抛错');
    },
  },
  {
    name: '数字核对：24 块=96KiB 前提、16KiB=4 块、24..37 末组长度与校验和',
    async run() {
      assertEqual(24 * CHUNK_SIZE, 96 * 1024, '24 块无流控在途应为 96KiB');
      assertEqual(PEAK_BUDGET_BYTES / CHUNK_SIZE, 4, '16KiB 预算恰好对应 4 块');
      const expectedLast = { 24: 4, 25: 1, 26: 2, 27: 3, 36: 4, 37: 1 };
      for (const [totalStr, lastLen] of Object.entries(expectedLast)) {
        const total = Number(totalStr);
        const batch = makeBatch(total, total);
        const r = new Reassembler(total);
        for (const c of batch) r.accept(c.seq, c.payload);
        const groups = r.groups();
        assertEqual(groups.at(-1).length, lastLen, `total=${total} 末组长度`);
        const verify = r.verify(batch);
        assert(verify.byteOk, `total=${total} 逐字节一致`);
        assert(/^[0-9a-f]{8}$/.test(verify.checksum), 'FNV-1a 为 8 位十六进制');
        assertEqual(verify.bytes, total * CHUNK_SIZE, `total=${total} 总字节`);
      }
    },
  },
  {
    name: '边界：某端口本就无块时也能独立发出 EOS 并正常结束',
    async run(makePorts) {
      // 只保留奇数序号：B 口（偶）队列天然为空，必须立即 EOS，不得挂死。
      const full = makeBatch(24, 31);
      const oddOnly = full.filter((c) => c.seq % 2 === 1);
      const { sendPorts, recvPorts } = makePorts();
      const reassembler = new Reassembler(24);
      const receiver = new ChunkReceiver(recvPorts, reassembler);
      const sender = new ChunkSender(oddOnly, sendPorts, { retransmitRate: 0.3, rng: mulberry32(5) });
      receiver.start();
      sender.start();
      // 等待异步消息链排空（空 B 口 EOS 应最先到达，A 口 12 块随后逐块流转）
      await waitFor(() => receiver.eos.A && receiver.eos.B && reassembler.receivedUnique === 12, 1000);
      assert(receiver.eos.A && receiver.eos.B, '两口 EOS 都应到达（B 口为空也发）');
      assertEqual(reassembler.receivedUnique, 12, '仅 12 个奇数块被收入');
      assert(sender.stats().withinBudget, '仍在 16KiB 预算内');
      assert(sender.stats().eosSent, '发送端两口 EOS 均已发出');
    },
  },
];

/** 简易测试运行器（浏览器与 Node 通用）。 */
export async function runAll(makePorts, log) {
  let passed = 0;
  const failures = [];
  for (const c of cases) {
    try {
      await c.run(makePorts);
      passed += 1;
      log('pass', c.name, null);
    } catch (err) {
      failures.push({ name: c.name, message: err.message });
      log('fail', c.name, err.message);
    }
  }
  return { passed, failed: failures.length, total: cases.length, failures };
}
