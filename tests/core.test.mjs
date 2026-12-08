// tests/core.test.mjs
// 零依赖 Node 测试入口（兼容 Node 16，不使用 node:test）。
// 运行：npm test  或  node tests/core.test.mjs
import { runChecks } from './checks.js';

const results = runChecks();
let failed = 0;
const categories = new Map();

for (const r of results) {
  const mark = r.ok ? 'PASS' : 'FAIL';
  console.log(`[${mark}] (${r.category}) ${r.name}`);
  if (r.detail) console.log(`        ${r.detail}`);
  if (!r.ok) {
    failed += 1;
    console.error(`        ↳ ${r.detail}`);
    if (r.error && r.error.stack) console.error(r.error.stack.split('\n').slice(0, 4).map((l) => `          ${l}`).join('\n'));
  }
  categories.set(r.category, categories.get(r.category) || { pass: 0, fail: 0 });
  const c = categories.get(r.category);
  if (r.ok) c.pass += 1; else c.fail += 1;
}

console.log('\n──────── 分类汇总 ────────');
for (const [name, c] of categories) {
  console.log(`${name}: ${c.pass} 通过 / ${c.fail} 失败`);
}
console.log(`\n总计 ${results.length - failed}/${results.length} 项检查通过`);

if (failed > 0) {
  console.error(`\n❌ ${failed} 项检查失败`);
  process.exitCode = 1;
} else {
  console.log('✅ 全部检查通过（含 128×128 全画布逐像素核验与 24KiB 存档上限）');
}
