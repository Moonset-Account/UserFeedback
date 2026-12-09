// Real regression tests for the legend merge / minimization pipeline.
// Run with: node --test tests/   (or `npm test`, which regenerates fixtures)
//
// All inputs are deterministic synthetic data from src/core/synthetic-fixtures.js.

import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, resolve } from 'node:path';

import { createLegendSet, createBoundarySet, createBuggyExport } from '../src/core/synthetic-fixtures.js';
import { mergeLegendFragments } from '../src/core/legend-merge.js';
import { verifyExportAgainstFragments, auditPrivatePaintRemoval, collectAllReferences } from '../src/core/verify-export.js';
import { parseSvg, walkElements, getAttr } from '../src/core/svg-parse.js';

const here = dirname(fileURLToPath(import.meta.url));
const root = resolve(here, '..');

function verifyDataset(dataset, label) {
  const merged = mergeLegendFragments(dataset.fragments, { name: `merged-${dataset.name}` });
  const verification = verifyExportAgainstFragments(merged.svg, dataset.fragments, { mode: 'merged' });
  const audit = auditPrivatePaintRemoval(merged.svg, merged);
  return { merged, verification, audit, label };
}

function countPaintElements(svg) {
  const parsed = parseSvg(svg);
  let n = 0;
  walkElements(parsed.root, (el) => {
    if (el.tag === 'linearGradient' || el.tag === 'radialGradient') n += 1;
  });
  return n;
}

function countOccurrences(haystack, needle) {
  return haystack.split(needle).length - 1;
}

test('32 份图例：合并后全部引用落点与原色一致，公开定义恰为 32，私有颜料移除 32', () => {
  const dataset = createLegendSet(32);
  assert.equal(dataset.fragments.length, 32);

  const { merged, verification, audit } = verifyDataset(dataset, '32');

  assert.equal(merged.totals.fragmentCount, 32);
  assert.equal(merged.totals.legendsWithResolvedReferences, 32, '每份图例都有实际引用');
  assert.equal(merged.totals.publicDefinitionCount, 32, '公开定义数 = 有实际引用的图例数');
  assert.equal(merged.totals.removedPrivateDefinitionCount, 32, '每份的 1 个私有颜料被移除，共 32');
  assert.equal(merged.totals.totalPublicReferences, 64, '每份 rect+circle 两个落点');
  assert.equal(merged.totals.resolvedReferences, 64);
  assert.equal(merged.totals.brokenReferenceCount, 0);
  assert.ok(merged.totals.invariantDefinitionBound);

  assert.equal(verification.ok, true, `核验应全部通过：${verification.checks.filter((c) => !c.ok).map((c) => c.name).join('; ')}`);
  assert.equal(verification.totals.totalReferenceChecks, 64);
  assert.equal(verification.totals.matchedReferenceChecks, 64);
  assert.equal(verification.totals.failedReferenceChecks, 0);
  assert.equal(verification.totals.crossColorLegendCount, 0, '不得出现色块串色');
  assert.equal(verification.totals.unresolvedReferenceCount, 0);
  assert.equal(verification.totals.duplicateIdCount, 0, '合并后文档内 id 全部唯一');
  assert.equal(verification.totals.paintDefinitionCount, 32);

  assert.equal(audit.ok, true);
  assert.equal(audit.removedCount, 32);
  assert.equal(audit.leakedCount, 0, '私有颜料描述不得出现在下载内容中');
  assert.equal(audit.actualDefinitionCount, 32);

  // Every per-legend row reports both reference landings color-correct.
  for (const legend of verification.legends) {
    assert.equal(legend.sourceReferenceCount, 2, `L${legend.index + 1} 应有 2 个源引用`);
    assert.equal(legend.allMatch, true, `L${legend.index + 1} 落点颜色必须保持原色`);
    for (const check of legend.referenceChecks) {
      assert.equal(check.landingId, `f${legend.index}-ink`, '引用必须落在本图例的命名空间 ink 上');
      assert.deepEqual(check.actualStops, check.expectedStops, '停点颜色逐档一致');
    }
  }

  // The literal private paint id/name must not survive anywhere in the download.
  assert.ok(!merged.svg.includes('ink-private'), '下载 SVG 文本中不得包含私有颜料名');
  assert.equal(countPaintElements(merged.svg), 32);
});

