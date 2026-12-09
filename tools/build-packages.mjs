#!/usr/bin/env node
// 确定性生成 web/i18n/*.js 合成语言包，并把每个文件校准到清单声明的精确字节数。
//   node tools/build-packages.mjs          写入/重建包文件
//   node tools/build-packages.mjs --check  只校验现有文件与确定性产物是否一致
import { mkdirSync, readFileSync, writeFileSync } from 'node:fs';
import { dirname, join, relative } from 'node:path';
import { fileURLToPath } from 'node:url';
import { PACKAGE_SPECS, buildPackageScript } from '../web/i18n-package-manifest.mjs';

const root = join(dirname(fileURLToPath(import.meta.url)), '..');
const checkOnly = process.argv.includes('--check');
let drift = 0;

for (const spec of PACKAGE_SPECS) {
  const target = join(root, 'web', spec.file);
  const script = buildPackageScript(spec);
  const bytes = Buffer.byteLength(script, 'utf8');
  if (bytes !== spec.targetBytes) {
    console.error(`✗ ${spec.file}: 生成结果 ${bytes} B != 声明 ${spec.targetBytes} B`);
    process.exitCode = 1;
    continue;
  }
  if (checkOnly) {
    let current = null;
    try {
      current = readFileSync(target, 'utf8');
    } catch {
      current = null;
    }
    if (current !== script) {
      console.error(`✗ ${relative(root, target)} 与确定性生成结果不一致，请运行 npm run build:packages`);
      drift += 1;
    } else {
      console.log(`✓ ${spec.file}  ${bytes} B（与生成器一致）`);
    }
  } else {
    mkdirSync(dirname(target), { recursive: true });
    writeFileSync(target, script, 'utf8');
    console.log(`✓ 写入 ${relative(root, target)}  ${bytes} B`);
  }
}

if (checkOnly && drift > 0) {
  console.error(`\n${drift} 个包文件需要重新生成。`);
  process.exit(1);
}
if (!checkOnly) {
  const frTotal = PACKAGE_SPECS.filter((s) => s.lang === 'fr-CA').reduce((n, s) => n + s.targetBytes, 0);
  console.log(`\n法语四包正文合计：${frTotal} B（预算上限 2176 B）`);
}
