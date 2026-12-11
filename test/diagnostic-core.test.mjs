import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import {
  BUILDS,
  LOCATION_BUDGET,
  REPLAY_FIXTURE,
  reportKey,
} from '../shared/fixture-constants.mjs';
import {
  indexMaps,
  replayBatch,
  auditLocationBytes,
  planMapLoads,
  attributeIsolated,
  normalizeLocationMap,
} from '../shared/diagnostic-core.mjs';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const readJson = (rel) => JSON.parse(fs.readFileSync(path.join(ROOT, rel), 'utf8'));

const fixture = readJson('internal/fixtures/reports-37.json');
const records = fixture.records;
const mapDocs = BUILDS.map((b) => readJson(path.join('internal/maps', b.mapFile)));
// 实际磁盘字节（与 HTTP Content-Length / arrayBuffer 一致：文件无尾换行）。
const mapBytes = BUILDS.map((b) => fs.statSync(path.join(ROOT, 'internal/maps', b.mapFile)).size);
const loadedMaps = mapDocs.map((doc, i) => ({ ...doc, bytes: mapBytes[i] }));
const mapIndex = indexMaps(loadedMaps);

const key = (fp, entry, line) => reportKey({ fp, entry, line });
const uniqueAttr = (result, fp, entry, line) =>
  result.uniqueAttributions.find((u) => reportKey(u.report) === key(fp, entry, line))?.attribution;

test('夹具规模：37 条记录、16 唯一三元组、21 重复投递，且叙事顺序成立', () => {
  assert.equal(records.length, REPLAY_FIXTURE.totalRecords);
  assert.equal(fixture.totalRecords, 37);
  const result = replayBatch({ records, mapIndex });
  assert.equal(result.uniqueCount, REPLAY_FIXTURE.uniqueTriples);
  assert.equal(result.duplicateDeliveries, REPLAY_FIXTURE.duplicateDeliveries);
  const firstB = records.findIndex((r) => key(r.fp, r.entry, r.line) === key(BUILDS[1].fp, 'thumb-worker/renderThumbnail', 42));
  const firstA = records.findIndex((r) => key(r.fp, r.entry, r.line) === key(BUILDS[0].fp, 'thumb-worker/renderThumbnail', 42));
  assert.ok(firstB >= 0 && firstA > firstB, `B@${firstB} 应早于 A@${firstA}`);
  assert.equal(fixture.narrative.firstBWorker42Index, firstB);
  assert.equal(fixture.narrative.firstAWorker42Index, firstA);
});

test('正确模式：37 条到达记录逐条按自身指纹归属，零串版', () => {
  const result = replayBatch({ records, mapIndex, mode: 'fingerprint-isolated' });
  assert.equal(result.invalid.length, 0);
  assert.equal(result.summary.uniqueResolved, 16);
  assert.equal(result.summary.uniqueUnresolved, 0);
  assert.equal(result.summary.crossVersion.length, 0);
  for (const a of result.arrivals) {
    assert.ok(a.valid);
    assert.equal(a.attribution.resolved, true, `#${a.index} ${JSON.stringify(a.report)}`);
    assert.equal(a.attribution.crossVersion, false);
    assert.equal(a.attribution.mapFp, a.report.fp);
  }
  assert.deepEqual(result.summary.byFp[BUILDS[0].fp].draftIds, ['DRAFT-JIA']);
  assert.deepEqual(result.summary.byFp[BUILDS[1].fp].draftIds, ['DRAFT-YI']);
});

test('Headline 不串版：A/B 同入口同行 42 分别定位原稿甲:7 与原稿乙:11', () => {
  const result = replayBatch({ records, mapIndex });
  const aw = uniqueAttr(result, BUILDS[0].fp, 'thumb-worker/renderThumbnail', 42);
  const bw = uniqueAttr(result, BUILDS[1].fp, 'thumb-worker/renderThumbnail', 42);
  assert.match(aw.message, /DRAFT-JIA/);
  assert.equal(aw.draftId, 'DRAFT-JIA');
  assert.equal(aw.draftFile, 'jia.txt');
  assert.equal(aw.draftLine, 7);
  assert.equal(bw.draftId, 'DRAFT-YI');
  assert.equal(bw.draftFile, 'yi.txt');
  assert.equal(bw.draftLine, 11);
  assert.notEqual(aw.draftLine, bw.draftLine);
});

test('主线程同名动作与 worker 入口被完整入口键区分（同为 42 行也不混淆）', () => {
  const result = replayBatch({ records, mapIndex });
  const am = uniqueAttr(result, BUILDS[0].fp, 'main/renderThumbnail', 42);
  const bm = uniqueAttr(result, BUILDS[1].fp, 'main/renderThumbnail', 42);
  const aw = uniqueAttr(result, BUILDS[0].fp, 'thumb-worker/renderThumbnail', 42);
  assert.equal(am.draftId, 'DRAFT-JIA');
  assert.equal(am.draftLine, 33);
  assert.equal(bm.draftId, 'DRAFT-YI');
  assert.equal(bm.draftLine, 47);
  // 同一构建内，worker 与 main 的 42 行映射到不同稿内行。
  assert.notEqual(am.draftLine, aw.draftLine);
});

test('乱序不影响归属：反转/洗牌输入后唯一归属结果一致', () => {
  const correct = replayBatch({ records, mapIndex });
  const shuffled = [...records].reverse();
  const reversed = replayBatch({ records: shuffled, mapIndex });
  const snap = (r) => r.uniqueAttributions
    .map((u) => `${u.report.fp}|${u.report.entry}|${u.report.line}->${u.attribution.draftId}:${u.attribution.draftLine}`)
    .sort();
  assert.deepEqual(snap(reversed), snap(correct));
  // 到达顺序变化后，重复标记仍按“同一三元组首次出现”计算。
  assert.equal(reversed.uniqueCount, 16);
});

