#!/usr/bin/env node
/**
 * bench.mjs —— 合并规划 + 抽取的性能基准（纯 Node，合成输入）。
 * 运行：node scripts/bench.mjs   （或 npm run bench）
 * 规模：题面 32 点/4 簇；10,000 点/100 簇；50,000 点/500 簇。
 * 每个规模都全量逐字节核对片段，并断言 读取数=簇数、流量=覆盖字节。
 */

import { buildLayout, CLUSTER_SIZES, CLUSTER_GAP_BYTES } from '../src/layout.js';
import { createSyntheticPcm, bytesEqual, referenceFragment } from '../src/synthetic.js';
import { planReadRanges, loadAudition, MemoryRangeReader } from '../src/audition.js';

const scales = [
  { label: '题面 32 点 / 4 簇', sizes: CLUSTER_SIZES, gap: CLUSTER_GAP_BYTES },
  { label: '10,000 点 / 100 簇', sizes: Array(100).fill(100), gap: 96 },
  { label: '50,000 点 / 500 簇', sizes: Array(500).fill(100), gap: 96 },
];

function ms() {
  // process.hrtime.bigint() 单位为纳秒，除以 1e6 得到带小数的毫秒。
  return Number(process.hrtime.bigint()) / 1_000_000;
}

let failures = 0;
console.log('规模'.padEnd(26), '点数'.padStart(7), '读取'.padStart(6), '覆盖B'.padStart(10), '规划ms'.padStart(10), '抽取ms'.padStart(10), '校验'.padStart(10));
console.log('-'.repeat(92));

for (const scale of scales) {
  const layout = buildLayout({ sizes: scale.sizes, gapBytes: scale.gap });
  const pcm = createSyntheticPcm(layout.totalBytes);

  const t0 = ms();
  const plan = planReadRanges(layout.points);
  const planMs = ms() - t0;

  const t1 = ms();
  const result = await loadAudition(layout.points, new MemoryRangeReader(pcm));
  const loadMs = ms() - t1;

  let mismatches = 0;
  for (const p of layout.points) {
    if (!bytesEqual(result.fragments[p.seq], referenceFragment(pcm, p, 384))) mismatches += 1;
  }
  const ok =
    mismatches === 0 &&
    result.stats.reads === layout.clusterCount &&
    result.stats.bytesTransferred === layout.coveredBytes &&
    planMs < 2000 &&
    loadMs < 10000;
  if (!ok) failures += 1;

  console.log(
    scale.label.padEnd(26),
    String(layout.pointCount).padStart(7),
    String(result.stats.reads).padStart(6),
    String(layout.coveredBytes).padStart(10),
    planMs.toFixed(2).padStart(10),
    loadMs.toFixed(2).padStart(10),
    (ok ? `OK ${layout.pointCount}/${layout.pointCount}` : `FAIL m=${mismatches}`).padStart(10),
  );
  console.log(
    `    区间字节合计=${result.stats.plannedBytes} 实际传输=${result.stats.bytesTransferred} ` +
      `（上限/覆盖=${layout.coveredBytes}）；PCM 缓冲=${layout.totalBytes}B`,
  );
}

console.log('-'.repeat(92));
if (failures > 0) {
  console.error(`BENCH FAILED: ${failures} scale(s) failed`);
  process.exitCode = 1;
} else {
  console.log('BENCH OK: 所有规模读取数=簇数、流量=覆盖字节、片段逐字节正确。');
}
