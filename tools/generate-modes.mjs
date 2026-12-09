#!/usr/bin/env node
// 生成三套模式处理脚本，正文大小严格为 1 KiB / 2 KiB / 4 KiB（UTF-8 字节）。
// 只使用 ASCII，字节数与字符数一致；差值用块注释内的空格精确补齐。
import { writeFileSync, mkdirSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, join } from 'node:path';

const here = dirname(fileURLToPath(import.meta.url));
const outDir = join(here, '..', 'src', 'modes');

const SPECS = [
  {
    file: 'contour.mjs',
    mode: 'contour',
    label: '轮廓',
    size: 1024,
    marker: 'CONTOUR',
  },
  {
    file: 'tone.mjs',
    mode: 'tone',
    label: '色阶',
    size: 2048,
    marker: 'TONE',
  },
  {
    file: 'screen.mjs',
    mode: 'screen',
    label: '网版',
    size: 4096,
    marker: 'SCREEN',
  },
];

function buildSource(spec) {
  const header = `// 模式处理脚本：${spec.label}（${spec.mode}）。由 tools/generate-modes.mjs 生成，勿手改。\n`;
  const body = `export const MODE_ID = '${spec.marker}';
export const MODE_KEY = '${spec.mode}';
export const SCRIPT_BYTES = ${spec.size};
export function processInput(input) {
  const id = String(input.id);
  return {
    id: input.id,
    mode: MODE_KEY,
    marker: MODE_ID + '#' + id,
    value: input.value,
    handledBy: MODE_ID,
  };
}
`;
  const base = header + body;
  const baseBytes = Buffer.byteLength(base, 'utf8');
  if (baseBytes + 4 > spec.size) {
    throw new Error(`${spec.file}: 基础正文 ${baseBytes}B 已超过目标 ${spec.size}B`);
  }
  const paddingSpaces = spec.size - baseBytes - 4; // 4 == '/*' + '*/'，末尾不再追加换行
  const padded = base + '/*' + ' '.repeat(paddingSpaces) + '*/';
  const finalBytes = Buffer.byteLength(padded, 'utf8');
  if (finalBytes !== spec.size) {
    throw new Error(`${spec.file}: 生成结果 ${finalBytes}B != 目标 ${spec.size}B`);
  }
  return padded;
}

mkdirSync(outDir, { recursive: true });
for (const spec of SPECS) {
  const source = buildSource(spec);
  writeFileSync(join(outDir, spec.file), source, 'utf8');
  console.log(`${spec.file.padEnd(12)} ${Buffer.byteLength(source, 'utf8')} bytes`);
}
