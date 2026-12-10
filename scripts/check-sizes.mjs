// scripts/check-sizes.mjs — 静态核验三个模块的精确体积与预算
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, join } from 'node:path';

const root = join(dirname(fileURLToPath(import.meta.url)), '..');
const K = 1024;

const files = {
  'js/ruler.js': 4 * K,
  'js/front.js': 12 * K,
  'js/back.js': 12 * K,
};

let ok = true;
for (const [rel, expect] of Object.entries(files)) {
  const len = readFileSync(join(root, rel)).length;
  const pass = len === expect;
  ok &&= pass;
  console.log(`${pass ? 'PASS' : 'FAIL'} ${rel}: ${len} B, 期望 ${expect} B (${expect / K} KiB)`);
}

const coldBack = files['js/ruler.js'] + files['js/back.js'];
const allViews = coldBack + files['js/front.js'];
const budget1 = 16 * K;
const budget2 = 28 * K;
console.log(`${coldBack <= budget1 ? 'PASS' : 'FAIL'} 冷开背面脚本正文 <= 16 KiB: ${coldBack} B`);
console.log(`${allViews <= budget2 ? 'PASS' : 'FAIL'} 三视图往返脚本正文 <= 28 KiB: ${allViews} B`);
ok = ok && coldBack <= budget1 && allViews <= budget2;
process.exit(ok ? 0 : 1);
