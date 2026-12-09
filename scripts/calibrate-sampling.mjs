// scripts/calibrate-sampling.mjs
// 标定 sampleMarkGeometry 的单标记耗时，辅助把 SAMPLE_ITERATIONS 调到题面基线 ~4ms。
// 用法：node scripts/calibrate-sampling.mjs [iterations] [rounds]
import { planMarks, sampleMarkGeometry, SAMPLE_ITERATIONS } from '../js/geometry.js';

const iterations = Number(process.argv[2] ?? SAMPLE_ITERATIONS);
const rounds = Number(process.argv[3] ?? 20);

const { path, marks } = planMarks(37, { originX: 110, originY: 96, scaleX: 6, scaleY: 5 });

// 预热（JIT）
for (let i = 0; i < 3; i += 1) sampleMarkGeometry(marks[i], path, iterations);

const samples = [];
let sink = 0;
const t0 = performance.now();
for (let r = 0; r < rounds; r += 1) {
  const start = performance.now();
  sink += sampleMarkGeometry(marks[r % marks.length], path, iterations).checksum;
  samples.push(performance.now() - start);
}
const total = performance.now() - t0;
samples.sort((a, b) => a - b);
const avg = samples.reduce((a, b) => a + b, 0) / samples.length;
const median = samples[Math.floor(samples.length / 2)];
const p90 = samples[Math.floor(samples.length * 0.9)];

console.log(JSON.stringify({
  iterations,
  rounds,
  avgMs: Number(avg.toFixed(3)),
  medianMs: Number(median.toFixed(3)),
  p90Ms: Number(p90.toFixed(3)),
  totalMs: Number(total.toFixed(1)),
  targetMs: 4,
  checksumSink: sink | 0,
}, null, 2));

// 反推达到 ~4ms 所需迭代数（线性外推，仅供调参参考）
console.log(`建议 SAMPLE_ITERATIONS ≈ ${Math.round(iterations * 4 / avg)}`);
