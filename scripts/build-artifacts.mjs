// scripts/build-artifacts.mjs
// 生成真实的撤销历史独立存档产物与体积/性能报告（只用合成输入）。
// 运行：npm run artifacts  或  node scripts/build-artifacts.mjs
import { mkdirSync, writeFileSync, readFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import {
  ARCHIVE_LIMIT_BYTES,
  CANVAS_WIDTH,
  CANVAS_HEIGHT,
  createBaseLayer,
  makeThirtyTwoStamps,
  makeFortyFiveOverlapStamps,
  encodeArchive,
  decodeArchive,
  renderStamps,
  diffBuffers,
  overlapStats,
  naiveSnapshotArchiveBytes,
  benchmark,
  formatBytes,
} from '../src/core.js';

const root = join(dirname(fileURLToPath(import.meta.url)), '..');
const outDir = join(root, 'artifacts');
mkdirSync(outDir, { recursive: true });

const base = createBaseLayer(CANVAS_WIDTH, CANVAS_HEIGHT);

function buildOne(fileName, label, stamps) {
  const archive = encodeArchive({ width: CANVAS_WIDTH, height: CANVAS_HEIGHT, stamps });
  const path = join(outDir, fileName);
  writeFileSync(path, Buffer.from(archive));

  // 从落盘文件读回并解码，验证产物本身可独立复原
  const onDisk = readFileSync(path);
  const decoded = decodeArchive(new Uint8Array(onDisk));
  if (decoded.stamps.length !== stamps.length) throw new Error(`${fileName} 往返命令数不一致`);
  const renderedFromFile = renderStamps(base.data, decoded.stamps);
  const renderedOriginal = renderStamps(base.data, stamps);
  const pixelDiff = diffBuffers(renderedFromFile, renderedOriginal);
  if (pixelDiff.mismatchedPixels !== 0) throw new Error(`${fileName} 存档复原像素失配 ${pixelDiff.mismatchedPixels}`);

  const renderBench = benchmark(`render-${label}`, () => renderStamps(base.data, stamps), 50);
  const encodeBench = benchmark(`encode-${label}`, () => encodeArchive({ width: 128, height: 128, stamps }), 50);

  const naiveBytes = naiveSnapshotArchiveBytes(stamps.length);
  const report = {
    scenario: label,
    file: `artifacts/${fileName}`,
    strokeCount: stamps.length,
    canvas: `${CANVAS_WIDTH}x${CANVAS_HEIGHT}`,
    archiveFormat: 'RSG1 (magic RSG1, version 1; header 11B; record 13B/stroke)',
    archiveBytes: archive.byteLength,
    archiveHuman: formatBytes(archive.byteLength),
    limitBytes: ARCHIVE_LIMIT_BYTES,
    limitHuman: formatBytes(ARCHIVE_LIMIT_BYTES),
    limitUsagePercent: Number((100 * archive.byteLength / ARCHIVE_LIMIT_BYTES).toFixed(3)),
    withinLimit: archive.byteLength <= ARCHIVE_LIMIT_BYTES,
    naiveFullFrameSnapshotBytes: naiveBytes,
    naiveFullFrameSnapshotHuman: formatBytes(naiveBytes),
    compressionRatioVsNaive: Number((naiveBytes / archive.byteLength).toFixed(1)),
    overlap: overlapStats(stamps),
    roundtripPixelMismatches: pixelDiff.mismatchedPixels,
    renderMedianMs: renderBench.medianMs,
    renderBestMs: renderBench.bestMs,
    encodeMedianMs: encodeBench.medianMs,
    generatedAt: '2026-12-09T00:00:00+08:00 (固定合成输入，非运行时刻随机)',
  };
  console.log(`\n■ ${label}（${stamps.length} 笔）→ artifacts/${fileName}`);
  console.log(`  存档 ${report.archiveHuman} (${archive.byteLength} B) / 上限 ${report.limitHuman}，占用 ${report.limitUsagePercent}%，达标=${report.withinLimit}`);
  console.log(`  旧全帧快照方案 ${report.naiveFullFrameSnapshotHuman} (${naiveBytes} B)，压缩比 ${report.compressionRatioVsNaive}×`);
  console.log(`  交叠对 ${report.overlap.intersectingPairs}（部分重叠 ${report.overlap.partialPairs}）；落盘往返像素失配 ${pixelDiff.mismatchedPixels}`);
  console.log(`  重放中位 ${report.renderMedianMs} ms（best ${report.renderBestMs}）；编码中位 ${report.encodeMedianMs} ms`);
  return report;
}

const r32 = buildOne('history-32.rsg', '题面主场景-32笔', makeThirtyTwoStamps());
const r45 = buildOne('history-45-overlap.rsg', '边界压力场景-45笔部分重叠', makeFortyFiveOverlapStamps(45));

const report = {
  title: '签批层矩形落印撤销历史 · 存档体积与性能核验报告',
  constraints: {
    canvas: '128x128 RGBA',
    archiveLimitBytes: ARCHIVE_LIMIT_BYTES,
    archiveLimitHuman: '24 KiB',
    inputs: '全部为固定种子合成输入；仅 localhost；无网络访问',
  },
  scenarios: [r32, r45],
  conclusion:
    r32.withinLimit && r45.withinLimit && r32.roundtripPixelMismatches === 0 && r45.roundtripPixelMismatches === 0
      ? 'PASS：32 笔与 45 笔部分重叠场景的撤销历史独立存档均 ≤ 24 KiB，落盘存档可独立解码并逐像素复原画面。'
      : 'FAIL：存在存档超限或往返像素失配。',
};

writeFileSync(join(outDir, 'size-report.json'), `${JSON.stringify(report, null, 2)}\n`);
console.log(`\n报告已写入 artifacts/size-report.json`);
console.log(`结论：${report.conclusion}`);

if (!report.scenarios.every((r) => r.withinLimit && r.roundtripPixelMismatches === 0)) {
  process.exitCode = 1;
}
