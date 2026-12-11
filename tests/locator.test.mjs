// tests/locator.test.mjs — Node 入口，测试体在 shared-tests.mjs 与浏览器共用。
// 运行：node tests/locator.test.mjs
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, join } from 'node:path';
import { performance } from 'node:perf_hooks';
import { runSharedTests } from './shared-tests.mjs';

const here = dirname(fileURLToPath(import.meta.url));
const root = join(here, '..');

const { results, passed, failed } = await runSharedTests({
  readText: (rel) => readFileSync(join(root, rel.replace(/^\.\.\//, '')), 'utf8'),
  now: () => performance.now(),
});

let current = '';
for (const r of results) {
  if (r.section) {
    current = r.section;
    console.log(`\n[${current}]`);
  } else if (r.ok) {
    console.log(`  ✓ ${r.name}`);
  } else {
    console.error(`  ✗ ${r.name}\n    ${r.error}`);
  }
}

console.log(`\n结果：${passed} 项通过，${failed} 项失败。`);
process.exitCode = failed > 0 ? 1 : 0;
