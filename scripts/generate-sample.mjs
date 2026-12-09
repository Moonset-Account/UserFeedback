#!/usr/bin/env node
/**
 * generate-sample.mjs —— 用 src/layout.js 的默认四簇布局生成合成原始采样文件
 * samples/raw-audio.pcm（S16LE 单声道，28800 字节）与 samples/manifest.json。
 * 全部输入均为程序合成，无外部素材、无网络。
 * 可重复运行（幂等）：node scripts/generate-sample.mjs
 */

import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { buildLayout } from '../src/layout.js';
import { createSyntheticPcm } from '../src/synthetic.js';

const scriptDir = path.dirname(fileURLToPath(import.meta.url));
const root = path.resolve(scriptDir, '..');
const samplesDir = path.join(root, 'samples');
fs.mkdirSync(samplesDir, { recursive: true });

const layout = buildLayout();
const pcm = createSyntheticPcm(layout.totalBytes);

const pcmPath = path.join(samplesDir, 'raw-audio.pcm');
fs.writeFileSync(pcmPath, pcm);

const manifest = {
  description:
    '合成原始采样（S16LE 单声道 8kHz）：32 个试听点分 4 个不齐簇，簇间为 8192 字节不供试听长间隔。',
  format: 'raw-pcm-s16le-mono',
  sampleRate: layout.sampleRate,
  bytesPerSample: layout.bytesPerSample,
  windowBytes: layout.windowBytes,
  stepBytes: layout.stepBytes,
  gapBytes: layout.gapBytes,
  clusterSizes: layout.sizes,
  clusterCount: layout.clusterCount,
  pointCount: layout.pointCount,
  totalBytes: layout.totalBytes,
  coveredBytes: layout.coveredBytes,
  naiveBytes: layout.naiveBytes,
  pcmFile: 'raw-audio.pcm',
  clusters: layout.clusters,
  points: layout.points,
};

fs.writeFileSync(path.join(samplesDir, 'manifest.json'), `${JSON.stringify(manifest, null, 2)}\n`);

console.log('[generate] wrote', path.relative(root, pcmPath), `(${pcm.length} bytes)`);
console.log('[generate] wrote samples/manifest.json');
console.log(
  `[generate] clusters=${layout.clusterCount} sizes=[${layout.sizes.join(',')}] ` +
    `points=${layout.pointCount} covered=${layout.coveredBytes} naive=${layout.naiveBytes}`,
);
for (const c of layout.clusters) {
  console.log(
    `[generate]   ${c.id}: size=${c.size} range=[${c.start},${c.end}) span=${c.spanBytes} ` +
      `seqs=${c.firstSeq}..${c.lastSeq}`,
  );
}
