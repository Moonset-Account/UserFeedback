/**
 * 生成 public/thumbs/card-<卡号>.svg：每张严格 4096 字节（4 KiB）的合法 SVG 色票。
 * 用法：node tools/make-thumbnails.mjs
 * 仅在使用纯静态服务器（如 python3 -m http.server）时需要先运行；
 * `node server.js` 的 /thumbs 路由会现场生成等长响应，不依赖本脚本产物。
 */
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { CATALOG, THUMB_BYTES, buildThumbSvg } from '../public/js/core.js';

const here = path.dirname(fileURLToPath(import.meta.url));
const outDir = path.join(here, '..', 'public', 'thumbs');
fs.mkdirSync(outDir, { recursive: true });

let failures = 0;
for (const entry of CATALOG) {
  const svg = buildThumbSvg(entry, THUMB_BYTES);
  const bytes = Buffer.byteLength(svg, 'utf8');
  if (bytes !== THUMB_BYTES) {
    console.error(`[FAIL] card-${entry.cardNo}.svg = ${bytes}B`);
    failures += 1;
    continue;
  }
  const file = path.join(outDir, `card-${entry.cardNo}.svg`);
  fs.writeFileSync(file, svg, 'utf8');
  console.log(`[ok] card-${entry.cardNo}.svg ${bytes}B  ${entry.name} ${entry.hex}`);
}

if (failures) {
  console.error(`生成失败 ${failures} 个文件`);
  process.exit(1);
}
console.log(`\n已生成 ${CATALOG.length} 张缩略图，每张 ${THUMB_BYTES} 字节：${outDir}`);