test('45 份图例：同一不变量成立（公开定义 ≤ 有实际引用图例数）', () => {
  const dataset32 = createLegendSet(32);
  const dataset45 = createLegendSet(45);
  assert.equal(dataset45.fragments.length, 45);

  // The 45 set is a stable prefix extension of the 32 set.
  for (let i = 0; i < 32; i += 1) {
    assert.equal(dataset45.fragments[i].expectedInkColor, dataset32.fragments[i].expectedInkColor);
  }

  const { merged, verification, audit } = verifyDataset(dataset45, '45');

  assert.equal(merged.totals.legendsWithResolvedReferences, 45);
  assert.equal(merged.totals.publicDefinitionCount, 45);
  assert.ok(merged.totals.publicDefinitionCount <= merged.totals.legendsWithResolvedReferences);
  assert.equal(merged.totals.removedPrivateDefinitionCount, 45);
  assert.equal(merged.totals.totalPublicReferences, 90);
  assert.equal(merged.totals.brokenReferenceCount, 0);
  assert.ok(merged.totals.invariantDefinitionBound);

  assert.equal(verification.ok, true, verification.checks.filter((c) => !c.ok).map((c) => c.name).join('; '));
  assert.equal(verification.totals.matchedReferenceChecks, 90);
  assert.equal(verification.totals.failedReferenceChecks, 0);
  assert.equal(verification.totals.crossColorLegendCount, 0);
  assert.equal(verification.totals.unresolvedReferenceCount, 0);
  assert.equal(audit.leakedCount, 0);
  assert.equal(countPaintElements(merged.svg), 45);
});

test('题面故障样例复现：朴素合并导致 31 个图例串色，且定义比实际需要多 32 个', () => {
  const dataset = createLegendSet(32);
  const buggy = createBuggyExport(dataset);

  // The defective file really contains 32 duplicated local id="ink" and 32
  // duplicated private id="ink-private" definitions.
  assert.equal(countOccurrences(buggy, 'id="ink"'), 32);
  assert.equal(countOccurrences(buggy, 'id="ink-private"'), 32);
  assert.equal(countPaintElements(buggy), 64);

  const verification = verifyExportAgainstFragments(buggy, dataset.fragments, { mode: 'legacy' });

  // Browser-style first-id-wins resolution: legend 0 keeps its own color,
  // legends 1..31 all land on legend 0's gradient -> cross-talk.
  assert.equal(verification.ok, false, '故障样例核验应当失败');
  assert.equal(verification.totals.crossColorLegendCount, 31, '恰好 31 个图例串色');
  assert.equal(verification.totals.matchedReferenceChecks, 2, '只有第 1 份图例的 2 个落点颜色正确');
  assert.equal(verification.totals.failedReferenceChecks, 62);
  assert.deepEqual(verification.totals.duplicateIds.sort(), ['ink', 'ink-private']);

  // Definition surplus arithmetic from the statement:
  // 64 exported paint definitions - 32 actually required distinct paints = 32.
  const required = dataset.fragments.length;
  assert.equal(verification.totals.paintDefinitionCount - required, 32, '导出定义比实际引用所需多 32 个');

  // Running the correct pipeline on the same inputs repairs both symptoms.
  const fixed = mergeLegendFragments(dataset.fragments);
  const fixedVerification = verifyExportAgainstFragments(fixed.svg, dataset.fragments, { mode: 'merged' });
  assert.equal(fixedVerification.ok, true);
  assert.equal(fixedVerification.totals.crossColorLegendCount, 0);
  assert.equal(fixed.totals.publicDefinitionCount, 32);
  assert.equal(countPaintElements(fixed.svg), 32);
});

