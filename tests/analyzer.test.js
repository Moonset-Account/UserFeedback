// 核心逻辑测试（node --test，无任何外部依赖）。
// 运行：node --test tests/
import { test } from 'node:test';
import assert from 'node:assert/strict';

import { decodeVlq, decodeSegment } from '../shared/vlq.js';
import { parseMappings, locateGeneratedPoint, extractFunctionSymbolAt } from '../shared/sourcemap.js';
import {
  bucketOf,
  bucketsForInterval,
  canonicalPublicBytes,
  publicExportObject,
} from '../shared/buckets.js';
import { ReportAnalyzer } from '../shared/analyzer.js';

import { eveningSourceMap } from '../internal-site/data/evening-map.js';
import { morningSourceMap } from '../internal-site/data/morning-map.js';
import { eveningSource } from '../internal-site/data/evening-source.js';
import { morningSource } from '../internal-site/data/morning-source.js';
import {
  EVENING_POINT,
  MORNING_POINT,
  eveningSingleReport,
  morningReports,
  shuffledMorningReports,
  wholeIntervalReport,
  splitIntervalReports,
  boundaryReport,
  outsideBusyReport,
  malformedReports,
} from '../internal-site/data/synthetic-reports.js';

function newAnalyzer() {
  const a = new ReportAnalyzer();
  a.registerVersion('evening', {
    sourceMap: eveningSourceMap,
    sourceText: eveningSource,
  });
  a.registerVersion('morning', {
    sourceMap: morningSourceMap,
    sourceText: morningSource,
  });
  return a;
}

// ---------- VLQ / Source Map 基础 ----------

test('VLQ：题面首段 AAEA 解码为 [0,0,2,0]（0 基源行 2 -> 1 基第 3 行）', () => {
  assert.deepEqual(decodeSegment('AAEA'), [0, 0, 2, 0]);
  // E：数字 2，符号位为 0 -> +2；C -> +1。
  assert.equal(decodeVlq('E', 0).value, 2);
  assert.equal(decodeVlq('C', 0).value, 1);
});

test('两版 mappings 均可解析，首行均有映射段', () => {
  const e = parseMappings(eveningSourceMap.mappings);
  const m = parseMappings(morningSourceMap.mappings);
  assert.ok(e[0].length > 0);
  assert.ok(m[0].length > 0);
});

test('内网定位：晚刊 (1,19) -> reader.ts 第 3 行 foldInside', () => {
  const loc = locateGeneratedPoint(eveningSourceMap, EVENING_POINT);
  assert.equal(loc.source, 'reader.ts');
  assert.equal(loc.sourceLine, 3);
  assert.equal(extractFunctionSymbolAt(eveningSource, loc.sourceLine), 'foldInside');
});

test('内网定位：晨刊 (1,20) -> reader.ts 第 9 行 paintInside', () => {
  const loc = locateGeneratedPoint(morningSourceMap, MORNING_POINT);
  assert.equal(loc.source, 'reader.ts');
  assert.equal(loc.sourceLine, 9);
  assert.equal(extractFunctionSymbolAt(morningSource, loc.sourceLine), 'paintInside');
});

test('越界生成行/列抛错，不返回伪造定位', () => {
  assert.throws(() => locateGeneratedPoint(eveningSourceMap, { line: 99, column: 1 }));
  assert.throws(() => locateGeneratedPoint(eveningSourceMap, { line: 1, column: 0 }));
});

// ---------- 时间格 ----------

test('bucketOf 边界：10->格1，29.999->格2，30->格3，0->格0', () => {
  assert.equal(bucketOf(0), 0);
  assert.equal(bucketOf(10), 1);
  assert.equal(bucketOf(29.999), 2);
  assert.equal(bucketOf(30), 3);
});

test('bucketsForInterval：[10,30) 恰好覆盖格 1、2（半开语义）', () => {
  assert.deepEqual(bucketsForInterval(10, 30), [1, 2]);
  assert.deepEqual(bucketsForInterval(10, 11), [1]);
  assert.deepEqual(bucketsForInterval(0, 10), [0]);
});

test('非法区间被拒绝', () => {
  assert.throws(() => bucketsForInterval(20, 20));
  assert.throws(() => bucketsForInterval(30, 10));
  assert.throws(() => bucketsForInterval(-1, 10));
});

// ---------- 公开导出：数据最小化 + 字节稳定 ----------

