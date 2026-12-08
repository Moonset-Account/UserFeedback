// 前端核心性能 / 规模自检（Node 直接运行：node scripts/perf.js）。
// 只验证前端同构核心的吞吐与“每更新 O(1)、传输不随历史放大”的性质。

import { generateScenario } from '../src/scenario.js';
import { IngestTracker } from '../src/tracker.js';
import { WireMeter } from '../src/meter.js';
import { READING_SIZE } from '../src/codec.js';

const nowMs = () => (typeof performance !== 'undefined' && performance.now ? performance.now() : Date.now());

function benchmarkN(N) {
  // 场景生成（含 16 字节编码）单独计时，不计入接收吞吐。
  const tGen0 = nowMs();
  const scenario = generateScenario({ updates: N, renumberAt: 0 });
  const genMs = nowMs() - tGen0;

  const tracker = new IngestTracker();
  const meter = new WireMeter();

  // 预热（小量）后正式计时接收路径（解码 + CRC + 严格序号 + 状态追加）。
  const warm = generateScenario({ updates: 200, renumberAt: 0 });
  const warmTracker = new IngestTracker();
  for (const u of warm.updates) warmTracker.ingestFrame(u.frame);

  const t0 = nowMs();
  for (const u of scenario.updates) {
    meter.receive(u.frame, { index: u.index });
    tracker.ingestFrame(u.frame, { updateIndex: u.index });
  }
  const ingestMs = nowMs() - t0;

  const perRecordUs = (ingestMs * 1000) / N;
  const throughput = N / (ingestMs / 1000);
  const ok = tracker.accepted === N && meter.bytes === N * READING_SIZE
    && tracker.current.lastSeq === N
    && scenario.updates.every((u) => u.frame.length === READING_SIZE);

  return { N, genMs: genMs.toFixed(1), ingestMs: ingestMs.toFixed(1), perRecordUs: perRecordUs.toFixed(2), throughput: Math.round(throughput), ok };
}

console.log('性能 / 规模自检（合成读数，每条 16 B；接收路径含解码 + CRC16 + 严格序号）');
console.log('N(更新数) | 生成ms | 接收ms | µs/条 | 条/秒 | 字节核验');
let allOk = true;
for (const N of [1_000, 10_000, 100_000]) {
  const r = benchmarkN(N);
  allOk = allOk && r.ok;
  console.log(
    `${String(r.N).padStart(7)} | ${String(r.genMs).padStart(6)} | ${String(r.ingestMs).padStart(6)} | ${String(r.perRecordUs).padStart(6)} | ${String(r.throughput).padStart(7)} | ${r.ok ? 'OK' : 'FAIL'}`,
  );
}

// 关键不变量：10 万次更新的总传输 = 100000*16 = 1,600,000 B，
// 且每个更新帧都是 16 B —— 传输量只随“新增读数”线性增长，与历史长度无关。
const big = generateScenario({ updates: 100_000, renumberAt: 50_000 });
const totalIncremental = big.updates.reduce((s, u) => s + u.frame.length, 0);
console.log(`\n100,000 更新（50,000+50,000 换号）增量总传输 = ${totalIncremental} B（期望 ${100_000 * 16} B）`);
console.log(`题面 32 场景对照：增量 512 B vs 快照 4352 B；45 场景：增量 720 B vs 快照 8464 B`);

if (!allOk || totalIncremental !== 1_600_000) {
  console.error('性能/规模自检失败');
  process.exit(1);
}
console.log('性能/规模自检通过 ✅（数值为当前机器实测，仅作性能验证，不作跨机器阈值承诺）');
