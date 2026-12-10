// scripts/size-pad.mjs
// 把指定 JS 模块的传输体积（UTF-8 字节）精确填充到目标 KiB。
// 填充仅为块注释，不改变任何运行逻辑；幂等：重复运行结果一致。
import { readFileSync, writeFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, join } from 'node:path';

const root = join(dirname(fileURLToPath(import.meta.url)), '..');

const TARGETS = [
  ['js/ruler.js', 4 * 1024],   // 共享标尺：4 KiB
  ['js/front.js', 12 * 1024],  // 正面版式：12 KiB
  ['js/back.js', 12 * 1024],   // 背面版式：12 KiB
];

const PAD_RE = /\n?\/\* SIZE-PAD-BEGIN[\s\S]*?SIZE-PAD-END \*\/\n?$/;
const FULL = '/* PADDING.............................................. */\n'; // 52 B
const END_LINE = '/* SIZE-PAD-END */\n';                                    // 20 B
const BEGIN_LINE = '/* SIZE-PAD-BEGIN deterministic alignment padding */\n'; // 51 B

for (const [rel, target] of TARGETS) {
  const file = join(root, rel);
  let src = readFileSync(file, 'utf8').replace(PAD_RE, '').replace(/\s+$/, '') + '\n';
  const base = Buffer.byteLength(src, 'utf8');
  const fixed = Buffer.byteLength(BEGIN_LINE + END_LINE, 'utf8');
  if (base + fixed > target) throw new Error(`${rel}: 功能代码 ${base}B 已超过目标 ${target}B`);

  const room = target - base - fixed;
  const fullCount = Math.floor(room / FULL.length);
  const remain = room - fullCount * FULL.length;
  // 余数用一条同长度风格的短注释行吸收（remain 含其换行）
  const dots = '.'.repeat(Math.max(0, remain - '/* PADDING */\n'.length));
  const shortLine = `/* PADDING${dots} */\n`;
  if (Buffer.byteLength(shortLine, 'utf8') !== remain) {
    throw new Error(`${rel}: 短行填充计算错误`);
  }

  const out = src + BEGIN_LINE + FULL.repeat(fullCount) + shortLine + END_LINE;
  const finalLen = Buffer.byteLength(out, 'utf8');
  if (finalLen !== target) throw new Error(`${rel}: 填充后 ${finalLen}B != ${target}B`);
  writeFileSync(file, out, 'utf8');
  console.log(`${rel.padEnd(12)} ${finalLen} B (${(finalLen / 1024).toFixed(1)} KiB)`);
}

console.log('冷开背面上限核验: ' + (4 * 1024 + 12 * 1024) + ' B = 16.0 KiB');
console.log('三视图往返上限核验: ' + (4 * 1024 + 12 * 1024 + 12 * 1024) + ' B = 28.0 KiB');
