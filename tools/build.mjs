#!/usr/bin/env node
/**
 * tools/build.mjs — 本地构建：读取合成源稿，输出脱敏独立 HTML 到 dist/
 * 用法：node tools/build.mjs
 */
import { readFile, writeFile, mkdir } from 'node:fs/promises';
import { dirname, join } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

const root = join(dirname(fileURLToPath(import.meta.url)), '..');
const sourcePath = join(root, 'source', 'manuscript.html');
const outDir = join(root, 'dist');
const outPath = join(outDir, 'paper-public-excerpt.html');

const { transform } = await import(pathToFileURL(join(root, 'src', 'engine.js')).href);
const source = await readFile(sourcePath, 'utf8');
const { html, report } = transform(source);

await mkdir(outDir, { recursive: true });
await writeFile(outPath, html, 'utf8');

console.log('构建完成 →', outPath);
console.log('  标题            :', report.title);
console.log('  块级元素总数     :', report.totalBlocks);
console.log('  实际匹配底色规则 :', report.matchedPaperRuleCount, '/ 上限 3');
console.log('  移除的地址引用   :', report.removedUrls.length);
for (const item of report.removedUrls) {
  console.log('    -', item.where, '·', item.element, '·', item.url);
}
console.log('  违例             :', report.violations.length ? report.violations : '无');

const p24 = report.paragraph(24);
const p37 = report.paragraph(37);
console.log('  第24段 →', p24.surface, p24.color);
console.log('  第37段 →', p37.surface, p37.color);

if (report.violations.length) process.exitCode = 1;
