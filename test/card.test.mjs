import { test } from 'node:test';
import assert from 'node:assert/strict';
import { buildPublicCard, buildBuggyComparison, attachInternalSnippet, unitLabelForSource } from '../src/core/card.js';
import { resolveFrame } from '../src/core/resolver.js';
import { SourceStore, ReadLedger } from '../src/core/source-store.js';
import { loadShippedSourceMap } from './helpers.mjs';

test('无原稿卡片：文案明确、不带位置、不声明读取原稿', async () => {
  const sm = await loadShippedSourceMap();
  const resolution = resolveFrame(sm, 1, 373);
  const card = buildPublicCard({ frame: { generatedLine: 1, generatedColumn: 373, scenario: 'wrap-guard' }, resolution });
  assert.equal(card.cardKind, 'no-original');
  assert.equal(card.title, '无原稿');
  assert.equal(card.originalLocation, null);
  assert.equal(card.sourceRead, false);
  assert.equal(card.noOriginalRange.start, 352);
  assert.equal(card.noOriginalRange.end, 404);
  assert.match(card.message, /借用前一条业务语句/);
});

test('原稿卡片：准确指向甲/乙单元行', async () => {
  const sm = await loadShippedSourceMap();
  const cases = [
    [170, 'jia.js', 3, '甲单元'],
    [272, 'jia.js', 4, '甲单元'],
    [220, 'yi.js', 3, '乙单元'],
    [331, 'yi.js', 4, '乙单元'],
  ];
  for (const [col, source, line, label] of cases) {
    const resolution = resolveFrame(sm, 1, col);
    const card = buildPublicCard({ frame: { generatedLine: 1, generatedColumn: col }, resolution });
    assert.equal(card.cardKind, 'original');
    assert.equal(card.originalLocation.text, `${source}:${line}`);
    assert.equal(card.originalLocation.unitLabel, label);
    assert.equal(card.unit.bytes, 128);
    assert.equal(card.sourceRead, false);
    assert.equal(unitLabelForSource(source).label, label);
  }
});

test('attachInternalSnippet 懒读取并挂摘录；无原稿卡不触发 store', async () => {
  const sm = await loadShippedSourceMap();
  const ledger = new ReadLedger();
  const store = new SourceStore({
    ledger,
    async load(source) {
      const { readDataText } = await import('./helpers.mjs');
      return readDataText(source);
    },
  });

  const resolution = resolveFrame(sm, 1, 170);
  const card = buildPublicCard({ frame: { generatedLine: 1, generatedColumn: 170 }, resolution });
  await attachInternalSnippet(card, store);
  assert.equal(card.sourceRead, true);
  assert.equal(card.snippet.line, 3);
  assert.match(card.snippet.text, /JIA_NEG/);
  assert.equal(ledger.totalBytes, 128);

  const noOriginResolution = resolveFrame(sm, 1, 373);
  const noCard = buildPublicCard({ frame: { generatedLine: 1, generatedColumn: 373 }, resolution: noOriginResolution });
  const before = ledger.totalBytes;
  const returned = await attachInternalSnippet(noCard, store);
  assert.equal(returned, noCard);
  assert.equal(noCard.sourceRead, false);
  assert.equal(ledger.totalBytes, before, '无原稿卡附加摘录不得读取原稿');
});

test('旧逻辑对照卡只在借用发生时 applicable', async () => {
  const sm = await loadShippedSourceMap();
  const borrowed = resolveFrame(sm, 1, 373);
  const { buggyBorrowLookup } = await import('../src/core/resolver.js');
  const buggy = buggyBorrowLookup(sm, 1, 373);
  const comparison = buildBuggyComparison({ frame: { generatedColumn: 373 }, buggy });
  assert.equal(comparison.applicable, true);
  assert.equal(comparison.wrongLocation, 'yi.js:4');
  assert.match(comparison.explanation, /旧逻辑/);
  assert.match(comparison.explanation, /借到了/);

  const fine = buggyBorrowLookup(sm, 1, 170);
  const comparisonFine = buildBuggyComparison({ frame: { generatedColumn: 170 }, buggy: fine });
  // 业务列上新旧一致，对照卡仍给出 wrongLocation（与正确位置相同），
  // 页面据此只在 status 为 borrowed 且与正确结果不同时标红。
  assert.equal(comparisonFine.applicable, true);
  assert.equal(comparisonFine.wrongLocation, 'jia.js:3');
  assert.ok(borrowed);
});
