#!/usr/bin/env node
/* ============================================================
 * 合成封面资源生成器（零依赖）
 * 重新生成 assets/ 下两张题签 SVG，并把响应正文精确填充到题面规格：
 *   红签竖裁 20×32  -> 4096 B（4 KiB）
 *   绿签横跨 80×20  -> 12288 B（12 KiB）
 * 运行：npm run gen:assets  或  node tools/generate-assets.mjs
 * 填充内容是标准 XML 注释（解码图片时被忽略），不改变画面与尺寸。
 * ============================================================ */
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const ASSETS_DIR = path.resolve(__dirname, '..', 'assets');

function padToExactSize(svgWithMarker, targetBytes) {
  const marker = '<!--PAD-->';
  const baseBytes = Buffer.byteLength(svgWithMarker, 'utf8');
  const markerBytes = Buffer.byteLength(marker, 'utf8'); // 11
  // 替换为 <!-- + 'x'*P + --> ：新长度 = base - markerBytes + (4 + P + 3)
  const padding = targetBytes - baseBytes + markerBytes - 7;
  if (padding < 0) throw new Error(`目标 ${targetBytes} 小于基础内容 ${baseBytes}，请精简画面`);
  const padded = svgWithMarker.replace(marker, '<!--' + 'x'.repeat(padding) + '-->');
  const actual = Buffer.byteLength(padded, 'utf8');
  if (actual !== targetBytes) throw new Error(`填充后 ${actual} != 目标 ${targetBytes}`);
  return padded;
}

const red = `<?xml version="1.0" encoding="UTF-8"?>
<svg xmlns="http://www.w3.org/2000/svg" width="20" height="32" viewBox="0 0 20 32" role="img" aria-label="红签竖裁封面 20×32">
  <rect width="20" height="32" fill="#d2201f"/>
  <rect x="0.7" y="0.7" width="18.6" height="30.6" fill="none" stroke="#f3d9a4" stroke-width="0.6"/>
  <rect x="2.6" y="2.6" width="14.8" height="3.4" rx="0.7" fill="#f6e3b4"/>
  <rect x="3.8" y="3.5" width="12.4" height="1.6" rx="0.3" fill="#d2201f"/>
  <g fill="#fff2d2">
    <rect x="5.6" y="8.2" width="8.8" height="4.8" rx="0.5"/>
    <rect x="5.6" y="14.1" width="8.8" height="4.8" rx="0.5"/>
    <rect x="5.6" y="20.0" width="8.8" height="4.8" rx="0.5"/>
  </g>
  <g fill="#d2201f">
    <rect x="6.7" y="9.4" width="1.5" height="2.4"/>
    <rect x="9.25" y="9.4" width="1.5" height="2.4"/>
    <rect x="11.8" y="9.4" width="1.5" height="2.4"/>
    <rect x="6.7" y="15.3" width="1.5" height="2.4"/>
    <rect x="9.25" y="15.3" width="1.5" height="2.4"/>
    <rect x="11.8" y="15.3" width="1.5" height="2.4"/>
    <rect x="7.6" y="21.2" width="4.8" height="2.4"/>
  </g>
  <rect x="6.2" y="25.8" width="7.6" height="4.4" rx="0.5" fill="#f6e3b4"/>
  <rect x="7.4" y="26.9" width="5.2" height="2.2" rx="0.2" fill="#9c1412"/>
  <!--PAD-->
</svg>
`;

const green = `<?xml version="1.0" encoding="UTF-8"?>
<svg xmlns="http://www.w3.org/2000/svg" width="80" height="20" viewBox="0 0 80 20" role="img" aria-label="绿签横跨封面 80×20">
  <rect width="80" height="20" fill="#12a150"/>
  <rect x="0.7" y="0.7" width="78.6" height="18.6" fill="none" stroke="#e8f6d8" stroke-width="0.6"/>
  <rect x="2.4" y="2.4" width="17.2" height="15.2" rx="1" fill="#eaf7e2"/>
  <g fill="#12a150">
    <rect x="4" y="4" width="4.2" height="3.4" rx="0.4"/>
    <rect x="9.8" y="4" width="4.2" height="3.4" rx="0.4"/>
    <rect x="4" y="8.6" width="4.2" height="3.4" rx="0.4"/>
    <rect x="9.8" y="8.6" width="4.2" height="3.4" rx="0.4"/>
  </g>
  <rect x="4" y="13.7" width="10" height="2.5" rx="0.3" fill="#0c6b39"/>
  <g fill="#f4fbe9">
    <rect x="22" y="4" width="50" height="3.8" rx="0.6"/>
    <rect x="22" y="9" width="42" height="2.6" rx="0.5"/>
    <rect x="22" y="13" width="56" height="2.6" rx="0.5"/>
  </g>
  <g fill="#0c6b39">
    <rect x="24" y="5.1" width="6" height="1.6"/>
    <rect x="32" y="5.1" width="6" height="1.6"/>
    <rect x="40" y="5.1" width="6" height="1.6"/>
    <rect x="48" y="5.1" width="6" height="1.6"/>
    <rect x="56" y="5.1" width="6" height="1.6"/>
    <rect x="64" y="5.1" width="6" height="1.6"/>
  </g>
  <rect x="72.6" y="3.4" width="4.8" height="4.8" rx="0.5" fill="#f4fbe9"/>
  <rect x="73.7" y="4.5" width="2.6" height="2.6" rx="0.2" fill="#0c6b39"/>
  <!--PAD-->
</svg>
`;

fs.mkdirSync(ASSETS_DIR, { recursive: true });
const redOut = padToExactSize(red, 4096);
const greenOut = padToExactSize(green, 12288);
fs.writeFileSync(path.join(ASSETS_DIR, 'cover-red-vertical-20x32.svg'), redOut);
fs.writeFileSync(path.join(ASSETS_DIR, 'cover-green-horizontal-80x20.svg'), greenOut);
console.log('已生成:', path.join(ASSETS_DIR, 'cover-red-vertical-20x32.svg'), Buffer.byteLength(redOut), 'B');
console.log('已生成:', path.join(ASSETS_DIR, 'cover-green-horizontal-80x20.svg'), Buffer.byteLength(greenOut), 'B');
