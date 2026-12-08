// 开发辅助：校验合成样本的块宽与题面数字。运行：node scripts/check-samples.mjs
import {
  SAMPLE_A_BLOCKS,
  SAMPLE_B_BLOCKS,
  SAMPLE_45_BLOCKS,
  SAMPLE_A_TEXT,
  SAMPLE_B_TEXT,
  SAMPLE_45_TEXT,
} from '../src/samples.js';
import { CHUNK_SIZE } from '../src/protocol.js';

let bad = 0;
function checkBlocks(name, blocks, expectedCount) {
  console.log(`\n[${name}] blocks=${blocks.length} expected=${expectedCount}`);
  if (blocks.length !== expectedCount) {
    console.log(`  ✗ 块数不符`);
    bad += 1;
  }
  blocks.forEach((b, i) => {
    const chars = [...b].length;
    const bytes = Buffer.byteLength(b, 'utf8');
    if (chars !== 16 || bytes !== CHUNK_SIZE) {
      bad += 1;
      console.log(`  ✗ #${String(i).padStart(2, '0')} chars=${chars} bytes=${bytes} "${b}"`);
    }
  });
  const total = Buffer.byteLength(blocks.join(''), 'utf8');
  console.log(`  拼接总字节=${total} (${blocks.length}*48=${blocks.length * 48}) ${total === blocks.length * 48 ? '✓' : '✗'}`);
  if (total !== blocks.length * 48) bad += 1;
}

checkBlocks('A', SAMPLE_A_BLOCKS, 32);
checkBlocks('B', SAMPLE_B_BLOCKS, 32);
checkBlocks('R45', SAMPLE_45_BLOCKS, 45);

for (const [name, text, expect] of [
  ['A_TEXT', SAMPLE_A_TEXT, 1536],
  ['B_TEXT', SAMPLE_B_TEXT, 1536],
  ['R45_TEXT', SAMPLE_45_TEXT, 2160],
]) {
  const bytes = Buffer.byteLength(text, 'utf8');
  console.log(`${name}: chars=${[...text].length} bytes=${bytes} expected=${expect} ${bytes === expect ? '✓' : '✗'}`);
  if (bytes !== expect) bad += 1;
}

console.log(bad === 0 ? '\nSAMPLE_CHECK_OK' : `\nSAMPLE_CHECK_FAILED bad=${bad}`);
process.exit(bad === 0 ? 0 : 1);