test('重复投递去重：同一三元组的多条记录共享分组，deliveryOrdinal 递增', () => {
  const result = replayBatch({ records, mapIndex });
  const awArrivals = result.arrivals.filter((a) => a.valid && key(a.report.fp, a.report.entry, a.report.line) === key(BUILDS[0].fp, 'thumb-worker/renderThumbnail', 42));
  assert.equal(awArrivals.length, 5);
  assert.deepEqual(awArrivals.map((a) => a.deliveryOrdinal), [1, 2, 3, 4, 5]);
  assert.equal(awArrivals[0].isDuplicate, false);
  assert.ok(awArrivals.slice(1).every((a) => a.isDuplicate));
});

test('加载计划只包含报告中出现的指纹（恰好 A、B 两个）', () => {
  assert.deepEqual(planMapLoads(records), [BUILDS[0].fp, BUILDS[1].fp]);
  const onlyA = planMapLoads([{ fp: BUILDS[0].fp, entry: 'e', line: 1 }]);
  assert.deepEqual(onlyA, [BUILDS[0].fp]);
});

test('字节预算：实际两份资料合计 ≤2048，每份 ≤1024', () => {
  const audit = auditLocationBytes(loadedMaps);
  assert.equal(audit.mapCount, 2);
  assert.ok(audit.perMap.every((m) => m.bytes <= LOCATION_BUDGET.perMapMaxBytes));
  assert.ok(audit.totalBytes <= LOCATION_BUDGET.totalMaxBytes);
  assert.equal(audit.withinBudget, true);
  assert.ok(audit.totalBytes > 0);
});

test('字节预算边界：两份恰好 1024 合计 2048 通过；再多 1 字节或第三份即失败', () => {
  const exact = auditLocationBytes([
    { fp: BUILDS[0].fp, bytes: 1024 },
    { fp: BUILDS[1].fp, bytes: 1024 },
  ]);
  assert.equal(exact.totalBytes, 2048);
  assert.equal(exact.withinBudget, true);

  const over = auditLocationBytes([
    { fp: BUILDS[0].fp, bytes: 1024 },
    { fp: BUILDS[1].fp, bytes: 1025 },
  ]);
  assert.equal(over.withinBudget, false);
  assert.ok(over.violations.some((v) => /单份/.test(v)));

  const totalOver = auditLocationBytes([
    { fp: 'x', bytes: 1024 }, { fp: 'y', bytes: 1024 }, { fp: 'z', bytes: 1 },
  ]);
  assert.equal(totalOver.withinBudget, false);
  assert.ok(totalOver.violations.some((v) => /合计/.test(v)));
});

test('错误对照模式（最新版兜底）确实产生 8 个唯一串版，A worker#42 被误归乙:11', () => {
  const naive = replayBatch({ records, mapIndex, mode: 'latest-fallback', latestFp: BUILDS[1].fp });
  assert.equal(naive.summary.crossVersion.length, 8);
  const aw = uniqueAttr(naive, BUILDS[0].fp, 'thumb-worker/renderThumbnail', 42);
  assert.equal(aw.crossVersion, true);
  assert.equal(aw.draftId, 'DRAFT-YI');
  assert.equal(aw.draftLine, 11); // 正是题面描述的“把上一版本的错归给最新稿”
  // B 自身报告不受影响。
  const bw = uniqueAttr(naive, BUILDS[1].fp, 'thumb-worker/renderThumbnail', 42);
  assert.equal(bw.crossVersion, false);
  assert.equal(bw.draftId, 'DRAFT-YI');
});

test('边界：未知指纹不回退、未知行不猜测、畸形记录进 invalid', () => {
  const synthetic = indexMaps([
    normalizeLocationMap({ fp: 'fp-A', d: 'DRAFT-JIA', f: 'jia.txt', rows: [{ e: 'e1', l: 42, n: 7, s: 's' }] }, 100),
  ]);
  const unknownFp = attributeIsolated({ fp: 'fp-GHOST', entry: 'e1', line: 42 }, synthetic);
  assert.equal(unknownFp.status, 'unknown_fingerprint');
  assert.equal(unknownFp.resolved, false);
  const unknownLine = attributeIsolated({ fp: 'fp-A', entry: 'e1', line: 999 }, synthetic);
  assert.equal(unknownLine.status, 'unmapped_location');
  const batch = replayBatch({
    records: [
      { fp: 'fp-A', entry: 'e1', line: 42 },
      { fp: 'fp-A', entry: 'e1', line: 'not-a-line' },
      null,
      { fp: 'fp-A', entry: '', line: 1 },
    ],
    mapIndex: synthetic,
  });
  assert.equal(batch.total, 4);
  assert.equal(batch.validCount, 1);
  assert.equal(batch.invalid.length, 3);
  assert.equal(batch.uniqueCount, 1);
});

test('短键地图归一化与长键地图等价', () => {
  const short = normalizeLocationMap({ fp: 'f', d: 'D', f: 'x.txt', rows: [{ e: 'E', l: 3, n: 9, s: 'sym' }] });
  assert.equal(short.entries[0].entry, 'E');
  assert.equal(short.entries[0].draftLine, 9);
  const long = normalizeLocationMap({ fingerprint: 'f', draftId: 'D', draftFile: 'x.txt', entries: [{ entry: 'E', generatedLine: 3, draftLine: 9, symbol: 'sym' }] });
  assert.deepEqual(long.entries, short.entries);
});