test('边界条件集：无引用/悬空/多停点/style/fill+stroke/径向/无 defs 全部按预期处理', () => {
  const dataset = createBoundarySet();
  const expected = dataset.expected;
  const merged = mergeLegendFragments(dataset.fragments);
  const verification = verifyExportAgainstFragments(merged.svg, dataset.fragments, { mode: 'merged' });
  const audit = auditPrivatePaintRemoval(merged.svg, merged);

  assert.equal(merged.totals.fragmentCount, expected.fragmentCount);
  assert.equal(merged.totals.legendsWithResolvedReferences, expected.resolvedLegendIndexes.length, 'B01-B04 与 B07 有可解析落点');
  assert.equal(merged.totals.publicDefinitionCount, expected.keptDefinitionCount);
  assert.equal(merged.totals.removedPrivateDefinitionCount, expected.removedPrivateCount);
  assert.equal(merged.totals.brokenReferenceCount, expected.brokenReferenceIndexes.length);
  assert.ok(merged.totals.invariantDefinitionBound);
  assert.equal(audit.ok, true);
  assert.equal(audit.leakedCount, 0);

  // Resolved legends (0,1,2,3,6) must each be fully color-correct.
  for (const idx of expected.resolvedLegendIndexes) {
    const legend = verification.legends[idx];
    assert.equal(legend.allMatch, true, `${legend.id} 全部落点颜色正确`);
    for (const check of legend.referenceChecks) {
      assert.ok(check.colorOk, `${legend.id} ref#${check.refOrdinal} 颜色一致`);
      assert.ok(check.landingOk, `${legend.id} 落点可解析且命名空间正确`);
    }
  }

  // B03 style-attribute reference was rewritten and lands correctly.
  const b03 = verification.legends[2];
  assert.equal(b03.referenceChecks[0].attr, 'style');
  assert.equal(b03.referenceChecks[0].exportTarget, 'f2-ink');

  // B04 fill and stroke share the same namespaced landing.
  const b04 = verification.legends[3];
  assert.equal(b04.referenceChecks.length, 2);
  assert.equal(b04.referenceChecks[0].attr, 'fill');
  assert.equal(b04.referenceChecks[1].attr, 'stroke');
  assert.equal(b04.referenceChecks[0].landingId, 'f3-ink');
  assert.equal(b04.referenceChecks[1].landingId, 'f3-ink');

  // B02 keeps three stops including stop-opacity 0.85.
  const b02 = verification.legends[1];
  const lastStop = b02.referenceChecks[0].actualStops[2];
  assert.equal(lastStop.color, '#073B4C');
  assert.equal(String(lastStop.opacity), '0.85');

  // B06 dangling reference is preserved as dangling and reported, not crashed/fabricated.
  const b06 = verification.legends[5];
  assert.equal(b06.referenceChecks.length, 1);
  assert.equal(b06.referenceChecks[0].sourceTarget, 'ink-missing');
  assert.equal(b06.referenceChecks[0].exportTarget, 'ink-missing');
  assert.equal(b06.referenceChecks[0].landingOk, true, '悬空引用应保持无落点状态（landingOk 表示“仍无落点”）');
  assert.equal(b06.referenceChecks[0].colorOk, false);
  assert.equal(merged.legends[5].status, 'broken-reference');
  // Its own unused ink + private paint were still pruned.
  assert.equal(merged.legends[5].removedPrivateDefinitions.length, 2);

  // B05 (plain colors only) and B08 (no defs) contribute zero checks/defs.
  assert.equal(verification.legends[4].sourceReferenceCount, 0);
  assert.equal(verification.legends[7].sourceReferenceCount, 0);
  assert.equal(merged.legends[4].keptDefinitions.length, 0);
  assert.equal(merged.legends[7].keptDefinitions.length, 0);
  assert.equal(merged.legends[4].status, 'no-references');
  assert.equal(merged.legends[7].status, 'no-references');

  // The serialized document itself has no unresolved local refs except the
  // intentionally dangling B06 target.
  assert.deepEqual(
    verification.totals.unresolvedReferences.map((r) => r.target).sort(),
    ['ink-missing'],
  );
});