test('公开导出只含白名单三字段，不含采样数/版本/源稿/函数名', () => {
  const a = newAnalyzer();
  a.ingestReport(eveningSingleReport);
  const pub = a.publicExport();
  assert.deepEqual(Object.keys(pub).sort(), ['bucketSizeMs', 'busyBuckets', 'schema']);
  assert.deepEqual(pub.busyBuckets, [1, 2]);
  const text = JSON.stringify(pub);
  for (const secret of ['sampleCount', '624', '622', 'reader.ts', 'foldInside', 'paintInside', 'evening', 'morning']) {
    assert.ok(!text.includes(secret), `公开导出意外包含内部资料: ${secret}`);
  }
});

test('整体区间 vs 细拆区间 vs 点采样：公开字节完全相同', () => {
  const a1 = newAnalyzer();
  a1.ingestReport(wholeIntervalReport);
  const bytesWhole = a1.publicBytes();

  const a2 = newAnalyzer();
  for (const r of splitIntervalReports) a2.ingestReport(r);
  const bytesSplit = a2.publicBytes();

  const a3 = newAnalyzer();
  a3.ingestReport(eveningSingleReport);
  const bytesPoints = a3.publicBytes();

  assert.deepEqual(Array.from(bytesSplit), Array.from(bytesWhole));
  assert.deepEqual(Array.from(bytesPoints), Array.from(bytesWhole));
});

test('晨刊拆细 + 乱序到达：公开字节与正常顺序完全相同', () => {
  const ordered = newAnalyzer();
  for (const r of morningReports) ordered.ingestReport(r);

  const shuffled = newAnalyzer();
  for (const r of shuffledMorningReports) shuffled.ingestReport(r);

  assert.deepEqual(Array.from(shuffled.publicBytes()), Array.from(ordered.publicBytes()));
  assert.deepEqual(shuffled.publicExport(), ordered.publicExport());
});

test('同一忙区在两版独立分析器上公开字节也相同', () => {
  const a = newAnalyzer();
  a.ingestReport(eveningSingleReport);
  const b = newAnalyzer();
  for (const r of shuffledMorningReports) b.ingestReport(r);
  assert.deepEqual(Array.from(a.publicBytes()), Array.from(b.publicBytes()));
});

// ---------- 幂等 / 去重 ----------

test('重放同一 reportId 返回 duplicate 且不改变繁忙格/统计', () => {
  const a = newAnalyzer();
  const first = a.ingestReport(eveningSingleReport);
  assert.equal(first.status, 'accepted');
  const before = Array.from(a.publicBytes());

  const again = a.ingestReport(eveningSingleReport);
  assert.equal(again.status, 'duplicate');
  assert.equal(again.changed, false);
  assert.deepEqual(Array.from(a.publicBytes()), before);
  assert.equal(a.stats.replayedReports, 1);
  assert.equal(a.stats.acceptedReports, 1);
});

test('每版定位资料每轮至多一份：internalLocations 每版恰好一个键对象', () => {
  const a = newAnalyzer();
  a.ingestReport(eveningSingleReport);
  for (const r of morningReports) a.ingestReport(r);
  // 再重放全部，确认重复批次不产生额外定位条目。
  a.ingestReport(eveningSingleReport);
  for (const r of morningReports) a.ingestReport(r);

  const loc = a.internalLocations();
  assert.deepEqual(Object.keys(loc).sort(), ['evening', 'morning']);
  assert.ok(Array.isArray(loc.evening.located) && loc.evening.located.length === 1);
  assert.ok(Array.isArray(loc.morning.located) && loc.morning.located.length === 1);
});

test('内网保留采样次数：晚刊 624、晨刊 622（题面 sampleCount）', () => {
  const a = newAnalyzer();
  a.ingestReport(eveningSingleReport);
  for (const r of morningReports) a.ingestReport(r);
  const loc = a.internalLocations();
  assert.equal(loc.evening.located[0].sampleCount, 624);
  assert.equal(loc.morning.located[0].sampleCount, 622);
});

// ---------- 版本隔离 / 关闭映射 ----------

