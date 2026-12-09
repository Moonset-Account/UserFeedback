// scripts/generate-demo.mjs
// 把主要合成样例 × 两种读法导出为 dist/*.html，并输出 dist/report.json。
// 仅使用随题合成输入；产物可直接用浏览器打开或经 npm run serve 访问 /dist/。

import { mkdirSync, writeFileSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { exportExcerpt } from '../src/exporter.js';
import { checkExport } from '../src/verify.js';
import {
  makeMixed24Sample,
  makeMixed37Sample,
  makeSwapFirstSample,
  makeSingleSample,
  makeAllSame37Sample,
} from '../src/samples.js';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const distDir = path.resolve(__dirname, '..', 'dist');
mkdirSync(distDir, { recursive: true });

const samples = [
  makeMixed24Sample(),
  makeMixed37Sample(),
  makeSwapFirstSample(),
  makeSingleSample(),
  makeAllSame37Sample(),
];

const summary = { generatedAt: new Date().toISOString(), artifacts: [], allPass: true };

for (const sample of samples) {
  for (const mode of ['typographic', 'plain']) {
    const cap = sample.capDescriptions
      ?? new Set(sample.records.map((r) => (mode === 'plain' ? r.plain : r.typ))).size;
    const result = exportExcerpt(sample.xml, { mode, sampleId: sample.id });
    const verification = checkExport(result, { records: sample.records, mode, maxDescriptions: cap });

    const fileName = `excerpt-${sample.id}-${mode}.html`;
    writeFileSync(path.join(distDir, fileName), result.documentHtml, 'utf8');

    const artifact = {
      file: `dist/${fileName}`,
      sampleId: sample.id,
      mode,
      formulaCount: result.stats.formulaCount,
      descriptionCount: result.stats.descriptionCount,
      bytes: result.stats.documentBytes,
      checksPassed: `${verification.passed}/${verification.total}`,
      allPass: verification.allPass,
      failures: verification.checks.filter((c) => !c.pass).map((c) => ({ id: c.id, detail: c.detail })),
    };
    summary.artifacts.push(artifact);
    summary.allPass = summary.allPass && verification.allPass;
    console.log(
      `${verification.allPass ? '✓' : '✗'} ${fileName.padEnd(46)} `
      + `式=${artifact.formulaCount} 说明=${artifact.descriptionCount} 核验=${artifact.checksPassed}`,
    );
  }
}

writeFileSync(path.join(distDir, 'report.json'), JSON.stringify(summary, null, 2), 'utf8');
console.log(`\n产物目录：${distDir}`);
console.log(summary.allPass
  ? '✓ 全部演示产物结构核验通过（浏览器几何请运行 npm run test:browser）'
  : '✗ 存在核验失败，见 dist/report.json');
process.exit(summary.allPass ? 0 : 1);