test('边界：空片段列表与单片段均安全', () => {
  const empty = mergeLegendFragments([]);
  assert.ok(empty.svg.startsWith('<svg'));
  assert.equal(empty.totals.fragmentCount, 0);
  assert.equal(empty.totals.publicDefinitionCount, 0);
  assert.ok(empty.totals.invariantDefinitionBound);
  const emptyVerify = verifyExportAgainstFragments(empty.svg, []);
  assert.equal(emptyVerify.ok, true);
  assert.equal(emptyVerify.totals.paintDefinitionCount, 0);
  assert.equal(collectAllReferences(parseSvg(empty.svg).root).length, 0);

  const single = createLegendSet(1);
  const merged = mergeLegendFragments(single.fragments);
  assert.equal(merged.totals.publicDefinitionCount, 1);
  assert.equal(merged.totals.removedPrivateDefinitionCount, 1);
  const v = verifyExportAgainstFragments(merged.svg, single.fragments, { mode: 'merged' });
  assert.equal(v.ok, true);
  assert.equal(v.totals.matchedReferenceChecks, 2);
});

test('合并产物中所有本地引用都能解析到唯一 id（32/45）', () => {
  for (const n of [32, 45]) {
    const dataset = createLegendSet(n);
    const merged = mergeLegendFragments(dataset.fragments);
    const parsed = parseSvg(merged.svg);
    const ids = new Set();
    walkElements(parsed.root, (el) => {
      const id = getAttr(el, 'id');
      if (id !== undefined) ids.add(id);
    });
    const refs = collectAllReferences(parsed.root);
    const unresolved = refs.filter((r) => !r.external && r.target && !ids.has(r.target));
    assert.equal(unresolved.length, 0, `n=${n} 存在未解析引用: ${JSON.stringify(unresolved)}`);
  }
});

test('性能：2000 个片段的合并在宽松阈值内完成且结构完整', () => {
  const dataset = createLegendSet(2000);
  const started = process.hrtime.bigint();
  const merged = mergeLegendFragments(dataset.fragments);
  const elapsedMs = Number(process.hrtime.bigint() - started) / 1e6;

  assert.equal(merged.totals.fragmentCount, 2000);
  assert.equal(merged.totals.publicDefinitionCount, 2000);
  assert.equal(merged.totals.removedPrivateDefinitionCount, 2000);
  assert.ok(merged.svg.includes('data-legend-index="1999"'));
  assert.ok(merged.svg.length > 1_000_000);
  assert.ok(elapsedMs < 3000, `合并耗时 ${elapsedMs.toFixed(0)}ms 超过 3000ms`);
  console.log(`  [perf] merge 2000 fragments: ${elapsedMs.toFixed(1)}ms, ${(merged.svg.length / 1024).toFixed(0)} KiB`);
});

test('随题合成样例文件（生成后）与工厂一致且可被核验', () => {
  const dataPath = resolve(root, 'data', 'legends-32.json');
  const samplePath = resolve(root, 'samples', 'buggy-export-32.svg');
  let data;
  try {
    data = JSON.parse(readFileSync(dataPath, 'utf8'));
  } catch {
    // Fixture files are produced by `npm run generate` / `npm test`; the
    // in-memory factory is the canonical source, so skip file assertions
    // when the workspace has not generated them yet.
    return;
  }
  assert.equal(data.fragments.length, 32);
  const merged = mergeLegendFragments(data.fragments);
  const v = verifyExportAgainstFragments(merged.svg, data.fragments, { mode: 'merged' });
  assert.equal(v.ok, true);
  assert.equal(v.totals.crossColorLegendCount, 0);

  const buggyOnDisk = readFileSync(samplePath, 'utf8');
  const buggyV = verifyExportAgainstFragments(buggyOnDisk, data.fragments, { mode: 'legacy' });
  assert.equal(buggyV.totals.crossColorLegendCount, 31);
});