test('关闭映射：旧版不回退到新版源稿，状态为 mapping-disabled 且零定位', () => {
  const a = newAnalyzer();
  a.ingestReport(eveningSingleReport);
  for (const r of morningReports) a.ingestReport(r);
  a.setMappingEnabled('evening', false);

  const loc = a.internalLocations();
  assert.equal(loc.evening.status, 'mapping-disabled');
  assert.deepEqual(loc.evening.located, []);
  // 晨刊仍正常定位到第 9 行，不受影响。
  assert.equal(loc.morning.status, 'located');
  assert.equal(loc.morning.located[0].sourceLine, 9);

  const serialized = JSON.stringify(loc.evening);
  for (const secret of ['reader.ts', 'foldInside', 'sourceLine', 'paintInside']) {
    assert.ok(!serialized.includes(secret), `禁用映射后仍泄露: ${secret}`);
  }
});

test('未注册映射的版本只回 source-map-unavailable，绝不借用其他版本 map', () => {
  const a = new ReportAnalyzer();
  a.registerVersion('evening', { sourceMap: eveningSourceMap, sourceText: eveningSource });
  a.registerVersion('morning', { sourceMap: null, sourceText: morningSource });
  a.ingestReport({
    reportId: 'm-no-map',
    version: 'morning',
    samples: [{ timeMs: 12, point: { ...MORNING_POINT } }],
  });
  const loc = a.internalLocations();
  assert.equal(loc.morning.status, 'source-map-unavailable');
  assert.deepEqual(loc.morning.located, []);
});

test('未知版本报告被拒绝，防止采样写入错误版本', () => {
  const a = newAnalyzer();
  assert.throws(() => a.ingestReport({ reportId: 'x', version: 'ghost', samples: [] }));
  assert.equal(a.stats.rejectedReports, 1);
});

// ---------- 边界与防御性输入 ----------

test('忙区边界：10ms 与 29.999ms 只占格 1、2；30ms 进入格 3', () => {
  const a = newAnalyzer();
  a.ingestReport(boundaryReport);
  assert.deepEqual(a.publicExport().busyBuckets, [1, 2]);

  a.ingestReport(outsideBusyReport);
  assert.deepEqual(a.publicExport().busyBuckets, [1, 2, 3]);
});

test('全部非法报告被拒收且不改变状态', () => {
  const a = newAnalyzer();
  const before = Array.from(canonicalPublicBytes([]));
  for (const { label, report } of malformedReports) {
    assert.throws(() => a.ingestReport(report), undefined, label);
  }
  assert.deepEqual(Array.from(a.publicBytes()), before);
  assert.equal(a.stats.acceptedReports, 0);
});

test('批次内重复采样保留计数；公开侧仍只见繁忙格、不见次数', () => {
  const a = newAnalyzer();
  const r = a.ingestReport({
    reportId: 'dup-in-batch',
    version: 'evening',
    samples: [
      { timeMs: 12, point: { ...EVENING_POINT } },
      { timeMs: 12, point: { ...EVENING_POINT } },
      { timeMs: 13, point: { ...EVENING_POINT } },
    ],
  });
  // 三条采样全部保留（内部计数需要），但公开只看到格 1 繁忙。
  assert.equal(r.samplesKept, 3);
  assert.deepEqual(a.publicExport().busyBuckets, [1]);
  const loc = a.internalLocations();
  assert.equal(loc.evening.located[0].sampleCount, 3);
  assert.ok(!JSON.stringify(a.publicExport()).includes('3'));
});

test('报告级幂等：相同 reportId 重放不重复累计采样数', () => {
  const a = newAnalyzer();
  const report = {
    reportId: 'idem-1',
    version: 'evening',
    samples: [
      { timeMs: 12, point: { ...EVENING_POINT } },
      { timeMs: 12, point: { ...EVENING_POINT } },
    ],
  };
  a.ingestReport(report);
  const again = a.ingestReport(report);
  assert.equal(again.status, 'duplicate');
  const loc = a.internalLocations();
  assert.equal(loc.evening.located[0].sampleCount, 2);
});

// ---------- 性能基线 ----------

test('性能：10 万条点采样摄入 + 公开导出在 500ms 内完成', () => {
  const a = newAnalyzer();
  const samples = [];
  for (let i = 0; i < 100_000; i += 1) {
    samples.push({ timeMs: 10 + (i % 20), point: { ...EVENING_POINT } });
  }
  const start = performance.now();
  a.ingestReport({ reportId: 'perf-1', version: 'evening', samples });
  const bytes = a.publicBytes();
  const elapsed = performance.now() - start;

  assert.deepEqual(a.publicExport().busyBuckets, [1, 2]);
  assert.ok(bytes.length > 0);
  assert.ok(elapsed < 500, `耗时 ${elapsed.toFixed(1)}ms 超过 500ms 基线`);
});
