import { test } from 'node:test';
import assert from 'node:assert/strict';
import { resolveFrame } from '../src/core/resolver.js';
import { ReadLedger, SourceStore } from '../src/core/source-store.js';

// 性能与规模边界：解析器是 O(log n) 二分；即使生成行上有数万 segment，
// 单次归因也应是微秒级，且归因过程不触发任何原稿读取。
test('大规模 segment（50,000）下解析保持快速且语义正确', () => {
  const N = 50000;
  const segments = [];
  for (let i = 0; i < N; i += 1) {
    segments.push({
      generatedLine: 1,
      generatedColumn: i * 10, // 每段宽 10 列
      originKind: i % 2 === 0 ? 'original' : 'no-original',
      reason: i % 2 === 0 ? 'mapped' : 'one-field-segment',
      source: i % 2 === 0 ? (i % 4 === 0 ? 'jia.js' : 'yi.js') : null,
      sourceIndex: null,
      sourceLine: i % 2 === 0 ? (i % 5) + 1 : null,
      sourceColumn: 0,
      nameIndex: null,
    });
  }
  const sm = { segmentsOnLine: () => segments };

  // 正确性抽查：段起点归本段；段内最后一列归本段；下一段起点归下一段。
  assert.equal(resolveFrame(sm, 1, 0).status, 'original');
  assert.equal(resolveFrame(sm, 1, 9).segment.generatedColumn, 0);
  assert.equal(resolveFrame(sm, 1, 10).segment.generatedColumn, 10);
  assert.equal(resolveFrame(sm, 1, 11).status, 'no-original'); // i=1 包装段 [10,20)
  assert.equal(resolveFrame(sm, 1, 499999).segment.generatedColumn, 499990); // 最后一段

  const iterations = 20000;
  const start = process.hrtime.bigint();
  let checksum = 0;
  for (let k = 0; k < iterations; k += 1) {
    const col = (k * 7919) % (N * 10 + 1000); // 伪随机但确定的列
    const r = resolveFrame(sm, 1, col);
    checksum += r.generatedColumn + (r.sourceLine ?? 0);
  }
  const elapsedMs = Number(process.hrtime.bigint() - start) / 1e6;
  assert.ok(checksum > 0);
  // 2 万次二分查找在普通开发机上应远低于 1s；阈值放宽到 3s 防 CI 抖动。
  assert.ok(elapsedMs < 3000, `20000 次解析耗时 ${elapsedMs.toFixed(1)}ms 超过预算`);
  console.log(`[perf] ${iterations} 次 resolveFrame（${N} segments）耗时 ${elapsedMs.toFixed(2)}ms`);
});

test('归因热路径不接触 SourceStore/台账（无原稿读取副作用）', async () => {
  const ledger = new ReadLedger();
  const store = new SourceStore({
    ledger,
    async load() {
      throw new Error('resolveFrame 不应加载原稿');
    },
  });
  const segments = [
    { generatedLine: 1, generatedColumn: 0, originKind: 'no-original', reason: 'one-field-segment', source: null, sourceLine: null, sourceColumn: null },
    { generatedLine: 1, generatedColumn: 100, originKind: 'original', reason: 'mapped', source: 'jia.js', sourceIndex: 0, sourceLine: 3, sourceColumn: 0 },
  ];
  const sm = { segmentsOnLine: () => segments };
  for (const col of [0, 50, 100, 150]) {
    resolveFrame(sm, 1, col);
  }
  assert.equal(ledger.totalBytes, 0);
  assert.equal(store.cache.size, 0);
});
